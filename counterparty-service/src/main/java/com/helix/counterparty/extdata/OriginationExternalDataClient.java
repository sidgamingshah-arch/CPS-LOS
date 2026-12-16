package com.helix.counterparty.extdata;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.UpstreamErrors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * READ-ONLY: the external data origination-service keeps for a counterparty (GSTN returns, Account Aggregator
 * statements — D3), so the counterparty's External data panel and the hub's freshness monitor can show every domain
 * in one place. Fail-SOFT: an unreadable answer is {@code read:false} with the reason, which the caller shows as
 * NOT_STATED — never an empty list that reads as "no data".
 */
@Component
public class OriginationExternalDataClient {

    private static final TypeReference<Map<String, Object>> MAP = new TypeReference<>() { };
    private final RestClient client;
    private final ObjectMapper json = new ObjectMapper();

    public OriginationExternalDataClient(@Value("${helix.origination-service.base-url}") String baseUrl) {
        org.springframework.http.client.SimpleClientHttpRequestFactory f =
                new org.springframework.http.client.SimpleClientHttpRequestFactory();
        f.setConnectTimeout(Duration.ofSeconds(2));
        f.setReadTimeout(Duration.ofSeconds(5));
        this.client = RestClient.builder().baseUrl(baseUrl).requestFactory(f).build();
    }

    /** {@code {read, reason?, body}} for origination's per-counterparty external data. */
    public Map<String, Object> forCounterparty(String counterpartyRef, String asOf) {
        return read("/api/external-data/counterparties/" + counterpartyRef + (asOf == null ? "" : "?asOf=" + asOf));
    }

    /** {@code {read, reason?, body}} for origination's freshness monitor. */
    public Map<String, Object> freshness(String asOf) {
        return read("/api/external-data/freshness" + (asOf == null ? "" : "?asOf=" + asOf));
    }

    private Map<String, Object> read(String uri) {
        Map<String, Object> out = new LinkedHashMap<>();
        try {
            String body = client.get().uri(uri).retrieve().body(String.class);
            out.put("read", true);
            out.put("body", body == null || body.isBlank() ? Map.of() : json.readValue(body, MAP));
        } catch (Exception e) {
            out.put("read", false);
            out.put("reason", "origination-service could not serve its external data: " + UpstreamErrors.reason("origination-service", e));
            out.put("body", Map.of("domains", List.of()));
        }
        return out;
    }
}
