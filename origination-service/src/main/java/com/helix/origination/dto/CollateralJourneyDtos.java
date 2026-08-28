package com.helix.origination.dto;

import jakarta.validation.constraints.NotBlank;

import java.util.List;
import java.util.Map;

/**
 * Requests + views for the ADVANCED COLLATERAL JOURNEY (R9-H): an obligor-level asset that
 * exists independently of any single deal, allocated across several borrowers / deals under a
 * server-enforced over-allocation cap, with climate attributes, cash margin for derivatives and
 * an advisory pre/post-disbursement monitoring register.
 *
 * <p>Every figure here is captured or deterministic. Nothing in this file is AI-produced, and no
 * request on it can move {@code Collateral.marketValue} — that field still moves only through the
 * collateral-intel revaluation → human-apply gate.
 */
public final class CollateralJourneyDtos {

    private CollateralJourneyDtos() {
    }

    // ============================================================ requests

    /**
     * Creates an OBLIGOR-LEVEL holding — a collateral with no owning application.
     *
     * <p>{@code haircut} is mandatory and has no code default: a supervisory haircut is a policy
     * figure the capturer states explicitly, and the deal path's legacy per-type default is
     * deliberately NOT reused here so this new path cannot become a second source of one.
     * {@code marketValue} is the asset's value AT CAPTURE — a creation, not a change; every later
     * movement routes through the revaluation → human-apply gate.
     */
    public record CreateHoldingRequest(
            @NotBlank String counterpartyRef,
            String counterpartyName,
            String jurisdiction,
            @NotBlank String collateralType,
            @NotBlank String description,
            double marketValue,
            Double haircut,
            String currency,
            String valuationDate,
            String valuationSource,
            String owner,
            String location,
            String perfectionStatus,
            String note) {
    }

    /** Allocates a slice of a holding to a deal (and optionally one facility) for one borrower. */
    public record AllocateRequest(
            @NotBlank String applicationReference,
            Long facilityId,
            String counterpartyRef,
            String counterpartyName,
            double allocatedAmount,
            String currency,
            String note) {
    }

    /** Re-allocates an ACTIVE slice to a new amount; re-checks the cap and is separately audited. */
    public record ReallocateRequest(double allocatedAmount, String note) {
    }

    /** Free-text note carrier for release / acknowledge / close / confirm transitions. */
    public record NoteRequest(String note) {
    }

    /**
     * Changes the supervisory haircut on an obligor-level holding. Its own request (and its own
     * endpoint) because the haircut sets the allocation cap, so the change is validated against the
     * live allocations rather than applied as a descriptive edit.
     */
    public record HaircutRequest(double haircut, String note) {
    }

    /**
     * Captures the climate-risk attributes of an asset. The band values are validated against the
     * governed CODE_VALUE band sets when those are authored; {@code source} is mandatory because a
     * band with no provenance is not reportable.
     */
    public record ClimateRequest(
            String physicalBand,
            String transitionBand,
            String hazard,
            @NotBlank String source,
            String asOf) {
    }

    /** Captures the insurance cover on an asset — read by the INSURANCE_EXPIRY monitoring check. */
    public record InsuranceRequest(
            @NotBlank String policyRef,
            String insurerName,
            @NotBlank String expiry) {
    }

    /**
     * Lodges CASH MARGIN against a derivative exposure. Creates the CASH_MARGIN holding and its
     * margin detail in one act. {@code haircut} defaults to zero — cash lodged as margin is held
     * at face and its cover test is the MARK (mark-to-market), not a supervisory haircut; a bank
     * that haircuts cross-currency margin passes one explicitly.
     */
    public record LodgeCashMarginRequest(
            @NotBlank String counterpartyRef,
            String counterpartyName,
            String jurisdiction,
            String description,
            double lodgedAmount,
            @NotBlank String currency,
            Double haircut,
            @NotBlank String marginType,
            @NotBlank String derivativeRef,
            String derivativeProduct,
            String csaReference,
            Double markToMarketExposure,
            String asOf,
            String note) {
    }

    /** Re-marks the derivative exposure the margin is measured against. */
    public record MarkMarginRequest(double markToMarketExposure, String asOf, String note) {
    }

