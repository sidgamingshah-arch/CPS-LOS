package com.helix.portfolio.reports;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * Theme M / H.8: the governed report-builder datasets over the owners' reads. Each is SCOPED (the reader's
 * {@link ReportScope}), names its sources, and projects the owner's row verbatim; the only derived values are pure
 * date arithmetic as of the run (an age, days to a due date) and labels the owner's own fields imply. No threshold, no
 * figure of record is computed here. A source that cannot be read is a 502 naming it ({@link ReportSourceClient}).
 *
 * <p>Money fields name their row's currency ({@link FieldSpec#money}), so the engine never adds two currencies.</p>
 */
final class ThemeMDatasets {

    static final String UNSPECIFIED = "(unknown)";
    static final String NOT_STATED = "NOT_STATED";
    static final String NOT_APPLICABLE = "NOT_APPLICABLE";

    /**
     * The compliance-rule events: an owner's audit event that records a governance rule acting on a case (an
     * exposure-norm escalation, a CAD deviation, an eligibility override, a screening disposition, a quota override,
     * a fail-closed RBAC refusal, a withheld model answer, a refused egress; and the automated decision lane's controls
     * — an override or appeal of an automated decline and its routing, the release of a held applicant notice, the kill
     * switch pulled / resumed, a QA flag and a drift alert, H.4 / H.5). Declared here as the dataset's definition,
     * read through each owner's {@code GET /api/audit/by-type?eventType=} (that type's own events and their total).
     */
    static final Map<String, List<String>> COMPLIANCE_EVENTS = complianceEvents();

    private ThemeMDatasets() {
    }

    private static Map<String, List<String>> complianceEvents() {
        Map<String, List<String>> m = new LinkedHashMap<>();
        m.put("decision", List.of("EXPOSURE_NORM_ESCALATED", "CAD_DEVIATION_RAISED", "CAD_DEVIATION_APPROVED",
                "CAD_DEVIATION_REJECTED", "RBAC_POSTURE_DENY", "AI_SAFETY_FLAGGED", "LLM_EGRESS_REFUSED",
                // H.4: a person's reversal of an automated decline, and the held applicant notice
                "AUTO_DECISION_OVERRIDE_REQUESTED", "AUTO_DECISION_OVERRIDE_ROUTED", "AUTO_DECISION_OVERRIDDEN",
                "AUTO_DECISION_APPEALED", "REFERRED_ON_APPEAL", "AUTO_DECISION_REVERSAL_ROUTE_FAILED",
                "APPLICANT_NOTICE_RELEASED",
                // H.5: the kill switch, the QA flag and the drift alert
                "AUTO_DECISION_KILL_SWITCH_PULLED", "AUTO_DECISION_RESUME_REQUESTED", "AUTO_DECISION_RESUMED",
                "AUTO_DECISION_RESUME_REJECTED", "AUTO_DECISION_QA_FLAGGED", "AUTO_DECISION_DRIFT_ALERT"));
        m.put("origination", List.of("ELIGIBILITY_OVERRIDDEN", "RBAC_POSTURE_DENY", "AI_SAFETY_FLAGGED",
                "LLM_EGRESS_REFUSED", "OCR_EGRESS_REFUSED"));
        m.put("counterparty", List.of("SCREENING_DISPOSITIONED", "EXTERNAL_DATA_QUOTA_OVERRIDE_GRANTED",
                "DATA_EGRESS_REFUSED", "RBAC_POSTURE_DENY", "AI_SAFETY_FLAGGED", "LLM_EGRESS_REFUSED"));
        return m;
    }

