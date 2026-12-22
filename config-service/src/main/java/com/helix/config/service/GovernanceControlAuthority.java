package com.helix.config.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.security.AuthContext;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.MasterRecordRepository;
import org.springframework.stereotype.Component;

import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * "May this person change WHO MAY ACT at all?" — the role gate on the governance-control masters,
 * resolved IN-PROCESS like {@link RulePackSignoffAuthority}.
 *
 * <h2>The defect this closes</h2>
 * <p>Four master types are not reference data but authority itself:</p>
 * <ul>
 *   <li>{@code GOVERNANCE_POSTURE} — whether a role-gated write is DENIED or ALLOWED while the
 *       directory is unreachable (the fail-closed default is only as strong as the path that can
 *       flip it to fail-open);</li>
 *   <li>{@code ACTOR_ROLE} — who holds which role, i.e. who may perform every ProtectedAction;</li>
 *   <li>{@code ACTION_ROLE} — which roles each ProtectedAction admits (an override can widen
 *       {@code workflow-advance} or {@code committee-vote});</li>
 *   <li>{@code ASSIGNMENT_POOL} — the members / supervisors of a work queue, which since the
 *       routed-owner door is an authority grant: a name added to {@code analyst.queue} may close
 *       SPREAD_CONFIRM.</li>
 * </ul>
 * <p>Before this gate the generic master path checked only {@code maker != checker}, refused no AI or
 * system principal, and defaulted a missing {@code X-Actor} to {@code master.maker} /
 * {@code master.checker} — so two header-less requests, or any two invented names, could flip the
 * posture to fail-open, grant themselves CREDIT_HEAD, or put themselves on a queue.</p>
 *
 * <h2>The rule</h2>
 * <ol>
 *   <li><b>A named human.</b> A system principal ({@link ActorIdentity#isSystemPrincipal}), an
 *       {@value RulePackSignoffAuthority#AI_AGENT_ROLE} holder, or an identity whose ACTOR_ROLE record
 *       DECLARES {@code payload.principalKind} SERVICE or AI_AGENT (P0-3c, {@link PrincipalKind} — whatever
 *       its name looks like and whatever roles it holds) is refused as maker AND as checker
 *       (403 {@code forbiddenAutonomy} naming the declared kind).</li>
 *   <li><b>A named role, on both sides.</b> The maker must hold one of {@link #MAKER_ROLES} and the
 *       checker one of {@link #CHECKER_ROLES}, read from the ACTOR_ROLE master (or a verified
 *       credential for the same actor) — 403 otherwise. The role sets are fixed HERE, in code, and
 *       no ACTION_ROLE record can widen them: an ACTION_ROLE edit is itself one of the changes this
 *       gate governs, so letting it relax the gate would make the gate circular.</li>
 *   <li><b>Not your own access.</b> Nobody is maker or checker of a change to their OWN ACTOR_ROLE
 *       record — a grant always takes two OTHER role holders (403).</li>
 *   <li><b>The maker is re-verified at approval.</b> A record still PENDING from before this gate
 *       (or whose maker has since lost the role) is not approvable (409); a governed checker can
 *       still reject it, so the queue cannot wedge.</li>
 * </ol>
 * <p>Name-equality SoD ({@code maker != checker}) stays exactly where it was, in
 * {@link MasterDataService}; this gate adds WHO, not HOW MANY.</p>
 *
 * <p>Like {@link RulePackSignoffAuthority} there is no outage branch: the ACTOR_ROLE master lives in
 * this service's own database, so the gate cannot fail open. It reads the repository directly
 * rather than through {@link MasterDataService}, which calls it (no bean cycle).</p>
 */
@Component
public class GovernanceControlAuthority {

    /** The master types whose payload IS an authority grant rather than reference data. */
    public static final Set<String> GOVERNED_TYPES =
            Set.of("GOVERNANCE_POSTURE", "ACTOR_ROLE", "ACTION_ROLE", "ASSIGNMENT_POOL",
                    // Theme R: who may sign in how (lockout, session cap, step-up) and which API client reaches what.
                    "LOGIN_POLICY", "API_CLIENT");

    /** The access-administration role: user / role / queue / posture maintenance. */
    public static final String ACCESS_ADMIN_ROLE = "ACCESS_ADMIN";

    /** Roles permitted to MAKE a governance-control change. Code-fixed; see the class comment. */
    public static final Set<String> MAKER_ROLES = Set.of(ACCESS_ADMIN_ROLE);

    /** Roles permitted to CHECK (approve / reject) a governance-control change. Code-fixed. */
    public static final Set<String> CHECKER_ROLES = Set.of(ACCESS_ADMIN_ROLE);

    private static final String ACTOR_ROLE = "ACTOR_ROLE";
    private static final String ACTIVE = "ACTIVE";

    private final MasterRecordRepository repo;

    public GovernanceControlAuthority(MasterRecordRepository repo) {
        this.repo = repo;
    }

    /** True when {@code masterType} is one of the governance-control types (case-insensitive). */
    public static boolean isGoverned(String masterType) {
        return masterType != null && GOVERNED_TYPES.contains(masterType.toUpperCase(Locale.ROOT));
    }

    /**
     * The actor's roles: a verified credential for the same actor first, else the union of
     * {@code payload.roles} over the ACTIVE ACTOR_ROLE records keyed exactly by the actor — the same
     * semantics as {@code ActorDirectory} and {@link RulePackSignoffAuthority#rolesFor}.
     */
    public Set<String> rolesFor(String actor) {
        AuthContext.Identity authed = AuthContext.current();
        if (authed != null && authed.actor() != null && authed.actor().equals(actor)) {
            return new TreeSet<>(authed.roles());
        }
        Set<String> roles = new TreeSet<>();
        if (ActorIdentity.isAbsent(actor)) return roles;
        for (MasterRecord r : repo.findByMasterTypeAndStatusOrderByRecordKeyAsc(ACTOR_ROLE, ACTIVE)) {
            if (!actor.equals(r.getRecordKey())) continue;
            Map<String, Object> p = r.getPayload();
            Object raw = p == null ? null : p.get("roles");
            if (raw instanceof Iterable<?> list) {
                for (Object role : list) if (role != null) roles.add(String.valueOf(role));
            }
        }
        return roles;
    }

    /**
     * The principal kind the ACTOR_ROLE master DECLARES for this actor ({@code payload.principalKind} on an
     * ACTIVE record keyed exactly by the actor; the last parseable declaration wins, as in
     * {@code ActorDirectory#principalKind} and {@link RulePackSignoffAuthority#declaredKind}); {@code null}
     * when no record declares one.
     */
    public PrincipalKind declaredKind(String actor) {
        if (ActorIdentity.isAbsent(actor)) return null;
        PrincipalKind declared = null;
        for (MasterRecord r : repo.findByMasterTypeAndStatusOrderByRecordKeyAsc(ACTOR_ROLE, ACTIVE)) {
            if (!actor.equals(r.getRecordKey())) continue;
            PrincipalKind k = PrincipalKind.parse(r.getPayload() == null ? null : r.getPayload().get("principalKind"));
            if (k != null) declared = k;
        }
        return declared;
    }

    /**
     * Refuses a MAKER of a governance-control change (no-op for every other type): a system or AI
     * principal, an actor holding none of {@link #MAKER_ROLES}, or the subject of an ACTOR_ROLE record.
     */
    public void requireMaker(String masterType, String recordKey, String actor) {
        if (!isGoverned(masterType)) return;
        String type = masterType.toUpperCase(Locale.ROOT);
        requireHuman(type, actor, "author");
        requireRole(type, actor, MAKER_ROLES, "make");
        requireNotSubject(type, recordKey, actor, "propose");
    }

    /**
     * Refuses a CHECKER (approve or reject) of a governance-control record — same three rules as the
     * maker, against {@link #CHECKER_ROLES}. {@code decision} is "approve" or "reject", for the text.
     */
    public void requireChecker(MasterRecord record, String actor, String decision) {
        if (record == null || !isGoverned(record.getMasterType())) return;
        String type = record.getMasterType().toUpperCase(Locale.ROOT);
        requireHuman(type, actor, decision);
        requireRole(type, actor, CHECKER_ROLES, "check");
        requireNotSubject(type, record.getRecordKey(), actor, decision);
    }

    /**
     * At approval, the record's MAKER is re-verified: a pending governance-control record whose maker
     * is not (or is no longer) a governed maker cannot become ACTIVE. 409 — the record's state, not
     * the checker, is what is wrong; a governed checker can still reject it.
     */
    public void requireApprovableMaker(MasterRecord record) {
        if (record == null || !isGoverned(record.getMasterType())) return;
        String type = record.getMasterType().toUpperCase(Locale.ROOT);
        String maker = record.getMaker();
        String why = null;
        if (ActorIdentity.isSystemPrincipal(maker)) {
            why = "its maker '" + (maker == null ? "" : maker) + "' is a system principal, not a named human";
        } else {
            Set<String> roles = rolesFor(maker);
            PrincipalKind declared = declaredKind(maker);
            if (roles.contains(RulePackSignoffAuthority.AI_AGENT_ROLE)) {
                why = "its maker '" + maker + "' holds the " + RulePackSignoffAuthority.AI_AGENT_ROLE + " role";
            } else if (declared != null && !declared.isHuman()) {
                why = "its maker '" + maker + "' is declared principalKind " + declared.name()
                        + " in the ACTOR_ROLE master, not a named human";
            } else if (roles.stream().noneMatch(MAKER_ROLES::contains)) {
                why = "its maker '" + maker + "' holds none of " + HumanText.sorted(MAKER_ROLES) + " (holds "
                        + HumanText.sorted(roles) + ")";
            } else if (isSubject(type, record.getRecordKey(), maker)) {
                why = "its maker '" + maker + "' is the actor whose roles it changes";
            }
        }
        if (why != null) {
            throw ApiException.conflict(type + "/" + record.getRecordKey() + " v" + record.getVersion()
                    + " cannot be approved: " + why + ". " + type + " is a governance-control master — its "
                    + "maker must be a named human holding one of " + HumanText.sorted(MAKER_ROLES) + " (see the ACTOR_ROLE master). "
                    + "Reject it and resubmit it under a governed maker.");
        }
    }

    // ---- the three rules -------------------------------------------------------------------------

    private void requireHuman(String type, String actor, String verb) {
        if (ActorIdentity.isSystemPrincipal(actor)) {
            throw ApiException.forbiddenAutonomy("'" + (actor == null ? "" : actor) + "' is a system principal "
                    + "(system / engine / system.* / engine.*), not a named human — " + type + " is a "
                    + "governance-control master and only a named human may " + verb + " a change to it");
        }
        if (rolesFor(actor).contains(RulePackSignoffAuthority.AI_AGENT_ROLE)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' holds the " + RulePackSignoffAuthority.AI_AGENT_ROLE
                    + " role — an AI agent cannot " + verb + " a change to " + type
                    + ", a governance-control master (who may act is never decided by an agent)");
        }
        PrincipalKind declared = declaredKind(actor);
        if (declared == PrincipalKind.SERVICE) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' is declared principalKind SERVICE in the "
                    + "ACTOR_ROLE master — a service integration, not a named human, whatever its name looks like "
                    + "or roles it holds; " + type + " is a governance-control master and only a named human may "
                    + verb + " a change to it");
        }
        if (declared == PrincipalKind.AI_AGENT) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' is declared principalKind AI_AGENT in the "
                    + "ACTOR_ROLE master — an AI agent cannot " + verb + " a change to " + type
                    + ", a governance-control master (who may act is never decided by an agent)");
        }
    }

    private void requireRole(String type, String actor, Set<String> permitted, String side) {
        Set<String> roles = rolesFor(actor);
        if (roles.stream().anyMatch(permitted::contains)) return;
        throw ApiException.forbiddenAutonomy("Actor '" + actor + "' may not " + side + " a " + type + " change: "
                + type + " is a governance-control master (it decides who may act), so its maker and checker "
                + "must each hold one of " + HumanText.sorted(permitted) + " (has " + HumanText.sorted(roles) + ") — see the ACTOR_ROLE master. "
                + "These role sets are fixed in config-service; an ACTION_ROLE override does not widen them");
    }

    private void requireNotSubject(String type, String recordKey, String actor, String verb) {
        if (isSubject(type, recordKey, actor)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' may not " + verb + " a change to their OWN "
                    + "ACTOR_ROLE record — a role grant needs two OTHER holders of one of " + HumanText.sorted(CHECKER_ROLES)
                    + " (segregation of duties)");
        }
    }

    /** True when the record is the actor's own ACTOR_ROLE entry (canonical, case-insensitive). */
    private static boolean isSubject(String type, String recordKey, String actor) {
        return ACTOR_ROLE.equals(type) && ActorIdentity.same(recordKey, actor);
    }
}
