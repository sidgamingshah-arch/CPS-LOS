package com.helix.decision.charges;

import com.helix.common.charges.ChargeSchedulePolicy;
import com.helix.decision.service.RepaymentScheduleEngine;
import com.helix.common.web.ApiException;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.List;
import java.util.Map;

/**
 * U2 lane e: the ONE deterministic computation of a governed charge on one facility. Pure: no I/O, no clock, no model.
 * {@code BigDecimal} throughout; the gross is clamped to the schedule's min / max and rounded HALF_UP to the facility
 * currency's minor units; the tax is HALF_UP(net × rate). Nothing is converted: a schedule whose money is in another
 * currency than the facility's is NOT_STATED ({@code CHARGE_CURRENCY_MISMATCH}), never computed.
 */
public final class ChargeEngine {

    private ChargeEngine() {
    }

    /** The outcome of one line: either every stated figure, or a reason the line is NOT_STATED. */
    public record Result(String status, String reason, BigDecimal computed, BigDecimal gross, Integer minorUnits) {
        public boolean stated() {
            return "STATED".equals(status);
        }
    }

    static Result notStated(String reason) {
        return new Result("NOT_STATED", reason, null, null, null);
    }

    /**
     * The gross charge (before any waiver or tax) of a valid schedule payload on a facility of {@code amount} in
     * {@code currency}. Call only on a payload {@link ChargeSchedulePolicy#problems} answered empty for. A null
     * {@code amount} is a facility that states no amount above 0 (the caller passes null for the envelope's 0, which is
     * how an absent amount arrives: origination refuses a facility amount that is not positive).
     */
    @SuppressWarnings("unchecked")
    public static Result gross(Map<String, Object> schedule, BigDecimal amount, String currency) {
        if (currency == null || currency.isBlank()) {
            return notStated("FACILITY_CURRENCY_NOT_STATED: the facility states no currency, so no charge can be stated"
                    + " in it");
        }
        if (amount == null || amount.signum() <= 0) {
            return notStated("FACILITY_AMOUNT_NOT_STATED: the facility states no amount above 0, so no charge is stated"
                    + " on it");
        }
        int minor;
        try {
            minor = RepaymentScheduleEngine.minorUnits(currency);
        } catch (ApiException e) {
            return notStated("CURRENCY_MINOR_UNITS_NOT_STATED: the minor units of currency '" + currency
                    + "' are not stated, so no charge can be rounded in it");
        }
        String basis = String.valueOf(schedule.get("basis"));
        String scheduleCcy = schedule.get("currency") == null ? null : String.valueOf(schedule.get("currency"));
        if (usesMoney(schedule) && !currency.strip().equalsIgnoreCase(scheduleCcy)) {
            return notStated("CHARGE_CURRENCY_MISMATCH: schedule in " + (scheduleCcy == null ? "no currency" : scheduleCcy)
                    + ", facility in " + currency.strip() + "; nothing is converted");
        }
        BigDecimal computed = switch (basis) {
            case "FLAT" -> ChargeSchedulePolicy.money(schedule.get("amount"));
            case "PERCENT_OF_LIMIT" -> amount.multiply(ChargeSchedulePolicy.money(schedule.get("rate")));
            // U4c: the amount the caller passes is the facility's guarantee cover of record under the schedule's scheme
            case "PERCENT_OF_COVER" -> amount.multiply(ChargeSchedulePolicy.money(schedule.get("rate")));
            default -> slab((List<Map<String, Object>>) schedule.get("slabs"),
                    String.valueOf(schedule.get("slabMode")), amount);
        };
        BigDecimal clamped = computed;
        BigDecimal min = ChargeSchedulePolicy.money(schedule.get("min"));
        BigDecimal max = ChargeSchedulePolicy.money(schedule.get("max"));
        if (min != null && clamped.compareTo(min) < 0) clamped = min;
        if (max != null && clamped.compareTo(max) > 0) clamped = max;
        BigDecimal gross = clamped.setScale(minor, RoundingMode.HALF_UP);
        return new Result("STATED", null, computed, gross, minor);
    }

    /** The tax on a net charge, HALF_UP to the minor units. */
    public static BigDecimal tax(BigDecimal net, BigDecimal rate, int minor) {
        return net.multiply(rate).setScale(minor, RoundingMode.HALF_UP);
    }

    /**
     * Whether the schedule is money-bearing — FLAT, SLAB, or one stating min / max (the validator's own rule): then its
     * currency must be the facility's. Only a pure PERCENT_OF_LIMIT with no min / max is computed in any currency.
     */
    static boolean usesMoney(Map<String, Object> s) {
        if (s.get("min") != null || s.get("max") != null) return true;
        String basis = String.valueOf(s.get("basis"));
        return "FLAT".equals(basis) || "SLAB".equals(basis);
    }

    /**
     * A slab charge. WHOLE_AMOUNT: the slab the amount falls in (an amount equal to {@code upTo} falls in that slab)
     * prices the whole amount (its rate × the amount, or its flat amount). MARGINAL: each slab's rate on the part of
     * the amount inside it.
     */
    static BigDecimal slab(List<Map<String, Object>> slabs, String mode, BigDecimal amount) {
        if ("MARGINAL".equals(mode)) {
            BigDecimal total = BigDecimal.ZERO;
            BigDecimal lower = BigDecimal.ZERO;
            for (Map<String, Object> s : slabs) {
                BigDecimal up = ChargeSchedulePolicy.money(s.get("upTo"));
                BigDecimal top = up == null || amount.compareTo(up) < 0 ? amount : up;
                BigDecimal part = top.subtract(lower);
                if (part.signum() > 0) total = total.add(part.multiply(ChargeSchedulePolicy.money(s.get("rate"))));
                if (up == null || amount.compareTo(up) <= 0) break;
                lower = up;
            }
            return total;
        }
        for (Map<String, Object> s : slabs) {
            BigDecimal up = ChargeSchedulePolicy.money(s.get("upTo"));
            if (up == null || amount.compareTo(up) <= 0) {
                return s.get("rate") != null ? amount.multiply(ChargeSchedulePolicy.money(s.get("rate")))
                        : ChargeSchedulePolicy.money(s.get("amount"));
            }
        }
        throw new IllegalStateException("a valid slab list ends open");
    }
}
