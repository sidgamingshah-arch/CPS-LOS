package com.helix.decision.api;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.report.ReportSourceGate;
import com.helix.decision.entity.AutoDecision;
import com.helix.decision.entity.AutoDecisionReversal;
import com.helix.decision.entity.AutoDecisionShadow;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.entity.MerItem;
import com.helix.decision.repo.AutoDecisionRepository;
import com.helix.decision.repo.AutoDecisionReversalRepository;
import com.helix.decision.repo.AutoDecisionShadowRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import com.helix.decision.repo.MerItemRepository;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.data.domain.Sort;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Theme M / H.8: the book-wide, READ-ONLY rows portfolio-service's report builder builds its DECISIONS, MER and
 * AUTO_DECISIONS datasets from. Each row is a verbatim projection of the row of record (no figure is derived here);
 * nothing is written. Gated by {@link ReportSourceGate} (REPORT_DATASET_BANKWIDE): portfolio-service calls as its
 * declared reader and narrows the rows to the human reader's scope itself.
 *
 * <p>BDB H.4: each automated-decision EVALUATION row states the OVERRIDE and APPEAL reversals recorded against its
 * decision ({@code auto_decision_reversals}, keyed by the decision id: status, routed decision, requested time); a row
 * with no automated decision (a REFER, a SHADOW) has nothing to reverse ({@code reversible} false). The DECISIONS rows
 * carry {@code supersedesDecisionId} / {@code autoReversalId} and flag an AUTOMATED decline a later row supersedes, the
 * same rule origination's status of record applies, so a report can leave out a decline that is no longer binding.</p>
 */
@RestController
@RequestMapping("/api/report-sources")
public class ReportSourceController {

    static final String REVERSAL_BASIS = "auto_decision_reversals recorded against the automated decision (BDB H.4),"
            + " oldest first; a ROUTE_FAILED reversal's route was refused, so the automated decline stands";

    private final CreditDecisionRepository decisions;
    private final MerItemRepository mer;
    private final AutoDecisionRepository autoDecisions;
    private final AutoDecisionShadowRepository shadows;
    private final AutoDecisionReversalRepository reversals;
    private final ActorDirectory directory;

    public ReportSourceController(CreditDecisionRepository decisions, MerItemRepository mer,
                                  AutoDecisionRepository autoDecisions, AutoDecisionShadowRepository shadows,
                                  AutoDecisionReversalRepository reversals,
                                  @Autowired(required = false) ActorDirectory directory) {
        this.decisions = decisions;
        this.mer = mer;
        this.autoDecisions = autoDecisions;
        this.shadows = shadows;
        this.reversals = reversals;
        this.directory = directory;
    }

