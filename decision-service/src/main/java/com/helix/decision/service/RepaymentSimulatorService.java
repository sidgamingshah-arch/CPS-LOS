package com.helix.decision.service;

import com.helix.common.web.ApiException;
import com.helix.decision.client.UpstreamClient;
import org.springframework.stereotype.Service;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Theme Q: the STATELESS, pre-sanction repayment simulator — the one {@link RepaymentScheduleEngine} on a closed set of
 * entered figures, optionally prefilled from a named deal's facility of record. It writes nothing: no row, no audit
 * event, no notice (its print neither). Every input states its source; with no rate stated it is 400
 * {@code SIMULATION_RATE_NOT_STATED}, never a default. The answer is labelled
 * {@code DETERMINISTIC · SIMULATION — not a schedule of record}.
 */
@Service
public class RepaymentSimulatorService {

    public static final String LABEL = "DETERMINISTIC · SIMULATION — not a schedule of record";
    public static final Set<String> PARAMS = Set.of("principal", "currency", "annualRate", "tenorMonths", "method",
            "frequency", "moratoriumMonths", "firstDueDate", "applicationReference", "facilityRef");

    private final UpstreamClient upstream;
    private final ServicingInputs inputs;

    public RepaymentSimulatorService(UpstreamClient upstream, ServicingInputs inputs) {
        this.upstream = upstream;
        this.inputs = inputs;
    }

    /** One input with where it came from (ENTERED · FACILITY · PRICING_OF_RECORD · FACILITY_INDICATIVE · BENCHMARK · …). */
    public record Input(Object value, String source, String note) {
    }

    public record Simulation(String label, Map<String, Input> inputs, RepaymentScheduleEngine.Schedule schedule) {
    }

