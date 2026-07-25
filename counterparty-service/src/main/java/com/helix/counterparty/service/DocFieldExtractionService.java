package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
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
import java.util.regex.Matcher;
import java.util.regex.Pattern;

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
 * (legalName / cin / registrationNo / gstin / incorporationDate / registeredAddress / directors).
 * Each field is stored as a {@code {value, confidence, sourceLine}} cell with a 1-based line
 * citation. Recognition is conservative: a field is emitted only when its pattern (format regex
 * and/or label) matches with reasonable confidence, and the parser never throws on unrecognised
 * text — it returns whatever it found plus a note.</p>
 *
 * <p>This is a small ported parser (mirroring origination's {@code DocIntelligenceService} content
 * parser) so the create path never takes a cross-service dependency. Text extraction is PDFBox for
 * PDFs and UTF-8 for text; no OCR is wired here (a scanned-only PDF degrades gracefully to a note).</p>
 */
@Service
public class DocFieldExtractionService {

    private static final Logger log = LoggerFactory.getLogger(DocFieldExtractionService.class);

    /** Cap the parsed text so a pathological upload can never bloat a prompt / log line. */
    static final int MAX_TEXT_CHARS = 40_000;

    /** Shared date-token alternation (ISO / d-m-y / "12th March 2015"). */
    private static final String DATE =
            "\\d{4}[-/.]\\d{1,2}[-/.]\\d{1,2}"
                    + "|\\d{1,2}[-/.]\\d{1,2}[-/.]\\d{2,4}"
                    + "|\\d{1,2}(?:st|nd|rd|th)?\\s+[A-Za-z]+,?\\s+\\d{4}";

    /** Designation keywords recognised on a person line (longest-first for correct alternation). */
    private static final String DESIGNATIONS =
            "Managing Director|Whole[- ]?time Director|Independent Director|Executive Director"
                    + "|Non[- ]?Executive Director|Additional Director|Nominee Director|Director"
                    + "|Chairperson|Chairman|Managing Partner|Designated Partner|Partner"
                    + "|Chief Executive Officer|CEO|Chief Financial Officer|CFO"
                    + "|Company Secretary|Proprietor|Karta|Manager";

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
            int found = parseIdentityFields(text, fields);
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

    // ------------------------------------------------- deterministic identity-field parser

    /**
     * Parses AS MANY borrower-profile fields as the text plausibly contains, FROM the document's
     * real text, using case-insensitive labels and format regexes. Each hit is stored under its
     * EXACT profile-field key with the 1-based LINE where it was found. Deterministic PARSING (not
     * generation): every scalar value is copied verbatim from the text (the two derived
     * classifications — {@code ownershipType}, {@code listingStatus} — are the sole normalisations).
     * Returns the number of distinct fields recognised.
     */
    int parseIdentityFields(String text, Map<String, Object> fields) {
        int before = fields.size();

        // ---- Identity / statutory identifiers (format-driven, verbatim) ----
        cin(fields, text);
        gstin(fields, text);
        pan(fields, text);
        lei(fields, text);
        tan(fields, text);
        iec(fields, text);
        udyam(fields, text);
        duns(fields, text);

        // ---- Constitution ----
        lineTail(fields, text, "legalName",
                "(?:name\\s+of\\s+(?:the\\s+)?company|legal\\s+name|entity\\s+name|company\\s+name|name\\s+of\\s+(?:the\\s+)?entity)",
                0.90);
        lineTail(fields, text, "registrationNo",
                "(?:registration\\s*(?:no|number)|trade\\s+licen[cs]e\\s*(?:no|number)?|licen[cs]e\\s*(?:no|number)|reg\\.?\\s*no)",
                0.88);
        incorporationDate(fields, text);
        commencementDate(fields, text);
        registrationAuthority(fields, text);
        lineTail(fields, text, "placeOfIncorporation",
                "(?:place|state|country)\\s+of\\s+(?:incorporation|registration)", 0.80);
        ownershipType(fields, text);
        listingStatus(fields, text);
        employeeCount(fields, text);

        // ---- Contact ----
        phone(fields, text);
        email(fields, text);
        website(fields, text);
        lineTail(fields, text, "registeredAddress",
                "(?:registered\\s+(?:office\\s+)?address|registered\\s+office|principal\\s+place\\s+of\\s+business)",
                0.86);

        // ---- Business ----
        lineTail(fields, text, "natureOfBusiness",
                "(?:nature\\s+of\\s+business|business\\s+activit(?:y|ies)|principal\\s+business(?:\\s+activit(?:y|ies))?"
                        + "|main\\s+object[s]?|line\\s+of\\s+business|nature\\s+of\\s+activit(?:y|ies)|business\\s+description)",
                0.80);
        industryCode(fields, text);

        // ---- People ----
        directors(fields, text);
        keyPersons(fields, text);
        auditor(fields, text);

        return fields.size() - before;
    }

