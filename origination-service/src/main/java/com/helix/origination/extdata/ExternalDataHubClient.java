package com.helix.origination.extdata;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * origination-service's call to the external data hub (counterparty-service {@code POST /api/external-data/retrieve},
 * D3) for the domains it keeps: GSTN returns and Account Aggregator statements. The hub decides whether any provider
 * may be called (registry, approval, licence, quota, DATA egress allow-list), calls it, meters it and keeps the
 * response as evidence; this service only lands what the hub hands back. The person's X-Actor is passed through.
 * A refusal from the hub is passed on with its own status and message; the hub unreachable is a 502.
 */
@Component
public class ExternalDataHubClient {

    private static final TypeReference<Map<String, Object>> MAP = new TypeReference<>() { };
    private final RestClient client;
    private final ObjectMapper json = new ObjectMapper();

    public ExternalDataHubClient(@Value("${helix.counterparty-service.base-url}") String baseUrl) {
        // the hub may try several providers in turn, each bounded by its own timeout
        this.client = HelixRestClients.named("origination.external-data-hub").urlConnection()
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(90))
                .why("the hub may try several providers in turn (EXTERNAL_DATA_ROUTING), each bounded by its own timeout")
                .build(baseUrl);
    }

    public Map<String, Object> retrieve(Map<String, Object> body, String actor) {
        try {
            String txt = client.post().uri("/api/external-data/retrieve")
                    .header("X-Actor", actor)
                    // Theme R: the hub re-checks a step-up on external-data-fetch; forward the person's proof.
                    .headers(com.helix.common.security.StepUpGuard::propagate)
                    .header("X-Caller-Service", "origination-service")
                    .header("Content-Type", "application/json")
                    .body(body)
                    .retrieve().body(String.class);
            return txt == null || txt.isBlank() ? new LinkedHashMap<>() : json.readValue(txt, MAP);
        } catch (RestClientResponseException e) {
            int status = e.getStatusCode().value();
            String message = UpstreamErrors.messageOf(e.getResponseBodyAsString());
            if (status >= 400 && status < 500) {
                HttpStatus s = HttpStatus.resolve(status);
                throw new ApiException(s == null ? HttpStatus.CONFLICT : s,
                        message == null ? "the external data hub refused the request (" + status + ")" : message);
            }
            throw new ApiException(HttpStatus.BAD_GATEWAY, "the external data hub (counterparty-service) could not serve "
                    + "the request: " + (message == null ? UpstreamErrors.reason("counterparty-service", e) : message));
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "the external data hub (counterparty-service) is not reachable: "
                    + UpstreamErrors.reason("counterparty-service", e));
        }
    }
}
