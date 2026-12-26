package com.helix.common.dms.integrity;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.time.format.ResolverStyle;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.zip.CRC32;

/**
 * Tamper INDICATORS in a JPEG's or a PNG's own bytes (E1), beside {@link PdfForensics}. It walks the file's
 * structure — JPEG markers and segments, PNG chunks and their CRCs — and reads the metadata the file carries (EXIF,
 * XMP, the Photoshop resource block, the MPF index, PNG text / time / eXIf chunks):
 * <ul>
 *   <li><b>editor software</b>: an image-editing tool named as the software that last wrote the file (INFO);</li>
 *   <li><b>dates</b>: a modification date far after, or before, the capture date (WARN);</li>
 *   <li><b>data after the image end</b> that the file itself does not declare — an MPF index, an XMP container
 *       directory, a motion-photo offset or padding account for it (WARN);</li>
 *   <li><b>PNG structure</b>: a chunk whose stored CRC is not the CRC of its bytes, chunk-order anomalies (WARN);</li>
 *   <li><b>declared vs detected type</b>: the declared type or extension names another format (INFO);</li>
 *   <li><b>JPEG quantisation tables</b>: the standard (Annex K, IJG-scaled) tables with an EXIF device named — likely
 *       re-encoded by software (INFO; many phones use them too);</li>
 *   <li><b>the EXIF thumbnail</b>: its shape differs from the image's, a crop indicator (INFO; a camera's padded
 *       fixed-size thumbnail is an innocent cause).</li>
 * </ul>
 *
 * <p>Deterministic and byte-level: no model, no pixel decoding (no {@code ImageIO}), no new dependency. Every
 * result is a non-blocking finding with its evidence for a person to look at — never a verdict. A structure the walk
 * cannot follow is ONE INFO {@code IMG_STRUCTURE_UNREADABLE} (coverage INCOMPLETE) and nothing else from the walk:
 * malformed is never clean, and never "tampered". It never throws.</p>
 *
 * <p>Privacy: GPS, artist, copyright, owner, serial, unique id, user comment, XP author / comment, the XMP creator /
 * author position and the PNG author / comment / description are stated only as present ({@code gpsPresent},
 * {@code personalFieldsPresent}); their values are never read into a finding or the summary. XMP is scanned as
 * bounded text, never parsed as XML, so no entity or external resource is ever resolved.</p>
 */
public final class ImageForensics {

    public enum Format { JPEG, PNG }

    /** At most this many JPEG segments / PNG chunks are walked: a real image has tens; more is not followed. */
    static final int MAX_SEGMENTS = 4096;
    /** At most this many entries are read per TIFF directory (a real EXIF IFD has well under a hundred). */
    static final int MAX_IFD_ENTRIES = 512;
    /** An XMP packet is scanned up to this many characters (a real packet is a few kilobytes). */
    static final int MAX_XMP_CHARS = 262_144;
    /** A compressed PNG text is inflated up to this many bytes per chunk (a decompression bomb stops here). */
    static final int MAX_INFLATE_PER_CHUNK = 65_536;
    /** ...and this many bytes per file, across every compressed text chunk. */
    static final int MAX_INFLATE_PER_FILE = 262_144;
    /** Every string in evidence or summary is control-character-stripped and cut to this length. */
    static final int MAX_STRING = 160;
    /** Every list in evidence or summary is cut to this many items, with "…and N more". */
    static final int MAX_LIST = 12;
    /**
     * The serialised {@code {coverage, summary}} stays under this many characters: the report's declared
     * 2000-character {@code checks} column holds the malware, tamper, certificate and validity entries together, and
     * neither migration line enforces the declared length, so the analyser enforces its own share.
     */
    static final int TAMPER_BUDGET = 1400;
    /**
     * A modification date earlier than the capture date by more than this is reported (JPEG): the same 60-second
     * allowance {@link PdfForensics} gives its own before-creation rule ({@code modified.isBefore(created.minusSeconds(60))}).
     */
    static final Duration BEFORE_ALLOWANCE = Duration.ofSeconds(60);
    /** Trailing bytes that are all 00 / FF and at most this long are padding, not data. */
    static final int PADDING_MAX = 4096;

    /**
     * Image-editing tools rather than the device that captured the image. Lower case; matched as a whole word by
     * {@link #namesWord} (neither neighbour a letter; a version may follow, e.g. "gimp2.10").
     */
    static final List<String> IMAGE_EDITORS = List.of("adobe photoshop", "photoshop", "gimp", "paint.net",
            "pixelmator", "affinity photo", "photopea", "snapseed", "picsart", "lightroom", "canva", "fotor", "pixlr",
            "luminar", "photoscape", "corel paintshop");

    private static final byte[] PNG_SIGNATURE = {(byte) 0x89, 'P', 'N', 'G', '\r', '\n', 0x1A, '\n'};
    private static final DateTimeFormatter EXIF_DATE =
            DateTimeFormatter.ofPattern("uuuu:MM:dd HH:mm:ss").withResolverStyle(ResolverStyle.STRICT);
    private static final ObjectMapper JSON = new ObjectMapper();

    private ImageForensics() {
    }

    /** What the analysis saw — the same shape as {@link PdfForensics.Report}. */
    public record Report(List<IntegrityFindingDraft> findings, Map<String, Object> summary, String coverage) {
    }

    /** The format by the bytes' magic only: JPEG {@code FF D8 FF}, PNG the full 8-byte signature; else null. */
    public static Format detect(byte[] b) {
        if (b == null) return null;
        if (b.length >= 3 && (b[0] & 0xFF) == 0xFF && (b[1] & 0xFF) == 0xD8 && (b[2] & 0xFF) == 0xFF) return Format.JPEG;
        if (b.length >= 8) {
            for (int i = 0; i < 8; i++) if (b[i] != PNG_SIGNATURE[i]) return null;
            return Format.PNG;
        }
        return null;
    }

    /** A structure the walk could not follow: where it stopped, and why. */
    private static final class Unreadable extends RuntimeException {
        final int at;

        Unreadable(String reason, int at) {
            super(reason, null, false, false);
            this.at = at;
        }
    }