    // ------------------------------------------------- identity / statutory identifiers

    /** CIN — 21-char corporate identity number (e.g. U27100MH2015PLC123456). */
    private void cin(Map<String, Object> fields, String text) {
        Matcher m = Pattern.compile("\\b([LU][0-9]{5}[A-Z]{2}[0-9]{4}[A-Z]{3}[0-9]{6})\\b").matcher(text);
        if (m.find()) {
            field(fields, "cin", m.group(1), 0.95, lineOf(text, m.start()));
        }
    }

    /** GSTIN — 2-digit state + 10-char PAN + entity/Z/check (15 chars). */
    private void gstin(Map<String, Object> fields, String text) {
        Matcher m = Pattern.compile("\\b([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z])\\b").matcher(text);
        if (m.find()) {
            field(fields, "gstin", m.group(1), 0.96, lineOf(text, m.start()));
        }
    }

    /** PAN — AAAAA9999A (5 letters, 4 digits, 1 letter). Labelled first, else a strict standalone. */
    private void pan(Map<String, Object> fields, String text) {
        if (!labelled(fields, text, "pan",
                "\\bPAN(?:\\s+(?:card|no\\.?|number))?\\b", "[A-Z]{5}[0-9]{4}[A-Z]", 0.95)) {
            standalone(fields, text, "pan", "[A-Z]{5}[0-9]{4}[A-Z]", 0.80);
        }
    }

    /** LEI — 20-char alphanumeric legal-entity identifier (last two are check digits). */
    private void lei(Map<String, Object> fields, String text) {
        if (!labelled(fields, text, "lei",
                "\\bLEI(?:\\s+(?:code|no\\.?|number))?\\b", "[A-Z0-9]{18}[0-9]{2}", 0.95)) {
            standalone(fields, text, "lei", "[A-Z0-9]{18}[0-9]{2}", 0.72);
        }
    }

    /** TAN — AAAA99999A (4 letters, 5 digits, 1 letter). */
    private void tan(Map<String, Object> fields, String text) {
        if (!labelled(fields, text, "tan",
                "\\bTAN(?:\\s+(?:no\\.?|number))?\\b", "[A-Z]{4}[0-9]{5}[A-Z]", 0.95)) {
            standalone(fields, text, "tan", "[A-Z]{4}[0-9]{5}[A-Z]", 0.80);
        }
    }

    /** IEC — Importer-Exporter Code (10 digits historically, now the entity PAN). Label required. */
    private void iec(Map<String, Object> fields, String text) {
        labelled(fields, text, "iec",
                "\\b(?:IEC|IE\\s*code|import[- ]?export\\s+code)(?:\\s+(?:no\\.?|number))?\\b",
                "[0-9]{10}|[A-Z]{5}[0-9]{4}[A-Z]", 0.90);
    }

