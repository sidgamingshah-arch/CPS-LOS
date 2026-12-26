package com.helix.common.dms.integrity;

import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.zip.DataFormatException;
import java.util.zip.Inflater;

/**
 * The metadata readers behind {@link ImageForensics}: a bounded TIFF / EXIF directory walk, the MPF index, an XMP
 * packet scanned as TEXT (never parsed as XML, so no DOCTYPE, entity or external resource is ever resolved) and the
 * PNG text chunks with a capped inflate. Package-private; nothing here throws for a malformed block — it says the
 * block was not fully inspected instead.
 *
 * <p>Personal fields (GPS, artist, copyright, owner, serials, unique id, user comment, XP author / comment, the XMP
 * creator and author position, the PNG author / comment / description) are recorded ONLY as present: their values
 * are never read into anything this class returns.</p>
 */
final class ImageMetadataReader {

    private ImageMetadataReader() {
    }

    // ------------------------------------------------------------------ TIFF / EXIF

    /** What one TIFF structure (an EXIF APP1 or a PNG eXIf chunk) states. Values are cleaned and capped. */
    static final class Tiff {
        String make;
        String model;
        String software;
        String dateTime;          // 0x0132, IFD0: the file-change date
        String dateTimeOriginal;  // 0x9003, Exif IFD: the capture date
        Integer orientation;
        boolean gps;
        final Set<String> personal = new LinkedHashSet<>();
        Long thumbOffset;         // IFD1 JPEGInterchangeFormat, relative to the TIFF header
        Long thumbLength;
        Integer thumbCompression;
        String notInspected;      // non-null: the structure was not fully read (why)
    }

    /** The personal tags: reported by NAME when present, never read. GPS is reported separately (gpsPresent). */
    private static final Map<Integer, String> PERSONAL_TAGS = Map.of(
            0x013B, "Artist", 0x8298, "Copyright", 0xA430, "CameraOwnerName", 0xA431, "BodySerialNumber",
            0xA420, "ImageUniqueID", 0x9286, "UserComment", 0x9C9D, "XPAuthor", 0x9C9C, "XPComment",
            0xC62F, "CameraSerialNumber", 0xA435, "LensSerialNumber");

    private static final int TAG_MAKE = 0x010F;
    private static final int TAG_MODEL = 0x0110;
    private static final int TAG_SOFTWARE = 0x0131;
    private static final int TAG_DATETIME = 0x0132;
    private static final int TAG_ORIENTATION = 0x0112;
    private static final int TAG_EXIF_IFD = 0x8769;
    private static final int TAG_GPS_IFD = 0x8825;
    private static final int TAG_DATETIME_ORIGINAL = 0x9003;
    private static final int TAG_COMPRESSION = 0x0103;
    private static final int TAG_JPEG_IF = 0x0201;
    private static final int TAG_JPEG_IF_LENGTH = 0x0202;

    /** Read the TIFF structure at {@code [base, end)}. Never throws. */
    static Tiff readTiff(byte[] b, int base, int end) {
        Tiff t = new Tiff();
        try {
            if (base < 0 || end > b.length || end - base < 8) {
                t.notInspected = "the TIFF header is shorter than 8 bytes";
                return t;
            }
            boolean le;
            if (b[base] == 'I' && b[base + 1] == 'I') le = true;
            else if (b[base] == 'M' && b[base + 1] == 'M') le = false;
            else {
                t.notInspected = "not a TIFF header";
                return t;
            }
            if (u16(b, base + 2, le) != 42) {
                t.notInspected = "not a TIFF header (no 42)";
                return t;
            }
            Set<Long> visited = new HashSet<>();
            long ifd0 = u32(b, base + 4, le);
            long next = walkIfd(b, base, end, le, ifd0, 0, visited, t);
            if (next > 0 && t.notInspected == null) walkIfd(b, base, end, le, next, 1, visited, t);
        } catch (RuntimeException e) {
            t.notInspected = "the TIFF structure could not be read (" + e.getClass().getSimpleName() + ")";
        }
        return t;
    }

