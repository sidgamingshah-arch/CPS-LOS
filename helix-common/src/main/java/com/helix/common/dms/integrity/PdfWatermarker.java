package com.helix.common.dms.integrity;

import org.apache.pdfbox.Loader;
import org.apache.pdfbox.pdmodel.PDDocument;
import org.apache.pdfbox.pdmodel.PDPage;
import org.apache.pdfbox.pdmodel.PDPageContentStream;
import org.apache.pdfbox.pdmodel.common.PDRectangle;
import org.apache.pdfbox.pdmodel.font.PDType1Font;
import org.apache.pdfbox.pdmodel.font.Standard14Fonts;
import org.apache.pdfbox.pdmodel.graphics.state.PDExtendedGraphicsState;

import java.io.ByteArrayOutputStream;
import java.util.List;

/**
 * The uploader watermark on a DOWNLOADED COPY of a stored PDF (E1). The stored original is never touched — its
 * SHA-256 stays what it was at upload, and {@code /api/documents/{id}/verify} still proves it — the copy carries,
 * on every page, who uploaded the document and when, the reference it belongs to, the document number, who the copy
 * was issued to and when, and the first characters of the original's SHA-256. Only standard PDF fonts; text is
 * reduced to printable ASCII so any value renders.
 */
public final class PdfWatermarker {

    private PdfWatermarker() {
    }

    /** The copy's bytes, or an exception whose message says why the PDF could not be watermarked. */
    public static byte[] watermark(byte[] original, List<String> lines) throws Exception {
        try (PDDocument doc = Loader.loadPDF(original)) {
            if (doc.isEncrypted()) {
                throw new IllegalStateException("the PDF is encrypted and cannot be watermarked");
            }
            PDType1Font font = new PDType1Font(Standard14Fonts.FontName.HELVETICA);
            PDType1Font bold = new PDType1Font(Standard14Fonts.FontName.HELVETICA_BOLD);
            for (PDPage page : doc.getPages()) {
                PDRectangle box = page.getMediaBox();
                try (PDPageContentStream cs = new PDPageContentStream(doc, page, PDPageContentStream.AppendMode.APPEND,
                        false, true)) {   // uncompressed: the watermark line stays readable in the file itself
                    PDExtendedGraphicsState gs = new PDExtendedGraphicsState();
                    gs.setNonStrokingAlphaConstant(0.85f);
                    cs.setGraphicsStateParameters(gs);
                    // a light band at the foot of the page so the line is legible on any background
                    float bandH = 10f + 9f * lines.size();
                    cs.setNonStrokingColor(1f, 1f, 1f);
                    cs.addRect(box.getLowerLeftX(), box.getLowerLeftY(), box.getWidth(), bandH);
                    cs.fill();
                    cs.setNonStrokingColor(0.25f, 0.25f, 0.25f);
                    float y = box.getLowerLeftY() + bandH - 10f;
                    for (int i = 0; i < lines.size(); i++) {
                        cs.beginText();
                        cs.setFont(i == 0 ? bold : font, 7f);
                        cs.newLineAtOffset(box.getLowerLeftX() + 18f, y);
                        cs.showText(ascii(lines.get(i), 160));
                        cs.endText();
                        y -= 9f;
                    }
                    // a faint diagonal mark across the page
                    PDExtendedGraphicsState faint = new PDExtendedGraphicsState();
                    faint.setNonStrokingAlphaConstant(0.10f);
                    cs.setGraphicsStateParameters(faint);
                    cs.setNonStrokingColor(0.4f, 0.4f, 0.4f);
                    cs.beginText();
                    cs.setFont(bold, 28f);
                    double angle = Math.atan2(box.getHeight(), box.getWidth());
                    cs.setTextMatrix(new org.apache.pdfbox.util.Matrix((float) Math.cos(angle), (float) Math.sin(angle),
                            (float) -Math.sin(angle), (float) Math.cos(angle),
                            box.getLowerLeftX() + box.getWidth() * 0.15f, box.getLowerLeftY() + box.getHeight() * 0.2f));
                    cs.showText("CONTROLLED COPY - NOT THE ORIGINAL");
                    cs.endText();
                }
            }
            ByteArrayOutputStream out = new ByteArrayOutputStream(original.length + 4096);
            doc.save(out);
            return out.toByteArray();
        }
    }

    static String ascii(String s, int max) {
        if (s == null) return "";
        StringBuilder sb = new StringBuilder();
        for (char c : s.toCharArray()) {
            if (c >= 0x20 && c < 0x7f) sb.append(c);
            else if (Character.isWhitespace(c)) sb.append(' ');
            else sb.append('?');
            if (sb.length() >= max) break;
        }
        return sb.toString();
    }
}
