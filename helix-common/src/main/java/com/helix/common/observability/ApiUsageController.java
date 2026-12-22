package com.helix.common.observability;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.InProcessRoles;
import com.helix.common.web.HumanText;
import org.springframework.beans.factory.ObjectProvider;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.core.instrument.Timer;
import io.micrometer.core.instrument.distribution.HistogramSnapshot;
import io.micrometer.core.instrument.distribution.ValueAtPercentile;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.lang.management.ManagementFactory;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.concurrent.TimeUnit;

/**
 * Theme L — this service's API usage, errors and latency, read from its own {@code http.server.requests} timers.
 *
 * <p>{@code GET /api/platform/api-usage}: per endpoint (method + URI template) the request count, client (4xx) and
 * server (5xx) errors, mean latency, and this instance's recent median / 95th percentile / max. An AUTHORISED read: a
 * named reader (X-Actor, 400 otherwise) holding {@code api-usage-read} (403 otherwise) — never the raw actuator, which
 * is not exposed. The counts are THIS INSTANCE's since it started ({@code basis: IN_PROCESS_SINCE_START}); a restart
 * starts them again and a second instance counts its own. Reads only.</p>
 */
@RestController
@RequestMapping("/api/platform/api-usage")
public class ApiUsageController {

    private final MeterRegistry registry;
    private final ObjectProvider<ActorDirectory> directory;
    private final ObjectProvider<InProcessRoles> inProcess;
    private final String service;

    public ApiUsageController(MeterRegistry registry, ObjectProvider<ActorDirectory> directory,
                              ObjectProvider<InProcessRoles> inProcess,
                              @Value("${spring.application.name:service}") String service) {
        this.registry = registry;
        this.directory = directory;
        this.inProcess = inProcess;
        this.service = service;
    }

    @GetMapping
    public Map<String, Object> usage(@RequestHeader(value = "X-Actor", required = false) String actor) {
        if (ActorIdentity.isAbsent(actor)) {
            throw ApiException.badRequest("X-Actor (a named reader) is required to read API usage");
        }
        authorise(actor);
        return snapshot(registry, service);
    }

    /** The ACTOR_ROLE directory where the service has one; config-service's own roles otherwise; else refused. */
    private void authorise(String actor) {
        ActorDirectory dir = directory.getIfAvailable();
        if (dir != null) {
            dir.require(actor, ProtectedAction.API_USAGE_READ);
            return;
        }
        InProcessRoles roles = inProcess.getIfAvailable();
        Set<String> held = roles == null ? Set.of() : roles.rolesFor(actor);
        Set<String> permitted = ProtectedAction.API_USAGE_READ.allowedRoles();
        if (held == null || held.stream().noneMatch(permitted::contains)) {
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' does not hold a role permitted to perform "
                    + ProtectedAction.API_USAGE_READ.key() + " (needs one of " + HumanText.sorted(permitted) + "; has "
                    + HumanText.sorted(held == null ? Set.of() : held) + ") — see the ACTOR_ROLE master");
        }
        // Theme R: the in-process branch (config-service) runs the step-up rule too; a service principal is not asked.
        if (roles != null && com.helix.common.actor.PrincipalKind.byName(actor) == null) {
            com.helix.common.security.StepUpGuard.enforce(roles.stepUpPolicy(), ProtectedAction.API_USAGE_READ);
        }
    }

    /** The usage of one registry, grouped per method + URI template (decision-service reads its own in process). */
    public static Map<String, Object> snapshot(MeterRegistry registry, String service) {
        Map<String, Agg> by = new TreeMap<>();
        for (Timer t : registry.find("http.server.requests").timers()) {
            String uri = tag(t, "uri");
            String method = tag(t, "method");
            String status = tag(t, "status");
            Agg a = by.computeIfAbsent(method + " " + uri, k -> new Agg(method, uri));
            long n = t.count();
            a.count += n;
            if (status.startsWith("4")) a.clientErrors += n;
            if (status.startsWith("5")) a.serverErrors += n;
            a.totalMs += t.totalTime(TimeUnit.MILLISECONDS);
            HistogramSnapshot snap = t.takeSnapshot();
            a.maxMs = Math.max(a.maxMs, snap.max(TimeUnit.MILLISECONDS));
            for (ValueAtPercentile p : snap.percentileValues()) {
                double v = p.value(TimeUnit.MILLISECONDS);
                if (Math.abs(p.percentile() - 0.5) < 1e-9) a.p50Ms = Math.max(a.p50Ms, v);
                if (Math.abs(p.percentile() - 0.95) < 1e-9) a.p95Ms = Math.max(a.p95Ms, v);
            }
            a.statuses.merge(status, n, Long::sum);
        }
        List<Map<String, Object>> rows = new ArrayList<>();
        long total = 0, client = 0, server = 0;
        double totalMs = 0;
        for (Agg a : by.values()) {
            if (a.count == 0) continue;
            rows.add(a.row());
            total += a.count;
            client += a.clientErrors;
            server += a.serverErrors;
            totalMs += a.totalMs;
        }
        rows.sort(Comparator.comparing((Map<String, Object> r) -> ((Number) r.get("requests")).longValue()).reversed());
        Map<String, Object> totals = new LinkedHashMap<>();
        totals.put("requests", total);
        totals.put("clientErrors", client);
        totals.put("serverErrors", server);
        totals.put("meanMs", total == 0 ? null : round(totalMs / total));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", service);
        out.put("basis", "IN_PROCESS_SINCE_START");
        out.put("since", Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime()).toString());
        out.put("asOf", Instant.now().toString());
        out.put("latencyWindow", "median, 95th percentile and max are this instance's recent window (about two minutes)");
        out.put("totals", totals);
        out.put("endpoints", rows);
        return out;
    }

    private static String tag(Timer t, String key) {
        String v = t.getId().getTag(key);
        return v == null ? "UNKNOWN" : v;
    }

    private static Double round(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    private static final class Agg {
        final String method;
        final String uri;
        long count;
        long clientErrors;
        long serverErrors;
        double totalMs;
        double maxMs;
        double p50Ms;
        double p95Ms;
        final Map<String, Long> statuses = new TreeMap<>();

        Agg(String method, String uri) {
            this.method = method;
            this.uri = uri;
        }

        Map<String, Object> row() {
            Map<String, Object> r = new LinkedHashMap<>();
            r.put("method", method);
            r.put("uri", uri);
            r.put("requests", count);
            r.put("clientErrors", clientErrors);
            r.put("serverErrors", serverErrors);
            r.put("meanMs", round(totalMs / count));
            r.put("p50Ms", round(p50Ms));
            r.put("p95Ms", round(p95Ms));
            r.put("maxMs", round(maxMs));
            r.put("statuses", statuses);
            return r;
        }
    }
}