    @GetMapping("/decisions")
    @Transactional(readOnly = true)
    public List<Map<String, Object>> decisions(@RequestHeader(value = "X-Actor", required = false) String actor) {
        ReportSourceGate.require(directory, actor);
        List<CreditDecision> all = decisions.findAll(Sort.by("id"));
        // An AUTOMATED decline a row names in supersedesDecisionId (an H.4 override / appeal routed to people) is no
        // longer binding — the same rule origination's StatusOfRecord applies; it is flagged, never removed.
        Set<Long> named = new HashSet<>();
        for (CreditDecision d : all) if (d.getSupersedesDecisionId() != null) named.add(d.getSupersedesDecisionId());
        List<Map<String, Object>> out = new ArrayList<>();
        for (CreditDecision d : all) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", d.getId());
            m.put("applicationReference", d.getApplicationReference());
            m.put("counterpartyName", d.getCounterpartyName());
            m.put("amount", d.getAmount());
            m.put("currency", d.getCurrency());
            m.put("routedExposure", d.getRoutedExposure());
            m.put("segment", d.getSegment());
            m.put("finalGrade", d.getFinalGrade());
            m.put("requiredAuthority", d.getRequiredAuthority());
            m.put("committeeMode", d.isCommitteeMode());
            m.put("status", d.getStatus());
            m.put("outcome", d.getOutcome());
            m.put("decisionMode", d.getDecisionMode());
            m.put("reasonCodes", d.getReasonCodes() == null ? List.of() : d.getReasonCodes());
            m.put("doaPackCode", d.getDoaPackCode());
            m.put("doaPackVersion", d.getDoaPackVersion());
            m.put("routedBy", d.getRoutedBy());
            m.put("decidedBy", d.getDecidedBy());
            m.put("decidedAt", d.getDecidedAt() == null ? null : d.getDecidedAt().toString());
            m.put("createdAt", d.getCreatedAt() == null ? null : d.getCreatedAt().toString());
            m.put("supersedesDecisionId", d.getSupersedesDecisionId());
            m.put("autoReversalId", d.getAutoReversalId());
            m.put("superseded", named.contains(d.getId()) && "AUTOMATED".equals(d.getDecisionMode())
                    && "DECLINE".equals(d.getOutcome()));
            out.add(m);
        }
        return out;
    }

    @GetMapping("/mer")
    @Transactional(readOnly = true)
    public List<Map<String, Object>> mer(@RequestHeader(value = "X-Actor", required = false) String actor) {
        ReportSourceGate.require(directory, actor);
        List<Map<String, Object>> out = new ArrayList<>();
        for (MerItem i : mer.findAll(Sort.by("id"))) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", i.getId());
            m.put("applicationReference", i.getApplicationReference());
            m.put("counterpartyName", i.getCounterpartyName());
            m.put("itemType", i.getItemType());
            m.put("category", i.getCategory());
            m.put("criticality", i.getCriticality());
            m.put("status", i.getStatus());
            m.put("owner", i.getOwner());
            m.put("dueDate", i.getDueDate() == null ? null : i.getDueDate().toString());
            m.put("recurring", i.isRecurring());
            m.put("cycleCount", i.getCycleCount());
            out.add(m);
        }
        return out;
    }

    @GetMapping("/auto-decisions")
    @Transactional(readOnly = true)
    public Map<String, Object> autoDecisions(@RequestHeader(value = "X-Actor", required = false) String actor) {
        ReportSourceGate.require(directory, actor);
        Map<Long, List<AutoDecisionReversal>> reversed = new HashMap<>();
        Map<String, Map<String, Integer>> totals = new LinkedHashMap<>();
        totals.put("OVERRIDE", statusCounts());
        totals.put("APPEAL", statusCounts());
        for (AutoDecisionReversal r : reversals.findAll(Sort.by("id"))) {
            if (r.getDecisionId() != null) reversed.computeIfAbsent(r.getDecisionId(), x -> new ArrayList<>()).add(r);
            totals.computeIfAbsent(String.valueOf(r.getKind()), x -> statusCounts())
                    .merge(String.valueOf(r.getStatus()), 1, Integer::sum);
        }
        List<Map<String, Object>> rows = new ArrayList<>();
        for (AutoDecision a : autoDecisions.findAll(Sort.by("id"))) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("kind", "EVALUATION");
            m.put("id", a.getId());
            m.put("applicationReference", a.getApplicationReference());
            m.put("schemeCode", a.getSchemeCode());
            m.put("mode", a.getMode());
            m.put("outcome", a.getOutcome());
            m.put("ruleId", a.getRuleId());
            m.put("reasonCodes", a.getReasonCodes() == null ? List.of() : a.getReasonCodes());
            m.put("referReasons", a.getReferReasons() == null ? List.of() : a.getReferReasons());
            m.put("packCode", a.getPackCode());
            m.put("packVersion", a.getPackVersion());
            m.put("pins", a.getPins() == null ? Map.of() : a.getPins());
            m.put("decisionId", a.getDecisionId());
            m.put("createdAt", a.getCreatedAt() == null ? null : a.getCreatedAt().toString());
            // Only an evaluation that recorded an automated decision can be overridden or appealed (H.4).
            boolean reversible = a.getDecisionId() != null;
            List<AutoDecisionReversal> mine = reversible ? reversed.getOrDefault(a.getDecisionId(), List.of()) : List.of();
            m.put("reversible", reversible);
            m.put("overrides", reversalRows(mine, "OVERRIDE"));
            m.put("appeals", reversalRows(mine, "APPEAL"));
            rows.add(m);
        }
        for (AutoDecisionShadow s : shadows.findAll(Sort.by("id"))) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("kind", "SHADOW");
            m.put("id", s.getId());
            m.put("applicationReference", s.getApplicationReference());
            m.put("schemeCode", s.getSchemeCode());
            m.put("mode", "SHADOW");
            m.put("outcome", s.getWouldBeOutcome());
            m.put("ruleId", s.getRuleId());
            m.put("reasonCodes", s.getReasonCodes() == null ? List.of() : s.getReasonCodes());
            m.put("referReasons", s.getReferReasons() == null ? List.of() : s.getReferReasons());
            m.put("packCode", s.getPackCode());
            m.put("packVersion", s.getPackVersion());
            m.put("pins", s.getPins() == null ? Map.of() : s.getPins());
            m.put("decisionId", s.getRoutedDecisionId());
            m.put("createdAt", s.getCreatedAt() == null ? null : s.getCreatedAt().toString());
            // A SHADOW decided nothing (its decisionId is the human route's): there is no automated decision to reverse.
            m.put("reversible", false);
            m.put("overrides", List.of());
            m.put("appeals", List.of());
            rows.add(m);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("rows", rows);
        out.put("overrides", reversalTotals(totals.get("OVERRIDE")));
        out.put("appeals", reversalTotals(totals.get("APPEAL")));
        out.put("provenance", "DETERMINISTIC");
        return out;
    }

    private static List<Map<String, Object>> reversalRows(List<AutoDecisionReversal> rows, String kind) {
        List<Map<String, Object>> out = new ArrayList<>();
        for (AutoDecisionReversal r : rows) {
            if (!kind.equals(r.getKind())) continue;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", r.getId());
            m.put("status", r.getStatus());
            m.put("routedDecisionId", r.getRoutedDecisionId());
            m.put("requestedBy", r.getRequestedBy());
            m.put("requestedAt", r.getCreatedAt() == null ? null : r.getCreatedAt().toString());
            m.put("closedAt", r.getClosedAt() == null ? null : r.getClosedAt().toString());
            out.add(m);
        }
        return out;
    }

    private static Map<String, Integer> statusCounts() {
        Map<String, Integer> m = new LinkedHashMap<>();
        for (String st : List.of("OPEN", "ROUTED", "DECIDED", "ROUTE_FAILED")) m.put(st, 0);
        return m;
    }

    private static Map<String, Object> reversalTotals(Map<String, Integer> byStatus) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("status", "STATED");
        m.put("recorded", byStatus.values().stream().mapToInt(Integer::intValue).sum());
        m.put("byStatus", byStatus);
        m.put("basis", REVERSAL_BASIS);
        return m;
    }
}