    static void register(Map<String, DatasetSpec> specs, ReportSourceClient src) {
        ScopeRule byDeal = new ScopeRule(List.of("applicationReference"), List.of("counterpartyRef"), List.of());

        specs.put("PIPELINE", DatasetSpec.scoped("PIPELINE", "Origination pipeline (applications by stage)",
                List.of("origination GET /api/applications"), byDeal,
                pipelineFields(),
                ctx -> {
                    List<Map<String, Object>> out = new ArrayList<>();
                    for (Map<String, Object> a : src.list("PIPELINE", "origination", "/api/applications")) {
                        out.add(pipelineRow(a));
                    }
                    return out;
                }));
        // U2a: the pipeline rolled up by org unit (PIPELINE's rows plus the org dimensions, PIPELINE's scope rule).
        specs.put(OrgRollupDatasets.PIPELINE_BY_ORG, OrgRollupDatasets.pipelineByOrg(src, byDeal));

        specs.put("TASKS_SLA", DatasetSpec.scoped("TASKS_SLA", "Tasks and SLA state (workflow work items)",
                List.of("workflow GET /api/report-sources/tasks"),
                new ScopeRule(List.of("subjectRef"), List.of(), List.of("assignee")),
                taskFields(),
                ctx -> {
                    List<Map<String, Object>> out = new ArrayList<>();
                    for (Map<String, Object> t : src.list("TASKS_SLA", "workflow", "/api/report-sources/tasks")) {
                        out.add(taskRow(t));
                    }
                    return out;
                }));
        // U2a: task TAT by org unit (TASKS_SLA's rows plus the org dimensions, TASKS_SLA's scope rule).
        specs.put(OrgRollupDatasets.TASKS_BY_ORG, OrgRollupDatasets.tasksByOrg(src,
                new ScopeRule(List.of("subjectRef"), List.of(), List.of("assignee"))));

        specs.put("USERS_SLA", DatasetSpec.scoped("USERS_SLA", "Users against SLA (open and closed tasks per person)",
                List.of("workflow GET /api/report-sources/tasks"),
                new ScopeRule(List.of(), List.of(), List.of("assignee")),
                List.of(
                        FieldSpec.dim("assignee", FieldSpec.Type.STRING),
                        FieldSpec.metric("openTasks", FieldSpec.Type.INT),
                        FieldSpec.metric("onTrack", FieldSpec.Type.INT),
                        FieldSpec.metric("aboutToBreach", FieldSpec.Type.INT),
                        FieldSpec.metric("breached", FieldSpec.Type.INT),
                        FieldSpec.metric("noSla", FieldSpec.Type.INT),
                        FieldSpec.metric("closedTasks", FieldSpec.Type.INT),
                        FieldSpec.metric("closedAfterBreach", FieldSpec.Type.INT)),
                ctx -> {
                    Map<String, int[]> by = new TreeMap<>();
                    for (Map<String, Object> t : src.list("USERS_SLA", "workflow", "/api/report-sources/tasks")) {
                        String who = t.get("assignee") == null || String.valueOf(t.get("assignee")).isBlank()
                                ? "(unassigned)" : String.valueOf(t.get("assignee"));
                        int[] c = by.computeIfAbsent(who, k -> new int[7]);
                        String status = String.valueOf(t.get("status"));
                        boolean open = "OPEN".equals(status) || "ASSIGNED".equals(status);
                        if (open) {
                            c[0]++;
                            Object st = t.get("slaState");
                            if ("ON_TRACK".equals(st)) c[1]++;
                            else if ("ABOUT_TO_BREACH".equals(st)) c[2]++;
                            else if ("BREACHED".equals(st)) c[3]++;
                            else c[4]++;
                        } else {
                            c[5]++;
                            if (Boolean.TRUE.equals(t.get("slaBreached"))) c[6]++;
                        }
                    }
                    List<Map<String, Object>> out = new ArrayList<>();
                    by.forEach((who, c) -> {
                        Map<String, Object> r = new LinkedHashMap<>();
                        r.put("assignee", who);
                        r.put("openTasks", c[0]);
                        r.put("onTrack", c[1]);
                        r.put("aboutToBreach", c[2]);
                        r.put("breached", c[3]);
                        r.put("noSla", c[4]);
                        r.put("closedTasks", c[5]);
                        r.put("closedAfterBreach", c[6]);
                        out.add(r);
                    });
                    return out;
                }));

        specs.put("COLLATERAL_VALIDITY", DatasetSpec.scoped("COLLATERAL_VALIDITY",
                "Collateral and insurance validity",
                List.of("origination GET /api/report-sources/collaterals"), byDeal,
                List.of(
                        FieldSpec.dim("collateralId", FieldSpec.Type.STRING),
                        FieldSpec.dim("applicationReference", FieldSpec.Type.STRING),
                        FieldSpec.dim("counterpartyRef", FieldSpec.Type.STRING),
                        FieldSpec.dim("counterpartyName", FieldSpec.Type.STRING),
                        FieldSpec.dim("collateralType", FieldSpec.Type.STRING),
                        FieldSpec.dim("currency", FieldSpec.Type.STRING),
                        FieldSpec.dim("perfectionStatus", FieldSpec.Type.STRING),
                        FieldSpec.dim("insuranceStatus", FieldSpec.Type.STRING),
                        FieldSpec.dim("insurerName", FieldSpec.Type.STRING),
                        FieldSpec.dim("insuranceExpiry", FieldSpec.Type.STRING),
                        FieldSpec.dimAndMetric("daysToInsuranceExpiry", FieldSpec.Type.INT),
                        FieldSpec.dimAndMetric("valuationAgeDays", FieldSpec.Type.INT),
                        FieldSpec.money("marketValue", "currency")),
                ctx -> {
                    LocalDate today = LocalDate.now(ZoneOffset.UTC);
                    List<Map<String, Object>> out = new ArrayList<>();
                    for (Map<String, Object> c : src.list("COLLATERAL_VALIDITY", "origination",
                            "/api/report-sources/collaterals")) {
                        Map<String, Object> r = new LinkedHashMap<>();
                        r.put("collateralId", text(c.get("id")));
                        r.put("applicationReference", text(c.get("applicationReference")));
                        r.put("counterpartyRef", text(c.get("counterpartyRef")));
                        r.put("counterpartyName", text(c.get("counterpartyName")));
                        r.put("collateralType", text(c.get("collateralType")));
                        r.put("currency", text(c.get("currency")));
                        r.put("perfectionStatus", text(c.get("perfectionStatus")));
                        LocalDate expiry = date(c.get("insuranceExpiry"));
                        r.put("insuranceStatus", expiry == null ? NOT_STATED : expiry.isBefore(today) ? "EXPIRED" : "VALID");
                        r.put("insurerName", text(c.get("insurerName")));
                        r.put("insuranceExpiry", expiry == null ? NOT_STATED : expiry.toString());
                        r.put("daysToInsuranceExpiry", expiry == null ? null : (int) ChronoUnit.DAYS.between(today, expiry));
                        LocalDate valued = date(c.get("valuationDate"));
                        r.put("valuationAgeDays", valued == null ? null : (int) ChronoUnit.DAYS.between(valued, today));
                        r.put("marketValue", number(c.get("marketValue")));
                        out.add(r);
                    }
                    return out;
                }));

        specs.put("MER", DatasetSpec.scoped("MER", "MER register (deferred documents, conditions, renewals)",
                List.of("decision GET /api/report-sources/mer"),
                new ScopeRule(List.of("applicationReference"), List.of(), List.of("owner")),
                List.of(
                        FieldSpec.dim("merItemId", FieldSpec.Type.STRING),
                        FieldSpec.dim("applicationReference", FieldSpec.Type.STRING),
                        FieldSpec.dim("counterpartyName", FieldSpec.Type.STRING),
                        FieldSpec.dim("itemType", FieldSpec.Type.STRING),
                        FieldSpec.dim("category", FieldSpec.Type.STRING),
                        FieldSpec.dim("criticality", FieldSpec.Type.STRING),
                        FieldSpec.dim("status", FieldSpec.Type.STRING),
                        FieldSpec.dim("owner", FieldSpec.Type.STRING),
                        FieldSpec.dim("dueMonth", FieldSpec.Type.STRING),
                        FieldSpec.dim("recurring", FieldSpec.Type.STRING),
                        FieldSpec.dimAndMetric("daysToDue", FieldSpec.Type.INT),
                        FieldSpec.metric("cycleCount", FieldSpec.Type.INT)),
                ctx -> {
                    LocalDate today = LocalDate.now(ZoneOffset.UTC);
                    List<Map<String, Object>> out = new ArrayList<>();
                    for (Map<String, Object> m : src.list("MER", "decision", "/api/report-sources/mer")) {
                        Map<String, Object> r = new LinkedHashMap<>();
                        r.put("merItemId", text(m.get("id")));
                        r.put("applicationReference", text(m.get("applicationReference")));
                        r.put("counterpartyName", text(m.get("counterpartyName")));
                        r.put("itemType", text(m.get("itemType")));
                        r.put("category", text(m.get("category")));
                        r.put("criticality", text(m.get("criticality")));
                        r.put("status", text(m.get("status")));
                        r.put("owner", text(m.get("owner")));
                        LocalDate due = date(m.get("dueDate"));
                        r.put("dueMonth", due == null ? UNSPECIFIED : due.toString().substring(0, 7));
                        r.put("recurring", yesNo(m.get("recurring")));
                        r.put("daysToDue", due == null ? null : (int) ChronoUnit.DAYS.between(today, due));
                        r.put("cycleCount", integer(m.get("cycleCount")));
                        out.add(r);
                    }
                    return out;
                }));

        specs.put("DECISIONS", DatasetSpec.scoped("DECISIONS", "Credit decisions (routing and outcome)",
                List.of("decision GET /api/report-sources/decisions"),
                new ScopeRule(List.of("applicationReference"), List.of(), List.of("routedBy", "decidedBy")),
                decisionFields(),
                ctx -> {
                    List<Map<String, Object>> out = new ArrayList<>();
                    for (Map<String, Object> d : src.list("DECISIONS", "decision", "/api/report-sources/decisions")) {
                        out.add(decisionRow(d));
                    }
                    return out;
                }));
        // U2a: the decisions rolled up by org unit (DECISIONS' rows plus the org dimensions, DECISIONS' scope rule).
        specs.put(OrgRollupDatasets.DECISIONS_BY_ORG, OrgRollupDatasets.decisionsByOrg(src,
                new ScopeRule(List.of("applicationReference"), List.of(), List.of("routedBy", "decidedBy"))));

        specs.put("COMPLIANCE_RULE_EVENTS", DatasetSpec.scoped("COMPLIANCE_RULE_EVENTS",
                "Compliance-rule events (norm escalations, deviations, overrides, refusals)",
                COMPLIANCE_EVENTS.entrySet().stream().map(e -> e.getKey() + " GET /api/audit/by-type?eventType="
                        + String.join("|", e.getValue())).toList(),
                new ScopeRule(List.of("applicationReference"), List.of("counterpartyRef"), List.of("actor")),
                List.of(
                        FieldSpec.dim("service", FieldSpec.Type.STRING),
                        FieldSpec.dim("eventType", FieldSpec.Type.STRING),
                        FieldSpec.dim("subjectType", FieldSpec.Type.STRING),
                        FieldSpec.dim("subjectId", FieldSpec.Type.STRING),
                        FieldSpec.dim("applicationReference", FieldSpec.Type.STRING),
                        FieldSpec.dim("counterpartyRef", FieldSpec.Type.STRING),
                        FieldSpec.dim("actorType", FieldSpec.Type.STRING),
                        FieldSpec.dim("actor", FieldSpec.Type.STRING),
                        FieldSpec.dim("day", FieldSpec.Type.STRING),
                        FieldSpec.dim("month", FieldSpec.Type.STRING)),
                ctx -> {
                    List<Map<String, Object>> out = new ArrayList<>();
                    for (Map.Entry<String, List<String>> e : COMPLIANCE_EVENTS.entrySet()) {
                        for (String type : e.getValue()) {
                            Map<String, Object> page = src.object("COMPLIANCE_RULE_EVENTS", e.getKey(),
                                    "/api/audit/by-type?eventType={t}", type);
                            List<Map<String, Object>> events = page.get("events") instanceof List<?> l
                                    ? (List<Map<String, Object>>) l : List.of();
                            long total = page.get("total") instanceof Number n ? n.longValue() : -1;
                            if (total < 0) {
                                ctx.warn(e.getKey() + "-service did not state how many " + type
                                        + " events it holds; the count here may be partial.");
                            } else if (total > events.size()) {
                                ctx.warn(e.getKey() + "-service holds " + total + " " + type + " events; only the latest "
                                        + events.size() + " are counted here.");
                            }
                            for (Map<String, Object> ev : events) {
                                if (!type.equals(ev.get("eventType"))) continue;   // the owner's filter, re-checked
                                Map<String, Object> r = new LinkedHashMap<>();
                                r.put("service", text(ev.get("service")));
                                r.put("eventType", type);
                                String st = ev.get("subjectType") == null ? "" : String.valueOf(ev.get("subjectType"));
                                r.put("subjectType", text(ev.get("subjectType")));
                                r.put("subjectId", text(ev.get("subjectId")));
                                r.put("applicationReference", "Application".equalsIgnoreCase(st)
                                        ? text(ev.get("subjectId")) : UNSPECIFIED);
                                r.put("counterpartyRef", "Counterparty".equalsIgnoreCase(st)
                                        ? text(ev.get("subjectId")) : UNSPECIFIED);
                                r.put("actorType", text(ev.get("actorType")));
                                r.put("actor", text(ev.get("actor")));
                                String at = ev.get("occurredAt") == null ? null : String.valueOf(ev.get("occurredAt"));
                                r.put("day", at == null || at.length() < 10 ? UNSPECIFIED : at.substring(0, 10));
                                r.put("month", month(at));
                                out.add(r);
                            }
                        }
                    }
                    return out;
                }));

        specs.put("AUTO_DECISIONS", DatasetSpec.scoped("AUTO_DECISIONS",
                "Automated decisions (scheme, outcome, rule, reason codes, pins, overrides, appeals)",
                List.of("decision GET /api/report-sources/auto-decisions"),
                new ScopeRule(List.of("applicationReference"), List.of(), List.of()),
                List.of(
                        FieldSpec.dim("kind", FieldSpec.Type.STRING),
                        FieldSpec.dim("applicationReference", FieldSpec.Type.STRING),
                        FieldSpec.dim("scheme", FieldSpec.Type.STRING),
                        FieldSpec.dim("mode", FieldSpec.Type.STRING),
                        FieldSpec.dim("outcome", FieldSpec.Type.STRING),
                        FieldSpec.dim("rule", FieldSpec.Type.STRING),
                        FieldSpec.dim("reasonCodes", FieldSpec.Type.STRING),
                        FieldSpec.dim("referReasons", FieldSpec.Type.STRING),
                        FieldSpec.dim("policyPack", FieldSpec.Type.STRING),
                        FieldSpec.dim("pins", FieldSpec.Type.STRING),
                        FieldSpec.dim("pinsNotStated", FieldSpec.Type.STRING),
                        FieldSpec.dim("decisionRecorded", FieldSpec.Type.STRING),
                        FieldSpec.dim("decisionId", FieldSpec.Type.STRING),
                        // H.4, per row by its automated decision: NOT_APPLICABLE when the row recorded none (a
                        // REFER, a SHADOW), "none", or the statuses of the reversals recorded, oldest first.
                        FieldSpec.dim("overrides", FieldSpec.Type.STRING),
                        FieldSpec.dim("appeals", FieldSpec.Type.STRING),
                        FieldSpec.metric("overrideCount", FieldSpec.Type.INT),
                        FieldSpec.metric("appealCount", FieldSpec.Type.INT),
                        FieldSpec.dim("overrideRoutedDecisionId", FieldSpec.Type.STRING),
                        FieldSpec.dim("appealRoutedDecisionId", FieldSpec.Type.STRING),
                        FieldSpec.dim("overrideRequestedDay", FieldSpec.Type.STRING),
                        FieldSpec.dim("appealRequestedDay", FieldSpec.Type.STRING),
                        FieldSpec.dim("month", FieldSpec.Type.STRING)),
                ctx -> {
                    Map<String, Object> body = src.object("AUTO_DECISIONS", "decision", "/api/report-sources/auto-decisions");
                    List<Map<String, Object>> out = new ArrayList<>();
                    Object rows = body.get("rows");
                    if (rows instanceof List<?> list) {
                        for (Object o : list) {
                            if (!(o instanceof Map<?, ?> a)) continue;
                            Map<String, Object> r = new LinkedHashMap<>();
                            r.put("kind", text(a.get("kind")));
                            r.put("applicationReference", text(a.get("applicationReference")));
                            r.put("scheme", text(a.get("schemeCode")));
                            r.put("mode", text(a.get("mode")));
                            r.put("outcome", text(a.get("outcome")));
                            r.put("rule", text(a.get("ruleId")));
                            r.put("reasonCodes", joined(a.get("reasonCodes")));
                            r.put("referReasons", joined(a.get("referReasons")));
                            r.put("policyPack", a.get("packCode") == null ? NOT_STATED
                                    : a.get("packCode") + "@" + a.get("packVersion"));
                            List<String> pinned = new ArrayList<>();
                            List<String> notStated = new ArrayList<>();
                            if (a.get("pins") instanceof Map<?, ?> pins) {
                                for (Map.Entry<?, ?> p : new TreeMap<>(pins).entrySet()) {
                                    if (p.getValue() instanceof Map<?, ?> pv && NOT_STATED.equals(pv.get("status"))) {
                                        notStated.add(String.valueOf(p.getKey()));
                                    } else {
                                        pinned.add(String.valueOf(p.getKey()));
                                    }
                                }
                            }
                            r.put("pins", pinned.isEmpty() ? NOT_STATED : String.join(", ", pinned));
                            r.put("pinsNotStated", notStated.isEmpty() ? "none" : String.join(", ", notStated));
                            r.put("decisionRecorded", a.get("decisionId") == null ? "NO" : "YES");
                            r.put("decisionId", a.get("decisionId") == null ? "none" : text(a.get("decisionId")));
                            boolean reversible = Boolean.TRUE.equals(a.get("reversible"));
                            reversals(r, "override", reversible, a.get("overrides"));
                            reversals(r, "appeal", reversible, a.get("appeals"));
                            r.put("month", month(a.get("createdAt")));
                            out.add(r);
                        }
                    }
                    return out;
                }));
    }

