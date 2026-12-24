package com.helix.decision.service;

import com.helix.common.web.UpstreamErrors;
import com.helix.decision.client.UpstreamClient;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * How each AI CAM template section is treated when CPS asks the module for the memo narrative:
 * CPS_FIGURES (skipped at the module, rendered by CPS from its figures of record), NARRATIVE (drafted by
 * AI CAM, imported as an advisory draft a named non-requester must approve) or NOT_IMPORTED (skipped at
 * the module, with a recorded reason). The built-in default can be overridden per section through the
 * governed master type {@code AICAM_SECTION_MAP} (maker-checker via the generic master engine).
 */
@Component
public class AiCamSectionMap {

    public static final Set<String> SLOTS = Set.of("industry_outlook", "management_quality",
            "financial_commentary", "structure_commentary", "risk_commentary");
    static final String FIG_REASON = "rendered by CPS from its figures of record (deterministic); no model drafts this section";

    public record Entry(String treatment, boolean skipAtModule, String cpsSlot, String cpsFigureSection,
                        String reason) {
    }

    public record PlanRow(String code, String name, String part, Integer order, String treatment, boolean skip,
                          String reason, String cpsSlot, String cpsFigureSection) {
    }

    public record Plan(List<PlanRow> rows, String planSource, List<String> masterRecordIds, List<String> warnings) {
    }

    static final Map<String, Entry> DEFAULT = new LinkedHashMap<>();

    static {
        fig("p1_glcms_facts", "cps.key_facts");
        // Theme A5: the limits section is CPS's existing vs proposed vs aggregate view (the obligor's other live
        // exposure and the renewed proposal's facilities, from the decision of record and the facility views);
        // the proposed facilities alone stay a CPS-only section.
        fig("p1_group_credit_appetite", "cps.limits");
        fig("p1_relationship_economics", "cps.pricing");
        fig("p1_financials_at_a_glance", "cps.financials");
        fig("p2_risk_rating", "cps.rating");
        // Theme A5: projections vs actuals, from the spread history and portfolio's projected-vs-actual RAROC.
        fig("p2_cashflow_projections", "cps.projections_vs_actuals");
        DEFAULT.put("p2_banking_relationships", new Entry("NOT_IMPORTED", true, null, null,
                "not drafted for CPS: CPS holds no record of the borrower's relationships with other banks"));
        // Theme A5 / roadmap D2: account conduct is CPS's render of portfolio-service's core-banking conduct read
        // (each account's latest-period governed metrics, verbatim; "not stated" with the reason when the core-banking
        // system has delivered nothing). No model drafts it.
        fig("p2_account_conduct", "cps.account_conduct");
        // U1 lane b (renewal pack): the module's assessed-limits and prior-conditions sections are skipped at the
        // module (no model drafts either) and are NOT a CPS_FIGURES plan row: their content is CPS's CPS-only
        // sections cps.assessment / cps.prior_conditions, which the memo view lists once whatever template the
        // store holds. Mapping them CPS_FIGURES would list that content twice on a 28-section store (the plan row
        // AND the CPS-only row, since those sections replace no module section), while a store installed before
        // these two sections existed keeps its 26-section template and has no plan row for either.
        DEFAULT.put("p2_assessed_limits", new Entry("NOT_IMPORTED", true, null, null,
                "rendered by CPS as its CPS-only section 'Facility assessment of record' (cps.assessment); no model drafts this section"));
        DEFAULT.put("p2_prior_conditions", new Entry("NOT_IMPORTED", true, null, null,
                "rendered by CPS as its CPS-only section 'Prior deal's conditions, covenants and deviations' (cps.prior_conditions); no model drafts this section"));
        for (String c : List.of("p1_proposal_request", "p1_relationship_strategy", "p1_credit_summary",
                "p1_security_collateral_summary", "p1_material_exceptions", "p2_transaction_summary",
                "p2_group_strategy", "p2_esg_assessment")) {
            DEFAULT.put(c, new Entry("NARRATIVE", false, null, null, null));
        }
        DEFAULT.put("p2_ownership_management", new Entry("NARRATIVE", false, "management_quality", null, null));
        DEFAULT.put("p2_business_assessment", new Entry("NARRATIVE", false, "industry_outlook", null, null));
        DEFAULT.put("p2_financial_analysis", new Entry("NARRATIVE", false, "financial_commentary", null, null));
        DEFAULT.put("p2_credit_structure", new Entry("NARRATIVE", false, "structure_commentary", null, null));
        DEFAULT.put("p2_security_collateral", new Entry("NARRATIVE", false, "structure_commentary", null, null));
        DEFAULT.put("p2_key_risks_mitigants", new Entry("NARRATIVE", false, "risk_commentary", null, null));
        // Not imported AND skipped at the module, so no model drafts a recommendation, a sign-off block or a
        // policy verdict CPS would discard (CPS's own records are authoritative for each).
        DEFAULT.put("p1_recommendation", new Entry("NOT_IMPORTED", true, null, null,
                "the recommendation is a named human's act in CPS"));
        DEFAULT.put("p1_signoff", new Entry("NOT_IMPORTED", true, null, null,
                "CPS's routing and decision are the approval record"));
        DEFAULT.put("p2_policy_exceptions", new Entry("NOT_IMPORTED", true, null, null,
                "CPS's deviations, waivers and DoA routing are authoritative"));
        DEFAULT.put("p3_attachments", new Entry("NOT_IMPORTED", true, null, null,
                "AI CAM's index of its own case"));
    }

