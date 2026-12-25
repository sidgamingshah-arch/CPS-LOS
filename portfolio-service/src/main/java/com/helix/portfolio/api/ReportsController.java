package com.helix.portfolio.api;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.portfolio.reports.DatasetRegistry;
import com.helix.portfolio.reports.DatasetSpec;
import com.helix.portfolio.reports.FieldSpec;
import com.helix.portfolio.reports.ReportDefinition;
import com.helix.portfolio.reports.ReportDefinitionClient;
import com.helix.portfolio.reports.ReportEngine;
import com.helix.portfolio.reports.ReportResult;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Self-service report builder API. Read-only by design: the engine aggregates
 * the system-of-record book, it never mutates a figure. Saved definitions live
 * in the {@code REPORT_DEFINITION} master (maker-checker, versioned, SoD).
 */
@RestController
@RequestMapping("/api/reports")
public class ReportsController {

    /** The engine's supported catalogue, published to the builder UI and checked on the define path. */
    private static final List<String> AGGREGATIONS = List.of("SUM", "COUNT", "AVG", "MIN", "MAX");
    private static final List<String> STRING_OPS = List.of("EQ", "NE", "IN", "NOT_IN");
    private static final List<String> NUMBER_OPS =
            List.of("EQ", "NE", "GT", "GTE", "LT", "LTE", "BETWEEN", "IN");

    private final ReportEngine engine;
    private final DatasetRegistry registry;
    private final ReportDefinitionClient definitions;
    /** Optional — when absent we skip the role check (matches limit/risk service behaviour). */
    private final ActorDirectory roles;
    private final com.helix.common.audit.AuditService audit;
    private final int maxRows;

    public ReportsController(ReportEngine engine, DatasetRegistry registry,
                             ReportDefinitionClient definitions,
                             @Autowired(required = false) ActorDirectory roles,
                             com.helix.common.audit.AuditService audit,
                             @org.springframework.beans.factory.annotation.Value("${helix.reports.max-rows:5000}") int maxRows) {
        this.engine = engine;
        this.registry = registry;
        this.definitions = definitions;
        this.roles = roles;
        this.audit = audit;
        this.maxRows = maxRows;
    }

    @GetMapping("/datasets")
    public List<Map<String, Object>> datasets() {
        List<Map<String, Object>> out = new ArrayList<>();
        for (DatasetSpec d : registry.all()) {
            Map<String, Object> ds = new LinkedHashMap<>();
            ds.put("key", d.key());
            ds.put("label", d.label());
            List<Map<String, Object>> fields = new ArrayList<>();
            for (FieldSpec f : d.fields().values()) {
                Map<String, Object> entry = new LinkedHashMap<>();
                entry.put("name", f.name());
                entry.put("type", f.type().name());
                entry.put("dimension", f.dimension());
                entry.put("measure", f.measure());
                if (!f.enumValues().isEmpty()) entry.put("enumValues", f.enumValues());
                if (f.currencyField() != null) entry.put("currencyField", f.currencyField());
                fields.add(entry);
            }
            ds.put("fields", fields);
            // Theme M: a scoped dataset narrows its rows to the reader's scope and names the owners' reads.
            ds.put("scoped", d.scope() != null);
            if (!d.sources().isEmpty()) ds.put("sources", d.sources());
            ds.put("aggregations", AGGREGATIONS);
            ds.put("stringOps", STRING_OPS);
            ds.put("numberOps", NUMBER_OPS);
            out.add(ds);
        }
        return out;
    }

    @PostMapping("/run")
    public ReportResult run(@RequestBody ReportDefinition def,
                            @RequestHeader(value = "X-Actor", required = false) String actor) {
        requireActor(actor);
        if (roles != null) roles.require(actor, ProtectedAction.REPORT_RUN);
        return engine.run(def, actor);
    }

    @GetMapping("/{key}/run")
    public ReportResult runSaved(@PathVariable("key") String reportKey,
                                  @RequestHeader(value = "X-Actor", required = false) String actor) {
        requireActor(actor);
        if (roles != null) roles.require(actor, ProtectedAction.REPORT_RUN);
        ReportDefinition def = definitions.load(reportKey);
        return engine.run(def, actor);
    }

