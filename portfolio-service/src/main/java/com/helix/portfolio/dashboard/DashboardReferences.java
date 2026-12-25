package com.helix.portfolio.dashboard;

import com.helix.common.report.DashboardDefinitionPolicy;
import com.helix.portfolio.reports.DatasetRegistry;
import com.helix.portfolio.reports.DatasetSpec;
import com.helix.portfolio.reports.FieldSpec;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * Week U5 (lane e): a dashboard's REFERENCE check against the dataset catalogue — the half of the check config cannot
 * run, because only portfolio knows the datasets. It runs at lint, preview, personal save and on every read, after the
 * helix-common structural policy. It is never looser than the engine: everything it admits runs on
 * {@code /reports/run}, and it refuses some things the engine would run (COUNT of a field that is not a measure, and an
 * unbound money aggregate).
 *
 * <p><b>The one-currency binding.</b> For every money measure (a field with a {@code currencyField}) whose aggregation
 * is not COUNT: a KPI or a BAR needs a filter {@code {field: <currencyField>, op: EQ, value: <three capitals>}}, and a
 * BAR may not take the currency field as its dimension (bars of two currencies would share one scale); a TABLE is bound
 * by that filter or by the currency field among its dimensions (the engine's {@code PER_ROW}). Anything else is
 * {@code DASHBOARD_WIDGET_CURRENCY_UNBOUND}.</p>
 *
 * <p>The per-type operator lists are the engine's ({@code ReportEngine} validate and {@code ReportsController}
 * {@code STRING_OPS} / {@code NUMBER_OPS}); a new engine operator must be added here too.</p>
 */
public final class DashboardReferences {

    public static final String CURRENCY_UNBOUND = "DASHBOARD_WIDGET_CURRENCY_UNBOUND";

    static final List<String> NUMBER_OPS = List.of("EQ", "NE", "GT", "GTE", "LT", "LTE", "BETWEEN", "IN");
    static final List<String> STRING_OPS = List.of("EQ", "NE", "IN", "NOT_IN");
    private static final Pattern CURRENCY = Pattern.compile("[A-Z]{3}");

    private DashboardReferences() {
    }

    /** The reference problems of ONE structurally sound widget (empty = it runs as written). */
    @SuppressWarnings("unchecked")
    public static List<String> problems(String path, Map<String, Object> w, DatasetRegistry registry) {
        List<String> out = new ArrayList<>();
        String key = String.valueOf(w.get("dataset"));
        if (!registry.keys().contains(key)) {
            out.add(path + ": the dataset '" + key + "' is not in the catalogue");
            return out;
        }
        DatasetSpec ds = registry.require(key);
        Map<String, FieldSpec> fields = ds.fields();
        String kind = String.valueOf(w.get("kind"));

        List<String> dims = w.get("dimensions") instanceof List<?> l ? (List<String>) l : List.of();
        for (String d : dims) {
            FieldSpec f = fields.get(d);
            if (f == null) out.add(path + ": '" + d + "' is not a field of " + key);
            else if (!f.dimension()) out.add(path + ": '" + d + "' of " + key + " cannot be a dimension");
        }

        List<Map<String, Object>> filters = w.get("filters") instanceof List<?> l
                ? (List<Map<String, Object>>) l : List.of();
        for (Map<String, Object> flt : filters) {
            String fn = String.valueOf(flt.get("field"));
            String op = String.valueOf(flt.get("op"));
            FieldSpec f = fields.get(fn);
            if (f == null) {
                out.add(path + ": the filter field '" + fn + "' is not a field of " + key);
                continue;
            }
            List<String> allowed = numeric(f) ? NUMBER_OPS : STRING_OPS;
            if (!allowed.contains(op)) {
                out.add(path + ": the operator " + op + " is not allowed on the " + f.type() + " field '" + fn
                        + "' (allowed: " + String.join(", ", allowed) + ")");
            } else if (numeric(f)) {
                // A number field compares numbers: a text, boolean or null value would never match, or would fail the
                // engine's numeric comparison at run time. Every value must be a JSON number.
                Object v = flt.get("value");
                List<?> vals = v instanceof List<?> vl ? vl : java.util.Collections.singletonList(v);
                if (vals.stream().anyMatch(x -> !(x instanceof Number n) || !Double.isFinite(n.doubleValue()))) {
                    out.add(path + ": the filter on the " + f.type() + " field '" + fn + "' must compare numbers");
                }
            }
        }

        List<Map<String, Object>> measures = w.get("measures") instanceof List<?> l
                ? (List<Map<String, Object>>) l : List.of();
        for (Map<String, Object> m : measures) {
            String fn = String.valueOf(m.get("field"));
            String agg = String.valueOf(m.get("agg"));
            if ("*".equals(fn)) continue;                       // COUNT(*), structurally checked
            FieldSpec f = fields.get(fn);
            if (f == null) {
                out.add(path + ": the measure field '" + fn + "' is not a field of " + key);
                continue;
            }
            if (!f.measure()) {
                out.add(path + ": '" + fn + "' of " + key + " cannot be a measure");
                continue;
            }
            if (!"COUNT".equals(agg) && !numeric(f)) {
                out.add(path + ": " + agg + " needs a number, and '" + fn + "' is " + f.type());
                continue;
            }
            if (f.currencyField() == null || "COUNT".equals(agg)) continue;
            String ccy = f.currencyField();
            boolean filterBound = false;
            for (Map<String, Object> flt : filters) {
                if (ccy.equals(flt.get("field")) && "EQ".equals(flt.get("op"))
                        && flt.get("value") instanceof String v && CURRENCY.matcher(v).matches()) {
                    filterBound = true;
                }
            }
            boolean perRow = dims.contains(ccy);
            boolean bound = switch (kind) {
                case "TABLE" -> filterBound || perRow;
                default -> filterBound && !perRow;
            };
            if (!bound) {
                out.add(path + ": " + CURRENCY_UNBOUND + ": the money measure " + agg + " of '" + fn + "' must be "
                        + "bound to one currency: " + ("TABLE".equals(kind)
                        ? "filter " + ccy + " EQ a three-letter code, or add " + ccy + " as a dimension"
                        : "filter " + ccy + " EQ a three-letter code" + (perRow
                                ? ", and do not draw " + ccy + " as the dimension (two currencies on one scale)" : ""))
                        + "; two currencies are never added as one unit");
            }
        }
        return out;
    }

    /** The structural problems, then (only for a structurally sound widget) the reference problems. */
    public static List<String> widgetAll(String path, Map<String, Object> w, DatasetRegistry registry) {
        List<String> out = new ArrayList<>(DashboardDefinitionPolicy.widgetProblems(path, w));
        if (out.isEmpty()) out.addAll(problems(path, w, registry));
        return out;
    }

    /** Every problem with a whole dashboard: the helix-common policy, then every widget's references. */
    @SuppressWarnings("unchecked")
    public static List<String> check(String recordKey, Map<String, Object> payload, DatasetRegistry registry) {
        List<String> out = new ArrayList<>(DashboardDefinitionPolicy.problems(recordKey, payload));
        if (!out.isEmpty()) return out;
        for (Object o : (List<Object>) payload.get("widgets")) {
            Map<String, Object> w = (Map<String, Object>) o;
            out.addAll(problems("widget '" + w.get("id") + "'", w, registry));
        }
        return out;
    }

    private static boolean numeric(FieldSpec f) {
        return f.type() == FieldSpec.Type.NUMBER || f.type() == FieldSpec.Type.INT;
    }
}
