package com.helix.counterparty.service;

import com.helix.common.audit.AuditEvent;
import com.helix.common.audit.AuditService;
import com.helix.common.llm.LlmClient;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.counterparty.client.ConfigMasterClient.UboThreshold;
import com.helix.counterparty.dto.Dtos.UboEdgeView;
import com.helix.counterparty.dto.Dtos.UboGraph;
import com.helix.counterparty.dto.Dtos.UboStructureRequest;
import com.helix.counterparty.entity.UboEdge;
import com.helix.counterparty.entity.UboNode;
import com.helix.counterparty.repo.UboEdgeRepository;
import com.helix.counterparty.repo.UboNodeRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Resolves a declared ownership structure into a beneficial-ownership graph and
 * computes each natural person's effective ownership of the counterparty by
 * summing the product of edge percentages along every path (PRD §1, US-1.1).
 * Persons at/above the UBO threshold are flagged; circular references and
 * low-confidence nodes are surfaced for human review — never silently dropped.
 *
 * <p>The threshold is the active CDD_TIERS pack's {@code ubo_threshold_pct} for the
 * counterparty's jurisdiction ({@link com.helix.counterparty.client.ConfigMasterClient#uboThreshold}),
 * resolved by the CALLER before the transaction opens — an HTTP read inside a transaction would hold
 * the single SQLite connection for the whole round trip. When config cannot supply it the built-in
 * 10% is used, labelled {@code BUILT_IN} on the audit detail and on the graph read model.</p>
 */
@Service
public class UboService {

    private static final double REVIEW_CONFIDENCE = 0.80;

    private final UboNodeRepository nodes;
    private final UboEdgeRepository edges;
    private final AuditService audit;
    private final LlmClient llm;

    public UboService(UboNodeRepository nodes, UboEdgeRepository edges, AuditService audit, LlmClient llm) {
        this.nodes = nodes;
        this.edges = edges;
        this.audit = audit;
        this.llm = llm;
    }