    /** Walk one IFD (kind 0 = IFD0, 1 = IFD1, 2 = the Exif IFD); returns the next IFD's offset (0 for none). */
    private static long walkIfd(byte[] b, int base, int end, boolean le, long off, int kind, Set<Long> visited, Tiff t) {
        if (off <= 0) return 0;
        if (!visited.add(off)) {
            t.notInspected = "an IFD offset loops back to a directory already read";
            return 0;
        }
        long at = base + off;
        if (at < base || at + 2 > end) {
            t.notInspected = "an IFD offset points outside the metadata block";
            return 0;
        }
        int count = u16(b, (int) at, le);
        int read = count;
        if (count > ImageForensics.MAX_IFD_ENTRIES) {
            read = ImageForensics.MAX_IFD_ENTRIES;
            t.notInspected = "an IFD declares more than " + ImageForensics.MAX_IFD_ENTRIES + " entries";
        }
        long exifOffset = 0;
        for (int i = 0; i < read; i++) {
            long e = at + 2 + 12L * i;
            if (e + 12 > end) {
                t.notInspected = "an IFD's entries run past the metadata block";
                return 0;
            }
            int tag = u16(b, (int) e, le);
            int type = u16(b, (int) e + 2, le);
            long n = u32(b, (int) e + 4, le);
            if (PERSONAL_TAGS.containsKey(tag)) {
                t.personal.add(PERSONAL_TAGS.get(tag)); // the name only; the value is never read
                continue;
            }
            if (tag == TAG_GPS_IFD) {
                t.gps = true; // presence only; the GPS directory is never read
                continue;
            }
            switch (tag) {
                // Make / Model / Software are the main image's (IFD0): the thumbnail's IFD1 never overrides them
                case TAG_MAKE -> { if (kind == 0) t.make = ascii(b, base, end, le, (int) e, type, n, t); }
                case TAG_MODEL -> { if (kind == 0) t.model = ascii(b, base, end, le, (int) e, type, n, t); }
                case TAG_SOFTWARE -> { if (kind == 0) t.software = ascii(b, base, end, le, (int) e, type, n, t); }
                case TAG_DATETIME -> { if (kind == 0) t.dateTime = ascii(b, base, end, le, (int) e, type, n, t); }
                case TAG_DATETIME_ORIGINAL -> { if (kind != 1) t.dateTimeOriginal = ascii(b, base, end, le, (int) e, type, n, t); }
                case TAG_ORIENTATION -> { if (kind == 0 && type == 3) t.orientation = u16(b, (int) e + 8, le); }
                case TAG_EXIF_IFD -> { if (kind == 0) exifOffset = scalar(b, (int) e, type, le); }
                case TAG_COMPRESSION -> { if (kind == 1) t.thumbCompression = (int) scalar(b, (int) e, type, le); }
                case TAG_JPEG_IF -> { if (kind == 1) t.thumbOffset = scalar(b, (int) e, type, le); }
                case TAG_JPEG_IF_LENGTH -> { if (kind == 1) t.thumbLength = scalar(b, (int) e, type, le); }
                default -> { }
            }
        }
        long nextAt = at + 2 + 12L * count;
        long next = (count == read && nextAt + 4 <= end) ? u32(b, (int) nextAt, le) : 0;
        if (exifOffset > 0) walkIfd(b, base, end, le, exifOffset, 2, visited, t);
        return kind == 0 ? next : 0;
    }

    private static long scalar(byte[] b, int e, int type, boolean le) {
        return type == 3 ? u16(b, e + 8, le) : u32(b, e + 8, le);
    }

    /** An ASCII tag's value, cleaned and capped; null (and the block marked) when it points outside the block. */
    private static String ascii(byte[] b, int base, int end, boolean le, int e, int type, long n, Tiff t) {
        if (type != 2 || n <= 0) return null;
        long len = Math.min(n, 4096);
        long at = n <= 4 ? e + 8 : base + u32(b, e + 8, le);
        if (at < base || at + len > end) {
            t.notInspected = "a tag's value points outside the metadata block";
            return null;
        }
        int stop = (int) at;
        while (stop < at + len && b[stop] != 0) stop++;
        return ImageForensics.clean(new String(b, (int) at, stop - (int) at, StandardCharsets.ISO_8859_1));
    }

