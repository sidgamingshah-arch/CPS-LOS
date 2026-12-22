package com.helix.common.portal.captcha;

import com.helix.common.web.ApiException;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Chooses the portal's CAPTCHA verifier and applies it to a portal write. A bank's own {@link CaptchaVerifier} bean
 * wins; else {@code helix.portal.captcha.provider}: {@code none} (default) or {@code builtin}. Any other value
 * refuses to boot — a misspelt provider must never silently mean "none". The scope a challenge is bound to is a
 * SHA-256 of the portal link, so a challenge for one link cannot be replayed on another and the link itself is
 * never in the challenge.
 */
@Component
public class CaptchaGate {

    private final CaptchaVerifier verifier;

    public CaptchaGate(ObjectProvider<CaptchaVerifier> bank,
                       @Value("${helix.portal.captcha.provider:none}") String provider,
                       @Value("${helix.portal.captcha.ttl-seconds:600}") long ttlSeconds) {
        CaptchaVerifier own = bank.getIfAvailable();
        if (own != null) {
            this.verifier = own;
            return;
        }
        String p = provider == null ? "none" : provider.strip().toLowerCase(Locale.ROOT);
        this.verifier = switch (p) {
            case "", "none" -> null;
            case "builtin" -> new BuiltinCaptchaVerifier(ttlSeconds);
            default -> throw new IllegalStateException("CAPTCHA_PROVIDER_UNKNOWN: helix.portal.captcha.provider='"
                    + provider + "' (none | builtin, or a CaptchaVerifier bean)");
        };
    }

    public String provider() {
        return verifier == null ? "none" : verifier.provider();
    }

    public boolean required() {
        return verifier != null && verifier.required();
    }

    /** The challenge for a portal link: {@code required:false} when no provider asks for one. */
    public Map<String, Object> challenge(String portalToken) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("provider", provider());
        out.put("required", required());
        if (!required()) return out;
        CaptchaVerifier.Challenge c = verifier.challenge(scope(portalToken));
        if (c != null) {
            out.put("challengeId", c.challengeId());
            out.put("question", c.question());
            out.put("expiresAt", c.expiresAt() == null ? null : c.expiresAt().toString());
            out.put("render", c.render());
        }
        return out;
    }

    /** 400 {@code CAPTCHA_*} when a provider is active and the answer does not pass; nothing when none. */
    public void check(String portalToken, String answerToken) {
        if (!required()) return;
        CaptchaVerifier.Verdict v = verifier.verify(scope(portalToken), answerToken);
        if (v == null || !v.passed()) {
            String code = v == null || v.reason() == null ? "CAPTCHA_FAILED" : v.reason();
            throw new ApiException(HttpStatus.BAD_REQUEST, code + ": please answer the check question again "
                    + "(GET the portal link's /captcha for a new one) and resend.");
        }
    }

    static String scope(String portalToken) {
        try {
            byte[] d = MessageDigest.getInstance("SHA-256")
                    .digest(String.valueOf(portalToken).getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(d);
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
