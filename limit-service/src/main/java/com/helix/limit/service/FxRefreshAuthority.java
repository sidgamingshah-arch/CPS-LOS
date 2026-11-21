package com.helix.limit.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import org.springframework.stereotype.Component;

import java.util.Set;
import java.util.TreeSet;

/**
 * "May this principal move the platform's FX table at all?" — the role gate on every write to
 * {@link FxService}.
 *
 * <h2>Why this gate exists</h2>
 * <p>limit-service's rate table is not only the limit-revaluation input: decision-service converts a
 * cross-currency deal into the deal currency at this table to decide which DoA tier the deal reaches,
 * and cites it as the source of record ({@code limit-service /api/limits/eod/fx}). A rate written by
 * an RM, an unregistered principal or an AI agent therefore moved a credit-consequential routing
 * decision — {@code USD=0.0001} turns a large USD line into almost nothing and lands the deal on a
 * single signatory. The write path had no role check of any kind (any positive rate from any
 * {@code X-Actor}, which defaulted to {@code market.data}, a name with no ACTOR_ROLE record).</p>
 *
 * <h2>The rule</h2>
 * <ul>
 *   <li>The actor must be named (400 otherwise) and must hold one of {@link #PERMITTED_ROLES} in the
 *       ACTOR_ROLE master, resolved through helix-common's {@link ActorDirectory} (a verified
 *       credential for the same actor wins, as everywhere else). Anything else is a 403
 *       {@code forbiddenAutonomy}.</li>
 *   <li>An {@code AI_AGENT} holder is refused even if it also holds a permitted role: an FX rate is a
 *       deterministic input to the figure path, and no AI principal writes one.</li>
 *   <li><b>This gate never fails open.</b> {@link ActorDirectory#rolesFor} already denies on a
 *       directory outage under the default FAIL-CLOSED posture; under a governed FAIL-OPEN posture it
 *       answers {@code null}, and this gate still denies — an outage must not reopen the hole this
 *       closes.</li>
 *   <li>The permitted set is this compile-time set, not an ACTION_ROLE override, for the reason
 *       config-service's rule-pack sign-off gives: a single master edit must not be able to widen the
 *       gate on an input that decides an approval tier. (Its natural home is a
 *       {@code ProtectedAction.FX_RATE_REFRESH} constant in helix-common; until that lands, the key
 *       {@link #ACTION_KEY} and the role set live here.)</li>
 * </ul>
 * The size of a move is governed separately by {@link FxService}'s day band (cumulative over the UTC day);
 * a move outside it needs maker-checker, whose two legs must each be a named human ({@link #requireHuman}).
 */
@Component
public class FxRefreshAuthority {

    /** The action key named in refusals and on the FX view's policy block. */
    public static final String ACTION_KEY = "fx-rate-refresh";

    /** Treasury operations (the desk that owns the rate) or a dedicated market-data feed principal. */
    public static final Set<String> PERMITTED_ROLES = Set.of("TREASURY_OPS", "MARKET_DATA");

    /** The ACTOR_ROLE role that marks a principal as an AI agent. */
    public static final String AI_AGENT_ROLE = "AI_AGENT";

    private final ActorDirectory directory;

    public FxRefreshAuthority(ActorDirectory directory) {
        this.directory = directory;
    }

    /**
     * Authorises {@code actor} to write the FX table and returns the roles it holds (stamped on the
     * rate's provenance). Throws 400 when no actor is named, 403 otherwise when not permitted.
     */
    public Set<String> require(String actor) {
        if (ActorIdentity.isAbsent(actor)) {
            throw ApiException.badRequest("X-Actor is required to write the FX table (" + ACTION_KEY
                    + " needs one of " + HumanText.sorted(PERMITTED_ROLES) + ")");
        }
        Set<String> roles = directory.rolesFor(actor);   // FAIL-CLOSED posture: throws 403 on an outage
        if (roles == null) {
            // Governed FAIL-OPEN posture with no directory snapshot: still deny. A rate written during
            // an outage would drive DoA routing with nobody provably allowed to have written it.
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' cannot be authorised for " + ACTION_KEY
                    + " — the ACTOR_ROLE directory is unavailable, and an FX rate is never written on an "
                    + "outage whatever the posture");
        }
        if (roles.contains(AI_AGENT_ROLE)) {
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' holds the " + AI_AGENT_ROLE
                    + " role — an AI agent cannot write the FX table (" + ACTION_KEY + ")");
        }
        if (roles.stream().noneMatch(PERMITTED_ROLES::contains)) {
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' does not hold a role permitted to perform "
                    + ACTION_KEY + " (needs one of " + HumanText.sorted(PERMITTED_ROLES) + "; has " + HumanText.sorted(roles)
                    + ") — see the ACTOR_ROLE master; the FX table drives limit revaluation and cross-currency "
                    + "DoA routing");
        }
        return new TreeSet<>(roles);
    }

    /**
     * {@link #require} plus the named-human rule a maker-checker leg needs: a system principal
     * ({@code system} / {@code engine} / {@code system.*} / {@code engine.*}) may feed an in-band rate
     * but is never the maker or checker of an out-of-band move.
     */
    public Set<String> requireHuman(String actor, String leg) {
        Set<String> roles = require(actor);
        if (ActorIdentity.isSystemPrincipal(actor)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' is a system principal, not a named human — the "
                    + leg + " of an FX move outside the single-refresh band must be a person");
        }
        return roles;
    }
}