    // ------------------------------------------------------------------ MPF (JPEG APP2 "MPF\0")

    /**
     * The MP index of an APP2 "MPF" segment whose TIFF header is at {@code header}: one {@code {absoluteOffset,
     * size}} pair per image (the first image's offset is 0, i.e. the start of the file). Null when unreadable.
     */
    static List<long[]> readMpf(byte[] b, int header, int end) {
        try {
            if (end - header < 8) return null;
            boolean le;
            if (b[header] == 'I' && b[header + 1] == 'I') le = true;
            else if (b[header] == 'M' && b[header + 1] == 'M') le = false;
            else return null;
            long ifd = u32(b, header + 4, le);
            long at = header + ifd;
            if (ifd <= 0 || at + 2 > end) return null;
            int count = Math.min(u16(b, (int) at, le), ImageForensics.MAX_IFD_ENTRIES);
            for (int i = 0; i < count; i++) {
                long e = at + 2 + 12L * i;
                if (e + 12 > end) return null;
                int tag = u16(b, (int) e, le);
                if (tag != 0xB002) continue;
                long n = u32(b, (int) e + 4, le);
                long valueAt = header + u32(b, (int) e + 8, le);
                if (n % 16 != 0 || n / 16 > 64 || valueAt < header || valueAt + n > end) return null;
                List<long[]> images = new ArrayList<>();
                for (int k = 0; k < n / 16; k++) {
                    int p = (int) (valueAt + 16L * k);
                    long size = u32(b, p + 4, le);
                    long off = u32(b, p + 8, le);
                    images.add(new long[]{off == 0 ? 0 : header + off, size});
                }
                return images;
            }
            return null;
        } catch (RuntimeException e) {
            return null;
        }
    }

    // ------------------------------------------------------------------ XMP, as bounded text

    /** What an XMP packet states, found by bounded regular expressions over its text. */
    static final class Xmp {
        String creatorTool;
        String createDate;
        String modifyDate;
        final List<String> historyAgents = new ArrayList<>();
        final List<String> historyActions = new ArrayList<>();
        boolean containerDirectory;
        final List<Long> containerLengths = new ArrayList<>();
        final List<String> containerSemantics = new ArrayList<>();
        Long microVideoOffset;
        final Set<String> personal = new LinkedHashSet<>();
        String notInspected;
    }

    private static final int XMP_VALUE = 400;
    private static final int XMP_MATCHES = 64;

    static Xmp scanXmp(byte[] b, int off, int len) {
        Xmp x = new Xmp();
        try {
            String s = new String(b, off, Math.max(0, len), StandardCharsets.UTF_8);
            if (s.length() > ImageForensics.MAX_XMP_CHARS) {
                s = s.substring(0, ImageForensics.MAX_XMP_CHARS);
                x.notInspected = "the XMP packet is longer than " + ImageForensics.MAX_XMP_CHARS + " characters";
            }
            x.creatorTool = first(s, "xmp:CreatorTool");
            x.createDate = first(s, "xmp:CreateDate");
            x.modifyDate = first(s, "xmp:ModifyDate");
            x.historyAgents.addAll(all(s, "stEvt:softwareAgent"));
            x.historyActions.addAll(all(s, "stEvt:action"));
            x.containerDirectory = s.contains("Container:Directory");
            if (x.containerDirectory) {
                for (String v : all(s, "Item:Length")) {
                    Long n = number(v);
                    if (n != null) x.containerLengths.add(n);
                }
                x.containerSemantics.addAll(all(s, "Item:Semantic"));
            }
            x.microVideoOffset = number(first(s, "GCamera:MicroVideoOffset"));
            if (s.contains("dc:creator")) x.personal.add("XMP dc:creator");
            if (s.contains("photoshop:AuthorsPosition")) x.personal.add("XMP photoshop:AuthorsPosition");
        } catch (RuntimeException e) {
            x.notInspected = "the XMP packet could not be read (" + e.getClass().getSimpleName() + ")";
        }
        return x;
    }

