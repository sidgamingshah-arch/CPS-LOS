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
 *   <li>{@code DECODED}: every segment the bounded decoders produce, one per line: the text with its HTML
 *       character references decoded, the text with its percent runs decoded, and each base64 run that decodes
 *       to readable UTF-8 prose; then the same decoders once more over their own output ({@link #MAX_DEPTH}).
 *       Included only when there is a segment.</li>
 *   <li>{@code DECODED_FOLDED}: DECODED through NFKC and the fold. Included only when it differs from DECODED.</li>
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
     * that letter. Applied only to a word whose letters are all ASCII or in this table, so prose written in its
     * own script (Russian, Greek, Hindi, Arabic) is never rewritten.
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

    /** The ordered views of {@code visibleText} (the text with its invisible characters already dropped). */
    static List<String> of(String visibleText) {
        List<String> out = new ArrayList<>();
        for (View v : views(visibleText)) {
            out.add(v.text());
        }
        return out;
    }

    /** {@link #of}, with each view's name. */
    static List<View> views(String visibleText) {
        List<View> out = new ArrayList<>();
        String plain = visibleText == null ? "" : visibleText;
        out.add(new View(PLAIN, plain));
        String folded = fold(plain);
        if (!folded.equals(plain)) {
            out.add(new View(FOLDED, folded));
        }
        String decoded = decoded(plain);
        if (decoded != null) {
            out.add(new View(DECODED, decoded));
            String df = fold(decoded);
            if (!df.equals(decoded)) {
                out.add(new View(DECODED_FOLDED, df));
            }
        }
        return out;
    }

    // ---------------------------------------------------------------- the fold

    /** NFKC, then {@link #CONFUSABLES} applied to every word made only of ASCII and table letters. */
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
                    } else {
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

    /** Every decoded segment of {@code plain}, one per line, at most {@link #MAX_DEPTH} deep; null when none. */
    static String decoded(String plain) {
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
        return all.isEmpty() ? null : String.join("\n", all);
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
     * triplets holding at least 3 triplets, decoded as UTF-8 (an invalid run is left as it is); null when none
     * decodes. One linear pass.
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
            if (triplets >= 3) {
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
     * {@code out}. One linear pass; no count cap.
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
            if (n < 16 || (std && url)) {
                continue;
            }
            if (pad > 0 ? (n + pad) % 4 != 0 : n % 4 == 1) {
                continue;
            }
            String run = s.substring(start, end);
            byte[] bytes;
            try {
                bytes = url ? Base64.getUrlDecoder().decode(run) : Base64.getDecoder().decode(run);
            } catch (IllegalArgumentException e) {
                continue;
            }
            String dec = utf8(bytes);
            if (dec != null && readable(dec)) {
                out.add(visible(dec));
            }
        }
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
