package com.helix.decision.commodity;

import com.helix.common.facility.IslamicContract;
import com.helix.common.web.ApiException;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.FacilityViewDto;
import com.helix.decision.entity.CommodityTrade;
import com.helix.decision.repo.CommodityTradeRepository;
import com.helix.decision.service.ShariaReviewService;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;

/**
 * Theme T2: the one guard on the money of an Islamic deal, called at CAD limit release ({@code CadService}) and at
 * drawdown release ({@code DisbursementService}).
 * <ul>
 *   <li>A conventional deal passes, unchanged: its facility types are classified strictly, which on canonical codes in a
 *       warm vocabulary is no read at all.</li>
 *   <li>An ISLAMIC deal whose Sharia verdict is not APPROVED is refused with the verdict's own code
 *       (SHARIA_APPROVAL_REQUIRED / SHARIA_REJECTED / SHARIA_REVIEW_STALE); a MIXED deal is 409 ISLAMIC_DEAL_MIXED.</li>
 *   <li>A MURABAHA facility whose commodity has not been SOLD to the customer is 409 MURABAHA_SALE_NOT_COMPLETED, naming
 *       the facilities: the bank releases the deferred-payment money only for a sale it has made.</li>
 * </ul>
 * A product processor's direct UTILISE at limit-service is not covered here (an open question for the owner; a jurisdiction's
 * Islamic-finance content may recommend {@code release_required_for_utilisation: true}). It reads and writes nothing else.
 */
@Component
public class ShariaMoneyGate {

    private final UpstreamClient upstream;
    private final ShariaReviewService sharia;
    private final CommodityTradeRepository trades;

    public ShariaMoneyGate(UpstreamClient upstream, ShariaReviewService sharia, CommodityTradeRepository trades) {
        this.upstream = upstream;
        this.sharia = sharia;
        this.trades = trades;
    }

    /** The code a verdict refuses with, or null when it is APPROVED (or NOT_APPLICABLE). */
    public static String refusalCode(Map<String, Object> verdict) {
        String status = verdict == null ? null : String.valueOf(verdict.get("status"));
        if ("APPROVED".equals(status) || "NOT_APPLICABLE".equals(status)) return null;
        if ("REJECTED".equals(status)) return "SHARIA_REJECTED";
        if ("STALE".equals(status)) return "SHARIA_REVIEW_STALE";
        Object refusal = verdict == null ? null : verdict.get("refusal");
        return refusal == null ? "SHARIA_APPROVAL_REQUIRED" : String.valueOf(refusal);
    }

    /**
     * Refuse the money act when the deal is Islamic and the review or a Murabaha sale is missing.
     *
     * @param facilityRefs the facilities the act moves money on (a drawdown's one facility), or null for the whole deal
     * @param act          the act, for the refusal text ("limit release", "the drawdown release")
     */
    public void require(String reference, List<String> facilityRefs, String act) {
        DealEnvelopeDto env = upstream.envelope(reference);
        List<String> types = new ArrayList<>();
        if (env != null && env.facilities() != null) {
            for (FacilityViewDto f : env.facilities()) if (f.facilityType() != null) types.add(f.facilityType());
        }
        List<String> all = withSublimits(types, env);
        IslamicContract.Composition c = sharia.composition(all);
        if (c == IslamicContract.Composition.NONE) return;
        if (c == IslamicContract.Composition.MIXED) {
            throw ApiException.conflict("ISLAMIC_DEAL_MIXED: " + act + " of " + reference + " is refused — the deal mixes "
                    + "Islamic and conventional facility types (" + String.join(", ", new LinkedHashSet<>(all)) + ")");
        }
        Map<String, Object> v = sharia.verdict(reference);
        String code = refusalCode(v);
        if (code != null) {
            throw ApiException.conflict(code + ": " + act + " of " + reference + " waits for the Sharia board's approval"
                    + " — " + v.get("reason"));
        }
        List<String> unsold = new ArrayList<>();
        for (FacilityViewDto f : env.facilities()) {
            if (facilityRefs != null && !facilityRefs.contains(f.reference())) continue;
            if (sharia.contractOf(f.facilityType()) != IslamicContract.MURABAHA) continue;
            boolean sold = false;
            for (CommodityTrade t : trades.findByApplicationReferenceAndFacilityRefOrderByTradeNoAsc(reference, f.reference())) {
                if (CommodityMurabahaService.SOLD.equals(t.getStatus())) sold = true;
            }
            if (!sold) unsold.add(f.reference());
        }
        if (!unsold.isEmpty()) {
            throw ApiException.conflict("MURABAHA_SALE_NOT_COMPLETED: " + act + " of " + reference + " waits for the sale "
                    + "of the commodity to the customer on " + com.helix.common.web.HumanText.list(unsold)
                    + ". In a Murabaha the bank sells what it has bought and owns, and only then is the deferred price's "
                    + "money released; record the purchase, the broker's ownership confirmation and the sale first");
        }
    }

    private static List<String> withSublimits(List<String> types, DealEnvelopeDto env) {
        LinkedHashSet<String> out = new LinkedHashSet<>(types);
        if (env != null && env.facilities() != null) {
            for (FacilityViewDto f : env.facilities()) {
                if (f.sublimits() == null) continue;
                for (UpstreamClient.SublimitViewDto sl : f.sublimits()) {
                    if (sl.productType() != null && !sl.productType().isBlank()) out.add(sl.productType());
                }
            }
        }
        return new ArrayList<>(out);
    }
}
