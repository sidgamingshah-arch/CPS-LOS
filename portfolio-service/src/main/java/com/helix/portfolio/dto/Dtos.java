package com.helix.portfolio.dto;

import java.util.List;
import java.util.Map;

public final class Dtos {

    private Dtos() {
    }

    public record RegisterExposureRequest(int daysPastDue) {
    }

    /** Borrowing-base / stock-statement submission for a working-capital drawing-power assessment. */
    /**
     * Borrowing base for a drawing-power assessment. {@code debtorsOver90Days} is the portion of
     * book debts aged beyond the pack's ageing threshold — RBI DP norms make aged receivables
     * INELIGIBLE, so that slice is excluded from the debtor base before the margin is applied.
     * It is optional (absent → 0.0), which keeps every pre-existing borrowing base byte-identical.
     */
    public record BorrowingBaseRequest(String facilityRef, double stock, double debtors, double creditors,
                                       double sanctionedLimit, double outstanding, String currency,
                                       double debtorsOver90Days) {
    }

    public record DispositionRequest(String status) {
    }

    public record ConcentrationLine(String key, String label, double exposure, double share,
                                    double limitPct, double limitAmount, double utilisation, boolean breach,
                                    String band) {
    }

    /** Per-dimension early-warning band tally: how many buckets sit in each band. */
    public record BandCounts(int normal, int watch, int warning, int breach) {
    }

    // ---- correlation-stressed concentration ----

    /**
     * One sector's response to a correlation-propagated macro shock. {@code correlationToShock}
     * is how strongly this sector co-moves with the shocked one (1.0 for the shocked sector
     * itself); the stressed PD is the base PD scaled by the shock weighted by that correlation.
     */
    public record SectorStressRow(String sector, double exposure, double share,
                                  double correlationToShock, double avgBasePd, double avgStressedPd,
                                  double baseExpectedLoss, double stressedExpectedLoss,
                                  double incrementalLoss) {
    }

    /**
     * Correlation-stressed concentration view. A shock to one sector propagates through the
     * correlation matrix into every correlated sector; the headline is the stressed expected
     * loss vs the capital buffer — the "hidden" concentration that name-level diversification
     * masks but a single macro event reveals.
     */
    public record ConcentrationStressView(String jurisdiction, String shockedSector, double pdMultiplier,
                                          double capitalBase, double totalExposure,
                                          double baseExpectedLoss, double stressedExpectedLoss,
                                          double incrementalLoss, double stressedLossPctOfCapital,
                                          boolean capitalBreach, List<SectorStressRow> sectors,
                                          List<String> alerts,
                                          String currency, String currencySource, String basis,
                                          Map<String, Double> exposureByCurrency, int coveredExposureCount,
                                          int excludedExposureCount, List<String> excludedExposures,
                                          Map<String, Object> fxSnapshot, List<String> warnings) {
    }

    public record StressRequest(String shockedSector, Double pdMultiplier,
                                Double capitalBufferPct, java.util.Map<String, Double> correlationOverrides) {
    }

    /**
     * Name / sector / segment concentration against the jurisdiction's EXPOSURE_LIMITS. Every amount here
     * ({@code totalExposure}, each line's exposure and limit, the breach text) is in {@code currency}, the
     * currency the pack's {@code capital_base} is stated in, resolved as {@code currencySource} names. Each
     * exposure's EAD is converted into it at limit-service's governed FX before anything is aggregated, so
     * shares and utilisations are computed in one unit. An exposure with no governed rate is EXCLUDED, never
     * mixed in: {@code excludedExposures} lists it, {@code warnings} says why, and {@code basis} is
     * FX_UNAVAILABLE (the figures then cover the {@code coveredExposureCount} convertible exposures only).
     * {@code exposureByCurrency} is the raw EAD per currency of every exposure considered, unconverted.
     */
    public record ConcentrationView(String jurisdiction, double totalExposure, double capitalBase,
                                    List<ConcentrationLine> singleName, List<ConcentrationLine> sector,
                                    List<ConcentrationLine> segment, List<String> breaches,
                                    String currency, String currencySource, String basis,
                                    Map<String, Double> exposureByCurrency, int coveredExposureCount,
                                    int excludedExposureCount, List<String> excludedExposures,
                                    Map<String, Object> fxSnapshot, List<String> warnings) {
    }

