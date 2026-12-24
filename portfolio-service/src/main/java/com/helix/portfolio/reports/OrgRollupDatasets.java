package com.helix.portfolio.reports;

import com.helix.common.org.OrgPlacement;
import com.helix.common.org.OrgStructurePolicy;
import com.helix.common.org.OrgUnits;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Week U2, lane a: the report-builder rollups by org unit. Each is a NEW dataset beside its base (PIPELINE, DECISIONS,
 * TASKS_SLA): its rows are the base dataset's rows, built by the base's own row code, plus the org dimensions below, and
 * it reads with the base's own scope rule — there is no "own unit" scope. The base datasets gain no field, no source and
 * no new outage.
 *
 * <h2>The org dimensions</h2>
 * <ul>
 *   <li>{@code branchCode}: the application's branch, for a PLACED deal ({@value ThemeMDatasets#NOT_STATED} when the
 *       deal is not placed: no branch, or a code that names no ACTIVE branch reachable from the root);</li>
 *   <li>{@code orgPlacement}: {@code PLACED}, or {@code NOT_STATED:<reason>} (helix-common {@link OrgPlacement});</li>
 *   <li>{@code orgPath}: the chain's codes from the root down, joined with {@code " / "};</li>
 *   <li>{@code orgUnitAtLevel1} … {@code orgUnitAtLevel9}: the unit of the chain at {@code ORG_STRUCTURE} level i (level 0
 *       is always the root); a level the chain does not reach reads {@value ThemeMDatasets#NOT_APPLICABLE}.</li>
 * </ul>
 * Every org dimension of an unplaced deal reads {@value ThemeMDatasets#NOT_STATED}, its {@code branchCode} included (the
 * reason is in {@code orgPlacement}). A task whose {@code subjectRef} names no application of record reads
 * {@value ThemeMDatasets#NOT_APPLICABLE} throughout. The org masters and the application list are read strictly: either
 * unreadable is a 502 naming the read, never zero rows. Money stays {@link FieldSpec#money}, so a total over two
 * currencies is null (MIXED) as in the base dataset.
 */
final class OrgRollupDatasets {

    static final String PIPELINE_BY_ORG = "PIPELINE_BY_ORG";
    static final String DECISIONS_BY_ORG = "DECISIONS_BY_ORG";
    static final String TASKS_BY_ORG = "TASKS_BY_ORG";

    /** The org-unit level dimensions: levels 1 .. MAX_LEVELS-1 (level 0 is the root). */
    static final int LEVEL_DIMENSIONS = OrgStructurePolicy.MAX_LEVELS - 1;

    static final List<String> ORG_SOURCES = List.of(
            "config GET /api/masters/" + OrgStructurePolicy.STRUCTURE_TYPE,
            "config GET /api/masters/" + OrgStructurePolicy.UNIT_TYPE);
    private static final String APPLICATIONS = "origination GET /api/applications";

    private OrgRollupDatasets() {
    }

    static DatasetSpec pipelineByOrg(ReportSourceClient src, ScopeRule scope) {
        return DatasetSpec.scoped(PIPELINE_BY_ORG, "Origination pipeline by org unit (applications by branch, region,"
                        + " zone)", sources(APPLICATIONS), scope, withOrg(ThemeMDatasets.pipelineFields()),
                ctx -> {
                    List<Map<String, Object>> apps = src.list(PIPELINE_BY_ORG, "origination", "/api/applications");
                    OrgUnits.Snapshot org = src.orgSnapshot(PIPELINE_BY_ORG);
                    List<Map<String, Object>> out = new ArrayList<>();
                    for (Map<String, Object> a : apps) {
                        Map<String, Object> r = ThemeMDatasets.pipelineRow(a);
                        putOrg(r, branchOf(a), org);
                        out.add(r);
                    }
                    return out;
                });
    }

    static DatasetSpec decisionsByOrg(ReportSourceClient src, ScopeRule scope) {
        return DatasetSpec.scoped(DECISIONS_BY_ORG, "Credit decisions by org unit (routing and outcome by branch,"
                        + " region, zone)", sources("decision GET /api/report-sources/decisions", APPLICATIONS), scope,
                withOrg(ThemeMDatasets.decisionFields()),
                ctx -> {
                    List<Map<String, Object>> decisions = src.list(DECISIONS_BY_ORG, "decision",
                            "/api/report-sources/decisions");
                    Map<String, Map<String, Object>> apps = byReference(
                            src.list(DECISIONS_BY_ORG, "origination", "/api/applications"));
                    OrgUnits.Snapshot org = src.orgSnapshot(DECISIONS_BY_ORG);
                    List<Map<String, Object>> out = new ArrayList<>();
                    for (Map<String, Object> d : decisions) {
                        Map<String, Object> r = ThemeMDatasets.decisionRow(d);
                        Map<String, Object> app = apps.get(String.valueOf(d.get("applicationReference")));
                        if (app == null) notStated(r, "NO_APPLICATION");
                        else putOrg(r, branchOf(app), org);
                        out.add(r);
                    }
                    return out;
                });
    }

    static DatasetSpec tasksByOrg(ReportSourceClient src, ScopeRule scope) {
        return DatasetSpec.scoped(TASKS_BY_ORG, "Task turnaround by org unit (work items of an application, by branch,"
                        + " region, zone)", sources("workflow GET /api/report-sources/tasks", APPLICATIONS), scope,
                withOrg(ThemeMDatasets.taskFields()),
                ctx -> {
                    List<Map<String, Object>> tasks = src.list(TASKS_BY_ORG, "workflow", "/api/report-sources/tasks");
                    Map<String, Map<String, Object>> apps = byReference(
                            src.list(TASKS_BY_ORG, "origination", "/api/applications"));
                    OrgUnits.Snapshot org = src.orgSnapshot(TASKS_BY_ORG);
                    List<Map<String, Object>> out = new ArrayList<>();
                    for (Map<String, Object> t : tasks) {
                        Map<String, Object> r = ThemeMDatasets.taskRow(t);
                        Map<String, Object> app = t.get("subjectRef") == null ? null
                                : apps.get(String.valueOf(t.get("subjectRef")));
                        if (app == null) notApplicable(r);
                        else putOrg(r, branchOf(app), org);
                        out.add(r);
                    }
                    return out;
                });
    }

    // ------------------------------------------------------------------ dimensions

    private static List<String> sources(String... base) {
        List<String> out = new ArrayList<>(List.of(base));
        out.addAll(ORG_SOURCES);
        return out;
    }

    private static List<FieldSpec> withOrg(List<FieldSpec> base) {
        List<FieldSpec> out = new ArrayList<>(base);
        out.add(FieldSpec.dim("branchCode", FieldSpec.Type.STRING));
        out.add(FieldSpec.dim("orgPlacement", FieldSpec.Type.STRING));
        out.add(FieldSpec.dim("orgPath", FieldSpec.Type.STRING));
        for (int i = 1; i <= LEVEL_DIMENSIONS; i++) out.add(FieldSpec.dim(levelKey(i), FieldSpec.Type.STRING));
        return out;
    }

    static String levelKey(int i) {
        return "orgUnitAtLevel" + i;
    }

    private static Map<String, Map<String, Object>> byReference(List<Map<String, Object>> apps) {
        Map<String, Map<String, Object>> out = new HashMap<>();
        for (Map<String, Object> a : apps) {
            if (a.get("reference") != null) out.put(String.valueOf(a.get("reference")), a);
        }
        return out;
    }

    private static String branchOf(Map<String, Object> app) {
        Object b = app.get("branchCode");
        return b == null || String.valueOf(b).isBlank() ? null : String.valueOf(b);
    }

    /** The org dimensions of a row whose application states {@code branchCode}. */
    static void putOrg(Map<String, Object> r, String branchCode, OrgUnits.Snapshot org) {
        OrgPlacement p = OrgPlacement.placementOf(branchCode, org);
        if (!p.placed()) {
            notStated(r, p.reason());   // every org dimension, branchCode included (a-rollup-1)
            return;
        }
        r.put("branchCode", p.branchCode());
        r.put("orgPlacement", OrgPlacement.PLACED);
        List<String> down = new ArrayList<>();
        Map<String, String> byLevel = new LinkedHashMap<>();
        for (OrgPlacement.Unit u : p.chain()) {
            down.add(0, u.code());
            byLevel.put(u.level(), u.code());
        }
        r.put("orgPath", String.join(" / ", down));
        List<OrgStructurePolicy.Level> levels = org.levels();
        for (int i = 1; i <= LEVEL_DIMENSIONS; i++) {
            String code = i < levels.size() ? byLevel.get(levels.get(i).code()) : null;
            r.put(levelKey(i), code == null ? ThemeMDatasets.NOT_APPLICABLE : code);
        }
    }

    private static void notStated(Map<String, Object> r, String reason) {
        r.put("branchCode", ThemeMDatasets.NOT_STATED);
        r.put("orgPlacement", ThemeMDatasets.NOT_STATED + ":" + reason);
        r.put("orgPath", ThemeMDatasets.NOT_STATED);
        for (int i = 1; i <= LEVEL_DIMENSIONS; i++) r.put(levelKey(i), ThemeMDatasets.NOT_STATED);
    }

    private static void notApplicable(Map<String, Object> r) {
        r.put("branchCode", ThemeMDatasets.NOT_APPLICABLE);
        r.put("orgPlacement", ThemeMDatasets.NOT_APPLICABLE);
        r.put("orgPath", ThemeMDatasets.NOT_APPLICABLE);
        for (int i = 1; i <= LEVEL_DIMENSIONS; i++) r.put(levelKey(i), ThemeMDatasets.NOT_APPLICABLE);
    }
}
