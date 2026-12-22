package com.helix.origination.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.Map;

/**
 * Reads the borrower's sector from counterparty-service so the application can pin
 * it at create time. Sector drives sector-specific financial / projection / scoring
 * templates downstream. Best-effort: returns null when unavailable so application
 * creation never hard-fails on a counterparty-service hiccup.
 *
 * <p>Also carries a confirmed document-intelligence extraction of borrower-identity fields
 * (KYC / constitution / UBO / banking / bureau) to counterparty-service as an ADVISORY
 * borrower-profile prefill suggestion. The suggestion is a pending advisory record the profile
 * tab reads — the authoritative profile write stays the counterparty's own audited human submit
 * (PUT /profile). Best-effort: a hiccup never fails the origination confirm.</p>
 */
@Component
public class CounterpartyClient {

    private static final Logger log = LoggerFactory.getLogger(CounterpartyClient.class);

    private final RestClient client;

    public CounterpartyClient(@Value("${helix.counterparty-service.base-url:http://localhost:8082}") String baseUrl) {
        this.client = HelixRestClients.build("origination.counterparty", baseUrl);
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    private record CounterpartyDto(String reference, String sector, String segment) { }

    public String sectorFor(String counterpartyRef) {
        if (counterpartyRef == null || counterpartyRef.isBlank()) return null;
        try {
            CounterpartyDto cp = client.get().uri("/api/counterparties/by-reference/{r}", counterpartyRef)
                    .retrieve().body(CounterpartyDto.class);
            return cp == null ? null : cp.sector();
        } catch (Exception e) {
            log.warn("counterparty sector lookup unavailable for {} ({})", counterpartyRef, e.getMessage());
            return null;
        }
    }

    /** Advisory response echoed back by counterparty-service when a profile prefill is accepted. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record ProfileSuggestionDto(Long id, String counterpartyReference, String sourceType,
                                       String sourceRef, String status, boolean advisory) { }

    /**
     * POST an advisory borrower-profile prefill suggestion (key -&gt; {value, confidence, …} cells)
     * scoped to the counterparty. Returns the created suggestion, or null when unavailable /
     * the counterparty is unknown. Never throws — routing is fail-soft.
     */
    public ProfileSuggestionDto suggestProfilePrefill(String counterpartyRef, String sourceType,
                                                      String sourceRef, Map<String, Object> fields,
                                                      String actor) {
        if (counterpartyRef == null || counterpartyRef.isBlank() || fields == null || fields.isEmpty()) {
            return null;
        }
        try {
            Map<String, Object> body = Map.of(
                    "sourceType", sourceType == null ? "DOC_INTEL" : sourceType,
                    "sourceRef", sourceRef == null ? "" : sourceRef,
                    "fields", fields);
            return client.post()
                    .uri("/api/counterparties/by-reference/{r}/profile/suggestions", counterpartyRef)
                    .header("X-Actor", actor == null ? "doc.intel" : actor)
                    .body(body)
                    .retrieve()
                    .body(ProfileSuggestionDto.class);
        } catch (Exception e) {
            log.warn("profile-prefill suggestion unavailable for {} ({})", counterpartyRef, e.getMessage());
            return null;
        }
    }
}
