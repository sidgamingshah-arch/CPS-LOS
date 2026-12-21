package com.helix.auth;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.net.URLDecoder;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.HashSet;
import java.util.Optional;
import java.util.Set;

/**
 * The platform's session credential, in ONE place (review SEC-07 + ENG-05, 2026-12-13).
 *
 * <p>config-service mints it at login (through helix-common's {@code AuthToken} facade) and the reactive
 * gateway verifies it on every request. Both used to carry their own copy of this code, kept "in lockstep" by
 * hand; they now share this class. The module has no runtime dependency (JDK crypto only), so the WebFlux
 * gateway can use it without pulling in the servlet stack.</p>
 *
 * <p>Format: {@code base64url(payload) "." base64url(hmacSha256(secret, base64url(payload)))}, where the
 * payload is {@code sub=&iat=&exp=&jti=&iss=&aud=}, each value form-encoded. Claims:</p>
 * <ul>
 *   <li>{@code sub} — the actor key the gateway injects as {@code X-Actor};</li>
 *   <li>{@code iat} / {@code exp} — epoch milliseconds;</li>
 *   <li>{@code jti} — 128 random bits, the key a logout revokes;</li>
 *   <li>{@code iss} / {@code aud} — who minted it and for whom ({@code helix.auth.issuer} /
 *       {@code helix.auth.audience}); a verifier refuses any other value, so a token minted for another
 *       deployment sharing the secret, or by another issuer, is not accepted here.</li>
 * </ul>
 * <p>A token missing any of the six claims, carrying any claim twice, with a bad signature, an unparseable
 * value, {@code exp <= iat}, or past {@code exp}, is refused. Roles are never carried: they resolve from the
 * {@code ACTOR_ROLE} directory at enforcement time.</p>
 */
public final class SessionToken {

    /** {@code helix.auth.issuer}'s default: config-service, which mints every token. */
    public static final String DEFAULT_ISSUER = "helix-config-service";
    /** {@code helix.auth.audience}'s default: the platform behind the gateway. */
    public static final String DEFAULT_AUDIENCE = "helix-platform";

    private static final Base64.Encoder ENC = Base64.getUrlEncoder().withoutPadding();
    private static final Base64.Decoder DEC = Base64.getUrlDecoder();
    private static final SecureRandom RANDOM = new SecureRandom();
    /** How far in the future an {@code iat} may be (clock skew between minting and verifying hosts). */
    public static final long CLOCK_SKEW_MILLIS = 120_000;
    private static final Set<String> REQUIRED = Set.of("sub", "iat", "exp", "jti", "iss", "aud");

    private SessionToken() { }

    /** The verified claims of a token. */
    public record Claims(String subject, long issuedAtMillis, long expiresAtMillis, String tokenId,
                         String issuer, String audience) {
        public boolean isExpired() {
            return isExpiredAt(System.currentTimeMillis());
        }

        public boolean isExpiredAt(long nowMillis) {
            return nowMillis >= expiresAtMillis;
        }
    }

    /** Why a token was refused. */
    public enum Failure {
        /** null / blank, not two dot-separated parts, or a part that is not base64url. */
        MALFORMED,
        /** The signature is not the HMAC of the payload under this secret. */
        BAD_SIGNATURE,
        /** A claim appears twice: never resolved by order. */
        REPEATED_CLAIM,
        /** One of sub / iat / exp / jti / iss / aud is absent, blank or unparseable. */
        MISSING_CLAIM,
        /** {@code iss} is not the expected issuer. */
        WRONG_ISSUER,
        /** {@code aud} is not the expected audience. */
        WRONG_AUDIENCE,
        /** {@code exp} has passed (or is not after {@code iat}). */
        EXPIRED,
        /** {@code iat} is more than {@link #CLOCK_SKEW_MILLIS} in the future. */
        NOT_YET_VALID
    }

    /** The outcome of {@link #check}: claims when accepted, else the failure. */
    public record Result(Claims claims, Failure failure) {
        public boolean ok() {
            return claims != null;
        }

        static Result refused(Failure f) {
            return new Result(null, f);
        }
    }

    /** Mints a token for {@code subject}, valid for {@code ttlSeconds}, with a fresh random {@code jti}. */
    public static String mint(String secret, String subject, long ttlSeconds, String issuer, String audience) {
        byte[] id = new byte[16];
        RANDOM.nextBytes(id);
        return mint(secret, subject, System.currentTimeMillis(), ttlSeconds, ENC.encodeToString(id), issuer, audience);
    }

