package com.helix.common.governance;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Per-service hook to drop the {@link AiGovernanceClient} snapshot so an approved
 * AI_GOVERNANCE toggle takes effect immediately instead of waiting out the cache
 * TTL. Present automatically on every service that wires the client (same
 * {@code helix.config-service.base-url} condition); read-only services without the
 * client don't expose it.
 *
 * <p>Invalidation is deliberately cheap and idempotent — admin tooling (and the
 * governance e2e) may call it after every toggle approval.</p>
 */
@RestController
@ConditionalOnProperty(name = "helix.config-service.base-url")
public class AiGovernanceCacheController {

    private final AiGovernanceClient client;
    private final String serviceName;
    private final com.helix.common.cache.ClusterCacheInvalidation bus;

    public AiGovernanceCacheController(AiGovernanceClient client,
                                       @Value("${spring.application.name:unknown}") String serviceName,
                                       com.helix.common.cache.ClusterCacheInvalidation bus) {
        this.client = client;
        this.serviceName = serviceName;
        this.bus = bus;
        // A notice drops the snapshot (as this endpoint does); a resync after a (re)LISTEN only expires it, so a
        // refresh that fails still serves it and a disabled capability stays disabled through the outage.
        bus.register("ai-governance", client::invalidate, client::expire);
    }

    @PostMapping("/api/governance/ai/cache/invalidate")
    public Map<String, Object> invalidate() {
        client.invalidate();
        bus.publish("ai-governance");
        return Map.of("invalidated", true, "service", serviceName);
    }
}
