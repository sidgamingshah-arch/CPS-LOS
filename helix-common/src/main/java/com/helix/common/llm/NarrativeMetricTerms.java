package com.helix.common.llm;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * The governed vocabulary behind the narrative figure-attribution check ({@code cps-figure-attribution/1}, U1 lane d):
 * master {@code NARRATIVE_METRIC_TERMS}, one record {@code DEFAULT}, payload
 * {@code {metrics: {<figureKey>: {terms: [...], rounding: int}}, window: int}}.
 *
 * <p>Each metric names a figures-package key (for example {@code ratio.DSCR}), the words a narrative uses for it, and
 * the decimal places the package states it at. {@code window} is how many characters from a figure the nearest term is
 * looked for, within the same sentence. Nothing here is a figure: it only decides which package figure a printed number
 * is compared with. One validator ({@link #validate}) runs at submit, bulk and approval (config-service
 * {@code MasterController.gate()}), and the decision-service reader parses with {@link #parse}, which applies the same
 * rules, so a record that fails here is never used.</p>
 */
public final class NarrativeMetricTerms {

    public static final String TYPE = "NARRATIVE_METRIC_TERMS";
    public static final String RECORD_KEY = "DEFAULT";

    /** Lower and upper bounds, plain and stated so a person can see why a value is refused. */
    public static final int MIN_WINDOW = 5;
    public static final int MAX_WINDOW = 200;
    public static final int MAX_ROUNDING = 6;
    public static final int MAX_METRICS = 60;
    public static final int MAX_TERMS = 12;

    private static final Set<String> TOP = Set.of("metrics", "window", "illustrative", "note");
    private static final Set<String> METRIC_FIELDS = Set.of("terms", "rounding");
    /** A figures-package key: a group, a dot, a code ({@code ratio.DSCR}, {@code pricing.raroc}). */
    private static final Pattern FIGURE_KEY = Pattern.compile("[a-z][a-zA-Z]*\\.[A-Za-z][A-Za-z0-9_]{0,60}");
    /** A term: letters, digits, spaces, hyphens and apostrophes; it must start with a letter. No markup, no pattern. */
    private static final Pattern TERM = Pattern.compile("[\\p{L}][\\p{L}\\p{N} '\\-]{1,59}");

    private NarrativeMetricTerms() {
    }

    /** One metric: its package figure key, its terms (as authored) and the places the package states it at. */
    public record Metric(String figureKey, List<String> terms, int rounding) {
    }

    /** The parsed record (only built when {@link #problems} is empty). */
    public record Terms(List<Metric> metrics, int window) {
    }

    /** The master gate's one line: a no-op for any other master type, 400 naming every problem for this one. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (!p.isEmpty()) {
            throw ApiException.badRequest(TYPE + " '" + recordKey + "': " + HumanText.list(p));
        }
    }

    /**
     * The term list is one global record: the attribution check reads only the jurisdiction-free DEFAULT, so a record
     * for a jurisdiction would be approved and never used (owner decision, U1 lane d: refuse it at submit). 400 for a
     * non-blank jurisdiction, at submit and again at approval; a no-op for every other type. Wired beside the other
     * {@code requireGlobal} calls in config-service {@code MasterDataService.submit} / {@code approve}.
     */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        if (jurisdiction == null || jurisdiction.isBlank()) return;
        throw ApiException.badRequest(TYPE + " '" + recordKey + "': the figure-attribution terms are the same in every "
                + "jurisdiction, so a record for jurisdiction '" + jurisdiction.strip() + "' would never be read; "
                + "submit it with no jurisdiction.");
    }

    /** The plain-language problems with a record (empty = usable). */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (recordKey == null || !RECORD_KEY.equals(recordKey.strip())) {
            out.add("the record key must be " + RECORD_KEY + " (one term list for every narrative)");
        }
        if (payload == null) {
            out.add("the payload is required");
            return out;
        }
        for (String k : payload.keySet()) {
            if (!TOP.contains(k)) out.add("'" + k + "' is not a field of this record (allowed: metrics, window, illustrative, note)");
        }
        if (payload.get("illustrative") != null && !(payload.get("illustrative") instanceof Boolean)) {
            out.add("illustrative must be true or false");
        }
        if (payload.get("note") != null && !(payload.get("note") instanceof String)) out.add("note must be text");
        Integer window = whole(payload.get("window"));
        if (window == null) {
            out.add("window must be a whole number of characters");
        } else if (window < MIN_WINDOW || window > MAX_WINDOW) {
            out.add("window must be between " + MIN_WINDOW + " and " + MAX_WINDOW + " characters (it is " + window + ")");
        }
        Object metrics = payload.get("metrics");
        if (!(metrics instanceof Map<?, ?> mm) || mm.isEmpty()) {
            out.add("metrics must name at least one figures-package key with its terms and rounding");
            return out;
        }
        if (mm.size() > MAX_METRICS) out.add("at most " + MAX_METRICS + " metrics may be listed");
        Map<String, String> termOwner = new LinkedHashMap<>();
        for (Map.Entry<?, ?> e : mm.entrySet()) {
            String key = String.valueOf(e.getKey());
            if (!FIGURE_KEY.matcher(key).matches()) {
                out.add("'" + key + "' is not a figures-package key (a group, a dot and a code, such as ratio.DSCR)");
                continue;
            }
            if (!(e.getValue() instanceof Map<?, ?> m)) {
                out.add(key + " must state terms and rounding");
                continue;
            }
            for (Object f : m.keySet()) {
                if (!METRIC_FIELDS.contains(String.valueOf(f))) {
                    out.add(key + ": '" + f + "' is not a metric field (allowed: terms, rounding)");
                }
            }
            Integer rounding = whole(m.get("rounding"));
            if (rounding == null) {
                out.add(key + ": rounding must be a whole number of decimal places");
            } else if (rounding < 0 || rounding > MAX_ROUNDING) {
                out.add(key + ": rounding must be between 0 and " + MAX_ROUNDING + " decimal places (it is " + rounding + ")");
            }
            if (!(m.get("terms") instanceof List<?> terms) || terms.isEmpty()) {
                out.add(key + ": terms must list at least one word or phrase");
                continue;
            }
            if (terms.size() > MAX_TERMS) out.add(key + ": at most " + MAX_TERMS + " terms may be listed");
            for (Object t : terms) {
                if (!(t instanceof String s) || !TERM.matcher(s.strip()).matches()) {
                    out.add(key + ": the term '" + t + "' must be 2 to 60 letters, digits, spaces, hyphens or apostrophes, "
                            + "starting with a letter");
                    continue;
                }
                String norm = norm(s);
                String prior = termOwner.putIfAbsent(norm, key);
                if (prior != null && prior.equals(key)) {
                    out.add(key + ": the term '" + s.strip() + "' is listed twice");
                } else if (prior != null) {
                    out.add("the term '" + s.strip() + "' is listed for both " + prior + " and " + key
                            + "; a term names one metric");
                }
            }
        }
        return out;
    }

    /** The parsed record, or null when it has a problem (a caller then has no usable term list). */
    public static Terms parse(String recordKey, Map<String, Object> payload) {
        if (!problems(recordKey, payload).isEmpty()) return null;
        List<Metric> out = new ArrayList<>();
        for (Map.Entry<?, ?> e : ((Map<?, ?>) payload.get("metrics")).entrySet()) {
            Map<?, ?> m = (Map<?, ?>) e.getValue();
            Set<String> terms = new LinkedHashSet<>();
            for (Object t : (List<?>) m.get("terms")) terms.add(((String) t).strip());
            out.add(new Metric(String.valueOf(e.getKey()), List.copyOf(terms), whole(m.get("rounding"))));
        }
        return new Terms(List.copyOf(out), whole(payload.get("window")));
    }

    /** The illustrative seed: the multiple-style ratios a narrative names by a distinctive phrase, nothing else. */
    public static Map<String, Object> seed() {
        Map<String, Object> metrics = new LinkedHashMap<>();
        metrics.put("ratio.DSCR", metric(List.of("DSCR", "debt service coverage ratio", "debt service coverage"), 2));
        metrics.put("ratio.INTEREST_COVERAGE", metric(List.of("interest coverage ratio", "interest coverage"), 2));
        metrics.put("ratio.CURRENT_RATIO", metric(List.of("current ratio"), 2));
        metrics.put("ratio.NET_LEVERAGE", metric(List.of("net leverage"), 2));
        metrics.put("ratio.GROSS_LEVERAGE", metric(List.of("gross leverage"), 2));
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("metrics", metrics);
        p.put("window", 30);
        p.put("illustrative", true);
        p.put("note", "Illustrative: a bank authors its own terms. Each term names one figures-package metric; a figure "
                + "printed beside it must be that metric's value at its rounding, or the narrative is held for a person.");
        return p;
    }

    private static Map<String, Object> metric(List<String> terms, int rounding) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("terms", terms);
        m.put("rounding", rounding);
        return m;
    }

    static String norm(String s) {
        return s.strip().toLowerCase(Locale.ROOT).replaceAll("\\s+", " ");
    }

    private static Integer whole(Object o) {
        if (o instanceof Integer i) return i;
        if (o instanceof Long l && l >= Integer.MIN_VALUE && l <= Integer.MAX_VALUE) return l.intValue();
        if (o instanceof Number n) {
            double d = n.doubleValue();
            if (d == Math.rint(d) && Math.abs(d) < 1e9) return (int) d;
        }
        return null;
    }
}
