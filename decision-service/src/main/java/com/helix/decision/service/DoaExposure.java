package com.helix.decision.service;

import com.helix.common.web.ApiException;
import com.helix.decision.client.LimitClient;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.FacilityViewDto;
import com.helix.decision.client.UpstreamClient.RulePackDto;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * THE EXPOSURE A DOA_MATRIX IS EVALUATED ON — one computation for every place a deal's sanctioned
 * exposure is set (credit-decision routing in {@link DecisionService} and facility amendments in
 * {@link FacilityAmendmentService}), so the two can never route the same facts differently.
 *
 * <h2>In the MATRIX's currency, never the deal's</h2>
 * <p>A DOA_MATRIX's thresholds are amounts in ONE currency (IN-RBI's 50M / 250M / 1bn are rupees). Routing
 * used to convert every facility into the deal's own headline currency and compare that figure with the
 * thresholds as-is, so the same economic exposure fell several tiers — from a committee to one signatory —
 * just by choosing a stronger headline currency (USD 5M + INR 800M routed RM_HEAD on 14.6M; its INR twin
 * routed BOARD_COMMITTEE on 1.2bn). Every amount is now converted into the {@link MatrixCurrency matrix
 * currency}: the pack's own {@code currency} key when it declares one, else the configured default for its
 * jurisdiction ({@code helix.decision.doa.jurisdiction-currency}), else limit-service's FX base. The source
 * is recorded beside it.</p>
 *
 * <h2>On the facilities of record, always</h2>
 * <p>A deal with one facility used to route on the application's {@code requestedAmount}, which never
 * changes after creation — so a primary facility amended from 40M to 900M before sanction still routed
 * RM_HEAD on 40M, while the evidence listed the 900M facility as "not counted". Every facility of the deal
 * envelope is now counted at its CURRENT amount (sublimits and interchangeable groups are carved inside
 * their parent, so each parent counts once); {@code requestedAmount} is recorded as context only and is the
 * figure of last resort for an envelope with no facility at all.</p>
 *
 * <p>Conversion uses limit-service's rate table (the platform's FX source of truth): one read per distinct
 * currency pair per computation, cited on every converted line; an unconvertible currency is a 409 naming
 * the facility and the currency, never an assumed 1.0.</p>
 */
@Component
public class DoaExposure {

    static final String BASIS_SUM = "SUM_OF_MAIN_LINE_FACILITIES";
    static final String BASIS_NO_FACILITY = "REQUESTED_AMOUNT_NO_FACILITY";
    static final String FX_SOURCE = "limit-service /api/limits/eod/fx";

    static final String CCY_SOURCE_PACK = "PACK";
    static final String CCY_SOURCE_JURISDICTION = "JURISDICTION_DEFAULT";
    static final String CCY_SOURCE_FX_BASE = "FX_BASE";
    /** Read-side only (the DoA ladder view): no source could name the currency — routing would refuse (409). */
    static final String CCY_SOURCE_UNRESOLVED = "UNRESOLVED";

    private final LimitClient limits;
    private final Map<String, String> jurisdictionCurrency;

    public DoaExposure(LimitClient limits,
                       @Value("${helix.decision.doa.jurisdiction-currency:IN-RBI=INR,AE-CBUAE=AED}") String defaults) {
        this.limits = limits;
        this.jurisdictionCurrency = parse(defaults);
    }

    /** The currency a DOA_MATRIX's thresholds are denominated in, and where that answer came from. */
    public record MatrixCurrency(String currency, String source) {
    }

    /**
     * The pack's declared {@code currency} (or {@code matrix_currency}); else the configured default for
     * the jurisdiction; else limit-service's FX base (a 409 when that table cannot be read — routing does
     * not guess what currency its thresholds are in).
     */
    public MatrixCurrency matrixCurrency(RulePackDto pack, String jurisdiction) {
        Map<String, Object> p = pack == null || pack.payload() == null ? Map.of() : pack.payload();
        String declared = ccy(p.get("currency"));
        if (declared == null) declared = ccy(p.get("matrix_currency"));
        if (declared != null) return new MatrixCurrency(declared, CCY_SOURCE_PACK);
        String j = jurisdiction == null ? null : jurisdiction.trim().toUpperCase(Locale.ROOT);
        String byJurisdiction = j == null ? null : jurisdictionCurrency.get(j);
        if (byJurisdiction != null) return new MatrixCurrency(byJurisdiction, CCY_SOURCE_JURISDICTION);
        return new MatrixCurrency(limits.fxBase(), CCY_SOURCE_FX_BASE);
    }

    /** One FX table read per currency pair for the life of one routing computation. */
    public final class Fx {
        private final String reference;
        private final Map<String, Double> rates = new LinkedHashMap<>();
        private boolean used;

        private Fx(String reference) {
            this.reference = reference;
        }

        /** The rate converting one unit of {@code from} into {@code to}; 1.0 for the same currency. */
        public double rate(String from, String to, String facilityRef) {
            if (from.equals(to)) return 1.0;
            String key = from + ">" + to;
            Double r = rates.get(key);
            if (r == null) {
                r = quote(reference, facilityRef, from, to);
                rates.put(key, r);
            }
            used = true;
            return r;
        }

