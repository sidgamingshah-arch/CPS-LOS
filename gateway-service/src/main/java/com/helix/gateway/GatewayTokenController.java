package com.helix.gateway;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.util.MultiValueMap;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.reactive.function.client.WebClient;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * {@code POST /auth/token} — the OAuth2 client-credentials grant for registered API clients (Theme L / R,
 * 2026-12-22). Served by the gateway itself, like {@code /auth/logout}: the global filter never sees it, and it
 * needs no bearer.
 *
 * <ul>
 *   <li>Body {@code application/x-www-form-urlencoded}: {@code grant_type=client_credentials}, the client's id and
 *       secret as HTTP Basic ({@code client_secret_basic}) or as {@code client_id} / {@code client_secret} fields
 *       ({@code client_secret_post}), and an optional {@code scope}: space-separated, each scope written
 *       {@code METHODS:PATH} (e.g. {@code GET:/portfolio/api/exports/**}), a subset of what the client was granted.</li>
 *   <li>The credential is checked by config-service (SERVICE-only {@code POST /api/auth/client-token}, called as
 *       {@code system.gateway}), which mints through the ONE codec with {@code knd=SERVICE}, the scopes and the rate
 *       tier. The answer is RFC 6749 §5: {@code access_token}, {@code token_type}, {@code expires_in}, {@code scope};
 *       or {@code invalid_request} / {@code unsupported_grant_type} (400), {@code invalid_client} (401),
 *       {@code invalid_scope} (400). Never cached.</li>
 *   <li>Under {@code oidc} / {@code ldap} the identity provider issues client tokens: 409
 *       ({@code CLIENT_CREDENTIALS_AT_IDENTITY_PROVIDER}).</li>
 *   <li>Each caller address may try {@value #BURST} times at once, refilled one per {@value #REFILL_SECONDS} s; past
 *       that, 429.</li>
 * </ul>
 */
@RestController
public class GatewayTokenController {

    static final String GRANT_PATH = "/api/auth/client-token";
    static final int BURST = 20;
    static final int REFILL_SECONDS = 3;
    private static final int MAX_CALLERS = 10_000;

    private final WebClient client;
    private final String serviceActor;
    private final boolean resourceServerMode;
    private final Duration timeout;
    private final Map<String, RateLimitFilter.TokenBucket> perCaller = new ConcurrentHashMap<>();

    public GatewayTokenController(@Value("${CONFIG_SERVICE_URL:http://localhost:8081}") String configServiceUrl,
                                  @Value("${helix.auth.revocation.service-actor:system.gateway}") String serviceActor,
                                  @Value("${helix.security.mode:none}") String securityMode,
                                  @Value("${helix.auth.client-token.timeout-ms:5000}") long timeoutMs) {
        this.timeout = Duration.ofMillis(Math.max(100, timeoutMs));
        this.client = BoundedWebClients.build(configServiceUrl, timeout, timeout);
        this.serviceActor = serviceActor;
        this.resourceServerMode = "oidc".equalsIgnoreCase(securityMode) || "ldap".equalsIgnoreCase(securityMode);
    }

    @PostMapping("/auth/token")
    public Mono<ResponseEntity<Map<String, Object>>> token(ServerWebExchange exchange) {
        if (resourceServerMode) {
            return Mono.just(oauthError(HttpStatus.CONFLICT, "invalid_request", "CLIENT_CREDENTIALS_AT_IDENTITY_PROVIDER: "
                    + "under oidc / ldap the identity provider issues API client tokens"));
        }
        ServerHttpRequest req = exchange.getRequest();
        String caller = address(req);
        if (!take(caller)) {
            return Mono.just(oauthError(HttpStatus.TOO_MANY_REQUESTS, "slow_down", "Too many token requests from "
                    + caller + "; retry in a few seconds"));
        }
        MediaType ct = req.getHeaders().getContentType();
        if (ct == null || !MediaType.APPLICATION_FORM_URLENCODED.isCompatibleWith(ct)) {
            return Mono.just(oauthError(HttpStatus.BAD_REQUEST, "invalid_request",
                    "The token request must be application/x-www-form-urlencoded"));
        }
        return exchange.getFormData().flatMap(form -> grant(req, form, caller));
    }

    private Mono<ResponseEntity<Map<String, Object>>> grant(ServerHttpRequest req, MultiValueMap<String, String> form,
                                                            String caller) {
        if (!"client_credentials".equals(form.getFirst("grant_type"))) {
            return Mono.just(oauthError(HttpStatus.BAD_REQUEST, "unsupported_grant_type",
                    "Only grant_type=client_credentials is served here; people sign in at /config/api/auth/login"));
        }
        String id = form.getFirst("client_id"), secret = form.getFirst("client_secret");
        String basic = req.getHeaders().getFirst(HttpHeaders.AUTHORIZATION);
        if (basic != null && basic.regionMatches(true, 0, "Basic ", 0, 6)) {
            try {
                String dec = new String(Base64.getDecoder().decode(basic.substring(6).trim()), StandardCharsets.UTF_8);
                int colon = dec.indexOf(':');
                if (colon <= 0) throw new IllegalArgumentException("no colon");
                String bid = java.net.URLDecoder.decode(dec.substring(0, colon), StandardCharsets.UTF_8);
                String bsec = java.net.URLDecoder.decode(dec.substring(colon + 1), StandardCharsets.UTF_8);
                if (id != null && !id.equals(bid)) {
                    return Mono.just(oauthError(HttpStatus.BAD_REQUEST, "invalid_request",
                            "client_id in the body and in the Authorization header differ"));
                }
                if (secret != null) {
                    return Mono.just(oauthError(HttpStatus.BAD_REQUEST, "invalid_request",
                            "Send the client secret once: in the Authorization header or the body, not both"));
                }
                id = bid;
                secret = bsec;
            } catch (IllegalArgumentException e) {
                return Mono.just(oauthError(HttpStatus.BAD_REQUEST, "invalid_request", "The Basic credential is not base64 id:secret"));
            }
        }
        if (id == null || id.isBlank() || secret == null || secret.isEmpty()) {
            return Mono.just(oauthError(HttpStatus.UNAUTHORIZED, "invalid_client", "client_id and client_secret are required"));
        }
        List<String> scopes = new ArrayList<>();
        String scope = form.getFirst("scope");
        if (scope != null && !scope.isBlank()) {
            for (String sc : scope.trim().split("\\s+")) {
                int colon = sc.indexOf(':');
                if (colon <= 0) {
                    return Mono.just(oauthError(HttpStatus.BAD_REQUEST, "invalid_scope",
                            "Each requested scope is METHODS:PATH, e.g. GET:/portfolio/api/exports/**"));
                }
                scopes.add(sc.substring(0, colon) + " " + sc.substring(colon + 1));
            }
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("clientId", id.strip());
        body.put("clientSecret", secret);
        body.put("scopes", scopes);
        String ua = req.getHeaders().getFirst(HttpHeaders.USER_AGENT);
        return client.post().uri(GRANT_PATH)
                .header("X-Actor", serviceActor)
                .header("X-Helix-Client-Address", caller)
                .header("X-Helix-Client-Agent", ua == null ? "" : ua)
                .contentType(MediaType.APPLICATION_JSON)
                .bodyValue(body)
                .exchangeToMono(resp -> resp.bodyToMono(new ParameterizedTypeReference<Map<String, Object>>() { })
                        .defaultIfEmpty(Map.of())
                        .map(b -> {
                            int st = resp.statusCode().value();
                            if (st == 200) {
                                Map<String, Object> out = new LinkedHashMap<>(b);
                                Object sc = out.get("scope");
                                if (sc instanceof List<?> l) {
                                    List<String> wire = new ArrayList<>();
                                    for (Object o : l) wire.add(String.valueOf(o).replaceFirst(" ", ":"));
                                    out.put("scope", String.join(" ", wire));
                                }
                                return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(out);
                            }
                            if (st == 400 || st == 401) {
                                return ResponseEntity.status(st).cacheControl(CacheControl.noStore()).body(b);
                            }
                            return oauthError(HttpStatus.BAD_GATEWAY, "temporarily_unavailable",
                                    "config-service answered HTTP " + st + "; no token was issued");
                        }))
                .timeout(timeout)
                .onErrorResume(e -> Mono.just(oauthError(HttpStatus.BAD_GATEWAY, "temporarily_unavailable",
                        "config-service did not answer (" + e.getClass().getSimpleName() + "); no token was issued")));
    }

    private boolean take(String caller) {
        long now = System.nanoTime();
        if (perCaller.size() > MAX_CALLERS) perCaller.clear();
        RateLimitFilter.TokenBucket b = perCaller.computeIfAbsent(caller, k -> new RateLimitFilter.TokenBucket(BURST, now));
        return b.take(BURST, 1.0 / REFILL_SECONDS, now) == 0;
    }

    static String address(ServerHttpRequest req) {
        InetSocketAddress remote = req.getRemoteAddress();
        if (remote == null) return "unknown";
        return remote.getAddress() != null ? remote.getAddress().getHostAddress() : remote.getHostString();
    }

    static ResponseEntity<Map<String, Object>> oauthError(HttpStatus status, String error, String description) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("error", error);
        body.put("error_description", description);
        return ResponseEntity.status(status).cacheControl(CacheControl.noStore()).body(body);
    }
}
