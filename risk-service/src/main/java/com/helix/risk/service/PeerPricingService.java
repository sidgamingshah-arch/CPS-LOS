package com.helix.risk.service;

import com.helix.common.facility.FacilityTypeResolver;
import com.helix.risk.client.RiskMasterClient;
import com.helix.risk.client.RiskMasterClient.MasterRecordDto;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Deterministic PEER / BENCHMARK pricing lookup — the second of the dual-approach prices.
 *
 * <p>Reads the {@code PEER_PRICING} master (config-service) keyed by segment / rating / product and
 * resolves a benchmark all-in rate (or a spread over the cost of funds). This is a plain master
 * value, NOT a model output — no GenAI is involved; it is presented alongside the deterministic
 * RAROC price so a human sees both, and is never silently blended into the authoritative figure.
 *
 * <p>Fail-soft: if the master is absent / unreachable / has no matching record, the resolution
 * reports {@code available=false} and the pricing view simply shows only the RAROC price.
 *
 * <p>The product component of the record key is resolved {@code LITERAL_THEN_CANONICAL}
 * ({@link FacilityTypeResolver}) — see {@link #candidateKeys}. Without it a deal typed {@code LC}
 * silently skipped a benchmark authored under {@code LETTER_OF_CREDIT} and degraded to the broader
 * segment/grade record, which is the same class of miss as the fund/non-fund and CCF ones: a wrong
 * DEFAULT rather than an error.
 */
@Service
public class PeerPricingService {

    private final RiskMasterClient masters;
    private final FacilityTypeResolver facilityTypes;

    public PeerPricingService(RiskMasterClient masters, FacilityTypeResolver facilityTypes) {
        this.masters = masters;
        this.facilityTypes = facilityTypes;
    }

    /**
     * Resolve the peer/benchmark price for a deal segment/grade/product.
     *
     * @param costOfFunds the deal's resolved cost of funds — used when the record carries a spread
     *                    over funding rather than an absolute all-in rate.
     * @return a JSON-ready block: {@code available} + (when available) {@code peerRate},
     *         {@code matchedKey}, {@code spreadBps}/{@code allInRateBps}, {@code source}.
     */
    public Map<String, Object> resolve(String segment, String grade, String facilityType, double costOfFunds) {
        List<MasterRecordDto> all = masters.listActive("PEER_PRICING");
        Map<String, Object> out = new LinkedHashMap<>();
        if (all.isEmpty()) {
            out.put("available", false);
            out.put("reason", "no PEER_PRICING master configured");
            return out;
        }
        Map<String, MasterRecordDto> byKey = new LinkedHashMap<>();
        for (MasterRecordDto m : all) {
            if (m.recordKey() != null) {
                byKey.put(m.recordKey().toUpperCase(), m);
            }
        }
        String seg = up(segment);
        String gr = up(grade);
        String ft = up(facilityType);
        // Most-specific match first, degrading to the broadest 'default' record.
        for (String key : candidateKeys(seg, gr, ft)) {
            MasterRecordDto m = byKey.get(key);
            if (m == null || m.payload() == null) {
                continue;
            }
            Double allInBps = num(m.payload().get("allInRateBps"));
            Double spreadBps = num(m.payload().get("spreadBps"));
            Double peerRate;
            if (allInBps != null) {
                peerRate = allInBps / 10_000.0;
            } else if (spreadBps != null) {
                peerRate = costOfFunds + spreadBps / 10_000.0;
            } else {
                continue;   // record carries neither an all-in rate nor a spread — skip
            }
            out.put("available", true);
            out.put("matchedKey", m.recordKey());
            out.put("peerRate", round6(peerRate));
            if (allInBps != null) {
                out.put("allInRateBps", allInBps);
            }
            if (spreadBps != null) {
                out.put("spreadBps", spreadBps);
            }
            out.put("costOfFunds", round6(costOfFunds));
            out.put("source", m.payload().get("source") == null ? "" : String.valueOf(m.payload().get("source")));
            out.put("basis", allInBps != null ? "ALL_IN_RATE" : "SPREAD_OVER_COST_OF_FUNDS");
            return out;
        }
        out.put("available", false);
        out.put("reason", "no PEER_PRICING record matched segment/grade/product");
        return out;
    }

    /**
     * The degrade chain of {@code PEER_PRICING} record keys, most specific first, with
     * {@code LITERAL_THEN_CANONICAL} applied to the facility-type component.
     *
     * <p>The facility-type-bearing tiers are tried TWICE — the type exactly as the deal carries it,
     * then (only if the vocabulary declares one) its canonical code — and the canonical variant sits
     * immediately after its own literal, INSIDE the same specificity tier. That ordering is the rule:
     * a bank that authors {@code MID_CORPORATE:BBB:LC} keeps it, byte for byte, because the literal
     * key is attempted first and returns; a deal typed {@code LC} where only
     * {@code MID_CORPORATE:BBB:LETTER_OF_CREDIT} is authored now finds it instead of silently
     * degrading to the segment/grade record. Putting the canonical variant at the END of the chain
     * instead would let a BROADER record beat a more specific one, which is a different (and wrong)
     * answer.</p>
     *
     * <p>{@link FacilityTypeResolver#canonicalFor} returns null for a value that is already
     * canonical, unknown, or declared NOT a facility type — so a {@code CAM_*} memo format cannot
     * reach a product's benchmark price through this chain, and a canonical type never inherits a
     * record authored under one of its aliases.</p>
     */
    private List<String> candidateKeys(String seg, String gr, String ft) {
        String canonicalFt = ft.isEmpty() ? null : facilityTypes.canonicalFor(ft);
        List<String> keys = new ArrayList<>(7);
        keys.add(seg + ":" + gr + ":" + ft);
        if (canonicalFt != null) keys.add(seg + ":" + gr + ":" + canonicalFt);
        keys.add(seg + ":" + gr);
        keys.add(seg + ":" + ft);
        if (canonicalFt != null) keys.add(seg + ":" + canonicalFt);
        keys.add(seg);
        keys.add("DEFAULT");
        return keys;
    }

    private static String up(String s) {
        return s == null ? "" : s.toUpperCase();
    }

    private static Double num(Object o) {
        if (o instanceof Number n) {
            return n.doubleValue();
        }
        if (o instanceof String s) {
            try {
                return Double.parseDouble(s);
            } catch (NumberFormatException ignored) {
                return null;
            }
        }
        return null;
    }

    private static double round6(double v) {
        return Math.round(v * 1_000_000.0) / 1_000_000.0;
    }
}
