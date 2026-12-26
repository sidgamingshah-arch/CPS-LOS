package com.helix.common.report;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * Week U5 (lane e): the ONE structural schema of a dashboard — the maker-checker {@code DASHBOARD_DEFINITION} master
 * (config-service's master gate runs it at submit, bulk and approval, 400) and the owner's personal dashboard
 * (portfolio-service runs it at lint, preview, save and on every read). It sees no dataset: whether a widget's dataset
 * and fields exist, which operators their types take and whether a money measure is bound to one currency is
 * portfolio-service's reference check, because only portfolio knows the dataset catalogue.
 *
 * <pre>
 * {"title": "Pipeline at a glance", "description": "…", "active": true,
 *  "widgets": [{"id": "pipeline-inr", "kind": "KPI", "title": "INR pipeline", "dataset": "PIPELINE",
 *               "measures": [{"field": "requestedAmount", "agg": "SUM", "as": "amount"}],
 *               "filters": [{"field": "currency", "op": "EQ", "value": "INR"}],
 *               "position": {"row": 0, "col": 0, "width": 4, "height": 1}}]}
 * </pre>
 *
 * The payload is CLOSED at every level: an unknown key is a problem naming its path. The aggregation and operator
 * vocabularies are the report engine's (portfolio {@code ReportsController.AGGREGATIONS} / {@code STRING_OPS} /
 * {@code NUMBER_OPS} and {@code ReportEngine}'s per-type list); the operator list here is the UNION of the engine's two
 * lists, since the per-type rule needs the field's type. A new engine operator must be added in both places. The widget
 * kinds are KPI, TABLE and BAR; any other kind (LINE included, which is not built in this release) is refused.
 */
public final class DashboardDefinitionPolicy {

    public static final String TYPE = "DASHBOARD_DEFINITION";

    /** The widget kinds this release draws. A kind outside the list is refused at the gate, at lint and at read. */
    public static final List<String> KINDS = List.of("KPI", "TABLE", "BAR");
    public static final List<String> AGGREGATIONS = List.of("SUM", "COUNT", "AVG", "MIN", "MAX");
    /** The union of the engine's string and number operator lists (the per-type rule is portfolio's). */
    public static final List<String> OPERATORS =
            List.of("EQ", "NE", "GT", "GTE", "LT", "LTE", "BETWEEN", "IN", "NOT_IN");
    public static final int MAX_WIDGETS = 12;
    public static final int GRID_COLUMNS = 12;
    public static final int GRID_ROWS = 24;
    public static final int MAX_HEIGHT = 6;
    /** The master payload column holds 16000 characters; the canonical JSON of a dashboard stays under it. */
    public static final int MAX_CANONICAL_CHARS = 15000;
    public static final int TABLE_DEFAULT_LIMIT = 50;

    public static final Pattern RECORD_KEY = Pattern.compile("[a-z0-9][a-z0-9-]{0,59}");
    private static final Pattern WIDGET_ID = Pattern.compile("[a-z0-9][a-z0-9-]{0,39}");
    private static final Pattern DATASET = Pattern.compile("[A-Z][A-Z0-9_]{1,59}");
    private static final Pattern FIELD = Pattern.compile("[A-Za-z][A-Za-z0-9_]{0,59}");
    private static final Pattern ALIAS = Pattern.compile("[A-Za-z][A-Za-z0-9_]{0,39}");

    private static final Set<String> TOP = Set.of("title", "description", "active", "widgets");
    private static final Set<String> WIDGET = Set.of("id", "kind", "title", "dataset", "dimensions", "measures",
            "filters", "sort", "limit", "position");
    private static final Set<String> MEASURE = Set.of("field", "agg", "as");
    private static final Set<String> FILTER = Set.of("field", "op", "value");
    private static final Set<String> SORT = Set.of("by", "dir");
    private static final Set<String> POSITION = Set.of("row", "col", "width", "height");

    private static final ObjectMapper CANONICAL = new ObjectMapper()
            .configure(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS, true);

    private DashboardDefinitionPolicy() {
    }

    /** The master gate's one line: a no-op for any other master type, 400 naming every problem for this one. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (p.isEmpty()) return;
        throw ApiException.badRequest("DASHBOARD_DEFINITION_INVALID: " + TYPE + " '" + recordKey + "': "
                + HumanText.list(p));
    }

    /**
     * A shared dashboard is one global record (portfolio-service's registry reads it with no jurisdiction and holds a
     * scoped ACTIVE line as DASHBOARD_NOT_GLOBAL): a record for a jurisdiction is refused 400. A no-op for every other
     * type. Called by config-service's MasterDataService at submit (bulk included) and at approval; the registry's
     * read hold stays for a row written beneath the API.
     */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        if (jurisdiction == null || jurisdiction.isBlank()) return;
        throw ApiException.badRequest(TYPE + " '" + recordKey + "': a shared dashboard is one global record, so a "
                + "record for jurisdiction '" + jurisdiction.strip() + "' is refused; submit it with no jurisdiction.");
    }

    /** True when the record is switched off ({@code active: false}): it is listed nowhere and never runs. */
    public static boolean retired(Map<String, Object> payload) {
        return payload != null && Boolean.FALSE.equals(payload.get("active"));
    }

    /** Every structural problem with a dashboard, in plain words (empty = structurally sound). */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (recordKey == null || !RECORD_KEY.matcher(recordKey).matches()) {
            out.add("the record key must be 1 to 60 lower-case letters, digits or '-', starting with a letter or digit");
        }
        if (payload == null) {
            out.add("the payload is required");
            return out;
        }
        unknownKeys(payload, TOP, "the dashboard", out);
        plainText(payload.get("title"), "title", 1, 120, true, out);
        plainText(payload.get("description"), "description", 0, 500, false, out);
        Object active = payload.get("active");
        if (active != null && !(active instanceof Boolean)) out.add("active must be true or false");
        Object ws = payload.get("widgets");
        if (!(ws instanceof List<?> widgets)) {
            out.add("widgets is required: 1 to " + MAX_WIDGETS + " widgets");
        } else {
            if (widgets.isEmpty() || widgets.size() > MAX_WIDGETS) {
                out.add("a dashboard holds 1 to " + MAX_WIDGETS + " widgets, not " + widgets.size());
            }
            Set<String> ids = new HashSet<>();
            List<int[]> boxes = new ArrayList<>();
            List<String> boxIds = new ArrayList<>();
            for (int i = 0; i < widgets.size(); i++) {
                Object w = widgets.get(i);
                String path = "widgets[" + i + "]";
                if (!(w instanceof Map<?, ?> wm)) {
                    out.add(path + " must be an object");
                    continue;
                }
                @SuppressWarnings("unchecked") Map<String, Object> widget = (Map<String, Object>) wm;
                Object id = widget.get("id");
                if (id instanceof String s && WIDGET_ID.matcher(s).matches()) {
                    path = "widget '" + s + "'";
                    if (!ids.add(s)) out.add("the widget id '" + s + "' is used twice");
                }
                out.addAll(widgetProblems(path, widget));
                int[] box = box(widget.get("position"));
                if (box != null) {
                    for (int j = 0; j < boxes.size(); j++) {
                        if (overlaps(box, boxes.get(j))) {
                            out.add(path + " overlaps " + boxIds.get(j) + " on the grid");
                        }
                    }
                    boxes.add(box);
                    boxIds.add(path);
                }
            }
        }
        if (out.isEmpty()) {
            int n = canonicalLength(payload);
            if (n > MAX_CANONICAL_CHARS) {
                out.add("the dashboard is " + n + " characters as JSON; at most " + MAX_CANONICAL_CHARS
                        + " are stored");
            }
        }
        return out;
    }

    /**
     * The structural problems of ONE widget (the designer's preview runs this before the reference check). {@code path}
     * names the widget in the messages.
     */
    public static List<String> widgetProblems(String path, Map<String, Object> w) {
        List<String> out = new ArrayList<>();
        if (w == null) {
            out.add(path + " is required");
            return out;
        }
        unknownKeys(w, WIDGET, path, out);
        Object id = w.get("id");
        if (!(id instanceof String s) || !WIDGET_ID.matcher(s).matches()) {
            out.add(path + ": id must be 1 to 40 lower-case letters, digits or '-', starting with a letter or digit");
        }
        String kind = w.get("kind") instanceof String k ? k : null;
        if (kind == null || !KINDS.contains(kind)) {
            out.add(path + ": kind must be one of " + HumanText.list(KINDS) + (kind == null ? ""
                    : " ('" + kind + "' is not built in this release)"));
        }
        plainText(w.get("title"), path + ": title", 1, 120, true, out);
        Object ds = w.get("dataset");
        if (!(ds instanceof String d) || !DATASET.matcher(d).matches()) {
            out.add(path + ": dataset must be a dataset key (capitals, digits and '_')");
        }

        // dimensions
        List<String> dims = new ArrayList<>();
        Object rawDims = w.get("dimensions");
        if (rawDims != null && !(rawDims instanceof List<?>)) {
            out.add(path + ": dimensions must be a list of field names");
        } else if (rawDims instanceof List<?> dl) {
            for (Object o : dl) {
                if (!(o instanceof String f) || !FIELD.matcher(f).matches()) {
                    out.add(path + ": dimension " + HumanText.value(o) + " is not a field name");
                } else if (dims.contains(f)) {
                    out.add(path + ": dimension '" + f + "' is listed twice");
                } else {
                    dims.add(f);
                }
            }
        }

        // measures
        List<String> aliases = new ArrayList<>();
        int measureCount = 0;
        Object rawMeasures = w.get("measures");
        if (!(rawMeasures instanceof List<?> ml)) {
            out.add(path + ": measures is required (a list of {field, agg, as})");
        } else {
            measureCount = ml.size();
            for (int i = 0; i < ml.size(); i++) {
                String mp = path + ": measures[" + i + "]";
                if (!(ml.get(i) instanceof Map<?, ?> mm)) {
                    out.add(mp + " must be an object");
                    continue;
                }
                @SuppressWarnings("unchecked") Map<String, Object> m = (Map<String, Object>) mm;
                unknownKeys(m, MEASURE, mp, out);
                String agg = m.get("agg") instanceof String a ? a : null;
                if (agg == null || !AGGREGATIONS.contains(agg)) {
                    out.add(mp + ": agg must be one of " + HumanText.list(AGGREGATIONS)
                            + (agg == null ? "" : " (not '" + agg + "')"));
                }
                Object field = m.get("field");
                boolean star = "*".equals(field);
                if (star && !"COUNT".equals(agg)) {
                    out.add(mp + ": the field '*' is only counted (COUNT)");
                } else if (!star && (!(field instanceof String f) || !FIELD.matcher(f).matches())) {
                    out.add(mp + ": field must be a field name, or '*' with COUNT");
                }
                Object as = m.get("as");
                if (!(as instanceof String a) || !ALIAS.matcher(a).matches()) {
                    out.add(mp + ": as must be 1 to 40 letters, digits or '_', starting with a letter");
                } else if (aliases.contains(a)) {
                    out.add(path + ": the measure alias '" + a + "' is used twice");
                } else if (dims.contains(a)) {
                    out.add(path + ": the measure alias '" + a + "' is also a dimension");
                } else {
                    aliases.add(a);
                }
            }
        }

        // filters
        Object rawFilters = w.get("filters");
        if (rawFilters != null && !(rawFilters instanceof List<?>)) {
            out.add(path + ": filters must be a list of {field, op, value}");
        } else if (rawFilters instanceof List<?> fl) {
            if (fl.size() > 20) out.add(path + ": at most 20 filters, not " + fl.size());
            for (int i = 0; i < fl.size(); i++) {
                String fp = path + ": filters[" + i + "]";
                if (!(fl.get(i) instanceof Map<?, ?> fm)) {
                    out.add(fp + " must be an object");
                    continue;
                }
                @SuppressWarnings("unchecked") Map<String, Object> f = (Map<String, Object>) fm;
                unknownKeys(f, FILTER, fp, out);
                if (!(f.get("field") instanceof String fn) || !FIELD.matcher(fn).matches()) {
                    out.add(fp + ": field must be a field name");
                }
                String op = f.get("op") instanceof String o ? o : null;
                if (op == null || !OPERATORS.contains(op)) {
                    out.add(fp + ": op must be one of " + HumanText.list(OPERATORS)
                            + (op == null ? "" : " (not '" + op + "')"));
                    continue;
                }
                Object v = f.get("value");
                if ("BETWEEN".equals(op)) {
                    if (!(v instanceof List<?> l) || l.size() != 2 || !allScalar(l)) {
                        out.add(fp + ": BETWEEN takes exactly two values [low, high]");
                    }
                } else if ("IN".equals(op) || "NOT_IN".equals(op)) {
                    if (!(v instanceof List<?> l) || l.isEmpty() || l.size() > 100 || !allScalar(l)) {
                        out.add(fp + ": " + op + " takes a list of 1 to 100 values");
                    }
                } else if (!scalar(v)) {
                    out.add(fp + ": " + op + " takes one value (text, a number or true / false), not a list or an "
                            + "object");
                }
            }
        }

        // sort
        int sortCount = 0;
        List<String> columns = new ArrayList<>(dims);
        columns.addAll(aliases);
        Object rawSort = w.get("sort");
        if (rawSort != null && !(rawSort instanceof List<?>)) {
            out.add(path + ": sort must be a list of {by, dir}");
        } else if (rawSort instanceof List<?> sl) {
            sortCount = sl.size();
            for (int i = 0; i < sl.size(); i++) {
                String sp = path + ": sort[" + i + "]";
                if (!(sl.get(i) instanceof Map<?, ?> smap)) {
                    out.add(sp + " must be an object");
                    continue;
                }
                @SuppressWarnings("unchecked") Map<String, Object> s = (Map<String, Object>) smap;
                unknownKeys(s, SORT, sp, out);
                Object by = s.get("by");
                if (!(by instanceof String b) || !columns.contains(b)) {
                    out.add(sp + ": by must name a dimension or a measure alias of the widget"
                            + (columns.isEmpty() ? "" : " (" + HumanText.list(columns) + ")"));
                }
                Object dir = s.get("dir");
                if (!"ASC".equals(dir) && !"DESC".equals(dir)) out.add(sp + ": dir must be ASC or DESC");
            }
        }

        // limit
        Object rawLimit = w.get("limit");
        Integer limit = integer(rawLimit);
        if (rawLimit != null && limit == null) out.add(path + ": limit must be a whole number");

        // the kind's shape
        if (kind != null) {
            switch (kind) {
                case "KPI" -> {
                    if (!dims.isEmpty()) out.add(path + ": a KPI has no dimensions");
                    if (measureCount != 1) out.add(path + ": a KPI has exactly one measure, not " + measureCount);
                    if (sortCount > 0) out.add(path + ": a KPI has no sort");
                    if (rawLimit != null) out.add(path + ": a KPI has no limit");
                }
                case "TABLE" -> {
                    if (dims.size() > 4) out.add(path + ": a TABLE has at most 4 dimensions, not " + dims.size());
                    if (measureCount < 1 || measureCount > 6) {
                        out.add(path + ": a TABLE has 1 to 6 measures, not " + measureCount);
                    }
                    if (limit != null && (limit < 1 || limit > 200)) {
                        out.add(path + ": a TABLE's limit is 1 to 200, not " + limit);
                    }
                }
                case "BAR" -> {
                    if (dims.size() != 1) out.add(path + ": a BAR has exactly one dimension, not " + dims.size());
                    if (measureCount != 1) out.add(path + ": a BAR has exactly one measure, not " + measureCount);
                    if (limit != null && (limit < 1 || limit > 30)) {
                        out.add(path + ": a BAR's limit is 1 to 30, not " + limit);
                    }
                }
                default -> { }
            }
        }

        // position
        Object rawPos = w.get("position");
        if (!(rawPos instanceof Map<?, ?> pm)) {
            out.add(path + ": position is required ({row, col, width, height})");
        } else {
            @SuppressWarnings("unchecked") Map<String, Object> p = (Map<String, Object>) pm;
            unknownKeys(p, POSITION, path + ": position", out);
            Integer row = integer(p.get("row"));
            Integer col = integer(p.get("col"));
            Integer width = integer(p.get("width"));
            Integer height = integer(p.get("height"));
            if (row == null || row < 0 || row > GRID_ROWS - 1) {
                out.add(path + ": position.row must be 0 to " + (GRID_ROWS - 1));
            }
            if (col == null || col < 0 || col > GRID_COLUMNS - 1) {
                out.add(path + ": position.col must be 0 to " + (GRID_COLUMNS - 1));
            }
            if (width == null || width < 1 || width > GRID_COLUMNS) {
                out.add(path + ": position.width must be 1 to " + GRID_COLUMNS);
            }
            if (height == null || height < 1 || height > MAX_HEIGHT) {
                out.add(path + ": position.height must be 1 to " + MAX_HEIGHT);
            }
            if (col != null && width != null && col >= 0 && width >= 1 && col + width > GRID_COLUMNS) {
                out.add(path + ": position.col + width is " + (col + width) + ", past the grid's " + GRID_COLUMNS
                        + " columns");
            }
        }
        return out;
    }

    /** The widget's limit as the engine runs it: KPI none, TABLE the stated one or 50, BAR the stated one or 30. */
    public static Integer effectiveLimit(Map<String, Object> w) {
        Integer limit = integer(w.get("limit"));
        String kind = String.valueOf(w.get("kind"));
        return switch (kind) {
            case "TABLE" -> limit == null ? TABLE_DEFAULT_LIMIT : limit;
            case "BAR" -> limit == null ? 30 : limit;
            default -> null;
        };
    }

    /** The canonical JSON length (keys sorted), the size the master column stores. */
    public static int canonicalLength(Map<String, Object> payload) {
        try {
            return CANONICAL.writeValueAsString(payload).length();
        } catch (Exception e) {
            return Integer.MAX_VALUE;
        }
    }

    /** The canonical JSON text (keys sorted), for a fingerprint. */
    public static String canonicalJson(Map<String, Object> payload) {
        try {
            return CANONICAL.writeValueAsString(payload);
        } catch (Exception e) {
            throw new IllegalArgumentException("the dashboard could not be written as JSON", e);
        }
    }

    // ------------------------------------------------------------------ helpers

    private static void unknownKeys(Map<String, Object> m, Set<String> allowed, String path, List<String> out) {
        for (String k : new TreeSet<>(m.keySet())) {
            if (!allowed.contains(k)) {
                out.add(path + ": '" + k + "' is not a field here (allowed: " + HumanText.sorted(allowed) + ")");
            }
        }
    }

    private static void plainText(Object v, String what, int min, int max, boolean required, List<String> out) {
        if (v == null) {
            if (required) out.add(what + " is required: plain text of " + min + " to " + max + " characters");
            return;
        }
        if (!(v instanceof String s) || s.strip().length() < min || s.length() > max || s.matches("(?s).*[<>].*")) {
            out.add(what + " must be plain text of " + (min > 0 ? min + " to " : "at most ") + max
                    + " characters, with no '<' or '>'");
        }
    }

    private static boolean scalar(Object v) {
        return v instanceof String || v instanceof Number || v instanceof Boolean;
    }

    private static boolean allScalar(List<?> l) {
        for (Object o : l) if (!scalar(o)) return false;
        return true;
    }

    private static Integer integer(Object v) {
        if (!(v instanceof Number n)) return null;
        double d = n.doubleValue();
        if (Double.isNaN(d) || Double.isInfinite(d) || d != Math.rint(d) || Math.abs(d) > 1_000_000) return null;
        return (int) d;
    }

    private static int[] box(Object pos) {
        if (!(pos instanceof Map<?, ?> p)) return null;
        Integer row = integer(p.get("row"));
        Integer col = integer(p.get("col"));
        Integer width = integer(p.get("width"));
        Integer height = integer(p.get("height"));
        if (row == null || col == null || width == null || height == null || width < 1 || height < 1) return null;
        return new int[]{row, col, row + height, col + width};
    }

    private static boolean overlaps(int[] a, int[] b) {
        return a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
    }

    /** The distinct dataset keys a dashboard's widgets name, in widget order (for messages). */
    public static Set<String> datasets(Map<String, Object> payload) {
        Set<String> out = new LinkedHashSet<>();
        if (payload != null && payload.get("widgets") instanceof List<?> ws) {
            for (Object w : ws) {
                if (w instanceof Map<?, ?> m && m.get("dataset") instanceof String d) out.add(d);
            }
        }
        return out;
    }
}
