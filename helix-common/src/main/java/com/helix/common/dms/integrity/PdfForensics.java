package com.helix.common.dms.integrity;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.zip.Inflater;

/**
 * Tamper INDICATORS in a PDF's own bytes (E1). Reads the file as written — every revision, not only the last one a
 * viewer shows — so it sees what a re-save leaves behind:
 * <ul>
 *   <li><b>incremental updates</b>: more than one {@code %%EOF} (a linearised file's extra section discounted) —
 *       the file was changed after it was first saved; the objects each update added or redefined are listed;</li>
 *   <li><b>edited / overlaid text layers</b>: text drawn by a content stream that a LATER revision added; a white
 *       rectangle painted over content already drawn, with text drawn on top of it;</li>
 *   <li><b>image-only pages behind a text layer</b>: a page image with text drawn over it — invisible text (an OCR
 *       layer: what is searched is not what is seen) or visible text;</li>
 *   <li><b>metadata mismatches</b>: a modification date before the creation date or far after it, a producer that
 *       changed between revisions, an editing tool as producer, the XMP packet disagreeing with the Info
 *       dictionary;</li>
 *   <li><b>active content</b> (JavaScript, launch actions, embedded files) and encryption that blocks inspection.</li>
 * </ul>
 * <p>Every result is a finding with its evidence (offsets, object numbers, quoted values) for a person to look at —
 * never a verdict, and never a reason to block a document by itself. Pure Java (the stream filters it decodes are
 * FlateDecode and none); it never throws.</p>
 */
public final class PdfForensics {

    /** A modification date this far after the creation date is reported (the file was saved again later). */
    static final Duration MODIFIED_TOLERANCE = Duration.ofHours(24);

    /** Producers that are editing tools rather than the software that made the document. Lower case. */
    static final List<String> EDITOR_PRODUCERS = List.of("pdf-xchange", "phantompdf", "foxit pdf editor", "ilovepdf",
            "smallpdf", "sejda", "pdfescape", "nitro pro", "nitro pdf", "pdfelement", "pdf24", "acrobat pro",
            "pdf candy", "sodapdf", "soda pdf", "pdffiller", "dochub");

    private static final int MAX_OBJECTS = 20_000;
    private static final int MAX_STREAM_BYTES = 4 * 1024 * 1024;

    private static final Pattern OBJ = Pattern.compile("(?<![0-9])(\\d{1,7})\\s+(\\d{1,5})\\s+obj\\b");
    private static final Pattern EOF = Pattern.compile("%%EOF");
    private static final Pattern XOBJ_DICT = Pattern.compile("/XObject\\s*<<(.*?)>>", Pattern.DOTALL);
    private static final Pattern NAME_REF = Pattern.compile("/([A-Za-z0-9_.#-]+)\\s+(\\d+)\\s+\\d+\\s+R");
    private static final Pattern DO_OP = Pattern.compile("/([A-Za-z0-9_.#-]+)\\s+Do\\b");
    private static final Pattern WHITE_FILL = Pattern.compile("(?:(?<![0-9.])1(?:\\.0+)?\\s+1(?:\\.0+)?\\s+1(?:\\.0+)?\\s+rg|(?<![0-9.])1(?:\\.0+)?\\s+g)\\b");
    private static final Pattern RECT_FILL = Pattern.compile("\\bre\\s+(?:[^\\n]{0,40}?)\\bf\\*?\\b");
    private static final Pattern TEXT_SHOW = Pattern.compile("\\((?:\\\\.|[^\\\\)]){0,400}\\)\\s*Tj|\\[(?:[^\\]]{0,800})\\]\\s*TJ");
    private static final Pattern INVISIBLE = Pattern.compile("(?<![0-9.])3\\s+Tr\\b");
    private static final Pattern LITERAL = Pattern.compile("\\(((?:\\\\.|[^\\\\)]){0,400})\\)");

    private PdfForensics() {
    }

    /** What the analysis saw: the findings and a summary of the file's structure. */
    public record Report(List<IntegrityFindingDraft> findings, Map<String, Object> summary, String coverage) {
    }

    /** An object as written: number, generation, byte offset, revision it belongs to, its dictionary and stream. */
    private record PdfObject(int num, int gen, int offset, int revision, String dict, byte[] stream, boolean decoded) {
    }

