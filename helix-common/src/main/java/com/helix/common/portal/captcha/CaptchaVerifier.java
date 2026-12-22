package com.helix.common.portal.captcha;

import java.time.Instant;
import java.util.Map;

/**
 * A CAPTCHA verifier for the external customer-portal writes (Theme R). Pluggable: a bank supplies its own bean of
 * this type (its vendor's server-side verification behind it) and it replaces the built-in choice; otherwise
 * {@code helix.portal.captcha.provider} picks {@code none} (the shipped default — dev and air-gapped) or
 * {@code builtin} (a self-contained, signed arithmetic challenge: no third-party script, no outbound call).
 */
public interface CaptchaVerifier {

    /** The provider's name as reported on the challenge and the refusal. */
    String provider();

    /** True when portal writes must carry a solved challenge. */
    boolean required();

    /** A new challenge for {@code scope} (a hash of the portal link), or null when the provider needs none. */
    Challenge challenge(String scope);

    /** Checks the caller's answer for {@code scope}; never throws for a wrong answer. */
    Verdict verify(String scope, String answerToken);

    /** What the portal screen shows: a question and the opaque id it answers with. */
    record Challenge(String provider, String challengeId, String question, Instant expiresAt,
                     Map<String, Object> render) {
    }

    record Verdict(boolean passed, String reason) {
        public static Verdict pass() { return new Verdict(true, null); }
        public static Verdict fail(String reason) { return new Verdict(false, reason); }
    }
}