    @Transactional
    public List<UboNode> resolve(Long counterpartyId, String reference, UboStructureRequest req, String actor,
                                 UboThreshold threshold) {
        final double uboThreshold = threshold.fraction();
        nodes.deleteByCounterpartyId(counterpartyId);
        edges.deleteByCounterpartyId(counterpartyId);

        // Persist edges (parent owns child).
        Map<String, List<UboEdge>> outgoing = new HashMap<>();
        for (var e : req.edges()) {
            UboEdge edge = new UboEdge();
            edge.setCounterpartyId(counterpartyId);
            edge.setParentKey(e.parent());
            edge.setChildKey(e.child());
            edge.setOwnershipPct(e.ownershipPct());
            edges.save(edge);
            outgoing.computeIfAbsent(e.parent(), k -> new ArrayList<>()).add(edge);
        }

        boolean hasCycle = detectCycle(req);

        // The counterparty itself is the ROOT (the entity being owned).
        String rootKey = req.nodes().stream()
                .filter(n -> "ROOT".equalsIgnoreCase(n.type()))
                .map(UboStructureRequest.NodeInput::key)
                .findFirst()
                .orElse(req.nodes().isEmpty() ? null : req.nodes().get(0).key());

        List<UboNode> result = new ArrayList<>();
        int flaggedUbos = 0;
        // Per-UBO facts for the advisory narrative — keyed by node key, never the (PII) name.
        List<String> uboFacts = new ArrayList<>();
        for (var n : req.nodes()) {
            UboNode node = new UboNode();
            node.setCounterpartyId(counterpartyId);
            node.setNodeKey(n.key());
            node.setName(n.name());
            node.setNodeType(n.type());
            node.setCountry(n.country());
            node.setConfidence(n.confidence() == null ? 1.0 : n.confidence());

            double effective = "PERSON".equalsIgnoreCase(n.type())
                    ? effectiveOwnership(n.key(), rootKey, outgoing, hasCycle)
                    : 0.0;
            node.setEffectiveOwnership(effective);
            boolean isUbo = "PERSON".equalsIgnoreCase(n.type()) && effective >= uboThreshold;
            node.setUbo(isUbo);
            // Route to a reviewer when identity confidence is low or the graph has gaps.
            node.setNeedsReview(node.getConfidence() < REVIEW_CONFIDENCE || hasCycle);
            if (isUbo) {
                flaggedUbos++;
                uboFacts.add(node.getNodeKey() + "=" + String.format(Locale.UK, "%.1f%%", effective * 100));
            }
            result.add(nodes.save(node));
        }

        // Deterministic resolution summary is always the fallback (byte-identical when provider=none).
        // The threshold is quoted as the pack states it (pct), never re-derived from the fraction.
        String template = "Resolved %d nodes; %d UBO(s) >= %s%%%s".formatted(
                result.size(), flaggedUbos, pctText(threshold.pct()),
                hasCycle ? "; CIRCULAR ownership flagged for review" : "");
        String message = template;

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("uboThreshold", uboThreshold);
        detail.put("uboThresholdPct", threshold.pct());
        detail.put("uboThresholdSource", threshold.source());
        detail.put("jurisdiction", threshold.jurisdiction());
        detail.put("hasCycle", hasCycle);
        detail.put("uboCount", flaggedUbos);

        // Optional advisory LLM narrative: when a bank has configured an external model it drafts
        // the human-readable resolution explanation grounded ONLY in the deterministic facts
        // (node/UBO counts, threshold, cycle flag, per-UBO effective ownership). The ownership
        // maths, UBO flags and the graph are authoritative and untouched — only the accompanying
        // explanation text changes. Provider 'none' (default) → the deterministic message.
        LlmResult r = llmNarrative(result.size(), flaggedUbos, hasCycle, uboFacts, template, reference,
                threshold.pct());
        // ATTRIBUTION: r.usable() is this run's OWN observation — llmNarrative returns a non-usable
        // result when the provider is not configured, the call failed, or the text came back empty,
        // and the summary then stays the deterministic `template`. Read AFTER the call, never
        // inferred from configuration. The event's summary IS the drafted narrative on the model
        // branch, so the two agree about the same output; on the fallback branch the summary is
        // deterministic Java and SYSTEM/engine is the honest stamp. Either way the ownership maths,
        // UBO flags and the graph itself are authoritative and were never model-touched.
        boolean modelDrafted = r.usable();
        if (modelDrafted) {
            message = r.text().strip();
            detail.put("llmDrafted", true);
            detail.put("llmModel", r.model());
        }

        audit.advisory(modelDrafted, "ubo-graph-resolver", "UBO_RESOLVED", "Counterparty", reference,
                message, detail);
        return result;
    }

    /**
     * Advisory LLM explanation that accompanies the resolved UBO graph, grounded ONLY in the
     * deterministic resolution facts (node/UBO counts, threshold, cycle flag, per-UBO effective
     * ownership by node key). It quotes those figures verbatim and re-decides nothing — the
     * ownership percentages, UBO flags and graph are authoritative. Returns a non-usable result
     * when not configured / failed / empty so the caller keeps the deterministic message.
     */
    private LlmResult llmNarrative(int nodeCount, int uboCount, boolean hasCycle,
                                   List<String> uboFacts, String deterministic, String subjectRef,
                                   double thresholdPct) {
        String system = "You are drafting an ADVISORY, plain-prose explanation that accompanies a resolved "
                + "beneficial-ownership (UBO) graph in a wholesale-credit KYC workflow. capability=ubo-narrative. "
                + "In 2-3 sentences, summarise the resolution outcome using ONLY the facts supplied. Reuse the node "
                + "count, UBO count, threshold and every ownership percentage verbatim — never invent or change a "
                + "value, and never re-decide who is a UBO. The ownership maths and UBO flags are authoritative and "
                + "fixed; this narrative is explanatory only and a named human reviews the graph.";
        String user = "Nodes resolved: " + nodeCount
                + "\nUBOs at/above threshold: " + uboCount
                + "\nUBO threshold: " + pctText(thresholdPct) + "%"
                + "\nCircular ownership detected: " + hasCycle
                + "\nPer-UBO effective ownership (nodeKey=pct — do not change): "
                + (uboFacts.isEmpty() ? "none at/above threshold" : String.join(", ", uboFacts))
                + "\nDeterministic summary for reference (improve the wording, not the facts): " + deterministic;
        return safeComplete(LlmRequest.of("ubo-narrative", system, user, subjectRef));
    }

