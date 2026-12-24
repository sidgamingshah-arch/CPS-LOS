package com.helix.origination.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Positive;

import java.util.List;
import java.util.Map;

public final class Dtos {

    private Dtos() {
    }

    public record CreateApplicationRequest(
            @NotNull Long counterpartyId,
            @NotBlank String counterpartyRef,
            @NotBlank String counterpartyName,
            @NotBlank String jurisdiction,
            @NotBlank String segment,
            @NotBlank String facilityType,
            @Positive double requestedAmount,
            @NotBlank String currency,
            @Positive int tenorMonths,
            String purpose,
            String collateralType,
            /** Nullable so the create path can tell "not supplied" (null → blank, so a
             *  FIELD_POLICY requiredWhen can fire) from an explicit 0 (present). */
            Double collateralValue,
            boolean secured,
            /** Theme K / H: the product scheme the deal is originated under (optional; scopes DOA levels, workflow
             *  stages, templates, eligibility and automated decisioning that name a scheme). */
            String scheme,
            /** Theme I: the CODE_VALUE/CHANNEL code the deal came through (optional; must be an ACTIVE code, else 400).
             *  The server defaults nothing, and a person's create never carries the channel's external reference. */
            String sourceChannel,
            /** Org hierarchy I (U1): the deal's branch, an ACTIVE BRANCH-level ORG_UNIT code (optional; else 400).
             *  Governed through FIELD_POLICY ORIGINATION_APPLICATION; nothing reads it for routing, pools or lists in U1. */
            String branchCode) {
        /** The pre-Theme-K shape (no scheme, no channel, no branch). */
        public CreateApplicationRequest(Long counterpartyId, String counterpartyRef, String counterpartyName,
                                        String jurisdiction, String segment, String facilityType,
                                        double requestedAmount, String currency, int tenorMonths, String purpose,
                                        String collateralType, Double collateralValue, boolean secured) {
            this(counterpartyId, counterpartyRef, counterpartyName, jurisdiction, segment, facilityType,
                    requestedAmount, currency, tenorMonths, purpose, collateralType, collateralValue, secured, null, null, null);
        }
    }

    public record UploadDocumentRequest(@NotBlank String fileName, String declaredType) {
    }

    public record StatusUpdateRequest(@NotBlank String status) {
    }

    /** Raw financials for spreading. Each line carries its source provenance. */
    public record SpreadRequest(
            @NotNull List<PeriodInput> periods,
            /** Optional Level-1 presentation currency to normalise every period into.
             *  Defaults to the latest period's native currency when omitted. */
            String presentationCurrency,
            /** Optional origin marker for the version timeline: MANUAL | DOC_INTEL |
             *  RESUBMISSION. Derived when omitted (first spread MANUAL, later RESUBMISSION). */
            String source,
            /** Optional analyst note recorded on the version-timeline entry. */
            String note) {

        public record PeriodInput(
                @NotBlank String label,
                @NotBlank String gaap,
                @NotBlank String currency,
                /** Optional analyst-supplied period-end rate (native -> presentation).
                 *  When omitted and the period currency differs from the presentation
                 *  currency, the rate is resolved from the dated FX_RATE master as at
                 *  {@link #periodEnd}, then the current spot table. */
                Double fxToPresentation,
                /** Optional ISO period-end date (e.g. 2024-03-31). When present, the
                 *  native->presentation rate is taken AS AT this date from the dated
                 *  FX_RATE master rather than today's spot. */
                String periodEnd,
                /** Optional analyst-supplied PERIOD-AVERAGE rate (native -> presentation) for
                 *  FLOW lines (P&L, cash flow). When omitted the average stated by the dated
                 *  FX_RATE master is used, and failing that the closing rate is applied to flows
                 *  too and recorded as CLOSING_FALLBACK. */
                Double fxAverageRate,
                /** Optional ISO period-start date (e.g. 2024-04-01). With {@link #periodEnd} it
                 *  DERIVES the period length, so a part-year period annualises without the caller
                 *  having to assert a month count. */
                String periodStart,
                /** Optional explicit period length in months (12 = full year). Wins over the
                 *  start/end span when both are supplied. Flow lines are annualised by
                 *  12/periodMonths BEFORE the ratio set is computed; balance-sheet stocks are
                 *  never scaled. */
                Integer periodMonths,
                @NotNull Map<String, LineInput> lines) {
        }

        public record LineInput(double value, String sourceDocument, String sourcePage,
                                String coordinates, Double confidence) {
        }
    }

    public record OverrideRequest(@NotNull Double value, String reason) {
    }