    private static Pattern attr(String name) {
        return Pattern.compile("(?<![A-Za-z0-9_:])" + Pattern.quote(name) + "\\s{0,8}=\\s{0,8}[\"']([^\"'<]{0," + XMP_VALUE + "})[\"']");
    }

    private static Pattern elem(String name) {
        return Pattern.compile("<" + Pattern.quote(name) + "(?:\\s[^>]{0,200})?>([^<]{0," + XMP_VALUE + "})</" + Pattern.quote(name) + ">");
    }

    private static final Map<String, Pattern[]> PATTERNS = new LinkedHashMap<>();

    private static synchronized Pattern[] patterns(String name) {
        return PATTERNS.computeIfAbsent(name, n -> new Pattern[]{attr(n), elem(n)});
    }

    private static String first(String s, String name) {
        List<String> a = all(s, name);
        return a.isEmpty() ? null : a.get(0);
    }

    /** Every value of {@code name}, attribute form then element form, in document order of each; cleaned. */
    private static List<String> all(String s, String name) {
        List<int[]> hits = new ArrayList<>();
        List<String> vals = new ArrayList<>();
        for (Pattern p : patterns(name)) {
            Matcher m = p.matcher(s);
            while (m.find() && vals.size() < XMP_MATCHES) {
                hits.add(new int[]{m.start(), vals.size()});
                vals.add(ImageForensics.clean(m.group(1)));
            }
        }
        hits.sort((x, y) -> Integer.compare(x[0], y[0]));
        List<String> out = new ArrayList<>();
        for (int[] h : hits) out.add(vals.get(h[1]));
        return out;
    }

    private static Long number(String v) {
        if (v == null) return null;
        String t = v.trim();
        if (t.isEmpty() || t.length() > 15 || !t.chars().allMatch(Character::isDigit)) return null;
        return Long.parseLong(t);
    }

    // ------------------------------------------------------------------ PNG text chunks

    /** A PNG text chunk: its keyword and (for a non-personal keyword) its text, cleaned and capped. */
    record PngText(String keyword, String text, boolean truncated, boolean unreadable, byte[] raw) {
    }

    /** Keywords whose text is personal: reported as present, never read. Compared case-insensitively. */
    /** An uncompressed text is read up to this many bytes: only its first 160 characters are ever kept. */
    private static final int TEXT_BYTES = 4096;

    static final Set<String> PERSONAL_PNG_KEYWORDS = Set.of("author", "comment", "description");

