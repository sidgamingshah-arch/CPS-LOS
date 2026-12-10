package com.helix.config.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.security.AuthContext;
import com.helix.common.web.HumanText;
import com.helix.config.entity.MasterRecord;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.TreeSet;

/**
 * "May this person sign a rule pack at all?" — the role gate on rule-pack sign-off
 * (REVIEW-ASSESSMENT (i)#13), resolved IN-PROCESS.
 *
 * <p>Every other service asks helix-common's {@code ActorDirectory}, which fetches the ACTOR_ROLE
 * master from config-service over HTTP. config-service owns that master and deliberately carries no
 * {@code helix.config-service.base-url} (it would instantiate the directory, the AI-governance client
 * and the notification resolvers against itself), so this component reads the same records through
 * {@link MasterDataService} directly. The semantics mirror {@code ActorDirectory}:
 * <ul>
 *   <li>a verified credential ({@link AuthContext}) for the same actor wins over the master;</li>
 *   <li>otherwise the roles are the union of {@code payload.roles} over the ACTIVE ACTOR_ROLE records
 *       whose recordKey equals the actor exactly;</li>
 *   <li>the refusal text names the action key and the masters, like {@code ActorDirectory.require}.</li>
 * </ul>
 * There is no outage branch: the master lives in the same database, so this gate cannot fail open.</p>
 *
 * <p><b>One deliberate difference.</b> For the two rule-pack sign-off actions the permitted role set
 * is the {@link ProtectedAction} enum's, NOT an ACTION_ROLE override. An ACTION_ROLE edit is a single
 * maker-checker change, and it must not be able to widen a gate that exists to require two signers.
 * A divergent ACTION_ROLE record is logged, never honoured (phase-1 decision, ALIGNMENT-DECISIONS).</p>
 *
 * <p><b>Non-human principals.</b> Refused by the platform's principal kind (P0-3c,
 * {@link PrincipalKind}), resolved in-process in the same order as {@code ActorDirectory#principalKind}:
 * the system-principal NAME rule ({@link ActorIdentity#isSystemPrincipal}), then the ACTOR_ROLE record's
 * DECLARED {@code payload.principalKind} (an identity declared SERVICE or AI_AGENT is refused as maker and
 * signer whatever its name looks like), then the {@code AI_AGENT} ACTOR_ROLE role.</p>
 */
@Component
public class RulePackSignoffAuthority {

    /** The ACTOR_ROLE role that marks a principal as an AI agent ({@link PrincipalKind#AI_AGENT_ROLE}). */
    public static final String AI_AGENT_ROLE = PrincipalKind.AI_AGENT_ROLE;

    private static final Logger log = LoggerFactory.getLogger(RulePackSignoffAuthority.class);

    private final MasterDataService masters;

    public RulePackSignoffAuthority(MasterDataService masters) {
        this.masters = masters;
    }

    /** The actor's roles: a verified credential for the same actor first, else the ACTOR_ROLE master. */
    public Set<String> rolesFor(String actor) {
        AuthContext.Identity authed = AuthContext.current();
        if (authed != null && authed.actor() != null && authed.actor().equals(actor)) {
            return new TreeSet<>(authed.roles());
        }
        Set<String> roles = new TreeSet<>();
        if (ActorIdentity.isAbsent(actor)) return roles;
        for (MasterRecord r : masters.listActive("ACTOR_ROLE")) {
            if (!actor.equals(r.getRecordKey())) continue;
            Object raw = r.getPayload() == null ? null : r.getPayload().get("roles");
            if (raw instanceof Iterable<?> list) {
                for (Object role : list) if (role != null) roles.add(String.valueOf(role));
            }
        }
        return roles;
    }

    /** The roles permitted to perform a rule-pack sign-off action: the enum's set (see the class comment). */
    public Set<String> allowedRolesFor(ProtectedAction action) {
        Set<String> enumRoles = new TreeSet<>(action.allowedRoles());
        try {
            for (MasterRecord r : masters.listActive("ACTION_ROLE")) {
                if (!action.key().equals(r.getRecordKey())) continue;
                Map<String, Object> p = r.getPayload();
                if (p != null && p.get("roles") instanceof Iterable<?> list) {
                    Set<String> override = new TreeSet<>();
                    for (Object o : list) if (o != null) override.add(String.valueOf(o));
                    if (!override.isEmpty() && !override.equals(enumRoles)) {
                        log.warn("ACTION_ROLE/{} lists {} but rule-pack sign-off honours the enum's {} — an "
                                + "ACTION_ROLE edit cannot widen a dual-signed gate", action.key(), override, enumRoles);
                    }
                }
            }
        } catch (RuntimeException e) {
            log.warn("Could not read ACTION_ROLE/{} for the divergence check: {}", action.key(), e.toString());
        }
        return enumRoles;
    }

