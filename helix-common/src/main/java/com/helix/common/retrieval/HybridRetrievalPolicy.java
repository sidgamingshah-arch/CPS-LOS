package com.helix.common.retrieval;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * Week U5 (lane d): the ONE schema of the governed {@code HYBRID_RETRIEVAL} master — run by config-service's master
 * gate at submit, bulk and approval (400, through {@code AiMeasurementMasterValidator}), and again by decision-service
 * every time it reads the record (an invalid stored record is never used: BM25 only, labelled). One GLOBAL record, key
 * {@code DEFAULT}.
 *
 * <pre>
 * {"enabled": false, "mode": "SHADOW", "illustrative": true,
 *  "embedder": {"kind": "BUNDLED", "label": "helix-concept-hash-v1", "dimensions": 256},
 *  "fusion": {"method": "RRF", "k": 60, "weights": {"bm25": 1.0, "dense": 1.0}},
 *  "dense": {"minSimilarity": 0.35, "candidateDepth": 50},
 *  "features": ["POLICY_LIBRARY", "DECISION_MEMORY", "DEAL_DOCUMENTS"],
 *  "maxEmbedPerQuestion": 2000, "note": "..."}
 * </pre>
 *
 * The payload is closed at every level. The BM25 weight may never be 0: with it, a question whose coverage gate opened
 * but that has no dense candidate would fuse to an empty list and abstain, which would change the abstention rule.
 * The http embedder ({@code embedder.kind: HTTP}) and {@code dense.timeBudgetSeconds} are not built this week, so both
 * are refused, never accepted and ignored.
 */
public final class HybridRetrievalPolicy {

    public static final String TYPE = "HYBRID_RETRIEVAL";
    public static final String RECORD_KEY = "DEFAULT";
    /** The features that may rank with hybrid retrieval, in the order they are rendered (a List, never a Set.of). */
    public static final List<String> FEATURES = List.of("POLICY_LIBRARY", "DECISION_MEMORY", "DEAL_DOCUMENTS");
    public static final List<String> MODES = List.of("SHADOW", "ON");
    /** The embedder kinds built this week. HTTP (Tier 2) is not built, so it is refused. */
    public static final List<String> KINDS = List.of("BUNDLED");
    public static final Pattern LABEL = Pattern.compile("^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$");
    public static final int MIN_DIMENSIONS = 8;
    public static final int MAX_DIMENSIONS = 4096;
    public static final int MAX_K = 1000;
    public static final int MIN_DEPTH = 6;
    public static final int MAX_DEPTH = 500;
    public static final int MAX_EMBED = 20000;
    public static final int MAX_NOTE = 500;

    private static final List<String> TOP = List.of("dense", "embedder", "enabled", "features", "fusion", "illustrative",
            "maxEmbedPerQuestion", "mode", "note");
    private static final List<String> EMBEDDER_KEYS = List.of("dimensions", "kind", "label");
    private static final List<String> FUSION_KEYS = List.of("k", "method", "weights");
    private static final List<String> WEIGHT_KEYS = List.of("bm25", "dense");
    private static final List<String> DENSE_KEYS = List.of("candidateDepth", "minSimilarity");

    private HybridRetrievalPolicy() {
    }

    /** The typed view decision-service works from (only after {@link #problems} is empty). */
    public record Policy(boolean enabled, String mode, String embedderKind, String embedderLabel, int dimensions,
                         String fusionMethod, int k, double bm25Weight, double denseWeight, double minSimilarity,
                         int candidateDepth, List<String> features, int maxEmbedPerQuestion) {
    }

