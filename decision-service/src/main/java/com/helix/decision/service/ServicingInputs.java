package com.helix.decision.service;

import com.helix.common.facility.FacilityTypeResolver;
import com.helix.common.facility.IslamicContract;
import com.helix.common.web.ApiException;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.FacilityViewDto;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import java.math.BigDecimal;
import java.util.Locale;

/**
 * Theme Q: the upstream facts every servicing act reads, each STRICTLY (an outage is 502, never a default) — the
 * facility of record, the Islamic refusal and the rate of record. Call outside any transaction.
 */
@Component
public class ServicingInputs {

    private final UpstreamClient upstream;

    @Autowired(required = false)
    private FacilityTypeResolver facilityTypes;

    public ServicingInputs(UpstreamClient upstream) {
        this.upstream = upstream;
    }

    public record FacilityOfRecord(DealEnvelopeDto deal, FacilityViewDto facility) {
        public String currency() {
            return facility.currency() == null ? null : facility.currency().strip().toUpperCase(Locale.ROOT);
        }
    }

    /** The facility of record (404 for an unknown deal or facility; 502 on an outage). */
    public FacilityOfRecord facility(String applicationReference, String facilityRef) {
        DealEnvelopeDto env = upstream.envelope(applicationReference);
        if (env == null) throw ApiException.notFound("No deal envelope for " + applicationReference);
        if (env.facilities() != null) {
            for (FacilityViewDto f : env.facilities()) {
                if (f.reference() != null && f.reference().equals(facilityRef)) return new FacilityOfRecord(env, f);
            }
        }
        throw ApiException.notFound("No facility '" + facilityRef + "' on " + applicationReference);
    }

    /**
     * The Islamic contract the facility is, or null. A gate, so it classifies STRICTLY ({@link IslamicContract#ofStrict}):
     * a facility vocabulary that cannot be read is 502 {@code FACILITY_VOCABULARY_UNAVAILABLE}, never a conventional
     * reading that would let a servicing act through on an Islamic facility.
     */
    public IslamicContract islamic(FacilityViewDto f) {
        return IslamicContract.ofStrict(facilityTypes, f.facilityType());
    }

    /** 409 {@code SERVICING_ISLAMIC_NOT_SUPPORTED}: the Islamic schedule and servicing belong to Theme T. */
    public void refuseIslamic(FacilityOfRecord f, String what) {
        IslamicContract c = islamic(f.facility());
        if (c != null) {
            throw ApiException.conflict("SERVICING_ISLAMIC_NOT_SUPPORTED: facility " + f.facility().reference() + " is a "
                    + c.name() + " (" + c.nature().toLowerCase(Locale.ROOT) + "); " + what + " is not available for an"
                    + " Islamic facility in this release, so nothing was recorded");
        }
    }

    public record Rate(BigDecimal annualRate, String source, Long pricingId, String acceptedBy) {
    }

    /**
     * The rate of record: a floating facility's benchmark (the BENCHMARK master, read strictly) + its spread; otherwise
     * the ACCEPTED price of record. Never the facility's indicative rate and never a default: 409
     * {@code SCHEDULE_RATE_NOT_STATED}.
     */
    public Rate rateOfRecord(String applicationReference, FacilityViewDto f) {
        if ("FLOATING".equalsIgnoreCase(f.rateType()) && f.benchmarkCode() != null && !f.benchmarkCode().isBlank()) {
            BigDecimal bench = benchmark(f.benchmarkCode());
            if (bench == null) {
                throw ApiException.conflict("SCHEDULE_RATE_NOT_STATED: benchmark " + f.benchmarkCode() + " of floating"
                        + " facility " + f.reference() + " has no current rate in the BENCHMARK master; nothing was"
                        + " computed");
            }
            BigDecimal spread = f.spreadBps() == null ? BigDecimal.ZERO
                    : BigDecimal.valueOf(f.spreadBps()).divide(BigDecimal.valueOf(10_000), RepaymentScheduleEngine.MC);
            return new Rate(bench.add(spread), "BENCHMARK:" + f.benchmarkCode().toUpperCase(Locale.ROOT) + "+"
                    + (f.spreadBps() == null ? "0" : BigDecimal.valueOf(f.spreadBps()).stripTrailingZeros().toPlainString())
                    + "bps", null, null);
        }
        UpstreamClient.RiskSummaryDto risk = upstream.riskSummary(applicationReference);
        UpstreamClient.PricingDto p = risk == null ? null : risk.pricing();
        if (p == null || p.acceptedBy() == null || p.acceptedBy().isBlank() || p.recommendedRate() <= 0) {
            throw ApiException.conflict("SCHEDULE_RATE_NOT_STATED: " + applicationReference + " has no ACCEPTED price of"
                    + " record" + (p == null ? "" : " (the price of record #" + p.id() + " is not accepted)")
                    + ", so the schedule's rate is not stated; accept the price of record first. The indicative rate"
                    + " is never used");
        }
        return new Rate(BigDecimal.valueOf(p.recommendedRate()), "PRICING_OF_RECORD", p.id(), p.acceptedBy());
    }

    /** The BENCHMARK master's current rate, read strictly (502 on an outage; null when the benchmark is absent). */
    public BigDecimal benchmark(String code) {
        for (UpstreamClient.MasterRecordDto m : upstream.mastersStrict("BENCHMARK")) {
            if (!code.equalsIgnoreCase(m.recordKey()) || m.payload() == null) continue;
            Object v = m.payload().get("currentRate");
            if (v instanceof Number n) return new BigDecimal(n.toString());
            if (v instanceof String s) {
                try {
                    return new BigDecimal(s.strip());
                } catch (NumberFormatException ignored) {
                    return null;
                }
            }
            return null;
        }
        return null;
    }
}