    /** Udyam (MSME) registration — UDYAM-XX-00-0000000. */
    private void udyam(Map<String, Object> fields, String text) {
        standalone(fields, text, "udyamRegistration", "UDYAM-[A-Z]{2}-[0-9]{2}-[0-9]{7}", 0.92);
    }

    /** DUNS — 9-digit Dun &amp; Bradstreet number (with or without hyphen grouping). Label required. */
    private void duns(Map<String, Object> fields, String text) {
        labelled(fields, text, "dunsNumber",
                "\\b(?:DUNS|D-U-N-S|dun\\s*&\\s*bradstreet)(?:\\s+(?:no\\.?|number))?\\b",
                "[0-9]{2}-?[0-9]{3}-?[0-9]{4}", 0.85);
    }

    // ------------------------------------------------- constitution

    /** Date of incorporation — the first date after an incorporation label. */
    private void incorporationDate(Map<String, Object> fields, String text) {
        Matcher m = Pattern.compile(
                "(?i)(?:date\\s+of\\s+incorporation|incorporated\\s+on|incorporation\\s+date|date\\s+of\\s+registration)"
                        + "\\s*[:\\-]?\\s*(" + DATE + ")").matcher(text);
        if (m.find()) {
            field(fields, "incorporationDate", m.group(1).trim(), 0.90, lineOf(text, m.start()));
        }
    }

    /** Date of commencement of business — the first date after a commencement label. */
    private void commencementDate(Map<String, Object> fields, String text) {
        Matcher m = Pattern.compile(
                "(?i)(?:date\\s+of\\s+commencement(?:\\s+of\\s+business)?|commencement\\s+of\\s+business"
                        + "|commenced\\s+(?:its\\s+)?business\\s+on|business\\s+commenced\\s+on)"
                        + "\\s*[:\\-]?\\s*(" + DATE + ")").matcher(text);
        if (m.find()) {
            field(fields, "commencementDate", m.group(1).trim(), 0.85, lineOf(text, m.start()));
        }
    }

    /** Registration authority — an explicit label, else the canonical "Registrar of Companies[, Place]". */
    private void registrationAuthority(Map<String, Object> fields, String text) {
        if (labelled(fields, text, "registrationAuthority",
                "\\b(?:registration\\s+authority|registering\\s+authority|regulatory\\s+authority|registered\\s+with)\\b",
                "[A-Za-z][A-Za-z0-9 .,&'\\-]{2,60}", 0.82)) {
            return;
        }
        Matcher m = Pattern.compile(
                "(?i)\\b(Registrar\\s+of\\s+Companies(?:\\s*,\\s*[A-Za-z][A-Za-z .&'\\-]{1,40})?)").matcher(text);
        if (m.find()) {
            field(fields, "registrationAuthority", m.group(1).trim(), 0.85, lineOf(text, m.start(1)));
        }
    }

    /** Ownership / constitution class inferred from legal-form words (in the name, else the text). */
    private void ownershipType(Map<String, Object> fields, String text) {
        String name = strOf(fields.get("legalName"));
        String hay = name != null ? name : text;
        String lc = hay.toLowerCase(Locale.ROOT);
        String type = null;
        if (lc.contains("limited liability partnership") || word(lc, "llp")) {
            type = "LLP";
        } else if (lc.contains("one person company") || word(lc, "opc")) {
            type = "OPC";
        } else if (lc.contains("private limited") || lc.contains("pvt. ltd") || lc.contains("pvt ltd")
                || lc.contains("(p) ltd") || lc.contains("private company")) {
            type = "PRIVATE";
        } else if (lc.contains("public limited") || lc.contains("public company") || word(lc, "plc")) {
            type = "PUBLIC";
        } else if (lc.contains("sole proprietor") || lc.contains("proprietorship") || word(lc, "proprietor")) {
            type = "PROPRIETORSHIP";
        } else if (lc.contains("partnership") || word(lc, "partners")) {
            type = "PARTNERSHIP";
        } else if (word(lc, "trust")) {
            type = "TRUST";
        } else if (word(lc, "society")) {
            type = "SOCIETY";
        } else if (lc.contains("hindu undivided family") || word(lc, "huf")) {
            type = "HUF";
        } else if (lc.contains("public sector") || word(lc, "psu") || word(lc, "government")) {
            type = "GOVERNMENT";
        } else if (word(lc, "limited") || word(lc, "ltd")) {
            // A bare "Limited" / "Ltd" with no "private" qualifier ⇒ a public limited company.
            type = "PUBLIC";
        }
        if (type != null) {
            int idx = name != null ? text.indexOf(name) : -1;
            field(fields, "ownershipType", type, 0.75, idx >= 0 ? lineOf(text, idx) : 1);
        }
    }

