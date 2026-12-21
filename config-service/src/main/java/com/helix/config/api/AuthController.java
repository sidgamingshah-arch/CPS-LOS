package com.helix.config.api;

import com.helix.common.web.ApiException;
import com.helix.config.service.AuthService;
import com.helix.config.service.AuthService.LoginResult;
import com.helix.config.service.TokenRevocationService;
import jakarta.validation.constraints.NotBlank;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Authentication API. {@code /login} mints a bearer token; {@code /me} echoes the
 * verified claims; {@code /whoami} returns the X-Actor the gateway injected (the proof
 * that a verified token, not a client-supplied header, drove the identity);
 * {@code /revocations} is the SERVICE-only signed-out list behind the gateway's logout.
 */
@RestController
@RequestMapping("/api/auth")
public class AuthController {

    private final AuthService auth;
    private final TokenRevocationService revocations;

    public AuthController(AuthService auth, TokenRevocationService revocations) {
        this.auth = auth;
        this.revocations = revocations;
    }

    public record RevokeRequest(String token) {
    }

    /**
     * SERVICE-only (the gateway, {@code helix.auth.revocation.writers}): records the presented token's
     * {@code jti} as signed out. The gateway refuses this path to clients and calls config-service directly
     * from its {@code POST /auth/logout}. The token is verified here with the shared codec, so only a token
     * the caller actually holds can be revoked. 401 when the token is not a live session of this platform.
     */
    @PostMapping("/revocations")
    public Map<String, Object> revoke(@RequestBody(required = false) RevokeRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        String a = revocations.requireWriter(actor);
        if (req == null || req.token() == null || req.token().isBlank()) {
            throw ApiException.badRequest("token is required");
        }
        return revocations.revoke(req.token().trim(), a);
    }

    /** SERVICE-only: every revocation not yet past its token's expiry — the gateway's cache is replaced by it. */
    @GetMapping("/revocations")
    public Map<String, Object> revocations(@RequestHeader(value = "X-Actor", required = false) String actor) {
        revocations.requireWriter(actor);
        return revocations.active();
    }

    public record LoginRequest(@NotBlank String username, @NotBlank String password, Long ttlSeconds) {
    }

    @PostMapping("/login")
    public LoginResult login(@RequestBody LoginRequest req) {
        return auth.login(req.username(), req.password(), req.ttlSeconds());
    }

    @GetMapping("/me")
    public Map<String, Object> me(@RequestHeader(value = "Authorization", required = false) String authz) {
        if (authz == null || !authz.startsWith("Bearer ")) {
            throw ApiException.unauthorized("Missing bearer token");
        }
        return auth.me(authz.substring("Bearer ".length()).trim());
    }

    /**
     * Returns the effective actor as seen by this service — i.e. the {@code X-Actor}
     * the gateway injected from the verified token (it strips any client-supplied one
     * when a token is present). With no token, in permissive mode, it echoes whatever
     * actor the caller passed. The single clearest spoof-prevention assertion.
     */
    @GetMapping("/whoami")
    public Map<String, Object> whoami(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return Map.of("actor", actor == null ? "" : actor);
    }
}