    // ------------------------------------------------------------------ the base rows (one row code, shared)

    static List<FieldSpec> pipelineFields() {
        return List.of(
                FieldSpec.dim("applicationReference", FieldSpec.Type.STRING),
                FieldSpec.dim("counterpartyRef", FieldSpec.Type.STRING),
                FieldSpec.dim("counterpartyName", FieldSpec.Type.STRING),
                FieldSpec.dim("jurisdiction", FieldSpec.Type.STRING),
                FieldSpec.dim("segment", FieldSpec.Type.STRING),
                FieldSpec.dim("sector", FieldSpec.Type.STRING),
                FieldSpec.dim("facilityType", FieldSpec.Type.STRING),
                FieldSpec.dim("scheme", FieldSpec.Type.STRING),
                FieldSpec.dim("sourceChannel", FieldSpec.Type.STRING),
                FieldSpec.dim("status", FieldSpec.Type.STRING),
                FieldSpec.dim("currency", FieldSpec.Type.STRING),
                FieldSpec.dim("secured", FieldSpec.Type.STRING),
                FieldSpec.dim("spreadConfirmed", FieldSpec.Type.STRING),
                FieldSpec.dim("createdMonth", FieldSpec.Type.STRING),
                FieldSpec.dimAndMetric("tenorMonths", FieldSpec.Type.INT),
                FieldSpec.metric("ageDays", FieldSpec.Type.INT),
                FieldSpec.money("requestedAmount", "currency"));
    }