    /**
     * The DEFINE path: author-time check of a report-definition draft against the dataset
     * whitelist, before it is submitted as a {@code REPORT_DEFINITION} master (maker-checker).
     * Read-only and NON-executing — it touches no book row and stamps no audit event.
     *
     * <p>Gated by {@link ProtectedAction#REPORT_DEFINE} in the same style as the
     * {@link ProtectedAction#REPORT_RUN} guard on {@code /run}: running a report and AUTHORING one
     * are different privileges (a credit officer may read the book; shaping the definitions the
     * bank reports on belongs to ops/risk). {@code ReportEngine} re-validates authoritatively at
     * execution time, so this lint can only ever refuse a draft — it never widens the whitelist.</p>
     */
    @PostMapping("/definitions/validate")
    public Map<String, Object> validateDefinition(@RequestBody ReportDefinition def,
                                                  @RequestHeader(value = "X-Actor", required = false) String actor) {
        requireActor(actor);
        if (roles != null) roles.require(actor, ProtectedAction.REPORT_DEFINE);
        if (def == null) throw ApiException.badRequest("Report definition is required");
        DatasetSpec ds = registry.require(def.dataset());

        List<String> resultColumns = new ArrayList<>();
        for (String d : def.dimensions() == null ? List.<String>of() : def.dimensions()) {
            FieldSpec f = ds.fields().get(d);
            if (f == null || !f.dimension()) {
                throw ApiException.badRequest("'" + d + "' is not a dimension of " + ds.key());
            }
            resultColumns.add(d);
        }
        // ReportEngine substitutes COUNT(*) as "count" when no measure is declared — mirror that
        // here, or the lint would report the wrong result columns (and refuse a legal sort on them).
        List<ReportDefinition.Measure> measures =
                def.measures() == null || def.measures().isEmpty()
                        ? List.of(new ReportDefinition.Measure("*", "COUNT", "count"))
                        : def.measures();
        for (ReportDefinition.Measure m : measures) {
            String agg = m.agg() == null ? "" : m.agg().toUpperCase(Locale.ROOT);
            if (!AGGREGATIONS.contains(agg)) {
                throw ApiException.badRequest("Aggregation '" + m.agg() + "' is not supported");
            }
            boolean countStar = "COUNT".equals(agg) && (m.field() == null || "*".equals(m.field()));
            if (!countStar) {
                FieldSpec f = ds.fields().get(m.field());
                if (f == null) {
                    throw ApiException.badRequest("Measure field '" + m.field() + "' unknown in " + ds.key());
                }
                if (!"COUNT".equals(agg) && (!f.measure()
                        || f.type() == FieldSpec.Type.STRING || f.type() == FieldSpec.Type.ENUM)) {
                    throw ApiException.badRequest("Cannot " + agg + " field '" + m.field() + "'");
                }
            }
            if (m.as() == null || m.as().isBlank()) {
                throw ApiException.badRequest("Every measure needs an 'as' alias");
            }
            resultColumns.add(m.as());
        }
        for (ReportDefinition.Filter f : def.filters() == null ? List.<ReportDefinition.Filter>of() : def.filters()) {
            FieldSpec spec = ds.fields().get(f.field());
            if (spec == null) {
                throw ApiException.badRequest("Filter field '" + f.field() + "' unknown in " + ds.key());
            }
            boolean numeric = spec.type() == FieldSpec.Type.NUMBER || spec.type() == FieldSpec.Type.INT;
            List<String> allowed = numeric ? NUMBER_OPS : STRING_OPS;
            String op = f.op() == null ? "" : f.op().toUpperCase(Locale.ROOT);
            if (!allowed.contains(op)) {
                throw ApiException.badRequest("Operator '" + f.op() + "' is not allowed on "
                        + spec.type() + " field " + f.field());
            }
            // The value SHAPE is what the engine throws on at run time; catching it here is the
            // whole point of an author-time lint (a scalar under IN would activate as a master and
            // then 400 on every run).
            boolean listValue = f.value() instanceof List<?>;
            if ("BETWEEN".equals(op)) {
                if (!(f.value() instanceof List<?> bounds) || bounds.size() != 2) {
                    throw ApiException.badRequest("BETWEEN on '" + f.field()
                            + "' expects a 2-element list [low, high]");
                }
            } else if ("IN".equals(op) || "NOT_IN".equals(op)) {
                if (!listValue) {
                    throw ApiException.badRequest(op + " on '" + f.field() + "' expects a list");
                }
            } else if (listValue) {
                throw ApiException.badRequest("Operator " + op + " on '" + f.field()
                        + "' expects a single value, not a list");
            }
        }
        for (ReportDefinition.SortClause s : def.sort() == null ? List.<ReportDefinition.SortClause>of() : def.sort()) {
            if (!resultColumns.contains(s.by())) {
                throw ApiException.badRequest("Cannot sort by '" + s.by()
                        + "' — sort must name a RESULT column (a dimension or a measure alias): "
                        + HumanText.list(resultColumns));
            }
        }
        if (def.limit() != null && def.limit() < 0) {
            throw ApiException.badRequest("limit must be >= 0");
        }

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("valid", true);
        out.put("dataset", ds.key());
        out.put("resultColumns", resultColumns);
        out.put("actor", actor);
        return out;
    }

