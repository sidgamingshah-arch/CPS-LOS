package com.helix.decision.retrieval;

import com.helix.common.retrieval.HybridRetrievalPolicy;
import com.helix.decision.service.PolicyRetrieval;
import org.springframework.stereotype.Component;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.function.BooleanSupplier;
import java.util.function.Function;
import java.util.function.LongFunction;

/**
 * Week U5 (lane d): hybrid retrieval for the three cited-answer features. It RANKS, it never answers: the BM25
 * coverage gate stays the only abstention gate (a dense match never opens it), and every answer still passes
 * {@code CitedAnswerCheck} or abstains. A pure read outside any transaction: no lock, no sweep, no write.
 *
 * <ol>
 *   <li>Boot provider {@code none}: exactly {@link PolicyRetrieval#rank}, and no {@code hybrid} block.</li>
 *   <li>The {@code retrieval-embedding} capability off (as shipped), or unreadable: exactly {@link PolicyRetrieval#rank},
 *       no {@code hybrid} block, no policy read — BM25 byte for byte. It is separate from the feature's drafted-answer
 *       capability, which gates only the model draft; neither turns the other on.</li>
 *   <li>The gated BM25 list (depth {@link #GATED_DEPTH}). Empty: no passage, {@code NOT_APPLIED GATE_CLOSED}, no policy
 *       read and no embedding. Otherwise the top K of it is today's answer ({@code base}).</li>
 *   <li>The policy read; anything but a usable record: {@code base}, {@code NOT_APPLIED HYBRID_POLICY_*}.</li>
 *   <li>{@code HYBRID_DISABLED} / {@code FEATURE_NOT_LISTED} / {@code EMBEDDER_NOT_GOVERNED}: {@code base}.</li>
 *   <li>Embed the question and the docs (BM25 score desc, id asc; at most {@code maxEmbedPerQuestion − 1}); dense
 *       candidates at or above {@code minSimilarity}, similarity desc, id asc, at most {@code candidateDepth}.</li>
 *   <li>RRF: {@code Σ w / (k + rank)}, the BM25 term first; a fused 0 is dropped; fused desc, BM25 score desc, id
 *       asc; top K.</li>
 *   <li>ON: the fused list ({@code APPLIED}). SHADOW: {@code base}, the fused refs beside it.</li>
 * </ol>
 */
@Component
public class HybridRetrieval {

    public static final String POLICY_LIBRARY = "POLICY_LIBRARY";
    public static final String DECISION_MEMORY = "DECISION_MEMORY";
    public static final String DEAL_DOCUMENTS = "DEAL_DOCUMENTS";
    /** The gated BM25 list is read this deep: the policy's {@code candidateDepth} ceiling. */
    public static final int GATED_DEPTH = HybridRetrievalPolicy.MAX_DEPTH;

    private final RetrievalEmbedders embedders;
    private final HybridRetrievalPolicyClient policies;

    public HybridRetrieval(RetrievalEmbedders embedders, HybridRetrievalPolicyClient policies) {
        this.embedders = embedders;
        this.policies = policies;
    }

    /** The passages to show, the {@code hybrid} block (null under {@code none}) and, when APPLIED, per-passage facts. */
    public record Result(List<PolicyRetrieval.Hit> hits, Map<String, Object> hybrid,
                         Map<Long, Map<String, Object>> perPassage) {
    }