    public static Report analyse(byte[] bytes) {
        List<IntegrityFindingDraft> out = new ArrayList<>();
        Map<String, Object> summary = new LinkedHashMap<>();
        if (bytes == null || bytes.length == 0) {
            return new Report(out, summary, "NOT_APPLICABLE");
        }
        String raw = new String(bytes, StandardCharsets.ISO_8859_1);
        try {
            // ---- revisions
            List<Integer> eofs = new ArrayList<>();
            Matcher em = EOF.matcher(raw);
            while (em.find()) eofs.add(em.start());
            boolean linearized = raw.substring(0, Math.min(raw.length(), 2048)).contains("/Linearized");
            int revisions = Math.max(1, eofs.size() - (linearized && eofs.size() > 1 ? 1 : 0));
            int originalEnd = eofs.isEmpty() ? raw.length() : eofs.get(linearized && eofs.size() > 1 ? 1 : 0);
            summary.put("revisions", revisions);
            summary.put("linearized", linearized);
            summary.put("eofOffsets", eofs);
            summary.put("sizeBytes", bytes.length);

            // ---- objects (every revision's)
            List<PdfObject> objects = objects(raw, bytes, eofs, linearized);
            summary.put("objects", objects.size());
            boolean encrypted = raw.contains("/Encrypt");
            summary.put("encrypted", encrypted);
            boolean signed = raw.contains("/ByteRange") && (raw.contains("/Sig") || raw.contains("/DocTimeStamp"));
            summary.put("digitallySigned", signed);

            if (revisions > 1) {
                Map<Integer, List<Integer>> added = new TreeMap<>();
                Set<Integer> redefined = new LinkedHashSet<>();
                Set<Integer> seenInOriginal = new LinkedHashSet<>();
                for (PdfObject o : objects) if (o.revision() == 0) seenInOriginal.add(o.num());
                for (PdfObject o : objects) {
                    if (o.revision() > 0) {
                        added.computeIfAbsent(o.revision(), k -> new ArrayList<>()).add(o.num());
                        if (seenInOriginal.contains(o.num())) redefined.add(o.num());
                    }
                }
                Map<String, Object> ev = new LinkedHashMap<>();
                ev.put("revisions", revisions);
                ev.put("incrementalUpdates", revisions - 1);
                ev.put("originalEndsAtByte", originalEnd);
                ev.put("bytesAppendedAfterOriginal", Math.max(0, bytes.length - originalEnd - 5));
                ev.put("objectsAddedPerUpdate", added.entrySet().stream()
                        .map(e -> "update " + e.getKey() + ": objects " + first(e.getValue(), 12)).toList());
                ev.put("objectsRedefined", first(new ArrayList<>(redefined), 20));
                ev.put("digitallySigned", signed);
                out.add(IntegrityFindingDraft.of("TAMPER", "PDF_INCREMENTAL_UPDATE", "WARN",
                        "The PDF was changed after it was first saved: " + (revisions - 1) + " incremental update(s) "
                                + "follow the original" + (signed ? " (a signed PDF adds one per signature — check what each changed)" : ""),
                        ev));
            }

            // ---- image objects and the names that draw them
            Set<Integer> imageObjects = new LinkedHashSet<>();
            for (PdfObject o : objects) {
                if (o.dict().contains("/Subtype") && o.dict().matches("(?s).*?/Subtype\\s*/Image\\b.*")) imageObjects.add(o.num());
            }
            Set<String> imageNames = new LinkedHashSet<>();
            for (PdfObject o : objects) {
                Matcher xm = XOBJ_DICT.matcher(o.dict());
                while (xm.find()) {
                    Matcher nr = NAME_REF.matcher(xm.group(1));
                    while (nr.find()) {
                        if (imageObjects.contains(Integer.parseInt(nr.group(2)))) imageNames.add(nr.group(1));
                    }
                }
            }

            // ---- content streams
            List<Map<String, Object>> addedText = new ArrayList<>();
            List<Map<String, Object>> whiteout = new ArrayList<>();
            List<Map<String, Object>> overImageInvisible = new ArrayList<>();
            List<Map<String, Object>> overImageVisible = new ArrayList<>();
            int undecodable = 0;
            for (PdfObject o : objects) {
                if (o.stream() == null) continue;
                if (!o.decoded()) {
                    undecodable++;
                    continue;
                }
                String d = o.dict();
                if (d.matches("(?s).*?/Subtype\\s*/Image\\b.*") || d.contains("/ObjStm") || d.contains("/XRef")
                        || d.contains("/Metadata") || d.matches("(?s).*?/Type\\s*/Metadata\\b.*")) {
                    continue;
                }
                String cs = new String(o.stream(), StandardCharsets.ISO_8859_1);
                boolean hasText = cs.contains("BT") && TEXT_SHOW.matcher(cs).find();
                if (!hasText) continue;
                String sample = sampleText(cs);
                if (o.revision() > 0) {
                    Map<String, Object> ev = new LinkedHashMap<>();
                    ev.put("object", o.num() + " " + o.gen() + " obj");
                    ev.put("update", o.revision());
                    ev.put("byteOffset", o.offset());
                    ev.put("textDrawn", sample);
                    addedText.add(ev);
                }
                int firstText = firstIndex(TEXT_SHOW, cs);
                int firstImage = firstIndex(DO_OP, cs);
                int firstDraw = firstText < 0 ? firstImage : firstImage < 0 ? firstText : Math.min(firstText, firstImage);
                int lastText = lastIndex(TEXT_SHOW, cs);
                Matcher wf = WHITE_FILL.matcher(cs);
                Matcher rf = RECT_FILL.matcher(cs);
                int candidates = 0;
                while (wf.find() && candidates++ < 200) {
                    int at = wf.start();
                    boolean filledRect = rf.find(at) && rf.start() - at < 200;
                    // over content this stream drew earlier — or, for a stream an incremental update added, over
                    // the original page it is drawn on top of
                    boolean coversEarlier = (firstDraw >= 0 && firstDraw < at) || o.revision() > 0;
                    boolean textAfter = lastText > at;
                    if (filledRect && coversEarlier && textAfter) {
                        Map<String, Object> ev = new LinkedHashMap<>();
                        ev.put("object", o.num() + " " + o.gen() + " obj");
                        ev.put("update", o.revision());
                        ev.put("whiteRectangleAtStreamOffset", at);
                        ev.put("firstTextAtStreamOffset", firstText);
                        ev.put("textDrawnOnTop", sampleText(cs.substring(at)));
                        whiteout.add(ev);
                        break;
                    }
                }
                Matcher dm = DO_OP.matcher(cs);
                boolean drawsImage = false;
                String imageName = null;
                while (dm.find()) {
                    if (imageNames.contains(dm.group(1)) || (imageNames.isEmpty() && !imageObjects.isEmpty())) {
                        drawsImage = true;
                        imageName = dm.group(1);
                        break;
                    }
                }
                if (drawsImage) {
                    Map<String, Object> ev = new LinkedHashMap<>();
                    ev.put("object", o.num() + " " + o.gen() + " obj");
                    ev.put("image", imageName);
                    ev.put("textDrawn", sample);
                    if (INVISIBLE.matcher(cs).find()) overImageInvisible.add(ev);
                    else overImageVisible.add(ev);
                }
            }
            summary.put("imageObjects", imageObjects.size());
            if (!addedText.isEmpty()) {
                out.add(IntegrityFindingDraft.of("TAMPER", "PDF_TEXT_ADDED_IN_UPDATE", "WARN",
                        "Text on the document was drawn by content an incremental update added after the original was saved",
                        Map.of("streams", first(addedText, 8))));
            }
            if (!whiteout.isEmpty()) {
                out.add(IntegrityFindingDraft.of("TAMPER", "PDF_TEXT_OVER_WHITEOUT", "WARN",
                        "A white rectangle is painted over content already drawn, with text drawn on top of it "
                                + "(the pattern of covering text and typing over it)",
                        Map.of("streams", first(whiteout, 8))));
            }
            if (!overImageVisible.isEmpty()) {
                out.add(IntegrityFindingDraft.of("TAMPER", "PDF_VISIBLE_TEXT_OVER_PAGE_IMAGE", "WARN",
                        "Visible text is drawn over a page image: what reads as typed text sits on a picture of the page",
                        Map.of("streams", first(overImageVisible, 8))));
            }
            if (!overImageInvisible.isEmpty()) {
                out.add(IntegrityFindingDraft.of("TAMPER", "PDF_IMAGE_PAGE_BEHIND_TEXT_LAYER", "INFO",
                        "A page is an image behind an invisible text layer (an OCR layer): the text read and searched "
                                + "is not necessarily what the image shows",
                        Map.of("streams", first(overImageInvisible, 8))));
            }

            // ---- metadata (Info dictionaries of every revision, and the XMP packet)
            List<Map<String, Object>> infos = infoDicts(objects, raw);
            summary.put("infoDictionaries", infos.size());
            metadataFindings(infos, raw, objects, out, summary);

            // ---- active content and encryption
            List<String> active = new ArrayList<>();
            for (String k : List.of("/JavaScript", "/JS ", "/JS(", "/Launch", "/EmbeddedFile", "/RichMedia", "/SubmitForm")) {
                if (raw.contains(k) || objects.stream().anyMatch(o -> o.decoded() && o.stream() != null && o.dict().contains("/ObjStm")
                        && new String(o.stream(), StandardCharsets.ISO_8859_1).contains(k))) {
                    active.add(k.trim().replace("(", ""));
                }
            }
            if (!active.isEmpty()) {
                out.add(IntegrityFindingDraft.of("MALWARE", "PDF_ACTIVE_CONTENT", "WARN",
                        "The PDF carries active content (" + String.join(", ", new LinkedHashSet<>(active)) + "), which a "
                                + "credit document does not need", Map.of("markers", new ArrayList<>(new LinkedHashSet<>(active)))));
            }
            String coverage = "FULL";
            if (encrypted) {
                out.add(IntegrityFindingDraft.of("CHECK", "PDF_ENCRYPTED", "INFO",
                        "The PDF is encrypted: its content streams could not be inspected, so the text-layer checks did not run",
                        Map.of("encrypted", true)));
                coverage = "PARTIAL";
            } else if (undecodable > 0) {
                summary.put("streamsNotInspected", undecodable);
                coverage = "PARTIAL";
            }
            return new Report(out, summary, coverage);
        } catch (RuntimeException e) {
            out.add(IntegrityFindingDraft.of("CHECK", "INTEGRITY_CHECK_INCOMPLETE", "INFO",
                    "The PDF could not be fully inspected; the tamper checks are incomplete",
                    Map.of("reason", String.valueOf(e.getMessage()))));
            return new Report(out, summary, "INCOMPLETE");
        }
    }