    private LlmResult safeComplete(LlmRequest req) {
        try {
            LlmResult r = llm.complete(req);
            return r == null ? LlmResult.notConfigured() : r;
        } catch (Exception e) {
            return LlmResult.failed(e.getMessage());
        }
    }

    /**
     * Effective ownership of {@code personKey} over {@code rootKey}: sum over all
     * directed paths person→…→root of the product of edge ownership percentages.
     */
    private double effectiveOwnership(String personKey, String rootKey,
                                      Map<String, List<UboEdge>> outgoing, boolean hasCycle) {
        if (rootKey == null || hasCycle) {
            return 0.0;
        }
        return walk(personKey, rootKey, outgoing, 1.0, new HashSet<>());
    }

    private double walk(String current, String rootKey, Map<String, List<UboEdge>> outgoing,
                        double acc, Set<String> visiting) {
        if (current.equals(rootKey)) {
            return acc;
        }
        if (!visiting.add(current)) {
            return 0.0; // guard against cycles during traversal
        }
        double total = 0.0;
        for (UboEdge e : outgoing.getOrDefault(current, List.of())) {
            total += walk(e.getChildKey(), rootKey, outgoing, acc * e.getOwnershipPct(), visiting);
        }
        visiting.remove(current);
        return total;
    }

    private boolean detectCycle(UboStructureRequest req) {
        Map<String, List<String>> adj = new HashMap<>();
        for (var e : req.edges()) {
            adj.computeIfAbsent(e.parent(), k -> new ArrayList<>()).add(e.child());
        }
        Set<String> visited = new HashSet<>();
        Set<String> stack = new HashSet<>();
        for (String node : adj.keySet()) {
            if (dfsCycle(node, adj, visited, stack)) {
                return true;
            }
        }
        return false;
    }

    private boolean dfsCycle(String node, Map<String, List<String>> adj, Set<String> visited, Set<String> stack) {
        if (stack.contains(node)) {
            return true;
        }
        if (!visited.add(node)) {
            return false;
        }
        stack.add(node);
        for (String next : adj.getOrDefault(node, List.of())) {
            if (dfsCycle(next, adj, visited, stack)) {
                return true;
            }
        }
        stack.remove(node);
        return false;
    }

    @Transactional(readOnly = true)
    public List<UboNode> graph(Long counterpartyId) {
        return nodes.findByCounterpartyId(counterpartyId);
    }

