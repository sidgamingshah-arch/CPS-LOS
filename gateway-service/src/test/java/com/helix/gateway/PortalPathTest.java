package com.helix.gateway;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * U3a: the two token-less prefixes. The RFI portal ({@code /counterparty/api/portal/<token>…}) is unchanged; the bank's
 * own application page ({@code /origination/api/portal/applications}, exact or followed by '/') is matched by an exact
 * prefix test and must also be in normal form.
 */
class PortalPathTest {

    private static final String APP = AuthGlobalFilter.PORTAL_APPLICATION_PREFIX;

    private static boolean appNormal(String raw) {
        return AuthGlobalFilter.isNormalPortalPath(raw, APP, true);
    }

    @Test
    void applicationPrefixAcceptsTheExactPathAndItsDoors() {
        for (String raw : new String[]{APP, APP + "/", APP + "/form", APP + "/captcha", APP + "/status",
                APP + "/more-documents"}) {
            assertTrue(AuthGlobalFilter.isPortalApplicationPath(raw), raw + " is under the application prefix");
            assertTrue(appNormal(raw), raw + " is normal");
        }
    }

    @Test
    void applicationPrefixIsExact() {
        for (String raw : new String[]{"/origination/api/portal/applicationsX", "/origination/api/portal/xyz",
                "/origination/api/portal/", "/origination/api/portal/applications;x",
                "/origination/api/portal/%61pplications", "/origination/api/applications", null}) {
            assertFalse(AuthGlobalFilter.isPortalApplicationPath(raw), raw + " is outside the application prefix");
        }
    }

    @Test
    void nonNormalPathsUnderTheApplicationPrefixAreRefused() {
        for (String raw : new String[]{APP + "/..", APP + "/../applications", APP + "/form/..", APP + "/.",
                APP + "/%2e%2e", APP + "/%2E%2E/x", APP + "/form;x", APP + "/form;", APP + "/\\..", APP + "/form\\x",
                APP + "//form", APP + "//", APP + "/form//", APP + "/%66orm"}) {
            assertTrue(AuthGlobalFilter.isPortalApplicationPath(raw), raw + " enters the branch");
            assertFalse(appNormal(raw), raw + " is refused");
        }
    }

    @Test
    void theRfiPrefixIsUnchanged() {
        String p = AuthGlobalFilter.PORTAL_PREFIX;
        assertFalse(AuthGlobalFilter.isNormalPortalPath(p), "the bare RFI prefix with no token is refused");
        assertTrue(AuthGlobalFilter.isNormalPortalPath(p + "abcDEF123_-"));
        assertTrue(AuthGlobalFilter.isNormalPortalPath(p + "abcDEF123_-/captcha"));
        assertTrue(AuthGlobalFilter.isNormalPortalPath(p + "abc/"));
        for (String raw : new String[]{p + "..", p + "abc/..", p + "%2e%2e", p + "abc;x", p + "abc\\x", p + "abc//x",
                p + "/abc"}) {
            assertFalse(AuthGlobalFilter.isNormalPortalPath(raw), raw + " is refused");
        }
        // The application prefix is never normal under the RFI prefix's rule, and vice versa.
        assertFalse(AuthGlobalFilter.isNormalPortalPath(APP));
        assertFalse(appNormal(p + "abc"));
    }
}