    // ------------------------------------------------------------------ objects

    private static List<PdfObject> objects(String raw, byte[] bytes, List<Integer> eofs, boolean linearized) {
        List<PdfObject> out = new ArrayList<>();
        Matcher m = OBJ.matcher(raw);
        List<int[]> heads = new ArrayList<>();
        while (m.find() && heads.size() < MAX_OBJECTS) {
            heads.add(new int[]{m.start(), m.end(), Integer.parseInt(m.group(1)), Integer.parseInt(m.group(2))});
        }
        // The first %%EOF of a linearised file closes only its first-page section: revision 0 ends at the second.
        List<Integer> boundaries = new ArrayList<>(eofs);
        if (linearized && boundaries.size() > 1) boundaries.remove(0);
        for (int i = 0; i < heads.size(); i++) {
            int[] h = heads.get(i);
            int bodyEnd = i + 1 < heads.size() ? heads.get(i + 1)[0] : raw.length();
            int endobj = raw.indexOf("endobj", h[1]);
            if (endobj < 0 || endobj > bodyEnd) endobj = bodyEnd;
            String body = raw.substring(h[1], endobj);
            int rev = 0;
            for (int b = 0; b < boundaries.size(); b++) {
                if (h[0] > boundaries.get(b)) rev = b + 1;
            }
            int si = body.indexOf("stream");
            String dict = si >= 0 ? body.substring(0, si) : body;
            byte[] stream = null;
            boolean decoded = false;
            if (si >= 0 && !dict.endsWith("end")) {
                int start = h[1] + si + "stream".length();
                if (start < raw.length() && raw.charAt(start) == '\r') start++;
                if (start < raw.length() && raw.charAt(start) == '\n') start++;
                int end = raw.indexOf("endstream", start);
                if (end > start && end <= endobj + 9) {
                    int len = Math.min(end - start, MAX_STREAM_BYTES);
                    byte[] s = new byte[len];
                    System.arraycopy(bytes, start, s, 0, len);
                    if (dict.contains("/FlateDecode") || dict.contains("/Fl ") || dict.contains("/Fl/") || dict.contains("/Fl]")) {
                        byte[] inflated = inflate(s);
                        if (inflated != null && !hasOtherFilter(dict)) {
                            stream = inflated;
                            decoded = true;
                        } else {
                            stream = s;
                        }
                    } else if (!dict.contains("/Filter")) {
                        stream = s;
                        decoded = true;
                    } else {
                        stream = s;
                    }
                }
            }
            out.add(new PdfObject(h[2], h[3], h[0], rev, dict, stream, decoded));
        }
        return out;
    }

