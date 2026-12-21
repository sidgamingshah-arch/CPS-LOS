package com.helix.gateway;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.cloud.gateway.filter.GatewayFilter;
import org.springframework.cloud.gateway.filter.factory.AbstractGatewayFilterFactory;
import org.springframework.core.io.buffer.DataBuffer;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.web.reactive.function.client.ExchangeStrategies;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme L — the gateway's ONE index of every service's OpenAPI document ({@code GET /v3/api-docs}).
 *
 * <p>Wired as the filter of an ordinary ROUTE ({@code id: openapi-index}, {@code uri: no://op}), never as a gateway
 * controller: a route passes through every global filter first, so under {@code ENFORCED} the index needs a bearer like
 * any other read and the authentication filter's open-path list is untouched. The filter then answers the request
 * itself — it forwards nothing.</p>
 *
 * <p>For each service in {@code helix.gateway.openapi.services} (prefix → base URL, the same URLs the routes use) it
 * reads the service's own {@code /v3/api-docs} with the caller's {@code X-Actor} / {@code Authorization} as the route
 * forwards them, and lists the spec's gateway URL ({@code /<prefix>/v3/api-docs}), title, version and path /
 * operation counts — or {@code UNAVAILABLE} with the reason. The documents themselves are read through the routes.</p>
 */
@Component
@ConfigurationProperties(prefix = "helix.gateway.openapi")
public class OpenApiIndexGatewayFilterFactory extends AbstractGatewayFilterFactory<Object> {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final java.util.Set<String> METHODS =
            java.util.Set.of("get", "put", "post", "delete", "patch", "head", "options", "trace");

    private Map<String, String> services = new LinkedHashMap<>();
    private final WebClient client;
    private final Duration timeout;

    public OpenApiIndexGatewayFilterFactory(@Value("${helix.gateway.openapi.timeout-seconds:20}") long timeoutSeconds) {
        super(Object.class);
        this.timeout = Duration.ofSeconds(Math.max(1, timeoutSeconds));
        // ENG-03: connect and response bounded on the client as well as by each fetch's Mono.timeout.
        Duration connect = timeout.compareTo(Duration.ofSeconds(5)) < 0 ? timeout : Duration.ofSeconds(5);
        this.client = BoundedWebClients.build(null, connect, timeout, 32 * 1024 * 1024);
    }

    public Map<String, String> getServices() { return services; }
    public void setServices(Map<String, String> services) { this.services = services; }

    @Override
    public String name() {
        return "OpenApiIndex";
    }

    @Override
    public GatewayFilter apply(Object config) {
        return (exchange, chain) -> index(exchange);
    }

    private Mono<Void> index(ServerWebExchange exchange) {
        ServerHttpRequest req = exchange.getRequest();
        if (!HttpMethod.GET.equals(req.getMethod()) && !HttpMethod.HEAD.equals(req.getMethod())) {
            return GatewayRefusal.respond(exchange, null, HttpStatus.METHOD_NOT_ALLOWED, "METHOD_NOT_ALLOWED",
                    "The API index is read-only: GET /v3/api-docs", Map.of("Allow", "GET, HEAD"));
        }
        String actor = req.getHeaders().getFirst("X-Actor");
        String authz = req.getHeaders().getFirst(HttpHeaders.AUTHORIZATION);
        List<Map.Entry<String, String>> entries = new ArrayList<>(services.entrySet());
        return Flux.fromIterable(entries)
                .flatMapSequential(e -> describe(e.getKey(), e.getValue(), actor, authz))
                .collectList()
                .flatMap(rows -> {
                    Map<String, Object> out = new LinkedHashMap<>();
                    out.put("title", "Helix API index");
                    out.put("basis", "each service's own OpenAPI document (/v3/api-docs), read with the caller's identity;"
                            + " fetch a document at its specUrl through this gateway");
                    out.put("services", rows);
                    byte[] bytes;
                    try {
                        bytes = JSON.writeValueAsBytes(out);
                    } catch (Exception ex) {
                        return Mono.error(ex);
                    }
                    exchange.getResponse().setStatusCode(HttpStatus.OK);
                    exchange.getResponse().getHeaders().setContentType(MediaType.APPLICATION_JSON);
                    if (HttpMethod.HEAD.equals(req.getMethod())) return exchange.getResponse().setComplete();
                    DataBuffer buf = exchange.getResponse().bufferFactory().wrap(bytes);
                    return exchange.getResponse().writeWith(Mono.just(buf));
                });
    }

    private Mono<Map<String, Object>> describe(String prefix, String baseUrl, String actor, String authz) {
        Map<String, Object> row = new LinkedHashMap<>();
        row.put("service", prefix);
        row.put("specUrl", "/" + prefix + "/v3/api-docs");
        String base = baseUrl == null ? "" : baseUrl.replaceAll("/+$", "");
        return client.get().uri(base + "/v3/api-docs")
                .headers(h -> {
                    if (actor != null && !actor.isBlank()) h.set("X-Actor", actor);
                    if (authz != null && !authz.isBlank()) h.set(HttpHeaders.AUTHORIZATION, authz);
                    h.setAccept(List.of(MediaType.APPLICATION_JSON));
                })
                .exchangeToMono(resp -> resp.bodyToMono(String.class).defaultIfEmpty("")
                        .map(body -> {
                            int status = resp.statusCode().value();
                            if (status != 200) {
                                row.put("status", "UNAVAILABLE");
                                row.put("reason", "the service answered HTTP " + status);
                                return row;
                            }
                            try {
                                JsonNode doc = JSON.readTree(body);
                                JsonNode info = doc.path("info");
                                row.put("status", "AVAILABLE");
                                row.put("openapi", doc.path("openapi").asText(null));
                                row.put("title", info.path("title").asText(null));
                                row.put("version", info.path("version").asText(null));
                                int paths = 0, ops = 0;
                                for (Iterator<Map.Entry<String, JsonNode>> it = doc.path("paths").fields(); it.hasNext(); ) {
                                    Map.Entry<String, JsonNode> p = it.next();
                                    paths++;
                                    for (Iterator<String> m = p.getValue().fieldNames(); m.hasNext(); ) {
                                        if (METHODS.contains(m.next())) ops++;
                                    }
                                }
                                row.put("paths", paths);
                                row.put("operations", ops);
                            } catch (Exception ex) {
                                row.put("status", "UNAVAILABLE");
                                row.put("reason", "the service's document is not readable JSON");
                            }
                            return row;
                        }))
                .timeout(timeout)
                .onErrorResume(ex -> {
                    row.put("status", "UNAVAILABLE");
                    row.put("reason", "the service could not be reached");
                    return Mono.just(row);
                });
    }
}
