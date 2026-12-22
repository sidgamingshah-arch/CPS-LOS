package com.helix.decision.api;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.report.ReportSourceGate;
import com.helix.decision.entity.AutoDecision;
import com.helix.decision.entity.AutoDecisionShadow;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.entity.MerItem;
import com.helix.decision.repo.AutoDecisionRepository;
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
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme M / H.8: the book-wide, READ-ONLY rows portfolio-service's report builder builds its DECISIONS, MER and
 * AUTO_DECISIONS datasets from. Each row is a verbatim projection of the row of record (no figure is derived here);
 * nothing is written. Gated by {@link ReportSourceGate} (REPORT_DATASET_BANKWIDE): portfolio-service calls as its
 * declared reader and narrows the rows to the human reader's scope itself.
 *
 * <p>Overrides and appeals of an automated decision are NOT read here: no such rows exist on this build, so the
 * AUTO_DECISIONS answer states {@code overrides} / {@code appeals} as NOT_STATED with the reason.</p>
 */
@RestController
@RequestMapping("/api/report-sources")
public class ReportSourceController {

    static final String NO_OVERRIDE_SOURCE =
            "no automated-decision override or appeal record is held on this build (Theme H.4)";

    private final CreditDecisionRepository decisions;
    private final MerItemRepository mer;
    private final AutoDecisionRepository autoDecisions;
    private final AutoDecisionShadowRepository shadows;
    private final ActorDirectory directory;

    public ReportSourceController(CreditDecisionRepository decisions, MerItemRepository mer,
                                  AutoDecisionRepository autoDecisions, AutoDecisionShadowRepository shadows,
                                  @Autowired(required = false) ActorDirectory directory) {
        this.decisions = decisions;
        this.mer = mer;
        this.autoDecisions = autoDecisions;
        this.shadows = shadows;
        this.directory = directory;
    }

    @GetMapping("/decisions")
    @Transactional(readOnly = true)
    public List<Map<String, Object>> decisions(@RequestHeader(value = "X-Actor", required = false) String actor) {
        ReportSourceGate.require(directory, actor);
        List<Map<String, Object>> out = new ArrayList<>();
        for (CreditDecision d : decisions.findAll(Sort.by("id"))) {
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
            rows.add(m);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("rows", rows);
        out.put("overrides", Map.of("status", "NOT_STATED", "reason", NO_OVERRIDE_SOURCE));
        out.put("appeals", Map.of("status", "NOT_STATED", "reason", NO_OVERRIDE_SOURCE));
        out.put("provenance", "DETERMINISTIC");
        return out;
    }
}
