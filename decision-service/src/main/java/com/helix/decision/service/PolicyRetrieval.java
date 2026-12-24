package com.helix.decision.service;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The policy library's deterministic text machinery (F1), with no model and no external index:
 * <ul>
 *   <li>{@link #chunk}: a document's pages into passages — never across a page (a citation names one page), each
 *       under the section heading it falls in;</li>
 *   <li>{@link #rank}: Okapi BM25 (k1 = 1.2, b = 0.75) over the passages of the documents in force, with a coverage
 *       gate — a passage counts only when it holds at least {@link #MIN_COVERAGE} of the question's distinct terms,
 *       so a question the library does not address retrieves nothing (and the answer abstains) instead of the
 *       nearest-sounding paragraph;</li>
 *   <li>{@link #sentences} / {@link #markers}: the citation check a drafted answer must pass.</li>
 * </ul>
 * Same input, same output, every run.
 */
public final class PolicyRetrieval {

    public static final double K1 = 1.2;
    public static final double B = 0.75;
    /** A passage must hold at least this share of the question's distinct terms to be retrieved. */
    public static final double MIN_COVERAGE = 0.5;
    public static final int TOP_K = 5;
    static final int PASSAGE_CHARS = 700;

    private static final Set<String> STOP = Set.of(
            "a", "an", "and", "are", "as", "at", "be", "been", "being", "by", "can", "could", "do", "does", "for",
            "from", "had", "has", "have", "how", "i", "if", "in", "into", "is", "it", "its", "may", "me", "might",
            "must", "my", "no", "not", "of", "on", "or", "our", "shall", "should", "so", "such", "than", "that", "the",
            "their", "them", "then", "there", "these", "they", "this", "those", "to", "under", "upon", "us", "was",
            "we", "were", "what", "when", "where", "which", "while", "who", "whom", "why", "will", "with", "would",
            "you", "your", "any", "all", "each", "per", "also", "about", "tell", "please", "according", "say", "says",
            "said", "policy's", "bank's");

    private PolicyRetrieval() {
    }

    // ------------------------------------------------------------------ tokens

    /** Lower-case terms with the stop words dropped and a light, deterministic plural strip. */
    public static List<String> terms(String text) {
        List<String> out = new ArrayList<>();
        if (text == null) return out;
        for (String raw : text.toLowerCase(Locale.ROOT).split("[^a-z0-9%]+")) {
            String t = raw.replace("%", "");
            if (t.isEmpty() || STOP.contains(t)) continue;
            if (t.length() < 2 && !Character.isDigit(t.charAt(0))) continue;
            out.add(stem(t));
        }
        return out;
    }

    static String stem(String t) {
        if (t.length() > 4 && t.endsWith("ies")) return t.substring(0, t.length() - 3) + "y";
        if (t.length() > 4 && t.endsWith("sses")) return t.substring(0, t.length() - 2);
        if (t.length() > 3 && t.endsWith("s") && !t.endsWith("ss") && !t.endsWith("us") && !t.endsWith("is")) {
            return t.substring(0, t.length() - 1);
        }
        return t;
    }

    // ------------------------------------------------------------------ passages

    /** A passage before it is saved: its page, the section it falls in and its text. */
    public record Chunk(int page, String section, String text) {
    }

    private static final Pattern HEADING = Pattern.compile(
            "^(?:(?:section|chapter|part|clause|annex(?:ure)?)\\s+[0-9IVXA-Z.]+.{0,90}|\\d{1,2}(?:\\.\\d{1,2}){0,3}\\.?\\s+[A-Z][^.]{2,90}|[A-Z][A-Z0-9 ,&/()\\-]{3,90})$");

    /** Split page texts (page 1 first) into passages of about {@value #PASSAGE_CHARS} characters, page by page. */
    public static List<Chunk> chunk(List<String> pages) {
        List<Chunk> out = new ArrayList<>();
        String section = null;
        for (int p = 0; p < pages.size(); p++) {
            String page = pages.get(p) == null ? "" : pages.get(p).replace("\r", "");
            StringBuilder cur = new StringBuilder();
            String curSection = section;
            for (String line : page.split("\n")) {
                String l = line.strip();
                if (l.isEmpty()) {
                    if (cur.length() > PASSAGE_CHARS / 2) {
                        out.add(new Chunk(p + 1, curSection, cur.toString().strip()));
                        cur.setLength(0);
                        curSection = section;
                    }
                    continue;
                }
                if (l.length() <= 100 && HEADING.matcher(l).matches()) {
                    if (cur.length() > 0) {
                        out.add(new Chunk(p + 1, curSection, cur.toString().strip()));
                        cur.setLength(0);
                    }
                    section = l;
                    curSection = section;
                    continue;
                }
                if (cur.length() + l.length() + 1 > PASSAGE_CHARS && cur.length() > 0) {
                    out.add(new Chunk(p + 1, curSection, cur.toString().strip()));
                    cur.setLength(0);
                    curSection = section;
                }
                if (cur.length() > 0) cur.append(' ');
                cur.append(l);
            }
            if (cur.length() > 0) out.add(new Chunk(p + 1, curSection, cur.toString().strip()));
        }
        out.removeIf(c -> c.text().isBlank());
        return out;
    }

    // ------------------------------------------------------------------ ranking

    /** A passage to rank: its id and text. */
    public record Doc(long id, String text) {
    }

    /** A ranked passage: BM25 score, the share of the question's terms it holds, and which terms. */
    public record Hit(long id, double score, double coverage, List<String> matched) {
    }

    /** The question's distinct terms, in order. */
    public static List<String> queryTerms(String question) {
        return new ArrayList<>(new LinkedHashSet<>(terms(question)));
    }

    /** The question's distinct terms under {@code tokenizer}, in order. */
    public static List<String> queryTerms(String question, java.util.function.Function<String, List<String>> tokenizer) {
        return new ArrayList<>(new LinkedHashSet<>(tokenizer.apply(question)));
    }

    /**
     * Terms in ANY script (E3 cross-lingual retrieval): letters (with their combining marks) and digits of every
     * script, lower-cased; a Latin word gets the same stop list and plural strip as {@link #terms}; digits written in an
     * Indic or Arabic-Indic numeral read as ASCII. A Latin-only text tokenises exactly as {@link #terms} does.
     */
    public static List<String> unicodeTerms(String text) {
        List<String> out = new ArrayList<>();
        if (text == null) return out;
        String t = com.helix.common.lang.LanguageDetector.asciiDigits(text).toLowerCase(Locale.ROOT);
        for (String raw : t.split("[^\\p{L}\\p{M}\\p{Nd}%]+")) {
            if (raw.isEmpty()) continue;
            boolean latin = raw.chars().allMatch(ch -> ch < 0x0250);
            if (latin) {
                out.addAll(terms(raw));
            } else if (raw.codePointCount(0, raw.length()) >= 2) {
                out.add(raw);
            }
        }
        return out;
    }

    /** BM25 over {@code docs}; only passages over the coverage gate, best first, at most {@code k}. */
    public static List<Hit> rank(String question, List<Doc> docs, int k) {
        return rank(question, docs, k, PolicyRetrieval::terms);
    }

    /** {@link #rank(String, List, int)} under another tokenizer: the same BM25 and the same coverage gate. */
    public static List<Hit> rank(String question, List<Doc> docs, int k,
                                 java.util.function.Function<String, List<String>> tokenizer) {
        List<Hit> hits = new ArrayList<>();
        for (Scored s : bm25(question, docs, tokenizer)) {
            if (s.gateOpen()) hits.add(s.hit());
        }
        hits.sort(Comparator.comparingDouble(Hit::score).reversed().thenComparingLong(Hit::id));
        return hits.size() > k ? hits.subList(0, k) : hits;
    }

    /**
     * Week U5 (lane d): BM25 for EVERY doc, ungated and unsorted, in input order (rounded as {@link #rank} rounds).
     * {@link #rank} is this list filtered by the coverage gate, sorted and cut; hybrid retrieval reads a dense-only
     * passage's real BM25 numbers from here. A question with no terms, or no docs, is an empty list.
     */
    public static List<Hit> scored(String question, List<Doc> docs,
                                   java.util.function.Function<String, List<String>> tokenizer) {
        List<Hit> out = new ArrayList<>();
        for (Scored s : bm25(question, docs, tokenizer)) out.add(s.hit());
        return out;
    }

    /** One doc's BM25 hit, and whether the gate opened for it (decided on the UNROUNDED score and coverage). */
    private record Scored(Hit hit, boolean gateOpen) {
    }

    private static List<Scored> bm25(String question, List<Doc> docs,
                                     java.util.function.Function<String, List<String>> tokenizer) {
        List<String> q = queryTerms(question, tokenizer);
        if (q.isEmpty() || docs.isEmpty()) return List.of();
        int n = docs.size();
        Map<Long, Map<String, Integer>> tf = new HashMap<>();
        Map<Long, Integer> len = new HashMap<>();
        Map<String, Integer> df = new HashMap<>();
        long total = 0;
        for (Doc d : docs) {
            List<String> ts = tokenizer.apply(d.text());
            Map<String, Integer> f = new HashMap<>();
            for (String t : ts) f.merge(t, 1, Integer::sum);
            tf.put(d.id(), f);
            len.put(d.id(), ts.size());
            total += ts.size();
            for (String t : f.keySet()) df.merge(t, 1, Integer::sum);
        }
        double avg = Math.max(1.0, (double) total / n);
        List<Scored> hits = new ArrayList<>();
        for (Doc d : docs) {
            Map<String, Integer> f = tf.get(d.id());
            double score = 0;
            List<String> matched = new ArrayList<>();
            for (String t : q) {
                Integer c = f.get(t);
                if (c == null) continue;
                matched.add(t);
                int dft = df.getOrDefault(t, 0);
                double idf = Math.log(1 + (n - dft + 0.5) / (dft + 0.5));
                double l = len.get(d.id());
                score += idf * (c * (K1 + 1)) / (c + K1 * (1 - B + B * l / avg));
            }
            double coverage = (double) matched.size() / q.size();
            hits.add(new Scored(new Hit(d.id(), round(score), round(coverage), matched),
                    score > 0 && coverage >= MIN_COVERAGE));
        }
        return hits;
    }

    private static double round(double v) {
        return Math.round(v * 10000.0) / 10000.0;
    }

    // ------------------------------------------------------------------ the citation check

    private static final Pattern MARKER = Pattern.compile("\\[P(\\d{1,2})\\]");

    /**
     * A drafted answer's sentences, each with the citation markers that follow it. A sentence ends at {@code . ! ?}
     * followed by a space and a capital, a digit, an opening bracket or the end, or at a line break; markers written
     * just after the full stop belong to the sentence before them.
     */
    public static List<String> sentences(String text) {
        List<String> out = new ArrayList<>();
        if (text == null) return out;
        for (String line : text.replace("\r", "").split("\n")) {
            String l = line.strip().replaceFirst("^[-*•]\\s+", "").replaceFirst("^\\d+[.)]\\s+", "");
            if (l.isEmpty()) continue;
            int start = 0;
            int i = 0;
            while (i < l.length()) {
                char c = l.charAt(i);
                if (c == '.' || c == '!' || c == '?') {
                    int j = i + 1;
                    while (j < l.length() && (l.charAt(j) == '.' || l.charAt(j) == '!' || l.charAt(j) == '?')) j++;
                    // markers right after the terminator belong to this sentence
                    Matcher m = Pattern.compile("^(\\s*\\[P\\d{1,2}\\])+").matcher(l.substring(j));
                    if (m.find()) j += m.end();
                    boolean end = j >= l.length();
                    boolean breakHere = end || (Character.isWhitespace(l.charAt(j)) && j + 1 < l.length()
                            && (Character.isUpperCase(l.charAt(j + 1)) || l.charAt(j + 1) == '['
                            || l.charAt(j + 1) == '(' || Character.isDigit(l.charAt(j + 1))));
                    if (breakHere) {
                        String s = l.substring(start, j).strip();
                        if (!s.isEmpty()) out.add(s);
                        start = j;
                        i = j;
                        continue;
                    }
                }
                i++;
            }
            String tail = l.substring(start).strip();
            if (!tail.isEmpty()) out.add(tail);
        }
        // a fragment that is only markers belongs to the sentence before it
        List<String> merged = new ArrayList<>();
        for (String s : out) {
            if (MARKER.matcher(s).replaceAll("").strip().isEmpty() && !merged.isEmpty()) {
                merged.set(merged.size() - 1, merged.get(merged.size() - 1) + " " + s);
            } else {
                merged.add(s);
            }
        }
        return merged;
    }

    /** The passage numbers a sentence cites, in order, without repeats. */
    public static List<Integer> markers(String sentence) {
        Set<Integer> out = new LinkedHashSet<>();
        Matcher m = MARKER.matcher(sentence == null ? "" : sentence);
        while (m.find()) out.add(Integer.parseInt(m.group(1)));
        return new ArrayList<>(out);
    }

    /** The sentence with its markers removed. */
    public static String withoutMarkers(String sentence) {
        return MARKER.matcher(sentence == null ? "" : sentence).replaceAll("").replaceAll("\\s+([.,;:!?])", "$1")
                .replaceAll("\\s{2,}", " ").strip();
    }

    /**
     * A figure starts a number: never inside a word or another number. The earlier {@code (?<![A-Za-z])} let a match
     * begin one digit into "FY2025" (it read "025"), a figure no passage states — so a correctly cited sentence naming
     * a fiscal year abstained (found by E3's table answers).
     */
    private static final Pattern NUMBER = Pattern.compile("(?<![A-Za-z0-9.,])\\d+(?:[.,]\\d+)*");

    /** The figures a sentence states (its markers excluded), as written. */
    public static List<String> figures(String sentence) {
        List<String> out = new ArrayList<>();
        Matcher m = NUMBER.matcher(withoutMarkers(sentence));
        while (m.find()) out.add(m.group());
        return out;
    }

    /** True when {@code figure} appears in {@code text} (commas ignored). */
    public static boolean statesFigure(String text, String figure) {
        String t = text == null ? "" : text.replace(",", "");
        String f = figure.replace(",", "");
        Matcher m = Pattern.compile("(?<![0-9.])" + Pattern.quote(f) + "(?![0-9])").matcher(t);
        return m.find();
    }

    /** The passage's sentence that shares the most terms with {@code sentence} (the quote a citation shows). */
    public static String bestQuote(String passage, String sentence) {
        if (passage == null) return null;
        Set<String> want = new LinkedHashSet<>(terms(withoutMarkers(sentence)));
        String best = null;
        int bestHits = -1;
        for (String s : passage.split("(?<=[.!?])\\s+")) {
            int hits = 0;
            for (String t : new LinkedHashSet<>(terms(s))) if (want.contains(t)) hits++;
            if (hits > bestHits) {
                bestHits = hits;
                best = s;
            }
        }
        if (best == null) return null;
        best = best.strip();
        return best.length() > 400 ? best.substring(0, 400) + "…" : best;
    }

    /** A short quote of a passage for display. */
    public static String excerpt(String text, int max) {
        if (text == null) return null;
        String t = text.strip();
        return t.length() > max ? t.substring(0, max) + "…" : t;
    }

    /** A fixed-order map from key / value pairs (JSON-ready). */
    static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) m.put(String.valueOf(kv[i]), kv[i + 1]);
        return m;
    }
}