    /**
     * Read a tEXt / zTXt / iTXt chunk's data {@code [off, off+len)}. {@code budget[0]} is the bytes this file may
     * still inflate; a compressed text is inflated up to {@link ImageForensics#MAX_INFLATE_PER_CHUNK} and the
     * budget, never further (a bomb reads as truncated, not as a hang). {@code raw} carries the decoded bytes of
     * an XMP iTXt so the caller can scan it; it is null for every other keyword.
     */
    static PngText readText(String type, byte[] b, int off, int len, int[] budget) {
        try {
            int end = off + len;
            int nul = indexOf(b, off, end, (byte) 0);
            if (nul < 0 || nul == off || nul - off > 79) return new PngText(null, null, false, true, null);
            String keyword = ImageForensics.clean(new String(b, off, nul - off, StandardCharsets.ISO_8859_1));
            boolean personal = PERSONAL_PNG_KEYWORDS.contains(keyword.toLowerCase(Locale.ROOT));
            boolean xmp = "XML:com.adobe.xmp".equals(keyword);
            byte[] body;
            boolean truncated = false;
            boolean utf8 = false;
            switch (type) {
                case "tEXt" -> body = slice(b, nul + 1, Math.min(end, nul + 1 + TEXT_BYTES));
                case "zTXt" -> {
                    if (nul + 2 > end) return new PngText(keyword, null, false, true, null);
                    boolean[] cut = new boolean[1];
                    body = inflate(b, nul + 2, end - nul - 2, budget, cut);
                    truncated = cut[0];
                    if (body == null) return new PngText(keyword, null, truncated, !truncated, null);
                }
                case "iTXt" -> {
                    if (nul + 3 > end) return new PngText(keyword, null, false, true, null);
                    boolean compressed = b[nul + 1] != 0;
                    int lang = indexOf(b, nul + 3, end, (byte) 0);
                    int trans = lang < 0 ? -1 : indexOf(b, lang + 1, end, (byte) 0);
                    if (trans < 0) return new PngText(keyword, null, false, true, null);
                    utf8 = true;
                    if (compressed) {
                        boolean[] cut = new boolean[1];
                        body = inflate(b, trans + 1, end - trans - 1, budget, cut);
                        truncated = cut[0];
                        if (body == null) return new PngText(keyword, null, truncated, !truncated, null);
                    } else {
                        body = slice(b, trans + 1, Math.min(end, trans + 1 + (xmp ? 4 * ImageForensics.MAX_XMP_CHARS : TEXT_BYTES)));
                    }
                }
                default -> {
                    return new PngText(keyword, null, false, true, null);
                }
            }
            if (personal) return new PngText(keyword, null, truncated, false, null); // never read
            if (xmp) return new PngText(keyword, null, truncated, false, body);
            String text = new String(body, utf8 ? StandardCharsets.UTF_8 : StandardCharsets.ISO_8859_1);
            return new PngText(keyword, ImageForensics.clean(text), truncated, false, null);
        } catch (RuntimeException e) {
            return new PngText(null, null, false, true, null);
        }
    }

    /**
     * Inflate at most {@code min(MAX_INFLATE_PER_CHUNK, budget[0])} bytes. Sets {@code truncated[0]} when the
     * stream holds more; returns null for a stream that is not valid zlib data.
     */
    static byte[] inflate(byte[] b, int off, int len, int[] budget, boolean[] truncated) {
        int cap = Math.min(ImageForensics.MAX_INFLATE_PER_CHUNK, Math.max(0, budget[0]));
        if (cap <= 0) {
            truncated[0] = true;
            return new byte[0];
        }
        Inflater inf = new Inflater();
        try {
            inf.setInput(b, off, len);
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int idle = 0;
            while (!inf.finished() && out.size() < cap) {
                int k = inf.inflate(buf, 0, Math.min(buf.length, cap - out.size()));
                if (k == 0) {
                    if (inf.needsInput() || inf.needsDictionary() || ++idle > 4) break;
                    continue;
                }
                idle = 0;
                out.write(buf, 0, k);
            }
            budget[0] -= out.size();
            if (!inf.finished()) {
                if (out.size() >= cap) truncated[0] = true;
                else return null; // the stream ended early or is corrupt
            }
            return out.toByteArray();
        } catch (DataFormatException e) {
            return null;
        } finally {
            inf.end();
        }
    }

    // ------------------------------------------------------------------ bytes

    static int u16(byte[] b, int at, boolean le) {
        int x = b[at] & 0xFF, y = b[at + 1] & 0xFF;
        return le ? (y << 8) | x : (x << 8) | y;
    }

    static long u32(byte[] b, int at, boolean le) {
        long a = b[at] & 0xFF, c = b[at + 1] & 0xFF, d = b[at + 2] & 0xFF, e = b[at + 3] & 0xFF;
        return le ? (e << 24) | (d << 16) | (c << 8) | a : (a << 24) | (c << 16) | (d << 8) | e;
    }

    private static int indexOf(byte[] b, int from, int to, byte v) {
        for (int i = Math.max(0, from); i < to; i++) if (b[i] == v) return i;
        return -1;
    }

    private static byte[] slice(byte[] b, int from, int to) {
        byte[] out = new byte[Math.max(0, to - from)];
        System.arraycopy(b, from, out, 0, out.length);
        return out;
    }
}
