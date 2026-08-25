package com.helix.portfolio.service;

import com.helix.common.audit.AuditService;
import com.helix.portfolio.dto.TransitionDtos.ExcludedBucket;
import com.helix.portfolio.dto.TransitionDtos.GradeTotal;
import com.helix.portfolio.dto.TransitionDtos.NotchSummary;
import com.helix.portfolio.dto.TransitionDtos.RatingTransitionMatrix;
import com.helix.portfolio.dto.TransitionDtos.TransitionCell;
import com.helix.portfolio.dto.TransitionDtos.TransitionRow;
import com.helix.portfolio.entity.ExposureRecord;
import com.helix.portfolio.repo.ExposureRecordRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;

/**
 * Deterministic rating-transition matrix over the booked book.
 *
 * <p><b>Why this is a bespoke endpoint and not an ad-hoc report.</b> The generic
 * {@code ReportEngine} produces long-form grouped rows: it has no pivot/cross-tab, sorts strings
 * lexicographically (so it cannot order the AAA→D ladder), and has no derived measure (so it
 * cannot row-normalise counts into migration rates). A transition matrix needs all three, so it
 * is expressed here as a small deterministic aggregation — same class of surface as the TAT/MIS
 * report, not the drag-and-drop builder.</p>
 *
 * <p><b>Semantics, stated honestly.</b> {@link ExposureRecord} persists exactly one from→to grade
 * pair: {@code originationGrade} (set once at the first booking, immutable across re-register) and
 * {@code finalGrade} (current). There is one upserted row per deal and no as-of dating, so this is
 * an <b>origination → current</b> matrix over booked exposures. It is NOT period-over-period: a
 * deal that went AAA → BB → A contributes only to the AAA → A cell. Rows whose origination grade
 * was never snapshotted (written before the field existed) are reported as an explicit, labelled
 * excluded bucket — never silently dropped.</p>
 *
 * <p>Read-only: no exposure, rating, ECL or provisioning figure is read-modified-written. The only
 * persistence is the append-only {@code RATING_TRANSITION_MATRIX_COMPUTED} audit event, which
 * mirrors how the other read-only report surfaces in this service behave
 * ({@code REPORT_EXECUTED}, {@code PEER_COHORT_COMPUTED}).</p>
 */
@Service
public class RatingTransitionService {

    /** Machine-readable semantics tag — the ONLY basis the exposure row can support. */
    public static final String BASIS = "ORIGINATION_TO_CURRENT";

    /** Excluded-bucket reason codes (stable, assertable). */
    public static final String NO_ORIGINATION_GRADE = "NO_ORIGINATION_GRADE";
    public static final String OFF_LADDER_GRADE = "OFF_LADDER_GRADE";

    private static final String POPULATION =
            "Booked exposures only (one upserted row per deal, all statuses), scoped by the "
                    + "jurisdiction / segment filters supplied.";
    private static final String NOTE =
            "Origination grade (snapshotted at FIRST booking, immutable) vs current grade of record. "
                    + "NOT a period-over-period migration matrix: the exposure row holds no intermediate "
                    + "rating steps and no as-of date, so a deal that moved AAA -> BB -> A appears only in "
                    + "the AAA -> A cell. Axes are ordered on the AAA..D master ladder. Deterministic "
                    + "aggregation over the system-of-record rows; read-only.";

    private final ExposureRecordRepository exposures;
    private final AuditService audit;

    public RatingTransitionService(ExposureRecordRepository exposures, AuditService audit) {
        this.exposures = exposures;
        this.audit = audit;
    }

