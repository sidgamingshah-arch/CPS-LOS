package com.helix.workflow.client;

import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

/**
 * risk-service, read-only: the rating confirmation, the capital projection and the pricing acceptance that close
 * RATING, CAPITAL_PROJECTION and PRICING by catch-up (LIFECYCLE-PLAN §5.4; PRICING since D-L2 (d)). One read,
 * {@code GET /api/risk/{ref}} (RiskSummary: {@code rating.confirmed / confirmedBy / confirmedAt},
 * {@code capital.createdAt}, {@code pricing.id / accepted / acceptedBy / acceptedAt}). A 404 is "nothing held"
 * (null); any other failure is a 502 and nothing changes.
 */
@Component
public class RiskEvidenceClient {

    private final RestClient risk;

    public RiskEvidenceClient(@Value("${helix.risk-service.base-url:http://localhost:8084}") String url,
                              @Value("${helix.workflow.evidence.connect-timeout-ms:3000}") long connectMs,
                              @Value("${helix.workflow.evidence.read-timeout-ms:5000}") long readMs) {
        this.risk = RestClient.builder().baseUrl(url)
                .requestFactory(DecisionEvidenceClient.factory(connectMs, readMs)).build();
    }

    /** The deal's risk summary, or null when risk-service holds nothing for it. */
    public JsonNode summary(String ref) {
        return DecisionEvidenceClient.one("risk-service", "the risk summary of " + ref,
                () -> risk.get().uri("/api/risk/{ref}", ref).retrieve().body(JsonNode.class));
    }
}
