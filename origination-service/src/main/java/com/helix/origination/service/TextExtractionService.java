package com.helix.origination.service;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Real text extraction from an uploaded document's actual bytes. This is the honest counterpart
 * to the old filename-only path: the returned text is what the document really contains, so
 * downstream doc-intelligence can derive its extraction fields FROM the document rather than from
 * a content-agnostic template.
 *
 * <ul>
 *   <li><b>PDF</b> — PDFBox {@link PDFTextStripper} over the raw bytes (pure Java, in-container,
 *       no native dependency). A born-digital / text PDF yields its embedded text (method
 *       {@code PDFBOX}); a scanned / image-only PDF strips to blank and falls through to the
 *       configured OCR provider.</li>
 *   <li><b>text / csv / plain</b> — decoded as UTF-8 (method {@code TEXT}).</li>
 *   <li><b>image</b> — the configured OCR provider.</li>
 * </ul>
 *
 * <p>The OCR provider is config-gated via {@code helix.ocr.provider} (default {@code none}). It is
 * a deploy-time choice, never a code branch per document. Everything here is <b>fail-soft</b>: no
 * extraction path ever throws — on any error it returns empty text plus a human-readable note and
 * logs a warning, so a bad upload degrades gracefully instead of breaking the upload transaction.
 * This service computes NO credit figure; it only surfaces text for the advisory extraction path.</p>
 */
@Service
public class TextExtractionService {

    private static final Logger log = LoggerFactory.getLogger(TextExtractionService.class);

    /** Cap the returned text so a pathological document can never bloat the DB row / a prompt. */
    static final int MAX_TEXT_CHARS = 40_000;

    /**
     * Extraction outcome: the real text, page count, the method used, whether OCR ran, a note, and (U2c) the governed
     * tesseract languages a run passed as {@code -l} ({@code "eng+hin@v<version>"}; null when none was passed).
     */
    public record ExtractedText(String text, int pageCount, String method, boolean ocrUsed, String note,
                                String ocrLanguages) {
        public ExtractedText(String text, int pageCount, String method, boolean ocrUsed, String note) {
            this(text, pageCount, method, ocrUsed, note, null);
        }
    }

    /** OCR provider selected at deploy time: {@code none} (default) | {@code tesseract} | {@code http}. */
    @Value("${helix.ocr.provider:none}")
    private String ocrProvider;

    /** For the {@code http} provider: the endpoint that accepts the raw bytes and returns text. */
    @Value("${helix.ocr.http.url:}")
    private String ocrHttpUrl;

    /** For the {@code tesseract} provider: the CLI binary name / path. */
    @Value("${helix.ocr.tesseract.cmd:tesseract}")
    private String tesseractCmd;

    /** E3: keep the spacing between a scanned table's cells (tesseract preserve_interword_spaces). */
    @Value("${helix.ocr.tesseract.preserve-layout:false}")
    private boolean tesseractPreserveLayout;

    /** U2c: the governed OCR_LANGUAGES read, once per tesseract extraction (absent = the command as before). */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private OcrLanguageReader ocrLanguageReader;

    /**
     * The governed egress allow-list (Theme C2): the {@code http} provider's host must be approved for the
     * OCR channel (boot {@code helix.llm.egress.ocr-allowed-hosts} or an approved {@code LLM_EGRESS_ALLOWLIST}
     * record) before a document's bytes leave.
     */
    private final com.helix.common.llm.LlmEgressPolicy egress;
    private final com.helix.common.audit.AuditService audit;

    public TextExtractionService(com.helix.common.llm.LlmEgressPolicy egress,
                                 com.helix.common.audit.AuditService audit) {
        this.egress = egress;
        this.audit = audit;
    }

    public ExtractedText extract(String fileName, String contentType, byte[] bytes) {
        if (bytes == null || bytes.length == 0) {
            return new ExtractedText("", 0, "EMPTY", false, "No bytes to extract");
        }
        String name = fileName == null ? "" : fileName.toLowerCase(Locale.ROOT);
        String ct = contentType == null ? "" : contentType.toLowerCase(Locale.ROOT);

        boolean isPdf = ct.contains("pdf") || name.endsWith(".pdf");
        boolean isText = ct.startsWith("text/") || ct.contains("csv") || ct.contains("plain")
                || name.endsWith(".txt") || name.endsWith(".csv");
        boolean isImage = ct.startsWith("image/") || name.endsWith(".png") || name.endsWith(".jpg")
                || name.endsWith(".jpeg") || name.endsWith(".tif") || name.endsWith(".tiff");

        if (isPdf) {
            return extractPdf(fileName, contentType, bytes);
        }
        if (isText) {
            String text = cap(new String(bytes, StandardCharsets.UTF_8));
            return new ExtractedText(text, 1, "TEXT", false,
                    text.isBlank() ? "Decoded as UTF-8 text but the content was empty" : null);
        }
        if (isImage) {
            return runOcr(bytes, "Image document (" + (contentType == null ? "?" : contentType) + ")");
        }
        // Unknown type: best-effort UTF-8 decode so a mislabelled text file still yields text; if the
        // bytes are clearly binary we return a graceful note rather than garbage.
        String decoded = new String(bytes, StandardCharsets.UTF_8);
        if (looksTextual(decoded)) {
            return new ExtractedText(cap(decoded), 1, "TEXT", false, null);
        }
        return new ExtractedText("", 0, "UNSUPPORTED", false,
                "Unsupported content type for text extraction (" + (contentType == null ? "unknown" : contentType)
                        + "); no embedded text read.");
    }

