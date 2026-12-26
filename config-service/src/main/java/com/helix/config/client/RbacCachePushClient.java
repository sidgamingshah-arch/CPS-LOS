package com.helix.config.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.UpstreamErrors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * U4 lane d, round 2 (owner Q-c): after an approved change removes a role or moves a person's org unit, each
 * service's actor-directory cache is told to drop its snapshot ({@code POST /api/governance/rbac/cache/invalidate},
 * helix-common {@code ActorRbacCacheController}), so the change is in force at once instead of at the end of the cache
 * life. The services are the eight that
 * {@code AccessReportService} already reads, through the same {@code *_SERVICE_URL} properties: no new host. The call
 * carries no X-Actor, like every other caller of that endpoint: the lane's principal
 * {@value UserAdminReadClient#PRINCIPAL} is read-only ({@code ReadOnlyPrincipalGuard} refuses it any POST). A failure is
 * returned to the caller with its reason (never thrown, never swallowed). NEVER called inside a config-service
 * transaction.
 */
@Component
public class RbacCachePushClient {

    /** One service's answer: PUSHED, or FAILED with the reason. */
    public record Outcome(String service, String status, String reason) {
    }

    private final Map<String, String> serviceUrls = new LinkedHashMap<>();
    private final RestClient http;

    public RbacCachePushClient(@Value("${COUNTERPARTY_SERVICE_URL:http://localhost:8082}") String counterparty,
                               @Value("${ORIGINATION_SERVICE_URL:http://localhost:8083}") String origination,
                               @Value("${RISK_SERVICE_URL:http://localhost:8084}") String risk,
                               @Value("${DECISION_SERVICE_URL:http://localhost:8085}") String decision,
                               @Value("${PORTFOLIO_SERVICE_URL:http://localhost:8086}") String portfolio,
                               @Value("${COPILOT_SERVICE_URL:http://localhost:8087}") String copilot,
                               @Value("${LIMIT_SERVICE_URL:http://localhost:8088}") String limits,
                               @Value("${WORKFLOW_SERVICE_URL:http://localhost:8089}") String workflow) {
        serviceUrls.put("counterparty-service", trim(counterparty));
        serviceUrls.put("origination-service", trim(origination));
        serviceUrls.put("risk-service", trim(risk));
        serviceUrls.put("decision-service", trim(decision));
        serviceUrls.put("portfolio-service", trim(portfolio));
        serviceUrls.put("copilot-service", trim(copilot));
        serviceUrls.put("limit-service", trim(limits));
        serviceUrls.put("workflow-service", trim(workflow));
        // ENG-03: one bounded client; each service's absolute URL is given per call.
        this.http = HelixRestClients.named("config.user-admin-rbac-push")
                .defaults(Duration.ofSeconds(2), Duration.ofSeconds(5))
                .build(null);
    }

    /** Tells every service to drop its actor-directory snapshot; one outcome per service, in a fixed order. */
    public java.util.List<Outcome> pushAll() {
        java.util.List<Outcome> out = new java.util.ArrayList<>();
        for (Map.Entry<String, String> svc : serviceUrls.entrySet()) {
            String url = svc.getValue() + "/api/governance/rbac/cache/invalidate";
            try {
                http.post().uri(url).retrieve().toBodilessEntity();
                out.add(new Outcome(svc.getKey(), "PUSHED", null));
            } catch (Exception e) {
                out.add(new Outcome(svc.getKey(), "FAILED", UpstreamErrors.reason(svc.getKey(), e)));
            }
        }
        return out;
    }

    private static String trim(String url) {
        return url == null ? "" : url.replaceAll("/+$", "");
    }
}
