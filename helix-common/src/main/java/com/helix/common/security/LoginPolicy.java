package com.helix.common.security;

import com.helix.common.rbac.ProtectedAction;

import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * The governed built-in sign-in policy (Theme R, 2026-12-22): master {@code LOGIN_POLICY}, ONE record keyed
 * {@value #KEY}, maker-checker by two access administrators. ONE schema: config-service's validator, its login
 * path and every service's {@link StepUpGuard} read it through this class.
 *
 * <pre>
 * { "maxFailures": 5, "windowMinutes": 15, "autoUnlockMinutes": 0,
 *   "maxSessionSeconds": 28800, "clientTokenSeconds": 900,
 *   "stepUp": { "enabled": false, "actions": [], "maxAgeSeconds": 300,
 *               "oidcAcrValues": [], "oidcAmrValues": ["mfa"] } }
 * </pre>
 *
 * <ul>
 *   <li>{@code maxFailures} failed sign-ins within {@code windowMinutes} lock the account. {@code autoUnlockMinutes}
 *       0 (shipped) means the lock lasts until an access administrator lifts it.</li>
 *   <li>{@code maxSessionSeconds} caps every session token's life, whatever a client asks and whatever
 *       {@code helix.auth.token-ttl-seconds} says; {@value #HARD_MAX_SESSION_SECONDS} is the ceiling no record
 *       may exceed.</li>
 *   <li>{@code clientTokenSeconds} caps an API client's token (client credentials).</li>
 *   <li>{@code maxFailuresPerAddress} (optional, default {@value #DEFAULT_MAX_FAILURES_PER_ADDRESS}): that many failed
 *       sign-ins from one source address within {@code windowMinutes}, across any accounts, refuse further attempts
 *       from it with the same words as any refusal and WITHOUT counting against the account, so one source cannot
 *       lock every account out.</li>
 *   <li>{@code stepUp}: when enabled, each listed ProtectedAction needs a re-authentication no older than
 *       {@code maxAgeSeconds} (built-in sign-in: {@code POST /config/api/auth/step-up}; identity provider: a token
 *       whose {@code acr} is one of {@code oidcAcrValues} or whose {@code amr} holds one of {@code oidcAmrValues},
 *       with an {@code auth_time} that recent). OFF as shipped.</li>
 * </ul>
 * <p>With no ACTIVE record the built-in defaults below apply, labelled {@code BUILT_IN_DEFAULT}.</p>
 */
public record LoginPolicy(int maxFailures, int windowMinutes, int autoUnlockMinutes, long maxSessionSeconds,
                          long clientTokenSeconds, int maxFailuresPerAddress, StepUp stepUp, String source) {

    public static final String TYPE = "LOGIN_POLICY";
    public static final String KEY = "DEFAULT";
    /** No session token lives longer than this (12 hours), whatever the record says. */
    public static final long HARD_MAX_SESSION_SECONDS = 43_200;
    public static final String BUILT_IN_DEFAULT = "BUILT_IN_DEFAULT";
    /** Failed sign-ins from one source address within the window before that address is throttled (any account). */
    public static final int DEFAULT_MAX_FAILURES_PER_ADDRESS = 20;

    /** Step-up for sensitive acts. */
    public record StepUp(boolean enabled, List<String> actions, long maxAgeSeconds, List<String> oidcAcrValues,
                         List<String> oidcAmrValues) {
        public StepUp {
            actions = actions == null ? List.of() : List.copyOf(actions);
            oidcAcrValues = oidcAcrValues == null ? List.of() : List.copyOf(oidcAcrValues);
            oidcAmrValues = oidcAmrValues == null ? List.of() : List.copyOf(oidcAmrValues);
        }

        public boolean requires(ProtectedAction action) {
            return enabled && action != null && actions.contains(action.key());
        }
    }

    /** The shipped values (and the seed). */
    public static LoginPolicy builtIn() {
        return new LoginPolicy(5, 15, 0, 28_800, 900, DEFAULT_MAX_FAILURES_PER_ADDRESS,
                new StepUp(false, List.of(), 300, List.of(), List.of("mfa")), BUILT_IN_DEFAULT);
    }

    /** The seeded payload: the built-in values, so the Masters screen shows what applies. */
    public static Map<String, Object> seedPayload() {
        Map<String, Object> step = new java.util.LinkedHashMap<>();
        step.put("enabled", false);
        step.put("actions", List.of());
        step.put("maxAgeSeconds", 300);
        step.put("oidcAcrValues", List.of());
        step.put("oidcAmrValues", List.of("mfa"));
        Map<String, Object> p = new java.util.LinkedHashMap<>();
        p.put("maxFailures", 5);
        p.put("windowMinutes", 15);
        p.put("autoUnlockMinutes", 0);
        p.put("maxSessionSeconds", 28_800);
        p.put("clientTokenSeconds", 900);
        p.put("maxFailuresPerAddress", DEFAULT_MAX_FAILURES_PER_ADDRESS);
        p.put("stepUp", step);
        return p;
    }

    /**
     * Protected actions whose gate cannot ask a person for a re-authentication, each with the reason, so the policy may
     * not list them (listing one would promise a protection that is not enforced). Every OTHER action's gates run the
     * step-up check: {@code ActorDirectory.require} / {@code requireRecognised} / {@code requireStepUp}, or
     * {@link StepUpGuard#enforce} in config-service's in-process access gates. A helix-common gate also runs in
     * config-service, which has NO directory: its directory-absent branch must enforce
     * {@code InProcessRoles.stepUpPolicy()} too (API usage, the integrity disposition), never just return. A NEW gate
     * that resolves an action's roles another way must call {@code ActorDirectory.requireStepUp}, or its action goes
     * here.
     */
    public static final Map<String, String> NOT_STEP_UP_ENFORCED_REASONS = Map.of(
            ProtectedAction.RULEPACK_SIGNOFF_POLICY.key(),
            "it is decided in-process by config-service's rule-pack sign-off, which cannot ask for a step-up yet",
            ProtectedAction.RULEPACK_SIGNOFF_MODEL_RISK.key(),
            "it is decided in-process by config-service's rule-pack sign-off, which cannot ask for a step-up yet",
            ProtectedAction.APPLICATION_LIFECYCLE.key(),
            "it is a service-only door that no person holds, so there is no person to re-authenticate");

    /** The keys of {@link #NOT_STEP_UP_ENFORCED_REASONS}. */
    public static final Set<String> NOT_STEP_UP_ENFORCED = Set.copyOf(NOT_STEP_UP_ENFORCED_REASONS.keySet());

    private static final Set<String> TOP = Set.of("maxFailures", "windowMinutes", "autoUnlockMinutes",
            "maxSessionSeconds", "clientTokenSeconds", "maxFailuresPerAddress", "stepUp");
    private static final Set<String> STEP = Set.of("enabled", "actions", "maxAgeSeconds", "oidcAcrValues", "oidcAmrValues");

    /** Every problem with a payload, in plain words; empty when it is a usable policy. */
    public static List<String> problems(String recordKey, Map<String, Object> p) {
        List<String> out = new ArrayList<>();
        if (!KEY.equals(recordKey)) out.add("the one LOGIN_POLICY record is keyed " + KEY + " (was '" + recordKey + "')");
        if (p == null) {
            out.add("the payload is empty");
            return out;
        }
        for (String k : p.keySet()) if (!TOP.contains(k)) out.add("'" + k + "' is not a LOGIN_POLICY field");
        intIn(p, "maxFailures", 3, 20, out);
        intIn(p, "windowMinutes", 1, 1440, out);
        intIn(p, "autoUnlockMinutes", 0, 1440, out);
        intIn(p, "maxSessionSeconds", 300, HARD_MAX_SESSION_SECONDS, out);
        intIn(p, "clientTokenSeconds", 60, 3600, out);
        // optional (records saved before it existed read the default)
        if (p.containsKey("maxFailuresPerAddress")) intIn(p, "maxFailuresPerAddress", 5, 1000, out);
        Object s = p.get("stepUp");
        if (!(s instanceof Map<?, ?> step)) {
            out.add("'stepUp' is required: {enabled, actions, maxAgeSeconds, oidcAcrValues, oidcAmrValues}");
            return out;
        }
        for (Object k : step.keySet()) if (!STEP.contains(String.valueOf(k))) out.add("'stepUp." + k + "' is not a step-up field");
        if (!(step.get("enabled") instanceof Boolean)) out.add("'stepUp.enabled' must be true or false");
        @SuppressWarnings("unchecked") Map<String, Object> sm = (Map<String, Object>) step;
        intIn(sm, "maxAgeSeconds", 60, 3600, out, "stepUp.");
        List<String> actions = strings(step.get("actions"), "stepUp.actions", out);
        Set<String> known = new LinkedHashSet<>();
        for (ProtectedAction a : ProtectedAction.values()) known.add(a.key());
        for (String a : actions) if (!known.contains(a)) out.add("'" + a + "' in stepUp.actions is not a protected action");
        for (String a : actions) if (NOT_STEP_UP_ENFORCED.contains(a)) {
            out.add("'" + a + "' in stepUp.actions cannot ask for a re-authentication (" + NOT_STEP_UP_ENFORCED_REASONS.get(a)
                    + "): listing it would promise a protection that is not enforced");
        }
        if (Boolean.TRUE.equals(step.get("enabled")) && actions.isEmpty()) {
            out.add("step-up enabled with no actions protects nothing: list the protected actions, or leave it off");
        }
        strings(step.get("oidcAcrValues"), "stepUp.oidcAcrValues", out);
        strings(step.get("oidcAmrValues"), "stepUp.oidcAmrValues", out);
        return out;
    }

    /** Reads a validated payload; the built-in policy when it is absent or unusable. */
    public static LoginPolicy from(String recordKey, Map<String, Object> p, String source) {
        if (p == null || !problems(recordKey, p).isEmpty()) return builtIn();
        @SuppressWarnings("unchecked") Map<String, Object> s = (Map<String, Object>) p.get("stepUp");
        StepUp step = new StepUp(Boolean.TRUE.equals(s.get("enabled")), strings(s.get("actions"), "", new ArrayList<>()),
                ((Number) s.get("maxAgeSeconds")).longValue(), strings(s.get("oidcAcrValues"), "", new ArrayList<>()),
                strings(s.get("oidcAmrValues"), "", new ArrayList<>()));
        return new LoginPolicy(((Number) p.get("maxFailures")).intValue(), ((Number) p.get("windowMinutes")).intValue(),
                ((Number) p.get("autoUnlockMinutes")).intValue(), ((Number) p.get("maxSessionSeconds")).longValue(),
                ((Number) p.get("clientTokenSeconds")).longValue(),
                p.get("maxFailuresPerAddress") instanceof Number n ? n.intValue() : DEFAULT_MAX_FAILURES_PER_ADDRESS,
                step, source);
    }

    /** The plain view an endpoint returns. */
    public Map<String, Object> view() {
        Map<String, Object> m = new java.util.LinkedHashMap<>();
        m.put("source", source);
        m.put("maxFailures", maxFailures);
        m.put("windowMinutes", windowMinutes);
        m.put("autoUnlockMinutes", autoUnlockMinutes);
        m.put("maxSessionSeconds", maxSessionSeconds);
        m.put("hardMaxSessionSeconds", HARD_MAX_SESSION_SECONDS);
        m.put("clientTokenSeconds", clientTokenSeconds);
        m.put("maxFailuresPerAddress", maxFailuresPerAddress);
        Map<String, Object> s = new java.util.LinkedHashMap<>();
        s.put("enabled", stepUp.enabled());
        s.put("actions", stepUp.actions());
        s.put("maxAgeSeconds", stepUp.maxAgeSeconds());
        s.put("oidcAcrValues", stepUp.oidcAcrValues());
        s.put("oidcAmrValues", stepUp.oidcAmrValues());
        m.put("stepUp", s);
        return m;
    }

    private static void intIn(Map<String, Object> p, String k, long lo, long hi, List<String> out) {
        intIn(p, k, lo, hi, out, "");
    }

    private static void intIn(Map<String, Object> p, String k, long lo, long hi, List<String> out, String prefix) {
        Object v = p.get(k);
        if (!(v instanceof Number n) || n.doubleValue() != Math.rint(n.doubleValue())) {
            out.add("'" + prefix + k + "' must be a whole number from " + lo + " to " + hi);
            return;
        }
        if (n.longValue() < lo || n.longValue() > hi) out.add("'" + prefix + k + "' must be from " + lo + " to " + hi + " (was " + n.longValue() + ")");
    }

    private static List<String> strings(Object v, String name, List<String> out) {
        List<String> l = new ArrayList<>();
        if (v == null) return l;
        if (!(v instanceof List<?> list)) {
            out.add("'" + name + "' must be a list of text values");
            return l;
        }
        for (Object o : list) {
            if (!(o instanceof String s) || s.isBlank()) out.add("'" + name + "' holds a blank or non-text value");
            else l.add(s.strip());
        }
        return l;
    }
}
