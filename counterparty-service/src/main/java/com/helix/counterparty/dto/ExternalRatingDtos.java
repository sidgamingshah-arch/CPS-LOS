package com.helix.counterparty.dto;

import java.util.List;
import java.util.Map;

/** DTOs for the external-rating register, its provider feed and its ECRA resolution (R10-I). */
public final class ExternalRatingDtos {

    private ExternalRatingDtos() {
    }

    /**
     * The RAW vendor payload a rating-agency feed delivers, exactly as the provider shapes it
     * (loose types, vendor field names). The connector validates + maps it onto
     * {@code Canonical.IssuerRating}; nothing downstream reads this record.
     */
    public record RawExternalRatingPayload(String agency, String agencyName, String subject,
                                           String subjectId, String rating, String ratingScope,
                                           String instrument, String outlook, String action,
                                           String watch, String ratingDate, Boolean solicited,
                                           String observedAt, Map<String, Object> extras) {
    }

    /** Human decision on a fed rating: ACCEPT (it may feed the ECRA path) or REJECT. */
    public record AcceptanceRequest(String note) {
    }

    /**
     * The register as an examiner reads it: the concurrently LIVE ratings across agencies, the
     * retained superseded history, and every agency value this deployment could NOT map.
     */
    public record RegisterView(String counterpartyReference, int liveCount, int totalCount,
                               List<Long> liveIds, List<Long> supersededIds,
                               List<String> unmappedAgencyValues) {
    }

    /**
     * One LIVE rating re-resolved against the CURRENT equivalence master — so a re-authored
     * mapping is visible without re-fetching from the provider. {@code equivalenceStatus} is
     * UNMAPPED whenever no equivalence is authored for the value; the internal grade is then null,
     * never an approximation.
     */
    public record EquivalenceView(Long ratingId, String agencyCode, String agencyScaleValue,
                                  String ratingType, String acceptanceStatus, String equivalenceStatus,
                                  String internalEquivalentGrade, Integer equivalenceNotch,
                                  String equivalenceMasterRef, Integer equivalenceMasterVersion,
                                  List<String> notes) {
    }

    /**
     * The deterministic ECRA resolution for an obligor: which external rating (if any) the
     * {@code ECRA_MAPPING} rule pack would consume, the internal-ladder equivalent it resolves to,
     * and the risk weight that pack states for the resulting bucket.
     *
     * <p>{@code resolved == false} is the ordinary case for an obligor with no accepted external
     * rating. It means NOTHING is fed: the capital path stays exactly where it is today (the
     * authoritative risk weight is derived from the INTERNAL final grade by risk-service's
     * {@code CapitalEngine}), which is why an unrated obligor's risk weight is byte-identical to
     * before this register existed. {@code authoritativeCapitalUnchanged} is ALWAYS true — this
     * endpoint is a read-only projection over the same pack and never writes a capital figure.
     */
    public record EcraResolution(String counterpartyReference, boolean resolved, String reason,
                                 String selectionRule, boolean humanAcceptanceRequired,
                                 String agencyCode, String agencyScaleValue, String ratingType,
                                 String equivalenceStatus, String internalEquivalentGrade,
                                 Integer equivalenceNotch, String ecraTable, String ecraBucket,
                                 Double ecraRiskWeight, String ecraPackCode, Integer ecraPackVersion,
                                 boolean authoritativeCapitalUnchanged, List<String> unmappedAgencyValues,
                                 List<String> notes) {
    }
}
