package com.helix.risk.service;

import com.helix.common.facility.GuaranteeCoverLgdSchema;

import java.math.BigDecimal;
import java.math.MathContext;
import java.math.RoundingMode;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * U4 lane c: the ONE calculator of a guarantee cover's LGD effect, under an LGD_MAP pack's {@code guarantee_cover}
 * block ({@link GuaranteeCoverLgdSchema}, method {@code COVERED_SHARE_SUBSTITUTION}). A pure function: no I/O, no
 * clock, no pack read.
 *
 * <ul>
 *   <li>A cover counts only when its facility is inside EAD ({@code COVER_FACILITY_NOT_IN_EAD} otherwise). EAD is the
 *       deal's requested amount, which is the primary facility's, so today only a cover on the primary counts and the
 *       blend has at most one counted cover. Whether EAD should be the deal total is an owner question.</li>
 *   <li>A cover counts only in the deal currency ({@code COVER_CURRENCY_DIFFERS} otherwise: nothing is converted) and
 *       only when its scheme is in the block ({@code SCHEME_NOT_IN_LGD_PACK}).</li>
 *   <li>Each counted cover's LGD is min(coveredLgd, base LGD): a cover never raises LGD ({@code cappedAtBase}).</li>
 *   <li>Covered share s = min(maxCoverShare, Σ counted / EAD); when Σ exceeds s·EAD each cover is scaled by s·EAD / Σ,
 *       in id order.</li>
 *   <li>LGD = Σ (aᵢ / EAD)·Lᵢ + (1 − s)·base, HALF_UP to four decimals. With no counted cover (or EAD ≤ 0) the result
 *       is the base LGD itself, unrounded, with {@code applied: false} and the reason.</li>
 * </ul>
 */
public final class GuaranteeCoverLgd {

    /** At most this many covers are listed in the rating's pin. */
    public static final int MAX_LISTED = 50;

    private static final MathContext MC = MathContext.DECIMAL64;

    private GuaranteeCoverLgd() {
    }

    /** One cover of record, as origination's deal-of-record read states it. */
    public record Cover(Long id, String facilityRef, String schemeCode, Integer schemeVersion, BigDecimal amount,
                        String currency) {
    }

    /** The LGD to rate with, whether any cover moved it, and the pin the rating's breakdown carries. */
    public record Result(double lgd, boolean applied, Map<String, Object> pin) {
    }

    public static Result apply(Map<String, Object> block, double baseLgd, double ead, String dealCurrency,
                               java.util.Set<String> facilitiesInEad, List<Cover> covers) {
        java.util.Set<String> inEad = facilitiesInEad == null ? java.util.Set.of() : facilitiesInEad;
        @SuppressWarnings("unchecked")
        Map<String, Object> schemes = block.get("schemes") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
        BigDecimal maxShare = block.get("maxCoverShare") instanceof Number n ? new BigDecimal(String.valueOf(n))
                : BigDecimal.ONE;
        BigDecimal base = BigDecimal.valueOf(baseLgd);
        BigDecimal e = BigDecimal.valueOf(ead);

        List<Cover> ordered = new ArrayList<>(covers == null ? List.of() : covers);
        ordered.sort(Comparator.comparing(Cover::id, Comparator.nullsLast(Comparator.naturalOrder())));

        List<Map<String, Object>> rows = new ArrayList<>();
        List<Cover> counted = new ArrayList<>();
        List<BigDecimal> countedLgd = new ArrayList<>();
        BigDecimal sum = BigDecimal.ZERO;
        for (Cover c : ordered) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("id", c.id());
            row.put("facilityRef", c.facilityRef());
            row.put("schemeCode", c.schemeCode());
            row.put("schemeVersion", c.schemeVersion());
            row.put("amount", c.amount() == null ? null : c.amount().toPlainString());
            row.put("currency", c.currency());
            String reason = null;
            BigDecimal covered = null;
            boolean capped = false;
            if (c.facilityRef() == null || !inEad.contains(c.facilityRef())) {
                reason = "COVER_FACILITY_NOT_IN_EAD";
            } else if (c.currency() == null || dealCurrency == null || !c.currency().equalsIgnoreCase(dealCurrency)) {
                reason = "COVER_CURRENCY_DIFFERS";
            } else if (!(schemes.get(c.schemeCode()) instanceof Map<?, ?> entry)
                    || !(entry.get("coveredLgd") instanceof Number cl)) {
                reason = "SCHEME_NOT_IN_LGD_PACK";
            } else if (c.amount() == null || c.amount().signum() <= 0) {
                reason = "COVER_AMOUNT_NOT_POSITIVE";
            } else {
                BigDecimal stated = new BigDecimal(String.valueOf(cl));
                covered = stated.min(base);
                capped = stated.compareTo(base) > 0;
            }
            row.put("counted", reason == null);
            row.put("reason", reason);
            row.put("coveredLgd", covered == null ? null : covered.toPlainString());
            row.put("cappedAtBase", capped);
            rows.add(row);
            if (reason == null) {
                counted.add(c);
                countedLgd.add(covered);
                sum = sum.add(c.amount());
            }
        }

        Map<String, Object> pin = new LinkedHashMap<>();
        pin.put("method", String.valueOf(block.get("method")));
        pin.put("baseLgd", baseLgd);
        pin.put("ead", ead);
        pin.put("currency", dealCurrency);
        pin.put("maxCoverShare", maxShare.toPlainString());
        pin.put("coverCount", rows.size());
        pin.put("covers", rows.size() > MAX_LISTED ? new ArrayList<>(rows.subList(0, MAX_LISTED)) : rows);
        if (rows.size() > MAX_LISTED) pin.put("coversTruncated", true);

        String why = null;
        if (e.signum() <= 0) why = "EAD_NOT_POSITIVE";
        else if (counted.isEmpty()) why = ordered.isEmpty() ? "NO_COVER_OF_RECORD" : "NO_COVER_COUNTED";
        if (why != null) {
            pin.put("applied", false);
            pin.put("reason", why);
            pin.put("coveredShare", "0");
            pin.put("lgd", baseLgd);
            return new Result(baseLgd, false, pin);
        }

        BigDecimal share = sum.divide(e, MC).min(maxShare);
        BigDecimal coveredAmount = share.multiply(e, MC);
        BigDecimal scale = sum.compareTo(coveredAmount) > 0 ? coveredAmount.divide(sum, MC) : BigDecimal.ONE;
        BigDecimal lgd = BigDecimal.ONE.subtract(share).multiply(base, MC);
        for (int i = 0; i < counted.size(); i++) {
            BigDecimal a = counted.get(i).amount().multiply(scale, MC);
            lgd = lgd.add(a.divide(e, MC).multiply(countedLgd.get(i), MC), MC);
        }
        BigDecimal rounded = lgd.setScale(4, RoundingMode.HALF_UP);
        pin.put("applied", true);
        pin.put("coveredShare", share.setScale(6, RoundingMode.HALF_UP).stripTrailingZeros().toPlainString());
        pin.put("scaledToShare", scale.compareTo(BigDecimal.ONE) != 0);
        pin.put("lgd", rounded.doubleValue());
        return new Result(rounded.doubleValue(), true, pin);
    }
}
