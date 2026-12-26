package com.helix.portfolio.dashboard;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.report.DashboardDefinitionPolicy;
import com.helix.common.web.ApiException;
import com.helix.portfolio.reports.DatasetRegistry;
import com.helix.portfolio.reports.DatasetSpec;
import com.helix.portfolio.reports.ReadContext;
import com.helix.portfolio.reports.ReportDefinition;
import com.helix.portfolio.reports.ReportEngine;
import com.helix.portfolio.reports.ReportResult;
import com.helix.portfolio.reports.ReportScope;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Week U5 (lane e): runs ONE widget as its READER — never as the dashboard's author or approver. In this order: the
 * reader's scope is resolved BEFORE anything is read (a refused reader reads nothing; an own-book scope whose owners
 * cannot be read makes the widget NOT_STATED); a widget over an unscoped (legacy) dataset is answered only to a
 * bank-wide reader, as the dataset-rows read rules; then the engine runs the widget's definition as the reader, in the
 * reader's context. An owner outage or the row cap is that widget's NOT_STATED with the engine's own message, never
 * zero rows. Also the person-only gate every dashboard endpoint runs first.
 */
@Component
public class DashboardViewer {

    private final ReportEngine engine;
    private final DatasetRegistry datasets;
    private final ObjectProvider<ActorDirectory> directory;

    public DashboardViewer(ReportEngine engine, DatasetRegistry datasets, ObjectProvider<ActorDirectory> directory) {
        this.engine = engine;
        this.datasets = datasets;
        this.directory = directory;
    }

    /**
     * The gate of every dashboard endpoint: a named actor (400), a role directory (403), a PERSON by principal kind —
     * checked BEFORE the action, so a declared SERVICE principal is refused for its kind whatever it holds; an
     * unreadable kind (a fail-open outage) is refused too — then the action (with its step-up).
     */
    public String requirePerson(String actor, ProtectedAction action, String what) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required to " + what);
        }
        String a = actor.strip();
        ActorDirectory d = directory.getIfAvailable();
        if (d == null) {
            throw ApiException.forbiddenAutonomy("Dashboards are refused: portfolio-service has no role directory");
        }
        PrincipalKind kind = d.principalKind(a);        // fail-closed outage: 403 here
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("Only a named person may " + what + "; '" + a + "' is "
                    + (kind == null ? "an identity the directory could not resolve" : "a " + kind + " principal")
                    + ". A service reads a dataset's rows, never a dashboard.");
        }
        d.require(a, action);
        return a;
    }

    /** The reader's scope, resolved fail-closed (403 and 502 propagate). */
    public ReportScope scopeOf(String reader) {
        return engine.context(reader).scope();
    }

    /** The widget's report definition, exactly as the engine runs it. */
    @SuppressWarnings("unchecked")
    public static ReportDefinition definitionOf(String dashboardTitle, Map<String, Object> w) {
        List<String> dims = w.get("dimensions") instanceof List<?> l ? List.copyOf((List<String>) l) : List.of();
        List<ReportDefinition.Measure> measures = new ArrayList<>();
        for (Object o : w.get("measures") instanceof List<?> l ? l : List.of()) {
            Map<String, Object> m = (Map<String, Object>) o;
            measures.add(new ReportDefinition.Measure(String.valueOf(m.get("field")), String.valueOf(m.get("agg")),
                    String.valueOf(m.get("as"))));
        }
        List<ReportDefinition.Filter> filters = new ArrayList<>();
        for (Object o : w.get("filters") instanceof List<?> l ? l : List.of()) {
            Map<String, Object> f = (Map<String, Object>) o;
            filters.add(new ReportDefinition.Filter(String.valueOf(f.get("field")), String.valueOf(f.get("op")),
                    f.get("value")));
        }
        List<ReportDefinition.SortClause> sort = new ArrayList<>();
        for (Object o : w.get("sort") instanceof List<?> l ? l : List.of()) {
            Map<String, Object> s = (Map<String, Object>) o;
            sort.add(new ReportDefinition.SortClause(String.valueOf(s.get("by")), String.valueOf(s.get("dir"))));
        }
        String title = (dashboardTitle == null ? "Dashboard" : dashboardTitle) + " · " + w.get("title");
        return new ReportDefinition(title, String.valueOf(w.get("dataset")), dims, measures, filters, sort,
                DashboardDefinitionPolicy.effectiveLimit(w));
    }

    /** Runs one checked widget as {@code reader}; the answer's {@code state} is STATED or NOT_STATED. */
    public Map<String, Object> run(String reader, String dashboardKey, Integer dashboardVersion, String dashboardTitle,
                                   Map<String, Object> w) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("dashboardKey", dashboardKey);
        out.put("dashboardVersion", dashboardVersion);
        out.put("widgetId", w.get("id"));
        out.put("kind", w.get("kind"));
        out.put("readAs", reader);
        ReportDefinition def = definitionOf(dashboardTitle, w);
        out.put("definition", def);

        // 1. The reader's scope, BEFORE any read.
        ReadContext ctx = engine.context(reader);
        ReportScope scope;
        try {
            scope = ctx.scope();
        } catch (ApiException e) {
            if (e.getStatus() != HttpStatus.BAD_GATEWAY) throw e;           // a refused reader: 403 / 400 propagate
            return notStated(out, null, e.getMessage());
        }
        out.put("scope", scope.kind());
        putScopeUnit(out, scope);

        // 2. An unscoped (legacy) dataset cannot be narrowed: a bank-wide reader only. Nothing is read otherwise.
        DatasetSpec ds = datasets.require(def.dataset());
        if (ds.scope() == null && !scope.bankwide()) {
            return notStated(out, scope.kind(), ds.key() + " is read bank-wide only ("
                    + ProtectedAction.REPORT_DATASET_BANKWIDE.key() + "); your scope is " + scope.kind());
        }

        // 3. The engine, as the reader, in the reader's context.
        ReportResult result;
        try {
            result = engine.run(def, reader, ctx);
        } catch (ApiException e) {
            boolean rowCap = e.getStatus() == HttpStatus.BAD_REQUEST && e.getMessage() != null
                    && e.getMessage().startsWith("Dataset has ");
            if (e.getStatus() != HttpStatus.BAD_GATEWAY && !rowCap) throw e;
            return notStated(out, scope.kind(), e.getMessage());
        }
        out.put("state", "STATED");
        out.put("result", result);
        return out;
    }

    /**
     * Batch 3: an OWN_UNIT answer also names the unit it was narrowed to, as the dataset-rows read does
     * ({@code scopeUnit}, the unit's code, and {@code scopeUnitName} when the unit states a name). Additive: an answer
     * in any other scope carries neither key, so its shape is unchanged.
     */
    public static void putScopeUnit(Map<String, Object> out, ReportScope scope) {
        if (scope == null || !scope.ownUnit()) return;
        out.put("scopeUnit", scope.unitCode());
        Object name = scope.unit() == null ? null : scope.unit().get("unitName");
        if (name instanceof String n && !n.isBlank()) out.put("scopeUnitName", n);
    }

    private static Map<String, Object> notStated(Map<String, Object> out, String scope, String reason) {
        out.put("scope", scope);
        out.put("state", "NOT_STATED");
        out.put("reason", reason);
        return out;
    }
}
