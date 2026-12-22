package com.helix.origination.intake;

import com.helix.common.http.HelixRestClients;
import com.helix.common.ingest.Canonical.ApplicationIntake.Customer;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.MediaType;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.util.List;
import java.util.Map;

/**
 * Theme I: origination's calls to counterparty-service for the channel intake — the SERVICE-only resolution door (as
 * {@code system.origination-service}) and the live reads of a counterparty (its name for the bank's register, its RM of
 * record for the duplicate notice). Every call has the {@link HelixRestClients} timeouts.
 */
@Component
public class ChannelCounterpartyClient {

    public static final String PRINCIPAL = "system.origination-service";

    private final RestClient client;

    public ChannelCounterpartyClient(@Value("${helix.counterparty-service.base-url:http://localhost:8082}") String baseUrl) {
        this.client = HelixRestClients.build("origination.channel-intake-counterparty", baseUrl);
    }

    /**
     * counterparty-service's answer. {@code notLinked} names each match the door would not link, with its reason (for
     * bank users only).
     */
    public record Resolution(Long counterpartyId, String counterpartyRef, String counterpartyName, String jurisdiction,
                             String segment, String matchKind, List<String> possibleDuplicates,
                             boolean negativeCheckHit, boolean created, boolean replayed, List<String> notLinked,
                             boolean relationshipClosed) {
    }

    /** Thrown with the upstream's status and its own message (never its body), for the intake to map. */
    public static final class Refused extends RuntimeException {
        private final int status;

        public Refused(int status, String message) {
            super(message);
            this.status = status;
        }

        public int status() {
            return status;
        }
    }

    /** Resolves the customer; {@code jurisdictions} are the channel policy's (the door links nothing outside them). */
    public Resolution resolve(String channel, String intakeRef, String channelPrincipal, Customer customer,
                              List<String> jurisdictions) {
        try {
            return client.post().uri("/api/initiation/intake/resolve")
                    .header("X-Actor", PRINCIPAL)
                    .contentType(MediaType.APPLICATION_JSON)
                    .body(Map.of("channel", channel, "intakeRef", intakeRef, "channelPrincipal", channelPrincipal,
                            "customer", customer, "jurisdictions", jurisdictions))
                    .retrieve().body(Resolution.class);
        } catch (RestClientResponseException e) {
            throw new Refused(e.getStatusCode().value(), com.helix.common.web.UpstreamErrors.reason("counterparty-service", e));
        } catch (RuntimeException e) {
            throw new Refused(502, com.helix.common.web.UpstreamErrors.reason("counterparty-service", e));
        }
    }

    /** The counterparty as counterparty-service holds it now; null when it holds none (404); throws on an outage. */
    public Map<String, Object> counterparty(String reference) {
        try {
            return client.get().uri("/api/counterparties/by-reference/{r}", reference)
                    .retrieve().body(new ParameterizedTypeReference<Map<String, Object>>() { });
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) return null;
            throw new IllegalStateException(com.helix.common.web.UpstreamErrors.reason("counterparty-service", e));
        } catch (RuntimeException e) {
            throw new IllegalStateException(com.helix.common.web.UpstreamErrors.reason("counterparty-service", e));
        }
    }
}
