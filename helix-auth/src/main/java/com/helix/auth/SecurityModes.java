package com.helix.auth;

import java.util.List;

/**
 * The sign-in modes the platform runs ({@code helix.security.mode} / {@code HELIX_SECURITY_MODE}), and the ONE rule
 * both halves apply at boot: helix-common's {@code SecurityModeEnvironmentPostProcessor} on every servlet service and
 * the gateway's {@code SecurityModeGuard}.
 *
 * <p>Each servlet service picks its security filter chain with {@code @ConditionalOnProperty(havingValue = "none" |
 * "oidc" | "ldap")} (helix-common {@code HelixSecurityConfig}); the condition compares the value case-insensitively
 * and as it is (a space around it is part of it). Any other value, or a value that is present but blank, matched no
 * Helix chain, so Spring Boot's default chain took over silently (every endpoint behind a generated password); and the
 * gateway read the same value as "not oidc / ldap", i.e. its HMAC branch. A typo must never select a posture nobody
 * chose, so such a value now stops the process before anything starts.</p>
 */
public final class SecurityModes {

    /** The accepted values, compared ignoring letter case exactly as the chains' conditions compare them. */
    public static final List<String> ALLOWED = List.of("none", "oidc", "ldap");

    /** The property both halves read. */
    public static final String PROPERTY = "helix.security.mode";

    private SecurityModes() {}

    /**
     * Why the process must not start with this value, or null when it may. {@code null} (the property is not set)
     * is the default {@code none}; any value is accepted only when it equals one of {@link #ALLOWED} ignoring case,
     * with nothing around it.
     */
    public static String refusal(String raw) {
        return refusal(raw, null);
    }

    /**
     * As {@link #refusal(String)}, naming where the value was set when the caller can tell ({@code origin}: Spring's
     * description of the property source, e.g. {@code System Environment Property "HELIX_SECURITY_MODE"} or
     * {@code class path resource [application.yml] - 3:11}); a value may come from any property source, so the
     * message never assumes the environment variable.
     */
    public static String refusal(String raw, String origin) {
        if (raw == null) return null;
        for (String mode : ALLOWED) {
            if (mode.equalsIgnoreCase(raw)) return null;
        }
        String from = origin == null || origin.isBlank() ? "" : ", from " + origin.strip();
        return "SECURITY_MODE_UNKNOWN: " + PROPERTY + " is '" + raw + "'" + from + ", which is not a sign-in mode this"
                + " platform runs; set " + PROPERTY + " (for example the environment variable HELIX_SECURITY_MODE) to"
                + " none (the default), oidc or ldap, in any letter case and with nothing around it, or leave it unset,"
                + " because the process does not start rather than run under a security posture nobody chose.";
    }
}
