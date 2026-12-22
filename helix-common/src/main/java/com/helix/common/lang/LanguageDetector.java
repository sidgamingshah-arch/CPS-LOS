package com.helix.common.lang;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Deterministic language detection for a page or paragraph of a credit document (E3): no model, no network, the same
 * answer every run.
 *
 * <ol>
 *   <li><b>Script</b> — every letter is counted into its Unicode script range: Devanagari, Bengali, Gurmukhi, Gujarati,
 *       Odia, Tamil, Telugu, Kannada, Malayalam, Arabic, Latin. The dominant script names the candidate languages.</li>
 *   <li><b>Stop words</b> — a small model of each candidate's most frequent function words decides between languages
 *       that share a script (Hindi / Marathi / Nepali on Devanagari, Arabic / Urdu on the Arabic script, English /
 *       French on Latin; Bengali / Assamese are not split and read as Bengali). A script with one candidate needs no
 *       stop-word evidence.</li>
 *   <li><b>Confidence</b> — the dominant script's share of the letters, times the stop-word margin where the script is
 *       shared ({@code best / (best + second)}); with no stop-word evidence a shared script reads its default language
 *       at 0.6 of the share and says {@code SCRIPT_ONLY}. Fewer than {@value #MIN_LETTERS} letters (a table of
 *       figures, a signature line) is {@code und} at confidence 0 — never a guess.</li>
 * </ol>
 *
 * <p>The answer is a {@link Detection} with the share of every script seen, so a mixed page (an English balance sheet
 * with Hindi notes) is visible as such ({@code mixed} when a second script holds at least 20 % of the letters).</p>
 */
public final class LanguageDetector {

    /** Below this many letters the text is not language at all (figures, codes): {@code und}. */
    public static final int MIN_LETTERS = 4;
    /** A second script with at least this share of the letters makes the text {@code mixed}. */
    public static final double MIXED_SHARE = 0.20;
    public static final String UNDETERMINED = "und";
    public static final String METHOD = "SCRIPT_RANGES+STOP_WORDS";

    private LanguageDetector() {
    }

    /**
     * One detection.
     *
     * @param language     ISO 639-1 code ({@code und} when undetermined)
     * @param languageName the language's English name
     * @param script       the dominant script
     * @param confidence   0..1, deterministic (see the class note)
     * @param basis        {@code SCRIPT} (one candidate) | {@code STOP_WORDS} | {@code SCRIPT_ONLY} | {@code TOO_SHORT}
     * @param scripts      every script seen with its share of the letters, largest first
     * @param mixed        a second script holds at least {@value #MIXED_SHARE} of the letters
     * @param letters      letters counted
     * @param stopWordHits the stop words of the chosen language found
     */
    public record Detection(String language, String languageName, String script, double confidence, String basis,
                            Map<String, Double> scripts, boolean mixed, int letters, int stopWordHits) {
        public Map<String, Object> toMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("language", language);
            m.put("languageName", languageName);
            m.put("script", script);
            m.put("confidence", confidence);
            m.put("basis", basis);
            m.put("scripts", scripts);
            m.put("mixed", mixed);
            m.put("letters", letters);
            m.put("stopWordHits", stopWordHits);
            m.put("method", METHOD);
            return m;
        }