    /** Listing status — LISTED / UNLISTED when the text states it. */
    private void listingStatus(Map<String, Object> fields, String text) {
        String lc = text.toLowerCase(Locale.ROOT);
        int un = lc.indexOf("unlisted");
        // Word-bounded so "unlisted" isn't mistaken for "listed" and vice-versa.
        if (un >= 0 && Pattern.compile("\\bunlisted\\b").matcher(lc).find()) {
            field(fields, "listingStatus", "UNLISTED", 0.85, lineOf(text, un));
            return;
        }
        Matcher m = Pattern.compile("(?i)listing\\s+status\\s*[:\\-]?\\s*(listed|unlisted)").matcher(text);
        if (m.find()) {
            field(fields, "listingStatus", m.group(1).toUpperCase(Locale.ROOT), 0.90, lineOf(text, m.start(1)));
            return;
        }
        if (Pattern.compile("(?i)\\blisted\\s+(?:company|entity)\\b").matcher(text).find()
                || Pattern.compile("(?i)\\blisted\\s+(?:on|at)\\s+(?:the\\s+)?(?:BSE|NSE|[A-Z][A-Za-z ]*stock\\s+exchange)")
                        .matcher(text).find()) {
            int idx = lc.indexOf("listed");
            field(fields, "listingStatus", "LISTED", 0.80, idx >= 0 ? lineOf(text, idx) : 1);
        }
    }

    /** Employee / headcount figure after a recognised label. */
    private void employeeCount(Map<String, Object> fields, String text) {
        labelled(fields, text, "employeeCount",
                "\\b(?:number\\s+of\\s+employees|no\\.?\\s+of\\s+employees|employee\\s+count"
                        + "|total\\s+employees|head\\s*count|staff\\s+strength)\\b",
                "[0-9][0-9,]*", 0.85);
    }

    // ------------------------------------------------- contact

    /** Phone / telephone / mobile after a recognised label (7–15 digits once punctuation is stripped). */
    private void phone(Map<String, Object> fields, String text) {
        Matcher m = Pattern.compile(
                "(?i:\\b(?:telephone|phone|tel|mobile|fax|contact(?:\\s+(?:no\\.?|number))?)\\b)"
                        + "\\s*[:\\-]?\\s*(\\+?[0-9][0-9()\\s.\\-]{6,18}[0-9])").matcher(text);
        if (m.find()) {
            String raw = m.group(1).trim();
            int digits = raw.replaceAll("\\D", "").length();
            if (digits >= 7 && digits <= 15) {
                field(fields, "phone", raw, 0.82, lineOf(text, m.start(1)));
            }
        }
    }

    /** Email — a standalone address anywhere in the text. */
    private void email(Map<String, Object> fields, String text) {
        Matcher m = Pattern.compile("\\b([A-Za-z0-9._%+\\-]+@[A-Za-z0-9.\\-]+\\.[A-Za-z]{2,})\\b").matcher(text);
        if (m.find()) {
            field(fields, "email", m.group(1), 0.95, lineOf(text, m.start(1)));
        }
    }