    /**
     * Request to pre-fill a DRAFT spread from a CONFIRMED {@link com.helix.origination.entity.DocExtraction}.
     * All fields optional: {@code extractionId} null → the latest CONFIRMED extraction for the deal;
     * label / gaap / currency default from the extraction's reporting period, IND_AS and the deal currency.
     * The produced spread is advisory (DRAFT / unconfirmed) and still passes the analyst confirm-gate.
     */
    public record SpreadFromExtractionRequest(Long extractionId, String periodLabel, String gaap,
                                              String currency, String note) {
    }

    public record AddFacilityRequest(
            @NotBlank String facilityType,
            @Positive double amount,
            @NotBlank String currency,
            @Positive int tenorMonths,
            String purpose,
            Double indicativeRate) {
    }

    public record AddCollateralRequest(
            @NotBlank String collateralType,
            @NotBlank String description,
            @Positive double marketValue,
            String valuationDate,
            String valuationSource,
            double haircut,
            String owner,
            String location,
            @NotBlank String perfectionStatus,
            Long facilityId) {
    }

    public record AddSublimitRequest(
            @NotBlank String code,
            @NotBlank String productType,
            @Positive double amount,
            @NotBlank String currency,
            Integer tenorMonths,
            String purpose,
            String interchangeableGroup) {
    }

    /**
     * Partial edit of a proposed facility (pre-sanction only). Every field is nullable —
     * only non-null fields are applied. The auto-created PRIMARY facility cannot be edited
     * (it mirrors the application's headline request); post-sanction changes must go through
     * the governed amendment path ({@code applyAmendment}).
     */
    public record UpdateFacilityRequest(
            String facilityType,
            @Positive Double amount,
            String currency,
            @Positive Integer tenorMonths,
            String purpose,
            Double indicativeRate) {
    }

    /**
     * Partial edit of a collateral (pre-sanction only). Descriptive fields only — {@code marketValue}
     * is intentionally ABSENT so it can never be silently overwritten here: a valuation change must
     * route through the collateral-intel revalue → human-review apply gate, which is the accountable
     * path that stamps the LTV assessment. Only non-null fields are applied.
     */
    public record UpdateCollateralRequest(
            String collateralType,
            String description,
            String valuationDate,
            String valuationSource,
            Double haircut,
            String owner,
            String location,
            String perfectionStatus,
            Long facilityId) {
    }

    /**
     * Partial edit of a sublimit (pre-sanction only). Only non-null fields are applied. The parent
     * facility cap is re-checked after the edit, counting each interchangeable group ONCE at its
     * shared cap (fungible members are not summed). Pass a blank {@code interchangeableGroup} to
     * convert a fungible sublimit back to a hard-cap sublimit.
     */
    public record UpdateSublimitRequest(
            String code,
            String productType,
            @Positive Double amount,
            String currency,
            Integer tenorMonths,
            String purpose,
            String interchangeableGroup) {
    }

    // ---- responses ----

    public record CellView(Long id, String taxonomyKey, String label, boolean derived, double value,
                           double extractedValue,
                           /** The extraction confidence a human or an extractor STATED for this cell,
                            *  or {@code null} when none was ever stated — which is the case for every
                            *  DERIVED line (a deterministic computation is not a measurement) and for
                            *  any input line whose caller omitted it. Boxed on purpose: publishing a
                            *  stand-in number here would present an unmeasured cell as a measured one
                            *  in the grid and in the CSV's "Confidence" column. {@code 0.0} is a
                            *  stated confidence, not an absent one. */
                           Double confidence, String sourceDocument, String sourcePage,
                           String sourceCoordinates, boolean overridden, Double overrideValue,
                           String overrideReason, boolean materialOverride, String overriddenBy) {
    }

    public record PeriodAnalysis(Long periodId, String label, String gaap, String currency,
                                 List<CellView> lines, Map<String, Double> ratios,
                                 /** Level-1: currency the period is normalised into, the FX rate used,
                                  *  and the monetary lines restated into that currency. Ratios are
                                  *  unit-free so they are identical in either currency. */
                                 String presentationCurrency, Double fxToPresentation,
                                 Map<String, Double> presentationValues,
                                 /** Period-end date and where the CLOSING (stock) FX rate came from
                                  *  (SUPPLIED | DATED_MASTER | CURRENT_SPOT | SAME_CURRENCY). */
                                 String periodEnd, String fxRateSource,
                                 /** The rate applied to FLOW lines (P&L / cash flow) and where it came
                                  *  from (SUPPLIED | AVERAGE_MASTER | CLOSING_FALLBACK | SAME_CURRENCY).
                                  *  Equal to fxToPresentation when the master states no average. */
                                 Double fxFlowRate, String fxFlowRateSource,
                                 /** Period span and length. periodMonths is null on a period spread
                                  *  before period length was captured — treated as a full year. */
                                 String periodStart, Integer periodMonths, boolean stub,
                                 /** The factor applied to FLOW lines before the ratios above were
                                  *  computed (12/periodMonths; 1.0 for a full year) and how it was
                                  *  arrived at (FULL_YEAR | SUPPLIED_MONTHS | DERIVED_FROM_DATES). */
                                 Double annualisationFactor, String annualisationBasis,
                                 /** The lines RESTATED onto an annual footing — flows scaled by the
                                  *  factor, balance-sheet stocks left exactly as reported, derived
                                  *  lines re-derived from the annualised inputs. This is the map the
                                  *  ratio set was computed on, and (for the latest period) the map
                                  *  that reaches rating and pricing. Identical to the reported lines
                                  *  on a full-year period. */
                                 Map<String, Double> annualisedValues) {
    }