    private ExtractedText extractPdf(String fileName, String contentType, byte[] bytes) {
        // The shared PDF text path (helix-common DocumentText): the same PDFBox strip the document integrity
        // checks and the policy library read a document with.
        com.helix.common.dms.DocumentText.Pdf pdf = com.helix.common.dms.DocumentText.pdf(bytes);
        if (pdf.text() == null) {
            log.warn("PDFBox extraction failed for {} ({}): {}", fileName, contentType, pdf.note());
            return new ExtractedText("", 0, "PDFBOX", false, pdf.note());
        }
        if (!pdf.text().isBlank()) {
            return new ExtractedText(cap(pdf.text()), pdf.pageCount(), "PDFBOX", false, null);
        }
        // Blank strip => scanned / image-only PDF: fall through to the OCR provider.
        ExtractedText ocr = runOcr(bytes, "Scanned/image PDF (no embedded text)");
        return new ExtractedText(ocr.text(), pdf.pageCount(), ocr.method(), ocr.ocrUsed(), ocr.note(), ocr.ocrLanguages());
    }

    /**
     * Config-gated OCR. Fail-soft always: any missing config / process error / exception returns
     * empty text plus a note and logs a warning — it never throws.
     */
    private ExtractedText runOcr(byte[] bytes, String context) {
        String provider = ocrProvider == null ? "none" : ocrProvider.trim().toLowerCase(Locale.ROOT);
        switch (provider) {
            case "tesseract" -> {
                return runTesseract(bytes);
            }
            case "http" -> {
                return runHttpOcr(bytes);
            }
            default -> {
                return new ExtractedText("", 0, "OCR_NONE", false,
                        "No embedded text extracted; OCR provider not configured "
                                + "(set helix.ocr.provider=tesseract|http at deploy).");
            }
        }
    }

    private ExtractedText runTesseract(byte[] bytes) {
        // U2c: the governed language list, read before any temp file is written. A record that cannot be trusted
        // (unreadable, jurisdiction-scoped or more than one, invalid) runs no OCR and says why.
        com.helix.common.lang.OcrLanguages.Decision use = ocrLanguageReader == null ? null : ocrLanguageReader.read();
        if (use != null && !use.runsOcr()) {
            log.warn("Tesseract OCR not run: {}", use.reason());
            return new ExtractedText("", 0, "OCR_TESSERACT", false, use.reason());
        }
        String langs = use == null ? null : use.provenance();
        File in = null;
        File outBase = null;
        try {
            in = File.createTempFile("helix-ocr-", ".img");
            Files.write(in.toPath(), bytes);
            outBase = File.createTempFile("helix-ocr-out-", "");
            // tesseract writes <outBase>.txt
            // E3: preserve-layout keeps the runs of spaces between table cells (preserve_interword_spaces), so the page
            // view can read a scanned table's columns; off by default (the shipped output is unchanged).
            java.util.List<String> cmd = new java.util.ArrayList<>(java.util.List.of(tesseractCmd, in.getAbsolutePath(),
                    outBase.getAbsolutePath()));
            if (use != null) cmd.addAll(use.args());
            if (tesseractPreserveLayout) cmd.addAll(java.util.List.of("-c", "preserve_interword_spaces=1"));
            ProcessBuilder pb = new ProcessBuilder(cmd);
            pb.redirectErrorStream(true);
            Process p = pb.start();
            boolean done = p.waitFor(60, java.util.concurrent.TimeUnit.SECONDS);
            if (!done) {
                p.destroyForcibly();
                return new ExtractedText("", 0, "OCR_TESSERACT", true, "Tesseract timed out; no text extracted.", langs);
            }
            File txt = new File(outBase.getAbsolutePath() + ".txt");
            if (p.exitValue() != 0 || !txt.exists()) {
                return new ExtractedText("", 0, "OCR_TESSERACT", true,
                        "Tesseract returned no output (exit " + p.exitValue() + ").", langs);
            }
            String text = new String(Files.readAllBytes(txt.toPath()), StandardCharsets.UTF_8);
            Files.deleteIfExists(txt.toPath());
            return new ExtractedText(cap(text), text.isBlank() ? 0 : 1, "OCR_TESSERACT", true,
                    text.isBlank() ? "Tesseract found no text." : null, langs);
        } catch (Exception e) {
            log.warn("Tesseract OCR failed: {}", e.getMessage());
            return new ExtractedText("", 0, "OCR_TESSERACT", true,
                    "Tesseract OCR unavailable (" + e.getMessage() + "); no text extracted.", langs);
        } finally {
            deleteQuietly(in);
            deleteQuietly(outBase);
        }
    }

