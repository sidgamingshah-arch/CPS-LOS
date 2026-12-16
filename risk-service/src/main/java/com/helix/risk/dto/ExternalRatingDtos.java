package com.helix.risk.dto;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;

/** Vendor-shaped payloads and request bodies of the internal-rating-system adapter (roadmap D1). */
public final class ExternalRatingDtos {

    private ExternalRatingDtos() {
    }

    /**
     * The grade as the bank's rating system states it (the INBOUND half of the contract, docs/INTEGRATIONS.md): its
     * own field names, pre-canonical. Delivered either as the synchronous answer to a rating request or pushed to
     * {@code POST /api/risk/external-rating/ingest} inside an {@code Envelope}. {@code status} is the system's
     * answer to the request (RATED · PENDING · INSUFFICIENT_DATA · REJECTED); only a RATED answer carries a grade.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RawExternalGrade(String systemCode, String applicationReference, String counterpartyRef,
                                   String requestId, String status, String externalRef, String idempotencyKey,
                                   String grade, Double pd, Double lgd, String rationale, String approvalStatus,
                                   String approvedBy, String ratedAt, String modelVersion, String message,
                                   java.util.List<String> missingFields) {
    }

    /** Body of {@code POST /api/risk/{ref}/external-rating/authorisations} (the MAKER's proposal). */
    public record ProposeAuthorisation(String kind, String proposedGrade, String reasonCode, String reason) {
    }

    /** Body of {@code POST /api/risk/external-rating/authorisations/{id}/decision} (the CHECKER's decision). */
    public record DecideAuthorisation(Boolean approve, String note) {
    }
}