    static Map<String, Object> pipelineRow(Map<String, Object> a) {
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("applicationReference", text(a.get("reference")));
        r.put("counterpartyRef", text(a.get("counterpartyRef")));
        r.put("counterpartyName", text(a.get("counterpartyName")));
        r.put("jurisdiction", text(a.get("jurisdiction")));
        r.put("segment", text(a.get("segment")));
        r.put("sector", text(a.get("sector")));
        r.put("facilityType", text(a.get("facilityType")));
        r.put("scheme", text(a.get("scheme")));
        // Theme I: the channel the application came through (null on a legacy row: Not stated).
        r.put("sourceChannel", a.get("sourceChannel") == null || String.valueOf(a.get("sourceChannel")).isBlank()
                ? "Not stated" : text(a.get("sourceChannel")));
        r.put("status", text(a.get("status")));
        r.put("currency", text(a.get("currency")));
        r.put("secured", yesNo(a.get("secured")));
        r.put("spreadConfirmed", yesNo(a.get("spreadConfirmed")));
        r.put("createdMonth", month(a.get("createdAt")));
        r.put("tenorMonths", integer(a.get("tenorMonths")));
        r.put("ageDays", daysSince(a.get("createdAt")));
        r.put("requestedAmount", number(a.get("requestedAmount")));
        return r;
    }

