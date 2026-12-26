package com.helix.risk.service;

import com.helix.common.facility.FacilityTypeResolver;
import com.helix.common.facility.IslamicContract;
import com.helix.common.facility.IslamicPricingSchema;
import com.helix.common.web.ApiException;
import com.helix.risk.dto.RulePackDto;
import com.helix.risk.dto.CreditInputsDto;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.ArrayList;
import java.util.Currency;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Theme T2: deterministic profit-rate pricing for an Islamic deal, an ADDITIVE {@code detail.islamic} block on the
 * price of record. It never computes a second rate: the profit rate IS the engine's {@code recommendedRate}, and
 * {@code recommendedRate}, {@code raroc}, {@code breakdown}, capital and the D-L2 accept are untouched.
 *
 * <ul>
 *   <li>No Islamic facility: returns null — nothing read, no key added, the price byte-identical.</li>
 *   <li>Islamic and conventional facilities together: 409 {@code ISLAMIC_DEAL_MIXED}.</li>
 *   <li>A pack with no method for the contract (a config outage that fell back to the built-in pack lands here too):
 *       409 {@code ISLAMIC_PRICING_NOT_CONFIGURED}, never a guessed method.</li>
 * </ul>
 *
 * <p>Per facility, in the facility's currency, rounded half-up to its minor units ({@link Currency}, so BHD has 3):
 * Murabaha — cost price = the facility amount, installment = the annuity at {@code profitRate × f / 12} over
 * {@code tenor / f} periods, total profit = n × installment − cost, deferred sale price = cost + total profit. Ijara —
 * the periodic rental by the same annuity with the residual value as a balloon. Musharaka — the profit-sharing ratio
 * is Not stated (it is a contract term no pack or record holds). A tenor that is not a whole number of periods, or a
 * missing amount or tenor, is NOT_STATED with the reason, never 0.</p>
 */
@Service
public class IslamicPricingService {

    public static final String NOT_STATED = "NOT_STATED";
    public static final String STATED = "STATED";

    @Autowired(required = false)
    private FacilityTypeResolver facilityTypes;

    /** Theme T6: the Musharaka profit-sharing ratio is read from origination's confirmed terms, strictly. */
    @Autowired(required = false)
    private com.helix.risk.client.OriginationClient origination;

    /** One facility as the engine prices it (the application's own request when the deal lists no facility). */
    record Line(String reference, String facilityType, Double amount, String currency, Integer tenorMonths) { }