    /** Marks / releases the lien over the lodged cash. */
    public record LienRequest(String lienReference, String note) {
    }

    // ============================================================ views

    public record AllocationView(
            Long id, Long collateralId, Long applicationId, String applicationReference,
            Long facilityId, String facilityReference, String counterpartyRef, String counterpartyName,
            double allocatedAmount, String currency, String status, int revisions,
            String allocatedBy, String allocatedAt, String lastChangedBy,
            String releasedBy, String releasedAt, String note) {
    }

    /** Climate attributes + their provenance. {@code advisory} until a second human confirms. */
    public record ClimateView(
            String physicalBand, String transitionBand, String hazard, String source,
            String bandDomain, String asOf, String capturedBy, String capturedAt,
            String confirmedBy, String confirmedAt, boolean advisory) {
    }

    /**
     * Cash-margin detail. {@code lodgedAmount} is READ FROM the parent holding's market value (it
     * is not stored twice); {@code coverage}/{@code shortfall}/{@code covered} are deterministic
     * arithmetic over the lodged cash and the mark, computed on read.
     */
    public record CashMarginView(
            Long id, Long collateralId, String marginType, String derivativeRef,
            String derivativeProduct, String csaReference, String currency,
            double lodgedAmount, double markToMarketExposure, double coverage, double shortfall,
            boolean covered, String lienStatus, String lienReference, String lienMarkedBy,
            String asOf, String lodgedBy, String note) {
    }

    public record MonitoringItemView(
            Long id, Long collateralId, String collateralType, String counterpartyRef,
            String applicationReference, String triggerType, String phase, String severity,
            String status, boolean advisory, String thresholdSource, Double thresholdValue,
            Double observedValue, String summary, Map<String, Object> detail,
            String raisedAt, String lastSeenAt, int occurrences,
            String acknowledgedBy, String closedBy, String closeNote) {
    }

    /** One holding with everything hanging off it — the collateral-journey row. */
    public record HoldingView(
            Long id, boolean obligorLevel, Long applicationId, String applicationReference,
            Long facilityId, String counterpartyRef, String counterpartyName, String jurisdiction,
            String collateralType, String description, String currency,
            double marketValue, double haircut, double effectiveValue,
            String valuationDate, String valuationSource, String owner, String location,
            String perfectionStatus, String perfectionDate,
            String insurancePolicyRef, String insurerName, String insuranceExpiry,
            ClimateView climate, CashMarginView cashMargin,
            double allocatedTotal, double allocationHeadroom, List<AllocationView> allocations,
            // openTriggers counts OPEN items only; an ACKNOWLEDGED one is counted separately but
            // still listed in `triggers`, so acknowledging an item visibly moves the count.
            int openTriggers, int acknowledgedTriggers, List<MonitoringItemView> triggers) {
    }

    /** A check the scan did not run, and the config key that would enable it. */
    public record SkippedCheck(String triggerType, String configKey, String reason) {
    }

    /**
     * Outcome of a monitoring scan. Deterministic and advisory: {@code raised}/{@code refreshed}/
     * {@code resolved} count register rows, never figures.
     */
    public record ScanResult(
            String scope, String scopeRef, boolean advisory, int holdingsScanned,
            int raised, int refreshed, int resolved,
            List<String> checksRun, List<SkippedCheck> checksSkipped,
            List<MonitoringItemView> openItems) {
    }

    /**
     * Collateral 360 for one obligor — every holding, what it is allocated to, what it is worth
     * after haircut, how much cover is still free, and every open trigger over it.
     */
    public record Obligor360(
            String counterpartyRef, int holdings, int obligorLevelHoldings, int dealScopedHoldings,
            double totalMarketValue, double totalEffectiveValue,
            double totalAllocated, double allocationHeadroom,
            int openTriggers, int acknowledgedTriggers,
            Map<String, Integer> triggersByType, Map<String, Integer> triggersBySeverity,
            int climateAssessed, int climateConfirmed, int cashMarginHoldings,
            double cashMarginLodged, double cashMarginShortfall,
            List<HoldingView> holdingsDetail) {
    }
}
