package com.helix.decision.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.net.http.HttpClient;
import java.time.Duration;

/**
 * The upstream half of the case view ({@code GET /api/case/{ref}}): plain, read-only GETs against the
 * existing endpoints of origination-, risk-, limit-, workflow- and counterparty-service, answered as the RAW JSON tree
 * the endpoint returned. Raw on purpose: a typed DTO turns a field the upstream did not send into
 * {@code 0} / {@code false}, and the case view's whole contract is that a figure is quoted exactly as its
 * endpoint states it and an absent one reads NOT_STATED — never a default.
 *
 * <p>NEVER THROWS. Every outcome is a {@link Read}: the body, a 404 (with the upstream's own message), or a
 * failure with its human reason ({@link UpstreamErrors#reason}). Short timeouts (3 s connect, 10 s read):
 * one slow upstream must not hold the whole aggregate, and each section of the view is fail-soft.</p>
 */
@Component
public class CaseReadClient {

    private static final Logger log = LoggerFactory.getLogger(CaseReadClient.class);

    /** The four upstreams the case view reads, each named as the gateway routes it. */
    public enum Upstream { ORIGINATION, RISK, LIMITS, WORKFLOW, COUNTERPARTY }

    /**
     * One read. {@code outcome} is {@code OK} (2xx, {@code body} set), {@code NOT_FOUND} (404, {@code reason}
     * the upstream's own text) or {@code FAILED} (unreachable, 5xx, any other 4xx, unreadable — {@code reason}).
     */
    public record Read(String outcome, JsonNode body, Integer status, String reason) {
        public boolean ok() {
            return "OK".equals(outcome);
        }

        public boolean notFound() {
            return "NOT_FOUND".equals(outcome);
        }
    }

    private final RestClient origination;
    private final RestClient risk;
    private final RestClient limits;
    private final RestClient workflow;
    private final RestClient counterparty;

    public CaseReadClient(@Value("${helix.origination-service.base-url}") String originationUrl,
                          @Value("${helix.risk-service.base-url}") String riskUrl,
                          @Value("${helix.limit-service.base-url}") String limitUrl,
                          @Value("${helix.workflow-service.base-url}") String workflowUrl,
                          @Value("${helix.counterparty-service.base-url}") String counterpartyUrl) {
        this.origination = client("decision.case-read.origination", originationUrl);
        this.risk = client("decision.case-read.risk", riskUrl);
        this.limits = client("decision.case-read.limit", limitUrl);
        this.workflow = client("decision.case-read.workflow", workflowUrl);
        this.counterparty = client("decision.case-read.counterparty", counterpartyUrl);
    }

    private static RestClient client(String name, String baseUrl) {
        return HelixRestClients.named(name)
                .jdk(b -> b.version(HttpClient.Version.HTTP_1_1))
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(10))
                .build(baseUrl);
    }

    /**
     * {@code GET path} on {@code upstream}, {@code path} a URI template expanded with {@code vars} (each
     * value encoded). Never throws.
     */
    public Read get(Upstream upstream, String path, Object... vars) {
        String name = serviceName(upstream);
        try {
            JsonNode body = clientFor(upstream).get().uri(path, vars).retrieve().body(JsonNode.class);
            if (body == null) {
                return new Read("FAILED", null, null, name + " answered an empty body");
            }
            return new Read("OK", body, 200, null);
        } catch (RestClientResponseException e) {
            int status = e.getStatusCode().value();
            String why = UpstreamErrors.reason(name, e);
            return new Read(status == 404 ? "NOT_FOUND" : "FAILED", null, status, why);
        } catch (Exception e) {
            String why = UpstreamErrors.reason(name, e);
            log.warn("case view: {} GET {} unavailable ({})", name, path, why);
            return new Read("FAILED", null, null, why);
        }
    }

    /** The service's name, as a reason names it. */
    public static String serviceName(Upstream u) {
        return switch (u) {
            case ORIGINATION -> "origination-service";
            case RISK -> "risk-service";
            case LIMITS -> "limit-service";
            case WORKFLOW -> "workflow-service";
            case COUNTERPARTY -> "counterparty-service";
        };
    }

    /** The gateway prefix that routes to the service (the first path segment the gateway strips). */
    public static String gatewayPrefix(Upstream u) {
        return switch (u) {
            case ORIGINATION -> "/origination";
            case RISK -> "/risk";
            case LIMITS -> "/limits";
            case WORKFLOW -> "/workflow";
            case COUNTERPARTY -> "/counterparty";
        };
    }

    private RestClient clientFor(Upstream u) {
        return switch (u) {
            case ORIGINATION -> origination;
            case RISK -> risk;
            case LIMITS -> limits;
            case WORKFLOW -> workflow;
            case COUNTERPARTY -> counterparty;
        };
    }
}
