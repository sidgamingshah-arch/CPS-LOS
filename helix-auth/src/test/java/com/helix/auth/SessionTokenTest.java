package com.helix.auth;

import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.util.Base64;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class SessionTokenTest {

    static final String SECRET = "a-test-secret-that-is-long-enough-123456";
    static final String ISS = SessionToken.DEFAULT_ISSUER;
    static final String AUD = SessionToken.DEFAULT_AUDIENCE;

    /** Signs an arbitrary payload exactly as the codec does: what a forger holding the secret could build. */
    static String signed(String secret, String payload) throws Exception {
        Base64.Encoder enc = Base64.getUrlEncoder().withoutPadding();
        String p = enc.encodeToString(payload.getBytes(StandardCharsets.UTF_8));
        javax.crypto.Mac mac = javax.crypto.Mac.getInstance("HmacSHA256");
        mac.init(new javax.crypto.spec.SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
        return p + "." + enc.encodeToString(mac.doFinal(p.getBytes(StandardCharsets.UTF_8)));
    }

    @Test
    void roundTripCarriesEveryClaim() {
        String t = SessionToken.mint(SECRET, "credit.head", 60, ISS, AUD);
        SessionToken.Result r = SessionToken.check(SECRET, t, ISS, AUD);
        assertTrue(r.ok(), String.valueOf(r.failure()));
        assertEquals("credit.head", r.claims().subject());
        assertEquals(ISS, r.claims().issuer());
        assertEquals(AUD, r.claims().audience());
        assertEquals(22, r.claims().tokenId().length());   // 128 bits, base64url, unpadded
        assertEquals(60_000, r.claims().expiresAtMillis() - r.claims().issuedAtMillis());
    }

    @Test
    void everyTokenHasItsOwnId() {
        String a = SessionToken.mint(SECRET, "x", 60, ISS, AUD);
        String b = SessionToken.mint(SECRET, "x", 60, ISS, AUD);
        assertNotEquals(SessionToken.check(SECRET, a, ISS, AUD).claims().tokenId(),
                SessionToken.check(SECRET, b, ISS, AUD).claims().tokenId());
    }

    @Test
    void subjectWithDelimitersCannotSmuggleAClaim() {
        String t = SessionToken.mint(SECRET, "eve&sub=credit.head&iss=x", 60, ISS, AUD);
        SessionToken.Result r = SessionToken.check(SECRET, t, ISS, AUD);
        assertTrue(r.ok());
        assertEquals("eve&sub=credit.head&iss=x", r.claims().subject());
    }

    @Test
    void wrongIssuerAudienceSecretAndExpiryAreRefused() {
        String t = SessionToken.mint(SECRET, "x", 60, ISS, AUD);
        assertEquals(SessionToken.Failure.WRONG_ISSUER, SessionToken.check(SECRET, t, "other", AUD).failure());
        assertEquals(SessionToken.Failure.WRONG_AUDIENCE, SessionToken.check(SECRET, t, ISS, "other").failure());
        assertEquals(SessionToken.Failure.WRONG_ISSUER, SessionToken.check(SECRET, t, null, AUD).failure());
        assertEquals(SessionToken.Failure.BAD_SIGNATURE,
                SessionToken.check(SECRET + "x", t, ISS, AUD).failure());
        String old = SessionToken.mint(SECRET, "x", System.currentTimeMillis() - 120_000, 60, "id1", ISS, AUD);
        assertEquals(SessionToken.Failure.EXPIRED, SessionToken.check(SECRET, old, ISS, AUD).failure());
    }

    @Test
    void tamperedAndMalformedAreRefused() {
        String t = SessionToken.mint(SECRET, "x", 60, ISS, AUD);
        String flipped = (t.charAt(0) == 'A' ? 'B' : 'A') + t.substring(1);
        assertEquals(SessionToken.Failure.BAD_SIGNATURE, SessionToken.check(SECRET, flipped, ISS, AUD).failure());
        for (String bad : new String[]{null, "", " ", "abc", ".", "a.", ".b", t + ".x", "%%%.%%%"}) {
            assertEquals(SessionToken.Failure.MALFORMED, SessionToken.check(SECRET, bad, ISS, AUD).failure(), bad);
        }
    }

    @Test
    void forgedPayloadsSignedWithTheSecretStillNeedEveryClaimOnce() throws Exception {
        long now = System.currentTimeMillis(), exp = now + 60_000;
        String base = "sub=x&iat=" + now + "&exp=" + exp + "&jti=j&iss=" + ISS + "&aud=" + AUD;
        assertTrue(SessionToken.check(SECRET, signed(SECRET, base), ISS, AUD).ok());
        // the pre-SEC-07 shape: no jti / iss / aud
        assertEquals(SessionToken.Failure.MISSING_CLAIM,
                SessionToken.check(SECRET, signed(SECRET, "sub=x&iat=" + now + "&exp=" + exp), ISS, AUD).failure());
        for (String drop : new String[]{"sub", "iat", "exp", "jti", "iss", "aud"}) {
            String p = base.replaceAll("(^|&)" + drop + "=[^&]*", "").replaceFirst("^&", "");
            assertEquals(SessionToken.Failure.MISSING_CLAIM, SessionToken.check(SECRET, signed(SECRET, p), ISS, AUD).failure(), drop);
        }
        assertEquals(SessionToken.Failure.REPEATED_CLAIM,
                SessionToken.check(SECRET, signed(SECRET, base + "&sub=credit.head"), ISS, AUD).failure());
        assertEquals(SessionToken.Failure.REPEATED_CLAIM,
                SessionToken.check(SECRET, signed(SECRET, base + "&jti=other"), ISS, AUD).failure());
        assertEquals(SessionToken.Failure.MISSING_CLAIM,
                SessionToken.check(SECRET, signed(SECRET, base.replace("jti=j", "jti=")), ISS, AUD).failure());
        assertEquals(SessionToken.Failure.MISSING_CLAIM,
                SessionToken.check(SECRET, signed(SECRET, base.replace("iat=" + now, "iat=soon")), ISS, AUD).failure());
        assertEquals(SessionToken.Failure.EXPIRED,
                SessionToken.check(SECRET, signed(SECRET, base.replace("exp=" + exp, "exp=" + now)), ISS, AUD).failure());
        assertEquals(SessionToken.Failure.MALFORMED,
                SessionToken.check(SECRET, signed(SECRET, base + "&novalue"), ISS, AUD).failure());
        long later = now + 3_600_000;
        assertEquals(SessionToken.Failure.NOT_YET_VALID, SessionToken.check(SECRET, signed(SECRET,
                base.replace("iat=" + now, "iat=" + later).replace("exp=" + exp, "exp=" + (later + 60_000))), ISS, AUD).failure());
    }

    @Test
    void mintRefusesIncompleteInput() {
        assertThrows(IllegalArgumentException.class, () -> SessionToken.mint("", "x", 60, ISS, AUD));
        assertThrows(IllegalArgumentException.class, () -> SessionToken.mint(SECRET, " ", 60, ISS, AUD));
        assertThrows(IllegalArgumentException.class, () -> SessionToken.mint(SECRET, "x", 0, ISS, AUD));
        assertThrows(IllegalArgumentException.class, () -> SessionToken.mint(SECRET, "x", 60, "", AUD));
        assertThrows(IllegalArgumentException.class, () -> SessionToken.mint(SECRET, "x", 60, ISS, null));
    }
}
