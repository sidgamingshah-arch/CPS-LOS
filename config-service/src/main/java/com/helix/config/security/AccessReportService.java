package com.helix.config.security;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.http.HelixRestClients;
import com.helix.common.rbac.ProtectedAction;
import com.helix.config.entity.AppUser;
import com.helix.config.entity.LoginLockout;
import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.AppUserRepository;
import com.helix.config.repo.LoginEventRepository;
import com.helix.config.repo.LoginLockoutRepository;
import com.helix.config.service.GovernanceControlAuthority;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.TreeSet;

/**
 * The user access and activity report (Theme R): who holds which roles (the ACTIVE {@code ACTOR_ROLE} records, the
 * one directory every service enforces), which of them can sign in (the built-in sign-ins), their last sign-in and
 * failures, their lock, and their acts — the audit events each one stamped in EACH service, read from every
 * service's {@code GET /api/audit/actors} (counts only).
 *
 * <p>A service that cannot be read is listed {@code NOT_STATED} with its reason and contributes nothing; a person's
 * acts are then "at least" the sum over the services that answered, never a zero standing in for the gap. Not
 * {@code @Transactional}: the fan-out happens outside any transaction (one-connection SQLite pool). It writes
 * nothing. Reading it needs {@code access-report-read}.</p>
 */
@Service
public class AccessReportService {

    private static final Logger log = LoggerFactory.getLogger(AccessReportService.class);

    private final AppUserRepository users;
    private final MasterDataService masters;
    private final LoginEventRepository events;
    private final LoginLockoutRepository lockouts;
    private final GovernanceControlAuthority directory;
    private final AccessAdminAuthority authority;
    private final AuditService audit;
    private final Map<String, String> serviceUrls = new LinkedHashMap<>();
    private final RestClient http;

    public AccessReportService(AppUserRepository users, MasterDataService masters, LoginEventRepository events,
                               LoginLockoutRepository lockouts, GovernanceControlAuthority directory,
                               AccessAdminAuthority authority, AuditService audit,
                               @Value("${COUNTERPARTY_SERVICE_URL:http://localhost:8082}") String counterparty,
                               @Value("${ORIGINATION_SERVICE_URL:http://localhost:8083}") String origination,
                               @Value("${RISK_SERVICE_URL:http://localhost:8084}") String risk,
                               @Value("${DECISION_SERVICE_URL:http://localhost:8085}") String decision,
                               @Value("${PORTFOLIO_SERVICE_URL:http://localhost:8086}") String portfolio,
                               @Value("${COPILOT_SERVICE_URL:http://localhost:8087}") String copilot,
                               @Value("${LIMIT_SERVICE_URL:http://localhost:8088}") String limits,
                               @Value("${WORKFLOW_SERVICE_URL:http://localhost:8089}") String workflow) {
        this.users = users;
        this.masters = masters;
        this.events = events;
        this.lockouts = lockouts;
        this.directory = directory;
        this.authority = authority;
        this.audit = audit;
        serviceUrls.put("counterparty-service", counterparty);
        serviceUrls.put("origination-service", origination);
        serviceUrls.put("risk-service", risk);
        serviceUrls.put("decision-service", decision);
        serviceUrls.put("portfolio-service", portfolio);
        serviceUrls.put("copilot-service", copilot);
        serviceUrls.put("limit-service", limits);
        serviceUrls.put("workflow-service", workflow);
        // ENG-03: one bounded client; each service's absolute URL is given per call.
        this.http = HelixRestClients.named("config.access-report")
                .defaults(Duration.ofSeconds(2), Duration.ofSeconds(5))
                .build(null);
    }

