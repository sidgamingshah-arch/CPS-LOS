package com.helix.risk.dto;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;

import java.util.List;
import java.util.Map;

/** Snapshot fetched from origination-service to rate, capitalise and price a deal. */
@JsonIgnoreProperties(ignoreUnknown = true)
public record CreditInputsDto(
        String applicationReference,
        Long counterpartyId,
        String counterpartyRef,
        String counterpartyName,
        String jurisdiction,
        String segment,
        String sector,
        String facilityType,
        double requestedAmount,
        String currency,
        int tenorMonths,
        String collateralType,
        double collateralValue,
        boolean secured,
        boolean spreadConfirmed,
        Map<String, Double> latestFinancials,
        Map<String, Double> ratios,
        Map<String, Double> trends,
        // ---- multi-facility / multi-collateral enrichment (additive, nullable) ----
        // The full proposed-facility list and the full collateral cover the deal envelope already
        // aggregates. When present with 2+ facilities, capital is computed PER FACILITY and
        // aggregated; when null/empty/single these are ignored and the single requestedAmount path
        // (byte-identical to the historical behaviour) is used.
        List<FacilityInput> facilities,
        List<CollateralInput> collaterals,
        // ---- annualisation provenance of the figures above (additive, nullable) ----
        // origination resolves the latest period's length (SUPPLIED_MONTHS -> DERIVED_FROM_DATES ->
        // FULL_YEAR, refusing an unreadable span rather than defaulting) and publishes both fields on
        // /credit-inputs. This record did not DECLARE them, and @JsonIgnoreProperties(ignoreUnknown)
        // meant Jackson dropped them without a word: a six-month interim arrived here as a full year
        // and nothing in the rating path could tell a restated run-rate from the statement's own
        // figures. Declaring them ends the silent drop.
        /** The latest period's length in months, or null when the spread predates length capture. */
        Integer latestPeriodMonths,
        /** The factor the latest period's FLOW lines were annualised by before {@link #ratios()} was
         *  computed. 1.0 means the flows are the statement's own; anything else means they are a
         *  restated annual run-rate. NEVER read a null as 1.0 — null is "the spread does not say",
         *  which is a weaker claim than "the period was a full year". */
        Double latestAnnualisationFactor) {

    public double ratio(String key) {
        return ratios == null ? 0.0 : ratios.getOrDefault(key, 0.0);
    }

    public double financial(String key) {
        return latestFinancials == null ? 0.0 : latestFinancials.getOrDefault(key, 0.0);
    }

    /**
     * Whether this snapshot states the annualisation footing of its own figures at all. False for a
     * spread recorded before the period length was captured — and it must NOT be conflated with a
     * full-year footing, which is {@code annualisationKnown() && !annualised()}.
     *
     * <p>This and {@link #annualised()} exist so that no consumer has to re-derive the three-way
     * distinction (restated / as reported / not stated) from two nullable fields and accidentally
     * read a null as 1.0. Nothing in risk-service reads them YET: the remaining step is one line on
     * {@code RatingEngine}'s {@code quantitativeSource} provenance block, so the footing is ECHOED
     * on the rating and not merely carried into it. That file is outside this change.
     */
    public boolean annualisationKnown() {
        return latestPeriodMonths != null && latestAnnualisationFactor != null;
    }

    /**
     * Whether the flow figures behind {@link #ratios()} were RESTATED to an annual footing — i.e.
     * the latest period is a part-year (or over-year) one. False when the footing is the statement's
     * own AND when it is unknown; use {@link #annualisationKnown()} to tell those two apart.
     */
    public boolean annualised() {
        return annualisationKnown() && latestAnnualisationFactor != 1.0;
    }

    /** One proposed facility (ref/type/amount) from the deal envelope. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record FacilityInput(Long id, String reference, String facilityType, double amount,
                                String currency, int tenorMonths, boolean primary) {
    }

    /** One collateral item; {@code facilityId} links it to a facility (else it pools to the deal). */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CollateralInput(Long facilityId, String collateralType, double marketValue) {
    }
}
