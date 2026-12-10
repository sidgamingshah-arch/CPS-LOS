package com.helix.origination.dto;

import jakarta.validation.constraints.NotBlank;

import java.time.LocalDate;
import java.util.List;

/**
 * Requests and read models for the two INBOUND collateral seams: unauthenticated e-mail and the
 * COLLATERAL_REGISTRY charge search. Nothing here carries an authoritative figure.
 */
public final class CollateralInboundDtos {

    private CollateralInboundDtos() {
    }

    // ================================================================ inbound mail

    /**
     * The named-human accept gate for an inbound mail.
     *
     * <p>{@code reference} is the deal the human files it against. It may confirm or OVERRIDE the
     * matcher's suggestion, and it is REQUIRED when the matcher resolved nothing — a mail is never
     * filed against a guessed deal. {@code promoteAttachments} (default true) decides whether the
     * quarantined attachment bytes become real governed documents; a human who wants the mail on
     * file but not its attachment sets it false.
     */
    public record AcceptMailRequest(String reference, Boolean promoteAttachments,
                                    String documentKind, String note) {
    }

    /** The named-human reject gate — the mail stays on file as evidence it arrived. */
    public record RejectMailRequest(String note) {
    }

    /** What an accept produced: the mail, and the governed documents it was promoted into. */
    public record MailAcceptResult(Long mailItemId, String status, String acceptedReference,
                                   List<PromotedDocument> promotedDocuments, List<String> warnings) {
    }

    /** One quarantined attachment promoted into the governed document lane by a named human. */
    public record PromotedDocument(Long attachmentId, Long documentId, Long storedDocId,
                                   String filename, String classifiedType, String extractionMethod,
                                   String sha256) {
    }

    // ================================================================ charge registry

    /**
     * Binds a holding to its registry-side asset identifier so a COLLATERAL_REGISTRY search can
     * match it. A named-human act (audited); it writes no figure and makes no finding.
     */
    public record BindRegistryAssetRequest(@NotBlank String registryAssetId) {
    }

    /**
     * The named-human gate over a registry-reported prior charge.
     *
     * <p>{@code acknowledge} true records that the bank DOES rank behind another charge holder
     * ({@code Collateral.priorChargeStatus = CONFIRMED}); false DISMISSES the finding (a mis-match,
     * a satisfied charge the registry has not cleared, our own charge under an old holder name).
     * {@code ourRanking} is the bank's resulting charge ranking as the human determined it.
     *
     * <p>{@code supersedesSearchId} is the explicit supersede: while the holding carries a CONFIRMED
     * ruling made on a DIFFERENT search, confirming this finding is refused (409) unless it names
     * that search here, and a dismissal leaves the confirmed ruling standing unless it names it. A
     * reference that does not name the confirmed ruling on file is refused too.
     */
    public record RegistryFindingReviewRequest(boolean acknowledge, Integer ourRanking, String note,
                                               Long supersedesSearchId) {
    }

    /**
     * Charge posture for a deal — <b>COVERAGE, not presence</b>.
     *
     * <p>This shape exists because reporting a deal-level {@code searched} boolean derived from
     * "did any search row come back" cannot distinguish a PARTIALLY searched deal from a fully
     * searched clean one: one holding searched clean out of four read as searched, with no mention
     * of the other three. So the counts are published, the status is one of four named states, and
     * {@code caveats} is driven by the coverage gap — never gated on the finding list being empty.
     *
     * @param holdings             every holding in scope for the deal
     * @param registrableHoldings  those a charge registry can be searched for
     * @param searchedHoldings     registrable holdings with at least one COMPLETED search of the
     *                             registry identifier they are bound to now
     * @param unsearchedHoldings   {@code registrableHoldings - searchedHoldings}
     * @param searchCoverage       searched / registrable, 0..1 (0.0 when nothing is registrable)
     * @param searchStatus         NOT_APPLICABLE | NOT_SEARCHED | PARTIALLY_SEARCHED | FULLY_SEARCHED
     * @param priorChargeHoldings  holdings whose LATEST search reports a prior charge
     * @param pendingReviewFindings prior-charge findings still awaiting a named human (every search)
     * @param confirmedPriorCharges holdings carrying a CONFIRMED ruling no human has superseded —
     *                             read from the per-search rulings, not the Collateral's single slot
     * @param dismissedFindings    holdings carrying at least one dismissed finding (per-search rulings)
     * @param unsearchedHoldingIds the specific holdings nobody searched — named, not just counted
     * @param caveats              what this posture does NOT cover; non-empty whenever coverage < 1
     */
    public record ChargePosture(String applicationReference, int holdings, int registrableHoldings,
                                int searchedHoldings, int unsearchedHoldings, double searchCoverage,
                                String searchStatus, int priorChargeHoldings, int pendingReviewFindings,
                                int confirmedPriorCharges, int dismissedFindings,
                                List<Long> unsearchedHoldingIds, List<HoldingPosture> holdingsDetail,
                                List<String> caveats) {
    }

    /**
     * Per-holding charge posture.
     *
     * @param registrable      whether a charge registry can be searched for this asset class
     * @param registrableBasis {@code COLLATERAL_MASTER.chargeRegistrable} when a master authored it,
     *                         {@code ASSUMED_REGISTRABLE} when none did — an unsearched holding must
     *                         never be excused by an UNCONFIGURED default, so the assumption is
     *                         reported rather than hidden
     * @param searched         whether THIS holding has a completed search of the identifier it is
     *                         bound to now (never a deal-level flag)
     * @param searchCount      how many completed searches of that identifier are on file
     * @param supersededIdentifierSearches searches of an identifier the holding was RE-bound away
     *                         from — on file, named in a caveat, never counted as coverage
     */
    public record HoldingPosture(Long collateralId, String collateralType, String description,
                                 boolean registrable, String registrableBasis, String registryAssetId,
                                 boolean searched, int searchCount, String registrySearchStatus,
                                 LocalDate searchedAsOf, boolean priorChargeReported,
                                 String priorChargeHolder, Integer priorChargeRanking,
                                 String reviewStatus, String priorChargeStatus, Long latestSearchId,
                                 int supersededIdentifierSearches) {
    }
}
