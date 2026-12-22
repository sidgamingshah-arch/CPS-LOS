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
 *
 * <h2>Optional claims (Theme R, 2026-12-22)</h2>
 * <ul>
 *   <li>{@code knd} — the principal kind. Absent on a person's session. {@code SERVICE} on a token minted for a
 *       registered API client by {@code POST /auth/token} (client credentials); any other value is refused
 *       ({@link Failure#BAD_CLAIM}).</li>
 *   <li>{@code scp} — the API client's scopes ({@link ApiClientScopes} grammar, comma-separated). REQUIRED and
 *       non-empty on a {@code knd=SERVICE} token, refused on a person's.</li>
 *   <li>{@code tier} — the API client's rate-limit tier; only on a {@code knd=SERVICE} token.</li>
 *   <li>{@code sua} — epoch milliseconds of the person's last re-authentication (step-up); only on a person's
 *       token, never in the future, never before {@code iat} minus the session's own life.</li>
 * </ul>
 * <p>There is still ONE codec: the client-credentials grant mints through {@link #mint(String, String, long,
 * String, String, Extra)} here, and the gateway verifies every token through {@link #check}.</p>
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

    /** The {@code knd} value of an API client's token. */
    public static final String KIND_SERVICE = "SERVICE";

    /**
     * The optional claims. {@link #NONE} for a person's plain session. {@code kind} is null or
     * {@value #KIND_SERVICE}; {@code scopes} / {@code tier} only with {@code kind}; {@code stepUpAtMillis} only
     * without it.
     */
    public record Extra(String kind, java.util.List<String> scopes, String tier, Long stepUpAtMillis) {
        public static final Extra NONE = new Extra(null, java.util.List.of(), null, null);

        public Extra {
            scopes = scopes == null ? java.util.List.of() : java.util.List.copyOf(scopes);
        }

        public static Extra client(java.util.List<String> scopes, String tier) {
            return new Extra(KIND_SERVICE, scopes, tier, null);
        }

        public static Extra steppedUp(long atMillis) {
            return new Extra(null, java.util.List.of(), null, atMillis);
        }
    }

    /** The verified claims of a token. */
    public record Claims(String subject, long issuedAtMillis, long expiresAtMillis, String tokenId,
                         String issuer, String audience, Extra extra) {
        public Claims(String subject, long issuedAtMillis, long expiresAtMillis, String tokenId,
                      String issuer, String audience) {
            this(subject, issuedAtMillis, expiresAtMillis, tokenId, issuer, audience, Extra.NONE);
        }

        public Claims {
            if (extra == null) extra = Extra.NONE;
        }

        /** True for a token minted by the client-credentials grant ({@code knd=SERVICE}). */
        public boolean isClient() {
            return KIND_SERVICE.equals(extra.kind());
        }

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
        NOT_YET_VALID,
        /**
         * An optional claim is unusable: {@code knd} other than {@value #KIND_SERVICE}, a client token without
         * scopes or with an unparseable one, {@code scp} / {@code tier} on a person's token, {@code sua} on a
         * client's, or a {@code sua} in the future.
         */
        BAD_CLAIM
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

    /** Mints a token carrying the optional claims ({@link Extra}); a fresh random {@code jti}. */
    public static String mint(String secret, String subject, long ttlSeconds, String issuer, String audience,
                              Extra extra) {
        byte[] id = new byte[16];
        RANDOM.nextBytes(id);
        return mint(secret, subject, System.currentTimeMillis(), ttlSeconds, ENC.encodeToString(id), issuer, audience,
                extra);
    }

    /** Mints with an explicit clock and token id (tests and the suites' forged-token fixtures). */
    public static String mint(String secret, String subject, long issuedAtMillis, long ttlSeconds, String tokenId,
                              String issuer, String audience) {
        return mint(secret, subject, issuedAtMillis, ttlSeconds, tokenId, issuer, audience, Extra.NONE);
    }

    /** Mints with an explicit clock, token id and optional claims. */
    public static String mint(String secret, String subject, long issuedAtMillis, long ttlSeconds, String tokenId,
                              String issuer, String audience, Extra extra) {
        requireText(secret, "secret");
        requireText(subject, "subject");
        requireText(tokenId, "token id");
        requireText(issuer, "issuer");
        requireText(audience, "audience");
        if (ttlSeconds <= 0) throw new IllegalArgumentException("ttlSeconds must be positive, was " + ttlSeconds);
        Extra x = extra == null ? Extra.NONE : extra;
        String why = extraProblem(x, issuedAtMillis);
        if (why != null) throw new IllegalArgumentException(why);
        long exp = issuedAtMillis + ttlSeconds * 1000L;
        StringBuilder payload = new StringBuilder("sub=" + enc(subject) + "&iat=" + issuedAtMillis + "&exp=" + exp
                + "&jti=" + enc(tokenId) + "&iss=" + enc(issuer) + "&aud=" + enc(audience));
        if (x.kind() != null) {
            payload.append("&knd=").append(enc(x.kind()));
            payload.append("&scp=").append(enc(String.join(",", x.scopes())));
            if (x.tier() != null) payload.append("&tier=").append(enc(x.tier()));
        }
        if (x.stepUpAtMillis() != null) payload.append("&sua=").append(x.stepUpAtMillis());
        String p = ENC.encodeToString(payload.toString().getBytes(StandardCharsets.UTF_8));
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

        String sub = null, jti = null, iss = null, aud = null, knd = null, scp = null, tier = null;
        long iat = -1, exp = -1, sua = -1;
        boolean hasSua = false;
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
                case "knd" -> knd = dec(v);
                case "scp" -> scp = dec(v);
                case "tier" -> tier = dec(v);
                case "sua" -> {
                    hasSua = true;
                    sua = num(v);
                }
                default -> { }   // an unknown claim is carried, never acted on
            }
        }
        if (!seen.containsAll(REQUIRED) || blank(sub) || blank(jti) || blank(iss) || blank(aud) || iat < 0 || exp < 0) {
            return Result.refused(Failure.MISSING_CLAIM);
        }
        if (expectedIssuer == null || !expectedIssuer.equals(iss)) return Result.refused(Failure.WRONG_ISSUER);
        if (expectedAudience == null || !expectedAudience.equals(aud)) return Result.refused(Failure.WRONG_AUDIENCE);
        if (exp <= iat || nowMillis >= exp) return Result.refused(Failure.EXPIRED);
        if (iat > nowMillis + CLOCK_SKEW_MILLIS) return Result.refused(Failure.NOT_YET_VALID);
        // The optional claims: decided only once the signature, the required claims and the clock are good.
        if (hasSua && sua < 0) return Result.refused(Failure.BAD_CLAIM);
        if (knd == null && (seen.contains("scp") || seen.contains("tier"))) return Result.refused(Failure.BAD_CLAIM);
        if (knd != null && !seen.contains("scp")) return Result.refused(Failure.BAD_CLAIM);
        java.util.List<String> scopes = scp == null || scp.isEmpty() ? java.util.List.of()
                : java.util.List.of(scp.split(",", -1));
        Extra extra;
        try {
            extra = new Extra(knd, scopes, tier, hasSua ? sua : null);
        } catch (RuntimeException e) {
            return Result.refused(Failure.BAD_CLAIM);
        }
        if (extraProblem(extra, iat) != null) return Result.refused(Failure.BAD_CLAIM);
        if (hasSua && sua > nowMillis + CLOCK_SKEW_MILLIS) return Result.refused(Failure.BAD_CLAIM);
        return new Result(new Claims(sub, iat, exp, jti, iss, aud, extra), null);
    }

    /** Why these optional claims cannot be minted or accepted, or null when they are coherent. */
    static String extraProblem(Extra x, long issuedAtMillis) {
        if (x.kind() == null) {
            if (!x.scopes().isEmpty() || x.tier() != null) return "scopes and a tier belong to an API client's token only";
            if (x.stepUpAtMillis() != null && x.stepUpAtMillis() < 0) return "a step-up time cannot be negative";
            return null;
        }
        if (!KIND_SERVICE.equals(x.kind())) return "the only principal kind a token may carry is " + KIND_SERVICE;
        if (x.stepUpAtMillis() != null) return "an API client's token never carries a step-up time";
        if (x.scopes().isEmpty()) return "an API client's token must carry at least one scope";
        for (String sc : x.scopes()) {
            try {
                ApiClientScopes.parse(sc);
            } catch (IllegalArgumentException e) {
                return "scope '" + sc + "' is not usable: " + e.getMessage();
            }
        }
        if (x.tier() != null && !x.tier().matches("[A-Z][A-Z0-9_]{0,31}")) return "a rate tier is an upper-case code";
        return null;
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
