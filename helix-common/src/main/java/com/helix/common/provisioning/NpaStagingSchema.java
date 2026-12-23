package com.helix.common.provisioning;

import com.helix.common.model.Enums.EclStage;
import com.helix.common.model.Enums.IracClass;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Theme Q (Q3): the {@code NPA_STAGING} rule pack, contract {@code helix.npa-staging/1}. It holds every staging cut
 * the ECL engine used to read from flat PROVISIONING keys, code literals and hard-codes: the IFRS 9 / Ind AS 109 stage
 * cuts, the IRAC classification cuts, the SMA buckets, the doubtful age bands and the restructure floor. IRAC
 * enablement, the rates, the overlay and the reported-provision policy stay in PROVISIONING.
 *
 * <p>Every key is required and there are no defaults: an absent, unknown or out-of-range key is a problem. The one
 * schema runs at draft (400), at sign-off (409) and in the engine ({@link #parse}).</p>
 */
public final class NpaStagingSchema {

    private NpaStagingSchema() {
    }

    public static final String TYPE = "NPA_STAGING";
    public static final String CONTRACT = "helix.npa-staging/1";

    /** The AAA..D master scale, best to worst. Keep in lock-step with portfolio-service {@code GradeLadder.GRADES}. */
    public static final List<String> MASTER_SCALE =
            List.of("AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D");

    private static final Set<String> TOP = Set.of("contract", "eclStaging", "irac", "sma", "restructure");
    private static final Set<String> ECL = Set.of("stage2Dpd", "stage3Dpd", "stage2Grades", "stage3Grades",
            "notchDowngradeStage2", "lifetimePdHorizonYears");
    private static final Set<String> IRAC = Set.of("substandardDpd", "doubtfulDpd", "lossGrades", "lossMinDpd",
            "doubtfulBands");
    private static final Set<String> BANDS = Set.of("d1MaxDpd", "d2MaxDpd");
    private static final Set<String> SMA = Set.of("enabled", "sma0MaxDpd", "sma1MaxDpd", "sma2MaxDpd");
    private static final Set<String> RESTRUCTURE = Set.of("holdMonths", "classificationFloor", "stageFloor",
            "daysPerMonth");

    public static boolean isNpaStaging(String type) {
        return TYPE.equalsIgnoreCase(type);
    }

    /** The parsed rules the engine computes on. Grade lists are upper case. */
    public record Rules(int stage2Dpd, int stage3Dpd, List<String> stage2Grades, List<String> stage3Grades,
                        int notchDowngradeStage2, int lifetimePdHorizonYears,
                        int substandardDpd, int doubtfulDpd, List<String> lossGrades, int lossMinDpd,
                        int d1MaxDpd, int d2MaxDpd,
                        boolean smaEnabled, int sma0MaxDpd, int sma1MaxDpd, int sma2MaxDpd,
                        int holdMonths, IracClass classificationFloor, EclStage stageFloor, int daysPerMonth) {
    }

    /** Every problem with the payload, in a stable order; empty when it passes. */
    public static List<String> problems(Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        read(payload, out);
        return out;
    }

    /** The rules, or an {@link IllegalArgumentException} naming every problem. */
    public static Rules parse(Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        Rules r = read(payload, out);
        if (!out.isEmpty() || r == null) {
            throw new IllegalArgumentException(String.join("; ", out.isEmpty() ? List.of("unreadable") : out));
        }
        return r;
    }

    private static Rules read(Map<String, Object> p, List<String> out) {
        if (p == null) {
            out.add("payload is required");
            return null;
        }
        unknown(p, TOP, "", out);
        if (!CONTRACT.equals(p.get("contract"))) out.add("contract must be '" + CONTRACT + "'");
        Map<String, Object> ecl = section(p, "eclStaging", ECL, out);
        Map<String, Object> irac = section(p, "irac", IRAC, out);
        Map<String, Object> sma = section(p, "sma", SMA, out);
        Map<String, Object> rs = section(p, "restructure", RESTRUCTURE, out);
        Map<String, Object> bands = irac == null ? null : section(irac, "doubtfulBands", BANDS, out, "irac.");

        Integer s2 = intOf(ecl, "eclStaging.stage2Dpd", out);
        Integer s3 = intOf(ecl, "eclStaging.stage3Dpd", out);
        List<String> g2 = grades(ecl, "eclStaging.stage2Grades", out);
        List<String> g3 = grades(ecl, "eclStaging.stage3Grades", out);
        Integer notch = intOf(ecl, "eclStaging.notchDowngradeStage2", out);
        Integer horizon = intOf(ecl, "eclStaging.lifetimePdHorizonYears", out);
        Integer sub = intOf(irac, "irac.substandardDpd", out);
        Integer dbt = intOf(irac, "irac.doubtfulDpd", out);
        List<String> lossG = grades(irac, "irac.lossGrades", out);
        Integer lossMin = intOf(irac, "irac.lossMinDpd", out);
        Integer d1 = intOf(bands, "irac.doubtfulBands.d1MaxDpd", out);
        Integer d2 = intOf(bands, "irac.doubtfulBands.d2MaxDpd", out);
        Boolean smaOn = bool(sma, "sma.enabled", out);
        Integer m0 = intOf(sma, "sma.sma0MaxDpd", out);
        Integer m1 = intOf(sma, "sma.sma1MaxDpd", out);
        Integer m2 = intOf(sma, "sma.sma2MaxDpd", out);
        Integer hold = intOf(rs, "restructure.holdMonths", out);
        IracClass floor = enumOf(rs, "restructure.classificationFloor", IracClass.class, out);
        EclStage stageFloor = enumOf(rs, "restructure.stageFloor", EclStage.class, out);
        Integer dpm = intOf(rs, "restructure.daysPerMonth", out);

        if (s2 != null && s3 != null && !(0 < s2 && s2 <= s3)) {
            out.add("eclStaging: 0 < stage2Dpd <= stage3Dpd is required (got " + s2 + " / " + s3 + ")");
        }
        if (g2 != null && g3 != null) {
            Set<String> both = new HashSet<>(g2);
            both.retainAll(g3);
            if (!both.isEmpty()) {
                out.add("eclStaging: stage2Grades and stage3Grades must be disjoint (both name "
                        + String.join(", ", new java.util.TreeSet<>(both)) + ")");
            }
        }
        if (notch != null && notch < 0) out.add("eclStaging.notchDowngradeStage2 must be 0 (off) or more");
        if (horizon != null && (horizon < 1 || horizon > 30)) {
            out.add("eclStaging.lifetimePdHorizonYears must be 1 to 30 (got " + horizon + ")");
        }
        if (sub != null && dbt != null && lossMin != null && !(sub < dbt && dbt <= lossMin)) {
            out.add("irac: substandardDpd < doubtfulDpd <= lossMinDpd is required (got " + sub + " / " + dbt
                    + " / " + lossMin + ")");
        }
        if (sub != null && sub <= 0) out.add("irac.substandardDpd must be above 0");
        if (dbt != null && d1 != null && d2 != null && !(dbt <= d1 && d1 < d2)) {
            out.add("irac.doubtfulBands: doubtfulDpd <= d1MaxDpd < d2MaxDpd is required (got " + dbt + " / " + d1
                    + " / " + d2 + ")");
        }
        if (m0 != null && m1 != null && m2 != null && sub != null && !(m0 < m1 && m1 < m2 && m2 <= sub)) {
            out.add("sma: sma0MaxDpd < sma1MaxDpd < sma2MaxDpd <= irac.substandardDpd is required (got " + m0
                    + " / " + m1 + " / " + m2 + " / " + sub + ")");
        }
        if (m0 != null && m0 < 1) out.add("sma.sma0MaxDpd must be 1 or more");
        if (hold != null && hold < 0) out.add("restructure.holdMonths must be 0 (no floor) or more");
        if (dpm != null && (dpm < 28 || dpm > 31)) {
            out.add("restructure.daysPerMonth must be 28 to 31 (got " + dpm + ")");
        }
        if (!out.isEmpty()) return null;
        return new Rules(s2, s3, g2, g3, notch, horizon, sub, dbt, lossG, lossMin, d1, d2,
                smaOn, m0, m1, m2, hold, floor, stageFloor, dpm);
    }

    private static Map<String, Object> section(Map<String, Object> parent, String key, Set<String> allowed,
                                               List<String> out) {
        return section(parent, key, allowed, out, "");
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> section(Map<String, Object> parent, String key, Set<String> allowed,
                                               List<String> out, String prefix) {
        Object v = parent.get(key);
        if (!(v instanceof Map<?, ?> m)) {
            out.add(prefix + key + " is required (an object)");
            return null;
        }
        Map<String, Object> s = new LinkedHashMap<>();
        m.forEach((k, x) -> s.put(String.valueOf(k), x));
        unknown(s, allowed, prefix + key + ".", out);
        return s;
    }

    private static void unknown(Map<String, Object> m, Set<String> allowed, String prefix, List<String> out) {
        m.keySet().stream().filter(k -> !allowed.contains(k)).sorted()
                .forEach(k -> out.add("unknown key " + prefix + k));
    }

    private static Integer intOf(Map<String, Object> s, String name, List<String> out) {
        if (s == null) return null;
        Object v = s.get(leaf(name));
        if (v instanceof Integer || v instanceof Long || v instanceof Short || v instanceof java.math.BigInteger) {
            long l = ((Number) v).longValue();
            if (l >= Integer.MIN_VALUE && l <= Integer.MAX_VALUE) return (int) l;
        }
        out.add(name + " is required (an integer)");
        return null;
    }

    private static Boolean bool(Map<String, Object> s, String name, List<String> out) {
        if (s == null) return null;
        Object v = s.get(leaf(name));
        if (v instanceof Boolean b) return b;
        out.add(name + " is required (true or false)");
        return null;
    }

    private static List<String> grades(Map<String, Object> s, String name, List<String> out) {
        if (s == null) return null;
        Object v = s.get(leaf(name));
        if (!(v instanceof List<?> l)) {
            out.add(name + " is required (a list of grades on " + String.join(", ", MASTER_SCALE) + ")");
            return null;
        }
        List<String> g = new ArrayList<>();
        boolean ok = true;
        for (Object x : l) {
            if (!(x instanceof String str) || !MASTER_SCALE.contains(str)) {
                out.add(name + ": '" + x + "' is not a grade on the master scale " + String.join(", ", MASTER_SCALE));
                ok = false;
            } else if (g.contains(str)) {
                out.add(name + ": '" + str + "' is listed twice");
                ok = false;
            } else {
                g.add(str);
            }
        }
        return ok ? List.copyOf(g) : null;
    }

    private static <E extends Enum<E>> E enumOf(Map<String, Object> s, String name, Class<E> type, List<String> out) {
        if (s == null) return null;
        Object v = s.get(leaf(name));
        if (v instanceof String str) {
            for (E e : type.getEnumConstants()) {
                if (e.name().equals(str)) return e;
            }
        }
        List<String> names = new ArrayList<>();
        for (E e : type.getEnumConstants()) names.add(e.name());
        out.add(name + " is required, exactly one of " + String.join(", ", names) + " (got '" + v + "')");
        return null;
    }

    private static String leaf(String name) {
        return name.substring(name.lastIndexOf('.') + 1);
    }

    /** The shipped values, as the IN-RBI seed and the engine's legacy keys hold them. */
    public static Map<String, Object> shipped(boolean smaEnabled, int restructureHoldMonths) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("contract", CONTRACT);
        p.put("eclStaging", ordered("stage2Dpd", 30, "stage3Dpd", 90, "stage2Grades", List.of("CCC", "CC", "C"),
                "stage3Grades", List.of("D"), "notchDowngradeStage2", 3, "lifetimePdHorizonYears", 3));
        p.put("irac", ordered("substandardDpd", 90, "doubtfulDpd", 365, "lossGrades", List.of("D"),
                "lossMinDpd", 365, "doubtfulBands", ordered("d1MaxDpd", 730, "d2MaxDpd", 1460)));
        p.put("sma", ordered("enabled", smaEnabled, "sma0MaxDpd", 30, "sma1MaxDpd", 60, "sma2MaxDpd", 90));
        p.put("restructure", ordered("holdMonths", restructureHoldMonths, "classificationFloor", "SUB_STANDARD",
                "stageFloor", "STAGE_2", "daysPerMonth", 30));
        return p;
    }

    private static Map<String, Object> ordered(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) m.put((String) kv[i], kv[i + 1]);
        return m;
    }

    /**
     * Q5 overlap guard: the flat PROVISIONING keys an NPA_STAGING pack supersedes. While one is in force for the
     * jurisdiction, a PROVISIONING version may not change any of them from the active PROVISIONING value.
     */
    public static final List<String> FLAT_PROVISIONING_KEYS = List.of("sicr_dpd_stage2", "sicr_dpd_stage3",
            "sicr_notch_downgrade_stage2", "irac_dpd_substandard", "irac_dpd_doubtful", "irac_doubtful_d1_max_dpd",
            "irac_doubtful_d2_max_dpd", "sma_enabled", "sma_0_max_dpd", "sma_1_max_dpd", "sma_2_max_dpd",
            "restructure_npa_hold_months", "restructure_classification_floor");

    /** The flat staging keys whose value differs between {@code candidate} and {@code active} (absent counts). */
    public static List<String> changedStagingKeys(Map<String, Object> candidate, Map<String, Object> active) {
        List<String> out = new ArrayList<>();
        for (String k : FLAT_PROVISIONING_KEYS) {
            Object a = candidate == null ? null : candidate.get(k);
            Object b = active == null ? null : active.get(k);
            boolean same = (a instanceof Number x && b instanceof Number y)
                    ? Double.compare(x.doubleValue(), y.doubleValue()) == 0 : java.util.Objects.equals(a, b);
            if (!same) out.add(k);
        }
        return out;
    }

    /** Upper-cases a grade for comparison; null stays empty. */
    public static String gradeKey(String grade) {
        return grade == null ? "" : grade.toUpperCase(Locale.ROOT);
    }
}
