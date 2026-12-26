package com.helix.common.facility;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Theme Q (servicing): the ONE schema of the governed {@code SERVICING_POLICY} master — run by config-service's master
 * gate at submit, bulk and approval (400), and again by decision-service every time it reads the record (409, so an
 * invalid stored record is never used). One record, key {@code DEFAULT}, for every jurisdiction.
 *
 * <pre>
 * {
 *   "schedule":     {"methods": ["EMI", "EQUAL_PRINCIPAL", "BULLET"], "frequencies": ["MONTHLY", "QUARTERLY"],
 *                    "maxTenorMonths": 360, "maxMoratoriumMonths": 24},
 *   "deferral":     {"enabled": false, "maxInstalments": 6, "recovery": ["SPREAD", "END"]},
 *   "postponement": {"enabled": false, "maxMonths": 12},
 *   "settlement":   {"enabled": false, "waivable": ["ACCRUED_INTEREST", "PREPAYMENT_FEE"]},
 *   "quote":        {"dayCountBasis": 365, "prepaymentFeeRate": 0.0, "maxSettlementDays": 7},
 *   "illustrative": true, "note": "..."
 * }
 * </pre>
 *
 * Every level has closed keys (an unknown key is refused, naming it). A servicing amendment type may be switched ON
 * only once its implementation has landed ({@link #BUILT_TYPES}): any other {@code enabled: true} is refused
 * {@code SERVICING_TYPE_NOT_BUILT}, so no switch can be turned on ahead of its safety net.
 */
public final class ServicingPolicy {

    public static final String TYPE = "SERVICING_POLICY";
    public static final String RECORD_KEY = "DEFAULT";

    /** The amendment types whose implementation (guards, routing, schedule / quote handling) has landed. */
    public static final Set<String> BUILT_TYPES = Set.of("SETTLEMENT", "DEFERRAL", "POSTPONEMENT");

    public static final Set<String> METHODS = Set.of("EMI", "EQUAL_PRINCIPAL", "BULLET");
    public static final Set<String> FREQUENCIES = Set.of("MONTHLY", "QUARTERLY");
    public static final Set<String> RECOVERY = Set.of("SPREAD", "END");
    public static final Set<String> WAIVABLE = Set.of("ACCRUED_INTEREST", "PREPAYMENT_FEE");

    private static final Set<String> TOP = Set.of("schedule", "deferral", "postponement", "settlement", "quote",
            "illustrative", "note");
    private static final Map<String, Set<String>> SECTION_KEYS = Map.of(
            "schedule", Set.of("methods", "frequencies", "maxTenorMonths", "maxMoratoriumMonths"),
            "deferral", Set.of("enabled", "maxInstalments", "recovery"),
            "postponement", Set.of("enabled", "maxMonths"),
            "settlement", Set.of("enabled", "waivable"),
            "quote", Set.of("dayCountBasis", "prepaymentFeeRate", "maxSettlementDays"));
    /** The amendment type each switchable section enables. */
    private static final Map<String, String> SECTION_TYPE = Map.of(
            "deferral", "DEFERRAL", "postponement", "POSTPONEMENT", "settlement", "SETTLEMENT");

    private ServicingPolicy() {
    }

    /** The typed view decision-service works from (only after {@link #problems} is empty). */
    public record Policy(Set<String> methods, Set<String> frequencies, int maxTenorMonths, int maxMoratoriumMonths,
                         boolean deferralEnabled, int deferralMaxInstalments, Set<String> deferralRecovery,
                         boolean postponementEnabled, int postponementMaxMonths,
                         boolean settlementEnabled, Set<String> waivable,
                         int dayCountBasis, BigDecimal prepaymentFeeRate, int maxSettlementDays) {

        public boolean enabled(String amendmentType) {
            return switch (amendmentType == null ? "" : amendmentType) {
                case "DEFERRAL" -> deferralEnabled;
                case "POSTPONEMENT" -> postponementEnabled;
                case "SETTLEMENT" -> settlementEnabled;
                default -> false;
            };
        }
    }

    /** The master gate's one line: a no-op for any other master type, 400 naming every problem for this one. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (p.isEmpty()) return;
        boolean notBuilt = p.stream().anyMatch(s -> s.startsWith("SERVICING_TYPE_NOT_BUILT"));
        throw ApiException.badRequest((notBuilt ? "SERVICING_TYPE_NOT_BUILT: " : "") + TYPE + " '" + recordKey
                + "': " + HumanText.list(p));
    }

    /** The plain-language problems with a record (empty = usable). */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (recordKey == null || !RECORD_KEY.equals(recordKey.strip())) {
            out.add("the record key must be " + RECORD_KEY + " (one servicing policy for every jurisdiction)");
        }
        if (payload == null) {
            out.add("the payload is required");
            return out;
        }
        for (String k : payload.keySet()) {
            if (!TOP.contains(k)) out.add("'" + k + "' is not a servicing policy field (allowed: " + sorted(TOP) + ")");
        }
        if (payload.get("illustrative") != null && !(payload.get("illustrative") instanceof Boolean)) {
            out.add("illustrative must be true or false");
        }
        if (payload.get("note") != null && !(payload.get("note") instanceof String)) out.add("note must be text");
        Map<String, Object> sections = new LinkedHashMap<>();
        for (String s : SECTION_KEYS.keySet().stream().sorted().toList()) {
            Object v = payload.get(s);
            if (!(v instanceof Map<?, ?> m)) {
                out.add(s + " is required, as an object");
                continue;
            }
            for (Object k : m.keySet()) {
                if (!SECTION_KEYS.get(s).contains(String.valueOf(k))) {
                    out.add(s + "." + k + " is not a field (allowed: " + sorted(SECTION_KEYS.get(s)) + ")");
                }
            }
            sections.put(s, m);
        }
        if (sections.get("schedule") instanceof Map<?, ?> sch) {
            subset(sch.get("methods"), METHODS, "schedule.methods", out);
            subset(sch.get("frequencies"), FREQUENCIES, "schedule.frequencies", out);
            Integer tenor = integer(sch.get("maxTenorMonths"), "schedule.maxTenorMonths", 1, 480, out);
            Integer mor = integer(sch.get("maxMoratoriumMonths"), "schedule.maxMoratoriumMonths", 0, 60, out);
            if (tenor != null && mor != null && mor >= tenor) {
                out.add("schedule.maxMoratoriumMonths (" + mor + ") must be below schedule.maxTenorMonths (" + tenor + ")");
            }
        }
        if (sections.get("deferral") instanceof Map<?, ?> d) {
            bool(d.get("enabled"), "deferral.enabled", out);
            integer(d.get("maxInstalments"), "deferral.maxInstalments", 1, 24, out);
            subset(d.get("recovery"), RECOVERY, "deferral.recovery", out);
        }
        if (sections.get("postponement") instanceof Map<?, ?> p) {
            bool(p.get("enabled"), "postponement.enabled", out);
            integer(p.get("maxMonths"), "postponement.maxMonths", 1, 36, out);
        }
        if (sections.get("settlement") instanceof Map<?, ?> st) {
            bool(st.get("enabled"), "settlement.enabled", out);
            // An empty list is allowed (nothing waivable); every element named must be a waivable component.
            if (!(st.get("waivable") instanceof List<?> w)) {
                out.add("settlement.waivable must be a list (of " + sorted(WAIVABLE) + ")");
            } else {
                for (Object x : w) {
                    String v = String.valueOf(x);
                    if ("PRINCIPAL".equals(v)) {
                        out.add("settlement.waivable may not name PRINCIPAL: a principal concession is a collections"
                                + " write-off, never a settlement");
                    } else if (!WAIVABLE.contains(v)) {
                        out.add("settlement.waivable '" + v + "' is not waivable (allowed: " + sorted(WAIVABLE) + ")");
                    }
                }
            }
        }
        if (sections.get("quote") instanceof Map<?, ?> q) {
            Integer basis = integer(q.get("dayCountBasis"), "quote.dayCountBasis", 360, 365, out);
            if (basis != null && basis != 360 && basis != 365) out.add("quote.dayCountBasis must be 360 or 365");
            BigDecimal fee = decimal(q.get("prepaymentFeeRate"), "quote.prepaymentFeeRate", out);
            if (fee != null && (fee.signum() < 0 || fee.compareTo(new BigDecimal("0.10")) > 0)) {
                out.add("quote.prepaymentFeeRate must be between 0 and 0.10 (a decimal rate)");
            }
            integer(q.get("maxSettlementDays"), "quote.maxSettlementDays", 1, 30, out);
        }
        for (Map.Entry<String, String> e : SECTION_TYPE.entrySet().stream().sorted(Map.Entry.comparingByKey()).toList()) {
            if (sections.get(e.getKey()) instanceof Map<?, ?> m && Boolean.TRUE.equals(m.get("enabled"))
                    && !BUILT_TYPES.contains(e.getValue())) {
                out.add("SERVICING_TYPE_NOT_BUILT: " + e.getKey() + ".enabled may not be true — the " + e.getValue()
                        + " servicing amendment is not built in this release, so it cannot be switched on");
            }
        }
        return out;
    }

    /** The typed policy; call only after {@link #problems} answered empty. */
    @SuppressWarnings("unchecked")
    public static Policy parse(Map<String, Object> payload) {
        Map<String, Object> s = (Map<String, Object>) payload.get("schedule");
        Map<String, Object> d = (Map<String, Object>) payload.get("deferral");
        Map<String, Object> p = (Map<String, Object>) payload.get("postponement");
        Map<String, Object> st = (Map<String, Object>) payload.get("settlement");
        Map<String, Object> q = (Map<String, Object>) payload.get("quote");
        return new Policy(strings(s.get("methods")), strings(s.get("frequencies")),
                ((Number) s.get("maxTenorMonths")).intValue(), ((Number) s.get("maxMoratoriumMonths")).intValue(),
                Boolean.TRUE.equals(d.get("enabled")), ((Number) d.get("maxInstalments")).intValue(),
                strings(d.get("recovery")),
                Boolean.TRUE.equals(p.get("enabled")), ((Number) p.get("maxMonths")).intValue(),
                Boolean.TRUE.equals(st.get("enabled")), strings(st.get("waivable")),
                ((Number) q.get("dayCountBasis")).intValue(), new BigDecimal(String.valueOf(q.get("prepaymentFeeRate"))),
                ((Number) q.get("maxSettlementDays")).intValue());
    }

    /** The shipped, ILLUSTRATIVE record: every servicing amendment type disabled. */
    public static Map<String, Object> seed() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("schedule", map("methods", List.of("EMI", "EQUAL_PRINCIPAL", "BULLET"),
                "frequencies", List.of("MONTHLY", "QUARTERLY"), "maxTenorMonths", 360, "maxMoratoriumMonths", 24));
        m.put("deferral", map("enabled", false, "maxInstalments", 6, "recovery", List.of("SPREAD", "END")));
        m.put("postponement", map("enabled", false, "maxMonths", 12));
        m.put("settlement", map("enabled", false, "waivable", List.of("ACCRUED_INTEREST", "PREPAYMENT_FEE")));
        m.put("quote", map("dayCountBasis", 365, "prepaymentFeeRate", 0.0, "maxSettlementDays", 7));
        m.put("illustrative", true);
        m.put("note", "Illustrative servicing policy: every servicing amendment type ships disabled until the bank"
                + " enables it through maker-checker.");
        return m;
    }

    // ------------------------------------------------------------------ helpers

    private static void subset(Object v, Set<String> allowed, String at, List<String> out) {
        if (!(v instanceof List<?> l) || l.isEmpty()) {
            out.add(at + " must be a non-empty list (of " + sorted(allowed) + ")");
            return;
        }
        Set<String> seen = new TreeSet<>();
        for (Object x : l) {
            String s = String.valueOf(x);
            if (!allowed.contains(s)) out.add(at + " '" + s + "' is not allowed (allowed: " + sorted(allowed) + ")");
            else if (!seen.add(s)) out.add(at + " names '" + s + "' twice");
        }
    }

    private static Integer integer(Object v, String at, int min, int max, List<String> out) {
        if (!(v instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue())) {
            out.add(at + " must be a whole number from " + min + " to " + max);
            return null;
        }
        int i = n.intValue();
        if (i < min || i > max) {
            out.add(at + " must be from " + min + " to " + max + " (was " + i + ")");
            return null;
        }
        return i;
    }

    private static BigDecimal decimal(Object v, String at, List<String> out) {
        if (!(v instanceof Number n)) {
            out.add(at + " must be a number");
            return null;
        }
        return new BigDecimal(n.toString());
    }

    private static void bool(Object v, String at, List<String> out) {
        if (!(v instanceof Boolean)) out.add(at + " must be true or false");
    }

    private static Set<String> strings(Object v) {
        Set<String> out = new java.util.LinkedHashSet<>();
        if (v instanceof List<?> l) for (Object x : l) out.add(String.valueOf(x).toUpperCase(Locale.ROOT));
        return out;
    }

    private static String sorted(Set<String> s) {
        return String.join(", ", new TreeSet<>(s));
    }

    private static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) m.put((String) kv[i], kv[i + 1]);
        return m;
    }
}