    /** One dimension in the multi-dimensional concentration view. */
    public record ConcentrationDimension(String dimension, String basis, double limitPct,
                                         double limitAmount, double hhi, int bucketCount,
                                         double topBucketShare, int breachCount,
                                         BandCounts bands, List<ConcentrationLine> lines) {
    }

    /**
     * Multi-dimensional concentration: every configured dimension + intersections. Every amount
     * ({@code totalExposure}, each line's exposure and limit, the breach text) is in {@code currency}, the
     * currency the CONCENTRATION_LIMITS {@code capital_base} is stated in ({@code currencySource}); each EAD is
     * converted into it at limit-service's governed FX before aggregating. An exposure with no governed rate is
     * excluded ({@code excludedExposures}, {@code warnings}, {@code basis} FX_UNAVAILABLE). Each dimension's own
     * {@code basis} (CAPITAL / PORTFOLIO) is its limit basis, unrelated to the top-level currency basis.
     */
    public record MultiDimConcentrationView(String jurisdiction, double totalExposure, double capitalBase,
                                            int dimensionCount, int totalBreaches,
                                            List<ConcentrationDimension> dimensions,
                                            List<String> breaches,
                                            String currency, String currencySource, String basis,
                                            Map<String, Double> exposureByCurrency, int coveredExposureCount,
                                            int excludedExposureCount, List<String> excludedExposures,
                                            Map<String, Object> fxSnapshot, List<String> warnings) {
    }

    /**
     * The book in one view. {@code totalEad}, {@code totalRwa}, {@code totalReportedProvision} and the values
     * of {@code provisionByStage} are each ONE figure in {@code totalsCurrency}: the book's own currency when
     * {@code basis} is SINGLE_CURRENCY, otherwise {@code reportingCurrency} at limit-service's governed FX
     * (FX_CONVERTED, with the rates and snapshot in {@code fxSnapshot}). Under FX_UNAVAILABLE they are null
     * (not stated) and {@code warnings} says which currency has no rate. They are never a raw cross-currency
     * sum. The {@code ...ByCurrency} maps are the unconverted truth per currency and are always returned.
     */
    public record PortfolioSummary(long exposureCount, Double totalEad, Double totalRwa,
                                   Double totalReportedProvision, Map<String, Long> byStage,
                                   Map<String, Double> provisionByStage, long openSignals,
                                   String reportingCurrency, String totalsCurrency, String basis,
                                   Map<String, Long> exposureCountByCurrency,
                                   Map<String, Double> eadByCurrency, Map<String, Double> rwaByCurrency,
                                   Map<String, Double> provisionByCurrency,
                                   Map<String, Map<String, Double>> provisionByStageCurrency,
                                   Map<String, Object> fxSnapshot, List<String> warnings) {
    }

    public record StressScenario(String name, double pdMultiplier, double lgdAddOn) {
    }

    /** One scenario's figures, all in one currency (see the enclosing {@link StressResult}); null when not stated. */
    public record StressOutcome(String scenario, Double baselineEcl, Double stressedEcl,
                                Double eclIncrease, Double stressedRwa) {
    }

    /**
     * Book stress. {@code outcomes} carry one figure per scenario in {@code totalsCurrency}, under the same
     * SINGLE_CURRENCY / FX_CONVERTED / FX_UNAVAILABLE rule as the summary (null figures when not stated).
     * {@code outcomesByCurrency} is the same scenarios computed over each currency's exposures alone, unconverted.
     */
    public record StressResult(List<StressOutcome> outcomes, String reportingCurrency, String totalsCurrency,
                               String basis, Map<String, List<StressOutcome>> outcomesByCurrency,
                               Map<String, Object> fxSnapshot, List<String> warnings) {
    }
}