    /** Website — a labelled domain, else a standalone http/www URL. Never matches an email domain. */
    private void website(Map<String, Object> fields, String text) {
        Matcher lm = Pattern.compile(
                "(?i:\\b(?:website|web\\s*site|web|url|homepage)\\b)\\s*[:\\-]?\\s*"
                        + "((?:https?://)?(?:www\\.)?[A-Za-z0-9\\-]+(?:\\.[A-Za-z0-9\\-]+)+(?:/[\\w./?=&%#\\-]*)?)")
                .matcher(text);
        if (lm.find()) {
            String v = lm.group(1).trim();
            if (!v.contains("@")) {
                field(fields, "website", v, 0.85, lineOf(text, lm.start(1)));
                return;
            }
        }
        Matcher m = Pattern.compile(
                "(?i)\\b((?:https?://|www\\.)[A-Za-z0-9\\-]+(?:\\.[A-Za-z0-9\\-]+)+(?:/[\\w./?=&%#\\-]*)?)")
                .matcher(text);
        if (m.find()) {
            String v = m.group(1).trim();
            if (!v.contains("@")) {
                field(fields, "website", v, 0.80, lineOf(text, m.start(1)));
            }
        }
    }

    // ------------------------------------------------- business

    /** Industry / activity code (NIC / NAICS / SIC / ISIC) after a recognised label. */
    private void industryCode(Map<String, Object> fields, String text) {
        labelled(fields, text, "industryCode",
                "\\b(?:NIC(?:[- ]?2008)?(?:\\s+code)?|NAICS(?:\\s+code)?|SIC(?:\\s+code)?"
                        + "|ISIC(?:\\s+code)?|industry\\s+code)\\b",
                "[0-9]{2,6}", 0.85);
    }

    // ------------------------------------------------- people

    /** Directors — captures the tail of a "directors" line and splits it into names. */
    private void directors(Map<String, Object> fields, String text) {
        Matcher m = Pattern.compile(
                "(?i)(?:names?\\s+of\\s+(?:the\\s+)?directors?|directors?|promoters?)\\s*[:\\-]\\s*([^\\r\\n]+)")
                .matcher(text);
        if (m.find()) {
            String raw = m.group(1).trim();
            List<String> names = new ArrayList<>();
            for (String part : raw.split("\\s*(?:,|;|/|\\band\\b|&)\\s*")) {
                String n = part.trim();
                // Keep only plausible names (avoid a trailing "and" fragment or a stray number).
                if (n.length() >= 2 && n.length() <= 80 && n.matches(".*[A-Za-z].*")) {
                    names.add(n);
                }
            }
            if (!names.isEmpty()) {
                field(fields, "directors", names, 0.82, lineOf(text, m.start()));
            }
        }
    }

