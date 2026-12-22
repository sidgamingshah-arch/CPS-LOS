package com.helix.common.actor;

import java.util.Locale;

/**
 * WHAT KIND OF PRINCIPAL ACTED (P0-3c): a person, a service integration, or an AI agent. Credit authority,
 * sign-offs and maker-checker roles are a person's; a principal's ROLES say what it may do, its KIND says
 * whether it is a person at all.
 *
 * <p>Resolved by {@code com.helix.common.rbac.ActorDirectory#principalKind}, in this order:</p>
 * <ol>
 *   <li>the NAME rule ({@link #byName}): an absent name, {@code system} / {@code engine} or a dotted child
 *       of either is {@link #SERVICE} without any directory read — the platform's long-standing
 *       system-principal rule, which {@link ActorIdentity#isSystemPrincipal} now delegates to. A registered
 *       API client's principal ({@value #API_CLIENT_PREFIX}{@code <clientId>}, Theme R client credentials)
 *       is {@link #SERVICE} by the same rule, so no person-only gate admits it whatever roles it holds;</li>
 *   <li>the ACTOR_ROLE record's {@code payload.principalKind}, when it declares one of these values;</li>
 *   <li>the {@code AI_AGENT} role: its holder is an {@link #AI_AGENT} (a declared HUMAN does not override a
 *       held AI_AGENT role — the stricter, non-human reading wins);</li>
 *   <li>otherwise {@link #HUMAN}.</li>
 * </ol>
 */
public enum PrincipalKind {
    HUMAN, SERVICE, AI_AGENT;

    /** The ACTOR_ROLE role that marks a principal as an AI agent rather than a person. */
    public static final String AI_AGENT_ROLE = "AI_AGENT";

    /** The namespace of a registered API client's principal: {@code apiclient.<clientId>} (Theme R). */
    public static final String API_CLIENT_PREFIX = "apiclient.";

    /** True for a registered API client's principal name ({@value #API_CLIENT_PREFIX}{@code <clientId>}). */
    public static boolean isApiClient(String actor) {
        if (ActorIdentity.isAbsent(actor)) return false;
        return ActorIdentity.canonicalise(actor).toLowerCase(Locale.ROOT).startsWith(API_CLIENT_PREFIX);
    }

    /**
     * The NAME rule alone: {@link #SERVICE} for an absent name, {@code system} / {@code engine}, or a dotted
     * child of either ({@code system.*} / {@code engine.*}), compared case-insensitively on the canonical
     * form; {@code null} when the name alone cannot tell (the directory decides).
     */
    public static PrincipalKind byName(String actor) {
        if (ActorIdentity.isAbsent(actor)) return SERVICE;
        String a = ActorIdentity.canonicalise(actor).toLowerCase(Locale.ROOT);
        return a.equals("system") || a.equals("engine") || a.startsWith("system.") || a.startsWith("engine.")
                || a.startsWith(API_CLIENT_PREFIX) ? SERVICE : null;
    }

    /** Parses a declared kind; {@code null} for an absent or unrecognised value. */
    public static PrincipalKind parse(Object declared) {
        if (declared == null) return null;
        String s = String.valueOf(declared).trim().toUpperCase(Locale.ROOT);
        for (PrincipalKind k : values()) {
            if (k.name().equals(s)) return k;
        }
        return null;
    }

    public boolean isHuman() {
        return this == HUMAN;
    }
}
