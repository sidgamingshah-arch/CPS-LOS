package com.helix.limit.dto;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Positive;

import java.util.List;
import java.util.Map;

public final class Dtos {

    private Dtos() {
    }

    public record CreateRootRequest(
            @NotBlank String cif, String applicationRef, Long groupId,
            @NotBlank String code, @Positive double sanctionedAmount, @NotBlank String currency,
            Integer tenorMonths, String segment, String sector, String country, boolean fungible) {
    }

    /**
     * @param revolving BOXED on purpose. A primitive here made an OMITTED field bind to {@code false}
     *                  and be recorded as {@code EXPLICIT} — a named human's determination, and the
     *                  one provenance re-resolution refuses to correct. Null means "not stated", and
     *                  the flag is then resolved from the governed {@code FACILITY_MASTER} exactly as
     *                  a built tree's node is. Every existing caller states it, so nothing moves.
     */
    public record AddChildRequest(
            @NotBlank String code, String productType, String classification, Boolean revolving,
            @Positive double sanctionedAmount, @NotBlank String currency, Integer tenorMonths,
            String seniority, boolean fungible, String interchangeableGroup) {
    }

    /**
     * @param revolvingSource     HOW {@code revolving} was decided — see
     *                            {@code com.helix.limit.entity.RevolvingSource}
     * @param revolvingDetermined whether {@code revolving} is a determination at all. False means
     *                            the {@code false} beside it is a conservative DEFAULT (nothing
     *                            could resolve the type), which is a materially different statement
     *                            from "this line does not revolve" — it decides whether the line is
     *                            measured on the current balance or on never-decreasing gross
     *                            lifetime draws.
     * @param releaseRequired     P0-1d: TRUE when the node was built SANCTIONED (the pack key
     *                            {@code release_required_for_utilisation} was on); NULL on a node built
     *                            ACTIVE — it never needed a release. Additive, nullable.
     * @param releasedBy          the named human whose release moved the node SANCTIONED → ACTIVE; NULL
     *                            until then, and always NULL on a node that never needed a release
     * @param releasedAt          when that release happened (ISO-8601 instant); NULL as {@code releasedBy}
     */
    public record NodeView(Long id, String reference, Long parentId, Long rootId, int level, String code,
                           String productType, boolean revolving, double sanctioned, String currency,
                           double baseAmount, double outstanding, double reserved, double available,
                           boolean fungible, String interchangeableGroup, String status, Integer tenorMonths,
                           String expiryDate, String seniority,
                           String revolvingSource, boolean revolvingDetermined,
                           Boolean releaseRequired, String releasedBy, String releasedAt) {
    }

    /**
     * Outcome of re-resolving revolving provenance for one application's limit tree.
     *
     * @param totalNodes          every node in the tree, governed or not
     * @param examined            nodes considered (product lines whose provenance is not already governed)
     * @param adopted             nodes that took the governed {@code FACILITY_MASTER} answer
     * @param flipped             of those, how many had their {@code revolving} flag actually change
     * @param stillUndetermined   nodes the governed master still cannot answer for
     * @param facilityMasterRead  whether config ANSWERED. When false nothing is touched at all: an
     *                            outage must never withdraw a determination that was already made.
     * @param changes             one line per adopted node, naming the node and the transition.
     *                            An adopted node's OWN utilisation basis and own {@code available}
     *                            are corrected; the {@code cumulativeDrawn} its ancestors already
     *                            accrued is NOT rewritten, so the obligor root keeps measuring
     *                            itself on gross lifetime draws. That is a separate, pre-existing
     *                            defect in the roll-up arithmetic, not something a provenance field
     *                            can fix.
     * @param refusedHeadroomReducing one line per node whose GOVERNED answer was refused because
     *                            adopting it would flip {@code revolving} true → false and move an
     *                            already-drawn line onto the never-decreasing {@code cumulativeDrawn}.
     *                            Re-resolution is a ratchet: it may only ever restore headroom. Such
     *                            an answer is REPORTED and audited rather than applied — nothing in
     *                            this unit applies it, deliberately, because taking headroom off a
     *                            drawn line belongs behind a governed maker-checker action.
     */
    public record RevolvingReresolution(String applicationRef, int totalNodes, int examined, int adopted,
                                        int flipped, int stillUndetermined, boolean facilityMasterRead,
                                        List<String> changes, List<String> refusedHeadroomReducing) {
    }

    public record TreeView(String cif, String baseCurrency, double totalSanctionedBase, double totalOutstandingBase,
                           double totalAvailableBase, List<NodeView> nodes, List<RollupGroup> interchangeabilityGroups) {
    }

    public record RollupGroup(String groupKey, double combinedCap, double combinedOutstanding, List<String> members) {
    }

    // ---- transaction (product-processor) APIs ----

    public record ValidationCheck(String name, boolean pass, String detail) {
    }

    public record ValidationResult(boolean success, String lineId, String message, List<ValidationCheck> checks,
                                   double available, String currency, List<String> terms) {
    }

    public record UtilisationAction(@NotBlank String lineId, @NotBlank String action,
                                    @Positive double amount, String currency, String transactionRef) {
    }

    public record UtilisationRequest(@NotBlank String cif, List<UtilisationAction> actions,
                                     String productProcessor, boolean overrideFlag) {
    }

    public record ActionResult(String lineId, String action, boolean success, String message,
                               double newOutstanding, double newAvailable) {
    }

    public record UtilisationResponse(String cif, boolean success, List<ActionResult> results) {
    }

    public record ExtendRequest(@NotBlank String expiryDate) {
    }

    public record FreezeRequest(String reason) {
    }

    public record ApplicationStatusResult(String applicationRef, String targetStatus,
                                          int affectedCount, int totalNodes, List<String> affectedRefs) {
    }

    public record ExposureCheckResult(boolean withinNorms, List<ValidationCheck> checks, Map<String, Object> norms) {
    }
}