    /**
     * Theme M: a dataset's rows as JSON — the Power BI read ({@code powerbi.reader}, REPORT_DATASET_EXPORT) and the
     * same read for a person holding REPORT_RUN. Read-only and deterministic: the rows are the dataset's own
     * projection, narrowed to the reader's scope (resolved FIRST, so a refused reader reads nothing). An unscoped
     * (legacy) dataset is served only to a BANKWIDE reader, since its rows cannot be narrowed. A source that cannot be
     * read is a 502, never an empty list.
     */
    @GetMapping("/datasets/{key}/rows")
    public Map<String, Object> rows(@PathVariable("key") String key,
                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required to read a dataset");
        if (roles == null) throw ApiException.forbiddenAutonomy("Dataset reads are refused: no role directory");
        java.util.Set<String> held = roles.rolesFor(actor);
        boolean viaExport = held != null && intersects(held, roles.allowedRolesFor(ProtectedAction.REPORT_DATASET_EXPORT));
        boolean viaRun = held != null && intersects(held, roles.allowedRolesFor(ProtectedAction.REPORT_RUN));
        if (!viaExport && !viaRun) {
            throw ApiException.forbiddenAutonomy(actor + " may not read dataset rows: it needs "
                    + ProtectedAction.REPORT_DATASET_EXPORT.key() + " or " + ProtectedAction.REPORT_RUN.key());
        }
        // Theme R: this read is the export act for an export holder and a report run for a REPORT_RUN holder, so a
        // LOGIN_POLICY step-up on EITHER action it admits the reader through applies here as on /run (persons only:
        // the Power BI reader, declared SERVICE, is never asked). The scope's own action is checked by the resolver.
        if (viaExport) roles.requireStepUp(actor, ProtectedAction.REPORT_DATASET_EXPORT);
        if (viaRun) roles.requireStepUp(actor, ProtectedAction.REPORT_RUN);
        DatasetSpec ds = registry.require(key);
        com.helix.portfolio.reports.ReadContext ctx = engine.context(actor);
        com.helix.portfolio.reports.ReportScope scope = ctx.scope();
        if (scope.note() != null) ctx.warn(scope.note());
        if (ds.scope() == null && !scope.bankwide()) {
            throw ApiException.forbiddenAutonomy(ds.key() + " is not scoped to a book, so only a bank-wide reader "
                    + "may read its rows (" + ProtectedAction.REPORT_DATASET_BANKWIDE.key() + ")");
        }
        List<Map<String, Object>> rows = ds.read(ctx);
        if (rows.size() > maxRows) {
            throw ApiException.badRequest(ds.key() + " has " + rows.size() + " rows but the row cap is " + maxRows);
        }
        List<Map<String, Object>> fields = new ArrayList<>();
        for (FieldSpec f : ds.fields().values()) {
            Map<String, Object> entry = new LinkedHashMap<>();
            entry.put("name", f.name());
            entry.put("type", f.type().name());
            if (f.currencyField() != null) entry.put("currencyField", f.currencyField());
            fields.add(entry);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("dataset", ds.key());
        out.put("label", ds.label());
        out.put("scope", scope.kind());
        if (scope.ownUnit()) out.put("scopeUnit", scope.unitCode());
        out.put("sources", ds.sources());
        out.put("fields", fields);
        out.put("rowCount", rows.size());
        out.put("rows", rows);
        out.put("warnings", ctx.warnings());
        out.put("provenance", "DETERMINISTIC");
        audit.engine("REPORT_DATASET_READ", "Report", ds.key(),
                actor + " read " + rows.size() + " " + ds.key() + " row(s) as JSON (" + scope.kind() + ")",
                Map.of("dataset", ds.key(), "actor", actor, "rows", rows.size(), "scope", scope.kind()));
        return out;
    }

    private static boolean intersects(java.util.Set<String> a, java.util.Set<String> b) {
        if (a == null || b == null) return false;
        for (String x : a) if (b.contains(x)) return true;
        return false;
    }

    private void requireActor(String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named actor (X-Actor header) is required to run a report");
        }
    }
}
