package com.helix.decision.service;

import com.helix.common.web.ApiException;

import java.math.BigDecimal;
import java.math.MathContext;
import java.math.RoundingMode;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Currency;
import java.util.List;
import java.util.Locale;
import java.util.Set;

/**
 * Theme Q: the ONE repayment schedule engine — behind the schedule of record, its servicing overrides (deferral,
 * postponement), the settlement quote and the stateless simulator. Pure, static and deterministic: BigDecimal under
 * {@link MathContext#DECIMAL128}, every money figure rounded HALF_UP to the currency's minor units
 * ({@link java.util.Currency}; an unknown currency is 409 {@code CURRENCY_MINOR_UNITS_NOT_STATED}). No model, no clock:
 * the first due date is an input.
 *
 * <ul>
 *   <li>Due dates are {@code firstDueDate.plusMonths((n - 1) × periodMonths)}; java.time clamps month ends.</li>
 *   <li>Interest per row is {@code opening × annualRate × periodMonths / 12} (periodic, not day-count).</li>
 *   <li>Moratorium rows are interest-only (the interest is serviced, never capitalised).</li>
 *   <li>EMI is {@code P·r / (1 − (1 + r)^−n)} over the post-moratorium rows; EQUAL_PRINCIPAL is {@code P / n};
 *       BULLET puts all principal on the last row. The last row absorbs the rounding residue, so the principals sum to
 *       {@code P} exactly.</li>
 *   <li>Tenor and moratorium must be whole multiples of the period (400).</li>
 * </ul>
 */
public final class RepaymentScheduleEngine {

    public static final String VERSION = "servicing-schedule/1";
    public static final Set<String> METHODS = Set.of("EMI", "EQUAL_PRINCIPAL", "BULLET");
    public static final Set<String> FREQUENCIES = Set.of("MONTHLY", "QUARTERLY");
    static final MathContext MC = MathContext.DECIMAL128;
    private static final BigDecimal TWELVE = BigDecimal.valueOf(12);

    private RepaymentScheduleEngine() {
    }

    /** The engine's inputs. {@code annualRate} is a decimal (0.095 = 9.5% a year). */
    public record Inputs(BigDecimal principal, String currency, BigDecimal annualRate, String method, String frequency,
                         int tenorMonths, int moratoriumMonths, LocalDate firstDueDate) {
    }

    public record Row(int n, LocalDate dueDate, BigDecimal opening, BigDecimal principal, BigDecimal interest,
                      BigDecimal payment, BigDecimal closing) {
    }

    public record Schedule(String engineVersion, String method, String frequency, int periodMonths,
                           BigDecimal principal, String currency, int minorUnits, BigDecimal annualRate,
                           int tenorMonths, int moratoriumMonths, LocalDate firstDueDate, List<Row> rows,
                           BigDecimal totalPrincipal, BigDecimal totalInterest, BigDecimal totalPayment) {
    }

    public static int periodMonths(String frequency) {
        String f = frequency == null ? "" : frequency.toUpperCase(Locale.ROOT);
        return switch (f) {
            case "MONTHLY" -> 1;
            case "QUARTERLY" -> 3;
            default -> throw ApiException.badRequest("Unknown frequency '" + frequency + "' — MONTHLY or QUARTERLY");
        };
    }

    /** The currency's minor units; 409 {@code CURRENCY_MINOR_UNITS_NOT_STATED} for an unknown currency. */
    public static int minorUnits(String currency) {
        try {
            int d = Currency.getInstance(currency == null ? "" : currency.strip().toUpperCase(Locale.ROOT))
                    .getDefaultFractionDigits();
            if (d < 0) throw new IllegalArgumentException("no minor units");
            return d;
        } catch (IllegalArgumentException e) {
            throw ApiException.conflict("CURRENCY_MINOR_UNITS_NOT_STATED: the minor units of currency '" + currency
                    + "' are not stated, so no figure can be rounded in it; nothing was computed");
        }
    }

    public static BigDecimal round(BigDecimal v, int minorUnits) {
        return v.setScale(minorUnits, RoundingMode.HALF_UP);
    }

    /** One periodic interest figure: {@code opening × annualRate × periodMonths / 12}, rounded to minor units. */
    public static BigDecimal periodInterest(BigDecimal opening, BigDecimal annualRate, int periodMonths, int minor) {
        return round(opening.multiply(annualRate, MC).multiply(BigDecimal.valueOf(periodMonths), MC)
                .divide(TWELVE, MC), minor);
    }

    /**
     * The engine's own ceiling, whatever the caller: the highest {@code schedule.maxTenorMonths} the SERVICING_POLICY
     * validator accepts. The simulator takes no policy, so without it a request could make the engine build an
     * unbounded row list.
     */
    public static final int MAX_TENOR_MONTHS = 480;

