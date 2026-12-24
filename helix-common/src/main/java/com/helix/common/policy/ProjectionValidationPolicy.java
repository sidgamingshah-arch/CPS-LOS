package com.helix.common.policy;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Projection validation (week U1, lane c): the ONE schema of the governed {@code PROJECTION_VALIDATION_POLICY} master.
 * It is run by config-service's master gate at submit, bulk and approval (400), and again by risk-service every time it
 * reads the record: an invalid record in force is never computed on (the read answers {@code NOT_EVALUATED}).
 *
 * <pre>
 * {
 *   "lines": [{"line": "REVENUE", "projectionKey": "REVENUE", "spreadLine": "REVENUE", "lineClass": "PROFIT_AND_LOSS"}],
 *   "tolerancePct": {"PROFIT_AND_LOSS": 0.10},
 *   "minimumPeriods": 1,
 *   "scale": 4,
 *   "basis": "PRIOR_CONFIRMED_PROJECTION_VS_SPREAD_OF_RECORD",
 *   "illustrative": true,
 *   "active": false
 * }
 * </pre>
 *
 * Closed keys at both levels (an unknown key is refused, naming it). Each line maps a projection line key
 * ({@code projectionKey}, a key of a projected year's values) to a spread line ({@code spreadLine}, a key of a spread
 * period's values) EXPLICITLY: nothing is ever inferred from a name. {@code tolerancePct} and the variance it is
 * compared with are FRACTIONS of the projected figure ({@code 0.10} = ten per cent). A record is IN FORCE only when
 * config serves it ACTIVE and its payload's {@code active} is not {@code false} ({@link #inForce}).
 */
public final class ProjectionValidationPolicy {

    public static final String TYPE = "PROJECTION_VALIDATION_POLICY";
    public static final String RECORD_KEY = "DEFAULT";
    public static final String BASIS = "PRIOR_CONFIRMED_PROJECTION_VS_SPREAD_OF_RECORD";

    private static final Set<String> TOP = Set.of("lines", "tolerancePct", "minimumPeriods", "scale", "basis",
            "illustrative", "active");
    private static final Set<String> LINE_KEYS = Set.of("line", "projectionKey", "spreadLine", "lineClass");

    private ProjectionValidationPolicy() {
    }

    /** One governed line: what the policy calls it, the projection key it reads, the spread line it compares with. */
    public record Line(String line, String projectionKey, String spreadLine, String lineClass) {
    }

    /** The typed view risk-service computes from (only after {@link #problems} is empty). */
    public record Policy(List<Line> lines, Map<String, BigDecimal> tolerancePct, int minimumPeriods, int scale,
                         String basis, boolean illustrative, boolean active) {

        public BigDecimal toleranceOf(String lineClass) {
            return tolerancePct.get(lineClass);
        }
    }

    /** The master gate's one line: a no-op for any other master type, 400 naming every problem for this one. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (p.isEmpty()) return;
        throw ApiException.badRequest(TYPE + " '" + recordKey + "': " + HumanText.list(p));
    }

    /**
     * The one in-force rule the read and its suite apply: config served the record ACTIVE (its jurisdiction-aware
     * read returns ACTIVE records only, and the status is checked again here) and the payload does not say
     * {@code active: false}.
     */
    public static boolean inForce(String recordStatus, Map<String, Object> payload) {
        if (!"ACTIVE".equalsIgnoreCase(recordStatus == null ? "" : recordStatus.strip())) return false;
        return payload != null && !Boolean.FALSE.equals(payload.get("active"));
    }

    /** The plain-language problems with a record (empty = usable). */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (recordKey == null || !RECORD_KEY.equals(recordKey.strip())) {
            out.add("the record key must be " + RECORD_KEY + " (the read resolves " + RECORD_KEY
                    + " per jurisdiction; any other key would never be read)");
        }
        if (payload == null) {
            out.add("the payload is required");
            return out;
        }
        for (String k : payload.keySet()) {
            if (!TOP.contains(k)) {
                out.add("'" + k + "' is not a projection validation policy field (allowed: " + sorted(TOP) + ")");
            }
        }
        if (payload.containsKey("illustrative") && !(payload.get("illustrative") instanceof Boolean)) {
            out.add("illustrative must be true or false");
        }
        if (payload.containsKey("active") && !(payload.get("active") instanceof Boolean)) {
            out.add("active must be true or false");
        }
        if (!BASIS.equals(payload.get("basis"))) {
            out.add("basis must be " + BASIS);
        }
        integer(payload.get("minimumPeriods"), "minimumPeriods", 1, 50, out);
        integer(payload.get("scale"), "scale", 0, 8, out);

        Set<String> classes = new HashSet<>();
        Object tol = payload.get("tolerancePct");
        if (!(tol instanceof Map<?, ?> tm) || tm.isEmpty()) {
            out.add("tolerancePct is required, as an object of line class to a number of at least 0");
        } else {
            for (var e : tm.entrySet()) {
                String cls = String.valueOf(e.getKey());
                if (cls.isBlank()) {
                    out.add("tolerancePct has a blank line class");
                    continue;
                }
                if (!cls.equals(cls.strip())) out.add("tolerancePct line class '" + cls + "' has surrounding spaces");
                classes.add(cls.strip());
                BigDecimal v = number(e.getValue());
                if (v == null || v.signum() < 0) {
                    out.add("tolerancePct." + cls + " must be a number of at least 0");
                }
            }
        }

        Object lines = payload.get("lines");
        if (!(lines instanceof List<?> ls) || ls.isEmpty()) {
            out.add("lines is required, as a non-empty list");
        } else {
            Set<String> seen = new HashSet<>();
            int i = 0;
            for (Object o : ls) {
                String at = "lines[" + i++ + "]";
                if (!(o instanceof Map<?, ?> m)) {
                    out.add(at + " must be an object");
                    continue;
                }
                for (Object k : m.keySet()) {
                    if (!LINE_KEYS.contains(String.valueOf(k))) {
                        out.add(at + "." + k + " is not a field (allowed: " + sorted(LINE_KEYS) + ")");
                    }
                }
                for (String k : List.of("line", "projectionKey", "spreadLine", "lineClass")) {
                    if (!(m.get(k) instanceof String s) || s.isBlank()) out.add(at + "." + k + " is required, as text");
                    else if (!s.equals(s.strip())) out.add(at + "." + k + " has surrounding spaces");
                }
                if (m.get("line") instanceof String name && !name.isBlank() && !seen.add(name.strip())) {
                    out.add("line '" + name.strip() + "' is listed more than once");
                }
                if (m.get("lineClass") instanceof String cls && !cls.isBlank() && tol instanceof Map<?, ?>
                        && !classes.contains(cls.strip())) {
                    out.add(at + ".lineClass '" + cls + "' has no tolerance in tolerancePct");
                }
            }
        }
        return out;
    }

    /** The typed policy. Call only once {@link #problems} is empty. */
    public static Policy parse(Map<String, Object> payload) {
        List<Line> lines = new ArrayList<>();
        for (Object o : (List<?>) payload.get("lines")) {
            Map<?, ?> m = (Map<?, ?>) o;
            lines.add(new Line(((String) m.get("line")).strip(), ((String) m.get("projectionKey")).strip(),
                    ((String) m.get("spreadLine")).strip(), ((String) m.get("lineClass")).strip()));
        }
        Map<String, BigDecimal> tol = new LinkedHashMap<>();
        for (var e : ((Map<?, ?>) payload.get("tolerancePct")).entrySet()) {
            tol.put(String.valueOf(e.getKey()).strip(), number(e.getValue()));
        }
        return new Policy(List.copyOf(lines), Map.copyOf(tol),
                number(payload.get("minimumPeriods")).intValueExact(), number(payload.get("scale")).intValueExact(),
                (String) payload.get("basis"), Boolean.TRUE.equals(payload.get("illustrative")),
                !Boolean.FALSE.equals(payload.get("active")));
    }

    /**
     * The shipped seed: ILLUSTRATIVE and NOT in force ({@code active: false}), so the read is {@code NOT_EVALUATED}
     * until a bank approves a version of its own. The lines map the shipped corporate projection template's line keys
     * to the canonical spread lines they are seeded from.
     */
    public static Map<String, Object> seed() {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("lines", List.of(
                line("REVENUE", "REVENUE", "REVENUE", "PROFIT_AND_LOSS"),
                line("EBITDA", "EBITDA", "EBITDA", "PROFIT_AND_LOSS"),
                line("TOTAL_DEBT", "DEBT", "TOTAL_DEBT", "BALANCE_SHEET")));
        Map<String, Object> tol = new LinkedHashMap<>();
        tol.put("PROFIT_AND_LOSS", 0.10);
        tol.put("BALANCE_SHEET", 0.15);
        p.put("tolerancePct", tol);
        p.put("minimumPeriods", 1);
        p.put("scale", 4);
        p.put("basis", BASIS);
        p.put("illustrative", true);
        p.put("active", false);
        return p;
    }

    private static Map<String, Object> line(String line, String projectionKey, String spreadLine, String lineClass) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("line", line);
        m.put("projectionKey", projectionKey);
        m.put("spreadLine", spreadLine);
        m.put("lineClass", lineClass);
        return m;
    }

    private static void integer(Object v, String name, int min, int max, List<String> out) {
        BigDecimal n = number(v);
        boolean whole = n != null && n.stripTrailingZeros().scale() <= 0;
        if (!whole || n.compareTo(BigDecimal.valueOf(min)) < 0 || n.compareTo(BigDecimal.valueOf(max)) > 0) {
            out.add(name + " must be a whole number from " + min + " to " + max);
        }
    }

    /** A JSON number as a BigDecimal (never a string, a boolean or a non-finite double). */
    private static BigDecimal number(Object v) {
        if (v instanceof BigDecimal b) return b;
        if (v instanceof Integer || v instanceof Long || v instanceof Short || v instanceof Byte) {
            return BigDecimal.valueOf(((Number) v).longValue());
        }
        if (v instanceof java.math.BigInteger bi) return new BigDecimal(bi);
        if (v instanceof Number n) {
            double d = n.doubleValue();
            return Double.isFinite(d) ? BigDecimal.valueOf(d) : null;
        }
        return null;
    }

    private static String sorted(Set<String> s) {
        return String.join(", ", new TreeSet<>(s));
    }
}
