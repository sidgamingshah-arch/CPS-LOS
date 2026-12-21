package com.helix.gateway;

import io.netty.channel.ChannelOption;
import org.springframework.http.client.reactive.ReactorClientHttpConnector;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.netty.http.client.HttpClient;

import java.time.Duration;

/**
 * The gateway's own outbound WebClients (review ENG-03). The gateway is reactive and does not depend on
 * helix-common, so it cannot use {@code HelixRestClients}; this is its one construction site, and
 * {@code scripts/check_http_client_timeouts.py} allows {@code WebClient.builder()} only here. Each client is
 * bounded on the connection (Netty {@code CONNECT_TIMEOUT_MILLIS}) and on the response, in addition to the
 * callers' own {@code Mono.timeout}. Proxied routes are bounded separately, by
 * {@code spring.cloud.gateway.server.webflux.httpclient.*} and each route's {@code metadata}.
 */
final class BoundedWebClients {

    private BoundedWebClients() {
    }

    static WebClient build(String baseUrl, Duration connect, Duration response) {
        long connectMs = Math.max(1, connect.toMillis());
        HttpClient http = HttpClient.create()
                .option(ChannelOption.CONNECT_TIMEOUT_MILLIS, (int) Math.min(Integer.MAX_VALUE, connectMs))
                .responseTimeout(response);
        return WebClient.builder()
                .clientConnector(new ReactorClientHttpConnector(http))
                .baseUrl(baseUrl)
                .build();
    }
}