    static List<FieldSpec> decisionFields() {
        return List.of(
                FieldSpec.dim("applicationReference", FieldSpec.Type.STRING),
                FieldSpec.dim("counterpartyName", FieldSpec.Type.STRING),
                FieldSpec.dim("segment", FieldSpec.Type.STRING),
                FieldSpec.dim("finalGrade", FieldSpec.Type.STRING),
                FieldSpec.dim("requiredAuthority", FieldSpec.Type.STRING),
                FieldSpec.dim("committeeMode", FieldSpec.Type.STRING),
                FieldSpec.dim("status", FieldSpec.Type.STRING),
                FieldSpec.dim("outcome", FieldSpec.Type.STRING),
                FieldSpec.dim("decisionMode", FieldSpec.Type.STRING),
                FieldSpec.dim("reasonCodes", FieldSpec.Type.STRING),
                FieldSpec.dim("doaPack", FieldSpec.Type.STRING),
                FieldSpec.dim("routedBy", FieldSpec.Type.STRING),
                FieldSpec.dim("decidedBy", FieldSpec.Type.STRING),
                FieldSpec.dim("decidedMonth", FieldSpec.Type.STRING),
                FieldSpec.dim("currency", FieldSpec.Type.STRING),
                FieldSpec.money("amount", "currency"),
                // H.4: an override / appeal is a NEW row naming the automated decline it supersedes; the
                // superseded decline is flagged (no longer binding), so a count can leave it out.
                FieldSpec.dim("decisionId", FieldSpec.Type.STRING),
                FieldSpec.dim("supersedesDecisionId", FieldSpec.Type.STRING),
                FieldSpec.dim("autoReversalId", FieldSpec.Type.STRING),
                FieldSpec.dim("superseded", FieldSpec.Type.STRING));
    }

