package com.helix.gateway;

import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.cloud.gateway.filter.GlobalFilter;
import org.springframework.core.Ordered;
import org.springframework.core.io.buffer.DataBuffer;
import org.springframework.core.io.buffer.DataBufferUtils;
import org.springframework.http.HttpStatus;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.http.server.reactive.ServerHttpRequestDecorator;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.util.concurrent.atomic.AtomicLong;

/**
 * Theme L — the request-size limit. A body larger than {@code helix.gateway.limits.size.max-bytes} (or the route's own
 * override) is refused {@code 413} with a plain reason before it reaches a service: on its declared
 * {@code Content-Length} at once, or — for a body sent without one (chunked) — as soon as the bytes read pass the limit.
 *
 * <p>A filter of its own, after the authentication filter (so an unauthenticated caller still gets 401 and the refusal
 * counts against a verified principal); it never reads or changes a credential.</p>
 */
@Component
public class RequestSizeLimitFilter implements GlobalFilter, Ordered {

    static final int ORDER = -90;
    private final GatewayLimitsProperties props;
    private final ObjectProvider<MeterRegistry> registry;

    public RequestSizeLimitFilter(GatewayLimitsProperties props, ObjectProvider<MeterRegistry> registry) {
        this.props = props;
        this.registry = registry;
    }

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        GatewayLimitsProperties.Size size = props.getSize();
        if (!size.isEnabled()) return chain.filter(exchange);
        String route = GatewayRefusal.routeId(exchange);
        long max = size.forRoute(route);
        if (max <= 0) return chain.filter(exchange);
        ServerHttpRequest req = exchange.getRequest();
        long declared = req.getHeaders().getContentLength();
        if (declared > max) {
            return refuse(exchange, route, declared, max);
        }
        if (declared >= 0) return chain.filter(exchange);
        // No Content-Length (a chunked body): count what is read and stop at the limit.
        AtomicLong seen = new AtomicLong();
        java.util.concurrent.atomic.AtomicBoolean exceeded = new java.util.concurrent.atomic.AtomicBoolean();
        ServerHttpRequest counted = new ServerHttpRequestDecorator(req) {
            @Override
            public Flux<DataBuffer> getBody() {
                return super.getBody().map(buf -> {
                    if (seen.addAndGet(buf.readableByteCount()) > max) {
                        exceeded.set(true);
                        DataBufferUtils.release(buf);
                        throw new ResponseStatusException(HttpStatus.PAYLOAD_TOO_LARGE, message(route, -1, max));
                    }
                    return buf;
                });
            }
        };
        return chain.filter(exchange.mutate().request(counted).build())
                // The routing filter may wrap the refusal it hit while streaming the body; the flag says why it failed.
                .onErrorResume(e -> exceeded.get(), e -> refuse(exchange, route, -1, max));
    }

    private Mono<Void> refuse(ServerWebExchange exchange, String route, long declared, long max) {
        return GatewayRefusal.respond(exchange, registry.getIfAvailable(), HttpStatus.PAYLOAD_TOO_LARGE,
                "PAYLOAD_TOO_LARGE", message(route, declared, max), null);
    }

    static String message(String route, long declared, long max) {
        String where = route == null ? "this gateway" : "route " + route;
        return (declared >= 0 ? "Request body of " + declared + " bytes" : "Request body")
                + " is larger than the " + max + "-byte limit on " + where
                + ". Send a smaller body, or ask the platform owner about the limit (helix.gateway.limits.size).";
    }

    @Override
    public int getOrder() {
        return ORDER;
    }
}
