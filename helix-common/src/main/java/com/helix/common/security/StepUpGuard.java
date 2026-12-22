package com.helix.common.security;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.http.HelixRestClients;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import jakarta.servlet.http.HttpServletRequest;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.Authentication;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationToken;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

import java.time.Instant;
import java.util.Collection;
import java.util.Map;

/**
 * Step-up for sensitive acts (Theme R, 2026-12-22): when the governed {@link LoginPolicy} enables it, every
 * ProtectedAction it lists needs the person to have re-authenticated within {@code stepUp.maxAgeSeconds}. Called by
 * {@code ActorDirectory.require} before the role check, so it covers every hard-gated act a service resolves through
 * the directory. OFF as shipped.
 *
 * <h2>Where the proof comes from</h2>
 * <ul>
 *   <li><b>Built-in sign-in.</b> {@code POST /config/api/auth/step-up} (the password again) answers a token carrying
 *       {@code sua}; the gateway forwards a verified token's {@code sua} as {@value #HEADER} and drops any value a
 *       caller sent.</li>
 *   <li><b>Identity provider (oidc) — the documented hook.</b> The validated JWT's {@code acr} is one of
 *       {@code stepUp.oidcAcrValues}, or its {@code amr} holds one of {@code stepUp.oidcAmrValues}, AND its
 *       {@code auth_time} is within {@code maxAgeSeconds}. The provider's own step-up flow (e.g. an
 *       {@code acr_values} / {@code max_age} authorisation request) produces that token; Helix only reads it.</li>
 * </ul>
 *
 * <p>A SERVICE / AI principal is not asked (the action's own person-only rule refuses it). The policy is read from
 * config-service's LOGIN_POLICY master and cached {@code helix.auth.step-up.policy-ttl-seconds} (default 15). When it
 * cannot be read, the last policy read applies; before any read succeeds the shipped policy (OFF) applies — listed as
 * an open question in the Theme R handoff.</p>
 */
@Component
@ConditionalOnProperty(name = "helix.config-service.base-url")
public class StepUpGuard {

    public static final String HEADER = "X-Helix-Step-Up-At";
    private static final Logger log = LoggerFactory.getLogger(StepUpGuard.class);

    private final RestClient client;
    private final long ttlMillis;
    private volatile LoginPolicy cached;
    private volatile long cachedAt;

    public StepUpGuard(@Value("${helix.config-service.base-url}") String baseUrl,
                       @Value("${helix.auth.step-up.policy-ttl-seconds:15}") long ttlSeconds) {
        this.client = HelixRestClients.named("common.step-up-policy")
                .defaults(java.time.Duration.ofSeconds(2), java.time.Duration.ofSeconds(3))
                .build(baseUrl);
        this.ttlMillis = Math.max(1, ttlSeconds) * 1000L;
    }

    /** 403 {@code STEP_UP_REQUIRED} when the policy lists this action and no recent re-authentication is shown. */
    public void check(String actor, ProtectedAction action) {
        if (action == null || PrincipalKind.byName(actor) != null) return;
        enforce(policy(), action);
    }

    /**
     * The step-up rule itself, for a caller that already holds the policy (config-service resolves its own access
     * acts in-process from its LOGIN_POLICY record, with no HTTP read). 403 {@code STEP_UP_REQUIRED} unless shown.
     */
    public static void enforce(LoginPolicy pol, ProtectedAction action) {
        if (pol == null || !pol.stepUp().requires(action)) return;
        long maxAgeMs = pol.stepUp().maxAgeSeconds() * 1000L;
        long now = System.currentTimeMillis();
        Long at = builtInStepUpAt();
        if (at != null && at <= now + 120_000 && now - at <= maxAgeMs) return;
        if (identityProviderSatisfies(pol.stepUp(), now, maxAgeMs)) return;
        throw new ApiException(HttpStatus.FORBIDDEN, "STEP_UP_REQUIRED: " + action.key() + " is a sensitive act that "
                + "needs a re-authentication within the last " + pol.stepUp().maxAgeSeconds() + " seconds ("
                + pol.source() + "). Re-enter your password (POST /config/api/auth/step-up) or re-authenticate at "
                + "the identity provider, then retry.");
    }

    /** The policy in force: cached, re-read after the TTL; the last read on a failure; the shipped one before any. */
    public LoginPolicy policy() {
        long now = System.currentTimeMillis();
        LoginPolicy p = cached;
        if (p != null && now - cachedAt < ttlMillis) return p;
        try {
            Map<String, Object> rec = client.get().uri("/api/masters/{t}/{k}", LoginPolicy.TYPE, LoginPolicy.KEY)
                    .retrieve().body(new ParameterizedTypeReference<Map<String, Object>>() { });
            LoginPolicy read = LoginPolicy.builtIn();
            if (rec != null && rec.get("payload") instanceof Map<?, ?> payload) {
                @SuppressWarnings("unchecked") Map<String, Object> pm = (Map<String, Object>) payload;
                read = LoginPolicy.from(LoginPolicy.KEY, pm, "MASTER " + LoginPolicy.TYPE + "/" + LoginPolicy.KEY
                        + " v" + rec.get("version"));
            }
            cached = read;
            cachedAt = now;
            return read;
        } catch (Exception e) {
            log.warn("LOGIN_POLICY unreadable ({}); step-up applies the {} policy", e.toString(),
                    p != null ? "last-read" : "shipped (OFF)");
            return p != null ? p : LoginPolicy.builtIn();
        }
    }

    /** Test / suite support: forget the cached policy so the next check re-reads it. */
    public void invalidate() {
        cached = null;
    }

    private static Long builtInStepUpAt() {
        if (!(RequestContextHolder.getRequestAttributes() instanceof ServletRequestAttributes attrs)) return null;
        HttpServletRequest req = attrs.getRequest();
        String v = req.getHeader(HEADER);
        if (v == null || v.isBlank()) return null;
        try {
            return Long.parseLong(v.strip());
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static boolean identityProviderSatisfies(LoginPolicy.StepUp s, long now, long maxAgeMs) {
        Authentication auth = SecurityContextHolder.getContext().getAuthentication();
        if (!(auth instanceof JwtAuthenticationToken jwt)) return false;
        Map<String, Object> claims = jwt.getToken().getClaims();
        boolean strong = false;
        Object acr = claims.get("acr");
        if (acr != null && s.oidcAcrValues().contains(String.valueOf(acr))) strong = true;
        Object amr = claims.get("amr");
        if (!strong && amr instanceof Collection<?> methods) {
            for (Object m : methods) if (m != null && s.oidcAmrValues().contains(String.valueOf(m))) strong = true;
        }
        if (!strong) return false;
        Object authTime = claims.get("auth_time");
        long at;
        if (authTime instanceof Instant i) at = i.toEpochMilli();
        else if (authTime instanceof Number n) at = n.longValue() * 1000L;
        else return false;
        return now - at <= maxAgeMs && at <= now + 120_000;
    }
}