    /**
     * Key persons — a list of {@code {personType, name, designation, din}} entries. Built from any
     * line carrying a DIN and/or a designation keyword, then enriched with the plain director names
     * already parsed (so the People tab is populated whenever directors or officers appear). Purely
     * additive to the typed {@code directors} list.
     */
    private void keyPersons(Map<String, Object> fields, String text) {
        Pattern dinPat = Pattern.compile("(?i)\\bDIN\\s*[:\\-]?\\s*([0-9]{8})\\b");
        Pattern desigPat = Pattern.compile("(?i)\\b(" + DESIGNATIONS + ")\\b");
        Pattern namePat = Pattern.compile("([A-Z][a-zA-Z'\\-]+(?:\\s+[A-Z][a-zA-Z'\\-]+){1,3})");

        List<Map<String, Object>> persons = new ArrayList<>();
        String[] lines = text.split("\\r?\\n");
        int firstLine = -1;
        for (int i = 0; i < lines.length; i++) {
            String line = lines[i];
            Matcher dm = dinPat.matcher(line);
            Matcher gm = desigPat.matcher(line);
            boolean hasDin = dm.find();
            boolean hasDesig = gm.find();
            if (!hasDin && !hasDesig) {
                continue;
            }
            // Strip identifiers / designations / titles so the leftover text is the person's name.
            String cleaned = line
                    .replaceAll("(?i)\\bDIN\\s*[:\\-]?\\s*[0-9]{8}\\b", " ")
                    .replaceAll("(?i)\\b(?:" + DESIGNATIONS + ")\\b", " ")
                    .replaceAll("(?i)\\b(?:name|designation|din|mr|mrs|ms|dr|shri|smt|sri)\\b\\s*[:\\-]?", " ");
            Matcher nm = namePat.matcher(cleaned);
            if (!nm.find()) {
                continue;   // need a plausible name to make the entry useful
            }
            String personName = nm.group(1).trim();
            String desig = hasDesig ? gm.group(1) : null;
            Map<String, Object> p = new LinkedHashMap<>();
            p.put("personType", classifyPersonType(desig));
            p.put("name", personName);
            p.put("designation", desig);
            p.put("din", hasDin ? dm.group(1) : null);
            p.put("sourceLine", i + 1);
            persons.add(p);
            if (firstLine < 0) {
                firstLine = i + 1;
            }
        }

        // Enrich with plain director names (no designation / DIN) not already present.
        List<String> dirs = directorsOf(fields.get("directors"));
        for (String dn : dirs) {
            boolean present = false;
            for (Map<String, Object> p : persons) {
                if (dn.equalsIgnoreCase(String.valueOf(p.get("name")))) {
                    present = true;
                    break;
                }
            }
            if (present) {
                continue;
            }
            Map<String, Object> p = new LinkedHashMap<>();
            p.put("personType", "DIRECTOR");
            p.put("name", dn);
            p.put("designation", null);
            p.put("din", null);
            p.put("sourceLine", lineFromCell(fields.get("directors")));
            persons.add(p);
        }

        if (!persons.isEmpty()) {
            int line = firstLine > 0 ? firstLine : lineFromCell(fields.get("directors"));
            field(fields, "keyPersons", persons, 0.80, line);
        }
    }

    /** Statutory auditor — a person name and/or an audit firm, from an "Auditor" line. */
    private void auditor(Map<String, Object> fields, String text) {
        // An explicit firm label wins for the firm slot.
        Matcher fm = Pattern.compile(
                "(?i)(?:statutory\\s+audit(?:or)?\\s+firm|audit(?:or)?\\s+firm|audit\\s+firm)\\s*[:\\-]\\s*([^\\r\\n]+)")
                .matcher(text);
        if (fm.find()) {
            String v = clip(fm.group(1));
            if (looksLikeNameOrFirm(v)) {
                field(fields, "auditorFirm", v, 0.82, lineOf(text, fm.start(1)));
            }
        }
        // A general "Auditor: X" line → firm vs person by firm indicators.
        Matcher m = Pattern.compile("(?i)(?:statutory\\s+auditors?|auditors?)\\s*[:\\-]\\s*([^\\r\\n]+)").matcher(text);
        if (m.find()) {
            String v = clip(m.group(1));
            if (looksLikeNameOrFirm(v)) {
                boolean firmLike = Pattern.compile(
                        "(?i)(?:\\bM/s\\b|&\\s*co\\b|and\\s+co\\b|associates|chartered\\s+accountants|\\bLLP\\b|\\bco\\.)")
                        .matcher(v).find();
                String key = firmLike ? "auditorFirm" : "statutoryAuditorName";
                if (!fields.containsKey(key)) {
                    field(fields, key, v, 0.80, lineOf(text, m.start(1)));
                }
            }
        }
    }

    /** Maps a designation keyword onto a coarse person-type bucket (default DIRECTOR). */
    private static String classifyPersonType(String desig) {
        if (desig == null) {
            return "DIRECTOR";
        }
        String d = desig.toLowerCase(Locale.ROOT);
        if (d.contains("partner")) {
            return "PARTNER";
        }
        if (d.contains("secretary")) {
            return "COMPANY_SECRETARY";
        }
        if (d.contains("chief") || d.equals("ceo") || d.equals("cfo") || d.contains("manager")) {
            return "KMP";
        }
        if (d.contains("proprietor")) {
            return "PROPRIETOR";
        }
        if (d.contains("karta")) {
            return "KARTA";
        }
        return "DIRECTOR";   // director / chairman / chairperson / ...
    }

