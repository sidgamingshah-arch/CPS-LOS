package com.helix.counterparty.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.UpstreamErrors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * The other services' helix-common {@code /api/data-protection} endpoints (G3), called by the data-protection hub as
 * the service principal {@code system.counterparty-service}. Every call answers a {@link Call} — the body, or the
 * reason it failed (the upstream's own message, never its body) — and never throws, so one service down makes its
 * section NOT_STATED rather than failing the whole sweep or export. Bounded (3 s connect, 60 s read).
 */
@Component
public class DataProtectionPeers {

    public static final String ACTOR = "system.counterparty-service";
    private static final ObjectMapper JSON = new ObjectMapper();

    public record Call(boolean ok, Map<String, Object> body, Integer status, String reason) {
    }

    private final Map<String, RestClient> peers = new LinkedHashMap<>();

    public DataProtectionPeers(@Value("${helix.data-protection.peers.config:${CONFIG_SERVICE_URL:http://localhost:8081}}") String config,
                               @Value("${helix.data-protection.peers.origination:${ORIGINATION_SERVICE_URL:http://localhost:8083}}") String origination,
                               @Value("${helix.data-protection.peers.risk:${RISK_SERVICE_URL:http://localhost:8084}}") String risk,
                               @Value("${helix.data-protection.peers.decision:${DECISION_SERVICE_URL:http://localhost:8085}}") String decision,
                               @Value("${helix.data-protection.peers.portfolio:${PORTFOLIO_SERVICE_URL:http://localhost:8086}}") String portfolio,
                               @Value("${helix.data-protection.peers.copilot:${COPILOT_SERVICE_URL:http://localhost:8087}}") String copilot,
                               @Value("${helix.data-protection.peers.limit:${LIMIT_SERVICE_URL:http://localhost:8088}}") String limit,
                               @Value("${helix.data-protection.peers.workflow:${WORKFLOW_SERVICE_URL:http://localhost:8089}}") String workflow) {
        add("config-service", config);
        add("origination-service", origination);
        add("risk-service", risk);
        add("decision-service", decision);
        add("portfolio-service", portfolio);
        add("copilot-service", copilot);
        add("limit-service", limit);
        add("workflow-service", workflow);
    }

    private void add(String name, String url) {
        if (url == null || url.isBlank()) return;
        // ENG-03: HttpURLConnection (HTTP/1.1 only), so the read timeout bounds a subject export's body as well.
        peers.put(name, HelixRestClients.named("counterparty.privacy-peer")
                .urlConnection().noRedirects().noProxy()
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(60))
                .why("a retention sweep / erasure executes on every row of the peer service, each re-checked")
                .build(url));
    }

    /** The peer services, in a fixed order (counterparty-service itself is served in-process by the hub). */
    public java.util.Set<String> names() {
        return peers.keySet();
    }

    @SuppressWarnings("unchecked")
    public Call get(String service, String path, Object... vars) {
        RestClient c = peers.get(service);
        if (c == null) return new Call(false, null, null, service + " is not configured");
        try {
            String body = c.get().uri(path, vars).header("X-Actor", ACTOR).retrieve().body(String.class);
            return new Call(true, body == null ? Map.of() : JSON.readValue(body, LinkedHashMap.class), 200, null);
        } catch (RestClientResponseException e) {
            return new Call(false, null, e.getStatusCode().value(), UpstreamErrors.reason(service, e));
        } catch (Exception e) {
            return new Call(false, null, null, UpstreamErrors.reason(service, e));
        }
    }

    @SuppressWarnings("unchecked")
    public Call post(String service, String path, Object body) {
        RestClient c = peers.get(service);
        if (c == null) return new Call(false, null, null, service + " is not configured");
        try {
            String out = c.post().uri(path).header("X-Actor", ACTOR).header("Content-Type", "application/json")
                    .body(JSON.writeValueAsString(body)).retrieve().body(String.class);
            return new Call(true, out == null ? Map.of() : JSON.readValue(out, LinkedHashMap.class), 200, null);
        } catch (RestClientResponseException e) {
            return new Call(false, null, e.getStatusCode().value(), UpstreamErrors.reason(service, e));
        } catch (Exception e) {
            return new Call(false, null, null, UpstreamErrors.reason(service, e));
        }
    }
}
