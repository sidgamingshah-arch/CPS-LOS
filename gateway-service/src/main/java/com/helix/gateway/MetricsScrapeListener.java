package com.helix.gateway;

import com.sun.net.httpserver.HttpServer;
import io.micrometer.prometheusmetrics.PrometheusMeterRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.SmartLifecycle;
import org.springframework.stereotype.Component;

import java.io.IOException;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.Executors;

/**
 * Theme L — the INTERNAL Prometheus scrape of the GATEWAY, on its own listener (a copy of helix-common's
 * {@code MetricsScrapeListener}: the gateway does not depend on helix-common, a servlet library).
 *
 * <p>The service port exposes only {@code /actuator/health}, {@code /actuator/health/**} and {@code /actuator/info};
 * the actuator's own {@code prometheus} endpoint is never exposed, so nothing about metrics is reachable on the port the
 * gateway routes to (the gateway forwards {@code /<route>/**} to that port only). The scrape is served here instead:
 * {@code GET /metrics} on {@code helix.metrics.scrape.address} (default {@code 127.0.0.1}) and
 * {@code helix.metrics.scrape.port} — OFF unless a port is set ({@code HELIX_METRICS_SCRAPE_PORT}). A bank's Prometheus
 * scrapes it from the host (loopback) or binds it to an internal management interface it lists in
 * {@code HELIX_METRICS_SCRAPE_ADDRESS}; it is never published by docker-compose and never routed.</p>
 *
 * <p>Pull only: the registry pushes nothing, so the air-gapped posture holds (scripts/airgap_check.py). Only GET / HEAD
 * of exactly {@code /metrics} answers; every other path is 404 and every other method 405.</p>
 */
@Component
public class MetricsScrapeListener implements SmartLifecycle {

    private static final Logger log = LoggerFactory.getLogger(MetricsScrapeListener.class);
    static final String CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8";

    private final ObjectProvider<PrometheusMeterRegistry> registry;
    private final int port;
    private final String address;
    private volatile HttpServer server;

    public MetricsScrapeListener(ObjectProvider<PrometheusMeterRegistry> registry,
                                 @Value("${helix.metrics.scrape.port:0}") int port,
                                 @Value("${helix.metrics.scrape.address:127.0.0.1}") String address) {
        this.registry = registry;
        this.port = port;
        this.address = address;
    }

    @Override
    public void start() {
        if (port <= 0) return;
        PrometheusMeterRegistry reg = registry.getIfAvailable();
        if (reg == null) {
            log.warn("helix.metrics.scrape.port={} is set but no Prometheus registry is configured: no scrape listener", port);
            return;
        }
        try {
            HttpServer s = HttpServer.create(new InetSocketAddress(InetAddress.getByName(address), port), 16);
            s.createContext("/", exchange -> {
                try (exchange) {
                    String path = exchange.getRequestURI().getRawPath();
                    String method = exchange.getRequestMethod();
                    if (!"/metrics".equals(path)) {
                        send(exchange, 404, "text/plain; charset=utf-8", "Not found: the scrape is GET /metrics");
                        return;
                    }
                    if (!"GET".equals(method) && !"HEAD".equals(method)) {
                        send(exchange, 405, "text/plain; charset=utf-8", "Only GET / HEAD of /metrics");
                        return;
                    }
                    byte[] body = reg.scrape().getBytes(StandardCharsets.UTF_8);
                    exchange.getResponseHeaders().set("Content-Type", CONTENT_TYPE);
                    if ("HEAD".equals(method)) {
                        exchange.sendResponseHeaders(200, -1);
                    } else {
                        exchange.sendResponseHeaders(200, body.length);
                        try (OutputStream os = exchange.getResponseBody()) { os.write(body); }
                    }
                }
            });
            s.setExecutor(Executors.newFixedThreadPool(2, r -> { // two: one slow scraper does not block the next
                Thread t = new Thread(r, "helix-gateway-metrics-scrape");
                t.setDaemon(true);
                return t;
            }));
            s.start();
            server = s;
            log.info("Prometheus scrape listening on {}:{}/metrics (internal; never routed by the gateway)", address, port);
        } catch (IOException e) {
            // A metrics listener that cannot bind must not take the service down: the API keeps serving.
            log.error("Could not open the metrics scrape listener on {}:{} — metrics are not scrapeable", address, port, e);
        }
    }

    private static void send(com.sun.net.httpserver.HttpExchange ex, int status, String type, String text) throws IOException {
        byte[] b = text.getBytes(StandardCharsets.UTF_8);
        ex.getResponseHeaders().set("Content-Type", type);
        ex.sendResponseHeaders(status, b.length);
        try (OutputStream os = ex.getResponseBody()) { os.write(b); }
    }

    @Override
    public void stop() {
        HttpServer s = server;
        server = null;
        if (s != null) s.stop(0);
    }

    @Override
    public boolean isRunning() {
        return server != null;
    }
}
