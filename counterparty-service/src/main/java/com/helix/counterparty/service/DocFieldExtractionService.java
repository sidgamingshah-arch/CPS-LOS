package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
import com.helix.common.docintel.IdentityFieldParser;
import com.helix.common.governance.AiCapability;
import com.helix.common.governance.AiGovernanceClient;
import com.helix.common.web.ApiException;
import com.helix.counterparty.dto.Dtos.DocFieldSuggestion;
import org.apache.pdfbox.Loader;
import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.text.PDFTextStripper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.web.multipart.MultipartFile;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * COUNTERPARTY-SCOPED, extraction-only document intelligence for the create screen. A named human
 * uploads a trade licence / MOA / AOA (or pastes its text); this service parses the entity's
 * identity fields FROM the document's real text with a deterministic regex parser and RETURNS them
 * as advisory <em>suggestions</em>. It follows the platform's advisory-AI invariant:
 *
 * <ul>
 *   <li><b>Advisory only</b> — every value is copied verbatim from the text, never invented (the
 *       only exceptions are two clearly-derived classifications, {@code ownershipType} and
 *       {@code listingStatus}, which map recognised legal-form / listing words onto a small enum
 *       and carry a lower confidence).</li>
 *   <li><b>No persistence</b> — the extract call writes no counterparty and mutates no figure;
 *       the human edits the pre-filled form and submits it separately (the real, audited write).</li>
 *   <li><b>Audited</b> — each extraction stamps {@code audit.ai("counterparty-doc-extract", …)}.</li>
 * </ul>
 *
 * <p>Recognised fields are emitted into the suggestion's generic {@code fields} map keyed by the
 * EXACT borrower-profile field name (camelCase — e.g. {@code pan}, {@code incorporationDate},
 * {@code keyPersons}) so the create screen can pre-fill the profile tabs directly; a handful of
 * them are additionally surfaced on the typed convenience fields of {@link DocFieldSuggestion}
 * (legalName / cin / registrationNo / gstin / incorporationDate / registeredAddress / directors).</p>
 *
 * <p>The identity parsing itself lives in the shared {@link IdentityFieldParser} (helix-common) so
 * origination's document-intelligence reuses the SAME rich parser; this service only owns the
 * counterparty create-screen entry points, text extraction (PDFBox / UTF-8) and the advisory audit.
 * Text extraction is PDFBox for PDFs and UTF-8 for text; no OCR is wired here (a scanned-only PDF
 * degrades gracefully to a note).</p>
 */
@Service
public class DocFieldExtractionService {

    private static final Logger log = LoggerFactory.getLogger(DocFieldExtractionService.class);

    /** Cap the parsed text so a pathological upload can never bloat a prompt / log line. */
    static final int MAX_TEXT_CHARS = 40_000;

    private final AuditService audit;
    private final AiGovernanceClient governance;

    public DocFieldExtractionService(AuditService audit, AiGovernanceClient governance) {
        this.audit = audit;
        this.governance = governance;
    }

    // ------------------------------------------------------------------ entry points

    /** Extract from pasted text. */
    public DocFieldSuggestion extractFromText(String text, String declaredType, String actor) {
        if (text == null || text.isBlank()) {
            throw ApiException.badRequest("text is required when no file is uploaded");
        }
        return build(cap(text), declaredType, "TEXT", 1, actor);
    }

    /** Extract from an uploaded document's real bytes (PDF via PDFBox, else UTF-8 text). */
    public DocFieldSuggestion extractFromFile(MultipartFile file, String declaredType, String actor) {
        if (file == null || file.isEmpty()) {
            throw ApiException.badRequest("file is required (or POST JSON {text} instead)");
        }
        Extracted ex = extractText(file);
        return build(ex.text(), declaredType, ex.method(), ex.pageCount(), actor);
    }

    // ------------------------------------------------------------------ core

