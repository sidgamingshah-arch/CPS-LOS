package com.helix.common.auth;

import com.helix.auth.SessionToken;

import java.util.Optional;

/**
 * helix-common's entry to the platform's session credential. The codec itself is
 * {@link SessionToken} in the dependency-free {@code helix-auth} module, which the reactive gateway
 * verifies with too (review SEC-07 + ENG-05, 2026-12-13: the gateway used to carry its own copy, kept
 * "in lockstep" by hand). This class only forwards; it holds no format of its own.
 *
 * <p>Roles are NOT carried in the token; they resolve from the {@code ACTOR_ROLE} directory at
 * enforcement time, so a role change needs no re-issue.</p>
 */
public final class AuthToken {

    private AuthToken() { }

    /** Mints a token for {@code subject} valid for {@code ttlSeconds}, with a fresh jti and the given iss / aud. */
    public static String mint(String secret, String subject, long ttlSeconds, String issuer, String audience) {
        return SessionToken.mint(secret, subject, ttlSeconds, issuer, audience);
    }

    /** Verifies signature, every claim, issuer, audience and expiry. Empty when refused. */
    public static Optional<SessionToken.Claims> verify(String secret, String token, String issuer, String audience) {
        return SessionToken.verify(secret, token, issuer, audience);
    }
}
