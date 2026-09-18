package com.helix.decision.dto;

import com.helix.decision.entity.IcrCountryReview;
import com.helix.decision.entity.IcrReviewLine;

import java.util.List;

/** Request / response records for the country ICR review + simultaneous FI renewal. */
public final class IcrDtos {

    private IcrDtos() {
    }

    /**
     * Open a country ICR review. {@code country} is the ISO code held on the FI counterparty
     * records; {@code jurisdiction} selects the DOA_MATRIX pack that routes the renewal
     * (defaults to the jurisdiction the tagged deals themselves carry).
     */
    public record CreateReviewRequest(String country, String jurisdiction, String currency, String asOf) {
    }

    /**
     * One reviewed FI LINE's proposed renewal outcome. A single FI can hold more than one
     * FI_ICR-tagged deal (a renewal proposal copied from an FI_ICR deal is itself FI_ICR-tagged),
     * so the review has one line PER DEAL and {@code applicationReference} is the unambiguous
     * key. {@code counterpartyRef} alone is still accepted — and is the ergonomic case — but only
     * while it identifies exactly one line in the review; otherwise the proposal is refused and
     * names the deals to disambiguate between.
     */
    public record ProposeLine(String counterpartyRef, String applicationReference, String outcome,
                              Double proposedAmount, Double proposedRate, Integer proposedTenorMonths,
                              String proposedExpiryDate, String note) {
    }

    /** The simultaneous renewal proposal: every reviewed FI gets its own outcome. */
    public record ProposeRenewalRequest(List<ProposeLine> lines, String note) {
    }

    /** The single governed decision over the whole proposal (one named human, per-FI outcomes). */
    public record DecideRenewalRequest(String note) {
    }

    /**
     * A review with its FI lines and the small set of derived reconciliation totals the screen
     * shows. Totals are sums of QUOTED figures — nothing is re-derived from a model.
     */
    public record ReviewView(IcrCountryReview review, List<IcrReviewLine> lines,
                             int renewedCount, int declinedCount, int blockedCount,
                             int pendingCount, List<String> findings) {
    }
}
