package com.helix.risk.dto;

import jakarta.validation.constraints.NotBlank;

/**
 * Request DTOs for the standalone RAROC workflow ({@code /api/raroc-cases}). DTOs are records
 * (project convention) and the acting identity ALWAYS comes from the {@code X-Actor} header —
 * never from a body field.
 *
 * <p>Every field on {@link RarocCaseInputs} is a boxed / nullable type on purpose: on the
 * "from CP" path the inputs are seeded from an application's credit-inputs snapshot and only the
 * fields the pricer actually overrides are sent. A blank/absent value therefore means "keep the
 * seeded (or existing) value", not "set to zero" — the service merges rather than overwrites, and
 * validates the merged result.
 */
public final class RarocCaseDtos {

    private RarocCaseDtos() {
    }

    /**
     * The inputs a RAROC case captures: facility, collateral / cover, limit context, guarantor,
     * group, the assumed or quoted rating and the repayment profile.
     */
    public record RarocCaseInputs(
            // who is being priced (a prospect need not exist as a counterparty yet)
            String counterpartyRef,
            String counterpartyName,
            String jurisdiction,
            String segment,
            String sector,
            // facility
            String facilityType,
            Double requestedAmount,
            String currency,
            Integer tenorMonths,
            // collateral / cover
            String collateralType,
            Double collateralValue,
            Boolean secured,
            // repayment profile
            String repaymentProfile,
            Integer moratoriumMonths,
            // limit context
            String limitReference,
            Double limitHeadroom,
            // guarantor / group
            String guarantorName,
            Double guaranteeAmount,
            String groupReference,
            String groupName,
            // rating assumption
            String assumedGrade,
            String ratingSource,
            Double assumedDscr,
            Boolean dueDiligenceDone,
            String notes) {
    }

    /**
     * Open a case. {@code seedFromApplicationReference} is OPTIONAL: when present the inputs are
     * seeded from that application's credit-inputs snapshot (the "from CP" path) and the case
     * records that provenance — it does NOT become the case's applicationReference, which only a
     * human attach sets.
     */
    public record OpenRarocCaseRequest(String seedFromApplicationReference,
                                       RarocCaseInputs inputs) {
    }

    /** Re-quote: replace the supplied inputs on a DRAFT / PRICED case (human-stamped). */
    public record UpdateRarocInputsRequest(RarocCaseInputs inputs) {
    }

    /** Attach / convert a priced case to a real deal — the human transition. */
    public record AttachRarocCaseRequest(@NotBlank String applicationReference, String note) {
    }

    /** Withdraw a case (quote lost / abandoned). Kept for the trail; never priced again. */
    public record WithdrawRarocCaseRequest(String reason) {
    }
}
