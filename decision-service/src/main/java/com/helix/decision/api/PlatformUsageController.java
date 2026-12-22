package com.helix.decision.api;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.observability.ApiUsageController;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import io.micrometer.core.instrument.MeterRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import com.helix.common.http.HelixRestClients;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme L — the API usage / error / latency view across the platform ({@code GET /api/platform/usage}): each service's
 * own authorised read ({@code /api/platform/api-usage}, helix-common) quoted per service, decision-service's in
 * process. A pure, fail-soft aggregation: a service that cannot be read is {@code NOT_STATED} with the reason, never
 * zero requests. Requests and errors add across services; a mean latency is re-weighted by requests; a percentile or a
 * max is never added or averaged (it stays per endpoint, per service). Reads only.
 *
 * <p>Authorised: a named reader (400) holding {@code api-usage-read} (403), checked here and again by every service it
 * reads. The gateway's own limit refusals (429 / 413) are on the gateway's internal Prometheus scrape
 * ({@code helix_gateway_refusals_total}), not here.</p>
 */
@RestController
@RequestMapping("/api/platform/usage")
public class PlatformUsageController {

    private static final Logger log = LoggerFactory.getLogger(PlatformUsageController.class);

    private final MeterRegistry registry;
    private final ActorDirectory directory;
    private final String self;
    private final Map<String, RestClient> remotes = new LinkedHashMap<>();

