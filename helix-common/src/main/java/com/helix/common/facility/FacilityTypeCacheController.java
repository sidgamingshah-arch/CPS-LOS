package com.helix.common.facility;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Per-service hook to drop the {@link FacilityTypeResolver} snapshot so an approved
 * {@code FACILITY_TYPE_REGISTRY} vocabulary edit (a bank adding its own product name or alias
 * through maker-checker) takes effect immediately instead of waiting out the cache TTL. Present
 * automatically on every service that wires the resolver (same
 * {@code helix.config-service.base-url} condition).
 *
 * <p>Invalidation is deliberately cheap and idempotent — admin tooling and the facility-type e2e
 * may call it after every vocabulary change.</p>
 */
@RestController
@ConditionalOnProperty(name = "helix.config-service.base-url")
public class FacilityTypeCacheController {

    private final FacilityTypeResolver resolver;
    private final String serviceName;
    private final com.helix.common.cache.ClusterCacheInvalidation bus;

    public FacilityTypeCacheController(FacilityTypeResolver resolver,
                                       @Value("${spring.application.name:unknown}") String serviceName,
                                       com.helix.common.cache.ClusterCacheInvalidation bus) {
        this.resolver = resolver;
        this.serviceName = serviceName;
        this.bus = bus;
        // invalidate() already EXPIRES (the last-known vocabulary is kept), so a notice and a resync do the same.
        bus.register("facility-types", resolver::invalidate, resolver::invalidate);
    }

    @PostMapping("/api/facility-types/cache/invalidate")
    public Map<String, Object> invalidate() {
        resolver.invalidate();
        bus.publish("facility-types");
        // The status is read AFTER the invalidate, so the response describes the vocabulary the
        // next lookup will actually use — which is the whole point of calling this.
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("invalidated", true);
        out.put("service", serviceName);
        out.putAll(resolver.vocabularyStatus());
        return out;
    }

    /**
     * What this service's resolver holds right now, without disturbing it. Read-only: no audit
     * event, no figure, and no write — it answers "is this consumer really applying the published
     * vocabulary?", which the rule alone cannot (an unreachable config still reports the default
     * rule while resolving literal-only).
     */
    @GetMapping("/api/facility-types/cache")
    public Map<String, Object> status() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", serviceName);
        out.putAll(resolver.vocabularyStatus());
        return out;
    }
}
