package com.helix.common.portal.captcha;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.Base64;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * The built-in challenge: "What is a + b?" with a and b random, signed with a per-process random key, bound to the
 * portal link (scope) and an expiry, answerable once. Nothing leaves the process and no script is loaded. It
 * deters scripted form-filling; it is not a bot-proof vendor CAPTCHA — a bank that needs one plugs its own
 * {@link CaptchaVerifier} bean. The key and the spent-answer set are per instance (an answer is checked on the
 * instance that issued it; a multi-instance deployment needs sticky portal routing or a bank verifier).
 */
public final class BuiltinCaptchaVerifier implements CaptchaVerifier {

    private static final SecureRandom RANDOM = new SecureRandom();
    private final byte[] key = new byte[32];
    private final long ttlMillis;
    private final Map<String, Long> spent = new ConcurrentHashMap<>();

    public BuiltinCaptchaVerifier(long ttlSeconds) {
        RANDOM.nextBytes(key);
        this.ttlMillis = Math.max(30, Math.min(ttlSeconds, 1800)) * 1000L;
    }

    @Override public String provider() { return "builtin"; }
    @Override public boolean required() { return true; }

    @Override
    public Challenge challenge(String scope) {
        int a = 2 + RANDOM.nextInt(18), b = 2 + RANDOM.nextInt(18);
        long exp = System.currentTimeMillis() + ttlMillis;
        byte[] nonce = new byte[9];
        RANDOM.nextBytes(nonce);
        String n = Base64.getUrlEncoder().withoutPadding().encodeToString(nonce);
        String body = a + "." + b + "." + exp + "." + n;
        String id = body + "." + sign(scope + "|" + body);
        return new Challenge(provider(), id, "What is " + a + " + " + b + "?", Instant.ofEpochMilli(exp),
                Map.of("kind", "ARITHMETIC", "answerFormat", "<challengeId>:<answer>",
                        "header", "X-Captcha-Token"));
    }

    @Override
    public Verdict verify(String scope, String answerToken) {
        if (answerToken == null || answerToken.isBlank()) return Verdict.fail("CAPTCHA_REQUIRED");
        int colon = answerToken.lastIndexOf(':');
        if (colon < 0) return Verdict.fail("CAPTCHA_MALFORMED");
        String id = answerToken.substring(0, colon).strip();
        String answer = answerToken.substring(colon + 1).strip();
        String[] p = id.split("\\.");
        if (p.length != 5) return Verdict.fail("CAPTCHA_MALFORMED");
        String body = p[0] + "." + p[1] + "." + p[2] + "." + p[3];
        if (!MessageDigest.isEqual(sign(scope + "|" + body).getBytes(StandardCharsets.US_ASCII),
                p[4].getBytes(StandardCharsets.US_ASCII))) {
            return Verdict.fail("CAPTCHA_NOT_ISSUED_HERE");
        }
        long now = System.currentTimeMillis();
        long exp;
        int a, b;
        try {
            a = Integer.parseInt(p[0]);
            b = Integer.parseInt(p[1]);
            exp = Long.parseLong(p[2]);
        } catch (NumberFormatException e) {
            return Verdict.fail("CAPTCHA_MALFORMED");
        }
        spent.entrySet().removeIf(e -> e.getValue() < now);
        if (exp < now) return Verdict.fail("CAPTCHA_EXPIRED");
        if (spent.putIfAbsent(id, exp) != null) return Verdict.fail("CAPTCHA_ALREADY_USED");
        if (!String.valueOf(a + b).equals(answer)) return Verdict.fail("CAPTCHA_WRONG_ANSWER");
        return Verdict.pass();
    }

    private String sign(String s) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(key, "HmacSHA256"));
            return Base64.getUrlEncoder().withoutPadding().encodeToString(mac.doFinal(s.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
