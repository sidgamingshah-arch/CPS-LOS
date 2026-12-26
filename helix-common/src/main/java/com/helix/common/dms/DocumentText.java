package com.helix.common.dms;

import org.apache.pdfbox.Loader;
import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.text.PDFTextStripper;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * The document text path every service shares (E1 / F1): PDFBox over a PDF's embedded text, UTF-8 for a
 * text file. It is the core of origination-service's {@code TextExtractionService} (which adds the config-gated
 * OCR providers on top and delegates its PDF strip and its "is this text?" test here), so the document integrity
 * checks and the policy library read a document exactly as doc-intelligence does.
 *
 * <p>Fail-soft and honest: nothing here throws, and a document with no readable text yields an empty result with a
 * note — never fabricated text. A scanned / image-only PDF strips to blank; that is reported as such
 * ({@link Pages#scanned()}), because only the OCR path can read it.</p>
 */
public final class DocumentText {

    private DocumentText() {
    }

    /** The whole text of a PDF: {@code text} null when it could not be parsed (with {@code note}). */
    public record Pdf(String text, int pageCount, String note) {
    }

    /** A document's text page by page. {@code pages} is empty when nothing readable was found. */
    public record Pages(List<String> pages, String method, String note, boolean scanned) {
        public boolean hasText() {
            return pages.stream().anyMatch(p -> p != null && !p.isBlank());
        }

        public String joined() {
            return String.join("\n\f\n", pages);
        }
    }

    /** True for a PDF by declared type, file name or the {@code %PDF-} magic. */
    public static boolean isPdf(String fileName, String contentType, byte[] bytes) {
        String name = fileName == null ? "" : fileName.toLowerCase(Locale.ROOT);
        String ct = contentType == null ? "" : contentType.toLowerCase(Locale.ROOT);
        return ct.contains("pdf") || name.endsWith(".pdf") || startsWithPdfMagic(bytes);
    }

    /**
     * True when the bytes carry a PDF the platform reads as one: the {@code %PDF-} magic in the first 1024 bytes, or —
     * for a file declared a PDF by name or content type — the magic anywhere in the bytes (a declared PDF goes to
     * PDFBox, whose header scan accepts a header after other bytes). Used by the integrity check for an image whose
     * bytes also hold a PDF (U5 lane f).
     */
    public static boolean carriesPdf(String fileName, String contentType, byte[] bytes) {
        if (startsWithPdfMagic(bytes)) return true;
        String name = fileName == null ? "" : fileName.toLowerCase(Locale.ROOT);
        String ct = contentType == null ? "" : contentType.toLowerCase(Locale.ROOT);
        return (ct.contains("pdf") || name.endsWith(".pdf")) && containsPdfMagic(bytes);
    }

    private static boolean containsPdfMagic(byte[] b) {
        if (b == null) return false;
        for (int i = 0; i + 5 <= b.length; i++) {
            if (b[i] == '%' && b[i + 1] == 'P' && b[i + 2] == 'D' && b[i + 3] == 'F' && b[i + 4] == '-') return true;
        }
        return false;
    }

    static boolean startsWithPdfMagic(byte[] b) {
        if (b == null || b.length < 5) return false;
        int lim = Math.min(b.length - 5, 1024);
        for (int i = 0; i <= lim; i++) {
            if (b[i] == '%' && b[i + 1] == 'P' && b[i + 2] == 'D' && b[i + 3] == 'F' && b[i + 4] == '-') return true;
        }
        return false;
    }

    /** True for a text file by declared type or file name. */
    public static boolean isText(String fileName, String contentType) {
        String name = fileName == null ? "" : fileName.toLowerCase(Locale.ROOT);
        String ct = contentType == null ? "" : contentType.toLowerCase(Locale.ROOT);
        return ct.startsWith("text/") || ct.contains("csv") || ct.contains("plain")
                || name.endsWith(".txt") || name.endsWith(".csv") || name.endsWith(".md");
    }

    /** PDFBox over the whole document (origination's PDF path). */
    public static Pdf pdf(byte[] bytes) {
        try (PDDocument doc = Loader.loadPDF(bytes)) {
            int pages = doc.getNumberOfPages();
            String text = new PDFTextStripper().getText(doc);
            return new Pdf(text == null ? "" : text, pages, null);
        } catch (Exception e) {
            return new Pdf(null, 0, "Could not parse the PDF (" + e.getMessage() + "); no text extracted.");
        }
    }

    /**
     * The document's text page by page: a PDF one entry per page (PDFBox), a text file split on form feeds
     * (one page when it has none), anything else nothing. {@code maxChars} caps the total kept.
     */
    public static Pages pages(String fileName, String contentType, byte[] bytes, int maxChars) {
        if (bytes == null || bytes.length == 0) {
            return new Pages(List.of(), "EMPTY", "No bytes to read", false);
        }
        if (isPdf(fileName, contentType, bytes)) {
            try (PDDocument doc = Loader.loadPDF(bytes)) {
                int n = doc.getNumberOfPages();
                List<String> out = new ArrayList<>();
                int total = 0;
                PDFTextStripper stripper = new PDFTextStripper();
                for (int p = 1; p <= n; p++) {
                    stripper.setStartPage(p);
                    stripper.setEndPage(p);
                    String t = stripper.getText(doc);
                    t = t == null ? "" : t;
                    if (total + t.length() > maxChars) {
                        t = t.substring(0, Math.max(0, maxChars - total));
                    }
                    total += t.length();
                    out.add(t);
                    if (total >= maxChars) break;
                }
                boolean any = out.stream().anyMatch(s -> !s.isBlank());
                return new Pages(any ? out : List.of(), "PDFBOX",
                        any ? null : "The PDF holds no embedded text (a scanned or image-only document); only OCR can read it",
                        !any && n > 0);
            } catch (Exception e) {
                return new Pages(List.of(), "PDFBOX", "Could not parse the PDF (" + e.getMessage() + "); no text read", false);
            }
        }
        String decoded = new String(bytes, StandardCharsets.UTF_8);
        if (isText(fileName, contentType) || looksTextual(decoded)) {
            if (decoded.length() > maxChars) decoded = decoded.substring(0, maxChars);
            List<String> out = new ArrayList<>();
            for (String part : decoded.split("\f")) out.add(part);
            boolean any = out.stream().anyMatch(s -> !s.isBlank());
            return new Pages(any ? out : List.of(), "TEXT", any ? null : "The text file is empty", false);
        }
        return new Pages(List.of(), "UNSUPPORTED",
                "No text path for content type " + (contentType == null ? "unknown" : contentType), false);
    }

    /** Heuristic: treat a decode as textual when it has no NUL and is mostly printable. */
    public static boolean looksTextual(String s) {
        if (s == null || s.isEmpty() || s.indexOf('\0') >= 0) {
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
}
