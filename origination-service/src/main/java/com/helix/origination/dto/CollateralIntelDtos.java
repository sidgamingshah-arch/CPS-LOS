package com.helix.origination.dto;

import jakarta.validation.constraints.NotBlank;

public final class CollateralIntelDtos {

    private CollateralIntelDtos() {
    }

    /**
     * Collateral-document extraction request. The document text comes from EITHER:
     * <ul>
     *   <li>{@code text} — typed / pasted free text (no OCR; assumed already extracted), or</li>
     *   <li>{@code documentId} — a Document already uploaded via {@code /documents/upload}, whose
     *       real extracted text (PDFBox / UTF-8 / OCR) is fed to the SAME extraction pipeline. The
     *       upload creates a first-class DMS-backed Document that also appears in the deal's
     *       document list. When supplied, {@code documentId} takes precedence over {@code text}.</li>
     * </ul>
     * At least one of the two must be present; validated in the service.
     */
    public record ExtractCollateralRequest(
            @NotBlank String documentKind,    // VALUATION_REPORT | TITLE_DEED | INSURANCE_POLICY | VEHICLE_RC | BOND_CERT | PG_DEED
            String text,
            Long documentId) {
    }

    /** Edits applied at confirm time — null keeps the extracted value. */
    public record ConfirmCollateralExtractionRequest(
            String description,
            Double marketValue,
            String valuationDate,
            String valuationSource,
            Double haircut,
            String owner,
            String location,
            String perfectionStatus,
            Long facilityId,
            String note) {
    }

    public record RevalueRequest(
            double newMarketValue,
            double drawnExposure,
            String effectiveDate,
            String trigger,            // VALUATION_UPDATE | FX_REVAL | EXPOSURE_INCREASE | PERIODIC | MARKET_DATA
            Double ltvThreshold,       // optional override; otherwise resolved from COLLATERAL_MASTER
            String note) {
    }

    public record ReviewRequest(boolean apply, String note) {
    }

    /**
     * Binds a collateral holding to a market instrument so an inbound MARKET_DATA observation can
     * be matched to it. A named-human act (audited); it writes no figure — {@code quantity} only
     * says how a PER-UNIT quote is scaled, and the market value itself still moves solely through
     * the revalue -> human-apply gate.
     */
    public record BindInstrumentRequest(
            @NotBlank String instrumentRef,
            Double quantity) {
    }

    /**
     * Provenance of a FEED-DRIVEN revaluation — stamped onto the {@code CollateralRevaluation} row
     * so the origin of the figure is auditable. {@code null} for a human-captured revaluation.
     */
    public record RevaluationProvenance(
            String instrumentRef,
            String sourceSystem,
            String sourceVendor,
            String sourceReference,
            String payloadVersion,
            java.time.LocalDate observationAsOf,
            Double observedUnitValue,
            String observedUnit) {
    }
}