    /** The facts a walk collected, common to both formats. */
    private static final class Facts {
        final Format format;
        final int size;
        Integer width;
        Integer height;
        int readTo;
        int trailing;
        String software;
        String creatorTool;
        String captureDate;
        String modifyDate;
        String dateSource;
        boolean gps;
        final Set<String> personal = new LinkedHashSet<>();
        final List<String> notInspected = new ArrayList<>();
        final List<String> historyAgents = new ArrayList<>();
        final Map<String, Object> perFormat = new LinkedHashMap<>();
        final List<IntegrityFindingDraft> findings = new ArrayList<>();
        boolean photoshopResources;

        Facts(Format format, int size) {
            this.format = format;
            this.size = size;
        }
    }

    /** Analyse an image. Never throws; a non-image (by its bytes) is NOT_APPLICABLE. */
    public static Report analyse(byte[] bytes, String filename, String contentType) {
        return analyse(bytes, filename, contentType, Map.of());
    }

    /**
     * As {@link #analyse(byte[], String, String)}, the summary capped so that the map as it is stored —
     * {@code {coverage, summary, ...extra}}, {@code summaryTruncated} included — stays under {@link #TAMPER_BUDGET}.
     */
    public static Report analyse(byte[] bytes, String filename, String contentType, Map<String, Object> extra) {
        Format format = detect(bytes);
        if (format == null) return new Report(List.of(), new LinkedHashMap<>(), "NOT_APPLICABLE");
        Facts f = new Facts(format, bytes.length);
        List<IntegrityFindingDraft> out = new ArrayList<>();
        String coverage;
        try {
            if (format == Format.JPEG) jpeg(bytes, f);
            else png(bytes, f);
            out.addAll(f.findings);
            coverage = f.notInspected.isEmpty() ? "FULL" : "PARTIAL";
        } catch (RuntimeException e) {
            int at = e instanceof Unreadable u ? u.at : f.readTo;
            Map<String, Object> ev = new LinkedHashMap<>();
            ev.put("format", format.name());
            ev.put("readToByte", at);
            ev.put("sizeBytes", bytes.length);
            ev.put("reason", clean(e instanceof Unreadable ? e.getMessage()
                    : "the walk stopped (" + e.getClass().getSimpleName() + ")"));
            out.clear();
            out.add(IntegrityFindingDraft.of("CHECK", "IMG_STRUCTURE_UNREADABLE", "INFO",
                    "The image's structure could not be read to its end; the tamper checks are incomplete", ev));
            f.readTo = at;
            coverage = "INCOMPLETE";
        }
        IntegrityFindingDraft mismatch = typeMismatch(format, filename, contentType);
        if (mismatch != null) out.add(mismatch);
        Map<String, Object> summary = summary(f, !"INCOMPLETE".equals(coverage));
        fitBudget(coverage, summary, f.perFormat.keySet(), extra == null ? Map.of() : extra);
        return new Report(out, summary, coverage);
    }

    // ------------------------------------------------------------------ JPEG