    public PlatformUsageController(MeterRegistry registry, ActorDirectory directory,
                                   @Value("${spring.application.name:decision-service}") String self,
                                   @Value("${helix.config-service.base-url:http://localhost:8081}") String config,
                                   @Value("${helix.counterparty-service.base-url:http://localhost:8082}") String counterparty,
                                   @Value("${helix.origination-service.base-url:http://localhost:8083}") String origination,
                                   @Value("${helix.risk-service.base-url:http://localhost:8084}") String risk,
                                   @Value("${helix.portfolio-service.base-url:http://localhost:8086}") String portfolio,
                                   @Value("${helix.copilot-service.base-url:http://localhost:8087}") String copilot,
                                   @Value("${helix.limit-service.base-url:http://localhost:8088}") String limit,
                                   @Value("${helix.workflow-service.base-url:http://localhost:8089}") String workflow) {
        this.registry = registry;
        this.directory = directory;
        this.self = self;
        Map<String, String> urls = new LinkedHashMap<>();
        urls.put("config-service", config);
        urls.put("counterparty-service", counterparty);
        urls.put("origination-service", origination);
        urls.put("risk-service", risk);
        urls.put("portfolio-service", portfolio);
        urls.put("copilot-service", copilot);
        urls.put("limit-service", limit);
        urls.put("workflow-service", workflow);
        // ENG-03: one named, bounded client per service (3 s connect / 10 s read, overridable per client).
        urls.forEach((k, u) -> remotes.put(k, HelixRestClients.named("decision.platform-usage." + k)
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(10))
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1)).build(u)));
    }

    @GetMapping
    public Map<String, Object> usage(@RequestHeader(value = "X-Actor", required = false) String actor,
                                     @RequestHeader(value = "Authorization", required = false) String authorization) {
        if (ActorIdentity.isAbsent(actor)) {
            throw ApiException.badRequest("X-Actor (a named reader) is required to read API usage");
        }
        directory.require(actor, ProtectedAction.API_USAGE_READ);
        // Theme R: each service re-checks a step-up on api-usage-read; the reads run on other threads, so the proof
        // this request carried is read here and forwarded with the reader's X-Actor.
        String stepUpProof = com.helix.common.security.StepUpGuard.currentProof();
        List<Map<String, Object>> services = new ArrayList<>();
        Map<String, Object> mine = new LinkedHashMap<>(ApiUsageController.snapshot(registry, self));
        mine.put("status", "READ");
        services.add(mine);
        // Read every service at once under one overall deadline: a slow or absent service is NOT_STATED, never a hang.
        Map<String, java.util.concurrent.CompletableFuture<Map<String, Object>>> pending = new LinkedHashMap<>();
        try (java.util.concurrent.ExecutorService pool = java.util.concurrent.Executors.newVirtualThreadPerTaskExecutor()) {
            for (Map.Entry<String, RestClient> en : remotes.entrySet()) {
                pending.put(en.getKey(), java.util.concurrent.CompletableFuture.supplyAsync(
                        () -> readOne(en.getKey(), en.getValue(), actor, authorization, stepUpProof), pool));
            }
            long deadline = System.nanoTime() + OVERALL_DEADLINE.toNanos();
            for (Map.Entry<String, java.util.concurrent.CompletableFuture<Map<String, Object>>> en : pending.entrySet()) {
                long left = Math.max(0, deadline - System.nanoTime());
                try {
                    services.add(en.getValue().get(left, java.util.concurrent.TimeUnit.NANOSECONDS));
                } catch (java.util.concurrent.TimeoutException e) {
                    en.getValue().cancel(true);
                    services.add(notStated(en.getKey(), en.getKey() + "'s API usage did not answer within "
                            + OVERALL_DEADLINE.toSeconds() + " s"));
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    services.add(notStated(en.getKey(), "the read was interrupted"));
                } catch (java.util.concurrent.ExecutionException e) {
                    services.add(notStated(en.getKey(), en.getKey() + "'s API usage could not be read: "
                            + UpstreamErrors.reason(e.getCause() == null ? e : e.getCause())));
                }
            }
            pool.shutdownNow();
        }
        long requests = 0, client = 0, server = 0;
        double weighted = 0;
        int read = 0;
        List<Map<String, Object>> hot = new ArrayList<>();
        for (Map<String, Object> s : services) {
            if (!"READ".equals(s.get("status"))) continue;
            read++;
            if (s.get("totals") instanceof Map<?, ?> t) {
                long n = num(t.get("requests"));
                requests += n;
                client += num(t.get("clientErrors"));
                server += num(t.get("serverErrors"));
                if (t.get("meanMs") instanceof Number m) weighted += m.doubleValue() * n;
            }
            if (s.get("endpoints") instanceof List<?> eps) {
                for (Object o : eps) {
                    if (o instanceof Map<?, ?> e && (num(e.get("clientErrors")) + num(e.get("serverErrors"))) > 0) {
                        Map<String, Object> h = new LinkedHashMap<>();
                        h.put("service", s.get("service"));
                        h.put("method", e.get("method"));
                        h.put("uri", e.get("uri"));
                        h.put("requests", num(e.get("requests")));
                        h.put("clientErrors", num(e.get("clientErrors")));
                        h.put("serverErrors", num(e.get("serverErrors")));
                        hot.add(h);
                    }
                }
            }
        }
        hot.sort(Comparator.comparingLong((Map<String, Object> h) -> num(h.get("serverErrors")))
                .thenComparingLong(h -> num(h.get("clientErrors"))).reversed());
        Map<String, Object> totals = new LinkedHashMap<>();
        totals.put("servicesRead", read);
        totals.put("servicesNotStated", services.size() - read);
        totals.put("requests", requests);
        totals.put("clientErrors", client);
        totals.put("serverErrors", server);
        totals.put("meanMs", requests == 0 ? null : Math.round(weighted / requests * 100.0) / 100.0);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("asOf", Instant.now().toString());
        out.put("basis", "each service's own http.server.requests since it started (IN_PROCESS_SINCE_START);"
                + " requests and errors add across the services read, a mean is re-weighted by requests, a percentile"
                + " or max is never added");
        out.put("complete", read == services.size());
        out.put("totals", totals);
        out.put("errorEndpoints", hot.size() > 50 ? hot.subList(0, 50) : hot);
        out.put("services", services);
        return out;
    }

    private static long num(Object o) {
        return o instanceof Number n ? n.longValue() : 0L;
    }

    private static final Duration OVERALL_DEADLINE = Duration.ofSeconds(12);

    private Map<String, Object> readOne(String name, RestClient client, String actor, String authorization,
                                        String stepUpProof) {
        try {
            Map<String, Object> r = client.get().uri("/api/platform/api-usage")
                    .headers(h -> {
                        h.set("X-Actor", actor);
                        if (authorization != null && !authorization.isBlank()) h.set("Authorization", authorization);
                        com.helix.common.security.StepUpGuard.propagate(h, stepUpProof);
                    })
                    .retrieve().body(new ParameterizedTypeReference<Map<String, Object>>() { });
            Map<String, Object> row = new LinkedHashMap<>(r == null ? Map.of() : r);
            row.putIfAbsent("service", name);
            row.put("status", "READ");
            return row;
        } catch (Exception e) {
            log.warn("API usage: {} unreadable: {}", name, e.toString());
            return notStated(name, name + "'s API usage could not be read: " + UpstreamErrors.reason(e));
        }
    }

    private static Map<String, Object> notStated(String name, String reason) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("service", name);
        row.put("status", "NOT_STATED");
        row.put("reason", reason);
        return row;
    }
}
