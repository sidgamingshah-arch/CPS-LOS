package com.helix.common.facility;

import com.helix.common.charges.ChargeSchedulePolicy;
import com.helix.common.policy.DealSelector;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * U4 lane c: the ONE schema of the governed {@code GUARANTEE_SCHEME} master, run by config-service's master gate at
 * submit, bulk and approval (400) and again by origination every time it reads a record (409
 * {@code GUARANTEE_SCHEME_INVALID}: a stored record that fails NOW is held, never used).
 *
 * <p>Key = the scheme code ({@code [A-Z][A-Z0-9_]{2,39}}). A record may be global or carry a jurisdiction; a reader
 * prefers the deal jurisdiction's record over a global one of the same key.</p>
 * <pre>
 * {"label": "...", "guarantor": "the guaranteeing institution, as text",
 *  "coverPct": 0.75,                                  (0 &lt; coverPct &lt;= 1, at most four decimals)
 *  "cap": {"amount": 10000000, "currency": "INR"},    (optional; the amount within the currency's minor units)
 *  "feeChargeCode": "GUARANTEE_FEE",                  (optional; a CHARGE_SCHEDULE code, shape only)
 *  "eligibility": {"segments": [...], "facilityTypes": [...], "minAmount": 1, "maxAmount": 2, "amountCurrency": "INR"},
 *  "effectiveFrom": "2027-01-01", "effectiveTo": "2027-12-31",
 *  "illustrative": true, "active": false}
 * </pre>
 * The payload is closed. {@code eligibility} is the one {@link DealSelector}, closed; its jurisdiction keys and the
 * org keys are refused (the record's own scope is the jurisdiction) and an amount band names its currency (nothing is
 * converted). A scheme holds no fee figure: the fee is the CHARGE_SCHEDULE's. A guarantor is an institution's name,
 * never a counterparty link and never a person.
 */
public final class GuaranteeSchemePolicy {

    public static final String TYPE = "GUARANTEE_SCHEME";

    private static final Pattern KEY = Pattern.compile("[A-Z][A-Z0-9_]{2,39}");
    private static final Pattern CHARGE_CODE = Pattern.compile("[A-Z][A-Z0-9_]{1,39}");
    private static final Pattern CCY = Pattern.compile("[A-Z]{3}");
    private static final Set<String> KEYS = Set.of("label", "guarantor", "coverPct", "cap", "feeChargeCode",
            "eligibility", "effectiveFrom", "effectiveTo", "illustrative", "active");
    private static final Set<String> CAP_KEYS = Set.of("amount", "currency");
    private static final int MAX_TEXT = 200;

    private GuaranteeSchemePolicy() {
    }

    /** The master gate's one line: a no-op for any other master type, 400 naming every problem for this one. */
    public static void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        List<String> p = problems(recordKey, payload);
        if (p.isEmpty()) return;
        throw ApiException.badRequest(TYPE + " '" + recordKey + "': " + HumanText.list(p));
    }

    /** The plain-language problems with a record (empty = usable). */
    public static List<String> problems(String recordKey, Map<String, Object> payload) {
        List<String> out = new ArrayList<>();
        if (recordKey == null || !KEY.matcher(recordKey).matches()) {
            out.add("the record key is the scheme code: a capital letter, then 2 to 39 capitals, digits or underscores");
        }
        if (payload == null) {
            out.add("the payload is required");
            return out;
        }
        for (String k : new TreeSet<>(payload.keySet())) {
            if (!KEYS.contains(k)) out.add("'" + k + "' is not a guarantee scheme field (allowed: " + sorted(KEYS) + ")");
        }
        text(payload, "label", out);
        text(payload, "guarantor", out);

        Object cp = payload.get("coverPct");
        if (!(cp instanceof Number n)) {
            out.add("coverPct is required, as a number above 0 and at most 1 (0.75 is 75%)");
        } else {
            BigDecimal d = decimal(n);
            if (d == null) {
                out.add("coverPct must be a finite number");
            } else {
                if (d.signum() <= 0 || d.compareTo(BigDecimal.ONE) > 0) {
                    out.add("coverPct must be above 0 and at most 1 (was " + d.toPlainString() + ")");
                }
                if (d.stripTrailingZeros().scale() > 4) {
                    out.add("coverPct (" + d.toPlainString() + ") is stated to more than four decimals");
                }
            }
        }

        if (payload.containsKey("cap")) {
            Object cap = payload.get("cap");
            if (!(cap instanceof Map<?, ?> m)) {
                out.add("cap must be an object {amount, currency}, or absent");
            } else {
                for (Object k : new TreeSet<>(m.keySet().stream().map(String::valueOf).toList())) {
                    if (!CAP_KEYS.contains(String.valueOf(k))) {
                        out.add("cap." + k + " is not a field (allowed: " + sorted(CAP_KEYS) + ")");
                    }
                }
                Object cur = m.get("currency");
                String currency = cur instanceof String s && CCY.matcher(s).matches() ? s : null;
                if (currency == null) {
                    out.add("cap.currency is required: a three-letter ISO 4217 code in capitals (money is never stated"
                            + " without its currency)");
                } else if (ChargeSchedulePolicy.minorUnits(currency) == null) {
                    out.add("cap.currency " + currency + " is not an ISO 4217 currency with minor units");
                }
                Object amt = m.get("amount");
                BigDecimal a = amt instanceof Number an ? decimal(an) : null;
                if (a == null) {
                    out.add("cap.amount is required, as a number above 0");
                } else {
                    if (a.signum() <= 0) out.add("cap.amount must be above 0");
                    Integer minor = ChargeSchedulePolicy.minorUnits(currency);
                    if (minor != null && a.stripTrailingZeros().scale() > minor) {
                        out.add("cap.amount (" + a.toPlainString() + ") has more decimal places than " + currency
                                + " allows (" + minor + ")");
                    }
                }
            }
        }

        if (payload.containsKey("feeChargeCode")) {
            Object f = payload.get("feeChargeCode");
            if (!(f instanceof String s) || !CHARGE_CODE.matcher(s).matches()) {
                out.add("feeChargeCode must be a CHARGE_SCHEDULE code ([A-Z][A-Z0-9_]{1,39}); the fee itself is the"
                        + " charge schedule's, never the scheme's");
            }
        }

        if (payload.containsKey("eligibility")) {
            Object e = payload.get("eligibility");
            if (e == null) {
                out.add("eligibility must be an object, or absent");
            } else {
                out.addAll(DealSelector.closedProblems(e, "eligibility"));
                if (e instanceof Map<?, ?> m) {
                    for (String k : DealSelector.spellings("jurisdictions")) {
                        if (m.containsKey(k)) {
                            out.add("eligibility." + k + " is not allowed: the jurisdiction is the record's own scope"
                                    + " (author a record for that jurisdiction)");
                        }
                    }
                    boolean band = m.containsKey("minAmount") || m.containsKey("min_amount_band")
                            || m.containsKey("maxAmount") || m.containsKey("max_amount_band");
                    boolean ccy = m.containsKey("amountCurrency") || m.containsKey("amount_currency");
                    if (band && !ccy) {
                        out.add("eligibility states an amount band without amountCurrency: a band is compared only"
                                + " with a facility amount in its own currency (nothing is converted)");
                    }
                }
            }
        }

        LocalDate from = date(payload, "effectiveFrom", out);
        LocalDate to = date(payload, "effectiveTo", out);
        if (from != null && to != null && from.isAfter(to)) {
            out.add("effectiveFrom (" + from + ") is after effectiveTo (" + to + ")");
        }
        if (payload.containsKey("illustrative") && !(payload.get("illustrative") instanceof Boolean)) {
            out.add("illustrative must be true or false");
        }
        if (!(payload.get("active") instanceof Boolean)) out.add("active is required, as true or false");
        return out;
    }

    // ---------------------------------------------------------------- typed reads (after problems() is empty)

    /** The cover share; call only after {@link #problems} answered empty. */
    public static BigDecimal coverPct(Map<String, Object> payload) {
        return decimal((Number) payload.get("coverPct"));
    }

    /** The cap amount, or null when the scheme states none. */
    public static BigDecimal capAmount(Map<String, Object> payload) {
        return payload.get("cap") instanceof Map<?, ?> m && m.get("amount") instanceof Number n ? decimal(n) : null;
    }

    /** The cap currency, or null when the scheme states no cap. */
    public static String capCurrency(Map<String, Object> payload) {
        return payload.get("cap") instanceof Map<?, ?> m && m.get("currency") instanceof String s ? s : null;
    }

    /** The eligibility selector, or null when the scheme states none (every facility is eligible). */
    @SuppressWarnings("unchecked")
    public static Map<String, Object> eligibility(Map<String, Object> payload) {
        return payload.get("eligibility") instanceof Map<?, ?> m ? (Map<String, Object>) m : null;
    }

    /**
     * Why the scheme is not in force on {@code day} ({@code active} false, or the day outside
     * effectiveFrom..effectiveTo, both inclusive), or null when it is. Call only after {@link #problems} is empty.
     */
    public static String notInForce(Map<String, Object> payload, LocalDate day) {
        if (!Boolean.TRUE.equals(payload.get("active"))) return "the scheme is not active";
        LocalDate from = payload.get("effectiveFrom") instanceof String s ? LocalDate.parse(s) : null;
        LocalDate to = payload.get("effectiveTo") instanceof String s ? LocalDate.parse(s) : null;
        if (from != null && day.isBefore(from)) return "the scheme is in force from " + from + " (today is " + day + ")";
        if (to != null && day.isAfter(to)) return "the scheme was in force until " + to + " (today is " + day + ")";
        return null;
    }

    // ---------------------------------------------------------------- helpers

    private static void text(Map<String, Object> payload, String key, List<String> out) {
        Object v = payload.get(key);
        if (!(v instanceof String s) || s.isBlank()) {
            out.add(key + " is required, as text");
        } else if (s.length() > MAX_TEXT) {
            out.add(key + " is longer than " + MAX_TEXT + " characters");
        }
    }

    private static LocalDate date(Map<String, Object> payload, String key, List<String> out) {
        if (!payload.containsKey(key)) return null;
        Object v = payload.get(key);
        if (!(v instanceof String s)) {
            out.add(key + " must be an ISO date (yyyy-mm-dd)");
            return null;
        }
        try {
            return LocalDate.parse(s);
        } catch (DateTimeParseException e) {
            out.add(key + " '" + s + "' is not an ISO date (yyyy-mm-dd)");
            return null;
        }
    }

    private static BigDecimal decimal(Number n) {
        try {
            return new BigDecimal(String.valueOf(n));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static String sorted(Set<String> s) {
        return String.join(", ", new TreeSet<>(s));
    }
}