    private static void jpeg(byte[] b, Facts f) {
        int n = b.length;
        int pos = 2;
        int segments = 0;
        Map<String, Object> segs = new LinkedHashMap<>();
        segs.put("SOI", 1);
        ImageMetadataReader.Tiff exif = null;
        ImageMetadataReader.Xmp xmp = null;
        List<long[]> mpf = null;
        boolean sof = false;
        boolean adobe = false;
        Map<Integer, int[]> quant = new TreeMap<>();
        boolean quantUnreadable = false;
        int exifBase = -1, exifEnd = -1;
        int eoi;
        while (true) {
            f.readTo = pos;
            if (pos >= n) throw new Unreadable("the file ends before the end-of-image marker", pos);
            if ((b[pos] & 0xFF) != 0xFF) throw new Unreadable("a byte that is not a marker where a marker was expected", pos);
            while (pos < n && (b[pos] & 0xFF) == 0xFF) pos++;
            if (pos >= n) throw new Unreadable("the file ends inside a marker", pos);
            int m = b[pos] & 0xFF;
            pos++;
            if (++segments > MAX_SEGMENTS) throw new Unreadable("more than " + MAX_SEGMENTS + " segments", pos);
            String name = markerName(m);
            if (m == 0xD9) {
                count(segs, name);
                eoi = pos;
                break;
            }
            if ((m >= 0xD0 && m <= 0xD7) || m == 0x01) {
                count(segs, name);
                continue;
            }
            if (m == 0x00 || m == 0xD8) throw new Unreadable("an unexpected marker " + name, pos - 1);
            if (pos + 2 > n) throw new Unreadable("the file ends inside a segment length", pos);
            int len = ((b[pos] & 0xFF) << 8) | (b[pos + 1] & 0xFF);
            if (len < 2 || pos + len > n) throw new Unreadable("a segment's length runs past the file (" + name + ")", pos);
            count(segs, name);
            int ds = pos + 2, de = pos + len;
            if (m == 0xE1 && startsWith(b, ds, de, "Exif\0\0")) {
                if (exif == null) {
                    exif = ImageMetadataReader.readTiff(b, ds + 6, de);
                    exifBase = ds + 6;
                    exifEnd = de;
                }
            } else if (m == 0xE1 && startsWith(b, ds, de, "http://ns.adobe.com/xap/1.0/\0")) {
                if (xmp == null) xmp = ImageMetadataReader.scanXmp(b, ds + 29, de - ds - 29);
            } else if (m == 0xE2 && startsWith(b, ds, de, "MPF\0")) {
                if (mpf == null) {
                    mpf = ImageMetadataReader.readMpf(b, ds + 4, de);
                    if (mpf == null && !f.notInspected.contains("MPF")) f.notInspected.add("MPF");
                }
            } else if (m == 0xED && startsWith(b, ds, de, "Photoshop 3.0\0")) {
                f.photoshopResources = true;
            } else if (m == 0xEE && startsWith(b, ds, de, "Adobe")) {
                adobe = true;
            } else if (m == 0xDB) {
                if (!readDqt(b, ds, de, quant)) quantUnreadable = true;
            } else if (isSof(m) && !sof && de - ds >= 6) {
                sof = true;
                f.height = ((b[ds + 1] & 0xFF) << 8) | (b[ds + 2] & 0xFF);
                f.width = ((b[ds + 3] & 0xFF) << 8) | (b[ds + 4] & 0xFF);
                f.perFormat.put("progressive", m == 0xC2 || m == 0xC6 || m == 0xCA || m == 0xCE);
                f.perFormat.put("components", b[ds + 5] & 0xFF);
            }
            pos = de;
            if (m == 0xDA) {
                int i = pos;
                boolean found = false;
                while (i + 1 < n) {
                    if ((b[i] & 0xFF) == 0xFF) {
                        int nx = b[i + 1] & 0xFF;
                        if (nx == 0x00 || (nx >= 0xD0 && nx <= 0xD7)) {
                            i += 2;
                            continue;
                        }
                        if (nx == 0xFF) {
                            i++;
                            continue;
                        }
                        found = true;
                        break;
                    }
                    i++;
                }
                if (!found) throw new Unreadable("the scan data runs to the end of the file with no end-of-image marker", pos);
                pos = i;
            }
        }
        f.readTo = eoi;
        f.trailing = n - eoi;

        if (exif != null) {
            f.software = exif.software;
            f.gps = exif.gps;
            f.personal.addAll(exif.personal);
            if (exif.notInspected != null) f.notInspected.add("EXIF");
        }
        if (xmp != null) {
            f.creatorTool = xmp.creatorTool;
            f.historyAgents.addAll(xmp.historyAgents);
            f.personal.addAll(xmp.personal);
            if (xmp.notInspected != null) f.notInspected.add("XMP");
        }
        // dates: EXIF's pair first, XMP's when EXIF has none
        if (exif != null && exif.dateTime != null && exif.dateTimeOriginal != null) {
            f.captureDate = exif.dateTimeOriginal;
            f.modifyDate = exif.dateTime;
            f.dateSource = "EXIF";
        } else if (xmp != null && xmp.createDate != null && xmp.modifyDate != null) {
            f.captureDate = xmp.createDate;
            f.modifyDate = xmp.modifyDate;
            f.dateSource = "XMP";
        } else if (exif != null) {
            f.captureDate = exif.dateTimeOriginal;
            f.modifyDate = exif.dateTime;
        }
        dates(f, false);
        editor(f);

        // data after the first image's end: accounted from the JPEG's own declarations, never from the name
        String declaredBy = null;
        if (f.trailing > 0) {
            long mpfEnd = mpf == null ? -1 : mpfEnd(b, mpf, eoi);
            long containerSum = xmp != null && xmp.containerDirectory && !xmp.containerLengths.isEmpty()
                    ? xmp.containerLengths.stream().mapToLong(Long::longValue).sum() : -1;
            if (mpfEnd == b.length) declaredBy = "MPF";
            else if (containerSum == f.trailing) declaredBy = "XMP_CONTAINER";
            else if (xmp != null && xmp.microVideoOffset != null && xmp.microVideoOffset == f.trailing) declaredBy = "MOTION_PHOTO";
            else if (padding(b, eoi, true)) declaredBy = "PADDING";
            else if (samsungSef(b, eoi)) declaredBy = "SAMSUNG_SEF";
            else if (mpfEnd > eoi && samsungSef(b, mpfEnd)) declaredBy = "MPF+SAMSUNG_SEF";
            else if (containerSum > 0 && containerSum < f.trailing && samsungSef(b, eoi + containerSum)) declaredBy = "XMP_CONTAINER+SAMSUNG_SEF";
            if (declaredBy == null) f.findings.add(dataAfterEnd(b, eoi, f.trailing));
        }
        f.perFormat.put("segments", capMap(segs));
        f.perFormat.put("exifPresent", exif != null);
        f.perFormat.put("xmpPresent", xmp != null);
        f.perFormat.put("photoshopResources", f.photoshopResources);
        f.perFormat.put("adobeApp14", adobe);
        f.perFormat.put("mpfImages", mpf == null ? 0 : mpf.size());
        f.perFormat.put("trailerDeclaredBy", declaredBy);
        quantTables(f, quant, quantUnreadable, exif);
        thumbnail(b, f, exif, exifBase, exifEnd);
    }

    // ------------------------------------------------------------------ JPEG quantisation tables (Tier 2)

    /** The zig-zag scan order: {@code ZIGZAG[i]} is the natural (row-major) index of the i-th stored value. */
    static final int[] ZIGZAG = {0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34,
            27, 20, 13, 6, 7, 14, 21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51, 58, 59, 52, 45, 38,
            31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63};
    /** ITU-T T.81 Annex K, table K.1 (luminance), natural order. */
    static final int[] STD_LUMINANCE = {16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55, 14, 13, 16, 24, 40,
            57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62, 18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
            49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99};
    /** ITU-T T.81 Annex K, table K.2 (chrominance), natural order. */
    static final int[] STD_CHROMINANCE = {17, 18, 24, 47, 99, 99, 99, 99, 18, 21, 26, 66, 99, 99, 99, 99, 24, 26, 56, 99,
            99, 99, 99, 99, 47, 66, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99,
            99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99, 99};
    /** Thumbnail vs main image aspect ratio: a relative difference above this is a mismatch. */
    static final double THUMBNAIL_ASPECT_TOLERANCE = 0.03;

    /** A DQT segment's tables (8- or 16-bit), each into natural order. False when it does not parse. */
    private static boolean readDqt(byte[] b, int ds, int de, Map<Integer, int[]> quant) {
        int p = ds;
        if (p >= de) return false;
        while (p < de) {
            int pq = (b[p] & 0xFF) >> 4, tq = b[p] & 0x0F;
            if (pq > 1 || tq > 3) return false;
            int size = pq == 0 ? 64 : 128;
            if (p + 1 + size > de) return false;
            int[] nat = new int[64];
            for (int i = 0; i < 64; i++) {
                nat[ZIGZAG[i]] = pq == 0 ? b[p + 1 + i] & 0xFF : ((b[p + 1 + 2 * i] & 0xFF) << 8) | (b[p + 2 + 2 * i] & 0xFF);
            }
            quant.put(tq, nat);
            p += 1 + size;
        }
        return true;
    }

    /**
     * The quality q (1..100, the lowest that matches) at which the IJG scaling of the Annex K tables gives EVERY table
     * present exactly (table 0 against luminance, any other against chrominance); null when none does.
     */
    static Integer standardQuality(Map<Integer, int[]> quant) {
        if (quant.isEmpty()) return null;
        for (int q = 1; q <= 100; q++) {
            int scale = q < 50 ? 5000 / q : 200 - 2 * q;
            boolean all = true;
            for (Map.Entry<Integer, int[]> t : quant.entrySet()) {
                int[] std = t.getKey() == 0 ? STD_LUMINANCE : STD_CHROMINANCE;
                for (int i = 0; i < 64 && all; i++) {
                    int v = Math.max(1, Math.min(255, (std[i] * scale + 50) / 100));
                    if (t.getValue()[i] != v) all = false;
                }
                if (!all) break;
            }
            if (all) return q;
        }
        return null;
    }

