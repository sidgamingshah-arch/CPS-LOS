package com.helix.origination.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

/** One reporting period of a spread (e.g. FY2024), under a stated GAAP. */
@Entity
@Table(name = "financial_periods", indexes = {
        @Index(name = "idx_period_application", columnList = "applicationId")
})
@Getter
@Setter
public class FinancialPeriod {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long applicationId;

    @Column(nullable = false, length = 20)
    private String label;              // FY2024

    @Column(nullable = false, length = 20)
    private String gaap;               // IND_AS | IFRS | LOCAL_GAAP

    @Column(nullable = false, length = 5)
    private String currency;

    /**
     * Presentation currency this period is normalised into for cross-period
     * comparison (trends) and cross-facility analysis. Defaults to the latest
     * period's currency. Level-1 (financial-analysis) currency.
     */
    @Column(length = 5)
    private String presentationCurrency;

    /**
     * Multiplier from this period's native {@link #currency} to the
     * {@link #presentationCurrency}: presentationValue = nativeValue * fxToPresentation.
     * 1.0 when native == presentation. Sourced from the same limit-service
     * FxService that drives the system-currency (Level-2) conversion, or
     * supplied per-period by the analyst (period-end rate).
     */
    private Double fxToPresentation;

    /** ISO period-end date (e.g. 2024-03-31) — drives the dated FX_RATE lookup. */
    @Column(length = 12)
    private String periodEnd;

    /** Provenance of {@link #fxToPresentation}: SUPPLIED | DATED_MASTER | CURRENT_SPOT | SAME_CURRENCY. */
    @Column(length = 16)
    private String fxRateSource;

    /**
     * Rate applied to FLOW lines (P&amp;L and cash-flow items) when restating into the
     * {@link #presentationCurrency}. Statements conventionally translate flows at the PERIOD
     * AVERAGE rate and closing balances at the CLOSING rate, so this is a second rate alongside
     * {@link #fxToPresentation} (which stays the closing/period-end rate for stocks). Equal to
     * {@link #fxToPresentation} when no average rate is available anywhere — recorded as such in
     * {@link #fxFlowRateSource} rather than silently presented as an average.
     */
    private Double fxFlowRate;

    /** Provenance of {@link #fxFlowRate}: SUPPLIED | AVERAGE_MASTER | CLOSING_FALLBACK | SAME_CURRENCY. */
    @Column(length = 24)
    private String fxFlowRateSource;

    /** ISO period-start date (e.g. 2024-04-01) — with {@link #periodEnd} it DERIVES the period length. */
    @Column(length = 12)
    private String periodStart;

    /**
     * Length of the reporting period in months; 12 is a full year. Nullable — a period spread
     * before this column existed carries none and is treated as a full year, which is what it
     * always was implicitly.
     */
    private Integer periodMonths;

    /**
     * True when the period is SHORTER than a full year (an interim / stub period). Purely
     * descriptive: the arithmetic is driven by {@link #annualisationFactor}, which also covers
     * a period LONGER than a year (a transition period, factor &lt; 1).
     */
    @Column(name = "stub_period", nullable = false)
    private boolean stubPeriod;

    /**
     * The factor applied to FLOW lines before the ratio set is computed: 12 / {@link #periodMonths}.
     * 1.0 for a full year (and for every legacy period). Persisted so a reader can see WHY a ratio
     * differs from the figure printed on the statement — the annualisation is on the record, not
     * an invisible read-path adjustment.
     */
    private Double annualisationFactor;

    /** How {@link #annualisationFactor} was arrived at: FULL_YEAR | SUPPLIED_MONTHS | DERIVED_FROM_DATES. */
    @Column(length = 24)
    private String annualisationBasis;

    @Column(nullable = false)
    private int ordinal;               // ordering: 0 = latest

    /** The annualisation factor to use in arithmetic — 1.0 for a legacy/full-year period. */
    public double effectiveAnnualisationFactor() {
        return annualisationFactor == null || annualisationFactor <= 0.0 ? 1.0 : annualisationFactor;
    }

    /** The closing (stock) FX rate to use in arithmetic — 1.0 when none was resolved. */
    public double effectiveStockRate() {
        return fxToPresentation == null || fxToPresentation <= 0.0 ? 1.0 : fxToPresentation;
    }

    /** The flow FX rate to use in arithmetic — falls back to the closing rate, then to 1.0. */
    public double effectiveFlowRate() {
        return fxFlowRate == null || fxFlowRate <= 0.0 ? effectiveStockRate() : fxFlowRate;
    }
}
