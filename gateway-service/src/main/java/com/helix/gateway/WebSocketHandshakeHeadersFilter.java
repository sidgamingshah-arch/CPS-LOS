package com.helix.gateway;

import org.springframework.cloud.gateway.filter.headers.HttpHeadersFilter;
import org.springframework.http.HttpHeaders;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;

import java.util.Locale;

/**
 * The gateway serves no WebSocket. Spring Cloud Gateway's websocket routing is switched off in application.yml
 * ({@code spring.cloud.gateway.server.webflux.global-filter.websocket-routing.enabled: false}), so a client's upgrade
 * request is forwarded as an ordinary request. Spring Cloud Gateway's own {@code RemoveHopByHopHeadersFilter} already
 * drops {@code Upgrade} and {@code Connection} (and every header {@code Connection} names) both ways; this drops the
 * rest of a handshake, every {@code Sec-WebSocket-*} header (Key, Version, Extensions, Protocol, Accept), both ways, so
 * no service is sent a handshake and no client is answered one through the gateway.
 *
 * <p>An {@link HttpHeadersFilter}: the routing filter applies it to the headers it forwards and to the headers it
 * returns. It changes nothing else (e2e_gateway_no_websocket).</p>
 */
@Component
public class WebSocketHandshakeHeadersFilter implements HttpHeadersFilter {

    static final String PREFIX = "sec-websocket-";

    @Override
    public HttpHeaders filter(HttpHeaders input, ServerWebExchange exchange) {
        HttpHeaders filtered = new HttpHeaders();
        input.forEach((name, values) -> {
            if (!name.toLowerCase(Locale.ROOT).startsWith(PREFIX)) {
                filtered.addAll(name, values);
            }
        });
        return filtered;
    }

    @Override
    public boolean supports(Type type) {
        return type == Type.REQUEST || type == Type.RESPONSE;
    }
}
