package com.helix.portfolio.dto;

import java.util.List;
import java.util.Map;

/**
 * DTOs for the deterministic rating-transition matrices ({@code /api/rating-transitions} and
 * {@code /api/rating-transitions/period}).
 *
 * <p><b>Which matrix you are holding — read this before quoting it.</b> One record shape serves two
 * separately labelled bases, and {@link RatingTransitionMatrix#basis()} says which:</p>
 * <ul>
 *   <li>{@code ORIGINATION_TO_CURRENT} — over the BOOKED exposure rows, which persist exactly one
 *       from→to grade pair per deal: {@code originationGrade} (snapshotted at the FIRST booking and
 *       never overwritten) and {@code finalGrade} (the current grade of record). No intermediate
 *       rating steps, no as-of dates, so a deal that moved AAA → BB → A appears only in the AAA → A
 *       cell. <i>Not</i> a period-over-period migration matrix. {@code fromDate}/{@code toDate} are
 *       null.</li>
 *   <li>{@code PERIOD_OVER_PERIOD} — over risk-service's APPEND-ONLY rating history, which does
 *       carry every transition with an as-of timestamp. {@code windowOpen}/{@code windowClose} are
 *       the resolved, inclusive bounds actually applied; the opening grade is the grade of record
 *       immediately before the window and the closing grade the one at its end. A DIFFERENT
 *       population (the rated book, not the booked exposure book) and a different exposure figure
 *       (the rating EAD at the closing transition) — so it does not reconcile to
 *       {@code /api/mis/composition}, and the two bases must never be compared cell for cell.</li>
 * </ul>
 */
public final class TransitionDtos {

    private TransitionDtos() {
    }

    /**
     * One matrix cell. {@code notches} is the ladder distance (positive = downgrade, negative =
     * upgrade, 0 = stable/diagonal). {@code rate} is the row-normalised migration rate on COUNT
     * (cell count ÷ from-grade row count); {@code exposureRate} the same on EAD. Both are 0 for
     * an empty row (no division by zero).
     */
    public record TransitionCell(String fromGrade, String toGrade, int notches, int count,
                                 double exposure, double rate, double exposureRate) {
    }

    /**
     * One from-grade row: the full ladder-ordered cell vector plus the row totals and the
     * upgraded / stable / downgraded split within that row.
     */
    public record TransitionRow(String fromGrade, List<TransitionCell> cells,
                                int totalCount, double totalExposure,
                                int upgradedCount, int stableCount, int downgradedCount,
                                double stableRate) {
    }

    /** A to-grade column total (ties to the current-grade composition of the scoped book). */
    public record GradeTotal(String grade, int count, double exposure) {
    }

    /**
     * Notch-movement summary over the whole matrix. {@code averageNotchMovement} is the
     * count-weighted mean of (closing index − opening index) on the ladder — origination→current on
     * the {@code ORIGINATION_TO_CURRENT} basis, window-open→window-close on
     * {@code PERIOD_OVER_PERIOD} — so a positive mean means the scoped book has drifted DOWN the
     * ladder. Same sign convention as {@code GradeLadder.downgradeNotches} and as risk-service's
     * {@code MasterScale.downgradeNotches}: positive = downgrade.
     */
    public record NotchSummary(int upgradedCount, int stableCount, int downgradedCount,
                               double upgradedExposure, double stableExposure, double downgradedExposure,
                               double upgradeRate, double stableRate, double downgradeRate,
                               double averageNotchMovement,
                               int maxDowngradeNotches, int maxUpgradeNotches) {
    }

    /**
     * An exposure row that is in scope but cannot be placed on the grid, kept as an explicit,
     * labelled excluded bucket rather than being silently dropped. Always present in the response
     * (count 0 when nothing was excluded) so a caller can assert the reconciliation identity
     * {@code scannedCount == totalCount + Σ excluded.count}. {@code exposure} is in the matrix's
     * {@code currency}; it is null (not stated) for a non-empty {@code NO_GOVERNED_FX_RATE} bucket, whose
     * amounts have no governed rate into that currency.
     */
    public record ExcludedBucket(String reason, String label, int count, Double exposure) {
    }

    /**
     * The rating-transition matrix. Deterministic and read-only: a pure aggregation over the
     * system-of-record exposure rows. No AI in the path, nothing is written to the book.
     *
     * @param basis            machine-readable semantics tag — {@code ORIGINATION_TO_CURRENT} or
     *                         {@code PERIOD_OVER_PERIOD}. Never interchangeable; always read it
     *                         before quoting a cell.
     * @param basisLabel       the same, for display ("origination → current" / "period over period
     *                         (from → to)")
     * @param population       exactly which rows the grid counts — DIFFERENT per basis
     * @param note             the honest caveat about what this matrix does and does not measure
     * @param windowOpen       the RESOLVED inclusive window open, as an ISO-8601 instant — the bound
     *                         actually applied, not the caller's shorthand (a {@code yyyy-MM-dd}
     *                         request resolves to that UTC day's start). PERIOD_OVER_PERIOD only;
     *                         null on the undated origination→current basis
     * @param windowClose      the RESOLVED inclusive window close, likewise (a {@code yyyy-MM-dd}
     *                         request resolves to the very END of that UTC day); null as above
     * @param grades           the axis, ordered on the AAA..D master ladder (never alphabetically)
     * @param rows             one row per ladder grade (empty rows included, so the grid is square)
     * @param columnTotals     one entry per ladder grade, ladder-ordered
     * @param excluded         labelled excluded buckets (always present, may be count 0)
     * @param currency         ORIGINATION_TO_CURRENT: the one currency every exposure amount is in (the book
     *                         reporting currency, each EAD converted at limit-service's governed FX).
     *                         PERIOD_OVER_PERIOD: null, because the rating history names no currency
     * @param currencyBasis    SINGLE_CURRENCY / FX_CONVERTED / FX_UNAVAILABLE (some exposure in the
     *                         NO_GOVERNED_FX_RATE bucket; scanned and excluded exposure then null), or
     *                         CURRENCY_NOT_CARRIED on the period basis (amounts add deal currencies)
     * @param exposureByCurrency the raw, unconverted scoped EAD per currency (origination basis only)
     */
    public record RatingTransitionMatrix(
            String basis,
            String basisLabel,
            String population,
            String note,
            String jurisdiction,
            String segment,
            String windowOpen,
            String windowClose,
            List<String> grades,
            List<TransitionRow> rows,
            List<GradeTotal> columnTotals,
            int scannedCount,
            Double scannedExposure,
            int totalCount,
            double totalExposure,
            double stableShare,
            NotchSummary notchSummary,
            List<TransitionCell> notableMigrations,
            List<ExcludedBucket> excluded,
            int excludedCount,
            Double excludedExposure,
            boolean deterministic,
            String computedAt,
            String currency,
            String currencyBasis,
            Map<String, Double> exposureByCurrency,
            Map<String, Object> fxSnapshot,
            List<String> warnings) {
    }
}