    public record SpreadAnalysis(String applicationReference, boolean spreadConfirmed,
                                 List<PeriodAnalysis> periods, Map<String, Double> trends,
                                 List<String> benchmarkFlags,
                                 /** The presentation currency every period is normalised into and
                                  *  whether all periods share a single native currency. Trends are
                                  *  computed on the normalised (presentation-currency) values. */
                                 String presentationCurrency, boolean currencyConsistent,
                                 /** The resolved FINANCIAL_TEMPLATE (chart-of-accounts augmentation) key. */
                                 String financialTemplate,
                                 /** Period label -> annualisation factor, for the periods whose flow
                                  *  lines were restated onto an annual footing (factor != 1.0). Empty
                                  *  when every period is a full year. The deal-level answer to "why
                                  *  does this ratio not match the statement?". */
                                 Map<String, Double> annualisation) {
    }

    /** One row of the append-only spread version timeline (metadata only, no snapshot payload). */
    public record SpreadVersionView(int versionNo, String createdBy, java.time.Instant createdAt,
                                    String source, boolean confirmed, String confirmedBy,
                                    java.time.Instant confirmedAt, String note) {
    }

    /** A single archived spread version including the full analysis snapshot as recorded. */
    public record SpreadVersionDetail(int versionNo, String createdBy, java.time.Instant createdAt,
                                      String source, boolean confirmed, String confirmedBy,
                                      java.time.Instant confirmedAt, String note,
                                      com.fasterxml.jackson.databind.JsonNode snapshot) {
    }

    /** Snapshot consumed by risk-service to rate, capitalise and price the deal. */
    public record CreditInputs(String applicationReference, Long counterpartyId, String counterpartyRef,
                               String counterpartyName, String jurisdiction, String segment, String sector,
                               String facilityType,
                               double requestedAmount, String currency, int tenorMonths, String collateralType,
                               double collateralValue, boolean secured, boolean spreadConfirmed,
                               Map<String, Double> latestFinancials, Map<String, Double> ratios,
                               Map<String, Double> trends,
                               // Additive: the full proposed-facility list + collateral cover so risk-service
                               // can capitalise & price PER FACILITY (2+ facilities) and aggregate. Single /
                               // absent → risk keeps the single requestedAmount path (byte-identical).
                               List<CreditFacility> facilities, List<CreditCollateral> collaterals,
                               // Additive provenance for the figures above: the latest period's length and
                               // the factor its FLOW lines were annualised by before the ratios were
                               // computed. 12 / 1.0 (or null on a legacy period) means the figures are the
                               // statement's own. Anything else says the flows in latestFinancials are a
                               // restated annual run-rate, not what the statement printed.
                               Integer latestPeriodMonths, Double latestAnnualisationFactor,
                               /** Theme K: the deal's product scheme tag (null when none). */
                               String scheme) {
    }

    /**
     * The deal's SPREAD OF RECORD as the facility assessment engine reads it (roadmap Theme B1–B3): whether a
     * spread is confirmed and which version that is, how many cells still carry the SIMULATED demo marker, every
     * period's values on the annual footing the rating path reads, and the proposed facilities. A read, never a
     * judgement: the consumer decides what it refuses. {@code confirmedVersionNo} is null unless the spread is
     * confirmed now.
     */
    public record SpreadOfRecord(String applicationReference, String jurisdiction, String segment, String sector,
                                 String currency, String status, boolean spreadConfirmed,
                                 Integer latestVersionNo, String latestVersionCreatedBy, Integer confirmedVersionNo,
                                 String confirmedBy, java.time.Instant confirmedAt,
                                 int simulatedCellCount, List<String> simulatedLines,
                                 List<SpreadOfRecordPeriod> periods, List<SpreadOfRecordFacility> facilities,
                                 String basis) {
    }

    /** One period of the spread of record: its native currency and its annualised values (flows restated, stocks as reported). */
    public record SpreadOfRecordPeriod(String label, int ordinal, String currency, String periodEnd,
                                       Integer periodMonths, Double annualisationFactor, Map<String, Double> values) {
    }