    public Map<String, Object> report(String actor, Integer sinceDays) {
        authority.require(actor, ProtectedAction.ACCESS_REPORT_READ, "read the user access and activity report");
        int days = sinceDays == null ? 30 : Math.max(1, Math.min(sinceDays, 366));
        Instant now = Instant.now();
        Instant since = now.minus(Duration.ofDays(days));

        // Activity per service (outside any transaction).
        List<Map<String, Object>> sources = new ArrayList<>();
        Map<String, Map<String, Long>> actsByPersonService = new TreeMap<>();
        Map<String, String> lastActBy = new TreeMap<>();
        Map<String, Object> own = audit.actsByActor(since);
        collect("config-service", own, actsByPersonService, lastActBy);
        sources.add(source("config-service", "READ", "in-process", null));
        for (Map.Entry<String, String> svc : serviceUrls.entrySet()) {
            String url = svc.getValue().replaceAll("/+$", "") + "/api/audit/actors?since=" + since;
            try {
                Map<String, Object> body = http.get().uri(url).retrieve()
                        .body(new ParameterizedTypeReference<Map<String, Object>>() { });
                collect(svc.getKey(), body, actsByPersonService, lastActBy);
                sources.add(source(svc.getKey(), "READ", "/api/audit/actors", null));
            } catch (Exception e) {
                log.warn("access report: {} audit actors unreadable at {}: {}", svc.getKey(), url, e.toString());
                sources.add(source(svc.getKey(), "NOT_STATED", "/api/audit/actors",
                        "could not be read (" + e.getClass().getSimpleName() + "); its acts are not counted"));
            }
        }
        boolean complete = sources.stream().allMatch(s -> "READ".equals(s.get("state")));

        Map<String, Instant> lastLogin = new TreeMap<>();
        for (Object[] r : events.lastSuccessByActor()) lastLogin.put(String.valueOf(r[0]), (Instant) r[1]);
        Map<String, Long> failures = new TreeMap<>();
        for (Object[] r : events.failuresByActorSince(since)) failures.put(String.valueOf(r[0]), ((Number) r[1]).longValue());
        Map<String, AppUser> loginByActor = new TreeMap<>();
        for (AppUser u : users.findAll()) loginByActor.put(u.getActorKey(), u);

        // Every principal: the ACTOR_ROLE records, every sign-in, and every actor that acted.
        TreeSet<String> principals = new TreeSet<>();
        Map<String, MasterRecord> roleRecords = new TreeMap<>();
        for (MasterRecord r : masters.listActive("ACTOR_ROLE")) {
            principals.add(r.getRecordKey());
            roleRecords.put(r.getRecordKey(), r);
        }
        principals.addAll(loginByActor.keySet());
        principals.addAll(actsByPersonService.keySet());
        // Registered API clients are principals too (a service kind that can never sign in), even with no act yet.
        java.util.Set<String> clients = new TreeSet<>();
        for (MasterRecord r : masters.listActive("API_CLIENT")) {
            clients.add(com.helix.common.actor.PrincipalKind.API_CLIENT_PREFIX + r.getRecordKey());
        }
        principals.addAll(clients);

        List<Map<String, Object>> rows = new ArrayList<>();
        int locked = 0;
        for (String p : principals) {
            Map<String, Object> m = new LinkedHashMap<>();
            MasterRecord rr = roleRecords.get(p);
            AppUser u = loginByActor.get(p);
            m.put("actor", p);
            m.put("displayName", rr != null && rr.getPayload() != null && rr.getPayload().get("displayName") != null
                    ? rr.getPayload().get("displayName") : u == null ? null : u.getDisplayName());
            m.put("roles", new ArrayList<>(directory.rolesFor(p)));
            m.put("principalKind", kindOf(p));
            m.put("inDirectory", rr != null);
            m.put("apiClient", clients.contains(p) || com.helix.common.actor.PrincipalKind.isApiClient(p));
            m.put("roleRecordVersion", rr == null ? null : rr.getVersion());
            m.put("canSignIn", u != null && u.isActive());
            m.put("username", u == null ? null : u.getUsername());
            Instant ll = lastLogin.get(p);
            m.put("lastLoginAt", ll == null ? null : ll.toString());
            m.put("failedSignInsInWindow", failures.getOrDefault(p, 0L));
            LoginLockout lk = u == null ? null : lockouts.findByUsername(u.getUsername()).orElse(null);
            boolean isLocked = lk != null && lk.lockedAt(now);
            if (isLocked) locked++;
            m.put("locked", isLocked);
            Map<String, Long> byService = actsByPersonService.getOrDefault(p, Map.of());
            long total = byService.values().stream().mapToLong(Long::longValue).sum();
            m.put("acts", total);
            m.put("actsComplete", complete);
            m.put("actsByService", byService);
            m.put("lastActAt", lastActBy.get(p));
            rows.add(m);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("asOf", now.toString());
        out.put("since", since.toString());
        out.put("windowDays", days);
        out.put("principals", rows.size());
        out.put("lockedAccounts", locked);
        out.put("activityComplete", complete);
        out.put("sources", sources);
        out.put("rows", rows);
        return out;
    }

    private String kindOf(String actor) {
        PrincipalKind byName = PrincipalKind.byName(actor);
        if (byName != null) return byName.name();
        PrincipalKind declared = directory.declaredKind(actor);
        if (declared != null) return declared.name();
        return directory.rolesFor(actor).contains(PrincipalKind.AI_AGENT_ROLE) ? PrincipalKind.AI_AGENT.name()
                : PrincipalKind.HUMAN.name();
    }

    @SuppressWarnings("unchecked")
    private static void collect(String service, Map<String, Object> body, Map<String, Map<String, Long>> acts,
                                Map<String, String> lastActBy) {
        if (body == null || !(body.get("actors") instanceof List<?> list)) {
            throw new IllegalStateException(service + " answered without an 'actors' list");
        }
        for (Object o : list) {
            if (!(o instanceof Map<?, ?> r)) continue;
            String actor = String.valueOf(r.get("actor"));
            long n = r.get("acts") instanceof Number num ? num.longValue() : 0;
            acts.computeIfAbsent(actor, k -> new TreeMap<>()).merge(service, n, Long::sum);
            Object last = r.get("lastActAt");
            if (last != null) {
                String l = String.valueOf(last);
                lastActBy.merge(actor, l, (a, b) -> later(a, b));
            }
        }
    }

    private static String later(String a, String b) {
        try {
            return Instant.parse(a).isBefore(Instant.parse(b)) ? b : a;
        } catch (RuntimeException e) {
            return a.compareTo(b) >= 0 ? a : b;
        }
    }

    private static Map<String, Object> source(String service, String state, String read, String reason) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("service", service);
        m.put("state", state);
        m.put("read", read);
        if (reason != null) m.put("reason", reason);
        return m;
    }
}
