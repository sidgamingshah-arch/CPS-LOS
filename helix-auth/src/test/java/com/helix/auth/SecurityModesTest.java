package com.helix.auth;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** Review 2026-12-23: an unknown or blank helix.security.mode stops the process; the three modes, in any case, start. */
class SecurityModesTest {

    @Test
    void unsetAndTheThreeModesInAnyCaseStart() {
        for (String ok : new String[]{null, "none", "NONE", "None", "oidc", "OIDC", "ldap", "Ldap"}) {
            assertNull(SecurityModes.refusal(ok), String.valueOf(ok));
        }
    }

    @Test
    void anythingElseIsRefusedNamingTheValueAndTheAllowedSet() {
        for (String bad : new String[]{"", " ", "bogus", "oidc ", " none", "saml", "none,oidc", "0"}) {
            String why = SecurityModes.refusal(bad);
            assertNotNull(why, "'" + bad + "'");
            assertTrue(why.startsWith("SECURITY_MODE_UNKNOWN: "), why);
            assertTrue(why.contains("'" + bad + "'"), why);
            assertTrue(why.contains("none") && why.contains("oidc") && why.contains("ldap"), why);
        }
    }

    @Test
    void theRefusalNamesWhereTheValueWasSetOnlyWhenTheCallerCanTell() {
        String fromJson = SecurityModes.refusal("saml", "\"helix.security.mode\" from property source \"spring.application.json\"");
        assertTrue(fromJson.contains("is 'saml', from \"helix.security.mode\" from property source \"spring.application.json\","),
                fromJson);
        String unknown = SecurityModes.refusal("saml", null);
        assertTrue(unknown.contains("is 'saml', which is not"), unknown);
        assertTrue(unknown.contains("(for example the environment variable HELIX_SECURITY_MODE)"), unknown);
        assertNull(SecurityModes.refusal("OIDC", "anywhere"));
    }
}
