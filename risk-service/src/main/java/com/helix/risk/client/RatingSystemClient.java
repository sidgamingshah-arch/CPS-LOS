package com.helix.risk.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Arrays;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

/**
 * The reads and the one outbound call of the internal-rating-system adapter (roadmap D1).
 *
 * <ul>
 *   <li>The governed masters in config-service: {@code RATING_SYSTEM_OF_RECORD} (the jurisdiction's mode),
 *       {@code INTERNAL_RATING_SYSTEM} (the system definition) and {@code INTERNAL_RATING_FIELD_MAP} (the field map).
 *       A plain 404 is "no such record" ({@link Optional#empty()}); anything else that is not an answer is a 502
 *       naming config-service.</li>
 *   <li>CPS's records the request is mapped FROM: origination's credit inputs and deal envelope, counterparty-service's
 *       master record. Each verbatim; an outage is a 502 naming the service.</li>
 *   <li>The outbound POST to the system's endpoint: the exact bytes CPS hashed, bounded by the system's own
 *       {@code timeoutMs}, to a host on {@code helix.risk.internal-rating.allowed-hosts} only (the egress allow-list
 *       is the deployment's, the endpoint the governed master's — two keys).</li>
 * </ul>
 */
@Component
public class RatingSystemClient {

    private final RestClient config;
    private final RestClient origination;
    private final RestClient counterparty;
    private final Set<String> allowedHosts;
    private final HttpClient http = HelixRestClients.named("risk.internal-rating-system")
            .jdk(b -> b.followRedirects(HttpClient.Redirect.NEVER))
            .connectDefault(Duration.ofSeconds(3))
            .readPerRequest("the rating system record's timeoutMs, min 500 ms, whole exchange incl. body")
            .httpClient();

    public RatingSystemClient(@Value("${helix.config-service.base-url}") String configUrl,
                              @Value("${helix.origination-service.base-url}") String originationUrl,
                              @Value("${helix.counterparty-service.base-url:http://localhost:8082}") String counterpartyUrl,
                              @Value("${helix.risk.internal-rating.allowed-hosts:localhost,127.0.0.1}") String hosts) {
        this.config = HelixRestClients.named("risk.internal-rating.config").urlConnection()
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(15)).build(configUrl);
        this.origination = HelixRestClients.named("risk.internal-rating.origination").urlConnection()
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(15)).build(originationUrl);
        this.counterparty = HelixRestClients.named("risk.internal-rating.counterparty").urlConnection()
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(15)).build(counterpartyUrl);
        this.allowedHosts = new LinkedHashSet<>();
        Arrays.stream(hosts == null ? new String[0] : hosts.split(","))
                .map(s -> s.trim().toLowerCase(Locale.ROOT)).filter(s -> !s.isEmpty()).forEach(allowedHosts::add);
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(Long id, String masterType, String recordKey, String jurisdiction,
                                  Map<String, Object> payload, String status, int version) {
    }

    /** The active record, empty on a plain 404; a 502 naming config-service on an outage. */
    public Optional<MasterRecordDto> master(String type, String key) {
        try {
            return Optional.ofNullable(config.get().uri("/api/masters/{t}/{k}", type, key).retrieve()
                    .body(MasterRecordDto.class));
        } catch (HttpClientErrorException.NotFound nf) {
            return Optional.empty();
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "config-service could not serve the " + type + " record "
                    + key + ": " + UpstreamErrors.reason("config-service", e));
        }
    }

    public JsonNode creditInputs(String ref) {
        return json(origination, "origination-service", "the credit inputs of " + ref,
                "/api/applications/{r}/credit-inputs", ref);
    }

    public JsonNode envelope(String ref) {
        return json(origination, "origination-service", "the envelope of " + ref, "/api/applications/{r}/envelope", ref);
    }

    public JsonNode counterparty(String counterpartyRef) {
        return json(counterparty, "counterparty-service", "counterparty " + counterpartyRef,
                "/api/counterparties/by-reference/{r}", counterpartyRef);
    }

    private static JsonNode json(RestClient client, String service, String what, String uri, Object... vars) {
        try {
            return client.get().uri(uri, vars).retrieve().body(JsonNode.class);
        } catch (HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound(service + " holds no record of " + what);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, service + " could not serve " + what + ": "
                    + UpstreamErrors.reason(service, e));
        }
    }

    /** True when the endpoint's host is on the deployment's egress allow-list. */
    public boolean hostAllowed(String endpoint) {
        try {
            String host = URI.create(endpoint).getHost();
            return host != null && allowedHosts.contains(host.toLowerCase(Locale.ROOT));
        } catch (IllegalArgumentException e) {
            return false;
        }
    }

    public Set<String> allowedHosts() {
        return allowedHosts;
    }

    /** The system's answer to one POST: its HTTP status and its body, verbatim. */
    public record Answer(int status, String body) {
    }

    /**
     * POSTs {@code body} — the exact bytes CPS hashed — to {@code url}. Throws {@link java.io.IOException} (or an
     * {@link InterruptedException}) when the system cannot be reached in time; the caller records that as
     * SYSTEM_UNAVAILABLE. Never follows a redirect off the allow-listed host.
     */
    public Answer post(String url, byte[] body, int timeoutMs, String requestId) throws java.io.IOException,
            InterruptedException {
        HttpRequest req = HttpRequest.newBuilder(URI.create(url))
                .timeout(Duration.ofMillis(Math.max(500, timeoutMs)))
                .header("Content-Type", "application/json")
                .header("X-Request-Id", requestId)
                .POST(HttpRequest.BodyPublishers.ofByteArray(body))
                .build();
        HttpResponse<byte[]> r = HelixRestClients.send(http, req, HttpResponse.BodyHandlers.ofByteArray());
        return new Answer(r.statusCode(), r.body() == null ? "" : new String(r.body(), StandardCharsets.UTF_8));
    }
}