        public boolean determined() {
            return !UNDETERMINED.equals(language);
        }
    }

    // ------------------------------------------------------------------ the model

    private record ScriptRange(String script, int from, int to) {
    }

    private static final List<ScriptRange> RANGES = List.of(
            new ScriptRange("DEVANAGARI", 0x0900, 0x097F), new ScriptRange("DEVANAGARI", 0xA8E0, 0xA8FF),
            new ScriptRange("BENGALI", 0x0980, 0x09FF), new ScriptRange("GURMUKHI", 0x0A00, 0x0A7F),
            new ScriptRange("GUJARATI", 0x0A80, 0x0AFF), new ScriptRange("ODIA", 0x0B00, 0x0B7F),
            new ScriptRange("TAMIL", 0x0B80, 0x0BFF), new ScriptRange("TELUGU", 0x0C00, 0x0C7F),
            new ScriptRange("KANNADA", 0x0C80, 0x0CFF), new ScriptRange("MALAYALAM", 0x0D00, 0x0D7F),
            new ScriptRange("ARABIC", 0x0600, 0x06FF), new ScriptRange("ARABIC", 0x0750, 0x077F),
            new ScriptRange("ARABIC", 0x08A0, 0x08FF), new ScriptRange("ARABIC", 0xFB50, 0xFDFF),
            new ScriptRange("ARABIC", 0xFE70, 0xFEFF));

    /** Script → candidate languages, the default first. */
    private static final Map<String, List<String>> CANDIDATES = Map.ofEntries(
            Map.entry("DEVANAGARI", List.of("hi", "mr", "ne")),
            Map.entry("BENGALI", List.of("bn")),
            Map.entry("GURMUKHI", List.of("pa")),
            Map.entry("GUJARATI", List.of("gu")),
            Map.entry("ODIA", List.of("or")),
            Map.entry("TAMIL", List.of("ta")),
            Map.entry("TELUGU", List.of("te")),
            Map.entry("KANNADA", List.of("kn")),
            Map.entry("MALAYALAM", List.of("ml")),
            Map.entry("ARABIC", List.of("ar", "ur")),
            Map.entry("LATIN", List.of("en", "fr")));

    /** The order scripts are reported in when two shares tie (deterministic). */
    private static final List<String> SCRIPT_ORDER = List.of("LATIN", "DEVANAGARI", "ARABIC", "BENGALI", "GURMUKHI",
            "GUJARATI", "ODIA", "TAMIL", "TELUGU", "KANNADA", "MALAYALAM");

    public static final Map<String, String> NAMES = Map.ofEntries(
            Map.entry("en", "English"), Map.entry("fr", "French"), Map.entry("hi", "Hindi"), Map.entry("mr", "Marathi"),
            Map.entry("ne", "Nepali"), Map.entry("bn", "Bengali"), Map.entry("pa", "Punjabi"), Map.entry("gu", "Gujarati"),
            Map.entry("or", "Odia"), Map.entry("ta", "Tamil"), Map.entry("te", "Telugu"), Map.entry("kn", "Kannada"),
            Map.entry("ml", "Malayalam"), Map.entry("ar", "Arabic"), Map.entry("ur", "Urdu"),
            Map.entry(UNDETERMINED, "Undetermined"));

    /** The small stop-word model: each candidate's frequent function words (only shared scripts need one). */
    private static final Map<String, Set<String>> STOP = Map.of(
            "en", Set.of("the", "and", "of", "to", "in", "is", "for", "on", "with", "as", "by", "this", "that", "be",
                    "are", "shall", "from", "at", "or", "an", "which", "has", "have", "not", "its", "was", "will"),
            "fr", Set.of("le", "la", "les", "et", "des", "du", "de", "un", "une", "est", "pour", "dans", "sur", "par",
                    "avec", "que", "qui", "au", "aux", "ce", "cette", "sont", "pas", "ne", "se"),
            "hi", Set.of("का", "की", "के", "है", "हैं", "में", "और", "से", "को", "पर", "यह", "था", "थी", "एवं", "किया",
                    "गया", "द्वारा", "लिए", "नहीं", "भी", "हो", "तथा", "कि", "जो", "इस"),
            "mr", Set.of("आणि", "आहे", "आहेत", "या", "हा", "ही", "हे", "च्या", "चा", "ची", "चे", "मध्ये", "व", "नाही",
                    "होते", "केले", "करण्यात", "म्हणून", "आले", "त्या"),
            "ne", Set.of("र", "छ", "छन्", "को", "मा", "लाई", "पनि", "गरेको", "भएको", "हुन्छ", "थियो", "गर्न", "यो",
                    "त्यो", "हो", "भने"),
            "ar", Set.of("في", "من", "على", "إلى", "عن", "أن", "التي", "الذي", "هذا", "هذه", "مع", "كان", "قد", "و",
                    "أو", "بين", "كل", "لا", "ما", "هو", "هي"),
            "ur", Set.of("کے", "کی", "کا", "ہے", "ہیں", "میں", "اور", "سے", "کو", "پر", "یہ", "تھا", "گیا", "نہیں",
                    "بھی", "کہ", "جو", "اس"));

    /** Letters only Urdu writes on the Arabic script (ٹ ڈ ڑ ں ھ ہ ے ی‎ variants): evidence for {@code ur}. */
    private static final String URDU_LETTERS = "ٹڈڑںھہےۓ";

    private static final Pattern TOKEN_SPLIT = Pattern.compile("[^\\p{L}\\p{M}]+");

    // ------------------------------------------------------------------ detection

    public static Detection detect(String text) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        int letters = 0;
        int urduMarks = 0;
        if (text != null) {
            for (int i = 0; i < text.length(); ) {
                int cp = text.codePointAt(i);
                i += Character.charCount(cp);
                if (!Character.isLetter(cp)) continue;
                String script = scriptOf(cp);
                if (script == null) continue;
                counts.merge(script, 1, Integer::sum);
                letters++;
                if (URDU_LETTERS.indexOf(cp) >= 0) urduMarks++;
            }
        }
        Map<String, Double> shares = new LinkedHashMap<>();
        List<String> ordered = new ArrayList<>(counts.keySet());
        ordered.sort((a, b) -> {
            int c = Integer.compare(counts.get(b), counts.get(a));
            return c != 0 ? c : Integer.compare(SCRIPT_ORDER.indexOf(a), SCRIPT_ORDER.indexOf(b));
        });
        for (String s : ordered) shares.put(s, round((double) counts.get(s) / Math.max(1, letters)));
        if (letters < MIN_LETTERS || ordered.isEmpty()) {
            return new Detection(UNDETERMINED, NAMES.get(UNDETERMINED), ordered.isEmpty() ? null : ordered.get(0), 0.0,
                    "TOO_SHORT", shares, false, letters, 0);
        }
        String script = ordered.get(0);
        double share = shares.get(script);
        boolean mixed = ordered.size() > 1 && shares.get(ordered.get(1)) >= MIXED_SHARE;
        List<String> cands = CANDIDATES.getOrDefault(script, List.of(UNDETERMINED));
        if (cands.size() == 1) {
            String lang = cands.get(0);
            return new Detection(lang, NAMES.getOrDefault(lang, lang), script, round(share), "SCRIPT", shares, mixed,
                    letters, 0);
        }
        // a shared script: the stop-word model decides
        List<String> tokens = tokens(text);
        Map<String, Integer> hits = new LinkedHashMap<>();
        for (String c : cands) {
            Set<String> stop = STOP.getOrDefault(c, Set.of());
            int h = 0;
            for (String t : tokens) if (stop.contains(t)) h++;
            hits.put(c, h);
        }
        if ("ARABIC".equals(script) && urduMarks > 0) hits.merge("ur", urduMarks, Integer::sum);
        String best = cands.get(0);
        int bestHits = -1;
        int second = 0;
        for (String c : cands) {
            int h = hits.get(c);
            if (h > bestHits) {
                second = Math.max(second, bestHits);
                bestHits = h;
                best = c;
            } else {
                second = Math.max(second, h);
            }
        }
        if (bestHits <= 0) {
            String lang = cands.get(0);
            return new Detection(lang, NAMES.getOrDefault(lang, lang), script, round(share * 0.6), "SCRIPT_ONLY",
                    shares, mixed, letters, 0);
        }
        double margin = (double) bestHits / (bestHits + second);
        return new Detection(best, NAMES.getOrDefault(best, best), script, round(share * margin), "STOP_WORDS", shares,
                mixed, letters, bestHits);
    }

    /**
     * Theme O: the script holding the most letters of {@code text} (ties broken in the reporting order), or null when
     * it holds no letter of a known script. Unlike {@link #detect} it needs no minimum length, so a two-letter UI label
     * still reads its script.
     */
    public static String dominantScript(String text) {
        Map<String, Integer> counts = new LinkedHashMap<>();
        if (text == null) return null;
        for (int i = 0; i < text.length(); ) {
            int cp = text.codePointAt(i);
            i += Character.charCount(cp);
            if (!Character.isLetter(cp)) continue;
            String script = scriptOf(cp);
            if (script != null) counts.merge(script, 1, Integer::sum);
        }
        String best = null;
        for (String s : SCRIPT_ORDER) {
            Integer c = counts.get(s);
            if (c != null && (best == null || c > counts.get(best))) best = s;
        }
        return best;
    }

    /** Theme O: the script names {@link #dominantScript} can answer (a LANGUAGE record's {@code script} is one). */
    public static List<String> scripts() {
        return SCRIPT_ORDER;
    }

    /** Lower-cased word tokens (letters and combining marks kept, so Indic words stay whole). */
    public static List<String> tokens(String text) {
        List<String> out = new ArrayList<>();
        if (text == null) return out;
        for (String t : TOKEN_SPLIT.split(text.toLowerCase(Locale.ROOT))) {
            if (!t.isEmpty()) out.add(t);
        }
        return out;
    }

    static String scriptOf(int cp) {
        for (ScriptRange r : RANGES) {
            if (cp >= r.from() && cp <= r.to()) return r.script();
        }
        Character.UnicodeScript us;
        try {
            us = Character.UnicodeScript.of(cp);
        } catch (IllegalArgumentException e) {
            return null;
        }
        return us == Character.UnicodeScript.LATIN ? "LATIN" : null;
    }

    /** The language's English name, or the code itself when the model does not know it. */
    public static String nameOf(String code) {
        if (code == null) return null;
        return NAMES.getOrDefault(code.toLowerCase(Locale.ROOT), code);
    }

    /** The languages this detector can name (codes), in a fixed order. */
    public static List<String> supported() {
        return List.of("en", "fr", "hi", "mr", "ne", "bn", "pa", "gu", "or", "ta", "te", "kn", "ml", "ar", "ur");
    }

    /**
     * Digits written in Devanagari, Bengali, Gurmukhi, Gujarati, Odia, Tamil, Telugu, Kannada, Malayalam or
     * Arabic-Indic / Extended Arabic-Indic numerals, rewritten as ASCII digits — so a figure in an original and its
     * translation compare equal ("२,५०० " and "2,500").
     */
    public static String asciiDigits(String s) {
        if (s == null) return null;
        StringBuilder b = new StringBuilder(s.length());
        for (int i = 0; i < s.length(); ) {
            int cp = s.codePointAt(i);
            i += Character.charCount(cp);
            if (Character.isDigit(cp) && (cp < '0' || cp > '9')) {
                int v = Character.digit(cp, 10);
                if (v >= 0) {
                    b.append((char) ('0' + v));
                    continue;
                }
            }
            b.appendCodePoint(cp);
        }
        return b.toString();
    }

    private static double round(double v) {
        return Math.round(v * 100.0) / 100.0;
    }
}
