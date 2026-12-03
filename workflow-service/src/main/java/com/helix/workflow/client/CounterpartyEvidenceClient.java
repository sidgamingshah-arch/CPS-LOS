package com.helix.workflow.client;

import com.fasterxml.jackson.databind.JsonNode;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

/**
 * counterparty-service, read-only: the KYC verification that closes KYC_CDD by catch-up (LIFECYCLE-PLAN §5.4):
 * {@code GET /api/counterparties/{id}}, {@code kycStatus == VERIFIED} with {@code verifiedBy / verifiedAt}; and the
 * RM of record ({@code rmId}) that the owner-only withdrawal of a workflow follows
 * ({@link com.helix.workflow.service.WithdrawOwnerGuard}).
 * A 404 is "nothing held" (null); any other failure is a 502 and nothing changes.
 */
@Component
public class CounterpartyEvidenceClient {

    private final RestClient counterparty;

    public CounterpartyEvidenceClient(@Value("${helix.counterparty-service.base-url:http://localhost:8082}") String url,
                                      @Value("${helix.workflow.evidence.connect-timeout-ms:3000}") long connectMs,
                                      @Value("${helix.workflow.evidence.read-timeout-ms:5000}") long readMs) {
        this.counterparty = RestClient.builder().baseUrl(url)
                .requestFactory(DecisionEvidenceClient.factory(connectMs, readMs)).build();
    }

    /** The counterparty record, or null when counterparty-service holds no such id. */
    public JsonNode counterparty(long id) {
        return DecisionEvidenceClient.one("counterparty-service", "counterparty #" + id,
                () -> counterparty.get().uri("/api/counterparties/{id}", id).retrieve().body(JsonNode.class));
    }

    /**
     * {@link #counterparty(long)} for a caller that refuses something other than a stage change when the read fails:
     * the 502's message ends with {@code consequence} (the owner-only withdrawal's refusal).
     */
    public JsonNode counterparty(long id, String consequence) {
        return DecisionEvidenceClient.one("counterparty-service", "counterparty #" + id, consequence,
                () -> counterparty.get().uri("/api/counterparties/{id}", id).retrieve().body(JsonNode.class));
    }
}
