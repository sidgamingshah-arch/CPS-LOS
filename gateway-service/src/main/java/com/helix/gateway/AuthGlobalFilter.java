package com.helix.gateway;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.cloud.gateway.filter.GatewayFilterChain;
import org.springframework.cloud.gateway.filter.GlobalFilter;
import org.springframework.core.Ordered;
import org.springframework.core.io.buffer.DataBuffer;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.server.reactive.ServerHttpRequest;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import reactor.core.publisher.Mono;

import java.nio.charset.StandardCharsets;
import java.util.Optional;
import java.util.Set;

/**
 * The platform's enforcement point. Every request through the gateway is inspected:
 *
 * <ul>
 *   <li>A valid {@code Authorization: Bearer} token → the verified subject is injected
 *       as {@code X-Actor} and any client-supplied {@code X-Actor} is stripped. This is
 *       what closes the "X-Actor is client-asserted" gap: downstream services keep
 *       reading {@code X-Actor}, but an authenticated caller can no longer forge it.</li>
 *   <li>An invalid / expired / tampered token → {@code 401} immediately.</li>
 *   <li>No token: in {@code PERMISSIVE} mode (default) the request passes through with
 *       the client's {@code X-Actor} intact, so the existing demo + e2e contract is
 *       unchanged; in {@code ENFORCED} mode a write (POST/PUT/PATCH/DELETE) without a
 *       token is rejected with {@code 401}.</li>
 * </ul>
 *
 * <p>Auth endpoints and actuator are always open. The gateway is the single ingress, so
 * service-to-service calls (inside the trust boundary) are unaffected.</p>
 *
 * <h2>The customer portal ({@value #PORTAL_PREFIX})</h2>
 * <p>An external party answering an RFI never authenticates: the one-time token in the PATH is the
 * only credential, and counterparty-service permits {@code /api/portal/**} on that basis
 * (helix-common {@code PortalController} / {@code HelixSecurityConfig}). Under {@code ENFORCED}
 * every token-less portal write used to be 401 here, so the portal could not be used at all. Exactly
 * that prefix is now exempt from the token-less-write rule, with two conditions:</p>
 * <ul>
 *   <li>the RAW path must already be normal — only unreserved characters, no {@code %}-escape, no
 *       {@code ;} path parameter, no backslash, no empty / {@code .} / {@code ..} segment — or it is
 *       refused {@code 400} before any routing. A raw prefix test alone would let
 *       {@code /counterparty/api/portal/../../api/counterparties} (or {@code ..;}, or {@code %2e%2e})
 *       pass token-less and be resolved downstream to an unexempt endpoint;</li>
 *   <li>{@code X-Actor} and {@code Authorization} are STRIPPED before forwarding, so a portal caller
 *       can neither assert an internal identity nor carry one; the path token is all that reaches
 *       the service.</li>
 * </ul>
 * <p>Every other token-less write is still 401 under {@code ENFORCED}. The oidc/ldap
 * resource-server branch is unchanged (the resource server itself permits the portal path).</p>
 */
@Component
public class AuthGlobalFilter implements GlobalFilter, Ordered {

    private static final Logger log = LoggerFactory.getLogger(AuthGlobalFilter.class);
    private static final Set<HttpMethod> WRITE_METHODS =
            Set.of(HttpMethod.POST, HttpMethod.PUT, HttpMethod.PATCH, HttpMethod.DELETE);
    /** The one token-scoped external surface exempt from the token-less-write rule. */
    static final String PORTAL_PREFIX = "/counterparty/api/portal/";
    /** RFC 3986 unreserved characters plus '/': all a URL-safe-base64 portal token and its suffix need. */
    private static final java.util.regex.Pattern PORTAL_RAW_PATH =
            java.util.regex.Pattern.compile("[A-Za-z0-9._~/-]+");

    private final String secret;
    private final boolean enforced;
    private final boolean resourceServerMode;

