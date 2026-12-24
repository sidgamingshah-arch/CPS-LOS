package com.helix.common.facility;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * U4 lane c: the optional {@code empanelment} block of the {@code VALUATION_AGENCY} and {@code CHARGE_AGENCY} masters,
 * and the ONE panel rule that reads it ({@link #evaluate}).
 *
 * <p>Only the top-level {@code empanelment} key is checked; every other top-level key of an agency record is left as it
 * is, so the shipped payloads and anything a bank authored stay valid byte for byte.</p>
 * <pre>
 * "empanelment": {
 *   "from": "2027-01-01", "to": "2027-12-31",                       (from required; to optional, on or after from)
 *   "suspensions": [{"from": "2027-03-01", "to": "2027-03-31", "reason": "..."}],   (inside the period, none overlapping)
 *   "reportKinds": ["VALUATION", "STOCK_AUDIT", "INSPECTION"],      (VALUATION_AGENCY only, required there)
 *   "rotation": {"subject": "COLLATERAL" | "COUNTERPARTY", "maxConsecutive": 1..10}   (optional)
 * }
 * </pre>
 * Every date is inclusive at both ends. A legacy {@code empanelled: false} stays the bank's "not empanelled", whatever
 * the block says. A record with no block is not assignable ({@code AGENCY_EMPANELMENT_NOT_STATED}), even with
 * {@code empanelled: true}. On {@code CHARGE_AGENCY} the block is validated and read by nothing in this release.
 */
public final class AgencyPanelPolicy {

    public static final String VALUATION_AGENCY = "VALUATION_AGENCY";
    public static final String CHARGE_AGENCY = "CHARGE_AGENCY";
    public static final String BLOCK = "empanelment";

    public static final Set<String> VALUATION_KINDS = Set.of("VALUATION", "STOCK_AUDIT", "INSPECTION");
    public static final Set<String> ROTATION_SUBJECTS = Set.of("COLLATERAL", "COUNTERPARTY");
    public static final int MAX_CONSECUTIVE = 10;

    public static final String EMPANELLED = "EMPANELLED";
    public static final String NOT_EMPANELLED = "AGENCY_NOT_EMPANELLED";
    public static final String NOT_STATED = "AGENCY_EMPANELMENT_NOT_STATED";
    public static final String SUSPENDED = "AGENCY_SUSPENDED";
    public static final String KIND_NOT_SERVED = "AGENCY_KIND_NOT_SERVED";

    private static final Set<String> KEYS = Set.of("from", "to", "suspensions", "reportKinds", "rotation");
    private static final Set<String> SUSPENSION_KEYS = Set.of("from", "to", "reason");
    private static final Set<String> ROTATION_KEYS = Set.of("subject", "maxConsecutive");

    private AgencyPanelPolicy() {
    }

    /** True for the two agency types this class checks. */
    public static boolean owns(String masterType) {
        return masterType != null
                && (VALUATION_AGENCY.equalsIgnoreCase(masterType) || CHARGE_AGENCY.equalsIgnoreCase(masterType));
    }

    /** The master gate's one line: a no-op for any other type, 400 naming every problem with the block. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (!owns(masterType)) return;
        List<String> p = problems(masterType, payload);
        if (p.isEmpty()) return;
        throw ApiException.badRequest(masterType.toUpperCase() + " '" + recordKey + "': " + HumanText.list(p));
    }

    /** The problems with the record's {@code empanelment} block (empty when absent or well-formed). */
    public static List<String> problems(String masterType, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (!owns(masterType) || payload == null || !payload.containsKey(BLOCK)) return out;
        boolean valuation = VALUATION_AGENCY.equalsIgnoreCase(masterType);
        Object raw = payload.get(BLOCK);
        if (!(raw instanceof Map<?, ?> b)) {
            out.add(BLOCK + " must be an object {from, to?, suspensions?, reportKinds, rotation?}");
            return out;
        }
        for (String k : new TreeSet<>(b.keySet().stream().map(String::valueOf).toList())) {
            if (!KEYS.contains(k)) out.add(BLOCK + "." + k + " is not a field (allowed: " + sorted(KEYS) + ")");
        }
        LocalDate from = date(b.get("from"), BLOCK + ".from", true, out);
        LocalDate to = date(b.get("to"), BLOCK + ".to", false, out);
        if (from != null && to != null && to.isBefore(from)) {
            out.add(BLOCK + ".to (" + to + ") is before " + BLOCK + ".from (" + from + ")");
        }

        if (b.containsKey("suspensions")) {
            if (!(b.get("suspensions") instanceof List<?> list)) {
                out.add(BLOCK + ".suspensions must be a list");
            } else {
                List<LocalDate[]> windows = new ArrayList<>();
                for (int i = 0; i < list.size(); i++) {
                    String at = BLOCK + ".suspensions[" + i + "]";
                    if (!(list.get(i) instanceof Map<?, ?> s)) {
                        out.add(at + " must be an object {from, to?, reason}");
                        continue;
                    }
                    for (String k : new TreeSet<>(s.keySet().stream().map(String::valueOf).toList())) {
                        if (!SUSPENSION_KEYS.contains(k)) {
                            out.add(at + "." + k + " is not a field (allowed: " + sorted(SUSPENSION_KEYS) + ")");
                        }
                    }
                    LocalDate sf = date(s.get("from"), at + ".from", true, out);
                    LocalDate st = date(s.get("to"), at + ".to", false, out);
                    if (!(s.get("reason") instanceof String r) || r.strip().length() < 5) {
                        out.add(at + ".reason is required, at least 5 characters");
                    }
                    if (sf == null) continue;
                    if (st != null && st.isBefore(sf)) {
                        out.add(at + ".to (" + st + ") is before its from (" + sf + ")");
                        continue;
                    }
                    if (from != null && sf.isBefore(from)) {
                        out.add(at + " starts " + sf + ", before the empanelment period starts (" + from + ")");
                    }
                    if (to != null && (st == null || st.isAfter(to))) {
                        out.add(at + " runs " + (st == null ? "open-ended" : "to " + st)
                                + ", past the empanelment period's end (" + to + ")");
                    }
                    LocalDate[] w = {sf, st};
                    for (LocalDate[] o : windows) {
                        if (overlaps(o, w)) {
                            out.add(at + " (" + window(w) + ") overlaps another suspension (" + window(o) + ")");
                        }
                    }
                    windows.add(w);
                }
            }
        }

        if (valuation) {
            if (!(b.get("reportKinds") instanceof List<?> kinds) || kinds.isEmpty()) {
                out.add(BLOCK + ".reportKinds is required on " + VALUATION_AGENCY + ": a non-empty list of "
                        + sorted(VALUATION_KINDS));
            } else {
                Set<String> seen = new TreeSet<>();
                for (Object k : kinds) {
                    String s = String.valueOf(k);
                    if (!VALUATION_KINDS.contains(s)) {
                        out.add(BLOCK + ".reportKinds names '" + s + "', which is not one of " + sorted(VALUATION_KINDS));
                    } else if (!seen.add(s)) {
                        out.add(BLOCK + ".reportKinds names " + s + " twice");
                    }
                }
            }
        } else if (b.containsKey("reportKinds")) {
            out.add(BLOCK + ".reportKinds is not allowed on " + CHARGE_AGENCY + ": no report kind is assigned to a"
                    + " charge agency");
        }

        if (b.containsKey("rotation")) {
            if (!(b.get("rotation") instanceof Map<?, ?> r)) {
                out.add(BLOCK + ".rotation must be an object {subject, maxConsecutive}");
            } else {
                for (String k : new TreeSet<>(r.keySet().stream().map(String::valueOf).toList())) {
                    if (!ROTATION_KEYS.contains(k)) {
                        out.add(BLOCK + ".rotation." + k + " is not a field (allowed: " + sorted(ROTATION_KEYS) + ")");
                    }
                }
                if (!ROTATION_SUBJECTS.contains(String.valueOf(r.get("subject")))) {
                    out.add(BLOCK + ".rotation.subject must be one of " + sorted(ROTATION_SUBJECTS));
                }
                Object mc = r.get("maxConsecutive");
                if (!(mc instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue())
                        || n.doubleValue() < 1 || n.doubleValue() > MAX_CONSECUTIVE) {
                    out.add(BLOCK + ".rotation.maxConsecutive must be a whole number from 1 to " + MAX_CONSECUTIVE);
                }
            }
        }
        return out;
    }

    /** The panel verdict: {@link #EMPANELLED} or a reason code, with the period / window it was judged on. */
    public record Verdict(String code, String reason, Map<String, Object> basis) {
        public boolean empanelled() {
            return EMPANELLED.equals(code);
        }
    }

    /** The rotation rule a record states, or null. Call only on a record whose {@link #problems} are empty. */
    public record Rotation(String subject, int maxConsecutive) {
    }

    public static Rotation rotation(Map<String, Object> payload) {
        if (payload == null || !(payload.get(BLOCK) instanceof Map<?, ?> b)) return null;
        if (!(b.get("rotation") instanceof Map<?, ?> r)) return null;
        return new Rotation(String.valueOf(r.get("subject")), ((Number) r.get("maxConsecutive")).intValue());
    }

    /**
     * Whether the agency may be assigned a report of {@code kind} on {@code day}. Call only on a record whose
     * {@link #problems} are empty. Order: legacy {@code empanelled: false}, no block, outside the period, inside a
     * suspension, kind not served.
     */
    public static Verdict evaluate(String masterType, Map<String, Object> payload, String kind, LocalDate day) {
        Map<String, Object> basis = new LinkedHashMap<>();
        basis.put("evaluatedOn", day.toString());
        basis.put("reportKind", kind);
        if (payload != null && Boolean.FALSE.equals(payload.get("empanelled"))) {
            basis.put("empanelled", false);
            return new Verdict(NOT_EMPANELLED, "the record states empanelled: false (the bank's own \"not"
                    + " empanelled\"), whatever its empanelment block says", basis);
        }
        if (payload == null || !(payload.get(BLOCK) instanceof Map<?, ?> b)) {
            return new Verdict(NOT_STATED, "the record states no empanelment block (period, report kinds), so it is"
                    + " not assignable; a bank authors one through maker-checker", basis);
        }
        LocalDate from = LocalDate.parse(String.valueOf(b.get("from")));
        LocalDate to = b.get("to") == null ? null : LocalDate.parse(String.valueOf(b.get("to")));
        basis.put("period", window(new LocalDate[]{from, to}));
        if (day.isBefore(from) || (to != null && day.isAfter(to))) {
            return new Verdict(NOT_EMPANELLED, "the empanelment period is " + window(new LocalDate[]{from, to})
                    + " (inclusive) and the request date is " + day, basis);
        }
        if (b.get("suspensions") instanceof List<?> list) {
            for (Object o : list) {
                Map<?, ?> s = (Map<?, ?>) o;
                LocalDate sf = LocalDate.parse(String.valueOf(s.get("from")));
                LocalDate st = s.get("to") == null ? null : LocalDate.parse(String.valueOf(s.get("to")));
                if (!day.isBefore(sf) && (st == null || !day.isAfter(st))) {
                    basis.put("suspension", window(new LocalDate[]{sf, st}));
                    basis.put("suspensionReason", String.valueOf(s.get("reason")));
                    return new Verdict(SUSPENDED, "the agency is suspended " + window(new LocalDate[]{sf, st})
                            + " (" + s.get("reason") + ")", basis);
                }
            }
        }
        if (VALUATION_AGENCY.equalsIgnoreCase(masterType)) {
            List<String> kinds = b.get("reportKinds") instanceof List<?> k
                    ? k.stream().map(String::valueOf).toList() : List.of();
            basis.put("reportKinds", kinds);
            if (!kinds.contains(kind)) {
                return new Verdict(KIND_NOT_SERVED, "the agency serves " + String.join(", ", kinds) + ", not " + kind,
                        basis);
            }
        } else {
            return new Verdict(KIND_NOT_SERVED, "no report kind is assigned to a charge agency", basis);
        }
        return new Verdict(EMPANELLED, "empanelled on " + day, basis);
    }

    // ---------------------------------------------------------------- helpers

    private static boolean overlaps(LocalDate[] a, LocalDate[] b) {
        boolean aEndsBeforeB = a[1] != null && a[1].isBefore(b[0]);
        boolean bEndsBeforeA = b[1] != null && b[1].isBefore(a[0]);
        return !aEndsBeforeB && !bEndsBeforeA;
    }

    private static String window(LocalDate[] w) {
        return w[0] + " to " + (w[1] == null ? "open-ended" : w[1].toString());
    }

    private static LocalDate date(Object v, String name, boolean required, List<String> out) {
        if (v == null) {
            if (required) out.add(name + " is required, as an ISO date (yyyy-mm-dd)");
            return null;
        }
        if (!(v instanceof String s)) {
            out.add(name + " must be an ISO date (yyyy-mm-dd)");
            return null;
        }
        try {
            return LocalDate.parse(s);
        } catch (DateTimeParseException e) {
            out.add(name + " '" + s + "' is not an ISO date (yyyy-mm-dd)");
            return null;
        }
    }

    private static String sorted(Set<String> s) {
        return String.join(", ", new TreeSet<>(s));
    }
}