        public boolean used() {
            return used;
        }
    }

    public Fx fx(String reference) {
        return new Fx(reference);
    }

    /** A deal's own exposure in the matrix currency, and the per-facility evidence of how it was formed. */
    public record DealTotal(double amount, String basis, List<Map<String, Object>> facilities, int facilityCount) {
    }

    /**
     * The deal's main-line facilities at their CURRENT amounts, each converted into {@code matrixCcy}.
     * {@code overrides} replaces a facility's amount by reference (the post-amendment figure); empty for a
     * credit decision. An envelope with no facility falls back to {@code requestedAmount} in
     * {@code dealCcy}, labelled {@link #BASIS_NO_FACILITY}.
     */
    public DealTotal dealTotal(String reference, DealEnvelopeDto env, double requestedAmount, String dealCcy,
                               String matrixCcy, Map<String, Double> overrides, Fx fx) {
        if (env == null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "origination-service returned no deal envelope for "
                    + reference + " — the routed exposure cannot be established, so it is not routed");
        }
        List<FacilityViewDto> facilities = env.facilities() == null ? List.of() : env.facilities();
        List<Map<String, Object>> lines = new ArrayList<>();
        if (facilities.isEmpty()) {
            String ccy = norm(dealCcy);
            if (ccy == null) {
                throw ApiException.conflict("Cannot route " + reference + ": the application lists no facility and"
                        + " carries no currency, so its requested amount cannot be converted into " + matrixCcy);
            }
            double rate = fx.rate(ccy, matrixCcy, "(requested amount)");
            double converted = round2(requestedAmount * rate);
            Map<String, Object> e = new LinkedHashMap<>();
            e.put("reference", null);
            e.put("note", "no proposed facility — the application's requested amount");
            e.put("amount", requestedAmount);
            e.put("currency", ccy);
            e.put("fxRate", rate);
            e.put("convertedAmount", converted);
            e.put("counted", true);
            lines.add(e);
            return new DealTotal(converted, BASIS_NO_FACILITY, lines, 0);
        }
        double total = 0.0;
        for (FacilityViewDto f : facilities) {
            String ccy = norm(f.currency());
            if (ccy == null) {
                throw ApiException.conflict("Cannot route " + reference + ": facility " + f.reference()
                        + " carries no currency, so it cannot be converted into " + matrixCcy
                        + " — routing refused rather than assuming a rate");
            }
            Double override = overrides == null || f.reference() == null ? null : overrides.get(f.reference());
            double amount = override != null ? override : f.amount();
            double rate = fx.rate(ccy, matrixCcy, f.reference());
            double converted = ccy.equals(matrixCcy) ? amount : round2(amount * rate);
            Map<String, Object> e = new LinkedHashMap<>();
            e.put("reference", f.reference());
            e.put("ordinal", f.ordinal());
            e.put("primary", f.primary());
            e.put("facilityType", f.facilityType());
            e.put("amount", amount);
            if (override != null) e.put("amountOfRecord", f.amount());
            e.put("currency", f.currency());
            e.put("fxRate", rate);
            e.put("convertedAmount", converted);
            e.put("counted", true);
            lines.add(e);
            total += converted;
        }
        return new DealTotal(round2(total), BASIS_SUM, lines, facilities.size());
    }

    /**
     * The rate converting one unit of {@code from} into {@code to}, from limit-service's table.
     * {@link LimitClient#fxQuote} answers 409 when the table is unreachable or empty and 400 when a leg is
     * missing from it; for routing BOTH are a refusal to route on these facts, so both surface as a 409
     * naming the facility and the currency.
     */
    private double quote(String reference, String facilityRef, String from, String to) {
        try {
            return limits.fxQuote(from, to, 1.0).rate();
        } catch (ApiException e) {
            String why = e.getStatus() == HttpStatus.BAD_REQUEST
                    ? "has no rate for " + from + " (or " + to + ")"
                    : "could not be read (" + e.getMessage() + ")";
            throw ApiException.conflict("Cannot route " + reference + ": facility " + facilityRef + " is in "
                    + from + " and limit-service's FX table (" + FX_SOURCE + ") " + why + " — the exposure cannot"
                    + " be converted into " + to + ", the DoA matrix's currency, so routing is refused rather than"
                    + " assuming a rate");
        }
    }

    static double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    static String norm(String ccy) {
        return ccy == null || ccy.isBlank() ? null : ccy.trim().toUpperCase(Locale.ROOT);
    }

    private static String ccy(Object o) {
        return o == null ? null : norm(String.valueOf(o));
    }

    private static Map<String, String> parse(String spec) {
        Map<String, String> out = new LinkedHashMap<>();
        if (spec == null) return out;
        for (String pair : spec.split(",")) {
            int at = pair.indexOf('=');
            if (at <= 0) continue;
            String j = pair.substring(0, at).trim().toUpperCase(Locale.ROOT);
            String c = norm(pair.substring(at + 1));
            if (!j.isEmpty() && c != null) out.put(j, c);
        }
        return out;
    }
}
