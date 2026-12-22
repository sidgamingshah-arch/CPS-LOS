package com.helix.gateway;

import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.cloud.gateway.filter.GlobalFilter;
import org.springframework.core.Ordered;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.net.InetSocketAddress;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Theme L — rate limiting per PRINCIPAL and ROUTE, in-process (no Redis). Each (principal, route) pair has a token
 * bucket of {@code capacity} requests, refilled at {@code refillPerSecond}; an empty bucket is a {@code 429} with a
 * plain reason and a {@code Retry-After}.
 *
 * <p>The principal is the {@code X-Actor} the request carries AFTER the authentication filter — under {@code ENFORCED}
 * that is the token's verified subject (a client header is stripped), under {@code PERMISSIVE} the client's own,
 * client-asserted name — else the caller's address. A CORS preflight ({@code OPTIONS}) is never counted.</p>
 *
 * <p>Per INSTANCE: N gateways behind a load balancer each keep their own buckets (docs/API-PLATFORM.md). The table
 * is bounded: buckets that are idle AND refilled to capacity are swept (at most once per {@code SWEEP_EVERY}, never per
 * request), and once it holds {@code MAX_BUCKETS} a NEW principal is counted on its caller address's bucket instead
 * — so a PERMISSIVE caller inventing a fresh {@code X-Actor} per request neither grows the table without bound nor
 * escapes the limit past that point.</p>
 */
@Component
public class RateLimitFilter implements GlobalFilter, Ordered {

    static final int ORDER = -80;
    private static final int SWEEP_ABOVE = 10_000;
    static final int MAX_BUCKETS = 50_000;
    private static final long IDLE_NANOS = 10L * 60 * 1_000_000_000L;
    private static final long SWEEP_EVERY_NANOS = 10L * 1_000_000_000L;

    private final GatewayLimitsProperties props;
    private final ObjectProvider<MeterRegistry> registry;
    private final Map<String, TokenBucket> buckets = new ConcurrentHashMap<>();
    private final java.util.concurrent.atomic.AtomicLong lastSweep = new java.util.concurrent.atomic.AtomicLong(Long.MIN_VALUE);

    public RateLimitFilter(GatewayLimitsProperties props, ObjectProvider<MeterRegistry> registry) {
        this.props = props;
        this.registry = registry;
    }

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        GatewayLimitsProperties.Rate rate = props.getRate();
        ServerHttpRequest req = exchange.getRequest();
        if (!rate.isEnabled() || HttpMethod.OPTIONS.equals(req.getMethod())) return chain.filter(exchange);
        String route = GatewayRefusal.routeId(exchange);
        // Theme R: an API client's token names a rate tier; a configured tier replaces the route's bucket.
        Object tierAttr = exchange.getAttribute(AuthGlobalFilter.RATE_TIER_ATTR);
        String tier = tierAttr == null ? null : String.valueOf(tierAttr);
        GatewayLimitsProperties.Bucket cfg = tier != null && rate.getTiers().containsKey(tier)
                ? rate.forTier(tier, route) : rate.forRoute(route);
        long capacity = cfg.getCapacity() == null ? 0 : cfg.getCapacity();
        double refill = cfg.getRefillPerSecond() == null ? 0 : cfg.getRefillPerSecond();
        if (capacity <= 0) return chain.filter(exchange);
        String principal = principal(req);
        String routeKey = (route == null ? "-" : route) + (tier == null ? "" : "#" + tier);
        String key = principal + "|" + routeKey;
        long now = System.nanoTime();
        if (buckets.size() > SWEEP_ABOVE) maybeSweep(now);
        if (buckets.size() >= MAX_BUCKETS && !buckets.containsKey(key)) {
            principal = addressPrincipal(req);
            key = principal + "|" + routeKey;
        }
        TokenBucket b = buckets.computeIfAbsent(key, k -> new TokenBucket(capacity, now));
        long retryAfter = b.take(capacity, refill, now);
        if (retryAfter == 0) return chain.filter(exchange);
        String who = principal.startsWith("actor:") ? "principal '" + principal.substring(6) + "'"
                : "caller " + principal.substring(principal.indexOf(':') + 1);
        String msg = "Rate limit reached for " + who + " on route " + (route == null ? "(none)" : route)
                + ": at most " + capacity + " requests at once, refilled at " + refill
                + " per second. Retry after " + retryAfter + " s.";
        return GatewayRefusal.respond(exchange, registry.getIfAvailable(), HttpStatus.TOO_MANY_REQUESTS, "RATE_LIMITED",
                msg, Map.of("Retry-After", String.valueOf(retryAfter)));
    }

    static String principal(ServerHttpRequest req) {
        String actor = req.getHeaders().getFirst("X-Actor");
        if (actor != null && !actor.isBlank()) return "actor:" + actor.trim().toLowerCase(Locale.ROOT);
        return addressPrincipal(req);
    }

    /** The caller's socket address — behind a proxy, the proxy's (no forwarded header is trusted; docs/API-PLATFORM.md). */
    static String addressPrincipal(ServerHttpRequest req) {
        InetSocketAddress remote = req.getRemoteAddress();
        String addr = remote == null ? "unknown"
                : remote.getAddress() != null ? remote.getAddress().getHostAddress() : remote.getHostString();
        return "addr:" + addr;
    }

    private void maybeSweep(long now) {
        long prev = lastSweep.get();
        if (prev != Long.MIN_VALUE && now - prev < SWEEP_EVERY_NANOS) return;
        if (!lastSweep.compareAndSet(prev, now)) return;
        buckets.entrySet().removeIf(e -> e.getValue().evictable(now, IDLE_NANOS));
    }

    @Override
    public int getOrder() {
        return ORDER;
    }

    /** A token bucket. {@link #take} answers 0 when a token was taken, else the whole seconds until one is due. */
    static final class TokenBucket {
        private double tokens;
        private long last;
        private long capacity;
        private double refill;

        TokenBucket(long capacity, long now) {
            this.tokens = capacity;
            this.last = now;
        }

        synchronized long take(long capacity, double refillPerSecond, long now) {
            this.capacity = capacity;
            this.refill = refillPerSecond;
            double elapsed = (now - last) / 1e9;
            last = now;
            tokens = Math.min(capacity, tokens + Math.max(0, elapsed) * Math.max(0, refillPerSecond));
            if (tokens >= 1) {
                tokens -= 1;
                return 0;
            }
            if (refillPerSecond <= 0) return 60;
            return Math.max(1, (long) Math.ceil((1 - tokens) / refillPerSecond));
        }

        /** Idle long enough AND refilled to capacity by now, so dropping it forgives nothing. */
        synchronized boolean evictable(long now, long idleNanos) {
            if (now - last <= idleNanos) return false;
            double refilled = tokens + Math.max(0, (now - last) / 1e9) * Math.max(0, refill);
            return refilled >= capacity;
        }
    }
}