    /** Mints with an explicit clock and token id (tests and the suites' forged-token fixtures). */
    public static String mint(String secret, String subject, long issuedAtMillis, long ttlSeconds, String tokenId,
                              String issuer, String audience) {
        requireText(secret, "secret");
        requireText(subject, "subject");
        requireText(tokenId, "token id");
        requireText(issuer, "issuer");
        requireText(audience, "audience");
        if (ttlSeconds <= 0) throw new IllegalArgumentException("ttlSeconds must be positive, was " + ttlSeconds);
        long exp = issuedAtMillis + ttlSeconds * 1000L;
        String payload = "sub=" + enc(subject) + "&iat=" + issuedAtMillis + "&exp=" + exp
                + "&jti=" + enc(tokenId) + "&iss=" + enc(issuer) + "&aud=" + enc(audience);
        String p = ENC.encodeToString(payload.getBytes(StandardCharsets.UTF_8));
        return p + "." + ENC.encodeToString(hmac(secret, p));
    }

    /** Verifies the token; empty when refused for any reason. */
    public static Optional<Claims> verify(String secret, String token, String expectedIssuer, String expectedAudience) {
        return Optional.ofNullable(check(secret, token, expectedIssuer, expectedAudience, System.currentTimeMillis()).claims());
    }

    /** Verifies the token at the current time, saying why when it is refused. */
    public static Result check(String secret, String token, String expectedIssuer, String expectedAudience) {
        return check(secret, token, expectedIssuer, expectedAudience, System.currentTimeMillis());
    }

    /** Verifies the token at {@code nowMillis}, saying why when it is refused. */
    public static Result check(String secret, String token, String expectedIssuer, String expectedAudience,
                               long nowMillis) {
        if (secret == null || secret.isEmpty() || token == null || token.isBlank()) return Result.refused(Failure.MALFORMED);
        int dot = token.indexOf('.');
        if (dot <= 0 || dot == token.length() - 1 || token.indexOf('.', dot + 1) >= 0) {
            return Result.refused(Failure.MALFORMED);
        }
        String p = token.substring(0, dot);
        byte[] presented;
        String payload;
        try {
            presented = DEC.decode(token.substring(dot + 1));
            payload = new String(DEC.decode(p), StandardCharsets.UTF_8);
        } catch (IllegalArgumentException e) {
            return Result.refused(Failure.MALFORMED);
        }
        // Signature first: nothing in an unsigned payload is read.
        if (!MessageDigest.isEqual(hmac(secret, p), presented)) return Result.refused(Failure.BAD_SIGNATURE);

        String sub = null, jti = null, iss = null, aud = null;
        long iat = -1, exp = -1;
        Set<String> seen = new HashSet<>();
        for (String kv : payload.split("&", -1)) {
            int eq = kv.indexOf('=');
            if (eq < 0) return Result.refused(Failure.MALFORMED);
            String k = kv.substring(0, eq), v = kv.substring(eq + 1);
            if (!seen.add(k)) return Result.refused(Failure.REPEATED_CLAIM);
            switch (k) {
                case "sub" -> sub = dec(v);
                case "iat" -> iat = num(v);
                case "exp" -> exp = num(v);
                case "jti" -> jti = dec(v);
                case "iss" -> iss = dec(v);
                case "aud" -> aud = dec(v);
                default -> { }   // an unknown claim is carried, never acted on
            }
        }
        if (!seen.containsAll(REQUIRED) || blank(sub) || blank(jti) || blank(iss) || blank(aud) || iat < 0 || exp < 0) {
            return Result.refused(Failure.MISSING_CLAIM);
        }
        if (expectedIssuer == null || !expectedIssuer.equals(iss)) return Result.refused(Failure.WRONG_ISSUER);
        if (expectedAudience == null || !expectedAudience.equals(aud)) return Result.refused(Failure.WRONG_AUDIENCE);
        Claims c = new Claims(sub, iat, exp, jti, iss, aud);
        if (exp <= iat || c.isExpiredAt(nowMillis)) return Result.refused(Failure.EXPIRED);
        if (iat > nowMillis + CLOCK_SKEW_MILLIS) return Result.refused(Failure.NOT_YET_VALID);
        return new Result(c, null);
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }

    private static void requireText(String s, String what) {
        if (blank(s)) throw new IllegalArgumentException("a session token needs a " + what);
    }

    private static String enc(String v) {
        return URLEncoder.encode(v, StandardCharsets.UTF_8);
    }

    private static String dec(String v) {
        try {
            return URLDecoder.decode(v, StandardCharsets.UTF_8);
        } catch (IllegalArgumentException e) {
            return null;
        }
    }

    private static long num(String v) {
        try {
            long n = Long.parseLong(v);
            return n < 0 ? -1 : n;
        } catch (NumberFormatException e) {
            return -1;
        }
    }

    private static byte[] hmac(String secret, String data) {
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            return mac.doFinal(data.getBytes(StandardCharsets.UTF_8));
        } catch (Exception e) {
            throw new IllegalStateException("HMAC failure", e);
        }
    }
}
