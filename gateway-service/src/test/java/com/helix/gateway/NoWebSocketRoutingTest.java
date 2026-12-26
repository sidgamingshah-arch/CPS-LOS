package com.helix.gateway;

import org.junit.jupiter.api.Test;
import org.springframework.boot.SpringApplication;
import org.springframework.cloud.gateway.filter.NettyRoutingFilter;
import org.springframework.cloud.gateway.filter.WebsocketRoutingFilter;
import org.springframework.cloud.gateway.filter.headers.HttpHeadersFilter;
import org.springframework.cloud.gateway.filter.headers.RemoveHopByHopHeadersFilter;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.http.HttpHeaders;
import org.springframework.web.reactive.socket.WebSocketHandler;
import org.springframework.web.reactive.socket.client.WebSocketClient;
import org.springframework.web.reactive.socket.server.RequestUpgradeStrategy;
import org.springframework.web.reactive.socket.server.WebSocketService;
import org.yaml.snakeyaml.Yaml;

import java.io.InputStream;
import java.net.ServerSocket;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * The gateway serves no WebSocket. Spring Cloud Gateway's WebsocketRoutingFilter is on by default: it switches a
 * request carrying {@code Upgrade: websocket} on an http route to ws, answers the client {@code 101} from the gateway
 * (HandshakeWebSocketService) and dials the upstream. The shipped application.yml switches it off; this pins that on
 * the shipped file AND on a gateway context started from it, with a control context (the key set true) proving the
 * probe finds the filter when it is there.
 */
class NoWebSocketRoutingTest {

    static final String KEY = "spring.cloud.gateway.server.webflux.global-filter.websocket-routing.enabled";
    /** Deprecated since gateway 4.3.0; the bundled spring-boot-properties-migrator maps it onto {@link #KEY}. */
    static final String LEGACY_KEY = "spring.cloud.gateway.global-filter.websocket-routing.enabled";

    private static final List<String> SERVICE_URLS = List.of("CONFIG_SERVICE_URL", "COUNTERPARTY_SERVICE_URL",
            "ORIGINATION_SERVICE_URL", "RISK_SERVICE_URL", "DECISION_SERVICE_URL", "PORTFOLIO_SERVICE_URL",
            "COPILOT_SERVICE_URL", "LIMIT_SERVICE_URL", "WORKFLOW_SERVICE_URL", "FINEXTRACT_SERVICE_URL",
            "AICAM_SERVICE_URL", "AUTOSCORING_SERVICE_URL");

    @Test
    @SuppressWarnings("unchecked")
    void theShippedApplicationYmlSwitchesWebsocketRoutingOff() throws Exception {
        try (InputStream in = NoWebSocketRoutingTest.class.getResourceAsStream("/application.yml")) {
            assertNotNull(in, "application.yml on the test classpath");
            Object root = new Yaml().load(in);
            Object node = root;
            for (String key : KEY.split("\\.")) {
                assertTrue(node instanceof Map, KEY + ": missing " + key);
                node = ((Map<String, Object>) node).get(key);
                assertNotNull(node, KEY + ": missing " + key);
            }
            assertEquals(Boolean.FALSE, node, KEY + " must be false in the shipped application.yml");
            // The bundled properties migrator maps the legacy spelling onto the key, in a property source placed
            // ahead of this file's: it must not be here either.
            Object legacy = root;
            for (String key : LEGACY_KEY.split("\\.")) {
                legacy = legacy instanceof Map ? ((Map<String, Object>) legacy).get(key) : null;
            }
            assertNull(legacy, LEGACY_KEY + " must not be set in the shipped application.yml");
        }
    }

    @Test
    void theShippedGatewayHasNoWebSocketUpgradePath() throws Exception {
        try (ConfigurableApplicationContext ctx = start()) {
            // A real gateway context: it routes over http and drops the hop-by-hop headers.
            assertEquals(1, ctx.getBeanNamesForType(NettyRoutingFilter.class).length, "the http routing filter");
            RemoveHopByHopHeadersFilter hop = ctx.getBean(RemoveHopByHopHeadersFilter.class);
            assertTrue(hop.getHeaders().contains("upgrade") && hop.getHeaders().contains("connection"),
                    String.valueOf(hop.getHeaders()));
            assertEquals(1, ctx.getBeanNamesForType(WebSocketHandshakeHeadersFilter.class).length);
            // Nothing that answers or dials a WebSocket handshake.
            for (Class<?> type : List.of(WebsocketRoutingFilter.class, WebSocketService.class,
                    RequestUpgradeStrategy.class, WebSocketClient.class, WebSocketHandler.class)) {
                assertEquals(0, ctx.getBeanNamesForType(type).length,
                        type.getSimpleName() + " beans in the shipped gateway: "
                                + List.of(ctx.getBeanNamesForType(type)));
            }
            assertEquals("false", ctx.getEnvironment().getProperty(KEY));
        }
    }

    @Test
    void theControlGatewayWithTheKeyTrueHasTheFilter() throws Exception {
        // The positive control: the same probe finds the filter and its handshake service when the key is true, so
        // the shipped test above cannot pass because a class or bean was renamed.
        try (ConfigurableApplicationContext ctx = start("--" + KEY + "=true")) {
            assertEquals(1, ctx.getBeanNamesForType(WebsocketRoutingFilter.class).length);
            assertEquals(1, ctx.getBeanNamesForType(WebSocketService.class).length);
            assertEquals(1, ctx.getBeanNamesForType(RequestUpgradeStrategy.class).length);
            assertEquals(1, ctx.getBeanNamesForType(WebSocketClient.class).length);
        }
    }

    @Test
    void webSocketHandshakeHeadersAreDroppedBothWaysAndNothingElse() {
        WebSocketHandshakeHeadersFilter f = new WebSocketHandshakeHeadersFilter();
        assertTrue(f.supports(HttpHeadersFilter.Type.REQUEST));
        assertTrue(f.supports(HttpHeadersFilter.Type.RESPONSE));
        HttpHeaders in = new HttpHeaders();
        in.add("Sec-WebSocket-Key", "dGhlIHNhbXBsZSBub25jZQ==");
        in.add("sec-websocket-version", "13");
        in.add("SEC-WEBSOCKET-EXTENSIONS", "permessage-deflate");
        in.add("Sec-WebSocket-Protocol", "chat");
        in.add("Sec-WebSocket-Accept", "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=");
        in.add("X-Actor", "credit.analyst");
        in.add("Accept", "application/json");
        in.add("Sec-Fetch-Mode", "cors");
        HttpHeaders out = f.filter(in, null);
        assertEquals(List.of("X-Actor", "Accept", "Sec-Fetch-Mode"), new ArrayList<>(out.keySet()));
        assertEquals(List.of("credit.analyst"), out.get("X-Actor"));
        assertFalse(out.containsKey("Sec-WebSocket-Key"));
    }

    /** The shipped gateway on a loopback port the OS picks, every upstream a closed loopback port. */
    private static ConfigurableApplicationContext start(String... extra) throws Exception {
        String dead;
        try (ServerSocket s = new ServerSocket(0)) {
            dead = "http://127.0.0.1:" + s.getLocalPort();
        }
        List<String> args = new ArrayList<>(List.of("--server.port=0", "--server.address=127.0.0.1",
                "--spring.main.banner-mode=off", "--helix.metrics.scrape.port=0"));
        for (String url : SERVICE_URLS) args.add("--" + url + "=" + dead);
        args.addAll(List.of(extra));
        return SpringApplication.run(GatewayServiceApplication.class, args.toArray(String[]::new));
    }
}
