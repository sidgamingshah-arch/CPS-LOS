package com.helix.gateway;

import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Theme L — the gateway's request limits ({@code helix.gateway.limits.*}). The shipped values are generous on purpose
 * (every existing suite and screen runs under them unchanged); a deployment tightens them, and a suite tightens them on
 * its own PRIVATE gateway ({@code HELIX_GATEWAY_LIMITS_RATE_CAPACITY}, {@code ..._RATE_REFILL_PER_SECOND},
 * {@code ..._SIZE_MAX_BYTES}, or per route through {@code SPRING_APPLICATION_JSON}).
 *
 * <p>The rate state is IN-PROCESS: each gateway instance keeps its own buckets, so behind a load balancer of N
 * instances a principal may reach up to N × the configured rate (docs/API-PLATFORM.md). No Redis or other shared store
 * is used.</p>
 */
@Component
@ConfigurationProperties(prefix = "helix.gateway.limits")
public class GatewayLimitsProperties {

    private final Rate rate = new Rate();
    private final Size size = new Size();

    public Rate getRate() { return rate; }
    public Size getSize() { return size; }

    /** A token bucket per principal and route: {@code capacity} requests at once, refilled at {@code refillPerSecond}. */
    public static class Rate {
        private boolean enabled = true;
        private long capacity = 5000;
        private double refillPerSecond = 1000;
        /** Per-route override, keyed by the route id ({@code config-service}, {@code decision-service}, …). */
        private Map<String, Bucket> routes = new LinkedHashMap<>();
        /**
         * Theme R: per API-client rate tier (the {@code rateTier} of its API_CLIENT record, carried in its token),
         * keyed RESTRICTED / STANDARD / ELEVATED. A tier's bucket replaces the route's for that client's requests; a
         * tier with no entry here uses the route's.
         */
        private Map<String, Bucket> tiers = new LinkedHashMap<>();

        public boolean isEnabled() { return enabled; }
        public void setEnabled(boolean enabled) { this.enabled = enabled; }
        public long getCapacity() { return capacity; }
        public void setCapacity(long capacity) { this.capacity = capacity; }
        public double getRefillPerSecond() { return refillPerSecond; }
        public void setRefillPerSecond(double refillPerSecond) { this.refillPerSecond = refillPerSecond; }
        public Map<String, Bucket> getRoutes() { return routes; }
        public void setRoutes(Map<String, Bucket> routes) { this.routes = routes; }
        public Map<String, Bucket> getTiers() { return tiers; }
        public void setTiers(Map<String, Bucket> tiers) { this.tiers = tiers; }

        /** A tier's bucket, each unset value falling back to the route's. */
        Bucket forTier(String tier, String routeId) {
            Bucket route = forRoute(routeId);
            Bucket t = tiers.get(tier);
            Bucket out = new Bucket();
            out.setCapacity(t != null && t.getCapacity() != null ? t.getCapacity() : route.getCapacity());
            out.setRefillPerSecond(t != null && t.getRefillPerSecond() != null ? t.getRefillPerSecond() : route.getRefillPerSecond());
            return out;
        }

        Bucket forRoute(String routeId) {
            Bucket b = routeId == null ? null : routes.get(routeId);
            Bucket out = new Bucket();
            out.setCapacity(b != null && b.getCapacity() != null ? b.getCapacity() : capacity);
            out.setRefillPerSecond(b != null && b.getRefillPerSecond() != null ? b.getRefillPerSecond() : refillPerSecond);
            return out;
        }
    }

    public static class Bucket {
        private Long capacity;
        private Double refillPerSecond;

        public Long getCapacity() { return capacity; }
        public void setCapacity(Long capacity) { this.capacity = capacity; }
        public Double getRefillPerSecond() { return refillPerSecond; }
        public void setRefillPerSecond(Double refillPerSecond) { this.refillPerSecond = refillPerSecond; }
    }

    /** The largest request body the gateway forwards; above it the request is refused 413 before it reaches a service. */
    public static class Size {
        private boolean enabled = true;
        /** 50 MiB: above every service's own multipart ceiling (30 MB), so the shipped value refuses nothing they accept. */
        private long maxBytes = 50L * 1024 * 1024;
        /** Per-route override of {@code maxBytes}, keyed by the route id. */
        private Map<String, Long> routes = new LinkedHashMap<>();

        public boolean isEnabled() { return enabled; }
        public void setEnabled(boolean enabled) { this.enabled = enabled; }
        public long getMaxBytes() { return maxBytes; }
        public void setMaxBytes(long maxBytes) { this.maxBytes = maxBytes; }
        public Map<String, Long> getRoutes() { return routes; }
        public void setRoutes(Map<String, Long> routes) { this.routes = routes; }

        long forRoute(String routeId) {
            Long v = routeId == null ? null : routes.get(routeId);
            return v != null ? v : maxBytes;
        }
    }
}