    private static void quantTables(Facts f, Map<Integer, int[]> quant, boolean unreadable, ImageMetadataReader.Tiff exif) {
        if (unreadable) {
            f.notInspected.add("QUANT_TABLES");
            return;
        }
        if (quant.isEmpty()) return;
        Integer q = standardQuality(quant);
        Map<String, Object> qt = new LinkedHashMap<>();
        qt.put("standard", q != null);
        if (q != null) {
            qt.put("estimatedQuality", q);
        } else {
            Map<String, Object> hashes = new LinkedHashMap<>();
            for (Map.Entry<Integer, int[]> t : quant.entrySet()) hashes.put(String.valueOf(t.getKey()), sha8(t.getValue()));
            qt.put("tables", hashes);
        }
        f.perFormat.put("quantTables", qt);
        String make = exif == null ? null : clean(exif.make);
        String model = exif == null ? null : clean(exif.model);
        boolean device = (make != null && !make.isBlank()) || (model != null && !model.isBlank());
        if (q != null && device) {
            Map<String, Object> ev = new LinkedHashMap<>();
            ev.put("estimatedQuality", q);
            ev.put("make", make);
            ev.put("model", model);
            ev.put("tables", quant.size());
            f.findings.add(IntegrityFindingDraft.of("TAMPER", "IMG_QUANT_TABLES_SOFTWARE", "INFO",
                    "The image uses the standard library quantisation tables (quality " + q + ") although its EXIF names a"
                            + " device: it was likely re-encoded by software", ev));
        }
    }

