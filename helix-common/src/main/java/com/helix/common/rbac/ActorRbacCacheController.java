package com.helix.common.rbac;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Per-service hook to drop the {@link ActorDirectory} snapshot so an approved
 * ACTOR_ROLE change takes effect immediately instead of waiting out the cache TTL.
 * Mirrors the AI-governance cache endpoint.
 */
@RestController
@ConditionalOnProperty(name = "helix.config-service.base-url")
public class ActorRbacCacheController {

    private final ActorDirectory directory;
    private final String serviceName;
    private final com.helix.common.cache.ClusterCacheInvalidation bus;

    public ActorRbacCacheController(ActorDirectory directory,
                                    @Value("${spring.application.name:unknown}") String serviceName,
                                    com.helix.common.cache.ClusterCacheInvalidation bus) {
        this.directory = directory;
        this.serviceName = serviceName;
        this.bus = bus;
        // A received notice runs the LOCAL invalidate only, never this endpoint (it is not re-published). A resync
        // after a (re)LISTEN only EXPIRES the directory, whatever helix.rbac.invalidate-keeps-stale says: a refresh
        // that fails keeps serving it, so a reconnect never hands every actor to the posture alone.
        bus.register("rbac", directory::invalidate, directory::expire);
    }

    @PostMapping("/api/governance/rbac/cache/invalidate")
    public Map<String, Object> invalidate() {
        directory.invalidate();
        bus.publish("rbac");
        return Map.of("invalidated", true, "service", serviceName);
    }

    /** The effective governance posture on this service (fail-open vs fail-closed) — G7. */
    @GetMapping("/api/governance/rbac/posture")
    public Map<String, Object> posture() {
        return directory.postureStatus();
    }

    /**
     * The effective action → allowed-roles catalogue on this service: each {@link ProtectedAction}
     * with the roles permitted to perform it and whether that came from the admin-editable
     * {@code ACTION_ROLE} master or the compile-time enum fallback. This is the read side of
     * "RBAC configuration at admin level".
     */
    @GetMapping("/api/governance/rbac/actions")
    public Map<String, Object> actions() {
        return directory.catalogue();
    }

    /**
     * The principal KIND of an actor on this service (P0-3c): HUMAN / SERVICE / AI_AGENT, the roles it holds,
     * and which rule decided the kind. Read-only. Under a fail-closed outage this is the posture's 403, under
     * fail-open the kind is {@code null} (unknown).
     */
    @GetMapping("/api/governance/rbac/principal")
    public Map<String, Object> principal(@org.springframework.web.bind.annotation.RequestParam("actor") String actor) {
        com.helix.common.actor.PrincipalKind kind = directory.principalKind(actor);
        boolean byName = com.helix.common.actor.PrincipalKind.byName(actor) != null;
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("actor", actor);
        out.put("principalKind", kind == null ? null : kind.name());
        out.put("human", kind != null && kind.isHuman());
        out.put("roles", byName ? java.util.List.of() : directory.rolesFor(actor));
        out.put("rule", byName ? "NAME (system / engine / system.* / engine.*)" : "ACTOR_ROLE directory");
        out.put("service", serviceName);
        return out;
    }
}
