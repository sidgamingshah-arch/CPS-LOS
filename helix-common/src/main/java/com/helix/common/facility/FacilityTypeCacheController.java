package com.helix.common.facility;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;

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

    public FacilityTypeCacheController(FacilityTypeResolver resolver,
                                       @Value("${spring.application.name:unknown}") String serviceName) {
        this.resolver = resolver;
        this.serviceName = serviceName;
    }

    @PostMapping("/api/facility-types/cache/invalidate")
    public Map<String, Object> invalidate() {
        resolver.invalidate();
        return Map.of("invalidated", true, "service", serviceName,
                "resolutionRule", resolver.resolutionRule());
    }
}