    /**
     * The principal kind the ACTOR_ROLE master DECLARES for this actor ({@code payload.principalKind} on an
     * ACTIVE record whose recordKey equals the actor exactly; the last parseable declaration wins, as in
     * {@code ActorDirectory#principalKind}); {@code null} when no record declares one.
     */
    public PrincipalKind declaredKind(String actor) {
        if (ActorIdentity.isAbsent(actor)) return null;
        PrincipalKind declared = null;
        for (MasterRecord r : masters.listActive("ACTOR_ROLE")) {
            if (!actor.equals(r.getRecordKey())) continue;
            PrincipalKind k = PrincipalKind.parse(r.getPayload() == null ? null : r.getPayload().get("principalKind"));
            if (k != null) declared = k;
        }
        return declared;
    }

    /**
     * The actor's principal kind, resolved IN-PROCESS in the order helix-common's
     * {@code ActorDirectory#principalKind} uses (see {@link PrincipalKind}): the NAME rule, then the
     * ACTOR_ROLE record's declared kind, then the {@value #AI_AGENT_ROLE} role (which wins over a declared
     * HUMAN — the stricter, non-human reading), else HUMAN. No outage branch: the master is local.
     */
    public PrincipalKind principalKind(String actor) {
        PrincipalKind byName = PrincipalKind.byName(actor);
        if (byName != null) return byName;
        PrincipalKind declared = declaredKind(actor);
        if (declared == PrincipalKind.SERVICE) return declared;
        if (declared == PrincipalKind.AI_AGENT || rolesFor(actor).contains(AI_AGENT_ROLE)) return PrincipalKind.AI_AGENT;
        return PrincipalKind.HUMAN;
    }

    /**
     * A refusal when the actor is not a human who may author, import or sign a rule pack at all: a system
     * principal by NAME, an identity the ACTOR_ROLE master DECLARES {@code principalKind} SERVICE or AI_AGENT
     * (whatever its name looks like — P0-3c), or an {@value #AI_AGENT_ROLE} role holder. Every caller turns
     * it into a 403 {@code forbiddenAutonomy}.
     */
    public Optional<String> principalRefusal(String actor) {
        if (ActorIdentity.isSystemPrincipal(actor)) {
            return Optional.of("'" + (actor == null ? "" : actor) + "' is a system principal (system / engine / "
                    + "system.* / engine.*), not a named human — a rule pack needs a human maker and human signers");
        }
        PrincipalKind declared = declaredKind(actor);
        if (declared == PrincipalKind.SERVICE) {
            return Optional.of("'" + actor + "' is declared principalKind SERVICE in the ACTOR_ROLE master — a service "
                    + "integration, not a named human, whatever its name looks like; a rule pack needs a human maker "
                    + "and human signers");
        }
        if (rolesFor(actor).contains(AI_AGENT_ROLE)) {
            return Optional.of("'" + actor + "' holds the " + AI_AGENT_ROLE + " role — an AI agent cannot author, "
                    + "import, or sign off a rule pack");
        }
        if (declared == PrincipalKind.AI_AGENT) {
            return Optional.of("'" + actor + "' is declared principalKind AI_AGENT in the ACTOR_ROLE master — an AI "
                    + "agent cannot author, import, or sign off a rule pack");
        }
        return Optional.empty();
    }

    /** A refusal when the actor holds none of the roles the action permits. */
    public Optional<String> roleRefusal(String actor, ProtectedAction action) {
        Set<String> roles = rolesFor(actor);
        Set<String> permitted = allowedRolesFor(action);
        if (roles.stream().anyMatch(permitted::contains)) return Optional.empty();
        return Optional.of("Actor '" + actor + "' does not hold a role permitted to perform " + action.key()
                + " (needs one of " + HumanText.sorted(permitted) + "; has " + HumanText.sorted(roles) + ") — see the ACTOR_ROLE master (for rule-pack "
                + "sign-off the permitted roles are the ProtectedAction catalogue's; an ACTION_ROLE override is not "
                + "honoured)");
    }
}
