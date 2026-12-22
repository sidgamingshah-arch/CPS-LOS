package com.helix.decision.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.UpstreamErrors;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

import java.time.LocalDate;
import java.time.format.DateTimeParseException;

/**
 * The one origination read the MER register needs that the deal envelope does not carry: a
 * collateral holding's captured insurance cover ({@code GET /api/collateral-journey/holdings/{id}},
 * which exposes {@code Collateral.insuranceExpiry}). The INSURANCE renewal falls due on that expiry —
 * never on an invented "now + 1 year".
 *
 * <p>Never swallows: an unreachable origination or an unreadable answer comes back as
 * {@link Outcome#UNAVAILABLE} with the reason, so the caller logs and audits it.
 */
@Component
public class MerCollateralClient {

    private static final Logger log = LoggerFactory.getLogger(MerCollateralClient.class);

    private final RestClient origination;

    public MerCollateralClient(@Value("${helix.origination-service.base-url}") String originationUrl) {
        this.origination = HelixRestClients.build("decision.origination", originationUrl);
    }

    public enum Outcome { CAPTURED, NOT_CAPTURED, UNAVAILABLE }

    /** The insurance cover as origination holds it. {@code expiry} is non-null only when CAPTURED. */
    public record InsuranceCover(Outcome outcome, LocalDate expiry, String policyRef, String reason) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    record HoldingInsuranceView(Long id, String insurancePolicyRef, String insurerName, String insuranceExpiry) {
    }

    public InsuranceCover insurance(Long collateralId) {
        if (collateralId == null) {
            return new InsuranceCover(Outcome.UNAVAILABLE, null, null, "collateral has no id");
        }
        HoldingInsuranceView v;
        try {
            v = origination.get().uri("/api/collateral-journey/holdings/{id}", collateralId)
                    .retrieve().body(HoldingInsuranceView.class);
        } catch (HttpClientErrorException.NotFound e) {
            return new InsuranceCover(Outcome.UNAVAILABLE, null, null, "holding " + collateralId + " not found");
        } catch (Exception e) {
            log.warn("origination collateral-journey unavailable for holding {} ({})", collateralId, e.getMessage());
            return new InsuranceCover(Outcome.UNAVAILABLE, null, null,
                    "origination-service unavailable: " + UpstreamErrors.reason(e));
        }
        if (v == null || v.insuranceExpiry() == null || v.insuranceExpiry().isBlank()) {
            return new InsuranceCover(Outcome.NOT_CAPTURED, null, v == null ? null : v.insurancePolicyRef(),
                    "no insurance expiry captured on holding " + collateralId);
        }
        try {
            return new InsuranceCover(Outcome.CAPTURED, LocalDate.parse(v.insuranceExpiry()),
                    v.insurancePolicyRef(), null);
        } catch (DateTimeParseException e) {
            return new InsuranceCover(Outcome.UNAVAILABLE, null, v.insurancePolicyRef(),
                    "unreadable insurance expiry '" + v.insuranceExpiry() + "'");
        }
    }
}