    /**
     * Build the matrix. {@code jurisdiction} / {@code segment} are optional exact-match filters
     * (blank/null = the whole book). {@code actor} is the NAMED caller the controller has already
     * required — it is recorded verbatim in the audit detail, never defaulted here.
     */
    @Transactional
    public RatingTransitionMatrix matrix(String jurisdiction, String segment, String actor) {
        List<String> ladder = GradeLadder.GRADES;
        int n = ladder.size();
        int[][] counts = new int[n][n];
        double[][] amounts = new double[n][n];

        int scannedCount = 0;
        double scannedExposure = 0.0;
        int noOriginationCount = 0;
        double noOriginationExposure = 0.0;
        int offLadderCount = 0;
        double offLadderExposure = 0.0;

        for (ExposureRecord e : exposures.findAll()) {
            if (!matchesFilter(jurisdiction, e.getJurisdiction())) continue;
            if (!matchesFilter(segment, e.getSegment())) continue;
            scannedCount++;
            scannedExposure += e.getEad();

            // Explicit, labelled handling of rows that cannot be placed on the grid.
            if (isBlank(e.getOriginationGrade())) {
                noOriginationCount++;
                noOriginationExposure += e.getEad();
                continue;
            }
            int from = GradeLadder.index(e.getOriginationGrade());
            int to = GradeLadder.index(e.getFinalGrade());
            if (from < 0 || to < 0) {
                offLadderCount++;
                offLadderExposure += e.getEad();
                continue;
            }
            counts[from][to]++;
            amounts[from][to] += e.getEad();
        }

        List<TransitionRow> rows = new ArrayList<>(n);
        int[] colCount = new int[n];
        double[] colExposure = new double[n];
        int totalCount = 0;
        double totalExposure = 0.0;
        int upgraded = 0;
        int stable = 0;
        int downgraded = 0;
        double upgradedExposure = 0.0;
        double stableExposure = 0.0;
        double downgradedExposure = 0.0;
        long notchSum = 0;
        int maxDowngrade = 0;
        int maxUpgrade = 0;
        List<TransitionCell> offDiagonal = new ArrayList<>();

        for (int i = 0; i < n; i++) {
            int rowCount = 0;
            double rowExposure = 0.0;
            for (int j = 0; j < n; j++) {
                rowCount += counts[i][j];
                rowExposure += amounts[i][j];
            }
            List<TransitionCell> cells = new ArrayList<>(n);
            int rowUp = 0;
            int rowStable = 0;
            int rowDown = 0;
            for (int j = 0; j < n; j++) {
                int c = counts[i][j];
                double amt = amounts[i][j];
                int notches = j - i;                       // positive = down the ladder
                TransitionCell cell = new TransitionCell(
                        ladder.get(i), ladder.get(j), notches, c, round2(amt),
                        rowCount == 0 ? 0.0 : round6((double) c / rowCount),
                        rowExposure == 0.0 ? 0.0 : round6(amt / rowExposure));
                cells.add(cell);
                colCount[j] += c;
                colExposure[j] += amt;
                if (c == 0) continue;
                if (notches < 0) {
                    rowUp += c;
                    upgraded += c;
                    upgradedExposure += amt;
                    maxUpgrade = Math.max(maxUpgrade, -notches);
                } else if (notches == 0) {
                    rowStable += c;
                    stable += c;
                    stableExposure += amt;
                } else {
                    rowDown += c;
                    downgraded += c;
                    downgradedExposure += amt;
                    maxDowngrade = Math.max(maxDowngrade, notches);
                }
                if (notches != 0) offDiagonal.add(cell);
                notchSum += (long) notches * c;
            }
            rows.add(new TransitionRow(ladder.get(i), cells, rowCount, round2(rowExposure),
                    rowUp, rowStable, rowDown,
                    rowCount == 0 ? 0.0 : round6((double) rowStable / rowCount)));
            totalCount += rowCount;
            totalExposure += rowExposure;
        }

        List<GradeTotal> columnTotals = new ArrayList<>(n);
        for (int j = 0; j < n; j++) {
            columnTotals.add(new GradeTotal(ladder.get(j), colCount[j], round2(colExposure[j])));
        }

        NotchSummary notch = new NotchSummary(
                upgraded, stable, downgraded,
                round2(upgradedExposure), round2(stableExposure), round2(downgradedExposure),
                share(upgraded, totalCount), share(stable, totalCount), share(downgraded, totalCount),
                totalCount == 0 ? 0.0 : round6((double) notchSum / totalCount),
                maxDowngrade, maxUpgrade);

        // Largest off-diagonal movements first — the "what actually migrated" shortlist.
        offDiagonal.sort(Comparator.comparingInt(TransitionCell::count).reversed()
                .thenComparing(Comparator.comparingDouble(TransitionCell::exposure).reversed())
                .thenComparing(TransitionCell::fromGrade)
                .thenComparing(TransitionCell::toGrade));
        List<TransitionCell> notable = offDiagonal.subList(0, Math.min(10, offDiagonal.size()));

        List<ExcludedBucket> excluded = List.of(
                new ExcludedBucket(NO_ORIGINATION_GRADE,
                        "No origination grade snapshotted (legacy row) — excluded from the grid, counted here",
                        noOriginationCount, round2(noOriginationExposure)),
                new ExcludedBucket(OFF_LADDER_GRADE,
                        "Origination or current grade is not on the AAA..D master ladder — excluded from the grid, counted here",
                        offLadderCount, round2(offLadderExposure)));
        int excludedCount = noOriginationCount + offLadderCount;
        double excludedExposure = noOriginationExposure + offLadderExposure;

        RatingTransitionMatrix matrix = new RatingTransitionMatrix(
                BASIS, "origination → current", POPULATION, NOTE,
                blankToNull(jurisdiction), blankToNull(segment),
                ladder, rows, columnTotals,
                scannedCount, round2(scannedExposure),
                totalCount, round2(totalExposure),
                share(stable, totalCount), notch, List.copyOf(notable),
                excluded, excludedCount, round2(excludedExposure),
                true, Instant.now().toString());

        audit.engine("RATING_TRANSITION_MATRIX_COMPUTED", "Portfolio", "book",
                "Rating transition matrix (%s) over %d booked exposure(s): %d stable, %d downgraded, %d upgraded, %d excluded"
                        .formatted(BASIS, totalCount, stable, downgraded, upgraded, excludedCount),
                Map.of("basis", BASIS,
                        "jurisdiction", jurisdiction == null ? "" : jurisdiction,
                        "segment", segment == null ? "" : segment,
                        "scannedCount", scannedCount,
                        "totalCount", totalCount,
                        "stableCount", stable,
                        "downgradedCount", downgraded,
                        "upgradedCount", upgraded,
                        "excludedCount", excludedCount,
                        "actor", actor == null ? "" : actor));
        return matrix;
    }

    // ------------------------------------------------------------------ helpers

    /** Optional exact-match filter; a blank/null filter matches every row. */
    private static boolean matchesFilter(String filter, String value) {
        return isBlank(filter) || (value != null && value.equalsIgnoreCase(filter.trim()));
    }

    private static boolean isBlank(String s) {
        return s == null || s.isBlank();
    }

    private static String blankToNull(String s) {
        return isBlank(s) ? null : s.trim();
    }

    private static double share(int part, int total) {
        return total == 0 ? 0.0 : round6((double) part / total);
    }

    private static double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    private static double round6(double v) {
        return Math.round(v * 1_000_000.0) / 1_000_000.0;
    }
}
