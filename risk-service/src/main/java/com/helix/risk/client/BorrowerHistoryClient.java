package com.helix.risk.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Instant;
import java.util.Comparator;
import java.util.List;

/**
 * Reads a borrower's PRIOR credit applications from origination-service — the
 * "is this borrower already known to us?" (Existing-To-Bank) lookup behind the
 * questionnaire's advisory auto-fill.
 *
 * <p>Read-only and fail-soft: any failure returns an EMPTY history, which the
 * auto-fill treats as "New-To-Bank" — it then suggests nothing rather than
 * inventing evidence. Degrading to fewer suggestions is always safe; degrading
 * to fabricated ones would not be.</p>
 */
@Component
public class BorrowerHistoryClient {

    private static final Logger log = LoggerFactory.getLogger(BorrowerHistoryClient.class);

    private final RestClient client;

    public BorrowerHistoryClient(@Value("${helix.origination-service.base-url}") String baseUrl) {
        this.client = HelixRestClients.build("risk.origination", baseUrl);
    }

    /** One prior application of the same borrower (unknown fields ignored — a tolerant view). */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record PriorApplication(String reference, String counterpartyRef, String counterpartyName,
                                   String jurisdiction, String segment, String sector, String facilityType,
                                   double requestedAmount, String currency, String status,
                                   boolean spreadConfirmed, Instant createdAt) {
    }

    /**
     * Every application of this counterparty EXCEPT {@code excludeReference}, newest first.
     * Empty when the counterparty ref is unknown or origination-service is unreachable.
     */
    public List<PriorApplication> priorApplications(String counterpartyRef, String excludeReference) {
        if (counterpartyRef == null || counterpartyRef.isBlank()) {
            return List.of();
        }
        try {
            PriorApplication[] arr = client.get()
                    .uri("/api/applications/by-counterparty/{ref}", counterpartyRef)
                    .retrieve()
                    .body(PriorApplication[].class);
            if (arr == null) {
                return List.of();
            }
            return java.util.Arrays.stream(arr)
                    .filter(a -> a.reference() != null && !a.reference().equals(excludeReference))
                    .sorted(Comparator.comparing(PriorApplication::createdAt,
                                    Comparator.nullsFirst(Comparator.<Instant>naturalOrder()))
                            .reversed())
                    .toList();
        } catch (Exception e) {
            log.warn("origination-service borrower history for {} unavailable ({}); "
                    + "auto-fill treats the borrower as New-To-Bank", counterpartyRef, e.getMessage());
            return List.of();
        }
    }
}
