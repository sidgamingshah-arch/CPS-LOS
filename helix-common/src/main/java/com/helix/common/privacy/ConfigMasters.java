package com.helix.common.privacy;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.UpstreamErrors;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.net.http.HttpClient;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * A STRICT read of config-service's active master records (G3 / E3): the records, or the reason they could not be read
 * — never an empty list standing in for an outage, so a caller can refuse (a retention act on rules it could not read)
 * or label its fallback {@code BUILT_IN_DEFAULT} honestly. Bounded (2 s connect, 8 s read). Never throws.
 */
public final class ConfigMasters {

    private static final ObjectMapper JSON = new ObjectMapper();

    /** One active record. */
    public record Rec(Long id, String recordKey, String jurisdiction, Map<String, Object> payload, Integer version,
                      String maker, String checker) {
    }

    /** The outcome: {@code records} when {@code ok}, else {@code reason}. */
    public record Read(boolean ok, List<Rec> records, String reason) {
    }

    private final RestClient client;
    private final boolean configured;

    public ConfigMasters(String baseUrl) {
        this.configured = baseUrl != null && !baseUrl.isBlank();
        JdkClientHttpRequestFactory f = new JdkClientHttpRequestFactory(HttpClient.newBuilder()
                .version(HttpClient.Version.HTTP_1_1).connectTimeout(Duration.ofSeconds(2)).build());
        f.setReadTimeout(Duration.ofSeconds(8));
        this.client = configured ? RestClient.builder().requestFactory(f).baseUrl(baseUrl).build() : null;
    }

    public boolean configured() {
        return configured;
    }

    @SuppressWarnings("unchecked")
    public Read listActive(String type) {
        if (!configured) return new Read(false, List.of(), "config-service is not configured for this service");
        try {
            JsonNode arr = client.get().uri("/api/masters/{t}", type).retrieve().body(JsonNode.class);
            List<Rec> out = new ArrayList<>();
            if (arr != null && arr.isArray()) {
                for (JsonNode n : arr) {
                    Map<String, Object> payload = n.path("payload").isObject()
                            ? JSON.convertValue(n.path("payload"), LinkedHashMap.class) : new LinkedHashMap<>();
                    out.add(new Rec(n.path("id").isNumber() ? n.path("id").asLong() : null, n.path("recordKey").asText(null),
                            n.path("jurisdiction").isNull() ? null : n.path("jurisdiction").asText(null), payload,
                            n.path("version").isNumber() ? n.path("version").asInt() : null,
                            n.path("maker").asText(null), n.path("checker").asText(null)));
                }
            }
            return new Read(true, out, null);
        } catch (RestClientResponseException e) {
            return new Read(false, List.of(), "config-service answered " + e.getStatusCode().value() + " for " + type
                    + ": " + UpstreamErrors.reason("config-service", e));
        } catch (Exception e) {
            return new Read(false, List.of(), UpstreamErrors.reason("config-service", e));
        }
    }
}