    /** One proposed facility, with the fields a facility assessment reads. */
    public record SpreadOfRecordFacility(Long id, String reference, int ordinal, String facilityType, double amount,
                                         String currency, int tenorMonths, boolean primary, Double indicativeRate,
                                         String purpose) {
    }

    /** One proposed facility in the credit-inputs snapshot (ref/type/amount + linkage id). */
    public record CreditFacility(Long id, String reference, String facilityType, double amount,
                                 String currency, int tenorMonths, boolean primary) {
    }

    /** One collateral item; {@code facilityId} links it to a facility, else it pools to the deal. */
    public record CreditCollateral(Long facilityId, String collateralType, double marketValue) {
    }

    /** Full deal envelope used by credit proposal generation (decision-service). */
    public record DealEnvelope(
            String applicationReference, String counterpartyName, String jurisdiction, String segment,
            /** The main-line facilities' total IN THE DEAL CURRENCY ({@code currency}). Never a raw
             *  cross-currency sum: {@code null} when {@code totalProposedBasis} is FX_UNAVAILABLE (see
             *  {@code totalProposedReason}); {@code proposedByCurrency} always holds the native totals. */
            Double totalProposedAmount, String currency, int tenorMonths,
            List<FacilityView> facilities, List<CollateralView> collaterals, double totalCollateralCover,
            Map<String, Double> latestFinancials, Map<String, Double> ratios,
            /** Multi-period spread financials (latest first), so a CAM can render a MULTI-YEAR trend
             *  table without recomputing anything — each period's native line values, quoted verbatim.
             *  Additive field; consumers that ignore it see byte-identical behaviour. */
            List<PeriodFinancials> periodFinancials,
            /** The latest period's length in months and the factor its FLOW lines were annualised
             *  by before {@code ratios} was computed. 12 / 1.0 (or null on a period spread before
             *  the length was captured) means the ratios are the statement's own.
             *  <p>This envelope mirrors the SPREAD GRID: {@code latestFinancials} and
             *  {@code periodFinancials} are LINES quoted AS REPORTED (they reconcile to the source
             *  statement, which is what every consumer's "quoted verbatim" caption promises) while
             *  {@code ratios} is the authoritative set, computed on the ANNUALISED footing because
             *  those are the ratios the grade and the covenant norms were set against. These two
             *  fields are what let a renderer state the relationship — "6m stub, flows annualised
             *  ×2.0 for the ratios" — instead of printing a reported revenue beside a ratio it
             *  cannot be divided into. Each {@link PeriodFinancials} row carries the same pair, so
             *  a multi-year table can label every column. */
            Integer latestPeriodMonths, Double latestAnnualisationFactor,
            /** Facility totals per facility currency, native amounts (the deal currency included). */
            Map<String, Double> proposedByCurrency,
            /** SINGLE_CURRENCY (plain sum) · FX_CONVERTED (limit-service FX into the deal currency) ·
             *  FX_UNAVAILABLE (a rate is unknown — the total is null). */
            String totalProposedBasis,
            /** Why the total is not stated (FX_UNAVAILABLE only); null otherwise. */
            String totalProposedReason,
            /** The cross-rates used, foreign currency → deal currency (FX_CONVERTED / partial). */
            Map<String, Double> totalProposedFxRates) {
    }

    /**
     * One period's native line values for the multi-year trend table (verbatim spread cells).
     * <p>{@code values} are AS REPORTED — never annualised — so they reconcile to the source
     * statement. {@code periodMonths} / {@code annualisationFactor} say whether that is a full year
     * and, if not, what the ratio and rating paths restated the flows by, so a renderer can label
     * the column instead of silently comparing a half-year against a full one.
     */
    public record PeriodFinancials(String label, String currency, Map<String, Double> values,
                                   Integer periodMonths, Double annualisationFactor) {
    }

    public record FacilityView(Long id, String reference, int ordinal, boolean primary,
                               String facilityType, double amount, String currency,
                               int tenorMonths, String purpose, Double indicativeRate,
                               String rateType, String benchmarkCode, Double spreadBps,
                               Integer resetFrequencyMonths,
                               List<SublimitView> sublimits, List<InterchangeabilityGroupView> interchangeabilityGroups,
                               double sublimitTotal, double sublimitHeadroom) {
    }

    public record SublimitView(Long id, Long facilityId, int ordinal, String code, String productType,
                               double amount, String currency, Integer tenorMonths, String purpose,
                               String interchangeableGroup, boolean fungible) {
    }

    /** Pool view: members of an interchangeable group share a combined cap. */
    public record InterchangeabilityGroupView(String groupKey, double combinedCap, String currency,
                                              List<String> memberCodes, int memberCount) {
    }

    public record CollateralView(Long id, Long facilityId, String collateralType, String description,
                                 double marketValue, double haircut, double effectiveValue,
                                 String perfectionStatus, String valuationDate, String owner) {
    }
}