    private static boolean hasOtherFilter(String dict) {
        String d = dict.replace("/FlateDecode", "");
        return d.contains("/DCTDecode") || d.contains("/LZWDecode") || d.contains("/ASCII85Decode")
                || d.contains("/ASCIIHexDecode") || d.contains("/RunLengthDecode") || d.contains("/JBIG2Decode")
                || d.contains("/JPXDecode") || d.contains("/CCITTFaxDecode");
    }

    static byte[] inflate(byte[] data) {
        Inflater inf = new Inflater();
        try {
            inf.setInput(data);
            ByteArrayOutputStream out = new ByteArrayOutputStream(Math.max(64, data.length * 3));
            byte[] buf = new byte[8192];
            while (!inf.finished() && out.size() < MAX_STREAM_BYTES) {
                int n = inf.inflate(buf);
                if (n == 0) {
                    if (inf.needsInput() || inf.needsDictionary()) break;
                }
                out.write(buf, 0, n);
            }
            return out.size() == 0 ? null : out.toByteArray();
        } catch (Exception e) {
            return null;
        } finally {
            inf.end();
        }
    }

    // ------------------------------------------------------------------ text helpers

    private static String sampleText(String cs) {
        StringBuilder sb = new StringBuilder();
        Matcher m = LITERAL.matcher(cs);
        while (m.find() && sb.length() < 160) {
            String t = unescape(m.group(1)).replaceAll("[\\p{Cntrl}]", " ").trim();
            if (t.isEmpty()) continue;
            if (sb.length() > 0) sb.append(' ');
            sb.append(t);
        }
        String s = sb.toString().strip();
        return s.length() > 160 ? s.substring(0, 160) + "…" : s;
    }