    private ExtractedText runHttpOcr(byte[] bytes) {
        if (ocrHttpUrl == null || ocrHttpUrl.isBlank()) {
            return new ExtractedText("", 0, "OCR_HTTP", true,
                    "helix.ocr.provider=http but helix.ocr.http.url is not set; no text extracted.");
        }
        // C2: no byte of the document leaves for a host the egress allow-list has not approved for OCR.
        com.helix.common.llm.LlmEgressPolicy.Decision d = egress == null ? null
                : egress.check(com.helix.common.llm.LlmEgressPolicy.Channel.OCR, ocrHttpUrl);
        if (d != null && !d.allowed()) {
            log.warn("HTTP OCR call refused: {}", d.reason());
            try {
                if (audit != null) {
                    Map<String, Object> detail = new LinkedHashMap<>();
                    detail.put("channel", "OCR");
                    detail.put("host", d.host());
                    detail.put("bytes", bytes.length);
                    detail.put("bytesSent", 0);
                    audit.engine("OCR_EGRESS_REFUSED", "AiSafety", d.host() == null ? "ocr" : d.host(),
                            "Refused an OCR call: " + d.reason(), detail);
                }
            } catch (Exception e) {
                log.warn("OCR egress audit failed: {}", e.getMessage());
            }
            return new ExtractedText("", 0, "OCR_HTTP", false,
                    "OCR endpoint refused by the egress allow-list: " + d.reason() + "; no text extracted.");
        }
        try {
            // ENG-03: HttpURLConnection, so the read timeout bounds the OCR text body too.
            String text = HelixRestClients.named("origination.ocr-http").urlConnection().noRedirects().noProxy()
                    .readDefault(java.time.Duration.ofSeconds(120))
                    .why("an OCR service reads every page of a scanned document before it answers")
                    .build(null).post()
                    .uri(ocrHttpUrl)
                    .header("Content-Type", "application/octet-stream")
                    .body(bytes)
                    .retrieve()
                    .body(String.class);
            String out = text == null ? "" : text;
            // E3: an OCR answer that states its own structure ({"pages":[{"text", "tables":[{"rows":[[…]]}]}]}) is kept
            // as text with its tables as tab-separated cells and its pages on form feeds, so the page view reads the
            // rows and columns the OCR layer gave — never re-flowed into a sentence, never invented.
            com.helix.common.dms.DocumentLayout.Layout ocrLayout = out.strip().startsWith("{")
                    ? com.helix.common.dms.DocumentLayout.fromOcrJson(out.strip()) : null;
            if (ocrLayout != null) {
                String structured = ocrText(ocrLayout);
                return new ExtractedText(cap(structured), ocrLayout.pages().size(), "OCR_HTTP", true,
                        structured.isBlank() ? "OCR provider returned no text." : null);
            }
            return new ExtractedText(cap(out), out.isBlank() ? 0 : 1, "OCR_HTTP", true,
                    out.isBlank() ? "OCR provider returned no text." : null);
        } catch (Exception e) {
            log.warn("HTTP OCR provider call failed ({}): {}", ocrHttpUrl, e.getMessage());
            return new ExtractedText("", 0, "OCR_HTTP", true,
                    "OCR provider call failed (" + UpstreamErrors.reason("OCR provider", e) + "); no text extracted.");
        }
    }

    /** An OCR layout as text: each page's paragraphs, then each table row as tab-separated cells; pages on form feeds. */
    static String ocrText(com.helix.common.dms.DocumentLayout.Layout layout) {
        StringBuilder b = new StringBuilder();
        for (com.helix.common.dms.DocumentLayout.Page p : layout.pages()) {
            if (b.length() > 0) b.append("\n\f\n");
            boolean first = true;
            for (com.helix.common.dms.DocumentLayout.Block blk : p.blocks()) {
                if (!first) b.append("\n\n");
                first = false;
                if (blk.isTable()) {
                    for (int i = 0; i < blk.rows().size(); i++) {
                        if (i > 0) b.append('\n');
                        b.append(String.join("\t", blk.rows().get(i)));
                    }
                } else {
                    b.append(blk.text());
                }
            }
        }
        return b.toString();
    }

    /** Heuristic: treat a decode as textual when it has no NUL and is mostly printable (the shared rule). */
    private static boolean looksTextual(String s) {
        return com.helix.common.dms.DocumentText.looksTextual(s);
    }

    private static String cap(String s) {
        if (s == null) {
            return "";
        }
        return s.length() > MAX_TEXT_CHARS ? s.substring(0, MAX_TEXT_CHARS) : s;
    }

    private static void deleteQuietly(File f) {
        if (f != null) {
            try {
                Files.deleteIfExists(f.toPath());
            } catch (Exception ignored) {
                // best-effort temp cleanup
            }
        }
    }
}