    public AuthGlobalFilter(@Value("${helix.auth.secret:helix-dev-secret-change-me}") String secret,
                            @Value("${helix.auth.mode:PERMISSIVE}") String mode,
                            @Value("${helix.security.mode:none}") String securityMode) {
        this.secret = secret;
        this.enforced = "ENFORCED".equalsIgnoreCase(mode);
        // In oidc/ldap the downstream services are OAuth2 resource servers that validate the
        // JWT themselves. The gateway must NOT HMAC-verify (a different token format) — it
        // propagates the Authorization header untouched and only strips a client X-Actor when a
        // bearer token is present, so the resource server's token-derived identity is authoritative.
        this.resourceServerMode = "oidc".equalsIgnoreCase(securityMode) || "ldap".equalsIgnoreCase(securityMode);
    }

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, GatewayFilterChain chain) {
        ServerHttpRequest req = exchange.getRequest();
        String path = req.getURI().getPath();
        if (isOpen(path)) {
            return chain.filter(exchange);
        }

        String authz = req.getHeaders().getFirst("Authorization");

        if (resourceServerMode) {
            if (authz != null && authz.startsWith("Bearer ")) {
                // Forward the token; strip client X-Actor so the resource server sets it from the
                // validated claims. No HMAC verification here — the service is the authority.
                ServerWebExchange mutated = exchange.mutate()
                        .request(r -> r.headers(h -> h.remove("X-Actor")))
                        .build();
                return chain.filter(mutated);
            }
            // No token: let the resource server enforce (401 on protected paths).
            return chain.filter(exchange);
        }

        String rawPath = req.getURI().getRawPath();
        if (rawPath != null && rawPath.startsWith(PORTAL_PREFIX)) {
            if (!isNormalPortalPath(rawPath)) {
                return respond(exchange, HttpStatus.BAD_REQUEST, "Bad Request",
                        "Malformed portal path: dot-segments, escapes and path parameters are refused");
            }
            // The path token is the ONLY credential: no client identity and no bearer token is
            // carried to the service, whatever the caller sent.
            ServerWebExchange mutated = exchange.mutate()
                    .request(r -> r.headers(h -> {
                        h.remove("X-Actor");
                        h.remove("Authorization");
                    }))
                    .build();
            return chain.filter(mutated);
        }

        if (authz != null && authz.startsWith("Bearer ")) {
            String token = authz.substring("Bearer ".length()).trim();
            Optional<GatewayAuthToken.Claims> claims = GatewayAuthToken.verify(secret, token);
            if (claims.isEmpty()) {
                return reject(exchange, "Invalid or expired token");
            }
            String subject = claims.get().subject();
            // Inject the verified actor; strip any client-supplied X-Actor first.
            ServerWebExchange mutated = exchange.mutate()
                    .request(r -> r.headers(h -> {
                        h.remove("X-Actor");
                        h.set("X-Actor", subject);
                    }))
                    .build();
            return chain.filter(mutated);
        }

        // No bearer token.
        if (enforced && WRITE_METHODS.contains(req.getMethod())) {
            return reject(exchange, "Authentication required: present a bearer token");
        }
        return chain.filter(exchange);
    }

    /**
     * Only login (no token yet), the gateway's own mode endpoint, and actuator bypass
     * the filter. {@code /me} and {@code /whoami} deliberately flow THROUGH it so an
     * invalid token is rejected and a valid one drives the injected {@code X-Actor}.
     *
     * <p>A path carrying a dot-segment is never open: {@code contains("/actuator/")} alone would
     * wave {@code /counterparty/actuator/../api/counterparties} through the filter with its client
     * {@code X-Actor} intact, to be resolved downstream to an endpoint that is not open at all. No
     * legitimate login, mode or actuator call has a dot-segment, so it falls to the ordinary rules.</p>
     */
    private boolean isOpen(String path) {
        if (hasDotSegment(path)) return false;
        return path.equals("/config/api/auth/login")
                || path.startsWith("/auth/")
                || path.contains("/actuator/");
    }

    /** True when any segment of the (decoded) path is {@code .} or {@code ..}, ignoring {@code ;} parameters. */
    static boolean hasDotSegment(String path) {
        if (path == null) return false;
        for (String seg : path.split("/", -1)) {
            int semi = seg.indexOf(';');
            String s = semi >= 0 ? seg.substring(0, semi) : seg;
            if (s.equals(".") || s.equals("..")) return true;
        }
        return false;
    }

    /**
     * True when a portal-prefixed RAW path is already in normal form: unreserved characters only (so
     * no {@code %}-escape can smuggle a dot or a slash, no {@code ;} path parameter can make a
     * {@code ..;} segment, no backslash), and no segment after the prefix is empty, {@code .} or
     * {@code ..}. A trailing slash is allowed. Such a path is its own {@code URI.normalize()}, so
     * the path forwarded IS the normalised path.
     */
    static boolean isNormalPortalPath(String rawPath) {
        if (!rawPath.startsWith(PORTAL_PREFIX) || !PORTAL_RAW_PATH.matcher(rawPath).matches()) return false;
        String rest = rawPath.substring(PORTAL_PREFIX.length());
        if (rest.endsWith("/")) rest = rest.substring(0, rest.length() - 1);
        if (rest.isEmpty()) return false;
        for (String seg : rest.split("/", -1)) {
            if (seg.isEmpty() || seg.equals(".") || seg.equals("..")) return false;
        }
        return java.net.URI.create(rawPath).normalize().getRawPath().equals(rawPath);
    }

    private Mono<Void> reject(ServerWebExchange exchange, String message) {
        log.debug("auth rejected: {} {}", exchange.getRequest().getMethod(), message);
        return respond(exchange, HttpStatus.UNAUTHORIZED, "Unauthorized", message);
    }

    private Mono<Void> respond(ServerWebExchange exchange, HttpStatus status, String error, String message) {
        exchange.getResponse().setStatusCode(status);
        exchange.getResponse().getHeaders().setContentType(MediaType.APPLICATION_JSON);
        String body = "{\"status\":" + status.value() + ",\"error\":\"" + error + "\",\"message\":\""
                + message + "\"}";
        DataBuffer buf = exchange.getResponse().bufferFactory().wrap(body.getBytes(StandardCharsets.UTF_8));
        return exchange.getResponse().writeWith(Mono.just(buf));
    }

    @Override
    public int getOrder() {
        // Run before routing filters so header injection lands on the proxied request.
        return -100;
    }
}