    static Map<String, Object> decisionRow(Map<String, Object> d) {
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("applicationReference", text(d.get("applicationReference")));
        r.put("counterpartyName", text(d.get("counterpartyName")));
        r.put("segment", text(d.get("segment")));
        r.put("finalGrade", text(d.get("finalGrade")));
        r.put("requiredAuthority", text(d.get("requiredAuthority")));
        r.put("committeeMode", yesNo(d.get("committeeMode")));
        r.put("status", text(d.get("status")));
        r.put("outcome", text(d.get("outcome")));
        // A pre-mode row states no decisionMode; it reads LEGACY_SINGLE_SIGNATORY, as on every screen.
        r.put("decisionMode", d.get("decisionMode") == null ? "LEGACY_SINGLE_SIGNATORY"
                : text(d.get("decisionMode")));
        r.put("reasonCodes", joined(d.get("reasonCodes")));
        r.put("doaPack", d.get("doaPackCode") == null ? NOT_STATED
                : d.get("doaPackCode") + "@" + d.get("doaPackVersion"));
        r.put("routedBy", text(d.get("routedBy")));
        r.put("decidedBy", text(d.get("decidedBy")));
        r.put("decidedMonth", month(d.get("decidedAt")));
        r.put("currency", text(d.get("currency")));
        r.put("amount", number(d.get("amount")));
        r.put("decisionId", text(d.get("id")));
        r.put("supersedesDecisionId", d.get("supersedesDecisionId") == null ? "none"
                : text(d.get("supersedesDecisionId")));
        r.put("autoReversalId", d.get("autoReversalId") == null ? "none" : text(d.get("autoReversalId")));
        r.put("superseded", yesNo(d.get("superseded")));
        return r;
    }