    public Simulation simulate(Map<String, String> params) {
        Map<String, String> p = new LinkedHashMap<>();
        List<String> unknown = new ArrayList<>();
        for (Map.Entry<String, String> e : params.entrySet()) {
            if (!PARAMS.contains(e.getKey())) unknown.add(e.getKey());
            else if (e.getValue() != null && !e.getValue().isBlank()) p.put(e.getKey(), e.getValue().strip());
        }
        if (!unknown.isEmpty()) {
            throw ApiException.badRequest("Unknown simulator parameter" + (unknown.size() == 1 ? " " : "s ")
                    + String.join(", ", new TreeSet<>(unknown)) + " (allowed: " + String.join(", ", new TreeSet<>(PARAMS)) + ")");
        }
        String ref = p.get("applicationReference");
        String fac = p.get("facilityRef");
        if ((ref == null) != (fac == null)) {
            throw ApiException.badRequest("Name both applicationReference and facilityRef to prefill from a deal, or neither");
        }
        UpstreamClient.FacilityViewDto f = null;
        UpstreamClient.PricingDto pricing = null;
        if (ref != null) {
            f = inputs.facility(ref, fac).facility();
            UpstreamClient.RiskSummaryDto risk = upstream.riskSummaryOrNull(ref);
            pricing = risk == null ? null : risk.pricing();
        }
        Map<String, Input> in = new LinkedHashMap<>();

        BigDecimal principal;
        if (p.containsKey("principal")) {
            principal = decimal(p.get("principal"), "principal");
            in.put("principal", new Input(principal, "ENTERED", null));
        } else if (f != null) {
            principal = BigDecimal.valueOf(f.amount());
            in.put("principal", new Input(principal, "FACILITY", "the facility of record's amount"));
        } else {
            throw ApiException.badRequest("principal is required (or name a deal's facility to prefill it)");
        }

        String currency;
        if (p.containsKey("currency")) {
            currency = p.get("currency").toUpperCase(Locale.ROOT);
            in.put("currency", new Input(currency, "ENTERED", null));
        } else if (f != null && f.currency() != null) {
            currency = f.currency().toUpperCase(Locale.ROOT);
            in.put("currency", new Input(currency, "FACILITY", null));
        } else {
            throw ApiException.badRequest("currency is required (or name a deal's facility to prefill it)");
        }

        int tenor;
        if (p.containsKey("tenorMonths")) {
            tenor = integer(p.get("tenorMonths"), "tenorMonths");
            in.put("tenorMonths", new Input(tenor, "ENTERED", null));
        } else if (f != null) {
            tenor = f.tenorMonths();
            in.put("tenorMonths", new Input(tenor, "FACILITY", null));
        } else {
            throw ApiException.badRequest("tenorMonths is required (or name a deal's facility to prefill it)");
        }

        BigDecimal rate;
        if (p.containsKey("annualRate")) {
            rate = decimal(p.get("annualRate"), "annualRate");
            in.put("annualRate", new Input(rate, "ENTERED", null));
        } else if (f != null && "FLOATING".equalsIgnoreCase(f.rateType()) && f.benchmarkCode() != null
                && upstream.benchmarkRate(f.benchmarkCode()) != null) {
            BigDecimal bench = new BigDecimal(String.valueOf(upstream.benchmarkRate(f.benchmarkCode())));
            BigDecimal spread = f.spreadBps() == null ? BigDecimal.ZERO
                    : BigDecimal.valueOf(f.spreadBps()).divide(BigDecimal.valueOf(10_000), RepaymentScheduleEngine.MC);
            rate = bench.add(spread);
            in.put("annualRate", new Input(rate, "BENCHMARK", f.benchmarkCode() + " + " + f.spreadBps() + " bps"));
        } else if (pricing != null && pricing.recommendedRate() > 0) {
            rate = BigDecimal.valueOf(pricing.recommendedRate());
            boolean accepted = pricing.acceptedBy() != null && !pricing.acceptedBy().isBlank();
            in.put("annualRate", new Input(rate, "PRICING_OF_RECORD", accepted
                    ? "the price of record, accepted by " + pricing.acceptedBy()
                    : "the price of record, NOT YET ACCEPTED"));
        } else if (f != null && f.indicativeRate() != null && f.indicativeRate() > 0) {
            rate = BigDecimal.valueOf(f.indicativeRate());
            in.put("annualRate", new Input(rate, "FACILITY_INDICATIVE", "the facility's indicative rate"));
        } else {
            throw ApiException.badRequest("SIMULATION_RATE_NOT_STATED: no annual rate was entered and none is stated"
                    + (f == null ? "" : " for " + fac + " (no price of record, no indicative rate)")
                    + "; the simulator never assumes one");
        }
        if (rate.compareTo(BigDecimal.ONE) > 0) {
            throw ApiException.badRequest("annualRate is a decimal (0.095 = 9.5% a year), was " + rate.toPlainString());
        }

        String method = p.get("method");
        if (method == null) throw ApiException.badRequest("method is required (EMI, EQUAL_PRINCIPAL or BULLET)");
        in.put("method", new Input(method.toUpperCase(Locale.ROOT), "ENTERED", null));
        String frequency = p.get("frequency");
        if (frequency == null) throw ApiException.badRequest("frequency is required (MONTHLY or QUARTERLY)");
        in.put("frequency", new Input(frequency.toUpperCase(Locale.ROOT), "ENTERED", null));
        int period = RepaymentScheduleEngine.periodMonths(frequency);

        int mor = 0;
        if (p.containsKey("moratoriumMonths")) {
            mor = integer(p.get("moratoriumMonths"), "moratoriumMonths");
            in.put("moratoriumMonths", new Input(mor, "ENTERED", null));
        } else {
            in.put("moratoriumMonths", new Input(0, "DEFAULT_NONE", "no moratorium"));
        }

        LocalDate first;
        if (p.containsKey("firstDueDate")) {
            first = ServicingScheduleService.date(p.get("firstDueDate"), "firstDueDate");
            in.put("firstDueDate", new Input(first.toString(), "ENTERED", null));
        } else {
            first = LocalDate.now().plusMonths(period);
            in.put("firstDueDate", new Input(first.toString(), "DEFAULT_ONE_PERIOD", "one period from today"));
        }
        RepaymentScheduleEngine.Schedule s = RepaymentScheduleEngine.compute(new RepaymentScheduleEngine.Inputs(
                principal, currency, rate, method, frequency, tenor, mor, first));
        return new Simulation(LABEL, in, s);
    }

    private static BigDecimal decimal(String v, String name) {
        try {
            return new BigDecimal(v);
        } catch (NumberFormatException e) {
            throw ApiException.badRequest(name + " must be a number, was '" + v + "'");
        }
    }

    private static int integer(String v, String name) {
        try {
            return Integer.parseInt(v);
        } catch (NumberFormatException e) {
            throw ApiException.badRequest(name + " must be a whole number, was '" + v + "'");
        }
    }
}
