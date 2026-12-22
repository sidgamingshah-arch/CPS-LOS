package com.helix.common.security;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.http.HelixRestClients;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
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
 *
 * <h2>Who runs it (every gate of a listable action must)</h2>
 * <ul>
 *   <li>{@code ActorDirectory.require} and {@code ActorDirectory.requireRecognised} run it through
 *       {@code ActorDirectory.requireStepUp}, which also skips a principal the directory DECLARES SERVICE or AI_AGENT
 *       (the Power BI reader, say) — step-up is a person's re-authentication;</li>
 *   <li>a gate that resolves an action's roles another way ({@code rolesFor} + {@code allowedRolesFor}, a pinned
 *       directory answer, an in-process role read) calls {@code ActorDirectory.requireStepUp} itself, or
 *       {@link #enforce} with its in-process policy (config-service);</li>
 *   <li>an action whose gate cannot ask a person for a re-authentication is in
 *       {@link LoginPolicy#NOT_STEP_UP_ENFORCED}, so the LOGIN_POLICY validator refuses a policy that lists it.</li>
 * </ul>
 * <p>A hop that carries the person's own X-Actor to another service's gate for the same act (decision-service's CAD
 * limit release into limit-service, a committee vote into the workflow engine, the API-usage fan-out) forwards the
 * proof with {@link #propagate}; without it the downstream gate would refuse a person who did re-authenticate.</p>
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

    /**
     * 403 {@code STEP_UP_REQUIRED} when the policy lists this action and no recent re-authentication is shown. Skips
     * only a principal the NAME rule makes a service; {@code ActorDirectory.requireStepUp} also skips a DECLARED
     * service / AI principal and is what the gates call.
     */
    public void check(String actor, ProtectedAction action) {
        if (action == null || PrincipalKind.byName(actor) != null) return;
        enforce(policy(), action);
    }

    /** Whether the policy in force lists this action (a cached read; false when step-up is off). */
    public boolean requires(ProtectedAction action) {
        return action != null && policy().stepUp().requires(action);
    }

    /**
     * The refusal {@link #enforce} throws: an ordinary 403 {@link ApiException} (the response is unchanged), typed so a
     * gate that tries a second door after a role refusal (the workflow engine's routed-owner door) can tell "this
     * person must re-authenticate" from "this person lacks the role" and never admits the former by another door.
     */
    public static final class StepUpRequired extends ApiException {
        public StepUpRequired(String message) {
            super(HttpStatus.FORBIDDEN, message);
        }
    }

    /** The re-authentication time the gateway forwarded on the CURRENT request, or null (none, or no request). */
    public static String currentProof() {
        if (!(RequestContextHolder.getRequestAttributes() instanceof ServletRequestAttributes attrs)) return null;
        String v = attrs.getRequest().getHeader(HEADER);
        return v == null || v.isBlank() ? null : v.strip();
    }

    /**
     * Forwards the current request's step-up proof on an outbound call made AS THE SAME PERSON to another service's
     * gate for the same act. Only what this request carried is forwarded (the gateway sets it from a verified token
     * and strips a caller's copy); nothing is minted here. A no-op when the request carried none.
     */
    public static void propagate(org.springframework.http.HttpHeaders headers) {
        propagate(headers, currentProof());
    }

    /** {@link #propagate(org.springframework.http.HttpHeaders)} with a proof read earlier on the request thread. */
    public static void propagate(org.springframework.http.HttpHeaders headers, String proof) {
        if (headers != null && proof != null && !proof.isBlank()) headers.set(HEADER, proof);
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
        throw new StepUpRequired("STEP_UP_REQUIRED: " + action.key() + " is a sensitive act that "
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
        String v = currentProof();
        if (v == null) return null;
        try {
            return Long.parseLong(v);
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
