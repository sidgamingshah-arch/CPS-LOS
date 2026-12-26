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
import com.helix.auth.ApiClientScopes;
import com.helix.auth.SessionToken;
import reactor.core.publisher.Mono;

import java.nio.charset.StandardCharsets;
import java.util.Optional;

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
 *       unchanged; in {@code ENFORCED} mode EVERY request without a token — a read as much as a
 *       write — is rejected with {@code 401} (review SEC-02, 2026-12-13: a token-less read used to
 *       pass with its client {@code X-Actor}, which let anyone read any book under any name).</li>
 *   <li>Outside {@code PERMISSIVE} a client {@code X-Actor} never reaches a service: it is stripped
 *       on the open paths, and in the oidc / ldap resource-server branch whether or not a bearer is
 *       present (the resource server sets it from the validated claims).</li>
 *   <li>{@code ENFORCED} refuses to boot on the shipped development secret ({@code GATEWAY_SECRET_FENCE})
 *       unless {@code helix.auth.allow-dev-secret=true} — a test-fixture switch for a private gateway
 *       that shares the dev stack's config-service.</li>
 * </ul>
 *
 * <p>A short list of EXACT paths is open: the login, the gateway's own mode endpoint, and a read
 * ({@code GET} / {@code HEAD}) of a routed service's {@code /actuator/health} or {@code /actuator/info}
 * — see {@link #isOpen}. Nothing is open by a prefix or a path fragment. The gateway is the single
 * ingress, so service-to-service calls (inside the trust boundary) are unaffected.</p>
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
 * <p><b>The bank's own application page ({@value #PORTAL_APPLICATION_PREFIX}, U3a)</b> is the only other token-less
 * prefix, handled identically: the exact path or the path followed by '/', the raw path normal or 400, {@code X-Actor}
 * and {@code Authorization} stripped. Its credential is the applicant's tracking code, sent only in the request BODY;
 * the path carries none, so the exact prefix itself is normal. {@code /origination/api/portal/applicationsX} is not the
 * prefix, and the rest of {@code /origination/api/portal/} stays behind the token rule.</p>
 * <p>Every other token-less request is 401 under {@code ENFORCED}. The oidc/ldap
 * resource-server branch is unchanged (the resource server itself permits the portal path).</p>
 */
@Component
public class AuthGlobalFilter implements GlobalFilter, Ordered {

    private static final Logger log = LoggerFactory.getLogger(AuthGlobalFilter.class);
    /** The one token-scoped external surface exempt from the token-less-write rule. */
    static final String PORTAL_PREFIX = "/counterparty/api/portal/";
    /**
     * U3a: the bank's own application page (origination's anonymous doors), matched as this EXACT path or this path
     * followed by '/'. Never widened to {@code /origination/api/portal/}: origination's own RFI paths stay behind the
     * token rule.
     */
    static final String PORTAL_APPLICATION_PREFIX = "/origination/api/portal/applications";
    /** RFC 3986 unreserved characters plus '/': all a URL-safe-base64 portal token and its suffix need. */
    private static final java.util.regex.Pattern PORTAL_RAW_PATH =
            java.util.regex.Pattern.compile("[A-Za-z0-9._~/-]+");
    /** The same character class: an open path is never escaped, parameterised or back-slashed. */
    private static final java.util.regex.Pattern SAFE_RAW_PATH = PORTAL_RAW_PATH;
    /** Theme R: the header carrying a verified person token's step-up time (epoch ms) to the services. */
    public static final String STEP_UP_HEADER = "X-Helix-Step-Up-At";
    /**
     * The caller origin the gateway reports to the services — on every routed request ({@link #filter}) and on its
     * own calls to config-service (client token, logout); never accepted from a caller.
     */
    public static final String CLIENT_ADDRESS_HEADER = "X-Helix-Client-Address";
    public static final String CLIENT_AGENT_HEADER = "X-Helix-Client-Agent";
    /** Theme R: the exchange attribute naming an API client's rate tier ({@link RateLimitFilter}). */
    public static final String RATE_TIER_ATTR = "helix.rateTier";
    /** Login: the one write that is open, because it is how a caller gets a token. */
    static final String LOGIN_PATH = "/config/api/auth/login";
    /** The gateway's own mode endpoint ({@link GatewayAuthController}). */
    static final String MODE_PATH = "/auth/mode";
    /** The login screen's pre-login read: which sign-in the platform uses (none / oidc / ldap). */
    static final String SECURITY_MODE_PATH = "/config/api/security/mode";
    /** The secret {@code helix.auth.secret} ships with. Never acceptable where tokens are enforced. */
    static final String DEV_SECRET = "helix-dev-secret-change-me";
    /** Below this many characters an HMAC secret is refused under ENFORCED. */
    static final int MIN_SECRET_LENGTH = 32;
    /**
     * The probe reads that are open: one route segment, then exactly {@code /actuator/health} or
     * {@code /actuator/info} (the only actuator endpoints the services expose). No sub-path, no
     * trailing slash, no other endpoint.
     */
    private static final java.util.regex.Pattern OPEN_PROBE_PATH =
            java.util.regex.Pattern.compile("/[A-Za-z0-9-]+/actuator/(?:health|info)");

    private final String secret;
    private final String issuer;
    private final String audience;
    private final RevocationCache revocations;
    private final boolean enforced;
    private final boolean resourceServerMode;

    public AuthGlobalFilter(@Value("${helix.auth.secret:helix-dev-secret-change-me}") String secret,
                            @Value("${helix.auth.mode:PERMISSIVE}") String mode,
                            @Value("${helix.security.mode:none}") String securityMode,
                            @Value("${helix.auth.allow-dev-secret:false}") boolean allowDevSecret,
                            @Value("${helix.auth.issuer:" + SessionToken.DEFAULT_ISSUER + "}") String issuer,
                            @Value("${helix.auth.audience:" + SessionToken.DEFAULT_AUDIENCE + "}") String audience,
                            RevocationCache revocations) {
        this.secret = secret;
        this.issuer = issuer;
        this.audience = audience;
        this.revocations = revocations;
        this.enforced = "ENFORCED".equalsIgnoreCase(mode);
        // In oidc/ldap the downstream services are OAuth2 resource servers that validate the
        // JWT themselves. The gateway must NOT HMAC-verify (a different token format) — it
        // propagates the Authorization header untouched and only strips a client X-Actor when a
        // bearer token is present, so the resource server's token-derived identity is authoritative.
        this.resourceServerMode = "oidc".equalsIgnoreCase(securityMode) || "ldap".equalsIgnoreCase(securityMode);
        String fence = secretFence(enforced && !resourceServerMode, secret, allowDevSecret);
        if (fence != null) throw new IllegalStateException(fence);
        if (!enforced && !resourceServerMode) {
            log.warn("gateway auth is PERMISSIVE: a token-less request passes with the client's X-Actor. "
                    + "Set HELIX_AUTH_MODE=ENFORCED (and a HELIX_AUTH_SECRET of {}+ characters) outside a demo.",
                    MIN_SECRET_LENGTH);
        }
    }

    /**
     * Why an ENFORCED HMAC gateway must not start with this secret, or null when it may. The shipped
     * development secret is public (it is in this repository), so a token signed with it proves nothing.
     */
    static String secretFence(boolean hmacEnforced, String secret, boolean allowDevSecret) {
        if (!hmacEnforced || allowDevSecret) return null;
        if (secret == null || secret.isBlank() || DEV_SECRET.equals(secret)) {
            return "GATEWAY_SECRET_FENCE: helix.auth.mode=ENFORCED with the shipped development secret. "
                    + "Set HELIX_AUTH_SECRET (the same value on config-service, which signs the tokens).";
        }
        if (secret.length() < MIN_SECRET_LENGTH) {
            return "GATEWAY_SECRET_FENCE: HELIX_AUTH_SECRET is shorter than " + MIN_SECRET_LENGTH + " characters.";
        }
        return null;
    }

    private static ServerWebExchange withoutClientActor(ServerWebExchange exchange) {
        return exchange.mutate().request(r -> r.headers(h -> h.remove("X-Actor"))).build();
    }

    @Override
    public Mono<Void> filter(ServerWebExchange incoming, GatewayFilterChain chain) {
        // Theme R: the step-up time a service reads is set ONLY here, from a verified token; a client's is dropped.
        // Headers only the gateway itself may set: the step-up time and the caller origin (a caller's value would
        // forge the sign-in audit's source address / agent and dodge the per-address throttle). The origin is then
        // set on EVERY forwarded request, the open login included (it returns before any token handling): the
        // address of the connection this gateway accepted (exactly as POST /auth/token reports it) and the caller's
        // own User-Agent. Without it config-service sees only this gateway's hop — one throttle bucket for every
        // caller, or a loopback hop that is never throttled (review e-security #0, 2026-12-22).
        ServerHttpRequest original = incoming.getRequest();
        String callerAddress = GatewayTokenController.address(original);
        String callerAgent = original.getHeaders().getFirst(org.springframework.http.HttpHeaders.USER_AGENT);
        ServerWebExchange exchange = incoming.mutate().request(r -> r.headers(h -> {
            h.remove(STEP_UP_HEADER);
            h.remove(CLIENT_ADDRESS_HEADER);
            h.remove(CLIENT_AGENT_HEADER);
            h.set(CLIENT_ADDRESS_HEADER, callerAddress);
            h.set(CLIENT_AGENT_HEADER, callerAgent == null ? "" : callerAgent);
        })).build();
        ServerHttpRequest req = exchange.getRequest();
        // Review SEC-07: config-service's signed-out list is the gateway's own SERVICE-only dependency. The route
        // block matches the literal path only; a doubled slash (/config/api//auth/revocations) or a ;param
        // reaches the same endpoint once config-service normalises it, so the decision is made here on the
        // normalised form, in every posture, before anything else.
        if (isRevocationListPath(req.getURI().getPath())) {
            return respond(exchange, HttpStatus.FORBIDDEN, "Forbidden",
                    "The signed-out sessions list is the gateway's own dependency; no client reaches it");
        }
        if (isClientTokenGrantPath(req.getURI().getPath())) {
            return respond(exchange, HttpStatus.FORBIDDEN, "Forbidden",
                    "The client-credentials grant is served by the gateway at POST /auth/token; no client reaches config-service's side of it");
        }
        if (resourceServerMode) {
            // Forward the token (if any) untouched and ALWAYS strip a client X-Actor: the resource
            // server sets it from the validated claims, and with no token it refuses protected paths
            // itself. No HMAC verification here — the service is the authority.
            return chain.filter(withoutClientActor(exchange));
        }
        if (isOpen(req.getMethod(), req.getURI().getRawPath(), req.getURI().getPath())) {
            return chain.filter(enforced ? withoutClientActor(exchange) : exchange);
        }

        String authz = req.getHeaders().getFirst("Authorization");

        String rawPath = req.getURI().getRawPath();
        boolean portalApplication = isPortalApplicationPath(rawPath);
        if (rawPath != null && (rawPath.startsWith(PORTAL_PREFIX) || portalApplication)) {
            if (portalApplication ? !isNormalPortalPath(rawPath, PORTAL_APPLICATION_PREFIX, true)
                    : !isNormalPortalPath(rawPath)) {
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
            Optional<SessionToken.Claims> claims = SessionToken.verify(secret, token, issuer, audience);
            if (claims.isEmpty()) {
                return reject(exchange, "Invalid or expired token");
            }
            // Review SEC-07: a signed-out token is refused. Under ENFORCED a stale revocation list fails closed
            // (one immediate refresh is tried first); PERMISSIVE applies whatever list it holds.
            if (enforced && revocations.isStale()) {
                return revocations.refreshNow().flatMap(ok -> revocations.isStale()
                        ? respond(exchange, HttpStatus.SERVICE_UNAVAILABLE, "Service Unavailable",
                                "REVOCATION_LIST_STALE: the gateway cannot read the signed-out sessions from"
                                        + " config-service, so no bearer is accepted until it can")
                        : forward(exchange, chain, claims.get()));
            }
            return forward(exchange, chain, claims.get());
        }

        // Theme R: an API client's principal acts only with its own token, so its scopes always apply — never by
        // asserting the name in a header, in any posture.
        String claimed = req.getHeaders().getFirst("X-Actor");
        if (ApiClientScopes.isClientPrincipal(claimed)) {
            return reject(exchange, "An API client must present its own bearer token (POST /auth/token); its name is "
                    + "never accepted from a header");
        }
        // No bearer token: refused under ENFORCED whatever the method; PERMISSIVE keeps the demo contract.
        if (enforced) {
            return reject(exchange, "Authentication required: present a bearer token");
        }
        return chain.filter(exchange);
    }

    /** A verified bearer: refused when signed out, else forwarded with the subject injected as X-Actor. */
    private Mono<Void> forward(ServerWebExchange exchange, GatewayFilterChain chain, SessionToken.Claims claims) {
        if (revocations.isRevoked(claims.tokenId())) {
            return reject(exchange, "Token revoked: the session was signed out");
        }
        String subject = claims.subject();
        boolean apiClientName = ApiClientScopes.isClientPrincipal(subject);
        if (claims.isClient() != apiClientName) {
            // A client token always names an apiclient.* subject, and only a client token may.
            return reject(exchange, "Token refused: its principal kind and its subject do not agree");
        }
        if (claims.isClient()) {
            if (!revocations.knowsSubject(subject)) {
                // Fail closed: a client this gateway has never seen on config-service's list is not trusted yet.
                return revocations.refreshNow().flatMap(ok -> revocations.knowsSubject(subject)
                        ? forwardClient(exchange, chain, claims)
                        : reject(exchange, "API client '" + subject + "' is not on the gateway's list of registered "
                                + "clients yet (config-service unreadable, or the secret was issued seconds ago); retry shortly"));
            }
            return forwardClient(exchange, chain, claims);
        }
        Long stepUp = claims.extra().stepUpAtMillis();
        // Inject the verified actor; strip any client-supplied X-Actor first.
        ServerWebExchange mutated = exchange.mutate()
                .request(r -> r.headers(h -> {
                    h.remove("X-Actor");
                    h.set("X-Actor", subject);
                    if (stepUp != null) h.set(STEP_UP_HEADER, String.valueOf(stepUp));
                }))
                .build();
        return chain.filter(mutated);
    }

    /**
     * Theme R: an API client's request. Refused (401) when the client is barred (revoked, expired, retired, or a
     * token from before a secret rotation); refused (403) on a path that is not its own normal form, on any
     * internal-only path ({@link ApiClientScopes#INTERNAL_ONLY}), and on any method + path none of its scopes admit.
     * Otherwise forwarded as the client's SERVICE principal with its rate tier noted for the rate limiter.
     */
    private Mono<Void> forwardClient(ServerWebExchange exchange, GatewayFilterChain chain, SessionToken.Claims claims) {
        String subject = claims.subject();
        String barred = revocations.barredReason(subject, claims.issuedAtMillis());
        if (barred != null) return reject(exchange, "API client token refused: " + barred);
        ServerHttpRequest req = exchange.getRequest();
        String raw = req.getURI().getRawPath(), path = req.getURI().getPath();
        String method = req.getMethod() == null ? "" : req.getMethod().name();
        if (raw == null || !raw.equals(path) || !ApiClientScopes.isSafePath(raw)) {
            return respond(exchange, HttpStatus.FORBIDDEN, "Forbidden", "SCOPE_REFUSED: an API client's path must be "
                    + "plain (no escapes, ';' parameters, empty or dot segments)");
        }
        String internal = ApiClientScopes.internalFor(method, raw);
        if (internal != null) {
            return respond(exchange, HttpStatus.FORBIDDEN, "Forbidden", "SCOPE_REFUSED: " + method + " " + raw
                    + " is internal to the platform (" + internal + "); no API client reaches it whatever its scopes");
        }
        String admitted = ApiClientScopes.admitting(claims.extra().scopes(), method, raw);
        if (admitted == null) {
            return respond(exchange, HttpStatus.FORBIDDEN, "Forbidden", "SCOPE_REFUSED: " + method + " " + raw
                    + " is outside this API client's scopes");
        }
        String tier = claims.extra().tier();
        ServerWebExchange mutated = exchange.mutate()
                .request(r -> r.headers(h -> {
                    h.remove("X-Actor");
                    h.set("X-Actor", subject);
                }))
                .build();
        if (tier != null) mutated.getAttributes().put(RATE_TIER_ATTR, tier);
        return chain.filter(mutated);
    }

    /**
     * The paths that bypass this filter, matched EXACTLY on the path that is forwarded:
     *
     * <ul>
     *   <li>{@value #LOGIN_PATH} — login, which has no token yet;</li>
     *   <li>{@value #MODE_PATH} — the gateway's own mode endpoint (served by the gateway itself, so in
     *       practice no routed request carries it; listed so the rule states the whole open set);</li>
     *   <li>{@code GET} / {@code HEAD} of {@value #SECURITY_MODE_PATH} — the login screen reads it before
     *       anyone has a token;</li>
     *   <li>{@code GET} / {@code HEAD} of {@code /<route>/actuator/health} or
     *       {@code /<route>/actuator/info} — the probes the launchers, the compose health checks and the
     *       suites read. The gateway's OWN {@code /actuator/health} is served by the gateway's actuator,
     *       not routed, and never reaches this filter.</li>
     * </ul>
     *
     * <p>{@code /me} and {@code /whoami} deliberately flow THROUGH the filter so an invalid token is
     * rejected and a valid one drives the injected {@code X-Actor}.</p>
     *
     * <p>Nothing is open by prefix or fragment. The rule used to open ANY path containing an
     * {@code /actuator/} segment, so {@code POST /config/api/masters/actuator/bulk} — the master
     * engine's bulk upsert for a master type named "actuator" — passed an {@code ENFORCED} gateway
     * token-less with its client {@code X-Actor} intact and persisted PENDING masters under a forged
     * maker. A write to an actuator path is not open either: only the two reads above are.</p>
     *
     * <p>The match is on the RAW path, and only a raw path that is already its own decoded form is
     * considered: an escape ({@code %2F}, {@code %2e}), a {@code ;} path parameter, a backslash or a
     * dot-segment makes a path not open, whatever it decodes or normalises to. The path forwarded
     * downstream is the raw path ({@code StripPrefix} works on it), so what is opened is exactly what
     * the service receives. No legitimate login, mode or probe path carries any of those.</p>
     */
    static boolean isOpen(HttpMethod method, String rawPath, String decodedPath) {
        if (rawPath == null || decodedPath == null || !rawPath.equals(decodedPath)) return false;
        if (!SAFE_RAW_PATH.matcher(rawPath).matches() || hasDotSegment(rawPath)) return false;
        if (rawPath.equals(LOGIN_PATH) || rawPath.equals(MODE_PATH)) return true;
        return (HttpMethod.GET.equals(method) || HttpMethod.HEAD.equals(method))
                && (rawPath.equals(SECURITY_MODE_PATH) || OPEN_PROBE_PATH.matcher(rawPath).matches());
    }

    /** The revocation list's path, after decoding, dropping ;params and empty / {@code .} segments, case-insensitively. */
    static boolean isRevocationListPath(String decodedPath) {
        if (decodedPath == null) return false;
        StringBuilder norm = new StringBuilder();
        for (String seg : decodedPath.split("/")) {
            int semi = seg.indexOf(';');
            String s = (semi >= 0 ? seg.substring(0, semi) : seg).trim();
            if (s.isEmpty() || s.equals(".")) continue;
            norm.append('/').append(s.toLowerCase(java.util.Locale.ROOT));
        }
        String n = norm.toString();
        return n.equals("/config/api/auth/revocations") || n.startsWith("/config/api/auth/revocations/")
                || n.contains("/api/auth/revocations") && n.startsWith("/config/");
    }

    /** Theme R: config-service's side of the client-credentials grant, normalised like {@link #isRevocationListPath}. */
    static boolean isClientTokenGrantPath(String decodedPath) {
        if (decodedPath == null) return false;
        StringBuilder norm = new StringBuilder();
        for (String seg : decodedPath.split("/")) {
            int semi = seg.indexOf(';');
            String s = (semi >= 0 ? seg.substring(0, semi) : seg).trim();
            if (s.isEmpty() || s.equals(".")) continue;
            norm.append('/').append(s.toLowerCase(java.util.Locale.ROOT));
        }
        String n = norm.toString();
        return n.startsWith("/config/") && n.contains("/api/auth/client-token");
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

    /** U3a: the application page's prefix test: the exact path, or the path followed by '/'. */
    static boolean isPortalApplicationPath(String rawPath) {
        return rawPath != null && (rawPath.equals(PORTAL_APPLICATION_PREFIX)
                || rawPath.startsWith(PORTAL_APPLICATION_PREFIX + "/"));
    }

    /**
     * True when a portal-prefixed RAW path is already in normal form: unreserved characters only (so
     * no {@code %}-escape can smuggle a dot or a slash, no {@code ;} path parameter can make a
     * {@code ..;} segment, no backslash), and no segment after the prefix is empty, {@code .} or
     * {@code ..}. A trailing slash is allowed. Such a path is its own {@code URI.normalize()}, so
     * the path forwarded IS the normalised path.
     */
    static boolean isNormalPortalPath(String rawPath) {
        return isNormalPortalPath(rawPath, PORTAL_PREFIX, false);
    }

    /**
     * U3a: {@link #isNormalPortalPath(String)} for a given prefix. {@code exactAllowed}: nothing (or only '/') after the
     * prefix is normal — true for the application page, whose submit is the exact prefix; false for the RFI portal,
     * whose path always carries a token.
     */
    static boolean isNormalPortalPath(String rawPath, String prefix, boolean exactAllowed) {
        if (rawPath == null || !rawPath.startsWith(prefix) || !PORTAL_RAW_PATH.matcher(rawPath).matches()) return false;
        String rest = rawPath.substring(prefix.length());
        if (exactAllowed) {
            // The exact prefix, or the prefix and one '/', is normal; anything else continues after that '/'.
            if (rest.isEmpty() || rest.equals("/")) {
                return java.net.URI.create(rawPath).normalize().getRawPath().equals(rawPath);
            }
            if (!rest.startsWith("/")) return false;
            rest = rest.substring(1);
        }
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
