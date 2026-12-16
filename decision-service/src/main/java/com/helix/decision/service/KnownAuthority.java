package com.helix.decision.service;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;

/**
 * AN AUTHORITY OFF THE LADDER IS SATISFIABLE BY NOBODY — the guard every {@code rank(role) >= rank(required)}
 * check outside {@link DecisionService} runs before it ranks anybody (the same rule as
 * {@code DecisionService.refuseUnknownRequiredAuthority}).
 *
 * <p>{@link Authorities#rank} reads an authority it does not know as {@code -1}, so a rank check against an
 * off-ladder REQUIRED authority let ANY role through — the lowest, a role the ladder has never heard of, an actor
 * holding no role at all. Today's router refuses to route onto one ({@code DoaRouter.refuseUnknownAuthority}),
 * but a row routed before that (a noting, a country renewal, a write-off, an amendment, under an active pack the
 * validator never re-judged) still carries it. Refused fail-closed (409 {@code UNKNOWN_AUTHORITY}, naming it)
 * BEFORE the directory is read — so a directory outage cannot fail it open either — and before anything is
 * written: the row stays where it is until it is re-routed under a pack whose authorities are on the ladder.</p>
 */
final class KnownAuthority {

    private KnownAuthority() {
    }

    /**
     * @param requiredAuthority the stored authority the action is ranked against
     * @param subject           what carries it, for the refusal ("noting NTG-…", "write-off on case 12")
     * @param exit              what the operator can do instead ("re-propose the write-off", …)
     */
    static void require(String requiredAuthority, String subject, String exit) {
        if (Authorities.isKnown(requiredAuthority)) {
            return;
        }
        throw ApiException.conflict("UNKNOWN_AUTHORITY: " + subject + " requires '" + requiredAuthority
                + "', which is not an authority of the delegated-authority ladder ("
                + HumanText.sorted(Authorities.known()) + ") — no role can be ranked against it, so no actor can"
                + " be shown to hold it and nothing is recorded. " + exit);
    }
}
