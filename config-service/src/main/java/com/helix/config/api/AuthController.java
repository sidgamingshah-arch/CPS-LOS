package com.helix.config.api;

import com.helix.common.web.ApiException;
import com.helix.config.service.AuthService;
import com.helix.config.service.AuthService.LoginResult;
import com.helix.config.service.TokenRevocationService;
import com.helix.config.security.ApiClientService;
import com.helix.config.security.ClientOrigin;
import com.helix.config.security.LoginSecurityService;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.validation.constraints.NotBlank;
import org.springframework.http.CacheControl;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.RequestParam;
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
    private final LoginSecurityService loginSecurity;
    private final ApiClientService apiClients;

    public AuthController(AuthService auth, TokenRevocationService revocations, LoginSecurityService loginSecurity,
                          ApiClientService apiClients) {
        this.auth = auth;
        this.revocations = revocations;
        this.loginSecurity = loginSecurity;
        this.apiClients = apiClients;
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
                                      @RequestHeader(value = "X-Actor", required = false) String actor,
                                      HttpServletRequest http) {
        String a = revocations.requireWriter(actor);
        if (req == null || req.token() == null || req.token().isBlank()) {
            throw ApiException.badRequest("token is required");
        }
        Map<String, Object> out = revocations.revoke(req.token().trim(), a);
        if (Boolean.TRUE.equals(out.get("created"))) {
            // Theme R: the logout as a sign-in event (who and from where; never the token or its id).
            String subject = String.valueOf(out.get("subject"));
            boolean client = com.helix.common.actor.PrincipalKind.isApiClient(subject);
            loginSecurity.record("LOGOUT", null, subject,
                    client ? subject.substring(com.helix.common.actor.PrincipalKind.API_CLIENT_PREFIX.length()) : null,
                    "OK", ClientOrigin.of(http));
        }
        return out;
    }

    /** SERVICE-only: every revocation not yet past its token's expiry — the gateway's cache is replaced by it. */
    @GetMapping("/revocations")
    public Map<String, Object> revocations(@RequestHeader(value = "X-Actor", required = false) String actor) {
        revocations.requireWriter(actor);
        Map<String, Object> out = new java.util.LinkedHashMap<>(revocations.active());
        // Theme R: every API client whose tokens minted before notBeforeMillis are refused (revoked / expired /
        // retired: all of them; a rotated secret: those minted under the old one).
        out.put("barredSubjects", apiClients.barred());
        return out;
    }

    public record ClientTokenRequest(String clientId, String clientSecret, java.util.List<String> scopes) {
    }

    /**
     * SERVICE-only (the gateway): the client-credentials grant behind the gateway's {@code POST /auth/token}. 200
     * with the token, or 400 / 401 with an OAuth2 error. The gateway blocks this path to clients.
     */
    @PostMapping("/client-token")
    public ResponseEntity<Map<String, Object>> clientToken(@RequestBody(required = false) ClientTokenRequest req,
                                                           @RequestHeader(value = "X-Actor", required = false) String actor,
                                                           HttpServletRequest http) {
        revocations.requireWriter(actor);
        ApiClientService.Grant g = apiClients.token(req == null ? null : req.clientId(),
                req == null ? null : req.clientSecret(), req == null ? null : req.scopes(), ClientOrigin.of(http));
        Map<String, Object> body = new java.util.LinkedHashMap<>();
        if (g.ok()) {
            body.put("access_token", g.accessToken());
            body.put("token_type", "Bearer");
            body.put("expires_in", g.expiresIn());
            body.put("scope", g.scopes());
            return ResponseEntity.ok().cacheControl(CacheControl.noStore()).body(body);
        }
        body.put("error", g.error());
        body.put("error_description", g.description());
        return ResponseEntity.status("invalid_scope".equals(g.error()) ? 400 : 401).cacheControl(CacheControl.noStore()).body(body);
    }

    public record StepUpRequest(String password) {
    }

    /** Theme R step-up: re-enter the password; a fresh token carrying the re-authentication time. */
    @PostMapping("/step-up")
    public ResponseEntity<LoginResult> stepUp(@RequestHeader(value = "Authorization", required = false) String authz,
                                              @RequestBody(required = false) StepUpRequest req, HttpServletRequest http) {
        if (authz == null || !authz.startsWith("Bearer ")) throw ApiException.unauthorized("Missing bearer token");
        if (req == null || req.password() == null || req.password().isEmpty()) throw ApiException.badRequest("password is required");
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .body(auth.stepUp(authz.substring("Bearer ".length()).trim(), req.password(), ClientOrigin.of(http)));
    }

    public record PasswordChangeRequest(String currentPassword, String newPassword) {
    }

    /**
     * U4 lane d: the signed-in person sets their own password (the initial credential a joiner was given, or any other).
     * A fresh session token under the normal cap; the presented token and every other registered session are revoked.
     */
    @PostMapping("/password")
    public ResponseEntity<LoginResult> changePassword(@RequestHeader(value = "Authorization", required = false) String authz,
                                                      @RequestBody(required = false) PasswordChangeRequest req,
                                                      HttpServletRequest http) {
        if (authz == null || !authz.startsWith("Bearer ")) throw ApiException.unauthorized("Missing bearer token");
        if (req == null) throw ApiException.badRequest("currentPassword and newPassword are required");
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .body(auth.changePassword(authz.substring("Bearer ".length()).trim(), req.currentPassword(),
                        req.newPassword(), ClientOrigin.of(http)));
    }

    /** The sign-in policy in force (lockout, session cap, client token life, step-up), its source, and whether the
     *  per-address throttle exempts a loopback source the gateway reports (a boot switch, not part of the policy). */
    @GetMapping("/policy")
    public Map<String, Object> policy() {
        return loginSecurity.policyView();
    }

    /** Sign-in lockouts (access-report-read). */
    @GetMapping("/lockouts")
    public Map<String, Object> lockouts(@RequestHeader(value = "X-Actor", required = false) String actor) {
        return loginSecurity.lockoutsView(actor);
    }

    public record UnlockRequest(String reason) {
    }

    /** Lifts a lock: a person holding login-unlock, not on their own account, with a reason. */
    @PostMapping("/lockouts/{username}/unlock")
    public Map<String, Object> unlock(@PathVariable String username, @RequestBody(required = false) UnlockRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor,
                                      HttpServletRequest http) {
        return loginSecurity.unlock(username, actor, req == null ? null : req.reason(), ClientOrigin.of(http));
    }

    /** Sign-in events, newest first (access-report-read); filter by one of username / actor / clientId / type. */
    @GetMapping("/login-events")
    public java.util.List<Map<String, Object>> loginEvents(@RequestHeader(value = "X-Actor", required = false) String actor,
                                                           @RequestParam(required = false) String username,
                                                           @RequestParam(name = "actor", required = false) String actorKey,
                                                           @RequestParam(required = false) String clientId,
                                                           @RequestParam(required = false) String type,
                                                           @RequestParam(required = false) Integer limit) {
        return loginSecurity.eventsView(actor, username, actorKey, clientId, type, limit);
    }

    public record LoginRequest(@NotBlank String username, @NotBlank String password, Long ttlSeconds) {
    }

    @PostMapping("/login")
    public ResponseEntity<LoginResult> login(@RequestBody LoginRequest req, HttpServletRequest http) {
        return ResponseEntity.ok().cacheControl(CacheControl.noStore())
                .body(auth.login(req.username(), req.password(), req.ttlSeconds(), ClientOrigin.of(http)));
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
