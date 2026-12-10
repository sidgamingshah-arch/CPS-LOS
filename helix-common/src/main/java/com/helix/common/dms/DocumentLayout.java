package com.helix.common.dms;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.pdfbox.Loader;
import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.text.PDFTextStripper;
import org.apache.pdfbox.text.TextPosition;

import java.io.IOException;
import java.io.StringWriter;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * A document's text page by page WITH ITS STRUCTURE (E3): paragraphs and tables, each block numbered so a translation
 * or a cited answer can name "page 2, block 4" and be traced back to it.
 *
 * <p>Where the layer that read the document gives the structure, it is kept:</p>
 * <ul>
 *   <li><b>PDF</b> (PDFBox): each line is rebuilt from its glyph positions, and a horizontal gap wider than
 *       {@value #CELL_GAP_CHARS} average character widths starts a new cell. Consecutive lines with the same number of
 *       cells (two or more) are a table — rows and columns, never re-flowed into a sentence.</li>
 *   <li><b>OCR</b> (the {@code http} provider): a JSON answer that carries {@code pages[].tables[].rows} keeps its
 *       tables as given ({@link #fromOcrJson}); a plain-text answer is read like a text file.</li>
 *   <li><b>Text</b>: tab, pipe or a run of two or more spaces separate cells; form feeds separate pages.</li>
 * </ul>
 * <p>A poor scan the layer could not segment stays a paragraph — the structure is never invented. Deterministic and
 * fail-soft: nothing here throws, and no text that is not in the document is produced.</p>
 */
public final class DocumentLayout {

    /** A horizontal gap of more than this many average glyph widths separates two cells on a PDF line. */
    public static final double CELL_GAP_CHARS = 2.2;
    static final int MAX_PAGES = 60;

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Pattern CELL_SPLIT = Pattern.compile("\\t+|\\s*\\|\\s*|\\s{2,}");

    private DocumentLayout() {
    }

    /** One block of a page: a PARAGRAPH (text) or a TABLE (rows of cells; {@code text} the rows joined by " | "). */
    public record Block(String id, int page, int index, String kind, String text, List<List<String>> rows,
                        String structureSource) {
        public Map<String, Object> toMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", id);
            m.put("page", page);
            m.put("index", index);
            m.put("kind", kind);
            m.put("text", text);
            if (rows != null) {
                m.put("rows", rows);
                m.put("rowCount", rows.size());
                m.put("columnCount", rows.isEmpty() ? 0 : rows.get(0).size());
            }
            m.put("structureSource", structureSource);
            return m;
        }

        public boolean isTable() {
            return "TABLE".equals(kind);
        }
    }

    /** One page: its text as read (cells separated by two spaces / a tab) and its blocks. */
    public record Page(int page, String text, List<Block> blocks) {
    }

    /** The whole layout: pages, how they were read, and a note when nothing could be read. */
    public record Layout(List<Page> pages, String method, String note) {
        public boolean hasText() {
            return pages.stream().anyMatch(p -> p.text() != null && !p.text().isBlank());
        }

        public int tableCount() {
            return (int) pages.stream().flatMap(p -> p.blocks().stream()).filter(Block::isTable).count();
        }
    }

    // ------------------------------------------------------------------ entry points

    /** The layout of stored bytes: PDF by its glyph positions, text by its separators, anything else nothing. */
    public static Layout of(String fileName, String contentType, byte[] bytes) {
        if (bytes == null || bytes.length == 0) return new Layout(List.of(), "EMPTY", "No bytes to read");
        if (DocumentText.isPdf(fileName, contentType, bytes)) return fromPdf(bytes);
        String decoded = new String(bytes, StandardCharsets.UTF_8);
        if (DocumentText.isText(fileName, contentType) || DocumentText.looksTextual(decoded)) {
            String t = decoded.strip();
            if (t.startsWith("{") && t.contains("\"pages\"")) {
                Layout ocr = fromOcrJson(t);
                if (ocr != null) return ocr;
            }
            return fromText(decoded, "TEXT", "TEXT_DELIMITED");
        }
        return new Layout(List.of(), "UNSUPPORTED", "No layout path for content type "
                + (contentType == null ? "unknown" : contentType));
    }

    /** Plain text (a text file, or OCR text stored on the document): pages on form feeds, blocks by separators. */
    public static Layout fromText(String text, String method, String structureSource) {
        if (text == null || text.isBlank()) return new Layout(List.of(), method, "No text");
        List<Page> pages = new ArrayList<>();
        String[] parts = text.replace("\r", "").split("\f");
        for (int p = 0; p < parts.length && p < MAX_PAGES; p++) {
            pages.add(new Page(p + 1, parts[p], blocks(p + 1, parts[p], structureSource)));
        }
        return new Layout(pages, method, null);
    }

    /**
     * An OCR answer that states its own structure: {@code {"pages":[{"page":1,"text":"…","tables":[{"rows":[[…]]}]}]}}.
     * Each table is kept as given (structure source {@code OCR_LAYOUT}); the page text outside it becomes paragraphs.
     * {@code null} when the JSON does not have that shape (the caller reads it as text).
     */
    public static Layout fromOcrJson(String json) {
        try {
            JsonNode root = JSON.readTree(json);
            JsonNode ps = root.path("pages");
            if (!ps.isArray() || ps.isEmpty()) return null;
            List<Page> pages = new ArrayList<>();
            int n = 0;
            for (JsonNode pn : ps) {
                n++;
                int page = pn.path("page").isInt() ? pn.path("page").asInt() : n;
                String text = pn.path("text").asText("");
                List<Block> blocks = new ArrayList<>();
                int idx = 0;
                for (Block b : blocks(page, text, "TEXT_DELIMITED")) {
                    if (b.isTable()) continue; // the OCR layer's own tables below are the structure of record
                    blocks.add(renumber(b, ++idx));
                }
                for (JsonNode t : pn.path("tables")) {
                    List<List<String>> rows = new ArrayList<>();
                    for (JsonNode r : t.path("rows")) {
                        List<String> cells = new ArrayList<>();
                        for (JsonNode c : r) cells.add(c.asText("").strip());
                        if (!cells.isEmpty()) rows.add(cells);
                    }
                    if (!rows.isEmpty()) {
                        idx++;
                        blocks.add(new Block(blockId(page, idx), page, idx, "TABLE", tableText(rows), rows, "OCR_LAYOUT"));
                    }
                }
                pages.add(new Page(page, text, blocks));
            }
            return new Layout(pages, "OCR_LAYOUT", null);
        } catch (Exception e) {
            return null;
        }
    }

    /** A PDF by glyph position: cells from horizontal gaps, tables from aligned rows. */
    public static Layout fromPdf(byte[] bytes) {
        try (PDDocument doc = Loader.loadPDF(bytes)) {
            int n = Math.min(doc.getNumberOfPages(), MAX_PAGES);
            List<Page> pages = new ArrayList<>();
            for (int p = 1; p <= n; p++) {
                CellStripper s = new CellStripper();
                s.setStartPage(p);
                s.setEndPage(p);
                s.setSortByPosition(true);
                s.getText(doc);
                String text = String.join("\n", s.lines);
                pages.add(new Page(p, text, blocks(p, text, "PDF_LAYOUT")));
            }
            boolean any = pages.stream().anyMatch(pg -> !pg.text().isBlank());
            return new Layout(any ? pages : List.of(), "PDFBOX_LAYOUT",
                    any ? null : "The PDF holds no embedded text (a scanned or image-only document); only OCR can read it");
        } catch (Exception e) {
            return new Layout(List.of(), "PDFBOX_LAYOUT", "Could not parse the PDF (" + e.getMessage() + ")");
        }
    }

    // ------------------------------------------------------------------ blocks

    /**
     * A page's text into blocks. A run of two or more lines that each split into the SAME number (≥ 2) of cells is a
     * TABLE; everything else is a PARAGRAPH, broken at blank lines.
     */
    public static List<Block> blocks(int page, String text, String structureSource) {
        List<Block> out = new ArrayList<>();
        if (text == null) return out;
        String[] lines = text.replace("\r", "").split("\n");
        int i = 0;
        int idx = 0;
        StringBuilder para = new StringBuilder();
        while (i < lines.length) {
            String line = lines[i];
            List<String> cells = cells(line);
            if (cells.size() >= 2) {
                int j = i + 1;
                while (j < lines.length && cells(lines[j]).size() == cells.size()) j++;
                if (j - i >= 2) {
                    if (para.length() > 0) {
                        idx++;
                        out.add(paragraph(page, idx, para.toString(), structureSource));
                        para.setLength(0);
                    }
                    List<List<String>> rows = new ArrayList<>();
                    for (int k = i; k < j; k++) rows.add(cells(lines[k]));
                    idx++;
                    out.add(new Block(blockId(page, idx), page, idx, "TABLE", tableText(rows), rows, structureSource));
                    i = j;
                    continue;
                }
            }
            String l = line.strip();
            if (l.isEmpty()) {
                if (para.length() > 0) {
                    idx++;
                    out.add(paragraph(page, idx, para.toString(), structureSource));
                    para.setLength(0);
                }
            } else {
                if (para.length() > 0) para.append(' ');
                para.append(l.replaceAll("\\s{2,}", " "));
            }
            i++;
        }
        if (para.length() > 0) {
            idx++;
            out.add(paragraph(page, idx, para.toString(), structureSource));
        }
        return out;
    }

    /** A line's cells: split on tab, pipe or two-plus spaces; one cell when none of them is there. */
    static List<String> cells(String line) {
        List<String> out = new ArrayList<>();
        if (line == null) return out;
        String l = line.strip();
        if (l.isEmpty()) return out;
        if (l.startsWith("|")) l = l.substring(1);
        if (l.endsWith("|")) l = l.substring(0, l.length() - 1);
        for (String c : CELL_SPLIT.split(l.strip())) {
            String s = c.strip();
            if (!s.isEmpty()) out.add(s);
        }
        return out;
    }

    public static String tableText(List<List<String>> rows) {
        StringBuilder b = new StringBuilder();
        for (List<String> r : rows) {
            if (b.length() > 0) b.append('\n');
            b.append(String.join(" | ", r));
        }
        return b.toString();
    }

    private static Block paragraph(int page, int idx, String text, String structureSource) {
        return new Block(blockId(page, idx), page, idx, "PARAGRAPH", text, null,
                "PDF_LAYOUT".equals(structureSource) ? "PDF_TEXT" : "TEXT");
    }

    private static Block renumber(Block b, int idx) {
        return new Block(blockId(b.page(), idx), b.page(), idx, b.kind(), b.text(), b.rows(), b.structureSource());
    }

    public static String blockId(int page, int idx) {
        return "p" + page + ".b" + idx;
    }

    // ------------------------------------------------------------------ PDF lines with cells

    /**
     * PDFBox stripper that rebuilds each line from its words' positions: two spaces where the gap between two words is
     * wider than {@value #CELL_GAP_CHARS} average glyph widths (a cell boundary), one space otherwise; a blank line where
     * the vertical gap to the previous line is wider than two line heights (a paragraph boundary).
     */
    private static final class CellStripper extends PDFTextStripper {
        final List<String> lines = new ArrayList<>();
        private final List<double[]> words = new ArrayList<>();   // {startX, endX, avgWidth}
        private final List<String> wordText = new ArrayList<>();
        private double lineY = Double.NaN;
        private double lineH = 0;
        private double lastY = Double.NaN;
        private double lastH = 0;

        CellStripper() throws IOException {
            super();
        }

        @Override
        protected void writeString(String text, List<TextPosition> positions) throws IOException {
            if (positions == null || positions.isEmpty()) {
                if (text != null && !text.isBlank()) {
                    words.add(new double[]{Double.NaN, Double.NaN, 4.0});
                    wordText.add(text);
                }
                return;
            }
            double widthSum = 0;
            int widthN = 0;
            for (TextPosition tp : positions) {
                double w = tp.getWidthDirAdj();
                if (w > 0) {
                    widthSum += w;
                    widthN++;
                }
            }
            TextPosition first = positions.get(0);
            TextPosition last = positions.get(positions.size() - 1);
            words.add(new double[]{first.getXDirAdj(), last.getXDirAdj() + last.getWidthDirAdj(),
                    widthN == 0 ? 4.0 : widthSum / widthN});
            wordText.add(text == null ? "" : text);
            if (Double.isNaN(lineY)) {
                lineY = first.getYDirAdj();
                lineH = Math.max(Math.max(first.getFontSizeInPt(), first.getHeightDir()), 1.0);
            }
        }

        @Override
        protected void writeLineSeparator() {
            flush();
        }

        @Override
        protected void writeWordSeparator() {
            // spacing is rebuilt from the words' positions in flush()
        }

        @Override
        protected void writePageEnd() {
            flush();
        }

        private void flush() {
            if (words.isEmpty()) return;
            StringBuilder b = new StringBuilder();
            for (int i = 0; i < words.size(); i++) {
                if (i > 0) {
                    double[] prev = words.get(i - 1);
                    double[] cur = words.get(i);
                    double avg = Math.max(prev[2], cur[2]);
                    double gap = cur[0] - prev[1];
                    b.append(!Double.isNaN(gap) && gap > avg * CELL_GAP_CHARS ? "  " : " ");
                }
                b.append(wordText.get(i).strip());
            }
            if (!Double.isNaN(lastY) && !Double.isNaN(lineY)) {
                double h = Math.max(lastH, lineH);
                if (lineY - lastY > h * 2.0) lines.add("");
            }
            lines.add(b.toString().stripTrailing());
            lastY = lineY;
            lastH = lineH;
            lineY = Double.NaN;
            words.clear();
            wordText.clear();
        }

        @Override
        public String getText(PDDocument doc) throws IOException {
            StringWriter w = new StringWriter();
            writeText(doc, w);
            flush();
            return w.toString();
        }
    }
}
