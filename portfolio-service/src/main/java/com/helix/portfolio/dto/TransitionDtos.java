package com.helix.portfolio.dto;

import java.util.List;

/**
 * DTOs for the deterministic rating-transition matrix ({@code /api/rating-transitions}).
 *
 * <p><b>What this matrix measures — read this before quoting it.</b> The book persists exactly
 * ONE from→to grade pair per exposure: {@code originationGrade} (snapshotted at the FIRST booking
 * and never overwritten) and {@code finalGrade} (the current grade of record). There are no
 * intermediate rating steps and no as-of dates on the exposure row, so this is an
 * <b>origination → current</b> matrix over booked exposures — <i>not</i> a period-over-period
 * migration matrix. A deal that moved AAA → BB → A appears only in the AAA → A cell.</p>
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
     * count-weighted mean of (current index − origination index) on the ladder, so a positive
     * mean means the scoped book has drifted DOWN the ladder since booking.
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
     * {@code scannedCount == totalCount + Σ excluded.count}.
     */
    public record ExcludedBucket(String reason, String label, int count, double exposure) {
    }

    /**
     * The rating-transition matrix. Deterministic and read-only: a pure aggregation over the
     * system-of-record exposure rows. No AI in the path, nothing is written to the book.
     *
     * @param basis            machine-readable semantics tag — always {@code ORIGINATION_TO_CURRENT}
     * @param basisLabel       the same, for display ("origination → current")
     * @param population       exactly which rows the grid counts
     * @param note             the honest caveat about what this matrix does and does not measure
     * @param grades           the axis, ordered on the AAA..D master ladder (never alphabetically)
     * @param rows             one row per ladder grade (empty rows included, so the grid is square)
     * @param columnTotals     one entry per ladder grade, ladder-ordered
     * @param excluded         labelled excluded buckets (always present, may be count 0)
     */
    public record RatingTransitionMatrix(
            String basis,
            String basisLabel,
            String population,
            String note,
            String jurisdiction,
            String segment,
            List<String> grades,
            List<TransitionRow> rows,
            List<GradeTotal> columnTotals,
            int scannedCount,
            double scannedExposure,
            int totalCount,
            double totalExposure,
            double stableShare,
            NotchSummary notchSummary,
            List<TransitionCell> notableMigrations,
            List<ExcludedBucket> excluded,
            int excludedCount,
            double excludedExposure,
            boolean deterministic,
            String computedAt) {
    }
}