    /**
     * The {@code detail.islamic} block, or null for a deal with no Islamic facility. Throws 409 for a mixed deal or a
     * pack that does not configure the contract.
     */
    public Map<String, Object> block(String reference, CreditInputsDto in, RulePackDto pack, double recommendedRate) {
        List<Line> lines = lines(in);
        List<String> types = new ArrayList<>();
        for (Line l : lines) if (l.facilityType() != null && !l.facilityType().isBlank()) types.add(l.facilityType());
        IslamicContract.Composition comp = IslamicContract.composition(facilityTypes, types);
        if (comp == IslamicContract.Composition.NONE) return null;
        if (comp == IslamicContract.Composition.MIXED) {
            throw ApiException.conflict("ISLAMIC_DEAL_MIXED: " + reference + " mixes Islamic and conventional facilities ("
                    + String.join(", ", types) + "). An Islamic deal is priced as one contract; nothing was priced");
        }
        Map<String, Object> payload = pack == null ? null : pack.payload();
        String packName = pack == null ? "no pack" : pack.code() + " v" + pack.version();
        List<String> problems = IslamicPricingSchema.problems(payload);
        if (!problems.isEmpty()) {
            throw ApiException.conflict("ISLAMIC_PRICING_NOT_CONFIGURED: the PRICING pack " + packName + " carries an "
                    + "islamic block the engine cannot read (" + String.join("; ", problems) + "); nothing was priced");
        }
        Set<IslamicContract> contracts = new LinkedHashSet<>();
        for (String t : types) contracts.add(IslamicContract.of(facilityTypes, t));
        for (IslamicContract c : contracts) {
            if (IslamicPricingSchema.methodFor(payload, c) == null) {
                throw ApiException.conflict("ISLAMIC_PRICING_NOT_CONFIGURED: the PRICING pack " + packName
                        + " names no profit-rate method for " + c.name() + " (a " + c.nature().toLowerCase(Locale.ROOT)
                        + "). The bank adds the pack's islamic block (signed by two people); nothing was priced");
            }
        }

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("contract", String.join(",", contracts.stream().map(Enum::name).toList()));
        out.put("nature", String.join(",", contracts.stream().map(IslamicContract::nature).toList()));
        out.put("rateLabel", IslamicPricingSchema.RATE_LABEL);
        out.put("packCode", pack.code());
        out.put("packVersion", pack.version());
        out.put("profitRate", recommendedRate);
        out.put("profitRateBasis", "The profit rate is the recommended rate of record; no second rate is computed.");
        // T6: a deal holding a Musharaka reads its confirmed terms of record STRICTLY (502, nothing priced); a deal
        // without one makes no read, so its block is byte-identical.
        Map<String, com.helix.risk.client.OriginationClient.IslamicTermDto> termsByFacility = new java.util.HashMap<>();
        if (contracts.contains(IslamicContract.MUSHARAKA)) {
            if (origination == null) {
                throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY, "the Musharaka profit-sharing "
                        + "terms of " + reference + " cannot be read (no origination client); nothing was priced");
            }
            for (com.helix.risk.client.OriginationClient.IslamicTermDto t : origination.islamicTerms(reference)) {
                if (t.facilityRef() != null && "PROFIT_SHARING_RATIO".equals(t.termKey())) termsByFacility.put(t.facilityRef(), t);
            }
        }
        List<Map<String, Object>> facilities = new ArrayList<>();
        for (Line l : lines) {
            IslamicContract c = IslamicContract.of(facilityTypes, l.facilityType());
            Map<String, Object> f = facility(l, c, IslamicPricingSchema.methodFor(payload, c), recommendedRate);
            if (c == IslamicContract.MUSHARAKA && l.reference() != null) statedRatio(f, termsByFacility.get(l.reference()));
            facilities.add(f);
        }
        out.put("facilities", facilities);
        out.put("deterministic", true);
        return out;
    }

    /**
     * T6: a Musharaka facility with a confirmed profit-sharing ratio states it with its source; without one the
     * week-3 NOT_STATED entry stays word for word.
     */
    private static void statedRatio(Map<String, Object> f, com.helix.risk.client.OriginationClient.IslamicTermDto t) {
        if (t == null || t.bankShare() == null || t.customerShare() == null) return;
        @SuppressWarnings("unchecked")
        Map<String, Object> figures = (Map<String, Object>) f.get("figures");
        Map<String, Object> ratio = new LinkedHashMap<>();
        ratio.put("bank", t.bankShare());
        ratio.put("customer", t.customerShare());
        figures.put("profitSharingRatio", ratio);
        f.put("status", STATED);
        f.remove("notStated");
        f.remove("reason");
        Map<String, Object> source = new LinkedHashMap<>();
        source.put("termId", t.id());
        source.put("termKey", t.termKey());
        source.put("sourceDocumentId", t.sourceDocumentId());
        source.put("sourceSha256", t.sourceSha256());
        source.put("enteredBy", t.enteredBy());
        source.put("confirmedBy", t.confirmedBy());
        source.put("confirmedAt", t.confirmedAt());
        source.put("read", "GET /origination/api/applications/{ref}/islamic-terms");
        f.put("profitSharingRatioSource", source);
        f.put("lossSharing", "Losses follow the partners' capital contributions; they are never an entered term.");
    }

    private static List<Line> lines(CreditInputsDto in) {
        List<Line> out = new ArrayList<>();
        if (in.facilities() != null && !in.facilities().isEmpty()) {
            for (CreditInputsDto.FacilityInput f : in.facilities()) {
                out.add(new Line(f.reference(), f.facilityType(), f.amount(), f.currency(), f.tenorMonths()));
            }
        } else {
            out.add(new Line(null, in.facilityType(), in.requestedAmount(), in.currency(), in.tenorMonths()));
        }
        return out;
    }

    private static Map<String, Object> facility(Line l, IslamicContract c, Map<String, Object> m, double rate) {
        Map<String, Object> f = new LinkedHashMap<>();
        f.put("reference", l.reference());
        f.put("facilityType", l.facilityType());
        f.put("contract", c.name());
        String method = String.valueOf(m.get("method"));
        f.put("method", method);
        f.put("currency", l.currency());
        Map<String, Object> inputs = new LinkedHashMap<>();
        inputs.put("profitRate", rate);
        inputs.put("tenorMonths", l.tenorMonths());
        f.put("inputs", inputs);
        Map<String, Object> figures = new LinkedHashMap<>();
        f.put("figures", figures);

        if (c == IslamicContract.MUSHARAKA) {
            inputs.put("capitalContribution", l.amount() == null || l.amount() <= 0 ? null : l.amount());
            inputs.put("expectedProfitRate", rate);
            figures.put("profitSharingRatio", null);
            f.put("status", NOT_STATED);
            f.put("notStated", List.of("profitSharingRatio"));
            f.put("reason", "The profit-sharing ratio of a Musharaka is a term of the partnership agreement, and no "
                    + "governed record holds it, so it is Not stated. The expected profit rate is the profit rate.");
            return f;
        }
        Integer minor = minorUnits(l.currency());
        f.put("minorUnits", minor);
        int freq = ((Number) m.get(c == IslamicContract.MURABAHA ? "paymentFrequencyMonths" : "rentalFrequencyMonths"))
                .intValue();
        inputs.put(c == IslamicContract.MURABAHA ? "paymentFrequencyMonths" : "rentalFrequencyMonths", freq);
        double residualShare = c == IslamicContract.IJARA ? ((Number) m.get("residualValueShare")).doubleValue() : 0.0;
        if (c == IslamicContract.IJARA) inputs.put("residualValueShare", residualShare);
        String why = null;
        if (l.amount() == null || l.amount() <= 0) why = "the facility states no amount";
        else if (l.tenorMonths() == null || l.tenorMonths() <= 0) why = "the facility states no tenor";
        else if (l.tenorMonths() % freq != 0) {
            why = "a tenor of " + l.tenorMonths() + " months is not a whole number of " + freq + "-month periods";
        } else if (minor == null) {
            why = "the currency " + (l.currency() == null ? "(none)" : l.currency()) + " states no minor units";
        }
        String[] keys = c == IslamicContract.MURABAHA
                ? new String[]{"installment", "totalProfit", "deferredSalePrice"}
                : new String[]{"rental", "residualValue", "totalRentals", "totalProfit"};
        if (why != null) {
            for (String k : keys) figures.put(k, null);
            f.put("status", NOT_STATED);
            f.put("notStated", List.of(keys));
            f.put("reason", "Not stated: " + why + ".");
            return f;
        }
        double cost = l.amount();
        int n = l.tenorMonths() / freq;
        double r = rate * freq / 12.0;
        inputs.put(c == IslamicContract.MURABAHA ? "costPrice" : "assetCost", cost);
        inputs.put("periods", n);
        inputs.put("periodicRate", r);
        if (c == IslamicContract.MURABAHA) {
            BigDecimal inst = round(annuity(cost, 0.0, r, n), minor);
            BigDecimal total = inst.multiply(BigDecimal.valueOf(n));
            BigDecimal profit = total.subtract(BigDecimal.valueOf(cost)).setScale(minor, RoundingMode.HALF_UP);
            figures.put("installment", inst);
            figures.put("totalProfit", profit);
            figures.put("deferredSalePrice", BigDecimal.valueOf(cost).setScale(minor, RoundingMode.HALF_UP).add(profit));
            f.put("workings", "installment = cost × r / (1 − (1 + r)^−n), r = profitRate × " + freq + " / 12, n = tenor / "
                    + freq + "; total profit = n × installment − cost; deferred sale price = cost + total profit");
        } else {
            double residual = cost * residualShare;
            BigDecimal rental = round(annuity(cost, residual, r, n), minor);
            BigDecimal rv = round(residual, minor);
            BigDecimal totalRentals = rental.multiply(BigDecimal.valueOf(n));
            BigDecimal profit = totalRentals.add(rv).subtract(BigDecimal.valueOf(cost))
                    .setScale(minor, RoundingMode.HALF_UP);
            figures.put("rental", rental);
            figures.put("residualValue", rv);
            figures.put("totalRentals", totalRentals);
            figures.put("totalProfit", profit);
            f.put("workings", "rental = (cost − residual / (1 + r)^n) × r / (1 − (1 + r)^−n), residual = cost × "
                    + "residualValueShare, r = profitRate × " + freq + " / 12, n = tenor / " + freq
                    + "; total profit = n × rental + residual − cost");
        }
        f.put("status", STATED);
        return f;
    }

    /** The level payment over n periods at r that amortises {@code pv} down to a balloon {@code fv}. */
    static double annuity(double pv, double fv, double r, int n) {
        if (r == 0.0) return (pv - fv) / n;
        return (pv - fv / Math.pow(1 + r, n)) * r / (1 - Math.pow(1 + r, -n));
    }

    private static BigDecimal round(double v, int minor) {
        return BigDecimal.valueOf(v).setScale(minor, RoundingMode.HALF_UP);
    }

    static Integer minorUnits(String ccy) {
        if (ccy == null || ccy.isBlank()) return null;
        try {
            int d = Currency.getInstance(ccy.trim().toUpperCase(Locale.ROOT)).getDefaultFractionDigits();
            return d < 0 ? null : d;
        } catch (IllegalArgumentException e) {
            return null;
        }
    }
}
