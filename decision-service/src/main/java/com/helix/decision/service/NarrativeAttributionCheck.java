package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.llm.NarrativeMetricTerms;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Deterministic attribution check over a narrative ({@code cps-figure-attribution/1}, U1 lane d), beside
 * {@link NarrativeFigureCheck} and leaving it untouched. That check asks whether a printed figure is anywhere in CPS's
 * figures package; this one asks whether it is the figure of the metric the sentence names.
 *
 * <p>For each figure printed in a sentence, the NEAREST term of the governed {@code NARRATIVE_METRIC_TERMS} record
 * (within {@code window} characters, same sentence) names a package metric. The figure must equal that metric's
 * package value, or a covenant threshold the package states for the same metric, at the metric's rounding (half-up to
 * the fewer of the printed places and the record's rounding, or exactly as printed when it gives more places; a
 * {@code %} figure reads a FRACTION metric times 100, and a {@code bn / mn / crore / lakh / k} figure scales by its
 * multiplier). When the nearest term on the other side of the figure names a different metric, the figure may be the
 * value of either ("interest coverage stood at 3.10x, DSCR at 1.25x") — but that far-side term is an alternative only
 * under the strict rule, with no figure its metric could take between it and the figure (so in "interest coverage of
 * 1.25x and a 3.10x DSCR" neither figure passes as the other metric's). Otherwise it is MISATTRIBUTED and the section is
 * held ({@code FIGURE_MISATTRIBUTED}). A metric the package does not state cannot be confirmed, so a figure beside its
 * term is misattributed too. A figure with no term nearby gets no verdict; dates, list markers and year-like numbers are
 * not figures here, exactly as in the figure check. Nothing is rewritten and no figure of record is read for anything
 * but comparison.</p>
 *
 * <p>A term describes only ITS figure (U1 integration). A figure is not paired with a term when it carries its own unit
 * that the metric's unit cannot take ({@link #fits}: "the 84-month tenor", "12 years", "INR 150 crore", "250 bps"
 * beside a ratio; "18%" beside a MULTIPLE metric; "1.45x" beside a FRACTION one). When another figure the term could
 * describe stands between them (a nearer figure, {@link #between}), the term keeps its verdict on the farther figure
 * ONLY when no label word lies between the nearer figure and it ({@link #separated}): the text between the printed
 * figures, from the end of the nearer figure (its token and its unit word: {@code x}, {@code %}, a scale or time word;
 * a currency before a figure is part of it too) to the start of the farther one, holds only whitespace (non-breaking
 * and thin spaces included), the punctuation {@code , ( ) [ ] /}, hyphens, dashes, a minus sign, an arrow or quotation
 * marks, and words from ONE closed list of connectives ({@link #CONNECTIVES}, case-insensitive): to, from, versus, vs,
 * against, than, a, an, the, of, at, and, or, then, now, is, was, up, down, and the movement verbs rose / rises, fell /
 * falls, grew / grows / growing, improved / improves / improving, declined / declines / declining, increased /
 * increases / increasing, decreased / decreases / decreasing, rising, falling. With two or more
 * nearer figures every gap between them must hold only those, so a label after any of them ends the pairing. No other
 * punctuation is allowed: a sentence end cannot fall inside (a term describes figures of its own sentence only), and a
 * colon or a semicolon ends the pairing. Any other word, a label above all ("leverage", "gearing", "ICR", "TOL/TNW",
 * "model score", "FY25"), or a word such as "with", "compares", "year", "earlier", "covenants", ends it: the farther
 * figure gets no verdict from that term (the figure check still requires every figure to be in the package). So
 * "the DSCR improved from 1.45x to 3.10x" and "the DSCR is 1.45x against a 2.50x covenant" judge the second figure as
 * the DSCR's (held unless it is the DSCR's package value or covenant threshold), while "with a DSCR of 1.45x and
 * leverage of 1.63x" and "the DSCR of 1.45x compares with 1.30x a year earlier" do not.</p>
 *
 * <p>Known limits. A label printed AFTER its figure is not seen: in "DSCR of 1.45x and 1.63x leverage" nothing between
 * the two figures names another metric, so the 1.63x is read as the DSCR's and held (a false hold a person releases).
 * A connective gap reads a prior-period figure as the term's: "interest coverage of 5.00x is up from 1.65x last year" is
 * judged (the gap "is up from" is connective) and held, since the package keys only the latest period; true prose of
 * that shape is a false hold a person releases, a wrong figure of that shape a true hold. The pairing is judged only
 * within the record's {@code window}: in "the DSCR improved over the year from 1.45x to 3.10x" the term is out of reach
 * of the 3.10x, which gets no verdict from it. More generally, ANY figure joined to the term's figure by connectives
 * alone is judged as the term's: a projection, stress, peer or policy-floor figure whose label comes after it ("the DSCR
 * of 1.45x against a 1.20x floor"; "the DSCR of 1.45x, or 1.20x under stress"), a plain-number package figure
 * after the ratio ("the DSCR of 1.45x and an 84.33 model score" — the label comes after the figure), and another
 * metric's covenant under a label printed after it ("the DSCR of 1.45x against a 3.00x leverage covenant"). Each is held
 * for a person to release. "vs." with its period ends the sentence and so the pairing, and so does a newline.</p>
 */
public final class NarrativeAttributionCheck {

    public static final String RULE = "cps-figure-attribution/1";

    private static final Pattern NUMBER = Pattern.compile("[-\u2212]?\\d[\\d,]*(?:\\.\\d+)?%?");
    private static final Pattern ISO_DATE = Pattern.compile("\\b(19|20)\\d{2}-\\d{2}-\\d{2}(T[\\d:.]+Z?)?");
    private static final Pattern DAY_MONTH = Pattern.compile("\\b([1-9]|[12]\\d|3[01])\\s+(January|February|March|April|May|June|July|August|September|October|November|December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)\\b(\\s+(19|20)\\d{2})?");
    private static final Pattern LIST_MARKER = Pattern.compile("(?m)^\\s{0,3}\\d+\\.\\s");
    /** A sentence ends at . ; ! ? followed by space, or at a line break (a decimal point is never followed by space). */
    private static final Pattern SENTENCE_END = Pattern.compile("[.;!?](?=\\s)|\\n");
    private static final Map<String, BigDecimal> MULT = new LinkedHashMap<>();

    static {
        MULT.put("billion", BigDecimal.valueOf(1_000_000_000L));
        MULT.put("bn", BigDecimal.valueOf(1_000_000_000L));
        MULT.put("million", BigDecimal.valueOf(1_000_000L));
        MULT.put("mn", BigDecimal.valueOf(1_000_000L));
        MULT.put("crores", BigDecimal.valueOf(10_000_000L));
        MULT.put("crore", BigDecimal.valueOf(10_000_000L));
        MULT.put("cr", BigDecimal.valueOf(10_000_000L));
        MULT.put("lakhs", BigDecimal.valueOf(100_000L));
        MULT.put("lakh", BigDecimal.valueOf(100_000L));
        MULT.put("lac", BigDecimal.valueOf(100_000L));
        MULT.put("thousand", BigDecimal.valueOf(1_000L));
        MULT.put("k", BigDecimal.valueOf(1_000L));
    }

    private NarrativeAttributionCheck() {
    }

    /** One figure judged against the metric its nearest term names. */
    public record Verdict(String token, String term, String metric, boolean attributed, String stated,
                          int offset, String context) {
        public Map<String, Object> asMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("token", token);
            m.put("term", term);
            m.put("metric", metric);
            m.put("attributed", attributed);
            m.put("packageValue", stated);
            m.put("offset", offset);
            m.put("context", context);
            return m;
        }
    }

    public record Result(String rule, int checked, List<Verdict> verdicts) {
        public List<Verdict> misattributed() {
            return verdicts.stream().filter(v -> !v.attributed()).toList();
        }

        /** Bounded for the narrative's sources column; the counts are always exact. */
        public Map<String, Object> asMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("rule", rule);
            m.put("checked", checked);
            m.put("attributed", verdicts.size() - misattributed().size());
            m.put("misattributedTotal", misattributed().size());
            m.put("misattributed", misattributed().stream().limit(12).map(Verdict::asMap).toList());
            return m;
        }
    }

    private record Value(BigDecimal value, String unit) { }

    private record Tok(String raw, String norm, int start, int end) { }

    /** A figure's own unit, as the words printed with it say; NONE when it states none. */
    enum Own { NONE, PERCENT, MULTIPLE, MONEY, DAYS, MONTHS, OTHER_TIME, BASIS_POINTS }

    /**
     * One token read as a figure: its value, places, unit word and scale, and the span it is printed in
     * ([{@code printedStart}, {@code printedEnd}): the token with a currency before it and its unit or scale word after).
     */
    private record Fig(Tok tok, BigDecimal val, int places, boolean pct, BigDecimal mult, Own own,
                       int printedStart, int printedEnd) { }

    /**
     * The closed list of words that may stand between a nearer figure and a farther one without ending the pairing
     * ({@link #separated}). One list, in code; a bank's term record cannot widen it.
     */
    static final Set<String> CONNECTIVES = Set.of("to", "from", "versus", "vs", "against", "than", "a", "an", "the",
            "of", "at", "and", "or", "then", "now", "is", "was", "up", "down", "rose", "rises", "fell", "falls",
            "improved", "improving", "improves", "declined", "declining", "declines", "increased", "increasing",
            "increases", "decreased", "decreasing", "decreases", "grew", "growing", "grows", "rising", "falling");
    /**
     * What separates the words of a gap: any whitespace (non-breaking and thin spaces included), a comma, brackets, a
     * slash, a hyphen, a dash, a minus sign, an arrow or a quotation mark.
     */
    private static final Pattern GAP_SEPARATOR = Pattern.compile(
            "[\\s\u00a0\u2007\u2009\u202f,()\\[\\]/\\-\u2010-\u2015\u2212>\u2192\"'\u2018\u2019\u201c\u201d]+");

    private static final Pattern OWN_MULTIPLE = Pattern.compile("^\\s?(?:[x\u00d7](?![\\p{L}\\p{N}])|times\\b)");
    private static final Pattern OWN_TIME = Pattern.compile("^[\\s-]?(days?|weeks?|months?|years?|yrs?|quarters?)\\b");
    private static final Pattern OWN_BPS = Pattern.compile("^\\s?(?:bps|bp|basis\\s+points?)\\b");
    private static final Pattern CURRENCY_BEFORE = Pattern.compile(
            "(?:\\b(?:inr|usd|aed|eur|gbp|bhd|sar|qar|omr|kwd|rs\\.?)|[\u20b9$\u00a3\u20ac])\\s?$");

    private record Hit(String term, String metric, int start, int end) { }

    public static Result check(String narrative, JsonNode packageBody, NarrativeMetricTerms.Terms terms) {
        String text = narrative == null ? "" : narrative;
        if (terms == null || terms.metrics().isEmpty() || text.isBlank()) return new Result(RULE, 0, List.of());
        String scan = masked(text);

        // the package's values per governed metric: the figure itself, and any covenant threshold on the same metric
        Map<String, List<Value>> values = new LinkedHashMap<>();
        Map<String, Integer> rounding = new LinkedHashMap<>();
        for (NarrativeMetricTerms.Metric m : terms.metrics()) {
            values.put(m.figureKey(), new ArrayList<>());
            rounding.put(m.figureKey(), m.rounding());
        }
        if (packageBody != null) {
            for (JsonNode f : packageBody.path("figures")) {
                String key = f.path("key").asText();
                JsonNode v = f.get("value");
                if (values.containsKey(key) && v != null && v.isNumber()) {
                    values.get(key).add(new Value(new BigDecimal(v.asText()), f.path("unit").asText()));
                }
            }
            for (JsonNode row : packageBody.path("tables").path("covenants")) {
                JsonNode cells = row.path("cells");
                String metric = cells.path("metric").asText("");
                JsonNode thr = cells.get("threshold");
                if (metric.isBlank() || thr == null || !thr.isNumber()) continue;
                for (String key : values.keySet()) {
                    String code = key.substring(key.indexOf('.') + 1);
                    if (!code.equalsIgnoreCase(metric.strip())) continue;
                    // a threshold is stated in its metric's unit (a FRACTION metric's threshold reads as a percentage too)
                    String unit = values.get(key).isEmpty() ? "COVENANT" : values.get(key).get(0).unit();
                    values.get(key).add(new Value(new BigDecimal(thr.asText()), unit));
                }
            }
        }

        // the unit each governed metric is stated in (null when the package states no figure for it)
        Map<String, String> unitOf = new LinkedHashMap<>();
        for (Map.Entry<String, List<Value>> e : values.entrySet()) {
            String u = e.getValue().isEmpty() ? null : e.getValue().get(0).unit();
            unitOf.put(e.getKey(), u == null || u.isBlank() || "COVENANT".equals(u) ? null : u);
        }

        List<Hit> hits = termHits(scan, terms);
        List<int[]> sentences = sentences(scan);
        List<Fig> figs = new ArrayList<>();
        for (Tok t : tokens(scan)) {
            Fig f = figure(scan, t);
            if (f != null) figs.add(f);
        }
        List<Verdict> verdicts = new ArrayList<>();
        int checked = 0;
        for (Fig f : figs) {
            Tok t = f.tok();
            List<Hit> nearby = nearest(scan, hits, sentences, f, figs, unitOf, terms.window());
            if (nearby.isEmpty()) continue;  // no governed term describes it: no verdict
            Hit near = nearby.get(0);
            checked++;
            // The nearest term before the figure and the nearest after it may name two metrics ("interest coverage
            // stood at 3.10x, DSCR at 1.25x"): the figure is misattributed only when it is the value of neither.
            boolean ok = false;
            List<String> stated = new ArrayList<>();
            for (Hit h : nearby) {
                for (Value v : values.get(h.metric())) {
                    if (h == near) stated.add(v.value().toPlainString());
                    if (matches(f, v, rounding.get(h.metric()))) {
                        ok = true;
                        break;
                    }
                }
                if (ok) break;
            }
            int cs = Math.max(0, t.start - 40);
            int ce = Math.min(text.length(), t.end + 40);
            verdicts.add(new Verdict(t.raw, near.term(), near.metric(), ok,
                    stated.isEmpty() ? null : String.join(" / ", stated), t.start, text.substring(cs, ce)));
        }
        return new Result(RULE, checked, verdicts);
    }

    /**
     * Whether a printed figure is the package value (or covenant threshold) {@code v} of a metric stated at
     * {@code rounding} places: half-up to the fewer of the printed places and the rounding, or exactly as printed when
     * the narrative gives more places; a {@code %} figure reads a FRACTION value times 100, a scaled figure divides by
     * its multiplier.
     */
    private static boolean matches(Fig f, Value v, int rounding) {
        int q = Math.min(f.places(), rounding);
        BigDecimal expected = v.value();
        if (f.pct() && "FRACTION".equals(v.unit())) expected = expected.movePointRight(2);
        else if (f.mult() != null) expected = expected.divide(f.mult());
        // at the package's rounding, or exactly as printed when the narrative gives more places
        return expected.setScale(q, RoundingMode.HALF_UP).compareTo(f.val().setScale(q, RoundingMode.HALF_UP)) == 0
                || (f.places() > q && expected.setScale(f.places(), RoundingMode.HALF_UP).compareTo(f.val()) == 0);
    }

    /** A token read as a figure, or null when it is not one here (unparseable, or a year). */
    private static Fig figure(String scan, Tok t) {
        String numText = t.norm.endsWith("%") ? t.norm.substring(0, t.norm.length() - 1) : t.norm;
        BigDecimal val;
        try {
            val = new BigDecimal(numText);
        } catch (NumberFormatException e) {
            return null;
        }
        int dot = numText.indexOf('.');
        int places = dot < 0 ? 0 : numText.length() - dot - 1;
        String after = scan.substring(t.end).toLowerCase(Locale.ROOT);
        boolean pct = t.raw.endsWith("%") || after.startsWith(" per cent") || after.startsWith(" percent");
        // the printed span's tail: the unit or scale word after the token (every word matched below is ASCII, so its
        // length in the lower-cased text is its length in the narrative)
        int tail = t.raw.endsWith("%") ? 0 : after.startsWith(" per cent") ? 9 : after.startsWith(" percent") ? 8 : 0;
        BigDecimal mult = null;
        if (!pct) {
            String a = after.startsWith(" ") ? after.substring(1) : after;
            for (Map.Entry<String, BigDecimal> e : MULT.entrySet()) {
                if (a.startsWith(e.getKey()) && (a.length() == e.getKey().length()
                        || !Character.isLetter(a.charAt(e.getKey().length())))) {
                    mult = e.getValue();
                    tail = (after.length() - a.length()) + e.getKey().length();
                    break;
                }
            }
        }
        boolean yearLike = !pct && mult == null && !t.raw.contains(",") && !t.raw.contains(".")
                && numText.length() == 4 && val.intValue() >= 1900 && val.intValue() <= 2100;
        if (yearLike) return null;
        String before = scan.substring(Math.max(0, t.start - 6), t.start).toLowerCase(Locale.ROOT);
        Matcher currency = CURRENCY_BEFORE.matcher(before);
        // the printed span's head: a currency before the token (the match runs to the end of `before`, so its length
        // counts back from the token)
        int head = currency.find() ? before.length() - currency.start() : 0;
        Own own;
        Matcher m;
        if (pct) own = Own.PERCENT;
        else if (mult != null || head > 0) own = Own.MONEY;
        else if ((m = OWN_MULTIPLE.matcher(after)).find()) {
            own = Own.MULTIPLE;
            tail = m.end();
        } else if ((m = OWN_BPS.matcher(after)).find()) {
            own = Own.BASIS_POINTS;
            tail = m.end();
        } else if ((m = OWN_TIME.matcher(after)).find()) {
            String w = m.group(1);
            own = w.startsWith("day") ? Own.DAYS : w.startsWith("month") ? Own.MONTHS : Own.OTHER_TIME;
            tail = m.end();
        } else own = Own.NONE;
        return new Fig(t, val, places, pct, mult, own, t.start - head, t.end + tail);
    }

    /**
     * Whether a figure printed with its own unit can be the value of a metric stated in {@code metricUnit} (null when
     * the package states no figure for the metric). A figure with no unit word can be any metric's.
     */
    static boolean fits(Own own, String metricUnit) {
        return switch (own) {
            case NONE -> true;
            case PERCENT -> metricUnit == null || "FRACTION".equals(metricUnit);
            case MULTIPLE -> metricUnit == null || "MULTIPLE".equals(metricUnit) || "NUMBER".equals(metricUnit);
            case MONEY -> "AMOUNT".equals(metricUnit);
            case DAYS -> "DAYS".equals(metricUnit);
            case MONTHS -> "MONTHS".equals(metricUnit);
            case OTHER_TIME, BASIS_POINTS -> false;
        };
    }

    /** The narrative with dates and list markers blanked out (same length), as the figure check reads it. */
    private static String masked(String text) {
        StringBuilder masked = new StringBuilder(text);
        for (Pattern p : List.of(ISO_DATE, DAY_MONTH, LIST_MARKER)) {
            Matcher m = p.matcher(masked.toString());
            List<int[]> spans = new ArrayList<>();
            while (m.find()) spans.add(new int[]{m.start(), m.end()});
            for (int[] s : spans) for (int i = s[0]; i < s[1]; i++) masked.setCharAt(i, ' ');
        }
        return masked.toString();
    }

    private static List<Tok> tokens(String text) {
        List<Tok> out = new ArrayList<>();
        Matcher m = NUMBER.matcher(text);
        while (m.find()) {
            String raw = m.group();
            while (raw.endsWith(",")) raw = raw.substring(0, raw.length() - 1);
            int start = m.start();
            if (raw.charAt(0) == '-' || raw.charAt(0) == '\u2212') {
                char b = start > 0 ? text.charAt(start - 1) : ' ';
                if (Character.isLetterOrDigit(b) || b == '_' || b == '.') {
                    raw = raw.substring(1);
                    start++;
                }
            }
            int end = start + raw.length();
            if (start > 0) {
                char b = text.charAt(start - 1);
                if (Character.isLetter(b) || b == '_') continue;
            }
            if (end < text.length() && text.charAt(end) == '_') continue;
            long digits = raw.chars().filter(Character::isDigit).count();
            if (digits < 2 && !raw.contains(".") && !raw.contains("%")) continue;
            out.add(new Tok(raw, raw.replace(",", "").replace('\u2212', '-'), start, end));
        }
        return out;
    }

    /**
     * Every occurrence of every term, as a whole word, case-insensitive; where two overlap the earlier, then the
     * longer, wins, so a term inside a longer one ("debt service cover" in "debt service cover ratio") is never read on
     * its own.
     */
    private static List<Hit> termHits(String text, NarrativeMetricTerms.Terms terms) {
        List<Hit> all = new ArrayList<>();
        for (NarrativeMetricTerms.Metric m : terms.metrics()) {
            for (String term : m.terms()) {
                String pat = "(?<![\\p{L}\\p{N}])" + Pattern.quote(term).replace(" ", "\\E\\s+\\Q") + "(?![\\p{L}\\p{N}])";
                Matcher x = Pattern.compile(pat, Pattern.CASE_INSENSITIVE | Pattern.UNICODE_CASE).matcher(text);
                while (x.find()) all.add(new Hit(term, m.figureKey(), x.start(), x.end()));
            }
        }
        all.sort((a, b) -> a.start() != b.start() ? Integer.compare(a.start(), b.start())
                : Integer.compare(b.end() - b.start(), a.end() - a.start()));
        List<Hit> out = new ArrayList<>();
        for (Hit h : all) {
            if (!out.isEmpty() && h.start() < out.get(out.size() - 1).end()) continue;  // inside a longer, earlier term
            out.add(h);
        }
        return out;
    }

    private static List<int[]> sentences(String text) {
        List<int[]> out = new ArrayList<>();
        Matcher m = SENTENCE_END.matcher(text);
        int start = 0;
        while (m.find()) {
            out.add(new int[]{start, m.end()});
            start = m.end();
        }
        out.add(new int[]{start, text.length()});
        return out;
    }

    private static int sentenceOf(List<int[]> sentences, int pos) {
        for (int i = 0; i < sentences.size(); i++) {
            if (pos >= sentences.get(i)[0] && pos < sentences.get(i)[1]) return i;
        }
        return sentences.size() - 1;
    }

    /**
     * The terms that describe a figure in its sentence within {@code window} characters: the nearest one first (the
     * earlier wins a tie), then the nearest on the OTHER side when it names a different metric. A term is passed over
     * when the figure's own unit does not fit its metric ({@link #fits}), or when a nearer figure its metric could take
     * stands between them and a label word lies between that figure and this one ({@link #separated}). Empty when none.
     */
    private static List<Hit> nearest(String scan, List<Hit> hits, List<int[]> sentences, Fig f, List<Fig> figs,
                                     Map<String, String> unitOf, int window) {
        Tok t = f.tok();
        int sentence = sentenceOf(sentences, t.start);
        Hit before = null, after = null;
        int dBefore = Integer.MAX_VALUE, dAfter = Integer.MAX_VALUE;
        for (Hit h : hits) {
            if (sentenceOf(sentences, h.start()) != sentence) continue;
            String unit = unitOf.get(h.metric());
            if (!fits(f.own(), unit)) continue;
            if (h.end() <= t.start || (h.start() < t.end && h.end() > t.start)) {
                int d = h.end() <= t.start ? t.start - h.end() : 0;
                if (d <= window && d < dBefore && !separated(scan, figs, f, h.end(), t.start, unit)) {
                    before = h;
                    dBefore = d;
                }
            } else {
                int d = h.start() - t.end;
                if (d <= window && d < dAfter && !separated(scan, figs, f, t.end, h.start(), unit)) {
                    after = h;
                    dAfter = d;
                }
            }
        }
        List<Hit> out = new ArrayList<>();
        Hit first = before == null ? after : after == null ? before : dBefore <= dAfter ? before : after;
        if (first == null) return out;
        out.add(first);
        Hit other = first == before ? after : before;
        if (other != null) {
            // The far-side term is an ALTERNATIVE reading only under the strict rule: when a figure its metric could
            // take stands between it and f, f is not its figure. The connective reach is for the nearest term alone;
            // without this, "Interest coverage of 4.57x and a 5.00x DSCR" would let each figure pass as the other's.
            String ou = unitOf.get(other.metric());
            boolean strictBlocked = other == before ? between(figs, f, other.end(), t.start, ou)
                    : between(figs, f, t.end, other.start(), ou);
            if (strictBlocked) other = null;
        }
        if (other != null && !other.metric().equals(first.metric())) out.add(other);
        return out;
    }

    /**
     * True when the term whose span ends (or starts) at [from, to) does not describe {@code f}: a nearer figure its
     * metric could take stands between them ({@link #between}), and a gap between the printed figures, from the nearer
     * figure to {@code f} (each gap, when there are several nearer figures), holds anything but whitespace, the allowed
     * punctuation and the {@link #CONNECTIVES} ({@link #connective}). "The DSCR improved from 1.45x to 3.10x" keeps the
     * verdict on the 3.10x (the gap is "to"); "with a DSCR of 1.45x and leverage of 1.63x" does not on the 1.63x (the gap
     * names "leverage").
     */
    private static boolean separated(String scan, List<Fig> figs, Fig f, int from, int to, String unit) {
        if (!between(figs, f, from, to, unit)) return false;
        // f and the nearer figures, in text order (figs is: tokens() reads left to right)
        List<Fig> run = new ArrayList<>();
        for (Fig g : figs) {
            if (g == f || (g.tok().start >= from && g.tok().end <= to && fits(g.own(), unit))) run.add(g);
        }
        for (int i = 1; i < run.size(); i++) {
            int a = run.get(i - 1).printedEnd();
            int b = run.get(i).printedStart();
            if (a < b && !connective(scan.substring(a, b))) return true;
        }
        return false;
    }

    /** True when a figure other than {@code f}, one a metric in {@code unit} could take, lies in [from, to). */
    private static boolean between(List<Fig> figs, Fig f, int from, int to, String unit) {
        for (Fig g : figs) {
            if (g == f) continue;
            if (g.tok().start >= from && g.tok().end <= to && fits(g.own(), unit)) return true;
        }
        return false;
    }

    /**
     * True when the text between two printed figures holds only whitespace, a comma, brackets, a slash, hyphens or
     * dashes ({@link #GAP_SEPARATOR}) and words of {@link #CONNECTIVES} (case-insensitive). Anything else is a word of
     * another kind (a label above all), a figure, or punctuation such as a colon, and ends the pairing.
     */
    static boolean connective(String gap) {
        for (String w : GAP_SEPARATOR.split(gap)) {
            if (!w.isEmpty() && !CONNECTIVES.contains(w.toLowerCase(Locale.ROOT))) return false;
        }
        return true;
    }
}