    public static Schedule compute(Inputs in) {
        if (in.tenorMonths() > MAX_TENOR_MONTHS) {
            throw ApiException.badRequest("The tenor (" + in.tenorMonths() + " months) is above the schedule engine's"
                    + " ceiling of " + MAX_TENOR_MONTHS + " months");
        }
        if (in.principal() == null || in.principal().signum() <= 0) {
            throw ApiException.badRequest("The principal must be positive");
        }
        if (in.annualRate() == null || in.annualRate().signum() < 0) {
            throw ApiException.badRequest("The annual rate must be a non-negative decimal (0.095 = 9.5% a year)");
        }
        if (in.firstDueDate() == null) throw ApiException.badRequest("The first due date is required");
        String method = in.method() == null ? "" : in.method().toUpperCase(Locale.ROOT);
        if (!METHODS.contains(method)) {
            throw ApiException.badRequest("Unknown method '" + in.method() + "' — EMI, EQUAL_PRINCIPAL or BULLET");
        }
        String frequency = in.frequency() == null ? "" : in.frequency().toUpperCase(Locale.ROOT);
        int period = periodMonths(frequency);
        if (in.tenorMonths() <= 0 || in.tenorMonths() % period != 0) {
            throw ApiException.badRequest("The tenor (" + in.tenorMonths() + " months) must be a positive whole multiple"
                    + " of the " + frequency.toLowerCase(Locale.ROOT) + " period (" + period + " months)");
        }
        if (in.moratoriumMonths() < 0 || in.moratoriumMonths() % period != 0) {
            throw ApiException.badRequest("The moratorium (" + in.moratoriumMonths() + " months) must be a whole"
                    + " multiple of the " + frequency.toLowerCase(Locale.ROOT) + " period (" + period + " months)");
        }
        if (in.moratoriumMonths() >= in.tenorMonths()) {
            throw ApiException.badRequest("The moratorium (" + in.moratoriumMonths() + " months) must be shorter than"
                    + " the tenor (" + in.tenorMonths() + " months)");
        }
        int minor = minorUnits(in.currency());
        String ccy = in.currency().strip().toUpperCase(Locale.ROOT);
        BigDecimal p = round(in.principal(), minor);
        int total = in.tenorMonths() / period;
        int mor = in.moratoriumMonths() / period;
        int amort = total - mor;
        BigDecimal r = in.annualRate().multiply(BigDecimal.valueOf(period), MC).divide(TWELVE, MC);

        BigDecimal level = null;          // EMI's rounded level payment
        BigDecimal equal = null;          // EQUAL_PRINCIPAL's rounded instalment
        if ("EMI".equals(method)) {
            BigDecimal raw = r.signum() == 0 ? p.divide(BigDecimal.valueOf(amort), MC)
                    : p.multiply(r, MC).divide(BigDecimal.ONE.subtract(
                            BigDecimal.ONE.divide(BigDecimal.ONE.add(r).pow(amort, MC), MC), MC), MC);
            level = round(raw, minor);
        } else if ("EQUAL_PRINCIPAL".equals(method)) {
            equal = round(p.divide(BigDecimal.valueOf(amort), MC), minor);
        }

        List<Row> rows = new ArrayList<>();
        BigDecimal bal = p;
        BigDecimal sumP = BigDecimal.ZERO.setScale(minor);
        BigDecimal sumI = BigDecimal.ZERO.setScale(minor);
        for (int k = 1; k <= total; k++) {
            LocalDate due = in.firstDueDate().plusMonths((long) (k - 1) * period);
            BigDecimal interest = periodInterest(bal, in.annualRate(), period, minor);
            BigDecimal prin;
            if (k <= mor) {
                prin = BigDecimal.ZERO.setScale(minor);
            } else if (k == total) {
                prin = bal;
            } else {
                prin = switch (method) {
                    case "EMI" -> level.subtract(interest);
                    case "EQUAL_PRINCIPAL" -> equal;
                    default -> BigDecimal.ZERO.setScale(minor);
                };
                if (prin.signum() < 0) prin = BigDecimal.ZERO.setScale(minor);
                if (prin.compareTo(bal) > 0) prin = bal;
            }
            BigDecimal closing = bal.subtract(prin);
            rows.add(new Row(k, due, bal, prin, interest, prin.add(interest), closing));
            sumP = sumP.add(prin);
            sumI = sumI.add(interest);
            bal = closing;
        }
        return new Schedule(VERSION, method, frequency, period, p, ccy, minor, in.annualRate(), in.tenorMonths(),
                in.moratoriumMonths(), in.firstDueDate(), List.copyOf(rows), sumP, sumI, sumP.add(sumI));
    }

    /**
     * Re-derives rows from an opening balance and a per-row principal plan (used by the servicing overrides): every
     * row's interest is recomputed on its opening, the last row absorbs the residue. {@code principals[i]} null means
     * "the remaining balance" (only meaningful on the last row).
     */
    public static List<Row> rebuild(BigDecimal opening, BigDecimal annualRate, int periodMonths, int minor,
                                    List<LocalDate> dueDates, List<BigDecimal> principals, int firstN) {
        List<Row> rows = new ArrayList<>();
        BigDecimal bal = opening;
        for (int i = 0; i < dueDates.size(); i++) {
            BigDecimal interest = periodInterest(bal, annualRate, periodMonths, minor);
            boolean last = i == dueDates.size() - 1;
            BigDecimal prin = last || principals.get(i) == null ? bal : principals.get(i);
            if (prin.signum() < 0) prin = BigDecimal.ZERO.setScale(minor);
            if (prin.compareTo(bal) > 0) prin = bal;
            BigDecimal closing = bal.subtract(prin);
            rows.add(new Row(firstN + i, dueDates.get(i), bal, prin, interest, prin.add(interest), closing));
            bal = closing;
        }
        return rows;
    }
}
