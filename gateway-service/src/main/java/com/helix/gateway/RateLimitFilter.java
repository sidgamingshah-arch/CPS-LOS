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
 * <p>Per INSTANCE: N gateways behind a load balancer each keep their own buckets (docs/API-PLATFORM.md). Idle, full
 * buckets are dropped so the table stays bounded.</p>
 */
@Component
public class RateLimitFilter implements GlobalFilter, Ordered {

    static final int ORDER = -80;
    private static final int SWEEP_ABOVE = 10_000;
    private static final long IDLE_NANOS = 10L * 60 * 1_000_000_000L;

    private final GatewayLimitsProperties props;
    private final ObjectProvider<MeterRegistry> registry;
    private final Map<String, TokenBucket> buckets = new ConcurrentHashMap<>();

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
        GatewayLimitsProperties.Bucket cfg = rate.forRoute(route);
        long capacity = cfg.getCapacity() == null ? 0 : cfg.getCapacity();
        double refill = cfg.getRefillPerSecond() == null ? 0 : cfg.getRefillPerSecond();
        if (capacity <= 0) return chain.filter(exchange);
        String principal = principal(req);
        String key = principal + "|" + (route == null ? "-" : route);
        long now = System.nanoTime();
        if (buckets.size() > SWEEP_ABOVE) sweep(now);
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
        InetSocketAddress remote = req.getRemoteAddress();
        String addr = remote == null ? "unknown"
                : remote.getAddress() != null ? remote.getAddress().getHostAddress() : remote.getHostString();
        return "addr:" + addr;
    }

    private void sweep(long now) {
        buckets.entrySet().removeIf(e -> e.getValue().idleSince(now) > IDLE_NANOS);
    }

    @Override
    public int getOrder() {
        return ORDER;
    }

    /** A token bucket. {@link #take} answers 0 when a token was taken, else the whole seconds until one is due. */
    static final class TokenBucket {
        private double tokens;
        private long last;

        TokenBucket(long capacity, long now) {
            this.tokens = capacity;
            this.last = now;
        }

        synchronized long take(long capacity, double refillPerSecond, long now) {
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

        synchronized long idleSince(long now) {
            return now - last;
        }
    }
}