    private static void fig(String code, String figureSection) {
        DEFAULT.put(code, new Entry("CPS_FIGURES", true, null, figureSection, FIG_REASON));
    }

    private final UpstreamClient upstream;

    public AiCamSectionMap(UpstreamClient upstream) {
        this.upstream = upstream;
    }

    /** Effective map: the built-in default overlaid with valid AICAM_SECTION_MAP master records. */
    @SuppressWarnings("unchecked")
    public Plan plan(Map<String, Object> resolvedTemplate) {
        Map<String, Entry> map = new LinkedHashMap<>(DEFAULT);
        List<String> warnings = new ArrayList<>();
        List<String> ids = new ArrayList<>();
        try {
            for (UpstreamClient.MasterRecordDto rec : upstream.masters("AICAM_SECTION_MAP")) {
                String key = rec.recordKey();
                Object p = rec.payload();
                if (!(p instanceof Map<?, ?> pm)) {
                    warnings.add("AICAM_SECTION_MAP record " + key + " has no payload; ignored");
                    continue;
                }
                String t = String.valueOf(pm.get("treatment"));
                if (!Set.of("CPS_FIGURES", "NARRATIVE", "NOT_IMPORTED").contains(t)) {
                    warnings.add("AICAM_SECTION_MAP record " + key + " has an invalid treatment '" + t + "'; ignored");
                    continue;
                }
                Object slot = pm.get("cpsSlot");
                if (slot != null && !SLOTS.contains(String.valueOf(slot))) {
                    warnings.add("AICAM_SECTION_MAP record " + key + " names an unknown CPS slot; ignored");
                    continue;
                }
                map.put(key, new Entry(t, Boolean.TRUE.equals(pm.get("skipAtModule")) || "CPS_FIGURES".equals(t),
                        slot == null ? null : String.valueOf(slot),
                        pm.get("cpsFigureSection") == null ? null : String.valueOf(pm.get("cpsFigureSection")),
                        pm.get("reason") == null ? ("CPS_FIGURES".equals(t) ? FIG_REASON : null) : String.valueOf(pm.get("reason"))));
                ids.add(String.valueOf(rec.id()));
            }
        } catch (Exception e) {
            warnings.add("AICAM_SECTION_MAP master unreadable (" + UpstreamErrors.reason("config-service", e) + "); built-in map used");
        }
        List<PlanRow> rows = new ArrayList<>();
        Object secs = resolvedTemplate.get("sections");
        if (secs instanceof List<?> list) {
            for (Object o : list) {
                if (!(o instanceof Map<?, ?> s)) continue;
                String code = String.valueOf(s.get("section_code"));
                Map<String, Object> prompt = s.get("prompt") instanceof Map<?, ?> pm ? (Map<String, Object>) pm : Map.of();
                Map<String, Object> payload = prompt.get("payload") instanceof Map<?, ?> pl ? (Map<String, Object>) pl : Map.of();
                String name = payload.get("section_name") == null ? code : String.valueOf(payload.get("section_name"));
                String part = s.get("part") == null ? null : String.valueOf(s.get("part"));
                Integer order = s.get("order") instanceof Number n ? n.intValue() : null;
                Entry e = map.get(code);
                if (e == null) {
                    warnings.add("no CPS mapping for AI CAM section " + code + "; not imported");
                    rows.add(new PlanRow(code, name, part, order, "NOT_IMPORTED", true,
                            "no CPS mapping for this AI CAM section", null, null));
                } else {
                    rows.add(new PlanRow(code, name, part, order, e.treatment(), e.skipAtModule(), e.reason(),
                            e.cpsSlot(), e.cpsFigureSection()));
                }
            }
        }
        return new Plan(rows, ids.isEmpty() ? "BUILT_IN" : "MASTER", ids, warnings);
    }
}
