package com.helix.config.service;

import com.helix.common.actor.ActorIdentity;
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
 * <p><b>Non-human principals.</b> Refused by the two mechanisms that exist today: the platform's
 * system-principal NAME rule ({@link ActorIdentity#isSystemPrincipal}) and the {@code AI_AGENT}
 * ACTOR_ROLE role. A full principal kind (HUMAN / SERVICE / AI_AGENT, review item P0-3c) is not built;
 * it is recorded as open.</p>
 */
@Component
public class RulePackSignoffAuthority {

    /** The ACTOR_ROLE role that marks a principal as an AI agent (workflow-service ActorTypeResolver). */
    public static final String AI_AGENT_ROLE = "AI_AGENT";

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

    /** A refusal when the actor is not a human who may sign at all (system principal or AI agent). */
    public Optional<String> principalRefusal(String actor) {
        if (ActorIdentity.isSystemPrincipal(actor)) {
            return Optional.of("'" + (actor == null ? "" : actor) + "' is a system principal (system / engine / "
                    + "system.* / engine.*), not a named human — a rule pack needs a human maker and human signers");
        }
        if (rolesFor(actor).contains(AI_AGENT_ROLE)) {
            return Optional.of("'" + actor + "' holds the " + AI_AGENT_ROLE + " role — an AI agent cannot author, "
                    + "import, or sign off a rule pack");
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