    public Result retrieve(String feature, String question, List<PolicyRetrieval.Doc> docs, int topK,
                           Function<String, List<String>> tokenizer, BooleanSupplier capabilityOn,
                           LongFunction<Object> refOf) {
        // 1. none: today's retrieval, nothing else runs
        if (embedders.embedder().isEmpty()) {
            return new Result(PolicyRetrieval.rank(question, docs, topK, tokenizer), null, Map.of());
        }
        // 2. the retrieval-embedding capability (OFF as shipped; separate from the feature's drafted-answer
        //    capability, and neither turns the other on). Off — or unreadable, as an exception reads — is BM25 byte
        //    for byte: exactly today's ranking, no block, no policy read.
        boolean on;
        try {
            on = capabilityOn.getAsBoolean();
        } catch (RuntimeException e) {
            on = false;
        }
        if (!on) {
            return new Result(PolicyRetrieval.rank(question, docs, topK, tokenizer), null, Map.of());
        }
        RetrievalEmbedder emb = embedders.embedder().get();
        // 3. the gate decides whether anything is answered
        List<PolicyRetrieval.Hit> gated = PolicyRetrieval.rank(question, docs, GATED_DEPTH, tokenizer);
        if (gated.isEmpty()) {
            return new Result(List.of(), notApplied(emb, null, "GATE_CLOSED: no passage holds at least half of the"
                    + " question's terms, so nothing is answered and no embedding is computed"), Map.of());
        }
        List<PolicyRetrieval.Hit> base = List.copyOf(gated.subList(0, Math.min(topK, gated.size())));
        // 4. the policy of record (fail-soft)
        HybridRetrievalPolicyClient.Result read = policies.read();
        if (!(read instanceof HybridRetrievalPolicyClient.Read r)) {
            return new Result(base, notApplied(emb, null, read.label() + ": " + read.reason()), Map.of());
        }
        HybridRetrievalPolicy.Policy p = r.policy();
        // 5. the record's own checks
        if (!p.enabled()) {
            return new Result(base, notApplied(emb, r, "HYBRID_DISABLED: the hybrid retrieval policy is switched off,"
                    + " so the passages are ranked by BM25 only"), Map.of());
        }
        if (!p.features().contains(feature)) {
            return new Result(base, notApplied(emb, r, "FEATURE_NOT_LISTED: the hybrid retrieval policy does not list "
                    + feature + ", so its passages are ranked by BM25 only"), Map.of());
        }
        if (!emb.governedKind().equals(p.embedderKind()) || !emb.label().equals(p.embedderLabel())
                || emb.dimensions() != p.dimensions()) {
            return new Result(base, notApplied(emb, r, "EMBEDDER_NOT_GOVERNED: the policy governs "
                    + p.embedderKind() + " " + p.embedderLabel() + " (" + p.dimensions() + " dimensions), but this"
                    + " service runs " + emb.governedKind() + " " + emb.label() + " (" + emb.dimensions()
                    + " dimensions), so the passages are ranked by BM25 only"), Map.of());
        }

        // 6. embed
        List<PolicyRetrieval.Hit> scored = PolicyRetrieval.scored(question, docs, tokenizer);
        Map<Long, PolicyRetrieval.Hit> scoredById = new HashMap<>();
        for (PolicyRetrieval.Hit h : scored) scoredById.put(h.id(), h);
        Map<Long, String> textById = new HashMap<>();
        for (PolicyRetrieval.Doc d : docs) textById.put(d.id(), d.text());
        List<PolicyRetrieval.Hit> order = new ArrayList<>(scored);
        order.sort(Comparator.comparingDouble(PolicyRetrieval.Hit::score).reversed()
                .thenComparingLong(PolicyRetrieval.Hit::id));
        int budget = Math.max(0, p.maxEmbedPerQuestion() - 1);
        List<PolicyRetrieval.Hit> toEmbed = order.size() > budget ? order.subList(0, budget) : order;
        int skipped = docs.size() - toEmbed.size();
        List<String> texts = new ArrayList<>(toEmbed.size() + 1);
        texts.add(question);
        for (PolicyRetrieval.Hit h : toEmbed) texts.add(textById.get(h.id()));
        List<float[]> vectors = emb.embed(texts, tokenizer);
        float[] qv = vectors.get(0);
        Map<Long, Double> sim = new HashMap<>();
        for (int i = 0; i < toEmbed.size(); i++) {
            sim.put(toEmbed.get(i).id(), ConceptHashEmbedder.similarity(qv, vectors.get(i + 1)));
        }
        List<Long> dense = new ArrayList<>();
        for (PolicyRetrieval.Hit h : toEmbed) {
            if (sim.get(h.id()) >= p.minSimilarity()) dense.add(h.id());
        }
        dense.sort(Comparator.<Long>comparingDouble(id -> sim.get(id)).reversed().thenComparingLong(id -> id));
        if (dense.size() > p.candidateDepth()) dense = new ArrayList<>(dense.subList(0, p.candidateDepth()));
        List<Long> bm25 = new ArrayList<>();
        for (PolicyRetrieval.Hit h : gated) {
            if (bm25.size() >= p.candidateDepth()) break;
            bm25.add(h.id());
        }

        // 7. fuse (RRF), the BM25 term first
        Map<Long, Integer> rb = new HashMap<>();
        for (int i = 0; i < bm25.size(); i++) rb.put(bm25.get(i), i + 1);
        Map<Long, Integer> rd = new HashMap<>();
        for (int i = 0; i < dense.size(); i++) rd.put(dense.get(i), i + 1);
        LinkedHashSet<Long> union = new LinkedHashSet<>(bm25);
        union.addAll(dense);
        Map<Long, Double> fusedScore = new HashMap<>();
        List<Long> fused = new ArrayList<>();
        for (Long id : union) {
            double f = 0.0;
            if (rb.containsKey(id)) f += p.bm25Weight() / (p.k() + rb.get(id));
            if (rd.containsKey(id)) f += p.denseWeight() / (p.k() + rd.get(id));
            if (f == 0.0) continue;
            fusedScore.put(id, f);
            fused.add(id);
        }
        fused.sort(Comparator.<Long>comparingDouble(fusedScore::get).reversed()
                .thenComparing(Comparator.<Long>comparingDouble(id -> scoredById.get(id).score()).reversed())
                .thenComparingLong(id -> id));
        if (fused.size() > topK) fused = new ArrayList<>(fused.subList(0, topK));

        // retrievedBy follows gate membership: a passage BM25 gated is BOTH or BM25 whatever the candidate depth cut,
        // and DENSE (counted in denseOnly) is only a passage the gate did not pass.
        java.util.Set<Long> gatedIds = new java.util.HashSet<>();
        for (PolicyRetrieval.Hit h : gated) gatedIds.add(h.id());
        Map<Long, Map<String, Object>> facts = new LinkedHashMap<>();
        int denseOnly = 0;
        for (Long id : fused) {
            boolean inG = gatedIds.contains(id);
            boolean inD = rd.containsKey(id);
            if (inD && !inG) denseOnly++;
            Map<String, Object> f = new LinkedHashMap<>();
            f.put("retrievedBy", inG && inD ? "BOTH" : inG ? "BM25" : "DENSE");
            f.put("bm25Rank", rb.get(id));
            f.put("denseRank", rd.get(id));
            Double s = sim.get(id);
            f.put("similarity", s == null ? null : round4(s));
            f.put("similarityExact", s);
            f.put("fusedScore", fusedScore.get(id));
            facts.put(id, f);
        }
        String methodLabel = "BM25 fused with the " + (emb.kind().equals("DETERMINISTIC") ? "bundled concept embedding"
                : "model embedding") + " (" + p.fusionMethod() + " k " + p.k() + ", weights " + num(p.bm25Weight())
                + " / " + num(p.denseWeight()) + ")";
        boolean applied = "ON".equals(p.mode());
        Map<String, Object> h = block(applied ? "APPLIED" : "SHADOW", applied
                        ? "HYBRID_APPLIED: the passages are BM25's gated hits fused with the embedding's candidates"
                        : "HYBRID_SHADOW: the passages shown are BM25's; the fused ranking is recorded beside them",
                emb, r);
        Map<String, Object> fusion = new LinkedHashMap<>();
        fusion.put("method", p.fusionMethod());
        fusion.put("k", p.k());
        Map<String, Object> w = new LinkedHashMap<>();
        w.put("bm25", p.bm25Weight());
        w.put("dense", p.denseWeight());
        fusion.put("weights", w);
        h.put("fusion", fusion);
        Map<String, Object> dn = new LinkedHashMap<>();
        dn.put("minSimilarity", p.minSimilarity());
        dn.put("candidateDepth", p.candidateDepth());
        dn.put("embedded", toEmbed.size());
        dn.put("skipped", skipped);
        dn.put("candidates", dense.size());
        h.put("dense", dn);
        h.put("denseOnly", denseOnly);
        h.put("methodLabel", methodLabel);
        if (applied) {
            List<PolicyRetrieval.Hit> hits = new ArrayList<>();
            for (Long id : fused) hits.add(scoredById.get(id));
            return new Result(hits, h, facts);
        }
        List<Map<String, Object>> shadow = new ArrayList<>();
        for (Long id : fused) {
            Map<String, Object> s = new LinkedHashMap<>();
            s.put("ref", refOf.apply(id));
            s.putAll(facts.get(id));
            shadow.add(s);
        }
        h.put("shadow", shadow);
        return new Result(base, h, Map.of());
    }

