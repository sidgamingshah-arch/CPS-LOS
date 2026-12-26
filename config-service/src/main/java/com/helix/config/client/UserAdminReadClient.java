package com.helix.config.client;

import com.helix.common.http.HelixRestClients;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.List;
import java.util.Map;

/**
 * U4 lane d: the read-only fan-out behind a leaver's readiness — workflow's open tasks
 * ({@code GET /api/report-sources/tasks}), counterparty-service's RMs of record ({@code GET /api/counterparties}) and its
 * pending ownership transfers ({@code GET /api/initiation/ownership/pending}). Every call goes as the lane's own declared,
 * read-only service principal {@value #PRINCIPAL} (seeded by {@code UserAdminSeeder}; never portfolio's report reader).
 * A failure is thrown to the caller, which states the section NOT_STATED with the reason, never an empty clean list.
 * NEVER called inside a config-service transaction.
 */
@Component
public class UserAdminReadClient {

    /** The lane's read-only service principal (ACTOR_ROLE, declared SERVICE, role REPORT_READER_SERVICE). */
    public static final String PRINCIPAL = "system.user-admin";

    private static final ParameterizedTypeReference<List<Map<String, Object>>> ROWS = new ParameterizedTypeReference<>() { };

    private final RestClient http;
    private final String workflowUrl;
    private final String counterpartyUrl;

    public UserAdminReadClient(@Value("${WORKFLOW_SERVICE_URL:http://localhost:8089}") String workflowUrl,
                               @Value("${COUNTERPARTY_SERVICE_URL:http://localhost:8082}") String counterpartyUrl) {
        this.workflowUrl = trim(workflowUrl);
        this.counterpartyUrl = trim(counterpartyUrl);
        // ENG-03: one bounded client; each owner's absolute URL is given per call.
        this.http = HelixRestClients.named("config.user-admin")
                .defaults(Duration.ofSeconds(2), Duration.ofSeconds(5))
                .build(null);
    }

    /** Every WorkItem (workflow's report source): taskRef, assignee, status, queueKey, … */
    public List<Map<String, Object>> tasks() {
        return get(workflowUrl + "/api/report-sources/tasks");
    }

    /** Every counterparty with its {@code rmId}. */
    public List<Map<String, Object>> counterparties() {
        return get(counterpartyUrl + "/api/counterparties");
    }

    /** Every pending ownership transfer (from, to, requester, mode). */
    public List<Map<String, Object>> pendingTransfers() {
        return get(counterpartyUrl + "/api/initiation/ownership/pending");
    }

    public String workflowSource() {
        return "workflow-service GET /api/report-sources/tasks";
    }

    public String counterpartySource() {
        return "counterparty-service GET /api/counterparties";
    }

    public String transfersSource() {
        return "counterparty-service GET /api/initiation/ownership/pending";
    }

    private List<Map<String, Object>> get(String url) {
        List<Map<String, Object>> body = http.get().uri(url).header("X-Actor", PRINCIPAL).retrieve().body(ROWS);
        if (body == null) throw new IllegalStateException("the owner answered no body");
        return body;
    }

    private static String trim(String url) {
        return url == null ? "" : url.replaceAll("/+$", "");
    }
}
