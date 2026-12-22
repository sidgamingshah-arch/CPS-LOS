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
import org.springframework.web.util.UriComponentsBuilder;

import java.net.http.HttpClient;
import java.time.Duration;

/**
 * The read side of the knowledge features (F2 decision memory, F3 company intelligence, F4 book opportunities):
 * plain, read-only GETs against the owning services' EXISTING endpoints, answered as the raw JSON tree — a typed DTO
 * would turn a field the upstream did not send into {@code 0} / {@code false}, and these features quote a figure
 * exactly as its owner states it and say NOT_STATED for an absent one.
 *
 * <p>NEVER THROWS. Every outcome is a {@link Read}: the body, a 404 with the upstream's own message, or a failure
 * with its human reason ({@link UpstreamErrors#reason}). Bounded (3 s connect, 15 s read) so one slow owner cannot
 * hold a whole page. {@link Read#source()} names the read as the gateway routes it, which is what a screen shows
 * beside the figure.</p>
 */
@Component
public class IntelReadClient {

    private static final Logger log = LoggerFactory.getLogger(IntelReadClient.class);

    public enum Upstream { COUNTERPARTY, ORIGINATION, PORTFOLIO, LIMITS, RISK }

    /** One read: {@code outcome} OK | NOT_FOUND | FAILED, the body when OK, and the source it was read from. */
    public record Read(String outcome, JsonNode body, Integer status, String reason, String source) {
        public boolean ok() {
            return "OK".equals(outcome);
        }

        public boolean notFound() {
            return "NOT_FOUND".equals(outcome);
        }
    }

    private final RestClient counterparty;
    private final RestClient origination;
    private final RestClient portfolio;
    private final RestClient limits;
    private final RestClient risk;

    public IntelReadClient(@Value("${helix.counterparty-service.base-url}") String counterpartyUrl,
                           @Value("${helix.origination-service.base-url}") String originationUrl,
                           @Value("${helix.portfolio-service.base-url}") String portfolioUrl,
                           @Value("${helix.limit-service.base-url}") String limitUrl,
                           @Value("${helix.risk-service.base-url}") String riskUrl) {
        this.counterparty = client("decision.intel-read.counterparty", counterpartyUrl);
        this.origination = client("decision.intel-read.origination", originationUrl);
        this.portfolio = client("decision.intel-read.portfolio", portfolioUrl);
        this.limits = client("decision.intel-read.limit", limitUrl);
        this.risk = client("decision.intel-read.risk", riskUrl);
    }

    private static RestClient client(String name, String baseUrl) {
        return HelixRestClients.named(name)
                .jdk(b -> b.version(HttpClient.Version.HTTP_1_1))
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(15))
                .build(baseUrl);
    }

    /** {@code GET path} on {@code upstream} ({@code path} a URI template expanded with {@code vars}). Never throws. */
    public Read get(Upstream upstream, String path, Object... vars) {
        String name = serviceName(upstream);
        String source = prefix(upstream) + UriComponentsBuilder.fromUriString(path).buildAndExpand(vars).encode().toUriString();
        try {
            JsonNode body = clientFor(upstream).get().uri(path, vars).retrieve().body(JsonNode.class);
            if (body == null) return new Read("FAILED", null, null, name + " answered an empty body", source);
            return new Read("OK", body, 200, null, source);
        } catch (RestClientResponseException e) {
            int status = e.getStatusCode().value();
            return new Read(status == 404 ? "NOT_FOUND" : "FAILED", null, status, UpstreamErrors.reason(name, e), source);
        } catch (Exception e) {
            String why = UpstreamErrors.reason(name, e);
            log.warn("intel read: {} GET {} unavailable ({})", name, path, why);
            return new Read("FAILED", null, null, why, source);
        }
    }

    public static String serviceName(Upstream u) {
        return switch (u) {
            case COUNTERPARTY -> "counterparty-service";
            case ORIGINATION -> "origination-service";
            case PORTFOLIO -> "portfolio-service";
            case LIMITS -> "limit-service";
            case RISK -> "risk-service";
        };
    }

    /** The gateway prefix that routes to the service. */
    public static String prefix(Upstream u) {
        return switch (u) {
            case COUNTERPARTY -> "/counterparty";
            case ORIGINATION -> "/origination";
            case PORTFOLIO -> "/portfolio";
            case LIMITS -> "/limits";
            case RISK -> "/risk";
        };
    }

    private RestClient clientFor(Upstream u) {
        return switch (u) {
            case COUNTERPARTY -> counterparty;
            case ORIGINATION -> origination;
            case PORTFOLIO -> portfolio;
            case LIMITS -> limits;
            case RISK -> risk;
        };
    }
}
