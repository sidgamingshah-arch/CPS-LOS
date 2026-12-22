package com.helix.decision.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.autodecision.AutoDecisionPolicyValidator;
import com.helix.common.db.ClusterLock;
import com.helix.common.http.HelixRestClients;
import com.helix.common.notify.LifecycleNoticeService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * BDB H.5 — the automated-decision kill switch (owner decision 5), over config-service's {@code AUTO_DECISION_CONTROL}
 * master: the ONE source of truth for whether an automated lane is suspended (it absorbed AUTO_DECISION_SUSPENSION).
 *
 * <ul>
 *   <li><b>Read at every route</b> ({@link #suspension}), inside the credit-route lock, by
 *       {@link AutoDecisionService}. Unreadable = SUSPENDED (fail closed): the deal REFERs to people.</li>
 *   <li><b>Suspend</b> — ONE person holding CRO or CREDIT_HEAD ({@link ProtectedAction#AUTO_DECISION_SUSPEND}), a
 *       HUMAN principal (any other kind 403). Taken UNDER the credit-route lock: when the call returns no route that
 *       read the old state is still running, and the very next route reads the suspension and REFERs.</li>
 *   <li><b>Resume</b> — maker-checker: a person requests it with a reason, a DIFFERENT person approves
 *       ({@link ProtectedAction#AUTO_DECISION_RESUME}, both HUMAN; requester = approver is 403).</li>
 * </ul>
 * <p>Every act is audited here naming the person (and again in config-service on the master), and notified through the
 * lifecycle notice service. Nothing here decides a deal or moves a figure.</p>
 */
@Service
public class AutoDecisionControlService {

    private static final Logger log = LoggerFactory.getLogger(AutoDecisionControlService.class);

    /** The credit-route lock {@link DecisionService} holds for every route and decide (the same name). */
    static final String ROUTE_LOCK = DecisionService.ROUTE_LOCK;
    static final String SUBJECT = "AutoDecisionControl";
    static final String PRINCIPAL = "system.decision-service";

    private final RestClient config;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final ClusterLock clusterLock;
    private final ObjectProvider<LifecycleNoticeService> notices;

    /** Test-only fault arm (helix.auto-decision.control.test-fault-enabled): the control read fails as an outage. */
    private volatile boolean simulateUnreadable;

    public AutoDecisionControlService(@Value("${helix.config-service.base-url}") String configUrl,
                                      ActorDirectory directory, AuditService audit, ClusterLock clusterLock,
                                      ObjectProvider<LifecycleNoticeService> notices) {
        this.config = HelixRestClients.named("decision.auto-decision.control")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8))
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1)).build(configUrl);
        this.directory = directory;
        this.audit = audit;
        this.clusterLock = clusterLock;
        this.notices = notices;
    }

    // ================================================================ the routing read

    /**
     * The reason this pack / scheme is suspended, or null when it is not. Read from the ACTIVE AUTO_DECISION_CONTROL
     * records at decision time; an unreadable register is a suspension (fail closed: nothing is decided without knowing).
     */
    @SuppressWarnings("unchecked")
    public String suspension(String packCode, String schemeCode) {
        List<Map<String, Object>> recs;
        try {
            if (simulateUnreadable) throw new IllegalStateException("simulated outage (test-only fault arm)");
            recs = config.get().uri("/api/masters/{t}", AutoDecisionPolicyValidator.CONTROL_TYPE).retrieve().body(List.class);
            if (recs == null) throw new IllegalStateException("config-service answered no AUTO_DECISION_CONTROL list");
        } catch (RuntimeException e) {
            return "the kill switch (AUTO_DECISION_CONTROL) cannot be read (" + UpstreamErrors.reason("config-service", e)
                    + "), so nothing is decided automatically";
        }
        for (Map<String, Object> r : recs) {
            Map<String, Object> p = r.get("payload") instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
            if (!AutoDecisionPolicyValidator.controlCovers(p, packCode, schemeCode)) continue;
            return "kill switch " + r.get("recordKey") + " pulled by " + (p.get("suspendedBy") != null ? p.get("suspendedBy")
                    : r.get("maker")) + ": " + p.get("reason");
        }
        return null;
    }

    // ================================================================ reads

    @SuppressWarnings("unchecked")
    public Map<String, Object> state() {
        Map<String, Object> s;
        try {
            if (simulateUnreadable) throw new IllegalStateException("simulated outage (test-only fault arm)");
            s = config.get().uri("/api/auto-decision-control").retrieve().body(Map.class);
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("config-service", e)
                    + " — the kill switch state cannot be read; while it cannot, every automated decision REFERs");
        }
        Map<String, Object> out = new LinkedHashMap<>(s == null ? Map.of() : s);
        out.put("unreadableMeans", "SUSPENDED: a route that cannot read the kill switch refers the deal to people");
        out.put("suspendRoles", directory.allowedRolesFor(ProtectedAction.AUTO_DECISION_SUSPEND));
        out.put("resumeRoles", directory.allowedRolesFor(ProtectedAction.AUTO_DECISION_RESUME));
        return out;
    }

    // ================================================================ the kill switch

    /** One person suspends ALL / a pack / a scheme, at once, under the credit-route lock. */
    public Map<String, Object> suspend(String actor, String scope, String packCode, String schemeCode, String reason) {
        String who = requirePerson(actor, ProtectedAction.AUTO_DECISION_SUSPEND, "suspend automated decisions");
        if (reason == null || reason.trim().length() < 10) {
            throw ApiException.badRequest("A suspension needs a reason (at least 10 characters)");
        }
        Map<String, Object> probe = new LinkedHashMap<>();
        probe.put("scope", scope == null ? null : scope.trim().toUpperCase(java.util.Locale.ROOT));
        if (packCode != null && !packCode.isBlank()) probe.put("packCode", packCode.trim());
        if (schemeCode != null && !schemeCode.isBlank()) probe.put("schemeCode", schemeCode.trim());
        probe.put("suspended", true);
        probe.put("reason", reason.trim());
        List<String> problems = AutoDecisionPolicyValidator.controlProblems(null, probe);
        if (!problems.isEmpty()) throw ApiException.badRequest("Cannot suspend: " + String.join("; ", problems));

        ClusterLock.Held held;
        try {
            held = clusterLock.acquire(ROUTE_LOCK, Duration.ofSeconds(DecisionService.ROUTE_LOCK_WAIT_SECONDS));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw ApiException.conflict("ROUTING_BUSY: interrupted while waiting for an in-flight credit route; nothing"
                    + " was suspended — pull the switch again");
        }
        if (held == null) {
            throw ApiException.conflict("ROUTING_BUSY: a credit route has held the route lock for over "
                    + DecisionService.ROUTE_LOCK_WAIT_SECONDS + "s; nothing was suspended — pull the switch again");
        }
        Map<String, Object> rec;
        try {
            Map<String, Object> body = new LinkedHashMap<>(probe);
            body.put("onBehalfOf", who);
            rec = write("/api/auto-decision-control/suspend", body, "suspend");
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("recordKey", rec.get("recordKey"));
            d.put("version", rec.get("version"));
            d.put("scope", probe.get("scope"));
            d.put("packCode", probe.get("packCode"));
            d.put("schemeCode", probe.get("schemeCode"));
            d.put("reason", reason.trim());
            d.put("underRouteLock", true);
            d.put("effective", "at once: the next credit route reads it and REFERs");
            audit.human(who, "AUTO_DECISION_KILL_SWITCH_PULLED", SUBJECT, String.valueOf(rec.get("recordKey")),
                    "%s pulled the automated-decision kill switch for %s: %s".formatted(who, rec.get("recordKey"), reason.trim()), d);
        } finally {
            held.close();
        }
        notice("AUTO_DECISION_SUSPENDED", rec, Map.of("suspendedBy", who, "reason", reason.trim(),
                "scopeText", scopeText(rec)), who);
        return rec;
    }

    /** A person requests the resumption of a suspended scope (the maker). */
    public Map<String, Object> requestResume(String actor, String recordKey, String reason) {
        String who = requirePerson(actor, ProtectedAction.AUTO_DECISION_RESUME, "request a resumption");
        if (recordKey == null || recordKey.isBlank()) throw ApiException.badRequest("recordKey (the scope to resume) is required");
        if (reason == null || reason.trim().length() < 10) {
            throw ApiException.badRequest("A resumption needs a reason (at least 10 characters)");
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("recordKey", recordKey.trim());
        body.put("reason", reason.trim());
        body.put("onBehalfOf", who);
        Map<String, Object> rec = write("/api/auto-decision-control/resume-requests", body, "request the resumption");
        audit.human(who, "AUTO_DECISION_RESUME_REQUESTED", SUBJECT, recordKey.trim(),
                "%s requested the resumption of %s — a second person must approve: %s".formatted(who, recordKey.trim(), reason.trim()),
                Map.of("requestId", rec.get("id"), "recordKey", recordKey.trim(), "reason", reason.trim()));
        return rec;
    }

    /** A DIFFERENT person approves / rejects a pending resumption (the checker). */
    public Map<String, Object> decideResume(String actor, Long requestId, boolean approve, String comment) {
        String who = requirePerson(actor, ProtectedAction.AUTO_DECISION_RESUME, approve ? "approve a resumption" : "reject a resumption");
        if (!approve && (comment == null || comment.trim().length() < 10)) {
            throw ApiException.badRequest("A rejection needs a reason (at least 10 characters)");
        }
        // Maker != checker is checked here BEFORE anything is sent, and again by config-service's master engine.
        Map<String, Object> pending = pendingRequest(requestId);
        if (pending != null && ActorIdentity.same(who, String.valueOf(pending.get("maker")))) {
            throw ApiException.forbiddenAutonomy("The person who requested a resumption cannot decide it (" + who
                    + " requested " + pending.get("recordKey") + "); a second CRO or Head of Credit must");
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("onBehalfOf", who);
        body.put("comment", comment == null ? null : comment.trim());
        Map<String, Object> rec = write("/api/auto-decision-control/resume-requests/" + requestId + (approve ? "/approve" : "/reject"),
                body, approve ? "approve the resumption" : "reject the resumption");
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("requestId", requestId);
        d.put("recordKey", rec.get("recordKey"));
        d.put("requestedBy", rec.get("maker"));
        d.put("comment", comment);
        audit.human(who, approve ? "AUTO_DECISION_RESUMED" : "AUTO_DECISION_RESUME_REJECTED", SUBJECT,
                String.valueOf(rec.get("recordKey")), approve
                        ? "%s approved %s's resumption of %s".formatted(who, rec.get("maker"), rec.get("recordKey"))
                        : "%s rejected %s's resumption of %s; it stays suspended".formatted(who, rec.get("maker"), rec.get("recordKey")), d);
        if (approve) {
            notice("AUTO_DECISION_RESUMED", rec, Map.of("approvedBy", who, "requestedBy", String.valueOf(rec.get("maker")),
                    "scopeText", scopeText(rec)), who);
        }
        return rec;
    }

    // ================================================================ test-only fault arm

    void setSimulateUnreadable(boolean on) {
        this.simulateUnreadable = on;
        log.warn("AUTO_DECISION_CONTROL read fault arm {} (test-only)", on ? "ARMED" : "cleared");
    }

    boolean isSimulateUnreadable() {
        return simulateUnreadable;
    }

    // ================================================================ internals

    /** 400 no actor; 403 a non-HUMAN principal (by name or declared kind) or one without the action's role. */
    String requirePerson(String actor, ProtectedAction action, String what) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor (a named person) is required to " + what);
        String who = actor.strip();
        PrincipalKind kind = directory.principalKind(who);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("'" + who + "' is " + (kind == null ? "an unresolved" : "a " + kind)
                    + " principal: only a named person may " + what + " (" + action.key() + ")");
        }
        directory.require(who, action);
        return who;
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> pendingRequest(Long id) {
        try {
            if (simulateUnreadable) throw new IllegalStateException("simulated outage (test-only fault arm)");
            Map<String, Object> s = config.get().uri("/api/auto-decision-control").retrieve().body(Map.class);
            if (s != null && s.get("pendingResumptions") instanceof List<?> l) {
                for (Object o : l) {
                    if (o instanceof Map<?, ?> m && id != null && String.valueOf(id).equals(String.valueOf(m.get("id")))) {
                        return (Map<String, Object>) m;
                    }
                }
            }
            return null;
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("config-service", e)
                    + " — the resumption request cannot be read, so it is not decided");
        }
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> write(String path, Map<String, Object> body, String what) {
        try {
            if (simulateUnreadable) throw new IllegalStateException("simulated outage (test-only fault arm)");
            Map<String, Object> out = config.post().uri(path).header("X-Actor", PRINCIPAL).body(body).retrieve().body(Map.class);
            if (out == null) throw new IllegalStateException("config-service answered no record");
            return out;
        } catch (RestClientResponseException e) {
            int st = e.getStatusCode().value();
            HttpStatus status = st >= 400 && st < 500 ? HttpStatus.valueOf(st) : HttpStatus.BAD_GATEWAY;
            throw new ApiException(status, UpstreamErrors.reason("config-service", e) + " — could not " + what);
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("config-service", e)
                    + " — could not " + what + "; nothing changed");
        }
    }

    private static String scopeText(Map<String, Object> rec) {
        Object scope = rec.get("scope");
        if ("ALL".equals(String.valueOf(scope))) return "every automated decision lane";
        if ("PACK".equals(String.valueOf(scope))) return "policy " + rec.get("packCode");
        return "scheme " + rec.get("schemeCode") + (rec.get("packCode") == null ? "" : " of policy " + rec.get("packCode"));
    }

    private void notice(String event, Map<String, Object> rec, Map<String, Object> extra, String who) {
        LifecycleNoticeService s = notices.getIfAvailable();
        if (s == null) return;
        try {
            Map<String, Object> v = new LinkedHashMap<>(extra);
            v.put("recordKey", String.valueOf(rec.get("recordKey")));
            s.record(new LifecycleNoticeService.Notice(event, SUBJECT, String.valueOf(rec.get("recordKey")),
                    "control:" + rec.get("id"), null, null, List.of(who), v, PRINCIPAL));
        } catch (RuntimeException e) {
            // The act is done and audited; a notice that cannot be recorded never undoes it.
            log.warn("could not record the {} notice for {} ({})", event, rec.get("recordKey"), e.getMessage());
            audit.engine("LIFECYCLE_NOTICE_NOT_BUILT", SUBJECT, String.valueOf(rec.get("recordKey")),
                    event + " notice not recorded: " + e.getMessage(), Map.of("event", event));
        }
    }
}
