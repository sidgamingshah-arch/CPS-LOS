package com.helix.gateway;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.micrometer.core.instrument.MeterRegistry;
import org.springframework.cloud.gateway.route.Route;
import org.springframework.cloud.gateway.support.ServerWebExchangeUtils;
import org.springframework.core.io.buffer.DataBuffer;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.Map;

/** Theme L — a limit refusal in the same plain shape as the gateway's other refusals, counted on the gateway's registry. */
final class GatewayRefusal {

    private static final ObjectMapper JSON = new ObjectMapper();

    private GatewayRefusal() {}

    static String routeId(ServerWebExchange exchange) {
        Route r = exchange.getAttribute(ServerWebExchangeUtils.GATEWAY_ROUTE_ATTR);
        return r == null ? null : r.getId();
    }

    static Mono<Void> respond(ServerWebExchange exchange, MeterRegistry registry, HttpStatus status, String code,
                              String message, Map<String, String> headers) {
        String route = routeId(exchange);
        if (registry != null) {
            registry.counter("helix.gateway.refusals", "reason", code, "route", route == null ? "none" : route).increment();
        }
        if (exchange.getResponse().isCommitted()) return Mono.empty();
        exchange.getResponse().setStatusCode(status);
        exchange.getResponse().getHeaders().setContentType(MediaType.APPLICATION_JSON);
        if (headers != null) headers.forEach((k, v) -> exchange.getResponse().getHeaders().set(k, v));
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("status", status.value());
        body.put("error", status.getReasonPhrase());
        body.put("code", code);
        body.put("message", message);
        byte[] bytes;
        try {
            bytes = JSON.writeValueAsBytes(body);
        } catch (JsonProcessingException e) {
            bytes = ("{\"status\":" + status.value() + "}").getBytes(StandardCharsets.UTF_8);
        }
        DataBuffer buf = exchange.getResponse().bufferFactory().wrap(bytes);
        return exchange.getResponse().writeWith(Mono.just(buf));
    }
}