    static List<FieldSpec> taskFields() {
        return List.of(
                FieldSpec.dim("taskRef", FieldSpec.Type.STRING),
                FieldSpec.dim("subjectType", FieldSpec.Type.STRING),
                FieldSpec.dim("subjectRef", FieldSpec.Type.STRING),
                FieldSpec.dim("taskType", FieldSpec.Type.STRING),
                FieldSpec.dim("queueKey", FieldSpec.Type.STRING),
                FieldSpec.dim("assignee", FieldSpec.Type.STRING),
                FieldSpec.dim("status", FieldSpec.Type.STRING),
                FieldSpec.dim("slaState", FieldSpec.Type.STRING),
                FieldSpec.dim("slaBreached", FieldSpec.Type.STRING),
                FieldSpec.dim("createdDay", FieldSpec.Type.STRING),
                FieldSpec.dimAndMetric("priority", FieldSpec.Type.INT),
                FieldSpec.metric("slaHours", FieldSpec.Type.INT),
                FieldSpec.metric("ageHours", FieldSpec.Type.INT));
    }

    static Map<String, Object> taskRow(Map<String, Object> t) {
        Map<String, Object> r = new LinkedHashMap<>();
        r.put("taskRef", text(t.get("taskRef")));
        r.put("subjectType", text(t.get("subjectType")));
        r.put("subjectRef", text(t.get("subjectRef")));
        r.put("taskType", text(t.get("taskType")));
        r.put("queueKey", text(t.get("queueKey")));
        r.put("assignee", t.get("assignee") == null ? "(unassigned)" : text(t.get("assignee")));
        r.put("status", text(t.get("status")));
        // A closed task, or one with no SLA, has no slaState: stated as such, never as ON_TRACK.
        r.put("slaState", t.get("slaState") == null ? "NO_SLA_OR_CLOSED" : text(t.get("slaState")));
        r.put("slaBreached", yesNo(t.get("slaBreached")));
        String created = t.get("createdAt") == null ? null : String.valueOf(t.get("createdAt"));
        r.put("createdDay", created == null || created.length() < 10 ? UNSPECIFIED : created.substring(0, 10));
        r.put("priority", integer(t.get("priority")));
        r.put("slaHours", integer(t.get("slaHours")));
        Instant at = instant(created);
        r.put("ageHours", at == null ? null : (int) ChronoUnit.HOURS.between(at, Instant.now()));
        return r;
    }

