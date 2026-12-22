package com.helix.auth;

import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** Theme R: the client-credentials claims on the ONE codec, and the shared scope grammar. */
class ClientTokenAndScopesTest {

    static final String SECRET = SessionTokenTest.SECRET;
    static final String ISS = SessionToken.DEFAULT_ISSUER;
    static final String AUD = SessionToken.DEFAULT_AUDIENCE;

    @Test
    void clientTokenRoundTrips() {
        String t = SessionToken.mint(SECRET, "apiclient.erm-feed", 60, ISS, AUD,
                SessionToken.Extra.client(List.of("GET /portfolio/api/exports/**", "GET|POST /limits/api/limits/*"), "STANDARD"));
        SessionToken.Result r = SessionToken.check(SECRET, t, ISS, AUD);
        assertTrue(r.ok(), String.valueOf(r.failure()));
        assertTrue(r.claims().isClient());
        assertEquals(List.of("GET /portfolio/api/exports/**", "GET|POST /limits/api/limits/*"), r.claims().extra().scopes());
        assertEquals("STANDARD", r.claims().extra().tier());
    }

    @Test
    void personTokenIsUnchangedAndNotAClient() {
        String t = SessionToken.mint(SECRET, "credit.head", 60, ISS, AUD);
        SessionToken.Claims c = SessionToken.check(SECRET, t, ISS, AUD).claims();
        assertFalse(c.isClient());
        assertTrue(c.extra().scopes().isEmpty());
        assertNull(c.extra().stepUpAtMillis());
    }

    @Test
    void stepUpTimeRoundTrips() {
        long now = System.currentTimeMillis();
        String t = SessionToken.mint(SECRET, "credit.head", 60, ISS, AUD, SessionToken.Extra.steppedUp(now));
        assertEquals(now, SessionToken.check(SECRET, t, ISS, AUD).claims().extra().stepUpAtMillis());
    }

    @Test
    void incoherentOptionalClaimsAreRefused() throws Exception {
        long now = System.currentTimeMillis(), exp = now + 60_000;
        String base = "sub=x&iat=" + now + "&exp=" + exp + "&jti=j&iss=" + ISS + "&aud=" + AUD;
        assertEquals(SessionToken.Failure.BAD_CLAIM, SessionToken.check(SECRET,
                SessionTokenTest.signed(SECRET, base + "&knd=HUMAN&scp=GET+%2Fa%2Fapi%2Fb"), ISS, AUD).failure());
        assertEquals(SessionToken.Failure.BAD_CLAIM, SessionToken.check(SECRET,
                SessionTokenTest.signed(SECRET, base + "&knd=SERVICE"), ISS, AUD).failure());
        assertEquals(SessionToken.Failure.BAD_CLAIM, SessionToken.check(SECRET,
                SessionTokenTest.signed(SECRET, base + "&knd=SERVICE&scp="), ISS, AUD).failure());
        assertEquals(SessionToken.Failure.BAD_CLAIM, SessionToken.check(SECRET,
                SessionTokenTest.signed(SECRET, base + "&scp=GET+%2Fa%2Fapi%2Fb"), ISS, AUD).failure());
        assertEquals(SessionToken.Failure.BAD_CLAIM, SessionToken.check(SECRET,
                SessionTokenTest.signed(SECRET, base + "&knd=SERVICE&scp=GET+%2Fa%2Fapi%2Fb&sua=" + now), ISS, AUD).failure());
        assertEquals(SessionToken.Failure.BAD_CLAIM, SessionToken.check(SECRET,
                SessionTokenTest.signed(SECRET, base + "&sua=" + (now + 3_600_000)), ISS, AUD).failure());
        assertEquals(SessionToken.Failure.REPEATED_CLAIM, SessionToken.check(SECRET,
                SessionTokenTest.signed(SECRET, base + "&knd=SERVICE&knd=SERVICE&scp=GET+%2Fa%2Fapi%2Fb"), ISS, AUD).failure());
        assertThrows(IllegalArgumentException.class, () -> SessionToken.mint(SECRET, "apiclient.x", 60, ISS, AUD,
                SessionToken.Extra.client(List.of(), "STANDARD")));
        assertThrows(IllegalArgumentException.class, () -> SessionToken.mint(SECRET, "apiclient.x", 60, ISS, AUD,
                SessionToken.Extra.client(List.of("GET /**"), "STANDARD")));
    }

    @Test
    void scopeGrammar() {
        ApiClientScopes.Scope s = ApiClientScopes.parse("GET /portfolio/api/exports/**");
        assertTrue(s.matches("GET", "/portfolio/api/exports/ERM/2026-12-01"));
        assertTrue(s.matches("HEAD", "/portfolio/api/exports/x"));
        assertFalse(s.matches("POST", "/portfolio/api/exports/x"));
        assertFalse(s.matches("GET", "/portfolio/api/exports"));
        assertFalse(s.matches("GET", "/portfolio/api/exportsx/y"));
        ApiClientScopes.Scope one = ApiClientScopes.parse("GET|POST /limits/api/limits/*");
        assertTrue(one.matches("POST", "/limits/api/limits/T1"));
        assertFalse(one.matches("POST", "/limits/api/limits/T1/nodes"));
        for (String bad : List.of("", "GET", "GET /x", "GET /*/api/x", "GET /x/y/z", "GET /x/api/*", "FETCH /x/api/y",
                "GET /x/api/**/y", "GET /x/api/a%2Fb", "GET /x/api/../y", "GET /x/api/_simulate", "GET  /x/api/y")) {
            assertThrows(IllegalArgumentException.class, () -> ApiClientScopes.parse(bad), bad);
        }
    }

    @Test
    void internalOnlyPathsAreClosed() {
        assertNotNull(ApiClientScopes.internalOverlap(ApiClientScopes.parse("* /config/api/auth/**")));
        assertNotNull(ApiClientScopes.internalOverlap(ApiClientScopes.parse("POST /workflow/api/workflow/**")));
        assertNotNull(ApiClientScopes.internalOverlap(ApiClientScopes.parse("GET /decision/api/governance/rbac")));
        assertNull(ApiClientScopes.internalOverlap(ApiClientScopes.parse("GET /workflow/api/workflow/instances")));
        assertNull(ApiClientScopes.internalOverlap(ApiClientScopes.parse("GET /portfolio/api/exports/**")));
        assertNotNull(ApiClientScopes.internalFor("POST", "/origination/api/applications/HLX-1/lifecycle"));
        assertNotNull(ApiClientScopes.internalFor("GET", "/decision/api/notifications/_simulate-transport-failure"));
        assertNull(ApiClientScopes.internalFor("GET", "/portfolio/api/exports/ERM"));
        assertNull(ApiClientScopes.admitting(List.of("GET /portfolio/api/exports/**"), "GET", "/portfolio/api/exports/../x"));
        assertEquals("GET /portfolio/api/exports/**",
                ApiClientScopes.admitting(List.of("GET /portfolio/api/exports/**"), "GET", "/portfolio/api/exports/ERM"));
    }
}
