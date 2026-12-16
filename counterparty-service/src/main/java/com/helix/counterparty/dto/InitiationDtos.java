package com.helix.counterparty.dto;

import jakarta.validation.constraints.NotBlank;

import java.util.List;
import java.util.Map;

public final class InitiationDtos {

    private InitiationDtos() {
    }

    public record CreateProspectRequest(
            @NotBlank String legalName,
            String legalForm,
            String registrationNo,
            String pan,
            String gstin,
            String lei,
            String cin,
            @NotBlank String jurisdiction,
            @NotBlank String segment,
            String sector,
            String industry,
            String subIndustry,
            String businessSegment,
            String subSegment,
            String country,
            String borrowerType,            // NTB | ETB | DUAL_OBLIGOR (default NTB)
            boolean pep, boolean adverseMedia, boolean highRiskJurisdiction, boolean complexOwnership) {
    }

    public record DedupMatch(Long id, String reference, String legalName, String rmId, String classification,
                             String kycStatus, String lifecycleStatus, String matchType, double score, String updatedAt) {
    }

    public record DedupResult(Long prospectId, String strategy, List<String> identifierFields,
                              int matchCount, List<DedupMatch> matches) {
    }

    public record NegativeHit(String type, String value, String reason, String matchedOn) {
    }

    public record NegativeResult(boolean hit, List<NegativeHit> matches) {
    }

    public record DecisionRequest(boolean proceed, String reason) {
    }

    public record CreationSummary(Long prospectId, String legalName, String recordType, String lifecycleStatus,
                                  DedupResult dedup, NegativeResult negative, List<Map<String, Object>> externalChecks,
                                  Map<String, Object> groupExposure, Map<String, Object> industryInsight,
                                  List<String> blockers) {
    }

    /**
     * One counterparty's ownership transfer. {@code mode}: ASSIGN (default; the owning RM hands it over), CLAIM (the
     * requester asks to take it over; {@code toRm} must be the requester) or REASSIGN (an RM head moves it because the
     * owner is unavailable or has left; {@code reason} required: RM_UNAVAILABLE | RM_LEFT_ORGANISATION |
     * PORTFOLIO_REBALANCE).
     */
    public record AssignOwnershipRequest(@NotBlank String toRm, String mode, String note, String reason) {
    }

    /**
     * Book reassignment by an RM head: every counterparty owned by {@code fromRm} (or only {@code counterpartyIds},
     * each of which must be owned by {@code fromRm}) moves to {@code toRm} as one batch of REASSIGN transfers, each
     * pending the receiving RM's acceptance.
     */
    public record ReassignBookRequest(@NotBlank String fromRm, @NotBlank String toRm, @NotBlank String reason,
                                      String note, List<Long> counterpartyIds) {
    }

    /** The batch a book reassignment created. {@code superseded}: the pending transfers it replaced (ids). */
    public record BookReassignResult(String batchRef, String fromRm, String toRm, String reason, int count,
                                     List<com.helix.counterparty.entity.OwnershipAssignment> assignments,
                                     List<Long> superseded) {
    }

    /** The receiving RM's decision on a whole batch. */
    public record BatchDecisionResult(String batchRef, boolean accepted, int count,
                                      List<com.helix.counterparty.entity.OwnershipAssignment> assignments) {
    }

    /**
     * A pending transfer and who may decide it: {@code deciderActors} by name (the receiving RM for ASSIGN /
     * REASSIGN; the owning RM for CLAIM), {@code deciderRoles} by role (CLAIM only: an RM head), {@code barredActors}
     * those who may not (the claimer of a CLAIM). {@code decider} states the rule in words.
     */
    public record PendingTransferView(Long id, Long counterpartyId, String counterpartyReference, String legalName,
                                      String mode, String fromRm, String toRm, String reason, String batchRef,
                                      String requestedBy, java.time.Instant requestedAt, String note,
                                      List<String> deciderActors, List<String> deciderRoles,
                                      List<String> barredActors, String decider) {
    }

    public record CreateGroupRequest(@NotBlank String name, String groupRmId, String country, boolean multiCountry) {
    }

    public record FetchCheckRequest(String entityType, String entityName, String checkType) {
    }

    // ---- group identification (advisory, AI-assisted, PRD §1 group fetching) ----

    public record GroupCandidate(Long groupId, String reference, String name, String groupRm,
                                 int memberCount, double score, List<String> signals) {
    }

    public record SiblingCandidate(Long counterpartyId, String reference, String legalName,
                                   String country, String sector, double score, List<String> signals) {
    }

    public record GroupSuggestionResult(Long subjectId, String subjectReference, String subjectLegalName,
                                        Long currentGroupId, String currentGroupReference,
                                        List<GroupCandidate> groupMatches,
                                        List<SiblingCandidate> ungroupedSiblings,
                                        String recommendation,           // TAG_TO_EXISTING_GROUP | CREATE_NEW_GROUP | NO_STRONG_MATCH
                                        double topScore,
                                        boolean advisory,
                                        // FOUND BY SWEEP, same class as D7's six: the backend
                                        // observes whether a model appended a rationale to any
                                        // candidate's signals (llmModels non-empty) and stamps
                                        // audit.advisory(modelDrafted, ..) with it, but published
                                        // only `advisory` — true on every result. The Groups screen
                                        // therefore hard-coded an AI chip over candidates, scores,
                                        // recommendation and topScore that are deterministic on
                                        // BOTH branches. Nothing here moves either way: a human
                                        // still tags the group.
                                        boolean llmDrafted) {
    }
}