    private static String sha8(int[] values) {
        try {
            java.security.MessageDigest md = java.security.MessageDigest.getInstance("SHA-256");
            for (int v : values) {
                md.update((byte) (v >> 8));
                md.update((byte) v);
            }
            byte[] d = md.digest();
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < 4; i++) sb.append(String.format("%02x", d[i] & 0xFF));
            return sb.toString();
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    // ------------------------------------------------------------------ the EXIF thumbnail (Tier 2)

    private static void thumbnail(byte[] b, Facts f, ImageMetadataReader.Tiff exif, int exifBase, int exifEnd) {
        if (exif == null || exif.thumbCompression == null || exif.thumbCompression != 6) return;
        int[] dims = null;
        if (exif.thumbOffset != null && exif.thumbLength != null && exif.thumbLength > 0) {
            long s = exifBase + exif.thumbOffset, e = s + exif.thumbLength;
            if (s >= exifBase && e <= exifEnd) dims = thumbnailSof(b, (int) s, (int) e);
        }
        if (dims == null) {
            f.notInspected.add("THUMBNAIL");
            return;
        }
        Map<String, Object> th = new LinkedHashMap<>();
        th.put("width", dims[0]);
        th.put("height", dims[1]);
        f.perFormat.put("thumbnail", th);
        if (f.width == null || f.height == null || f.width == 0 || f.height == 0) return;
        double main = f.width / (double) f.height;
        boolean swap = exif.orientation != null && exif.orientation >= 5 && exif.orientation <= 8;
        boolean differs = relDiff(dims[0] / (double) dims[1], main) > THUMBNAIL_ASPECT_TOLERANCE
                && (!swap || relDiff(dims[1] / (double) dims[0], main) > THUMBNAIL_ASPECT_TOLERANCE);
        if (differs) {
            Map<String, Object> ev = new LinkedHashMap<>();
            ev.put("mainWidth", f.width);
            ev.put("mainHeight", f.height);
            ev.put("thumbWidth", dims[0]);
            ev.put("thumbHeight", dims[1]);
            ev.put("orientation", exif.orientation);
            ev.put("tolerance", THUMBNAIL_ASPECT_TOLERANCE);
            f.findings.add(IntegrityFindingDraft.of("TAMPER", "IMG_THUMBNAIL_MISMATCH", "INFO",
                    "The EXIF thumbnail's shape differs from the image's: the image may have been cropped after the"
                            + " thumbnail was made", ev));
        }
    }

    private static double relDiff(double a, double base) {
        return Math.abs(a - base) / base;
    }

    /** The thumbnail JPEG's own frame size, read from its first SOF inside {@code [s, e)}; null when it does not parse. */
    private static int[] thumbnailSof(byte[] b, int s, int e) {
        if (s + 4 > e || (b[s] & 0xFF) != 0xFF || (b[s + 1] & 0xFF) != 0xD8) return null;
        int pos = s + 2;
        for (int k = 0; k < MAX_SEGMENTS; k++) {
            if (pos + 4 > e || (b[pos] & 0xFF) != 0xFF) return null;
            int m = b[pos + 1] & 0xFF;
            if (m == 0xD9 || m == 0xDA) return null;
            int len = ((b[pos + 2] & 0xFF) << 8) | (b[pos + 3] & 0xFF);
            if (len < 2 || pos + 2 + len > e) return null;
            if (isSof(m) && len >= 8) {
                int h = ((b[pos + 5] & 0xFF) << 8) | (b[pos + 6] & 0xFF);
                int w = ((b[pos + 7] & 0xFF) << 8) | (b[pos + 8] & 0xFF);
                return w > 0 && h > 0 ? new int[]{w, h} : null;
            }
            pos += 2 + len;
        }
        return null;
    }

    private static boolean isSof(int m) {
        return (m >= 0xC0 && m <= 0xC3) || (m >= 0xC5 && m <= 0xC7) || (m >= 0xC9 && m <= 0xCB) || (m >= 0xCD && m <= 0xCF);
    }

    /**
     * Where the MPF index's other images end when they follow the first image's end back to back, each starting with
     * SOI and inside the file; -1 when they do not. The trailer is MPF's when this is the file's length.
     */
    private static long mpfEnd(byte[] b, List<long[]> images, int eoi) {
        if (images.size() < 2) return -1;
        List<long[]> rest = new ArrayList<>(images.subList(1, images.size()));
        rest.sort(Comparator.comparingLong(x -> x[0]));
        long at = eoi;
        for (long[] img : rest) {
            if (img[0] != at || img[1] <= 0 || img[0] + 2 > b.length || img[0] + img[1] > b.length) return -1;
            if ((b[(int) img[0]] & 0xFF) != 0xFF || (b[(int) img[0] + 1] & 0xFF) != 0xD8) return -1;
            at += img[1];
        }
        return at;
    }

    /** At most this many entries in a Samsung SEF directory. */
    static final int SEF_MAX_ENTRIES = 64;

    /**
     * A Samsung "SEF" trailer declares the bytes from {@code start} to the end of the file: the file ends with the
     * directory's length (u32, little-endian) and {@code SEFT}; the directory begins {@code SEFH}, version, count, then
     * one 12-byte entry per block (u16 0, u16 type, u32 offset back from the directory, u32 size), as exiftool's
     * Samsung trailer reader reads it. Accounted only when the blocks tile {@code [start, directory)} exactly.
     */
    static boolean samsungSef(byte[] b, long start) {
        int n = b.length;
        if (start < 0 || n - start < 8 + 12) return false;
        if (b[n - 4] != 'S' || b[n - 3] != 'E' || b[n - 2] != 'F' || b[n - 1] != 'T') return false;
        long dirLen = ImageMetadataReader.u32(b, n - 8, true);
        if (dirLen < 12 || dirLen >= 0x10000) return false;
        long dirPos = n - 8 - dirLen;
        if (dirPos < start) return false;
        int d = (int) dirPos;
        if (b[d] != 'S' || b[d + 1] != 'E' || b[d + 2] != 'F' || b[d + 3] != 'H') return false;
        long count = ImageMetadataReader.u32(b, d + 8, true);
        if (count < 1 || count > SEF_MAX_ENTRIES || 12 + 12 * count > dirLen) return false;
        List<long[]> blocks = new ArrayList<>();
        for (int i = 0; i < count; i++) {
            int e = d + 12 + 12 * i;
            long noff = ImageMetadataReader.u32(b, e + 4, true), size = ImageMetadataReader.u32(b, e + 8, true);
            if (noff > dirPos - start || size < 8 || size > noff) return false;
            blocks.add(new long[]{dirPos - noff, size});
        }
        blocks.sort(Comparator.comparingLong(x -> x[0]));
        long at = start;
        for (long[] blk : blocks) {
            if (blk[0] != at) return false;
            at += blk[1];
        }
        return at == dirPos;
    }

    private static String markerName(int m) {
        if (m >= 0xE0 && m <= 0xEF) return "APP" + (m - 0xE0);
        if (m >= 0xD0 && m <= 0xD7) return "RST";
        if (isSof(m)) return "SOF" + (m - 0xC0);
        return switch (m) {
            case 0xD8 -> "SOI";
            case 0xD9 -> "EOI";
            case 0xDA -> "SOS";
            case 0xDB -> "DQT";
            case 0xC4 -> "DHT";
            case 0xCC -> "DAC";
            case 0xDD -> "DRI";
            case 0xDC -> "DNL";
            case 0xFE -> "COM";
            case 0x01 -> "TEM";
            default -> "0x" + Integer.toHexString(m).toUpperCase(Locale.ROOT);
        };
    }

    // ------------------------------------------------------------------ PNG

    private record Chunk(String type, int offset, int length, long storedCrc, long computedCrc) {
    }

    private static void png(byte[] b, Facts f) {
        int n = b.length;
        int pos = 8;
        List<Chunk> chunks = new ArrayList<>();
        while (true) {
            f.readTo = pos;
            if (pos + 8 > n) throw new Unreadable("the file ends before the IEND chunk", pos);
            long len = ImageMetadataReader.u32(b, pos, false);
            if (len > 0x7FFF_FFFFL) throw new Unreadable("a chunk length above 2^31-1", pos);
            for (int i = 4; i < 8; i++) {
                int c = b[pos + i] & 0xFF;
                if (!((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z'))) throw new Unreadable("a chunk type that is not four letters", pos + 4);
            }
            String type = new String(b, pos + 4, 4, StandardCharsets.US_ASCII);
            if (pos + 12 + len > n) throw new Unreadable("a chunk's length runs past the file (" + type + ")", pos);
            if (chunks.isEmpty() && (!"IHDR".equals(type) || len != 13)) throw new Unreadable("the first chunk is not a 13-byte IHDR", pos);
            if (chunks.size() >= MAX_SEGMENTS) throw new Unreadable("more than " + MAX_SEGMENTS + " chunks", pos);
            CRC32 crc = new CRC32();
            crc.update(b, pos + 4, 4 + (int) len);
            long stored = ImageMetadataReader.u32(b, pos + 8 + (int) len, false);
            chunks.add(new Chunk(type, pos, (int) len, stored, crc.getValue()));
            pos += 12 + (int) len;
            if ("IEND".equals(type)) break;
        }
        f.readTo = pos;
        f.trailing = n - pos;

        Chunk ihdr = chunks.get(0);
        int d = ihdr.offset() + 8;
        f.width = (int) ImageMetadataReader.u32(b, d, false);
        f.height = (int) ImageMetadataReader.u32(b, d + 4, false);
        f.perFormat.put("colourType", b[d + 9] & 0xFF);
        f.perFormat.put("bitDepth", b[d + 8] & 0xFF);

        // CRCs
        List<Map<String, Object>> bad = new ArrayList<>();
        int badCount = 0;
        for (int i = 0; i < chunks.size(); i++) {
            Chunk c = chunks.get(i);
            if (c.storedCrc() != c.computedCrc()) {
                badCount++;
                if (bad.size() < MAX_LIST) {
                    Map<String, Object> e = new LinkedHashMap<>();
                    e.put("chunk", c.type());
                    e.put("index", i);
                    e.put("offset", c.offset());
                    e.put("storedCrc", String.format("%08x", c.storedCrc()));
                    e.put("computedCrc", String.format("%08x", c.computedCrc()));
                    bad.add(e);
                }
            }
        }
        if (badCount > 0) {
            Map<String, Object> ev = new LinkedHashMap<>();
            Map<String, Object> firstBad = bad.get(0);
            ev.put("chunk", firstBad.get("chunk"));
            ev.put("index", firstBad.get("index"));
            ev.put("offset", firstBad.get("offset"));
            ev.put("storedCrc", firstBad.get("storedCrc"));
            ev.put("computedCrc", firstBad.get("computedCrc"));
            ev.put("mismatches", badCount);
            ev.put("chunks", bad);
            f.findings.add(IntegrityFindingDraft.of("TAMPER", "IMG_CHUNK_CRC_MISMATCH", "WARN",
                    "A PNG chunk's stored checksum is not the checksum of its bytes (" + firstBad.get("chunk")
                            + "): the bytes were changed after the image was encoded", ev));
        }

        // chunk order
        List<String> anomalies = new ArrayList<>();
        int ihdrs = 0;
        boolean seenIdat = false, idatClosed = false;
        Set<String> critical = Set.of("IHDR", "PLTE", "IDAT", "IEND");
        for (Chunk c : chunks) {
            String t = c.type();
            if ("IHDR".equals(t) && ++ihdrs == 2) anomalies.add("DUPLICATE_IHDR");
            if ("IDAT".equals(t)) {
                if (idatClosed && !anomalies.contains("IDAT_NOT_CONSECUTIVE")) anomalies.add("IDAT_NOT_CONSECUTIVE");
                seenIdat = true;
            } else if (seenIdat) {
                idatClosed = true;
            }
            if ("PLTE".equals(t) && seenIdat && !anomalies.contains("PLTE_AFTER_IDAT")) anomalies.add("PLTE_AFTER_IDAT");
            if (Character.isUpperCase(t.charAt(0)) && !critical.contains(t)) {
                String a = "UNKNOWN_CRITICAL_CHUNK:" + t;
                if (!anomalies.contains(a)) anomalies.add(a);
            }
        }
        if (!anomalies.isEmpty()) {
            Map<String, Object> ev = new LinkedHashMap<>();
            ev.put("anomalies", capList(anomalies));
            List<String> order = new ArrayList<>();
            for (int i = 0; i < Math.min(24, chunks.size()); i++) order.add(chunks.get(i).type());
            ev.put("chunkOrder", order);
            f.findings.add(IntegrityFindingDraft.of("TAMPER", "IMG_STRUCTURE_ANOMALY", "WARN",
                    "The PNG's chunks are not in the order an encoder writes them (" + String.join(", ", capList(anomalies).stream().map(String::valueOf).toList())
                            + ")", ev));
        }

        // text, time and eXIf
        int[] budget = {MAX_INFLATE_PER_FILE};
        int budgetStart = budget[0];
        boolean truncated = false;
        List<String> keywords = new ArrayList<>();
        ImageMetadataReader.Xmp xmp = null;
        ImageMetadataReader.Tiff exif = null;
        String time = null;
        for (Chunk c : chunks) {
            int cd = c.offset() + 8;
            switch (c.type()) {
                case "tEXt", "zTXt", "iTXt" -> {
                    ImageMetadataReader.PngText t = ImageMetadataReader.readText(c.type(), b, cd, c.length(), budget);
                    if (t.truncated()) truncated = true;
                    String k = t.keyword();
                    // a personal keyword the walk read is present even when its body does not inflate
                    boolean personalKey = k != null && ImageMetadataReader.PERSONAL_PNG_KEYWORDS.contains(k.toLowerCase(Locale.ROOT));
                    if (personalKey && !f.personal.contains(k)) f.personal.add(k);
                    if (t.unreadable()) {
                        if (!f.notInspected.contains(c.type())) f.notInspected.add(c.type());
                        continue;
                    }
                    if (k == null) continue;
                    if (!personalKey) {
                        if (!keywords.contains(k)) keywords.add(k);
                        if ("software".equalsIgnoreCase(k) && f.software == null) f.software = t.text();
                        if (t.raw() != null && xmp == null) xmp = ImageMetadataReader.scanXmp(t.raw(), 0, t.raw().length);
                    }
                }
                case "tIME" -> {
                    if (c.length() == 7 && time == null) {
                        int y = ((b[cd] & 0xFF) << 8) | (b[cd + 1] & 0xFF);
                        time = String.format(Locale.ROOT, "%04d-%02d-%02dT%02d:%02d:%02dZ", y, b[cd + 2] & 0xFF, b[cd + 3] & 0xFF,
                                b[cd + 4] & 0xFF, b[cd + 5] & 0xFF, b[cd + 6] & 0xFF);
                    }
                }
                case "eXIf" -> {
                    if (exif == null) exif = ImageMetadataReader.readTiff(b, cd, cd + c.length());
                }
                default -> { }
            }
        }
        if (truncated) {
            f.notInspected.add("TEXT_CHUNK");
            f.perFormat.put("textChunkTruncated", true);
        }
        if (budgetStart - budget[0] > 0) f.perFormat.put("inflatedBytes", budgetStart - budget[0]);
        if (exif != null) {
            if (f.software == null) f.software = exif.software;
            f.gps = exif.gps;
            f.personal.addAll(exif.personal);
            if (exif.notInspected != null) f.notInspected.add("EXIF");
        }
        if (xmp != null) {
            f.creatorTool = xmp.creatorTool;
            f.historyAgents.addAll(xmp.historyAgents);
            f.personal.addAll(xmp.personal);
            if (xmp.notInspected != null) f.notInspected.add("XMP");
        }
        String capture = exif == null ? null : exif.dateTimeOriginal;
        if (capture != null && time != null) {
            f.captureDate = capture;
            f.modifyDate = time;
            f.dateSource = "EXIF_TIME";
        } else if (xmp != null && xmp.createDate != null && xmp.modifyDate != null) {
            f.captureDate = xmp.createDate;
            f.modifyDate = xmp.modifyDate;
            f.dateSource = "XMP";
        } else {
            f.captureDate = capture;
            f.modifyDate = time;
        }
        dates(f, true);
        editor(f);

        String declaredBy = null;
        if (f.trailing > 0) {
            if (padding(b, pos, false)) declaredBy = "PADDING";
            else f.findings.add(dataAfterEnd(b, pos, f.trailing));
        }
        Map<String, Object> counts = new LinkedHashMap<>();
        for (Chunk c : chunks) count(counts, c.type());
        f.perFormat.put("chunks", capMap(counts));
        f.perFormat.put("textKeywords", capList(keywords));
        if (declaredBy != null) f.perFormat.put("trailerDeclaredBy", declaredBy);
    }

    // ------------------------------------------------------------------ shared rules

    /**
     * The date rules. JPEG (both dates are local times of the same unknown zone): later than capture by more than
     * {@link PdfForensics#MODIFIED_TOLERANCE}, or earlier by more than {@link #BEFORE_ALLOWANCE}. PNG ({@code tIME} is
     * UTC, the capture is local; the clocks differ by up to 14 hours of zone): the tolerance both ways.
     */
    private static void dates(Facts f, boolean png) {
        if (f.dateSource == null) return;
        LocalDateTime capture = parseDate(f.captureDate);
        LocalDateTime modify = parseDate(f.modifyDate);
        if (capture == null || modify == null) return;
        Duration diff = Duration.between(capture, modify);
        double hours = Math.round(diff.toSeconds() / 360.0) / 10.0;
        // one date with an offset and one without compare two different clocks: the zone tolerance both ways
        boolean mixed = !png && hasOffset(f.captureDate) != hasOffset(f.modifyDate);
        if (mixed) f.perFormat.put("dateZones", "MIXED");
        boolean tolerant = png || mixed;
        Duration before = tolerant ? PdfForensics.MODIFIED_TOLERANCE : BEFORE_ALLOWANCE;
        if (diff.compareTo(PdfForensics.MODIFIED_TOLERANCE) > 0) {
            Map<String, Object> ev = new LinkedHashMap<>();
            ev.put("captureDate", f.captureDate);
            ev.put("modifyDate", f.modifyDate);
            ev.put("differenceHours", hours);
            ev.put("toleranceHours", PdfForensics.MODIFIED_TOLERANCE.toHours());
            ev.put("source", f.dateSource);
            if (mixed) ev.put("dateZones", "MIXED");
            long days = diff.toDays();
            f.findings.add(IntegrityFindingDraft.of("TAMPER", "IMG_MODIFIED_AFTER_CAPTURE", "WARN",
                    "The image was modified " + (days >= 1 ? days + " day(s)" : "more than a day") + " after it was captured",
                    ev));
        } else if (modify.isBefore(capture.minus(before))) {
            Map<String, Object> ev = new LinkedHashMap<>();
            ev.put("captureDate", f.captureDate);
            ev.put("modifyDate", f.modifyDate);
            ev.put("differenceHours", hours);
            if (tolerant) ev.put("toleranceHours", before.toHours());
            else ev.put("allowanceSeconds", before.toSeconds());
            ev.put("source", f.dateSource);
            if (mixed) ev.put("dateZones", "MIXED");
            f.findings.add(IntegrityFindingDraft.of("TAMPER", "IMG_MODIFIED_BEFORE_CAPTURE", "WARN",
                    "The image's modification date is earlier than its capture date — one of them was set by hand or by a tool",
                    ev));
        }
    }

    /** The date carries a UTC offset (an ISO-8601 date with {@code Z} or {@code ±hh:mm}). */
    static boolean hasOffset(String s) {
        if (s == null || s.isBlank()) return false;
        try {
            OffsetDateTime.parse(s.trim());
            return true;
        } catch (DateTimeParseException e) {
            return false;
        }
    }

    /** An EXIF date ({@code yyyy:MM:dd HH:mm:ss}) or an ISO-8601 one (XMP, PNG tIME); null when it is neither. */
    static LocalDateTime parseDate(String s) {
        if (s == null || s.isBlank()) return null;
        String t = s.trim();
        try {
            return LocalDateTime.parse(t, EXIF_DATE);
        } catch (DateTimeParseException ignored) {
            // not the EXIF form
        }
        try {
            return OffsetDateTime.parse(t).withOffsetSameInstant(ZoneOffset.UTC).toLocalDateTime();
        } catch (DateTimeParseException ignored) {
            // no offset
        }
        try {
            return LocalDateTime.parse(t);
        } catch (DateTimeParseException ignored) {
            return null;
        }
    }

    /** The editor rule: the software / creator tool / a history agent names a listed tool, or a Photoshop block. */
    private static void editor(Facts f) {
        List<String> said = new ArrayList<>();
        if (f.software != null) said.add(f.software.toLowerCase(Locale.ROOT));
        if (f.creatorTool != null) said.add(f.creatorTool.toLowerCase(Locale.ROOT));
        for (String a : f.historyAgents) if (a != null) said.add(a.toLowerCase(Locale.ROOT));
        String matched = null;
        for (String e : IMAGE_EDITORS) {
            if (said.stream().anyMatch(s -> namesWord(s, e))) {
                matched = e;
                break;
            }
        }
        if (matched == null && f.photoshopResources) matched = "photoshop";
        if (matched == null) return;
        Map<String, Object> ev = new LinkedHashMap<>();
        ev.put("software", f.software);
        ev.put("creatorTool", f.creatorTool);
        ev.put("historyAgents", capList(f.historyAgents));
        ev.put("photoshopResources", f.photoshopResources);
        f.findings.add(IntegrityFindingDraft.of("TAMPER", "IMG_EDITOR_SOFTWARE", "INFO",
                "The image was last written by an image editing tool (" + matched + "), not by the device that captured it",
                ev));
    }

    /**
     * {@code entry} occurs in {@code said} as a whole word: neither neighbour is a letter (a version number may follow:
     * "gimp2.10"). A listed name inside a longer word ("canva" in "Canvas Camera") is not that tool.
     */
    static boolean namesWord(String said, String entry) {
        for (int i = said.indexOf(entry); i >= 0; i = said.indexOf(entry, i + 1)) {
            int end = i + entry.length();
            boolean before = i == 0 || !Character.isLetter(said.charAt(i - 1));
            boolean after = end == said.length() || !Character.isLetter(said.charAt(end));
            if (before && after) return true;
        }
        return false;
    }

    /** Trailing bytes that are all 00 (or, for a JPEG, all FF) and at most {@link #PADDING_MAX} long. */
    private static boolean padding(byte[] b, int from, boolean allowFf) {
        int len = b.length - from;
        if (len <= 0 || len > PADDING_MAX) return false;
        int v = b[from] & 0xFF;
        if (v != 0x00 && !(allowFf && v == 0xFF)) return false;
        for (int i = from; i < b.length; i++) if ((b[i] & 0xFF) != v) return false;
        return true;
    }

    /** Data after the end: the length and the first 8 bytes as hex — never the trailing content itself. */
    private static IntegrityFindingDraft dataAfterEnd(byte[] b, int from, int trailing) {
        Map<String, Object> ev = new LinkedHashMap<>();
        ev.put("trailingBytes", trailing);
        ev.put("startsWithHex", HexFormat.of().formatHex(b, from, Math.min(b.length, from + 8)));
        ev.put("startsWithSoi", trailing >= 2 && (b[from] & 0xFF) == 0xFF && (b[from + 1] & 0xFF) == 0xD8);
        ev.put("declaredBy", null);
        return IntegrityFindingDraft.of("TAMPER", "IMG_DATA_AFTER_END", "WARN",
                "There are " + trailing + " bytes after the image's end that the file does not declare", ev);
    }

    /** The declared content type or extension names a different format from the bytes. A generic one does not. */
    static IntegrityFindingDraft typeMismatch(Format detected, String filename, String contentType) {
        String ct = contentType == null ? "" : contentType.toLowerCase(Locale.ROOT).split(";", 2)[0].trim();
        String name = filename == null ? "" : filename.toLowerCase(Locale.ROOT).trim();
        int dot = name.lastIndexOf('.');
        String ext = dot < 0 ? "" : name.substring(dot + 1);
        boolean mismatch;
        if (detected == Format.JPEG) {
            mismatch = ct.equals("image/png") || ct.equals("application/pdf") || ext.equals("png") || ext.equals("pdf");
        } else {
            mismatch = ct.equals("image/jpeg") || ct.equals("image/jpg") || ct.equals("image/pjpeg") || ct.equals("application/pdf")
                    || ext.equals("jpg") || ext.equals("jpeg") || ext.equals("jpe") || ext.equals("pdf");
        }
        if (!mismatch) return null;
        Map<String, Object> ev = new LinkedHashMap<>();
        ev.put("detected", detected.name());
        ev.put("declaredContentType", contentType == null ? null : clean(contentType));
        ev.put("extension", ext.isEmpty() ? null : clean(ext));
        return IntegrityFindingDraft.of("CHECK", "IMG_TYPE_MISMATCH", "INFO",
                "The file is declared as another format, but its bytes are a " + detected.name()
                        + " image; it was checked as what its bytes are", ev);
    }

    // ------------------------------------------------------------------ summary and caps

    private static Map<String, Object> summary(Facts f, boolean walked) {
        Map<String, Object> s = new LinkedHashMap<>();
        s.put("format", f.format.name());
        s.put("sizeBytes", f.size);
        if (f.width != null) s.put("width", f.width);
        if (f.height != null) s.put("height", f.height);
        s.put("readToByte", f.readTo);
        if (walked) s.put("trailingBytes", f.trailing);
        if (f.software != null) s.put("software", f.software);
        if (f.creatorTool != null) s.put("creatorTool", f.creatorTool);
        if (f.captureDate != null) s.put("captureDate", f.captureDate);
        if (f.modifyDate != null) s.put("modifyDate", f.modifyDate);
        if (walked) {
            // presence is stated only when the walk read the metadata; an incomplete walk states no absence
            s.put("gpsPresent", f.gps);
            s.put("personalFieldsPresent", capList(new ArrayList<>(f.personal)));
        }
        if (!f.notInspected.isEmpty()) s.put("notInspected", capList(f.notInspected));
        if (walked) s.putAll(f.perFormat);
        return s;
    }

    /**
     * Drop the per-format keys, last first, until the stored map {@code {coverage, summary, ...extra}} — measured with
     * {@code summaryTruncated} in it — fits {@link #TAMPER_BUDGET}.
     */
    private static void fitBudget(String coverage, Map<String, Object> summary, Set<String> perFormat,
                                  Map<String, Object> extra) {
        List<String> droppable = new ArrayList<>(perFormat);
        // then the optional common keys, least useful first
        droppable.addAll(0, List.of("modifyDate", "captureDate", "creatorTool", "software", "notInspected", "personalFieldsPresent"));
        boolean truncated = false;
        while (size(coverage, summary, extra) >= TAMPER_BUDGET && !droppable.isEmpty()) {
            String k = droppable.remove(droppable.size() - 1);
            if (summary.remove(k) != null) truncated = true;
        }
        if (truncated) summary.put("summaryTruncated", true);
    }

    /** The stored map's length, with {@code summaryTruncated} counted whether or not it is set yet. */
    private static int size(String coverage, Map<String, Object> summary, Map<String, Object> extra) {
        Map<String, Object> s = new LinkedHashMap<>(summary);
        s.put("summaryTruncated", true);
        Map<String, Object> t = new LinkedHashMap<>();
        t.put("coverage", coverage);
        t.put("summary", s);
        t.putAll(extra);
        try {
            return JSON.writeValueAsString(t).length();
        } catch (JsonProcessingException e) {
            return Integer.MAX_VALUE;
        }
    }

    /** Strip control characters and cut to {@link #MAX_STRING}. */
    static String clean(String s) {
        if (s == null) return null;
        StringBuilder out = new StringBuilder(Math.min(s.length(), MAX_STRING));
        for (int i = 0; i < s.length() && out.length() < MAX_STRING; i++) {
            char c = s.charAt(i);
            if (c < 0x20 || (c >= 0x7F && c <= 0x9F)) continue;
            out.append(c);
        }
        return out.toString().trim();
    }

    static List<Object> capList(List<?> in) {
        List<Object> out = new ArrayList<>();
        for (int i = 0; i < in.size() && i < MAX_LIST; i++) {
            Object v = in.get(i);
            out.add(v instanceof String s ? clean(s) : v);
        }
        if (in.size() > MAX_LIST) out.add("…and " + (in.size() - MAX_LIST) + " more");
        return out;
    }

    private static Map<String, Object> capMap(Map<String, Object> in) {
        Map<String, Object> out = new LinkedHashMap<>();
        int i = 0;
        for (Map.Entry<String, Object> e : in.entrySet()) {
            if (i++ >= MAX_LIST) break;
            out.put(clean(e.getKey()), e.getValue());
        }
        if (in.size() > MAX_LIST) out.put("…", "and " + (in.size() - MAX_LIST) + " more");
        return out;
    }

    private static void count(Map<String, Object> m, String k) {
        m.merge(k, 1, (a, b) -> (Integer) a + (Integer) b);
    }

    private static boolean startsWith(byte[] b, int from, int to, String prefix) {
        if (to - from < prefix.length()) return false;
        for (int i = 0; i < prefix.length(); i++) if ((b[from + i] & 0xFF) != prefix.charAt(i)) return false;
        return true;
    }
}