    private static int firstIndex(Pattern p, String s) {
        Matcher m = p.matcher(s);
        return m.find() ? m.start() : -1;
    }

    private static int lastIndex(Pattern p, String s) {
        Matcher m = p.matcher(s);
        int last = -1;
        while (m.find()) last = m.start();
        return last;
    }

    private static String unescape(String s) {
        StringBuilder sb = new StringBuilder();
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '\\' && i + 1 < s.length()) {
                char n = s.charAt(++i);
                switch (n) {
                    case 'n' -> sb.append('\n');
                    case 'r' -> sb.append('\r');
                    case 't' -> sb.append('\t');
                    case '(', ')', '\\' -> sb.append(n);
                    default -> {
                        if (n >= '0' && n <= '7') {
                            int j = i;
                            int v = 0;
                            while (j < s.length() && j < i + 3 && s.charAt(j) >= '0' && s.charAt(j) <= '7') {
                                v = v * 8 + (s.charAt(j) - '0');
                                j++;
                            }
                            sb.append((char) v);
                            i = j - 1;
                        } else {
                            sb.append(n);
                        }
                    }
                }
            } else {
                sb.append(c);
            }
        }
        return sb.toString();
    }

    // ------------------------------------------------------------------ metadata

    private static final Pattern INFO_KEY = Pattern.compile("/(Producer|Creator|CreationDate|ModDate)\\s*(\\((?:\\\\.|[^\\\\)]){0,300}\\)|<[0-9A-Fa-f\\s]{0,600}>)");

    private static List<Map<String, Object>> infoDicts(List<PdfObject> objects, String raw) {
        List<Map<String, Object>> out = new ArrayList<>();
        for (PdfObject o : objects) {
            Map<String, Object> info = readInfo(o.dict());
            if (info.isEmpty() && o.decoded() && o.stream() != null && o.dict().contains("/ObjStm")) {
                info = readInfo(new String(o.stream(), StandardCharsets.ISO_8859_1));
            }
            if (!info.isEmpty() && (info.containsKey("Producer") || info.containsKey("ModDate") || info.containsKey("CreationDate"))) {
                info.put("object", o.num() + " " + o.gen() + " obj");
                info.put("revision", o.revision());
                out.add(info);
            }
        }
        return out;
    }

    private static Map<String, Object> readInfo(String s) {
        Map<String, Object> m = new LinkedHashMap<>();
        Matcher km = INFO_KEY.matcher(s);
        while (km.find()) {
            String key = km.group(1);
            if (m.containsKey(key)) continue;
            String v = km.group(2);
            m.put(key, v.startsWith("(") ? unescape(v.substring(1, v.length() - 1)) : hexString(v));
        }
        return m;
    }

    private static String hexString(String v) {
        String hex = v.substring(1, v.length() - 1).replaceAll("\\s", "");
        if (hex.length() % 2 == 1) hex = hex + "0";
        byte[] b = new byte[hex.length() / 2];
        for (int i = 0; i < b.length; i++) b[i] = (byte) Integer.parseInt(hex.substring(2 * i, 2 * i + 2), 16);
        if (b.length >= 2 && (b[0] & 0xff) == 0xfe && (b[1] & 0xff) == 0xff) {
            return new String(b, 2, b.length - 2, StandardCharsets.UTF_16BE);
        }
        return new String(b, StandardCharsets.ISO_8859_1);
    }

    private static final Pattern PDF_DATE = Pattern.compile("D?:?(\\d{4})(\\d{2})?(\\d{2})?(\\d{2})?(\\d{2})?(\\d{2})?([Z+\\-])?(\\d{2})?'?(\\d{2})?'?");

    /** A PDF date string ({@code D:YYYYMMDDHHmmSSOHH'mm'}) as an instant; null when it is not one. */
    static Instant pdfDate(Object v) {
        if (v == null) return null;
        String s = String.valueOf(v).trim();
        Matcher m = PDF_DATE.matcher(s);
        if (!m.lookingAt()) return null;
        try {
            int y = Integer.parseInt(m.group(1));
            int mo = m.group(2) == null ? 1 : Integer.parseInt(m.group(2));
            int d = m.group(3) == null ? 1 : Integer.parseInt(m.group(3));
            int h = m.group(4) == null ? 0 : Integer.parseInt(m.group(4));
            int mi = m.group(5) == null ? 0 : Integer.parseInt(m.group(5));
            int se = m.group(6) == null ? 0 : Integer.parseInt(m.group(6));
            int offH = m.group(8) == null ? 0 : Integer.parseInt(m.group(8));
            int offM = m.group(9) == null ? 0 : Integer.parseInt(m.group(9));
            int sign = "-".equals(m.group(7)) ? -1 : 1;
            ZoneOffset off = ZoneOffset.ofTotalSeconds(sign * (offH * 3600 + offM * 60));
            return LocalDateTime.of(y, mo, d, h, mi, se).toInstant(off);
        } catch (Exception e) {
            return null;
        }
    }

    private static final Pattern XMP_PRODUCER = Pattern.compile("pdf:Producer(?:>|\\s*=\\s*\")([^<\"]{0,300})");
    private static final Pattern XMP_MODIFY = Pattern.compile("xmp:ModifyDate(?:>|\\s*=\\s*\")([^<\"]{0,60})");

    private static void metadataFindings(List<Map<String, Object>> infos, String raw, List<PdfObject> objects,
                                         List<IntegrityFindingDraft> out, Map<String, Object> summary) {
        if (infos.isEmpty()) {
            summary.put("metadata", "NOT_STATED");
            return;
        }
        Map<String, Object> latest = infos.get(infos.size() - 1);
        summary.put("producer", latest.get("Producer"));
        summary.put("creator", latest.get("Creator"));
        summary.put("creationDate", latest.get("CreationDate"));
        summary.put("modDate", latest.get("ModDate"));
        Instant created = pdfDate(latest.get("CreationDate"));
        Instant modified = pdfDate(latest.get("ModDate"));
        if (created != null && modified != null) {
            if (modified.isBefore(created.minusSeconds(60))) {
                out.add(IntegrityFindingDraft.of("TAMPER", "PDF_MODIFIED_BEFORE_CREATED", "WARN",
                        "The PDF's modification date is earlier than its creation date — one of them was set by hand or by a tool",
                        evidence("creationDate", latest.get("CreationDate"), "modDate", latest.get("ModDate"),
                                "infoObject", latest.get("object"))));
            } else if (Duration.between(created, modified).compareTo(MODIFIED_TOLERANCE) > 0) {
                long days = Duration.between(created, modified).toDays();
                out.add(IntegrityFindingDraft.of("TAMPER", "PDF_METADATA_DATE_MISMATCH", "WARN",
                        "The PDF was modified " + (days >= 1 ? days + " day(s)" : "more than a day") + " after it was created",
                        evidence("creationDate", latest.get("CreationDate"), "modDate", latest.get("ModDate"),
                                "toleranceHours", MODIFIED_TOLERANCE.toHours(), "infoObject", latest.get("object"))));
            }
        }
        // a producer that changed between revisions
        List<String> producers = new ArrayList<>();
        for (Map<String, Object> i : infos) {
            Object p = i.get("Producer");
            if (p != null && !String.valueOf(p).isBlank() && !producers.contains(String.valueOf(p))) producers.add(String.valueOf(p));
        }
        if (producers.size() > 1) {
            out.add(IntegrityFindingDraft.of("TAMPER", "PDF_PRODUCER_CHANGED", "WARN",
                    "A later revision names a different producer than the original — the file was re-saved by another tool",
                    evidence("producers", producers, "revisions", infos.stream().map(i -> i.get("revision")).toList())));
        }
        String prod = latest.get("Producer") == null ? "" : String.valueOf(latest.get("Producer")).toLowerCase(Locale.ROOT);
        for (String e : EDITOR_PRODUCERS) {
            if (prod.contains(e)) {
                out.add(IntegrityFindingDraft.of("TAMPER", "PDF_EDITOR_PRODUCER", "INFO",
                        "The PDF was last written by a PDF editing tool (" + latest.get("Producer") + "), not by the software that made it",
                        evidence("producer", latest.get("Producer"), "creator", latest.get("Creator"))));
                break;
            }
        }
        // the XMP packet against the Info dictionary
        String xmp = null;
        for (PdfObject o : objects) {
            if (o.stream() != null && o.decoded() && (o.dict().contains("/Metadata") || o.dict().contains("/XML"))) {
                String s = new String(o.stream(), StandardCharsets.UTF_8);
                if (s.contains("x:xmpmeta") || s.contains("xmp:") || s.contains("pdf:Producer")) xmp = s;
            }
        }
        if (xmp == null && raw.contains("<x:xmpmeta")) {
            int a = raw.lastIndexOf("<x:xmpmeta");
            int b = raw.indexOf("</x:xmpmeta>", a);
            if (b > a) xmp = raw.substring(a, b);
        }
        if (xmp != null) {
            Matcher pm = XMP_PRODUCER.matcher(xmp);
            Matcher mm = XMP_MODIFY.matcher(xmp);
            String xp = pm.find() ? pm.group(1).trim() : null;
            String xd = mm.find() ? mm.group(1).trim() : null;
            List<String> diffs = new ArrayList<>();
            if (xp != null && latest.get("Producer") != null && !xp.equals(String.valueOf(latest.get("Producer")).trim())) {
                diffs.add("producer");
            }
            Instant xmod = xd == null ? null : isoInstant(xd);
            if (xmod != null && modified != null && Math.abs(Duration.between(xmod, modified).toMinutes()) > 2) {
                diffs.add("modification date");
            }
            if (!diffs.isEmpty()) {
                out.add(IntegrityFindingDraft.of("TAMPER", "PDF_XMP_INFO_MISMATCH", "WARN",
                        "The XMP metadata and the Info dictionary disagree on the " + String.join(" and ", diffs)
                                + " — one was updated without the other",
                        evidence("infoProducer", latest.get("Producer"), "xmpProducer", xp,
                                "infoModDate", latest.get("ModDate"), "xmpModifyDate", xd)));
            }
        }
    }

    private static Instant isoInstant(String s) {
        try {
            return java.time.OffsetDateTime.parse(s).toInstant();
        } catch (Exception e) {
            try {
                return LocalDateTime.parse(s).toInstant(ZoneOffset.UTC);
            } catch (Exception e2) {
                return null;
            }
        }
    }

    private static Map<String, Object> evidence(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) m.put(String.valueOf(kv[i]), kv[i + 1]);
        return m;
    }

    private static <T> List<T> first(List<T> l, int n) {
        return l.size() <= n ? l : l.subList(0, n);
    }
}
