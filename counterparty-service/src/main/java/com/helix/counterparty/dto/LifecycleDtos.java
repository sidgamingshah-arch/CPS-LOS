package com.helix.counterparty.dto;

import jakarta.validation.constraints.NotBlank;

import java.util.List;
import java.util.Map;

/**
 * Wire records for the counterparty lifecycle surface (R10-F): segment reclassification
 * (maker-checker), relending to a closed obligor, the deal re-rate flags a reclassification raises,
 * and the lifecycle-history read.
 */
public final class LifecycleDtos {

    private LifecycleDtos() {
    }

    // ---------------------------------------------------------------- requests

    public record ReclassifyRequest(@NotBlank String toSegment, @NotBlank String reason) {
    }

    /** Approve / reject decision on a proposed reclassification (checker side). */
    public record DecisionRequest(String note) {
    }

    /**
     * Relend (reopen) a CLOSED obligor for new business.
     *
     * @param overrideClosureBlock deliberately pass a forbidden closure-category block (e.g. a
     *        closure misclassified as FRAUD by the free-text keyword classifier). Permitted only
     *        for an actor holding a role in {@code RELEND_POLICY.overrideAuthorityRoles}, and only
     *        with an {@code overrideJustification}; both the override and its justification are
     *        stamped on the lifecycle history and the audit trail.
     */
    public record RelendRequest(@NotBlank String reason, String note, boolean overrideClosureBlock,
                                String overrideJustification) {
    }

    public record ClearFlagRequest(@NotBlank String note) {
    }

    // ---------------------------------------------------------------- views

    /**
     * One deal in the impact assessment.
     *
     * @param impact BLOCK (refuses the reclassification) | RERATE | REVIEW | IGNORE
     */
    public record AffectedDeal(String applicationRef, String status, String segment, String facilityType,
                               double requestedAmount, String currency, String impact) {
    }

    public record ReclassificationView(Long id, Long counterpartyId, String counterpartyRef,
                                       String fromSegment, String toSegment, String reason, String status,
                                       String proposedBy, String proposedAt, String decidedBy,
                                       String decidedAt, String decisionNote,
                                       List<AffectedDeal> affectedDeals, String dealBookVisibility,
                                       int flagsRaised, List<String> warnings,
                                       Map<String, Object> profileImpact) {
    }

    public record RerateFlagView(Long id, Long counterpartyId, String counterpartyRef, String applicationRef,
                                 String applicationStatus, String flagType, String status,
                                 String fromSegment, String toSegment, String reason, String raisedBy,
                                 String raisedAt, String clearedBy, String clearedAt, String clearNote,
                                 Long reclassificationId) {
    }

    /**
     * @param id the {@code counterparty_lifecycle_events} row id, or NULL for an AUDIT_TRAIL row —
     *           an audit_events id in this field would collide with a lifecycle-event id in the
     *           same list (two independent identity sequences); {@code source} is the discriminator
     * @param source PERSISTED for a transition this unit owns, AUDIT_TRAIL for one recovered from
     *               the append-only audit log (creation, closure, drop) so the history is complete
     */
    public record LifecycleEventView(Long id, String counterpartyRef, String eventType, String fromValue,
                                     String toValue, String reason, String actor, String actorType,
                                     String occurredAt, String source, Map<String, Object> detail) {
    }

    /** How the closure that put this obligor into CLOSED was categorised, per RELEND_POLICY. */
    public record ClosureAssessment(String closedBy, String closedAt, String closeReason, String category,
                                    boolean categorised, boolean reopenForbidden, String basis) {
    }

    /**
     * The gate risk/origination/limit consult before booking new business against a counterparty.
     * Deterministic, read-only; no figure is computed or touched here.
     */
    public record NewBusinessEligibility(Long counterpartyId, String reference, String recordType,
                                        String lifecycleStatus, String kycStatus, String segment,
                                        boolean eligible, List<String> blockers, boolean relendRequired,
                                        boolean relendable, ClosureAssessment closure,
                                        List<String> advisories) {
    }

    public record LifecycleHistoryView(Long counterpartyId, String reference, String legalName,
                                       String recordType, String lifecycleStatus, String segment,
                                       NewBusinessEligibility newBusiness,
                                       List<LifecycleEventView> events,
                                       List<ReclassificationView> reclassifications,
                                       List<RerateFlagView> openFlags) {
    }
}
