package com.helix.common.charges;

import com.helix.common.policy.DealSelector;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * U2 lane e: the ONE schema of the governed {@code CHARGE_SCHEDULE} and {@code TAX_RATE} masters, run by config-service's
 * master gate at submit, bulk and approval and again by decision-service's charge engine on every read (an invalid
 * stored record is never computed with).
 *
 * <h2>TAX_RATE</h2>
 * Key = the tax code ({@code [A-Z][A-Z0-9_]{1,39}}, never {@value #TAX_EXEMPT}, which a charge schedule reserves);
 * the record may carry a jurisdiction.
 * <pre>{"label": "Goods and services tax", "rate": 0.18, "illustrative": true, "active": false}</pre>
 * {@code 0 <= rate < 1}. A rate change is a new version; there is no effective dating.
 *
 * <h2>CHARGE_SCHEDULE</h2>
 * Key = the charge code (same pattern); the record may carry a jurisdiction.
 * <pre>
 * {"label": "Processing fee", "basis": "FLAT" | "PERCENT_OF_LIMIT" | "SLAB", "frequency": "ONE_TIME",
 *  "currency": "INR",
 *  "amount": 25000,                         (FLAT only, above 0)
 *  "rate": 0.01,                            (PERCENT_OF_LIMIT only, 0 &lt; rate &lt;= 1)
 *                                           (U4c: PERCENT_OF_COVER too, with "guaranteeScheme": "&lt;scheme code&gt;":
 *                                            rate x the facility's guarantee cover of record under that scheme)
 *  "slabMode": "WHOLE_AMOUNT" | "MARGINAL", (SLAB only)
 *  "slabs": [{"upTo": 10000000, "rate": 0.01}, {"upTo": null, "amount": 50000}],   (SLAB only)
 *  "min": 5000, "max": 500000, "taxCode": "GST" | "EXEMPT", "waivable": false,
 *  "when": {"segments": ["MID_CORPORATE"], "facilityTypes": ["TERM_LOAN"]},
 *  "illustrative": true, "active": true}
 * </pre>
 * {@code amount}, {@code min}, {@code max}, every {@code upTo} and a slab {@code amount} are money in {@code currency}:
 * a money-bearing schedule (FLAT, SLAB, or one stating min / max) states its currency, and a charged value
 * ({@code amount}, {@code min}, {@code max}, a slab {@code amount}) has no more decimal places than that currency's
 * minor units ({@link #minorUnits}), so what was approved is what is charged, never rounded at read ({@code upTo} is a
 * comparison bound only and is not checked).
 * {@code taxCode} is required on every schedule: a TAX_RATE code, or the literal {@value #TAX_EXEMPT} for a charge
 * that carries no tax. An absent tax is never read as 0.
 * A facility amount equal to {@code upTo} falls in that slab; the last slab is open ({@code upTo: null}). A slab names
 * exactly one of {@code rate} (0 to 1) and {@code amount}; a MARGINAL slab names a rate. {@code when} narrows by
 * segment and facility type only: the jurisdiction is the record's own scope, and amount bands, schemes and sectors are
 * refused. {@code active: false} means not in force, everywhere.
 *
 * <p>Answers: 400 naming every problem at submit and bulk ({@link #validate}); 409 at approval
 * ({@link #validateAtApproval}: a record submitted under earlier rules that would fail now is never made ACTIVE); and
 * decision-service re-runs {@link #problems} on every record it reads (409 {@code CHARGE_MASTER_INVALID}).</p>
 */
public final class ChargeSchedulePolicy {

    public static final String SCHEDULE_TYPE = "CHARGE_SCHEDULE";
    public static final String TAX_TYPE = "TAX_RATE";
    /** The {@code taxCode} of a charge that carries no tax: tax 0 with basis EXEMPT. Never a TAX_RATE key. */
    public static final String TAX_EXEMPT = "EXEMPT";

    public static final Set<String> BASES = Set.of("FLAT", "PERCENT_OF_LIMIT", "SLAB", "PERCENT_OF_COVER");   // U4c: the cover
    public static final Set<String> FREQUENCIES = Set.of("ONE_TIME");
    public static final Set<String> SLAB_MODES = Set.of("WHOLE_AMOUNT", "MARGINAL");

    private static final Pattern CODE = Pattern.compile("[A-Z][A-Z0-9_]{1,39}");
    private static final Pattern CCY = Pattern.compile("[A-Z]{3}");
    private static final Pattern GUARANTEE_SCHEME_CODE = Pattern.compile("[A-Z][A-Z0-9_]{2,39}");   // U4c

    private static final Set<String> TAX_KEYS = Set.of("label", "rate", "illustrative", "active");
    private static final Set<String> SCHEDULE_KEYS = Set.of("label", "basis", "frequency", "currency", "amount", "rate",
            "slabMode", "slabs", "min", "max", "taxCode", "waivable", "when", "illustrative", "active",
            "guaranteeScheme");   // U4c: required with PERCENT_OF_COVER, refused with any other basis
    private static final Set<String> SLAB_KEYS = Set.of("upTo", "rate", "amount");
    /** The basis-specific fields: each basis needs its own and refuses the others'. */
    private static final Map<String, Set<String>> BASIS_FIELDS = Map.of(
            "FLAT", Set.of("amount"),
            "PERCENT_OF_LIMIT", Set.of("rate"),
            "SLAB", Set.of("slabMode", "slabs"),
            "PERCENT_OF_COVER", Set.of("rate"));   // U4c: rate x the facility's guarantee cover of record

    private ChargeSchedulePolicy() {
    }

    /** True for the two types this class owns. */
    public static boolean owns(String masterType) {
        return masterType != null && (SCHEDULE_TYPE.equalsIgnoreCase(masterType) || TAX_TYPE.equalsIgnoreCase(masterType));
    }

    /** The master gate's one line: a no-op for any other type, 400 naming every problem for these two. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (!owns(masterType)) return;
        List<String> p = problems(masterType, recordKey, payload);
        if (p.isEmpty()) return;
        throw ApiException.badRequest(masterType.toUpperCase() + " '" + recordKey + "': " + HumanText.list(p));
    }

    /**
     * The checker's gate (MasterController.approve, before the shared gate): a record of either type that does not pass
     * the schema NOW is 409 naming every problem, and nothing is approved. A no-op for any other type.
     */
    public static void validateAtApproval(String masterType, String recordKey, Map<String, Object> payload) {
        if (!owns(masterType)) return;
        List<String> p = problems(masterType, recordKey, payload);
        if (p.isEmpty()) return;
        throw ApiException.conflict("CHARGE_MASTER_INVALID: the pending " + masterType.toUpperCase() + " record '"
                + recordKey + "' does not pass its schema (" + HumanText.list(p) + "), so it cannot be approved");
    }

    /**
     * The minor units of an ISO 4217 currency, from the JDK's ISO 4217 table (the table decision-service's
     * {@code RepaymentScheduleEngine.minorUnits} reads); null when the currency is unknown or states none (XXX).
     */
    public static Integer minorUnits(String currency) {
        if (currency == null || currency.isBlank()) return null;
        try {
            int d = java.util.Currency.getInstance(currency.strip().toUpperCase(java.util.Locale.ROOT))
                    .getDefaultFractionDigits();
            return d < 0 ? null : d;
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    /** The plain-language problems with a record of either type (empty = usable). */
    public static List<String> problems(String masterType, String recordKey, Map<String, Object> payload) {
        if (!owns(masterType)) return List.of();
        return SCHEDULE_TYPE.equalsIgnoreCase(masterType) ? scheduleProblems(recordKey, payload)
                : taxProblems(recordKey, payload);
    }

    /** Whether a record is in force: {@code active: false} means not, everywhere (absent = in force). */
    public static boolean inForce(Map<String, Object> payload) {
        return payload != null && !Boolean.FALSE.equals(payload.get("active"));
    }

    // ------------------------------------------------------------------ TAX_RATE

    static List<String> taxProblems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        key(recordKey, "tax code", out);
        if (TAX_EXEMPT.equals(recordKey)) {
            out.add("the tax code " + TAX_EXEMPT + " is reserved: on a charge schedule it means the charge carries no"
                    + " tax, so no TAX_RATE may be keyed " + TAX_EXEMPT);
        }
        if (payload == null) {
            out.add("the payload is required");
            return out;
        }
        unknown(payload.keySet(), TAX_KEYS, "", "a tax rate field", out);
        label(payload, out);
        BigDecimal rate = decimal(payload, "rate", out, true);
        if (rate != null && (rate.signum() < 0 || rate.compareTo(BigDecimal.ONE) >= 0)) {
            out.add("rate must be at least 0 and below 1 (a decimal rate: 0.18 is 18%)");
        }
        flags(payload, out);
        return out;
    }

    // ------------------------------------------------------------------ CHARGE_SCHEDULE

    static List<String> scheduleProblems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        key(recordKey, "charge code", out);
        if (payload == null) {
            out.add("the payload is required");
            return out;
        }
        unknown(payload.keySet(), SCHEDULE_KEYS, "", "a charge schedule field", out);
        label(payload, out);
        flags(payload, out);
        if (payload.containsKey("waivable") && !(payload.get("waivable") instanceof Boolean)) {
            out.add("waivable must be true or false");
        }

        Object freq = payload.get("frequency");
        if (freq == null) {
            out.add("frequency is required (ONE_TIME)");
        } else if (!FREQUENCIES.contains(String.valueOf(freq))) {
            out.add("frequency '" + freq + "' is not supported: only ONE_TIME is built (a recurring charge is a"
                    + " follow-up)");
        }

        Object currencyRaw = payload.get("currency");
        String currency = null;
        if (currencyRaw != null) {
            if (currencyRaw instanceof String s && CCY.matcher(s).matches()) currency = s;
            else out.add("currency must be a three-letter ISO 4217 code in capitals");
        }

        String basis = payload.get("basis") == null ? null : String.valueOf(payload.get("basis"));
        if (basis == null) {
            out.add("basis is required (one of " + sorted(BASES) + ")");
        } else if (!BASES.contains(basis)) {
            out.add("basis '" + basis + "' is not one of " + sorted(BASES));
            basis = null;
        }

        boolean money = false;   // whether any money value is stated (then a currency is required)
        List<Map.Entry<String, BigDecimal>> charged = new ArrayList<>();   // the values checked against minor units
        if (basis != null) {
            for (Map.Entry<String, Set<String>> e : BASIS_FIELDS.entrySet().stream()
                    .sorted(Map.Entry.comparingByKey()).toList()) {
                for (String f : new TreeSet<>(e.getValue())) {
                    boolean own = e.getKey().equals(basis);
                    if (own && !payload.containsKey(f)) out.add(f + " is required for basis " + basis);
                    // U4c: a field shared by two bases (rate) is refused only when the schedule's OWN basis does not
                    // list it; the refusal stays one line per owning basis.
                    boolean ownLists = BASIS_FIELDS.getOrDefault(basis, Set.of()).contains(f);
                    if (!own && !ownLists && payload.containsKey(f)) {
                        out.add(f + " belongs to basis " + e.getKey() + " and may not be stated for basis " + basis);
                    }
                }
            }
            switch (basis) {
                case "FLAT" -> {
                    if (payload.containsKey("amount")) {
                        BigDecimal a = decimal(payload, "amount", out, true);
                        money = true;
                        if (a != null && a.signum() <= 0) out.add("amount must be above 0");
                        if (a != null) charged.add(Map.entry("amount", a));
                    }
                }
                case "PERCENT_OF_LIMIT", "PERCENT_OF_COVER" -> {
                    if (payload.containsKey("rate")) {
                        BigDecimal r = decimal(payload, "rate", out, true);
                        if (r != null && (r.signum() <= 0 || r.compareTo(BigDecimal.ONE) > 0)) {
                            out.add("rate must be above 0 and at most 1 (a decimal rate: 0.01 is 1%)");
                        }
                    }
                }
                default -> {
                    slabProblems(payload, out, charged);
                    money = true;   // a SLAB schedule is money-bearing, whatever its slabs state
                }
            }
        }

        // U4c: the scheme whose cover a PERCENT_OF_COVER schedule charges on (the charge is the schedule's, never the
        // scheme's); refused on any other basis.
        if ("PERCENT_OF_COVER".equals(basis)) {
            Object gs = payload.get("guaranteeScheme");
            if (gs == null) {
                out.add("guaranteeScheme is required for basis PERCENT_OF_COVER: the GUARANTEE_SCHEME whose cover is "
                        + "charged");
            } else if (!(gs instanceof String gss) || !GUARANTEE_SCHEME_CODE.matcher(gss).matches()) {
                out.add("guaranteeScheme must be a GUARANTEE_SCHEME code ([A-Z][A-Z0-9_]{2,39})");
            }
        } else if (basis != null && payload.containsKey("guaranteeScheme")) {
            out.add("guaranteeScheme belongs to basis PERCENT_OF_COVER and may not be stated for basis " + basis);
        }

        BigDecimal min = null, max = null;
        if (payload.containsKey("min")) {
            min = decimal(payload, "min", out, true);
            money = true;
            if (min != null && min.signum() < 0) out.add("min must not be below 0");
            if (min != null) charged.add(Map.entry("min", min));
        }
        if (payload.containsKey("max")) {
            max = decimal(payload, "max", out, true);
            money = true;
            if (max != null && max.signum() < 0) out.add("max must not be below 0");
            if (max != null) charged.add(Map.entry("max", max));
        }
        if (min != null && max != null && min.compareTo(max) > 0) {
            out.add("min (" + min.toPlainString() + ") is above max (" + max.toPlainString() + ")");
        }
        if (money && currency == null && currencyRaw == null) {
            out.add("currency is required: a FLAT or SLAB schedule, or one stating min or max, is money-bearing, and"
                    + " money is never stated without its currency");
        }
        Integer minor = minorUnits(currency);
        if (minor != null) {
            for (Map.Entry<String, BigDecimal> e : charged) {
                if (e.getValue().stripTrailingZeros().scale() > minor) {
                    out.add(e.getKey() + " (" + e.getValue().toPlainString() + ") has more decimal places than "
                            + currency + " allows (" + minor + "): a charge is stated in the currency's minor units, so"
                            + " what is approved is what is charged");
                }
            }
        }

        if (!payload.containsKey("taxCode") || payload.get("taxCode") == null) {
            out.add("taxCode is required: a TAX_RATE code, or " + TAX_EXEMPT + " for a charge that carries no tax (an"
                    + " absent tax is never read as 0)");
        } else {
            Object t = payload.get("taxCode");
            if (!(t instanceof String s) || !CODE.matcher(s).matches()) {
                out.add("taxCode must be a TAX_RATE code ([A-Z][A-Z0-9_]{1,39}) or " + TAX_EXEMPT);
            }
        }

        if (payload.containsKey("when")) {
            Object when = payload.get("when");
            if (when == null) {
                out.add("when must be an object, or absent");
            } else {
                out.addAll(DealSelector.closedProblems(when, "when"));
                if (when instanceof Map<?, ?> m) {
                    Set<String> allowed = new LinkedHashSet<>();
                    allowed.addAll(DealSelector.spellings("segments"));
                    allowed.addAll(DealSelector.spellings("facilityTypes"));
                    for (Object k : m.keySet()) {
                        String key = String.valueOf(k);
                        if (DealSelector.keys().contains(key) && !allowed.contains(key)) {
                            out.add("when." + key + " is not allowed: a charge schedule narrows by segment and facility"
                                    + " type only (the jurisdiction is the record's own scope; amount bands, schemes"
                                    + " and sectors are refused)");
                        }
                    }
                }
            }
        }
        return out;
    }

    /** The SLAB basis's checks; each slab amount goes on {@code charged} (checked against the minor units). */
    private static void slabProblems(Map<String, Object> payload, List<String> out,
                                     List<Map.Entry<String, BigDecimal>> charged) {
        String mode = payload.get("slabMode") == null ? null : String.valueOf(payload.get("slabMode"));
        if (payload.containsKey("slabMode") && (mode == null || !SLAB_MODES.contains(mode))) {
            out.add("slabMode '" + mode + "' is not one of " + sorted(SLAB_MODES));
            mode = null;
        }
        if (!payload.containsKey("slabs")) return;
        if (!(payload.get("slabs") instanceof List<?> slabs) || slabs.isEmpty()) {
            out.add("slabs must be a non-empty list");
            return;
        }
        BigDecimal previous = null;
        for (int i = 0; i < slabs.size(); i++) {
            String at = "slabs[" + i + "]";
            if (!(slabs.get(i) instanceof Map<?, ?> raw)) {
                out.add(at + " must be an object");
                continue;
            }
            @SuppressWarnings("unchecked")
            Map<String, Object> s = (Map<String, Object>) raw;
            unknown(s.keySet(), SLAB_KEYS, at + ".", "a slab field", out);
            boolean last = i == slabs.size() - 1;
            if (!s.containsKey("upTo")) {
                out.add(at + ".upTo is required (a money bound, or null on the last, open slab)");
            } else if (s.get("upTo") == null) {
                if (!last) out.add(at + ".upTo is null, so it is open, but only the last slab may be open");
            } else {
                BigDecimal up = decimal(s, "upTo", out, true, at + ".upTo");
                if (up != null) {
                    if (up.signum() <= 0) out.add(at + ".upTo must be above 0");
                    if (previous != null && up.compareTo(previous) <= 0) {
                        out.add("slabs must be strictly ascending: " + at + ".upTo (" + up.toPlainString()
                                + ") is not above the slab before it (" + previous.toPlainString() + ")");
                    }
                    previous = up;
                }
                if (last) out.add("the last slab must be open (upTo: null), so that every amount falls in a slab");
            }
            boolean hasRate = s.containsKey("rate"), hasAmount = s.containsKey("amount");
            if (hasRate == hasAmount) {
                out.add(at + " must name exactly one of rate and amount");
            }
            if (hasRate) {
                BigDecimal r = decimal(s, "rate", out, true, at + ".rate");
                if (r != null && (r.signum() < 0 || r.compareTo(BigDecimal.ONE) > 0)) {
                    out.add(at + ".rate must be between 0 and 1 (a decimal rate)");
                }
            }
            if (hasAmount) {
                BigDecimal a = decimal(s, "amount", out, true, at + ".amount");
                if (a != null && a.signum() < 0) out.add(at + ".amount must not be below 0");
                if (a != null) charged.add(Map.entry(at + ".amount", a));
                if ("MARGINAL".equals(mode)) {
                    out.add(at + ".amount is not allowed in MARGINAL mode: a marginal slab charges a rate on the part"
                            + " of the amount inside it");
                }
            }
        }
    }

    // ------------------------------------------------------------------ helpers

    private static void key(String recordKey, String what, List<String> out) {
        if (recordKey == null || !CODE.matcher(recordKey).matches()) {
            out.add("the record key is the " + what + ": a capital letter, then 1 to 39 capitals, digits or"
                    + " underscores");
        }
    }

    private static void label(Map<String, Object> payload, List<String> out) {
        if (!(payload.get("label") instanceof String s) || s.isBlank()) out.add("label is required, as text");
    }

    private static void flags(Map<String, Object> payload, List<String> out) {
        for (String f : List.of("illustrative", "active")) {
            if (payload.containsKey(f) && !(payload.get(f) instanceof Boolean)) out.add(f + " must be true or false");
        }
    }

    private static void unknown(Set<?> keys, Set<String> allowed, String prefix, String what, List<String> out) {
        for (Object k : keys) {
            if (!allowed.contains(String.valueOf(k))) {
                out.add("'" + prefix + k + "' is not " + what + " (allowed: " + sorted(allowed) + ")");
            }
        }
    }

    private static BigDecimal decimal(Map<String, Object> m, String key, List<String> out, boolean required) {
        return decimal(m, key, out, required, key);
    }

    private static BigDecimal decimal(Map<String, Object> m, String key, List<String> out, boolean required,
                                      String name) {
        Object v = m.get(key);
        if (v == null) {
            if (required) out.add(name + " is required, as a number");
            return null;
        }
        if (!(v instanceof Number n)) {
            out.add(name + " must be a number");
            return null;
        }
        try {
            BigDecimal d = new BigDecimal(String.valueOf(n));
            return d;
        } catch (NumberFormatException e) {
            out.add(name + " must be a finite number");
            return null;
        }
    }

    /** The number as a BigDecimal, read from its decimal text (never through a binary double's expansion). */
    public static BigDecimal money(Object v) {
        if (v == null) return null;
        return new BigDecimal(String.valueOf(v));
    }

    private static String sorted(Set<String> s) {
        return String.join(", ", new TreeSet<>(s));
    }
}