    /** The master gate's one line: a no-op for any other master type, 400 naming every problem for this one. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (p.isEmpty()) return;
        throw ApiException.badRequest(TYPE + " '" + recordKey + "': " + HumanText.list(p));
    }

    /**
     * Hybrid retrieval is one global record (decision-service reads it with no jurisdiction and labels a scoped one
     * HYBRID_POLICY_NOT_GLOBAL): a record for a jurisdiction is refused 400. A no-op for every other type. Offered for
     * config-service's MasterDataService at submit and approval (the integrator's lines).
     */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        if (jurisdiction == null || jurisdiction.isBlank()) return;
        throw ApiException.badRequest(TYPE + " '" + recordKey + "': hybrid retrieval is one global record, so a record "
                + "for jurisdiction '" + jurisdiction.strip() + "' is refused; submit it with no jurisdiction.");
    }

    /** The plain-language problems with a record (empty = usable). */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (recordKey == null || !RECORD_KEY.equals(recordKey.strip())) {
            out.add("the record key must be " + RECORD_KEY + " (one hybrid retrieval policy for every jurisdiction)");
        }
        if (payload == null) {
            out.add("the payload is required");
            return out;
        }
        unknown(out, "", payload, TOP);
        if (!(payload.get("enabled") instanceof Boolean)) out.add("enabled must be true or false");
        Object mode = payload.get("mode");
        if (!(mode instanceof String s) || !MODES.contains(s)) {
            out.add("mode must be one of " + HumanText.list(MODES));
        }

        Object emb = payload.get("embedder");
        if (!(emb instanceof Map<?, ?> e)) {
            out.add("embedder is required, as an object {kind, label, dimensions}");
        } else {
            unknown(out, "embedder.", e, EMBEDDER_KEYS);
            Object kind = e.get("kind");
            if (!(kind instanceof String s) || !KINDS.contains(s)) {
                out.add("embedder.kind must be " + HumanText.list(KINDS)
                        + ("HTTP".equals(kind) ? " (the http embedder is not built)" : ""));
            }
            Object label = e.get("label");
            if (!(label instanceof String s) || !LABEL.matcher(s).matches()) {
                out.add("embedder.label must be 1 to 80 letters, digits, dots, underscores or hyphens, starting with "
                        + "a letter or digit");
            }
            integer(out, "embedder.dimensions", e.get("dimensions"), MIN_DIMENSIONS, MAX_DIMENSIONS);
        }

        Object fusion = payload.get("fusion");
        if (!(fusion instanceof Map<?, ?> f)) {
            out.add("fusion is required, as an object {method, k, weights}");
        } else {
            unknown(out, "fusion.", f, FUSION_KEYS);
            if (!"RRF".equals(f.get("method"))) out.add("fusion.method must be RRF (reciprocal-rank fusion)");
            integer(out, "fusion.k", f.get("k"), 1, MAX_K);
            Object w = f.get("weights");
            if (!(w instanceof Map<?, ?> wm)) {
                out.add("fusion.weights is required, as an object {bm25, dense}");
            } else {
                unknown(out, "fusion.weights.", wm, WEIGHT_KEYS);
                Object b = wm.get("bm25");
                if (!finite(b) || ((Number) b).doubleValue() <= 0 || ((Number) b).doubleValue() > 10) {
                    out.add("fusion.weights.bm25 must be a number above 0 and at most 10 (never 0: BM25 keeps every "
                            + "question whose coverage gate opened answerable)");
                }
                Object d = wm.get("dense");
                if (!finite(d) || ((Number) d).doubleValue() < 0 || ((Number) d).doubleValue() > 10) {
                    out.add("fusion.weights.dense must be a number from 0 to 10");
                }
            }
        }

        Object dense = payload.get("dense");
        if (!(dense instanceof Map<?, ?> d)) {
            out.add("dense is required, as an object {minSimilarity, candidateDepth}");
        } else {
            unknown(out, "dense.", d, DENSE_KEYS);
            Object ms = d.get("minSimilarity");
            if (!finite(ms) || ((Number) ms).doubleValue() <= 0 || ((Number) ms).doubleValue() > 1) {
                out.add("dense.minSimilarity must be a number above 0 and at most 1");
            }
            integer(out, "dense.candidateDepth", d.get("candidateDepth"), MIN_DEPTH, MAX_DEPTH);
        }

        Object features = payload.get("features");
        if (!(features instanceof List<?> l) || l.isEmpty()) {
            out.add("features must be a non-empty list drawn from " + HumanText.list(FEATURES));
        } else {
            Set<String> seen = new LinkedHashSet<>();
            for (Object o : l) {
                String s = String.valueOf(o);
                if (!(o instanceof String) || !FEATURES.contains(s)) {
                    out.add("features: '" + s + "' is not a feature (allowed: " + HumanText.list(FEATURES) + ")");
                } else if (!seen.add(s)) {
                    out.add("features: '" + s + "' is listed twice");
                }
            }
        }
        integer(out, "maxEmbedPerQuestion", payload.get("maxEmbedPerQuestion"), 1, MAX_EMBED);
        if (payload.containsKey("illustrative") && !(payload.get("illustrative") instanceof Boolean)) {
            out.add("illustrative must be true or false");
        }
        if (payload.containsKey("note")) {
            Object note = payload.get("note");
            if (!(note instanceof String s)) {
                out.add("note must be text");
            } else if (s.length() > MAX_NOTE) {
                out.add("note is longer than " + MAX_NOTE + " characters");
            }
        }
        return out;
    }

    /** The typed policy; call only after {@link #problems} answered empty. */
    public static Policy parse(Map<String, Object> payload) {
        Map<?, ?> e = (Map<?, ?>) payload.get("embedder");
        Map<?, ?> f = (Map<?, ?>) payload.get("fusion");
        Map<?, ?> w = (Map<?, ?>) f.get("weights");
        Map<?, ?> d = (Map<?, ?>) payload.get("dense");
        List<String> features = new ArrayList<>();
        for (Object o : (List<?>) payload.get("features")) features.add(String.valueOf(o));
        return new Policy(Boolean.TRUE.equals(payload.get("enabled")), String.valueOf(payload.get("mode")),
                String.valueOf(e.get("kind")), String.valueOf(e.get("label")), ((Number) e.get("dimensions")).intValue(),
                String.valueOf(f.get("method")), ((Number) f.get("k")).intValue(), ((Number) w.get("bm25")).doubleValue(),
                ((Number) w.get("dense")).doubleValue(), ((Number) d.get("minSimilarity")).doubleValue(),
                ((Number) d.get("candidateDepth")).intValue(), List.copyOf(features),
                ((Number) payload.get("maxEmbedPerQuestion")).intValue());
    }

    /** The shipped, ILLUSTRATIVE record: SHADOW-ready, switched OFF, the bundled concept embedder. */
    public static Map<String, Object> seed() {
        Map<String, Object> embedder = new LinkedHashMap<>();
        embedder.put("kind", "BUNDLED");
        embedder.put("label", "helix-concept-hash-v1");
        embedder.put("dimensions", 256);
        Map<String, Object> weights = new LinkedHashMap<>();
        weights.put("bm25", 1.0);
        weights.put("dense", 1.0);
        Map<String, Object> fusion = new LinkedHashMap<>();
        fusion.put("method", "RRF");
        fusion.put("k", 60);
        fusion.put("weights", weights);
        Map<String, Object> dense = new LinkedHashMap<>();
        dense.put("minSimilarity", 0.35);
        dense.put("candidateDepth", 50);
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("enabled", false);
        m.put("mode", "SHADOW");
        m.put("illustrative", true);
        m.put("embedder", embedder);
        m.put("fusion", fusion);
        m.put("dense", dense);
        m.put("features", new ArrayList<>(FEATURES));
        m.put("maxEmbedPerQuestion", 2000);
        m.put("note", "Illustrative values, off as shipped. A bank switches it on by maker-checker after reviewing "
                + "SHADOW results.");
        return m;
    }

    // ------------------------------------------------------------------ helpers

    private static void unknown(List<String> out, String prefix, Map<?, ?> m, List<String> allowed) {
        for (String k : new TreeSet<>(m.keySet().stream().map(String::valueOf).toList())) {
            if (!allowed.contains(k)) {
                out.add("'" + prefix + k + "' is not a hybrid retrieval field (allowed: " + HumanText.list(allowed) + ")"
                        + ("dense.timeBudgetSeconds".equals(prefix + k) ? "; the time budget belongs to the http "
                        + "embedder, which is not built" : ""));
            }
        }
    }

    private static boolean finite(Object o) {
        return o instanceof Number n && !(o instanceof Boolean) && Double.isFinite(n.doubleValue());
    }

    private static void integer(List<String> out, String field, Object o, int min, int max) {
        if (!finite(o) || ((Number) o).doubleValue() != Math.rint(((Number) o).doubleValue())) {
            out.add(field + " must be a whole number from " + min + " to " + max);
        } else if (((Number) o).doubleValue() < min || ((Number) o).doubleValue() > max) {
            out.add(field + " must be from " + min + " to " + max + " (was " + o + ")");
        }
    }
}
