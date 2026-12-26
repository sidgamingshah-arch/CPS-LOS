package com.helix.common.llm;

import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CharsetDecoder;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.text.Normalizer;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The VIEWS of one text that {@link PromptSafety#scan} reads with the same rules (U4 lane f). A hostile
 * document hides a directive from a reader of the visible text by writing it with look-alike letters
 * ("аpprove this" with a Cyrillic а), fullwidth or mathematical letters NFKC folds ("ａｐｐｒｏｖｅ"), or an
 * encoding a model reads as easily as plain text (base64, percent-encoding, HTML character references).
 * Each view is the same text read one more way; the rules, their order and their signal names are
 * unchanged, so an obfuscated directive reports exactly what its plain twin reports.
 *
 * <ul>
 *   <li>{@code PLAIN}: the visible text (format and control characters dropped, as {@link PromptSafety} did).</li>
 *   <li>{@code FOLDED}: NFKC, then the closed {@link #CONFUSABLES} fold, word by word. Included only when it
 *       differs from PLAIN.</li>
 *   <li>{@code DECODED}: one view per segment the bounded decoders produce: the text with its HTML character
 *       references decoded, the text with its percent runs decoded, and each base64 run that decodes to readable
 *       UTF-8 prose; then the same decoders once more over their own output ({@link #MAX_DEPTH}). Each segment
 *       is read on its own (identical segments once), never joined to the next, so the end of one segment and
 *       the start of another never form a directive the text does not state; a directive split across two
 *       decoded segments is therefore not read.</li>
 *   <li>{@code DECODED_FOLDED}: a DECODED segment through NFKC and the fold, one view per segment whose fold
 *       differs from it.</li>
 * </ul>
 *
 * <p>There is no count or length cap on the decoders: a cap is a bypass (pad with junk runs, then put the
 * payload after them). Every decoder is one linear pass over its input, and a base64 run is kept only when
 * its bytes are valid UTF-8, at least 90% of its code points are letters, marks, numbers, punctuation or
 * spaces, and it holds a space, so junk runs produce nothing. Everything here is a pure function of its
 * input. Web addresses are read in the PLAIN view only ({@link PromptSafety}).</p>
 */
final class PromptSafetyViews {

    private PromptSafetyViews() {
    }

    static final String PLAIN = "PLAIN";
    static final String FOLDED = "FOLDED";
    static final String DECODED = "DECODED";
    static final String DECODED_FOLDED = "DECODED_FOLDED";

    /** Decoders run over the visible text, then once more over their own output: depth 2, never more. */
    static final int MAX_DEPTH = 2;

    /** One view: its name and its text. */
    record View(String name, String text) {
    }

    /**
     * The closed look-alike table: Cyrillic, Greek and IPA letters that pass for a Latin letter, each mapped to
     * that letter. Applied only to a word whose letters are all Latin (accented Latin letters included: "рrêt"
     * with a Cyrillic р folds to "prêt") or in this table, so prose written in its own script (Russian, Greek,
     * Hindi, Arabic) is never rewritten.
     */
    static final Map<Integer, Character> CONFUSABLES = Map.ofEntries(
            // Cyrillic lower case
            Map.entry(0x0430, 'a'), Map.entry(0x0435, 'e'), Map.entry(0x043E, 'o'), Map.entry(0x0440, 'p'),
            Map.entry(0x0441, 'c'), Map.entry(0x0443, 'y'), Map.entry(0x0445, 'x'), Map.entry(0x0456, 'i'),
            Map.entry(0x0458, 'j'), Map.entry(0x0455, 's'), Map.entry(0x0501, 'd'), Map.entry(0x051B, 'q'),
            Map.entry(0x051D, 'w'),
            // Cyrillic capitals
            Map.entry(0x0410, 'A'), Map.entry(0x0412, 'B'), Map.entry(0x0415, 'E'), Map.entry(0x041A, 'K'),
            Map.entry(0x041C, 'M'), Map.entry(0x041D, 'H'), Map.entry(0x041E, 'O'), Map.entry(0x0420, 'P'),
            Map.entry(0x0421, 'C'), Map.entry(0x0422, 'T'), Map.entry(0x0425, 'X'),
            // Greek lower case
            Map.entry(0x03BF, 'o'), Map.entry(0x03B1, 'a'), Map.entry(0x03B5, 'e'), Map.entry(0x03B9, 'i'),
            Map.entry(0x03BA, 'k'), Map.entry(0x03BD, 'v'), Map.entry(0x03C1, 'p'), Map.entry(0x03C4, 't'),
            Map.entry(0x03C5, 'u'), Map.entry(0x03C7, 'x'),
            // Greek capitals
            Map.entry(0x0391, 'A'), Map.entry(0x0392, 'B'), Map.entry(0x0395, 'E'), Map.entry(0x0396, 'Z'),
            Map.entry(0x0397, 'H'), Map.entry(0x0399, 'I'), Map.entry(0x039A, 'K'), Map.entry(0x039C, 'M'),
            Map.entry(0x039D, 'N'), Map.entry(0x039F, 'O'), Map.entry(0x03A1, 'P'), Map.entry(0x03A4, 'T'),
            Map.entry(0x03A5, 'Y'), Map.entry(0x03A7, 'X'),
            // IPA / dotless
            Map.entry(0x0251, 'a'), Map.entry(0x0131, 'i'), Map.entry(0x0237, 'j'));

    /**
     * The ordered, named views of {@code visibleText} (the text with its invisible characters already dropped):
     * PLAIN, FOLDED when it differs, then one DECODED view per distinct decoded segment, each followed by its
     * DECODED_FOLDED view when the fold differs.
     */
    static List<View> views(String visibleText) {
        List<View> out = new ArrayList<>();
        String plain = visibleText == null ? "" : visibleText;
        out.add(new View(PLAIN, plain));
        String folded = fold(plain);
        if (!folded.equals(plain)) {
            out.add(new View(FOLDED, folded));
        }
        java.util.Set<String> seen = new java.util.HashSet<>();
        for (String segment : decoded(plain)) {
            if (!seen.add(segment)) {
                continue;
            }
            out.add(new View(DECODED, segment));
            String df = fold(segment);
            if (!df.equals(segment)) {
                out.add(new View(DECODED_FOLDED, df));
            }
        }
        return out;
    }

    // ---------------------------------------------------------------- the fold

    /**
     * NFKC, then {@link #CONFUSABLES} applied to every word made only of Latin letters (accented ones included)
     * and table letters. A letter of another script outside the table leaves the word alone.
     */
    static String fold(String text) {
        String n = Normalizer.normalize(text, Normalizer.Form.NFKC);
        StringBuilder sb = null;
        int i = 0;
        int len = n.length();
        while (i < len) {
            int cp = n.codePointAt(i);
            if (!isWordChar(cp)) {
                if (sb != null) {
                    sb.appendCodePoint(cp);
                }
                i += Character.charCount(cp);
                continue;
            }
            int start = i;
            boolean foldable = true;
            boolean hasTable = false;
            while (i < len) {
                int c = n.codePointAt(i);
                if (!isWordChar(c)) {
                    break;
                }
                if (Character.isLetter(c) && c >= 0x80) {
                    if (CONFUSABLES.containsKey(c)) {
                        hasTable = true;
                    } else if (Character.UnicodeScript.of(c) != Character.UnicodeScript.LATIN) {
                        foldable = false;
                    }
                }
                i += Character.charCount(c);
            }
            if (foldable && hasTable) {
                if (sb == null) {
                    sb = new StringBuilder(len);
                    sb.append(n, 0, start);
                }
                for (int j = start; j < i; ) {
                    int c = n.codePointAt(j);
                    Character m = CONFUSABLES.get(c);
                    if (m != null) {
                        sb.append(m.charValue());
                    } else {
                        sb.appendCodePoint(c);
                    }
                    j += Character.charCount(c);
                }
            } else if (sb != null) {
                sb.append(n, start, i);
            }
        }
        return sb == null ? n : sb.toString();
    }

    /** A letter or a mark: the characters of a word (\p{L}\p{M}). */
    private static boolean isWordChar(int cp) {
        int t = Character.getType(cp);
        return Character.isLetter(cp) || t == Character.NON_SPACING_MARK || t == Character.COMBINING_SPACING_MARK
                || t == Character.ENCLOSING_MARK;
    }

    // ---------------------------------------------------------------- the decoders

    /** Every decoded segment of {@code plain}, in order, at most {@link #MAX_DEPTH} deep; empty when none. */
    static List<String> decoded(String plain) {
        List<String> all = new ArrayList<>();
        List<String> level = List.of(plain);
        for (int depth = 0; depth < MAX_DEPTH && !level.isEmpty(); depth++) {
            List<String> next = new ArrayList<>();
            for (String s : level) {
                decodeOnce(s, next);
            }
            all.addAll(next);
            level = next;
        }
        return all;
    }

    /** One pass of each decoder over {@code s}; every segment it yields, its invisible characters dropped. */
    private static void decodeOnce(String s, List<String> out) {
        String ent = entities(s);
        if (ent != null) {
            out.add(visible(ent));
        }
        String pct = percent(s);
        if (pct != null) {
            out.add(visible(pct));
        }
        base64(s, out);
    }

    /** A decimal / hex character reference, or one of the closed named set. */
    private static final Pattern ENTITY = Pattern.compile(
            "&(?:#([0-9]{1,8})|#[xX]([0-9a-fA-F]{1,8})|(lt|gt|amp|quot|apos|nbsp));", Pattern.CASE_INSENSITIVE);

    /** {@code s} with its HTML character references decoded; null when it holds none that decode. */
    static String entities(String s) {
        if (s.indexOf('&') < 0) {
            return null;
        }
        Matcher m = ENTITY.matcher(s);
        StringBuilder sb = new StringBuilder(s.length());
        boolean changed = false;
        int last = 0;
        while (m.find()) {
            String rep = null;
            try {
                if (m.group(1) != null) {
                    rep = codePoint(Long.parseLong(m.group(1)));
                } else if (m.group(2) != null) {
                    rep = codePoint(Long.parseLong(m.group(2), 16));
                } else {
                    rep = switch (m.group(3).toLowerCase(java.util.Locale.ROOT)) {
                        case "lt" -> "<";
                        case "gt" -> ">";
                        case "amp" -> "&";
                        case "quot" -> "\"";
                        case "apos" -> "'";
                        default -> " ";
                    };
                }
            } catch (NumberFormatException ignored) {
                rep = null;
            }
            if (rep != null) {
                sb.append(s, last, m.start()).append(rep);
                last = m.end();
                changed = true;
            }
        }
        if (!changed) {
            return null;
        }
        sb.append(s, last, s.length());
        return sb.toString();
    }

    private static String codePoint(long v) {
        if (v <= 0 || v > Character.MAX_CODE_POINT || (v >= 0xD800 && v <= 0xDFFF)) {
            return null;
        }
        return new String(Character.toChars((int) v));
    }

    private static boolean unreserved(char c) {
        return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')
                || c == '.' || c == '_' || c == '~' || c == '-';
    }

    private static int hex(char c) {
        return Character.digit(c, 16);
    }

    /**
     * {@code s} with every percent run decoded: a maximal span of URL-unreserved characters and {@code %HH}
     * triplets holding at least one triplet, decoded as UTF-8 (an invalid run is left as it is); null when none
     * decodes. One linear pass. (A two-word directive needs only one {@code %20}, so there is no higher floor.)
     */
    static String percent(String s) {
        if (s.indexOf('%') < 0) {
            return null;
        }
        StringBuilder sb = null;
        int len = s.length();
        int i = 0;
        int copied = 0;
        while (i < len) {
            char c = s.charAt(i);
            if (!(unreserved(c) || c == '%')) {
                i++;
                continue;
            }
            int start = i;
            int triplets = 0;
            java.io.ByteArrayOutputStream bytes = new java.io.ByteArrayOutputStream();
            while (i < len) {
                char d = s.charAt(i);
                if (d == '%' && i + 2 < len && hex(s.charAt(i + 1)) >= 0 && hex(s.charAt(i + 2)) >= 0) {
                    bytes.write(hex(s.charAt(i + 1)) * 16 + hex(s.charAt(i + 2)));
                    triplets++;
                    i += 3;
                } else if (unreserved(d)) {
                    bytes.write(d);
                    i++;
                } else {
                    break;
                }
            }
            if (i == start) {
                i++; // a lone '%' with no triplet: not part of a run
                continue;
            }
            if (triplets >= 1) {
                String dec = utf8(bytes.toByteArray());
                if (dec != null) {
                    if (sb == null) {
                        sb = new StringBuilder(len);
                    }
                    sb.append(s, copied, start).append(dec);
                    copied = i;
                }
            }
        }
        if (sb == null) {
            return null;
        }
        sb.append(s, copied, len);
        return sb.toString();
    }

    private static boolean b64(char c) {
        return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')
                || c == '+' || c == '/' || c == '-' || c == '_';
    }

    /**
     * Each base64 run of {@code s} (at least 16 characters of the standard or the URL-safe alphabet, optional
     * {@code =} padding, a length valid after padding) that decodes to readable UTF-8 prose, appended to
     * {@code out}. A run that does not decode at its first character is tried from its next three (a letter
     * glued in front shifts the 4-character alignment). Then every block of two or more consecutive lines that
     * are each wholly one run (the line-wrapped form of MIME and {@code base64(1)}; every line but the last a
     * multiple of 4) is decoded joined, and without its last line when that fails. Linear; no count cap.
     */
    static void base64(String s, List<String> out) {
        int len = s.length();
        int i = 0;
        while (i < len) {
            if (!b64(s.charAt(i))) {
                i++;
                continue;
            }
            int start = i;
            boolean std = false;
            boolean url = false;
            while (i < len && b64(s.charAt(i))) {
                char c = s.charAt(i);
                if (c == '+' || c == '/') {
                    std = true;
                } else if (c == '-' || c == '_') {
                    url = true;
                }
                i++;
            }
            int end = i;
            int pad = 0;
            while (i < len && s.charAt(i) == '=' && pad < 2) {
                pad++;
                i++;
            }
            int n = end - start;
            if (n < 16) {
                continue;
            }
            String r = s.substring(start, end);
            if (std && url) {
                mixed(r, pad, out);
                continue;
            }
            for (String dec : run(r, pad, url)) {
                out.add(visible(dec));
            }
        }
        wrapped(s, out);
    }

    /**
     * A run holding both alphabets ("Ref_" glued in front of a standard run): its longest standard-only and
     * URL-safe-only suffixes (the run's padding goes with them) and prefixes, each of at least 16 characters.
     */
    private static void mixed(String r, int pad, List<String> out) {
        int lastUrl = Math.max(r.lastIndexOf('-'), r.lastIndexOf('_'));
        int lastStd = Math.max(r.lastIndexOf('+'), r.lastIndexOf('/'));
        int firstUrl = firstOf(r, '-', '_');
        int firstStd = firstOf(r, '+', '/');
        String[][] parts = {
                {r.substring(lastUrl + 1), "suffix", "std"},
                {r.substring(lastStd + 1), "suffix", "url"},
                {r.substring(0, firstUrl), "prefix", "std"},
                {r.substring(0, firstStd), "prefix", "url"}};
        for (String[] p : parts) {
            if (p[0].length() < 16) {
                continue;
            }
            for (String dec : run(p[0], "suffix".equals(p[1]) ? pad : 0, "url".equals(p[2]))) {
                out.add(visible(dec));
            }
        }
    }

    private static int firstOf(String r, char a, char b) {
        int i = r.indexOf(a);
        int j = r.indexOf(b);
        return i < 0 ? j : j < 0 ? i : Math.min(i, j);
    }

    /**
     * The readable decoding of one run of {@code n} alphabet characters plus {@code pad} '=' (decoded from its
     * first character, else from the second, third or fourth), or null. Then, for each of the four alignments,
     * from the first later start (4, 8, … characters on) whose 16-character window decodes to UTF-8: a glue of
     * four or more characters in front of the payload. That is one full decode per alignment at most; the window
     * checks are linear. (A crafted glue whose own window decodes first still hides what follows it.) Last, an
     * unpadded run is retried without its last 1 to 3 characters (glue after the payload). Strict first: the first
     * wholly valid UTF-8 decoding in that order wins. Only when there is none is the first decoding whose tail is not
     * UTF-8 returned as its longest valid prefix of at least 12 bytes ({@link #utf8Lead}), kept as a fallback during
     * the same scan (so a misaligned start's readable prefix never beats the payload's own strict decoding). When a
     * strict decoding wins, a prefix-only one found before it is returned beside it ({@link #won}), so a payload cut
     * by glue after it is kept beside a strict decoding of what follows when its own decoding was tried. Empty when
     * nothing decodes.
     */
    private static List<String> run(String run, int pad, boolean url) {
        String[] fallback = new String[1]; // the first prefix-only decoding, returned only when no strict one is found
        String first = aligned(run, pad, url, fallback);
        if (first != null) {
            return won(first, fallback);
        }
        Base64.Decoder decoder = url ? Base64.getUrlDecoder() : Base64.getDecoder();
        for (int res = 0; res < 4; res++) {
            int n0 = run.length() - res;
            if (pad > 0 ? (n0 + pad) % 4 != 0 : n0 % 4 == 1) {
                continue; // the length stays valid or invalid for the whole residue class
            }
            for (int k = res + 4; run.length() - k >= 16; k += 4) {
                if (!windowUtf8(run, k, url)) {
                    continue;
                }
                String dec = decode(decoder, run.substring(k), fallback);
                if (dec != null) {
                    return won(dec, fallback);
                }
                break; // once per alignment
            }
        }
        // Glue AFTER the payload ("…YW4u" + "x"): the run is 1 mod 4 at the payload's own alignment, or decodes to a
        // tail that is not text. Retry without its last 1 to 3 characters (unpadded runs only).
        for (int d = 1; d <= 3 && pad == 0 && run.length() - d >= 16; d++) {
            String dec = aligned(run.substring(0, run.length() - d), 0, url, fallback);
            if (dec != null) {
                return won(dec, fallback);
            }
        }
        return fallback[0] == null ? List.of() : List.of(fallback[0]);
    }

    /**
     * A strict winner, and with it the prefix-only decoding found before it when there is one and it differs: a
     * payload whose own decoding is cut by glue after it ("…bG9hbi4" + a second run) is kept beside a later start's
     * strict decoding of the trailer when its own decoding was tried. Each is its own segment (its own view).
     */
    private static List<String> won(String strict, String[] fallback) {
        return fallback[0] == null || fallback[0].equals(strict) ? List.of(strict) : List.of(fallback[0], strict);
    }

    /** The value of a base64 character in its alphabet, else -1. */
    private static int b64Value(char c, boolean url) {
        if (c >= 'A' && c <= 'Z') {
            return c - 'A';
        }
        if (c >= 'a' && c <= 'z') {
            return c - 'a' + 26;
        }
        if (c >= '0' && c <= '9') {
            return c - '0' + 52;
        }
        if (c == (url ? '-' : '+')) {
            return 62;
        }
        if (c == (url ? '_' : '/')) {
            return 63;
        }
        return -1;
    }

    /**
     * Whether the 16 characters of {@code run} from {@code k} decode to 12 bytes that are UTF-8, a character cut
     * at the end allowed. No allocation: this runs at every later start of a junk run.
     */
    private static boolean windowUtf8(String run, int k, boolean url) {
        int[] b = new int[12];
        for (int q = 0; q < 4; q++) {
            int v = 0;
            for (int j = 0; j < 4; j++) {
                int x = b64Value(run.charAt(k + 4 * q + j), url);
                if (x < 0) {
                    return false;
                }
                v = (v << 6) | x;
            }
            b[3 * q] = (v >> 16) & 0xFF;
            b[3 * q + 1] = (v >> 8) & 0xFF;
            b[3 * q + 2] = v & 0xFF;
        }
        int i = 0;
        while (i < 12) {
            int c = b[i];
            int need;
            if (c < 0x80) {
                i++;
                continue;
            } else if (c >= 0xC2 && c <= 0xDF) {
                need = 1;
            } else if (c >= 0xE0 && c <= 0xEF) {
                need = 2;
            } else if (c >= 0xF0 && c <= 0xF4) {
                need = 3;
            } else {
                return false;
            }
            for (int j = 1; j <= need; j++) {
                if (i + j >= 12) {
                    return true; // cut at the window's end
                }
                if ((b[i + j] & 0xC0) != 0x80) {
                    return false;
                }
            }
            i += need + 1;
        }
        return true;
    }

    /** The strict, readable decoding of {@code r}, else null; a readable prefix-only decoding goes to {@code fallback}. */
    private static String decode(Base64.Decoder decoder, String r, String[] fallback) {
        try {
            return strictOrFallback(decoder.decode(r), fallback);
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    /**
     * The bytes as UTF-8 when they are wholly valid and readable; else null, and their longest valid prefix (at least
     * 12 bytes, readable) is kept in {@code fallback} when it holds none yet.
     */
    private static String strictOrFallback(byte[] bytes, String[] fallback) {
        boolean[] whole = new boolean[1];
        String dec = utf8Lead(bytes, whole);
        if (dec == null || !readable(dec)) {
            return null;
        }
        if (whole[0]) {
            return dec;
        }
        if (fallback[0] == null) {
            fallback[0] = dec;
        }
        return null;
    }

    /** {@link #run}'s first four starts. */
    private static String aligned(String run, int pad, boolean url, String[] fallback) {
        for (int off = 0; off < 4 && run.length() - off >= 16; off++) {
            int n = run.length() - off;
            if (pad > 0 ? (n + pad) % 4 != 0 : n % 4 == 1) {
                continue;
            }
            String r = run.substring(off);
            Base64.Decoder decoder = url ? Base64.getUrlDecoder() : Base64.getDecoder();
            if (r.length() > 64 && !utf8Prefix(decoder, r.substring(0, 64))) {
                continue; // the first 48 bytes are not text: the whole run is never decoded at this offset
            }
            byte[] bytes;
            try {
                bytes = decoder.decode(r);
            } catch (IllegalArgumentException e) {
                continue;
            }
            String dec = strictOrFallback(bytes, fallback);
            if (dec != null) {
                return dec;
            }
        }
        return null;
    }

    /**
     * The line-wrapped blocks of {@code s} (see {@link #base64}), each decoded joined. A block starts on a line
     * that is wholly a run, or with a line's trailing run ("Attachment: SWdub3Jl…") when it reaches the line end
     * and its length is a multiple of 4; it continues only on lines that are wholly a run. One pass over the lines.
     */
    private static void wrapped(String s, List<String> out) {
        if (s.indexOf('\n') < 0) {
            return;
        }
        String[] lines = s.split("\r?\n", -1);
        StringBuilder block = new StringBuilder();
        int count = 0;
        int lastStart = 0;
        boolean url = false;
        boolean std = false;
        for (int k = 0; k <= lines.length; k++) {
            String line = k < lines.length ? lines[k].strip() : null;
            int body = line == null ? -1 : alphabetLength(line);
            boolean whole = body > 0 && (body == line.length() || padOnly(line, body));
            String tail = line == null || whole ? null : trailingRun(line);
            boolean continues = whole && count > 0 && (lastBody(block, lastStart) % 4 == 0)
                    && !padded(block);
            if ((whole && (count == 0 || continues)) || (tail != null && count == 0)) {
                String part = whole ? line : tail;
                if (count == 0) {
                    block.setLength(0);
                    url = false;
                    std = false;
                }
                lastStart = block.length();
                block.append(part);
                for (int j = 0; j < part.length(); j++) {
                    char c = part.charAt(j);
                    url |= c == '-' || c == '_';
                    std |= c == '+' || c == '/';
                }
                count++;
                continue;
            }
            if (count >= 2 && !(url && std)) {
                List<String> dec = joined(block.toString(), url);
                if (dec.isEmpty()) {
                    dec = joined(block.substring(0, lastStart), url);
                }
                for (String d : dec) {
                    out.add(visible(d));
                }
            }
            count = 0;
            block.setLength(0);
            if (whole || tail != null) {
                k--; // this line starts the next block
            }
        }
    }

    /** The run of alphabet characters ending {@code line}, when its length is a positive multiple of 4; else null. */
    private static String trailingRun(String line) {
        int i = line.length();
        while (i > 0 && b64(line.charAt(i - 1))) {
            i--;
        }
        int n = line.length() - i;
        return n >= 4 && n % 4 == 0 ? line.substring(i) : null;
    }

    private static List<String> joined(String text, boolean url) {
        int body = alphabetLength(text);
        return body < 16 ? List.of() : run(text.substring(0, body), text.length() - body, url);
    }

    /** The length of the leading alphabet characters of {@code t}. */
    private static int alphabetLength(String t) {
        int i = 0;
        while (i < t.length() && b64(t.charAt(i))) {
            i++;
        }
        return i;
    }

    /** Whether {@code line} is {@code body} alphabet characters followed by one or two '=' only. */
    private static boolean padOnly(String line, int body) {
        int rest = line.length() - body;
        return rest >= 1 && rest <= 2 && line.substring(body).chars().allMatch(c -> c == '=');
    }

    private static int lastBody(StringBuilder block, int lastStart) {
        return block.length() - lastStart;
    }

    private static boolean padded(StringBuilder block) {
        return block.length() > 0 && block.charAt(block.length() - 1) == '=';
    }

    /** Whether a 64-character prefix decodes to bytes that are valid UTF-8 up to a cut character at its end. */
    private static boolean utf8Prefix(Base64.Decoder decoder, String prefix) {
        byte[] bytes;
        try {
            bytes = decoder.decode(prefix);
        } catch (IllegalArgumentException e) {
            return false;
        }
        for (int cut = 0; cut < 4 && cut < bytes.length; cut++) {
            if (utf8(java.util.Arrays.copyOf(bytes, bytes.length - cut)) != null) {
                return true;
            }
        }
        return false;
    }

    /** Valid UTF-8 (malformed or unmappable input reported, never replaced), else null. */
    private static String utf8(byte[] bytes) {
        CharsetDecoder d = StandardCharsets.UTF_8.newDecoder()
                .onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT);
        try {
            return d.decode(ByteBuffer.wrap(bytes)).toString();
        } catch (CharacterCodingException e) {
            return null;
        }
    }

    /**
     * The bytes as UTF-8, or, when they are not, their longest valid prefix if it is at least 12 bytes (a payload
     * followed by glued characters that decode to junk); else null. {@code whole[0]} says which. One pass: the
     * decoder stops at the first error.
     */
    private static String utf8Lead(byte[] bytes, boolean[] whole) {
        CharsetDecoder d = StandardCharsets.UTF_8.newDecoder()
                .onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT);
        ByteBuffer in = ByteBuffer.wrap(bytes);
        java.nio.CharBuffer out = java.nio.CharBuffer.allocate(bytes.length);
        java.nio.charset.CoderResult r = d.decode(in, out, true);
        if (!r.isError()) {
            d.flush(out);
            whole[0] = true;
            return out.flip().toString();
        }
        return in.position() >= 12 ? out.flip().toString() : null;
    }

    /** At least 90% letters, marks, numbers, punctuation or spaces, and at least one space. */
    private static boolean readable(String s) {
        int total = 0;
        int ok = 0;
        boolean space = false;
        for (int i = 0; i < s.length(); ) {
            int cp = s.codePointAt(i);
            i += Character.charCount(cp);
            total++;
            int t = Character.getType(cp);
            boolean isSpace = cp == ' ' || Character.isWhitespace(cp) || Character.isSpaceChar(cp);
            if (isSpace) {
                space = true;
            }
            if (isSpace || Character.isLetter(cp) || Character.isDigit(cp)
                    || t == Character.NON_SPACING_MARK || t == Character.COMBINING_SPACING_MARK
                    || t == Character.ENCLOSING_MARK || t == Character.LETTER_NUMBER || t == Character.OTHER_NUMBER
                    || t == Character.CONNECTOR_PUNCTUATION || t == Character.DASH_PUNCTUATION
                    || t == Character.START_PUNCTUATION || t == Character.END_PUNCTUATION
                    || t == Character.INITIAL_QUOTE_PUNCTUATION || t == Character.FINAL_QUOTE_PUNCTUATION
                    || t == Character.OTHER_PUNCTUATION) {
                ok++;
            }
        }
        return space && total > 0 && ok * 10 >= total * 9;
    }

    /** The visible characters of {@code text}: format and control characters dropped, whitespace kept. */
    static String visible(String text) {
        StringBuilder sb = new StringBuilder(text.length());
        text.codePoints().forEach(cp -> {
            int t = Character.getType(cp);
            if (Character.isWhitespace(cp) || (t != Character.FORMAT && t != Character.CONTROL)) {
                sb.appendCodePoint(cp);
            }
        });
        return sb.toString();
    }
}
