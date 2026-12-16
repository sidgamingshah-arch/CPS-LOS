package com.helix.limit.dto;

import java.util.List;

/**
 * The exposure-norm evaluation request (B4, {@code POST /api/limits/norms/evaluate}). The caller states the DEAL —
 * its main-line proposed facilities, its collateral and the obligor's other live credit decisions — and
 * limit-service supplies everything else: the governed thresholds (the jurisdiction's EXPOSURE_LIMITS pack), the
 * book (its own limit trees), the obligor classification (counterparty-service) and the FX (its own table).
 */
public final class NormDtos {

    private NormDtos() {
    }

    /** One main-line proposed facility (sublimits are carved inside their parent and are not listed). */
    public record NormFacilityLine(String reference, String facilityType, Double amount, String currency) {
    }

    /** One collateral of the deal at its effective (post-haircut) value, in {@code currency}. */
    public record NormCollateralLine(String reference, String collateralType, Double effectiveValue,
                                     String currency) {
    }

    /**
     * One of the obligor's OTHER live credit decisions (PENDING_APPROVAL or approving) as decision-service's
     * obligor aggregate counted it. An application already in the limit book is counted through the book, once.
     */
    public record NormPipelineLine(String applicationRef, Double amount, String currency, String basis) {
    }

    /**
     * @param applicationRef  the deal; its own limit tree, if one exists, is left out of the book (the proposed
     *                        facilities replace it)
     * @param counterpartyRef the obligor (the limit book's cif)
     * @param jurisdiction    whose EXPOSURE_LIMITS pack governs the thresholds
     */
    public record NormEvaluateRequest(String applicationRef, String counterpartyRef, String jurisdiction,
                                      List<NormFacilityLine> facilities, List<NormCollateralLine> collaterals,
                                      List<NormPipelineLine> pipeline) {
    }
}