    /**
     * H.4: one kind of reversal of the row's automated decision, quoted from the owner's rows. {@code <kind>s} is
     * NOT_APPLICABLE (the row recorded no automated decision), "none", or the statuses oldest first; the count is every
     * reversal recorded except ROUTE_FAILED (its route was refused, so the decline stands), null when not applicable;
     * the routed decision and request day are the latest counted reversal's.
     */
    private static void reversals(Map<String, Object> r, String kind, boolean reversible, Object rows) {
        String plural = kind + "s";
        if (!reversible) {
            r.put(plural, NOT_APPLICABLE);
            r.put(kind + "Count", null);
            r.put(kind + "RoutedDecisionId", NOT_APPLICABLE);
            r.put(kind + "RequestedDay", NOT_APPLICABLE);
            return;
        }
        List<String> statuses = new ArrayList<>();
        int counted = 0;
        Map<?, ?> latest = null;
        if (rows instanceof List<?> l) {
            for (Object o : l) {
                if (!(o instanceof Map<?, ?> m)) continue;
                String st = text(m.get("status"));
                statuses.add(st);
                if (!"ROUTE_FAILED".equals(st)) {
                    counted++;
                    latest = m;
                }
            }
        }
        r.put(plural, statuses.isEmpty() ? "none" : String.join(", ", statuses));
        r.put(kind + "Count", counted);
        r.put(kind + "RoutedDecisionId", latest == null || latest.get("routedDecisionId") == null ? "none"
                : text(latest.get("routedDecisionId")));
        String at = latest == null || latest.get("requestedAt") == null ? null : String.valueOf(latest.get("requestedAt"));
        r.put(kind + "RequestedDay", at == null || at.length() < 10 ? "none" : at.substring(0, 10));
    }

    static String text(Object v) {
        if (v == null) return UNSPECIFIED;
        String s = String.valueOf(v);
        return s.isBlank() ? UNSPECIFIED : s;
    }

    private static String yesNo(Object v) {
        if (v instanceof Boolean b) return b ? "YES" : "NO";
        if (v == null) return UNSPECIFIED;
        return "true".equalsIgnoreCase(String.valueOf(v)) ? "YES" : "NO";
    }

    private static String joined(Object v) {
        if (v instanceof List<?> l) {
            if (l.isEmpty()) return "none";
            List<String> s = new ArrayList<>();
            for (Object o : l) s.add(String.valueOf(o));
            return String.join(", ", s);
        }
        return v == null ? "none" : String.valueOf(v);
    }

    private static String month(Object v) {
        String s = v == null ? null : String.valueOf(v);
        return s == null || s.length() < 7 ? UNSPECIFIED : s.substring(0, 7);
    }

    static Double number(Object v) {
        if (v instanceof Number n) return n.doubleValue();
        if (v == null) return null;
        try {
            return Double.valueOf(String.valueOf(v));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static Integer integer(Object v) {
        Double d = number(v);
        return d == null ? null : (int) Math.round(d);
    }

    private static LocalDate date(Object v) {
        if (v == null) return null;
        try {
            String s = String.valueOf(v);
            return LocalDate.parse(s.length() >= 10 ? s.substring(0, 10) : s);
        } catch (RuntimeException e) {
            return null;
        }
    }

    private static Instant instant(String s) {
        if (s == null) return null;
        try {
            return Instant.parse(s);
        } catch (RuntimeException e) {
            return null;
        }
    }

    private static Integer daysSince(Object v) {
        Instant at = instant(v == null ? null : String.valueOf(v));
        return at == null ? null : (int) ChronoUnit.DAYS.between(at, Instant.now());
    }
}
