package com.helix.gateway;

import com.helix.auth.SessionToken;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Optional;

/**
 * {@code POST /auth/logout} — signs the presented session out (review SEC-07, 2026-12-13). Served by the
 * gateway itself, so the global filter does not see it; this endpoint does its own verification.
 *
 * <ul>
 *   <li>No bearer, or one that does not verify (signature, claims, issuer, audience, expiry), or one already
 *       signed out: {@code 401}.</li>
 *   <li>Otherwise config-service records the token's {@code jti} (it re-verifies the token with the same codec),
 *       this gateway adds it to its cache at once, and the answer is {@code 204}. Every later request with that
 *       token is 401 here, and on any other gateway instance from its next refresh.</li>
 *   <li>config-service refusing the token: {@code 401}; not answering or failing: {@code 502} — the session is
 *       NOT signed out, and the body says so (the UI still forgets the token locally).</li>
 *   <li>Under {@code oidc} / {@code ldap} the bearer is the identity provider's, not ours: {@code 409}
 *       ({@code LOGOUT_AT_IDENTITY_PROVIDER}).</li>
 * </ul>
 * <p>Works the same under PERMISSIVE and ENFORCED: a token is a token in either posture.</p>
 */
@RestController
public class GatewayLogoutController {

    private final String secret;
    private final String issuer;
    private final String audience;
    private final boolean resourceServerMode;
    private final RevocationCache revocations;

    public GatewayLogoutController(@Value("${helix.auth.secret:helix-dev-secret-change-me}") String secret,
                                   @Value("${helix.auth.issuer:" + SessionToken.DEFAULT_ISSUER + "}") String issuer,
                                   @Value("${helix.auth.audience:" + SessionToken.DEFAULT_AUDIENCE + "}") String audience,
                                   @Value("${helix.security.mode:none}") String securityMode,
                                   RevocationCache revocations) {
        this.secret = secret;
        this.issuer = issuer;
        this.audience = audience;
        this.resourceServerMode = "oidc".equalsIgnoreCase(securityMode) || "ldap".equalsIgnoreCase(securityMode);
        this.revocations = revocations;
    }

    @PostMapping("/auth/logout")
    public Mono<ResponseEntity<Map<String, Object>>> logout(
            @RequestHeader(value = "Authorization", required = false) String authz,
            org.springframework.web.server.ServerWebExchange exchange) {
        if (resourceServerMode) {
            return Mono.just(error(HttpStatus.CONFLICT, "LOGOUT_AT_IDENTITY_PROVIDER: under oidc / ldap the session"
                    + " belongs to the identity provider; sign out there"));
        }
        if (authz == null || !authz.startsWith("Bearer ")) {
            return Mono.just(error(HttpStatus.UNAUTHORIZED, "Authentication required: present the bearer token to sign out"));
        }
        String token = authz.substring("Bearer ".length()).trim();
        Optional<SessionToken.Claims> claims = SessionToken.verify(secret, token, issuer, audience);
        if (claims.isEmpty()) return Mono.just(error(HttpStatus.UNAUTHORIZED, "Invalid or expired token"));
        SessionToken.Claims c = claims.get();
        if (revocations.isRevoked(c.tokenId())) {
            return Mono.just(error(HttpStatus.UNAUTHORIZED, "Token revoked: the session was already signed out"));
        }
        String ua = exchange.getRequest().getHeaders().getFirst(org.springframework.http.HttpHeaders.USER_AGENT);
        return revocations.record(token, GatewayTokenController.address(exchange.getRequest()), ua).map(r -> {
            if (r.ok()) {
                revocations.add(c.tokenId(), c.expiresAtMillis());
                return ResponseEntity.noContent().<Map<String, Object>>build();
            }
            if (r.status() != null && r.status() == 401) {
                return error(HttpStatus.UNAUTHORIZED, "config-service refused the token: it is not a live session");
            }
            return error(HttpStatus.BAD_GATEWAY, "The session was NOT signed out: config-service "
                    + (r.status() == null ? "did not answer (" + r.error() + ")" : "answered HTTP " + r.status())
                    + ". Retry the logout.");
        });
    }

    private static ResponseEntity<Map<String, Object>> error(HttpStatus status, String message) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("status", status.value());
        body.put("error", status.getReasonPhrase());
        body.put("message", message);
        return ResponseEntity.status(status).body(body);
    }
}