    /**
     * Combined read model: the resolved nodes AND the persisted ownership edges, so the frontend
     * can render the ownership tree on load. Pure read — the resolver, thresholds and
     * effective-ownership maths are untouched; {@link #graph(Long)} stays as the node-only view.
     */
    @Transactional(readOnly = true)
    public UboGraph graphDetail(Long counterpartyId, String reference, UboThreshold threshold) {
        List<UboNode> nodeList = nodes.findByCounterpartyId(counterpartyId);
        List<UboEdgeView> edgeList = edges.findByCounterpartyId(counterpartyId).stream()
                .map(e -> new UboEdgeView(e.getParentKey(), e.getChildKey(), e.getOwnershipPct()))
                .toList();
        // The last resolve's narrative and ITS OWN provenance, read back from the UBO_RESOLVED event
        // that resolve stamped (newest first). audit.advisory records modelCall = r.usable() — the
        // run's own observation — on every such event, so the flag is the trail's, never re-derived
        // from configuration. An event without a boolean modelCall states nothing: null, which the
        // screen renders as PROVENANCE NOT STATED.
        AuditEvent last = reference == null ? null : audit.forSubject("Counterparty", reference).stream()
                .filter(e -> "UBO_RESOLVED".equals(e.getEventType()))
                .findFirst().orElse(null);
        String narrative = last == null ? null : last.getSummary();
        Boolean narrativeLlmDrafted = last != null && last.getDetail() != null
                && last.getDetail().get("modelCall") instanceof Boolean b ? b : null;
        String narrativeAt = last == null || last.getOccurredAt() == null ? null : last.getOccurredAt().toString();

        // The threshold the STORED flags were classified at — the last resolve's own record of it. The
        // threshold above is the one in force NOW; a pack change since the resolve does not re-classify
        // the flags, so stating only the current one would misdescribe them.
        Map<String, Object> d = last == null || last.getDetail() == null ? Map.of() : last.getDetail();
        // A resolve stamped before the pack-driven threshold recorded only the fraction (uboThreshold), with no
        // pct and no source: its percentage is that fraction restated exactly, and its source stays unstated.
        Double statedPct = d.get("uboThresholdPct") instanceof Number n ? n.doubleValue() : null;
        Double statedFraction = d.get("uboThreshold") instanceof Number n ? n.doubleValue() : null;
        Double classifiedPct = statedPct != null ? statedPct
                : statedFraction == null ? null
                : java.math.BigDecimal.valueOf(statedFraction).movePointRight(2).doubleValue();
        Double classifiedFraction = statedFraction != null ? statedFraction
                : classifiedPct == null ? null
                : java.math.BigDecimal.valueOf(classifiedPct).movePointLeft(2).doubleValue();
        String classifiedSource = d.get("uboThresholdSource") instanceof String x ? x : null;
        String classifiedJurisdiction = d.get("jurisdiction") instanceof String x ? x : null;
        String basis;
        Boolean changed;
        String note;
        if (nodeList.isEmpty()) {
            basis = "NOT_RESOLVED";
            changed = null;
            note = "No ownership structure has been resolved, so no UBO flag has been classified.";
        } else if (last == null) {
            basis = "NO_RESOLVE_EVENT";
            changed = null;
            note = "The stored UBO flags carry no resolve record on the trail, so the threshold they were classified "
                    + "at is not stated; they may predate a threshold change.";
        } else if (classifiedPct == null) {
            basis = "RESOLVE_EVENT_NO_THRESHOLD";
            changed = null;
            note = ("The stored UBO flags were classified at the resolve of %s, which recorded no threshold; they "
                    + "may predate a threshold change. The threshold in force now is %s%%.")
                    .formatted(narrativeAt, pctText(threshold.pct()));
        } else {
            basis = "RESOLVE_EVENT";
            changed = Math.abs(classifiedPct - threshold.pct()) > 1e-9
                    || (classifiedJurisdiction != null && threshold.jurisdiction() != null
                        && !classifiedJurisdiction.equalsIgnoreCase(threshold.jurisdiction()));
            String at = "The stored UBO flags were classified at %s%% (%s%s) at the resolve of %s"
                    .formatted(pctText(classifiedPct), classifiedSource == null ? "source not stated" : classifiedSource,
                            classifiedJurisdiction == null ? "" : ", " + classifiedJurisdiction, narrativeAt);
            note = changed
                    ? at + "; the threshold in force now is %s%% (%s) — the flags were NOT re-classified, re-resolve the structure to classify them at it."
                            .formatted(pctText(threshold.pct()), threshold.source())
                    : at + "; the threshold in force now is the same %s%%%s.".formatted(pctText(threshold.pct()),
                            classifiedSource != null && !classifiedSource.equals(threshold.source())
                                    ? " (now from " + threshold.source() + ")" : "");
        }
        return new UboGraph(nodeList, edgeList, threshold.fraction(), threshold.pct(), threshold.source(),
                threshold.jurisdiction(), narrative, narrativeLlmDrafted, narrativeAt,
                classifiedFraction, classifiedPct, classifiedSource, classifiedJurisdiction,
                last == null ? null : narrativeAt, basis, changed, note);
    }

    /**
     * A threshold percentage as text: whole numbers without decimals ("10"), anything else with the
     * precision the pack stated ("7.5"), so the summary never rounds 7.5% up to "8%". Locale-fixed.
     */
    private static String pctText(double pct) {
        if (pct == Math.rint(pct)) return String.format(Locale.UK, "%.0f", pct);
        return java.math.BigDecimal.valueOf(pct).stripTrailingZeros().toPlainString();
    }
}
