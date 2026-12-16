package com.helix.portfolio.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.portfolio.client.RatingHistoryClient;
import com.helix.portfolio.client.RatingHistoryClient.Transition;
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
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Deterministic rating-transition matrices over the book. TWO distinct, separately labelled bases —
 * neither may be quoted as the other:
 *
 * <ol>
 *   <li><b>{@link #BASIS} ORIGINATION_TO_CURRENT</b> ({@link #matrix}) — over the BOOKED exposure
 *       rows. {@link ExposureRecord} persists exactly one from→to grade pair: {@code originationGrade}
 *       (set once at the first booking, immutable across re-register) and {@code finalGrade}
 *       (current). One upserted row per deal, no as-of dating, so a deal that went AAA → BB → A
 *       contributes only to the AAA → A cell. NOT period-over-period. Unchanged by the addition of
 *       (2) — same population, same cells, same reason codes.</li>
 *   <li><b>{@link #BASIS_PERIOD} PERIOD_OVER_PERIOD</b> ({@link #periodMatrix}) — over risk-service's
 *       APPEND-ONLY rating history, which does carry every intermediate transition with an as-of
 *       timestamp. Opening grade = the grade of record immediately BEFORE the window opens; closing
 *       grade = the grade of record at the window close. A different POPULATION (the rated book, not
 *       the booked exposure book) and a different exposure figure (the rating EAD at the closing
 *       transition, not the booked {@code ExposureRecord.ead}) — which is exactly why it is a
 *       separate basis with its own population/note text rather than a parameter on the first.</li>
 * </ol>
 *
 * <p><b>Why these are bespoke endpoints and not ad-hoc reports.</b> The generic {@code ReportEngine}
 * produces long-form grouped rows: it has no pivot/cross-tab, sorts strings lexicographically (so it
 * cannot order the AAA→D ladder), and has no derived measure (so it cannot row-normalise counts into
 * migration rates). A transition matrix needs all three.</p>
 *
 * <p>Read-only: no exposure, rating, ECL or provisioning figure is read-modified-written, and the
 * rating history is only ever READ (it is append-only at its source). The only persistence is the
 * append-only {@code RATING_TRANSITION_MATRIX_COMPUTED} audit event, which mirrors how the other
 * read-only report surfaces in this service behave ({@code REPORT_EXECUTED},
 * {@code PEER_COHORT_COMPUTED}).</p>
 */
@Service
public class RatingTransitionService {

    /** Machine-readable semantics tag for the booked-exposure basis (origination → current). */
    public static final String BASIS = "ORIGINATION_TO_CURRENT";

    /** Machine-readable semantics tag for the genuine dated migration basis. */
    public static final String BASIS_PERIOD = "PERIOD_OVER_PERIOD";

    /** Excluded-bucket reason codes (stable, assertable). */
    public static final String NO_ORIGINATION_GRADE = "NO_ORIGINATION_GRADE";
    public static final String OFF_LADDER_GRADE = "OFF_LADDER_GRADE";
    /** Period basis only: the deal had no grade of record when the window opened. */
    public static final String NOT_RATED_AT_WINDOW_OPEN = "NOT_RATED_AT_WINDOW_OPEN";
    /** Origination basis: the exposure's currency has no governed rate into the matrix currency. */
    public static final String NO_GOVERNED_FX_RATE = "NO_GOVERNED_FX_RATE";
    /** Period basis: risk-service's rating history names no currency per transition. */
    public static final String CURRENCY_NOT_CARRIED = "CURRENCY_NOT_CARRIED";

    private static final String POPULATION =
            "Booked exposures only (one upserted row per deal, all statuses), scoped by the "
                    + "jurisdiction / segment filters supplied.";
    private static final String NOTE =
            "Origination grade (snapshotted at FIRST booking, immutable) vs current grade of record. "
                    + "NOT a period-over-period migration matrix: the exposure row holds no intermediate "
                    + "rating steps and no as-of date, so a deal that moved AAA -> BB -> A appears only in "
                    + "the AAA -> A cell. Axes are ordered on the AAA..D master ladder. Deterministic "
                    + "aggregation over the system-of-record rows; read-only.";

    private static final String PERIOD_POPULATION_TEMPLATE =
            "Applications carrying a grade of record as at the window open, read from risk-service's "
                    + "APPEND-ONLY rating history (NOT the booked exposure book — do not reconcile this "
                    + "grid to /api/mis/composition). Opening grade = the grade of record of the last "
                    + "transition strictly BEFORE %s; closing grade = the grade of record of the last "
                    + "transition at or before %s. Exposure is the rating EAD at the closing "
                    + "transition, not the booked ExposureRecord EAD. Scoped by the jurisdiction / "
                    + "segment on the closing transition.";
    private static final String PERIOD_NOTE =
            "GENUINE period-over-period migration: every intermediate transition (score, override, "
                    + "confirm) is recorded with an as-of date, so the window is real and a deal with no "
                    + "activity inside it sits on the diagonal at the grade it already held. A deal that "
                    + "moved AAA -> BB -> A INSIDE the window is reported once, in the AAA -> A cell for "
                    + "this period, while both steps stay individually visible on the rating trail. A deal "
                    + "first rated INSIDE the window has no opening grade and is reported in the labelled "
                    + "NOT_RATED_AT_WINDOW_OPEN bucket — never placed on the diagonal. Axes are ordered on "
                    + "the AAA..D master ladder; rates are row-normalised. Deterministic aggregation over "
                    + "the append-only history; read-only.";

    private final ExposureRecordRepository exposures;
    private final RatingHistoryClient ratingHistory;
    private final AuditService audit;
    private final BookCurrencyPolicy currencies;

    public RatingTransitionService(ExposureRecordRepository exposures,
                                   RatingHistoryClient ratingHistory,
                                   AuditService audit, BookCurrencyPolicy currencies) {
        this.exposures = exposures;
        this.ratingHistory = ratingHistory;
        this.audit = audit;
        this.currencies = currencies;
    }

    /** The currency truth of one matrix: its one unit, how it got there, and what could not be converted. */
    private record Money(String currency, String currencyBasis, Map<String, Double> exposureByCurrency,
                         Map<String, Object> fxSnapshot, List<String> warnings) {
    }

    /**
     * ORIGINATION_TO_CURRENT over the booked book. {@code jurisdiction} / {@code segment} are optional
     * exact-match filters (blank/null = the whole book). {@code actor} is the NAMED caller the
     * controller has already required — it is recorded verbatim in the audit detail, never defaulted
     * here.
     *
     * <p>Every exposure amount (cells, totals, excluded buckets) is in ONE currency, {@code currency}: the book
     * reporting currency ({@code helix.portfolio.reporting-currency}), with each EAD converted at
     * limit-service's governed FX before it is placed (SINGLE_CURRENCY when the scoped book holds only that
     * currency). An exposure with no governed rate is counted in the labelled {@link #NO_GOVERNED_FX_RATE}
     * bucket, whose amount (and so the scanned / excluded totals) is not stated (null) rather than added at an
     * assumed rate. The cells used to add INR, AED and USD EAD as one unit.</p>
     */
    @Transactional
    public RatingTransitionMatrix matrix(String jurisdiction, String segment, String actor) {
        Grid grid = new Grid();
        int scannedCount = 0;
        Tally noOrigination = new Tally();
        Tally offLadder = new Tally();
        Tally noFx = new Tally();

        List<ExposureRecord> scoped = new ArrayList<>();
        for (ExposureRecord e : exposures.findAll()) {
            if (!matchesFilter(jurisdiction, e.getJurisdiction())) continue;
            if (!matchesFilter(segment, e.getSegment())) continue;
            scoped.add(e);
        }
        String into = currencies.reportingCurrency();
        BookConversion conv = currencies.convertEad(scoped, into, currencies.lazySnapshot());
        java.util.Set<ExposureRecord> convertible = java.util.Collections.newSetFromMap(new java.util.IdentityHashMap<>());
        convertible.addAll(conv.covered());
        double scannedExposure = 0.0;
        for (ExposureRecord e : scoped) {
            scannedCount++;
            if (!convertible.contains(e)) {
                noFx.add(0.0);
                continue;
            }
            double ead = conv.ead(e);
            scannedExposure += ead;

            // Explicit, labelled handling of rows that cannot be placed on the grid.
            if (isBlank(e.getOriginationGrade())) {
                noOrigination.add(ead);
                continue;
            }
            int from = GradeLadder.index(e.getOriginationGrade());
            int to = GradeLadder.index(e.getFinalGrade());
            if (from < 0 || to < 0) {
                offLadder.add(ead);
                continue;
            }
            grid.add(from, to, ead);
        }

        List<ExcludedBucket> excluded = List.of(
                new ExcludedBucket(NO_ORIGINATION_GRADE,
                        "No origination grade snapshotted (legacy row) — excluded from the grid, counted here",
                        noOrigination.count, round2(noOrigination.exposure)),
                new ExcludedBucket(OFF_LADDER_GRADE,
                        "Origination or current grade is not on the AAA..D master ladder — excluded from the grid, counted here",
                        offLadder.count, round2(offLadder.exposure)),
                new ExcludedBucket(NO_GOVERNED_FX_RATE,
                        "The exposure's currency has no governed limit-service FX rate into " + into
                                + " — excluded from the grid, counted here; its amount is not stated in " + into,
                        noFx.count, noFx.count == 0 ? Double.valueOf(0.0) : null));

        Money money = new Money(into, conv.basis(), conv.rawEadByCurrency(), conv.evidence(),
                conv.warnings("rating transition matrix"));
        RatingTransitionMatrix matrix = assemble(grid, BASIS, "origination → current",
                POPULATION, NOTE, jurisdiction, segment, null, null,
                scannedCount, noFx.count == 0 ? Double.valueOf(scannedExposure) : null, excluded, money);
        stampAudit(matrix, jurisdiction, segment, actor);
        return matrix;
    }

    /**
     * PERIOD_OVER_PERIOD over risk-service's append-only rating history. Both bounds are required and
     * INCLUSIVE, and are already RESOLVED to instants by the controller (a {@code yyyy-MM-dd}
     * shorthand becomes that UTC day's start / very end) — the service never re-interprets a
     * caller's shorthand, so what it applies is exactly what the response echoes.
     *
     * <p>A deal enters the grid only if it had a grade of record BEFORE the window opened — which is
     * why the history feed is fetched with an upper bound only. A deal first rated inside the window
     * is reported in the {@link #NOT_RATED_AT_WINDOW_OPEN} bucket rather than being given a fabricated
     * opening grade (which would land it on the diagonal and understate migration).</p>
     */
    @Transactional
    public RatingTransitionMatrix periodMatrix(Instant windowOpen, Instant windowClose,
                                               String jurisdiction, String segment, String actor) {
        if (windowOpen == null || windowClose == null) {
            throw ApiException.badRequest(
                    "fromDate and toDate are both required for the PERIOD_OVER_PERIOD basis — an "
                            + "undated window is exactly what ORIGINATION_TO_CURRENT already reports");
        }
        if (windowClose.isBefore(windowOpen)) {
            throw ApiException.badRequest("toDate " + windowClose + " precedes fromDate " + windowOpen);
        }

        // Oldest-first, bounded above only: the rows BEFORE the window are what establish each deal's
        // opening grade. An unreachable feed raises 502 rather than reporting an empty migration.
        Map<String, List<Transition>> byApplication = new LinkedHashMap<>();
        for (Transition t : ratingHistory.historyUpTo(windowClose)) {
            if (t.applicationReference() == null) continue;
            byApplication.computeIfAbsent(t.applicationReference(), k -> new ArrayList<>()).add(t);
        }

        Grid grid = new Grid();
        int scannedCount = 0;
        double scannedExposure = 0.0;
        Tally notRatedAtOpen = new Tally();
        Tally offLadder = new Tally();
        java.util.Set<String> currencyUnknown = new java.util.TreeSet<>();

        for (List<Transition> transitions : byApplication.values()) {
            Transition closing = transitions.get(transitions.size() - 1);
            if (!matchesFilter(jurisdiction, jurisdictionOf(transitions))) continue;
            if (!matchesFilter(segment, closing.segment())) continue;
            scannedCount++;
            scannedExposure += closing.ead();
            currencyUnknown.add(closing.applicationReference());

            String openingGrade = gradeAsAt(transitions, windowOpen);
            if (openingGrade == null) {
                notRatedAtOpen.add(closing.ead());
                continue;
            }
            int from = GradeLadder.index(openingGrade);
            int to = GradeLadder.index(closing.toGrade());
            if (from < 0 || to < 0) {
                offLadder.add(closing.ead());
                continue;
            }
            grid.add(from, to, closing.ead());
        }

        List<ExcludedBucket> excluded = List.of(
                new ExcludedBucket(NOT_RATED_AT_WINDOW_OPEN,
                        "First rated INSIDE the window (no grade of record at the window open) — excluded from the grid, counted here",
                        notRatedAtOpen.count, round2(notRatedAtOpen.exposure)),
                new ExcludedBucket(OFF_LADDER_GRADE,
                        "Opening or closing grade is not on the AAA..D master ladder — excluded from the grid, counted here",
                        offLadder.count, round2(offLadder.exposure)));

        // risk-service's rating history names no currency per transition, so its EAD amounts are each in the
        // deal's own currency and these totals add them unconverted. Said so, rather than presented as one unit.
        Money money = new Money(null, CURRENCY_NOT_CARRIED, null, null, currencyUnknown.isEmpty() ? List.of()
                : List.of("risk-service's rating history names no currency per transition, so each exposure"
                        + " amount here is the rating EAD in that deal's own currency and the totals add"
                        + " currencies without conversion. Read the counts and rates; quote no amount as one"
                        + " currency."));
        RatingTransitionMatrix matrix = assemble(grid, BASIS_PERIOD,
                "period over period (" + windowOpen + " → " + windowClose + ")",
                PERIOD_POPULATION_TEMPLATE.formatted(windowOpen, windowClose), PERIOD_NOTE,
                jurisdiction, segment, windowOpen.toString(), windowClose.toString(),
                scannedCount, scannedExposure, excluded, money);
        stampAudit(matrix, jurisdiction, segment, actor);
        return matrix;
    }

    // ------------------------------------------------------------------ grid assembly

    /**
     * Builds the ladder-ordered grid, row/column totals, notch summary and notable migrations from a
     * populated {@link Grid}. Shared verbatim by both bases so a cell, a rate and a notch mean the
     * same thing whichever basis produced them — the labelling (basis / population / note / window)
     * is the ONLY difference between the two responses.
     */
    private static RatingTransitionMatrix assemble(Grid grid, String basis, String basisLabel,
                                                   String population, String note,
                                                   String jurisdiction, String segment,
                                                   String windowOpen, String windowClose,
                                                   int scannedCount, Double scannedExposure,
                                                   List<ExcludedBucket> excluded, Money money) {
        List<String> ladder = GradeLadder.GRADES;
        int n = ladder.size();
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
                rowCount += grid.counts[i][j];
                rowExposure += grid.amounts[i][j];
            }
            List<TransitionCell> cells = new ArrayList<>(n);
            int rowUp = 0;
            int rowStable = 0;
            int rowDown = 0;
            for (int j = 0; j < n; j++) {
                int c = grid.counts[i][j];
                double amt = grid.amounts[i][j];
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

        int excludedCount = 0;
        Double excludedExposure = 0.0;
        for (ExcludedBucket b : excluded) {
            excludedCount += b.count();
            // A bucket whose amount is not stated (no governed FX rate) leaves the excluded total not stated.
            excludedExposure = excludedExposure == null || b.exposure() == null ? null : excludedExposure + b.exposure();
        }

        return new RatingTransitionMatrix(
                basis, basisLabel, population, note,
                blankToNull(jurisdiction), blankToNull(segment), windowOpen, windowClose,
                ladder, rows, columnTotals,
                scannedCount, scannedExposure == null ? null : round2(scannedExposure),
                totalCount, round2(totalExposure),
                share(stable, totalCount), notch, List.copyOf(notable),
                excluded, excludedCount, excludedExposure == null ? null : round2(excludedExposure),
                true, Instant.now().toString(),
                money.currency(), money.currencyBasis(), money.exposureByCurrency(), money.fxSnapshot(),
                money.warnings());
    }

    /** One append-only SYSTEM audit event per run, naming the basis and the real requesting actor. */
    private void stampAudit(RatingTransitionMatrix m, String jurisdiction, String segment, String actor) {
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("basis", m.basis());
        detail.put("jurisdiction", jurisdiction == null ? "" : jurisdiction);
        detail.put("segment", segment == null ? "" : segment);
        detail.put("windowOpen", m.windowOpen() == null ? "" : m.windowOpen());
        detail.put("windowClose", m.windowClose() == null ? "" : m.windowClose());
        detail.put("scannedCount", m.scannedCount());
        detail.put("totalCount", m.totalCount());
        detail.put("stableCount", m.notchSummary().stableCount());
        detail.put("downgradedCount", m.notchSummary().downgradedCount());
        detail.put("upgradedCount", m.notchSummary().upgradedCount());
        detail.put("excludedCount", m.excludedCount());
        detail.put("actor", actor == null ? "" : actor);
        audit.engine("RATING_TRANSITION_MATRIX_COMPUTED", "Portfolio", "book",
                "Rating transition matrix (%s) over %d row(s): %d stable, %d downgraded, %d upgraded, %d excluded"
                        .formatted(m.basis(), m.totalCount(), m.notchSummary().stableCount(),
                                m.notchSummary().downgradedCount(), m.notchSummary().upgradedCount(),
                                m.excludedCount()),
                detail);
    }

    // ------------------------------------------------------------------ helpers

    /** Mutable ladder×ladder accumulator — the only state the aggregation carries. */
    private static final class Grid {
        private final int[][] counts = new int[GradeLadder.GRADES.size()][GradeLadder.GRADES.size()];
        private final double[][] amounts = new double[GradeLadder.GRADES.size()][GradeLadder.GRADES.size()];

        void add(int from, int to, double exposure) {
            counts[from][to]++;
            amounts[from][to] += exposure;
        }
    }

    /** Count + exposure of one labelled excluded bucket. */
    private static final class Tally {
        private int count;
        private double exposure;

        void add(double amount) {
            count++;
            exposure += amount;
        }
    }

    /**
     * The grade of record as at {@code windowOpen}: the {@code toGrade} of the LAST transition that
     * occurred strictly BEFORE it. Null when the application has no transition before the window —
     * it was first rated inside it and has no opening grade to migrate from.
     *
     * <p>{@code transitions} is oldest-first (the feed's own (occurredAt, id) order), so this is a
     * single forward scan and needs no re-sort.</p>
     */
    private static String gradeAsAt(List<Transition> transitions, Instant windowOpen) {
        String grade = null;
        for (Transition t : transitions) {
            if (!t.occurredAt().isBefore(windowOpen)) {
                break;
            }
            grade = t.toGrade();
        }
        return grade;
    }

    /**
     * The application's jurisdiction for scoping: the most recent NON-BLANK value across its
     * transitions. A confirm carries the value forward from the preceding transition, but a rating
     * row that predates the history table has none — falling back to the newest known value scopes
     * such a deal correctly instead of dropping it from a jurisdiction-filtered view.
     */
    private static String jurisdictionOf(List<Transition> transitions) {
        for (int i = transitions.size() - 1; i >= 0; i--) {
            String j = transitions.get(i).jurisdiction();
            if (!isBlank(j)) {
                return j;
            }
        }
        return null;
    }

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