    private DocFieldSuggestion build(String text, String declaredType, String method, int pageCount, String actor) {
        // Gate: create-time autofill is the DOC_INTEL governed capability. No counterparty exists
        // yet, so there is no jurisdiction to scope by (null → platform default, enabled).
        governance.enforce(AiCapability.DOC_INTEL, null);

        String type = declaredType == null || declaredType.isBlank() ? "MOA_AOA" : declaredType.trim().toUpperCase(Locale.ROOT);
        List<String> notes = new ArrayList<>();
        Map<String, Object> fields = new LinkedHashMap<>();

        boolean contentDerived = false;
        if (text != null && !text.isBlank()) {
            // Delegate to the shared, service-agnostic identity parser (helix-common).
            int found = IdentityFieldParser.parseIdentityFields(text, fields);
            contentDerived = found > 0;
            if (!contentDerived) {
                notes.add("No recognisable identity fields found in the document text.");
            }
        } else {
            notes.add("No embedded text could be extracted from the upload (" + method
                    + "); a scanned document needs OCR configured, or paste the text instead.");
        }

        String legalName = strOf(fields.get("legalName"));
        String cin = strOf(fields.get("cin"));
        String registrationNo = strOf(fields.get("registrationNo"));
        // A CIN doubles as the registration number when no explicit registration line is present.
        if (registrationNo == null && cin != null) {
            registrationNo = cin;
        }
        String gstin = strOf(fields.get("gstin"));
        String incorporationDate = strOf(fields.get("incorporationDate"));
        String registeredAddress = strOf(fields.get("registeredAddress"));
        List<String> directors = directorsOf(fields.get("directors"));

        double overallConfidence = contentDerived ? 0.90 : 0.0;

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("declaredType", type);
        detail.put("extractionMethod", method);
        detail.put("fields", fields.size());
        detail.put("contentDerived", contentDerived);
        detail.put("advisory", true);
        detail.put("persisted", false);
        // Subject is the detected legal name (or "unassigned") — no counterparty record exists yet.
        String subjectRef = legalName == null || legalName.isBlank() ? "unassigned" : legalName;
        audit.ai("counterparty-doc-extract", "COUNTERPARTY_DOC_EXTRACTED", "Counterparty", subjectRef,
                "Extracted %d field(s) from an uploaded %s (%s) — suggestion only, human confirm required; nothing persisted"
                        .formatted(fields.size(), type, method), detail);

        return new DocFieldSuggestion(type, contentDerived, method, pageCount, overallConfidence,
                legalName, registrationNo, cin, gstin, incorporationDate, registeredAddress, directors,
                fields, true, notes);
    }

    // ------------------------------------------------- convenience accessors over the field map

    private static String strOf(Object cell) {
        if (cell instanceof Map<?, ?> m) {
            Object v = m.get("value");
            if (v instanceof List) {
                return null;   // list-valued fields (directors / keyPersons) are surfaced separately
            }
            return v == null ? null : String.valueOf(v);
        }
        return null;
    }

    private static List<String> directorsOf(Object cell) {
        if (cell instanceof Map<?, ?> m && m.get("value") instanceof List<?> l) {
            List<String> out = new ArrayList<>();
            for (Object o : l) {
                if (o != null) {
                    out.add(String.valueOf(o));
                }
            }
            return out;
        }
        return List.of();
    }

    // ------------------------------------------------- text extraction (PDF / plain text)

    private record Extracted(String text, int pageCount, String method) {
    }

    private Extracted extractText(MultipartFile file) {
        String name = file.getOriginalFilename() == null ? "" : file.getOriginalFilename().toLowerCase(Locale.ROOT);
        String ct = file.getContentType() == null ? "" : file.getContentType().toLowerCase(Locale.ROOT);
        byte[] bytes;
        try {
            bytes = file.getBytes();
        } catch (Exception e) {
            log.warn("Could not read uploaded file {}: {}", name, e.getMessage());
            return new Extracted("", 0, "EMPTY");
        }
        if (bytes == null || bytes.length == 0) {
            return new Extracted("", 0, "EMPTY");
        }
        boolean isPdf = ct.contains("pdf") || name.endsWith(".pdf");
        if (isPdf) {
            try (PDDocument doc = Loader.loadPDF(bytes)) {
                int pages = doc.getNumberOfPages();
                String text = new PDFTextStripper().getText(doc);
                return new Extracted(cap(text == null ? "" : text), pages, "PDFBOX");
            } catch (Exception e) {
                log.warn("PDFBox extraction failed for {}: {}", name, e.getMessage());
                return new Extracted("", 0, "PDFBOX");
            }
        }
        boolean isText = ct.startsWith("text/") || ct.contains("csv") || ct.contains("plain") || ct.contains("json")
                || name.endsWith(".txt") || name.endsWith(".csv") || name.endsWith(".md");
        String decoded = new String(bytes, StandardCharsets.UTF_8);
        if (isText || looksTextual(decoded)) {
            return new Extracted(cap(decoded), 1, "TEXT");
        }
        return new Extracted("", 0, "UNSUPPORTED");
    }

    /** Heuristic: treat a decode as textual when it has no NUL and is mostly printable. */
    private static boolean looksTextual(String s) {
        if (s.isEmpty() || s.indexOf('\0') >= 0) {
            return false;
        }
        int printable = 0;
        int len = Math.min(s.length(), 4096);
        for (int i = 0; i < len; i++) {
            char c = s.charAt(i);
            if (c == '\n' || c == '\r' || c == '\t' || c >= 0x20) {
                printable++;
            }
        }
        return len > 0 && printable >= (int) (len * 0.85);
    }

    private static String cap(String s) {
        if (s == null) {
            return "";
        }
        return s.length() > MAX_TEXT_CHARS ? s.substring(0, MAX_TEXT_CHARS) : s;
    }
}
