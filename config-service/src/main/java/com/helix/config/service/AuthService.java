package com.helix.config.service;

import com.helix.auth.SessionToken;
import com.helix.common.auth.AuthToken;
import com.helix.common.auth.PasswordHasher;
import com.helix.common.web.ApiException;
import com.helix.config.entity.AppUser;
import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.AppUserRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import com.helix.config.security.ClientOrigin;
import com.helix.config.security.LoginSecurityService;

import java.util.List;
import java.util.Map;

/**
 * Authentication authority. Verifies a username/password against the user store and
 * mints an HMAC bearer token whose subject is the user's {@code actorKey}. Roles are
 * NOT minted into the token — they resolve from the {@code ACTOR_ROLE} master at login
 * time (for the UI's convenience) and again at enforcement time in each service, so the
 * directory remains the single source of truth.
 */
@Service
public class AuthService {

    private final AppUserRepository users;
    private final MasterDataService masters;
    private final TokenRevocationService revocations;
    private final String secret;
    private final String issuer;
    private final String audience;
    private final long defaultTtlSeconds;
    private final LoginSecurityService loginSecurity;

    public AuthService(AppUserRepository users, MasterDataService masters, TokenRevocationService revocations,
                       LoginSecurityService loginSecurity,
                       @Value("${helix.auth.secret:helix-dev-secret-change-me}") String secret,
                       @Value("${helix.auth.issuer:" + SessionToken.DEFAULT_ISSUER + "}") String issuer,
                       @Value("${helix.auth.audience:" + SessionToken.DEFAULT_AUDIENCE + "}") String audience,
                       @Value("${helix.auth.token-ttl-seconds:28800}") long defaultTtlSeconds) {
        this.users = users;
        this.loginSecurity = loginSecurity;
        this.masters = masters;
        this.revocations = revocations;
        this.secret = secret;
        this.issuer = issuer;
        this.audience = audience;
        this.defaultTtlSeconds = defaultTtlSeconds;
    }

    public record LoginResult(String token, String actor, String displayName,
                              long expiresInSeconds, List<String> roles) {
    }

    /** {@link #login(String, String, Long, ClientOrigin)} with no recorded origin (in-process callers). */
    public LoginResult login(String username, String password, Long ttlSecondsOverride) {
        return login(username, password, ttlSecondsOverride, ClientOrigin.UNKNOWN);
    }

    /**
     * Verifies the credential through {@link LoginSecurityService#attempt} (failure count, lockout, a persisted
     * sign-in event with the source address and user agent — never the password or the token), then mints. The
     * refusal is the same whatever the cause. The session life is the request when shorter, capped by
     * {@code helix.auth.token-ttl-seconds} AND the governed {@code LOGIN_POLICY.maxSessionSeconds}.
     */
    public LoginResult login(String username, String password, Long ttlSecondsOverride, ClientOrigin origin) {
        LoginSecurityService.Attempt a = loginSecurity.attempt(username, password, origin, "LOGIN");
        if (!a.ok()) {
            throw ApiException.unauthorized(LoginSecurityService.REFUSAL);
        }
        AppUser u = a.user();
        if (com.helix.common.actor.PrincipalKind.byName(u.getActorKey()) != null) {
            // A person's session is never minted for a system / engine / API-client principal name.
            throw ApiException.unauthorized(LoginSecurityService.REFUSAL);
        }
        // A client may ask for a SHORTER session, never a longer one than the cap (review SEC-07: a revocation row and
        // the gateway's cache entry live as long as the token's exp; Theme R: the governed cap).
        long ttl = loginSecurity.sessionSeconds(ttlSecondsOverride, defaultTtlSeconds);
        String token = AuthToken.mint(secret, u.getActorKey(), ttl, issuer, audience);
        return new LoginResult(token, u.getActorKey(), u.getDisplayName(), ttl, rolesFor(u.getActorKey()));
    }

    /**
     * Step-up (Theme R): the signed-in person re-enters their password; the answer is a NEW session token for the
     * same person carrying {@code sua} (the re-authentication time), with the old token's remaining life (never
     * longer), and the old token is signed out. A wrong password counts toward the lockout like a sign-in. Refused
     * for an API client's token. With step-up OFF in LOGIN_POLICY it still works; nothing requires it.
     */
    public LoginResult stepUp(String token, String password, ClientOrigin origin) {
        SessionToken.Claims c = AuthToken.verify(secret, token, issuer, audience)
                .orElseThrow(() -> ApiException.unauthorized("Invalid or expired token"));
        if (revocations.isRevoked(c.tokenId())) throw ApiException.unauthorized("Token revoked: the session was signed out");
        if (c.isClient()) throw ApiException.forbiddenAutonomy("An API client's token cannot step up: re-authentication is a person's act");
        AppUser u = users.findAll().stream().filter(x -> x.getActorKey().equals(c.subject())).findFirst()
                .orElseThrow(() -> ApiException.unauthorized("No built-in sign-in for '" + c.subject() + "'"));
        LoginSecurityService.Attempt a = loginSecurity.attempt(u.getUsername(), password, origin, "STEP_UP");
        if (!a.ok()) throw ApiException.unauthorized(LoginSecurityService.REFUSAL);
        long remaining = Math.max(1, (c.expiresAtMillis() - System.currentTimeMillis()) / 1000);
        long ttl = Math.min(remaining, loginSecurity.sessionSeconds(null, defaultTtlSeconds));
        String fresh = SessionToken.mint(secret, c.subject(), ttl, issuer, audience,
                SessionToken.Extra.steppedUp(System.currentTimeMillis()));
        revocations.revoke(token, "system.config-service");
        return new LoginResult(fresh, c.subject(), u.getDisplayName(), ttl, rolesFor(c.subject()));
    }

    /** Echoes the verified token's claims plus the live role resolution for the subject. */
    @Transactional(readOnly = true)
    public Map<String, Object> me(String token) {
        SessionToken.Claims c = AuthToken.verify(secret, token, issuer, audience)
                .orElseThrow(() -> ApiException.unauthorized("Invalid or expired token"));
        if (revocations.isRevoked(c.tokenId())) throw ApiException.unauthorized("Token revoked: the session was signed out");
        Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("actor", c.subject());
        out.put("expiresAtMillis", c.expiresAtMillis());
        out.put("tokenId", c.tokenId());
        out.put("issuer", c.issuer());
        out.put("audience", c.audience());
        out.put("roles", rolesFor(c.subject()));
        out.put("principalKind", c.isClient() ? SessionToken.KIND_SERVICE : "HUMAN");
        if (c.isClient()) {
            out.put("scopes", c.extra().scopes());
            out.put("rateTier", c.extra().tier());
        }
        if (c.extra().stepUpAtMillis() != null) out.put("stepUpAtMillis", c.extra().stepUpAtMillis());
        return out;
    }

    @SuppressWarnings("unchecked")
    private List<String> rolesFor(String actorKey) {
        MasterRecord rec = masters.active("ACTOR_ROLE", actorKey);
        if (rec == null || rec.getPayload() == null) return List.of();
        Object roles = rec.getPayload().get("roles");
        return roles instanceof List<?> l ? (List<String>) l : List.of();
    }
}
