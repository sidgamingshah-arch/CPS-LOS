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

    /**
     * W3: every SERVICE-admitting / internal door added in week 2 or found missing on re-check is closed to a client,
     * at the gateway ({@code internalFor}) and at registration ({@code internalOverlap}), while the GET scopes over
     * their parents and the BI connector's dataset scopes stay grantable.
     */
    @Test
    void weekTwoInternalDoorsAreClosed() {
        String[][] closed = {
                {"POST", "/workflow/api/workflow/instances/HLX-1/advance"},
                {"POST", "/workflow/api/workflow/instances/HLX-1/stages/RATING/record"},
                {"POST", "/workflow/api/workflow/instances/HLX-1/stages/RATING/block"},
                {"POST", "/workflow/api/workflow/instances/HLX-1/stages/RATING/unblock"},
                {"POST", "/workflow/api/workflow/instances/HLX-1/send-back"},
                {"POST", "/workflow/api/workflow/instances/HLX-1/approval-gates"},
                {"POST", "/workflow/api/workflow/instances/HLX-1/approval-gates/CREDIT/record"},
                {"POST", "/workflow/api/workflow/instances/HLX-1/withdraw"},
                {"POST", "/workflow/api/workflow/evidence/reconcile"},
                {"POST", "/workflow/api/workflow/sla-sweep"},
                {"POST", "/workflow/api/workflow/auto-movement/sweep"},
                {"GET", "/config/api/auto-decision-control"},
                {"GET", "/config/api/auto-decision-control/history"},
                {"POST", "/config/api/auto-decision-control/suspend"},
                {"POST", "/config/api/auto-decision-control/resume-requests/7/approve"},
                {"GET", "/decision/api/report-sources/decisions"},
                {"GET", "/decision/api/report-sources/mer"},
                {"GET", "/decision/api/report-sources/auto-decisions"},
                {"GET", "/workflow/api/report-sources/tasks"},
                {"GET", "/origination/api/report-sources/collaterals"},
                {"POST", "/decision/api/queue-mirror/reconcile"},
                {"POST", "/origination/api/queue-mirror/reconcile"},
                {"POST", "/risk/api/queue-mirror/reconcile"},
                {"POST", "/origination/api/applications/HLX-1/facilities/FAC-1/amend"},
                {"POST", "/limits/api/limits/resync-facility"},
                {"POST", "/limits/api/limits/12/extend"},
                {"POST", "/limits/api/limits/root"},
                {"POST", "/limits/api/limits/12/child"},
                {"POST", "/decision/api/collections/HLX-1/monitoring/open"},
                {"POST", "/decision/api/notifications/sweep"},
                {"POST", "/risk/api/notifications/lifecycle-notices/sweep"},
                {"POST", "/decision/api/mer/sweep"},
                {"POST", "/decision/api/mer/reminders/send"},
                {"POST", "/risk/api/rating-review/sweep"},
                {"POST", "/origination/api/notifications/template-cache/invalidate"},
                {"POST", "/origination/api/facility-types/cache/invalidate"},
                {"POST", "/origination/api/collateral-journey/config/refresh"},
                {"GET", "/portfolio/api/schema/database"},
                {"HEAD", "/portfolio/api/schema/entity-columns"},
                {"POST", "/autoscoring/api/cps/answers"},
                {"GET", "/finextract/api/v1/auth/token"},
                {"POST", "/aicam/api/genai/generate"},
                {"GET", "/aicam/api/rules"},
                {"POST", "/aicam/api/cases/C-1/documents/retrieved"},
                {"GET", "/decision/api/auto-decision/control/_test/simulate-unreadable"},
                // the lifecycle outboxes stay closed now that their patterns name methods
                {"GET", "/origination/api/applications/lifecycle/outbox"},
                {"POST", "/origination/api/applications/lifecycle/outbox/sweep"},
                {"POST", "/origination/api/applications/lifecycle/reconcile"},
                {"GET", "/decision/api/decisions/lifecycle/outbox"},
                {"POST", "/decision/api/decisions/lifecycle/outbox/sweep"},
                {"POST", "/decision/api/decisions/HLX-1/lifecycle/withdrawn"},
                {"POST", "/origination/api/applications/HLX-1/lifecycle"},
                {"GET", "/origination/api/applications/HLX-1/lifecycle"},
                // Theme P: the person register and its SERVICE-only eligibility-facts door
                {"GET", "/counterparty/api/individuals/IND-ABCD2345"},
                {"GET", "/counterparty/api/individuals/eligibility-facts"},
                {"POST", "/counterparty/api/individuals"}};
        for (String[] r : closed) {
            assertNotNull(ApiClientScopes.internalFor(r[0], r[1]), r[0] + " " + r[1]);
            if (!r[1].contains("/_")) {
                assertNotNull(ApiClientScopes.internalOverlap(ApiClientScopes.parse(r[0] + " " + r[1])), r[0] + " " + r[1]);
            }
        }
        // a broad scope that would reach one of them is refused at registration
        for (String wide : List.of("POST /workflow/api/workflow/instances/*/advance", "GET /decision/api/report-sources/**",
                "POST /limits/api/limits/*", "POST /decision/api/mer/**", "GET /portfolio/api/schema/database",
                "* /config/api/auto-decision-control/**", "POST /origination/api/applications/*/facilities/*/amend",
                "POST /decision/api/collections/**", "POST /decision/api/collections/*/*/open",
                "POST /limits/api/limits/*/child", "POST|PUT /limits/api/limits/root",
                // build/* also matches */child and */extend in the grammar; only a literal build ref is grantable
                "POST /limits/api/limits/build/*",
                // Theme P: no client reaches the person register
                "GET /counterparty/api/individuals/**",
                // Theme P (week 4): nor the connected-exposure door
                "POST /portfolio/api/portfolio/exposures/connected", "POST /portfolio/api/portfolio/**")) {
            assertNotNull(ApiClientScopes.internalOverlap(ApiClientScopes.parse(wide)), wide);
        }
        // the write doors name their method, so the GET scopes over their parents stay grantable
        for (String ok : List.of("GET /counterparty/api/counterparties/**", "GET /workflow/api/workflow/instances/*",
                "GET /limits/api/limits/*", "GET|POST /limits/api/limits/utilise", "GET /decision/api/mer/**",
                "GET /portfolio/api/portfolio/**", "GET /portfolio/api/cap/**", "GET /risk/api/rating-review/**",
                "GET /decision/api/auto-decision/**", "GET /origination/api/applications/*/facilities/**",
                "GET /origination/api/applications/*", "GET /decision/api/decisions/*",
                "GET /decision/api/decisions/*/history",
                // the person's doors beside the closed ones stay grantable
                "GET /decision/api/collections/**", "POST /decision/api/collections/*/open",
                "POST /decision/api/collections/*/dpd", "POST /limits/api/limits/build/HLX-1",
                "POST /limits/api/limits/*/freeze",
                // the batches with no in-process schedule stay grantable to a job scheduler's narrowly scoped
                // client (DEPLOYMENT-HA-DR §7 "on demand (API)"); the scheduled ones above stay closed
                "POST /limits/api/limits/eod/run", "POST /counterparty/api/counterparties/rekyc/sweep",
                "POST /counterparty/api/initiation/auto-cleanup", "POST /decision/api/covenants/tracking/alerts/send",
                "POST /portfolio/api/cap/sweep", "POST /portfolio/api/portfolio/monitoring/sweep",
                "POST /portfolio/api/portfolio/monitoring/sweep/*",
                // the BI connector's two scopes (docs/API-PLATFORM.md §6)
                "GET /portfolio/api/reports/datasets", "GET /portfolio/api/reports/datasets/*/rows")) {
            assertNull(ApiClientScopes.internalOverlap(ApiClientScopes.parse(ok)), ok);
        }
        // ... and the gateway lets a client scoped to one of those batches through (no internal pattern matches)
        for (String[] batch : new String[][]{{"POST", "/limits/api/limits/eod/run"},
                {"POST", "/counterparty/api/counterparties/rekyc/sweep"}, {"POST", "/counterparty/api/initiation/auto-cleanup"},
                {"POST", "/decision/api/covenants/tracking/alerts/send"}, {"POST", "/portfolio/api/cap/sweep"},
                {"POST", "/portfolio/api/portfolio/monitoring/sweep"},
                {"POST", "/portfolio/api/portfolio/monitoring/sweep/HLX-1"}}) {
            assertNull(ApiClientScopes.internalFor(batch[0], batch[1]), batch[0] + " " + batch[1]);
            assertEquals(batch[0] + " " + batch[1],
                    ApiClientScopes.admitting(List.of(batch[0] + " " + batch[1]), batch[0], batch[1]));
        }
        List<String> bi = List.of("GET /portfolio/api/reports/datasets", "GET /portfolio/api/reports/datasets/*/rows");
        assertEquals("GET /portfolio/api/reports/datasets/*/rows",
                ApiClientScopes.admitting(bi, "GET", "/portfolio/api/reports/datasets/PIPELINE/rows"));
        assertNull(ApiClientScopes.internalFor("GET", "/portfolio/api/reports/datasets/PIPELINE/rows"));
        assertNull(ApiClientScopes.admitting(bi, "POST", "/portfolio/api/reports/run"));
        assertNull(ApiClientScopes.admitting(bi, "GET", "/portfolio/api/reports/definitions"));
        assertNull(ApiClientScopes.admitting(bi, "POST", "/portfolio/api/reports/datasets/PIPELINE/rows"));
    }
}