    // ------------------------------------------------- generic label / token helpers

    /**
     * Case-insensitive LABEL followed by a strict, case-sensitive TOKEN; emits the token verbatim.
     * Returns whether a value was emitted.
     */
    private boolean labelled(Map<String, Object> fields, String text, String key,
                             String labelRegex, String tokenRegex, double conf) {
        Matcher m = Pattern.compile("(?i:" + labelRegex + ")\\s*[:\\-]?\\s*(" + tokenRegex + ")").matcher(text);
        if (m.find()) {
            field(fields, key, m.group(1).trim(), conf, lineOf(text, m.start(1)));
            return true;
        }
        return false;
    }

    /**
     * A strict, case-sensitive standalone TOKEN anywhere in the text (used as a conservative
     * fallback). No-op when the key is already populated. Returns whether a value was emitted.
     */
    private boolean standalone(Map<String, Object> fields, String text, String key,
                               String tokenRegex, double conf) {
        if (fields.containsKey(key)) {
            return false;
        }
        Matcher m = Pattern.compile("\\b(" + tokenRegex + ")\\b").matcher(text);
        if (m.find()) {
            field(fields, key, m.group(1).trim(), conf, lineOf(text, m.start(1)));
            return true;
        }
        return false;
    }

    /** Captures the remainder of the line after {@code <label>[:-]} (trimmed + capped). */
    private void lineTail(Map<String, Object> fields, String text, String key, String labelRegex, double conf) {
        Matcher m = Pattern.compile("(?i)" + labelRegex + "\\s*[:\\-]\\s*([^\\r\\n]+)").matcher(text);
        if (m.find()) {
            String v = clip(m.group(1));
            if (!v.isBlank()) {
                field(fields, key, v, conf, lineOf(text, m.start()));
            }
        }
    }

    private void field(Map<String, Object> fields, String key, Object value, double confidence, int sourceLine) {
        Map<String, Object> cell = new LinkedHashMap<>();
        cell.put("value", value);
        cell.put("confidence", confidence);
        cell.put("sourceLine", sourceLine);
        fields.put(key, cell);
    }

    /** Trim + cap a captured line tail at 200 chars. */
    private static String clip(String s) {
        String v = s == null ? "" : s.trim();
        return v.length() > 200 ? v.substring(0, 200).trim() : v;
    }

    /** Whole-word (case-insensitive already-lowered) presence test. */
    private static boolean word(String lc, String w) {
        return Pattern.compile("\\b" + w + "\\b").matcher(lc).find();
    }

    /** A captured tail is a usable name/firm only if it opens with a title, "M/s", or a capital. */
    private static boolean looksLikeNameOrFirm(String v) {
        return v != null && v.matches("(?is)^(?:M/s\\b|Mr\\b|Mrs\\b|Ms\\b|Dr\\b|[A-Z]).*");
    }

    /** 1-based line number of a char offset in {@code text}. */
    private static int lineOf(String text, int offset) {
        int line = 1;
        int end = Math.min(offset, text.length());
        for (int i = 0; i < end; i++) {
            if (text.charAt(i) == '\n') {
                line++;
            }
        }
        return line;
    }

    /** Reads the {@code sourceLine} out of a stored {@code {value,confidence,sourceLine}} cell. */
    private static int lineFromCell(Object cell) {
        if (cell instanceof Map<?, ?> m && m.get("sourceLine") instanceof Number n) {
            return n.intValue();
        }
        return 1;
    }

    // ------------------------------------------------- convenience accessors over the field map

    @SuppressWarnings("unchecked")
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

    @SuppressWarnings("unchecked")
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