    /** The audit detail's summary of a {@code hybrid} block. */
    public static Map<String, Object> auditOf(Map<String, Object> hybrid) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("status", hybrid.get("status"));
        String reason = String.valueOf(hybrid.get("reason"));
        int c = reason.indexOf(':');
        m.put("reasonCode", c > 0 ? reason.substring(0, c) : reason);
        Object policy = hybrid.get("policy");
        m.put("policyVersion", policy instanceof Map<?, ?> pm ? pm.get("version") : null);
        Object e = hybrid.get("embedder");
        m.put("embedderLabel", e instanceof Map<?, ?> em ? em.get("label") : null);
        m.put("denseOnly", hybrid.get("denseOnly"));
        return m;
    }

    /** {@code retrieval.method} with the fused method's label, under APPLIED only. */
    public static String method(String method, Map<String, Object> hybrid) {
        if (hybrid == null || !"APPLIED".equals(hybrid.get("status"))) return method;
        return method + " + " + hybrid.get("methodLabel");
    }

    private static Map<String, Object> notApplied(RetrievalEmbedder emb, HybridRetrievalPolicyClient.Read r,
                                                  String reason) {
        Map<String, Object> h = block("NOT_APPLIED", reason, emb, r);
        h.put("fusion", null);
        h.put("dense", null);
        h.put("denseOnly", 0);
        h.put("methodLabel", null);
        return h;
    }

    private static Map<String, Object> block(String status, String reason, RetrievalEmbedder emb,
                                             HybridRetrievalPolicyClient.Read r) {
        Map<String, Object> h = new LinkedHashMap<>();
        h.put("status", status);
        h.put("reason", reason);
        if (r == null) {
            h.put("policy", null);
        } else {
            Map<String, Object> pm = new LinkedHashMap<>();
            pm.put("recordId", r.recordId());
            pm.put("version", r.version());
            h.put("policy", pm);
        }
        Map<String, Object> em = new LinkedHashMap<>();
        em.put("kind", emb.kind());
        em.put("label", emb.label());
        em.put("dimensions", emb.dimensions());
        h.put("embedder", em);
        return h;
    }

    private static double round4(double v) {
        return Math.round(v * 10000.0) / 10000.0;
    }

    private static String num(double v) {
        return BigDecimal.valueOf(v).stripTrailingZeros().toPlainString();
    }
}
