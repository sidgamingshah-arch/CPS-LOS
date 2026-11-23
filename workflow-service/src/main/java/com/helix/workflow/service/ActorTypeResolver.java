package com.helix.workflow.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import java.util.Locale;

/**
 * The single server-side authority on <b>what kind of actor</b> performed a workflow act.
 *
 * <h2>Why this exists</h2>
 * <p>{@code POST /api/workflow/instances/{ref}/advance} used to take {@code actorType} from the
 * REQUEST BODY and persist it verbatim — onto the stage's {@code completedByType}, onto the
 * append-only {@link com.helix.workflow.entity.WorkflowTransition} row, and into the audit trail's
 * {@code actorType}. A bare {@code {"actorType":"AI"}} therefore wrote {@code AI} into the
 * append-only trail on the caller's say-so: no credential, no allowlist, no model, nothing. The
 * {@code humanGate} / {@code autonomy=D} guards 403 a non-HUMAN actor, so the gated stages were
 * protected — but every ORDINARY stage (the seeded IN-RBI mid-corporate pack's {@code INTAKE} is
 * {@code autonomy=A, humanGate=false}) was forgeable. That is a forgery vector for the exact field
 * this platform exists to make trustworthy, and it is closed here: the type now follows the
 * PRINCIPAL, which the body cannot choose.</p>
 *
 * <p>{@code TaskController.derivedActorType} already decided the same question this way for the
 * case-management surface ("Server-derived actorType: SYSTEM for a system principal, HUMAN
 * otherwise (never trust the body)"). This is that rule, shared, plus the AI case below.</p>
 *
 * <h2>One classification, platform-wide (P0-3c)</h2>
 * <p>The KIND of principal is helix-common's {@link PrincipalKind}, resolved by
 * {@link ActorDirectory#principalKind}: the system-principal NAME rule first, then the ACTOR_ROLE
 * record's DECLARED {@code payload.principalKind}, then the {@value #AI_AGENT_ROLE} role, else HUMAN.
 * This class maps that kind onto the workflow trail's vocabulary ({@code SERVICE -> SYSTEM},
 * {@code AI_AGENT -> AI}, {@code HUMAN -> HUMAN}) and keeps no name heuristics of its own, so a
 * principal is classified the same way here as in every other service. The visible change from the
 * earlier copy of the rules is the DECLARED kind: an identity the governed ACTOR_ROLE master declares
 * {@code SERVICE} is recorded {@code SYSTEM} although its name is not {@code system.*}, and one declared
 * {@code AI_AGENT} is recorded {@code AI} without holding the role. A held {@value #AI_AGENT_ROLE} role
 * still wins over a declared HUMAN (the stricter, non-human reading).</p>
 *
 * <h2>The legitimate AI case</h2>
 * <p>Refusing every AI claim would replace over-claiming with UNDER-claiming: an AI agent
 * integration that genuinely advances a stage would be recorded as a named human (if it acts under
 * its own name) or as SYSTEM (if it borrows a system principal), and a real AI act would vanish
 * from the trail. So an AI agent can still be recorded as AI — it just has to BE one, server-side:
 * the {@code ACTOR_ROLE} master (maker-checker governed in config-service, resolved through
 * {@link ActorDirectory}) must declare it {@code principalKind: AI_AGENT} or grant it the
 * {@value #AI_AGENT_ROLE} role. Under {@code helix.security.mode=oidc|ldap} the roles are answered
 * from the request's VERIFIED credential ({@code AuthContext}) rather than the directory.</p>
 *
 * <h2>Failure directions</h2>
 * <ul>
 *   <li>Directory unavailable ({@code principalKind} returns {@code null} on the fail-open posture)
 *       or throwing (fail-closed posture): a directory-only kind (a declared SERVICE / AI_AGENT, the
 *       AI_AGENT role) is UNPROVEN, never granted, and the principal reads HUMAN — the reading every
 *       role gate then checks. An outage can never mint an AI or SYSTEM attribution; the NAME rule
 *       needs no directory and still answers SYSTEM.</li>
 *   <li>A caller that declares {@code AI} and cannot be corroborated is REFUSED (403) rather than
 *       quietly downgraded, so a genuine AI integration whose directory record is missing fails
 *       loudly instead of being mis-stamped HUMAN.</li>
 *   <li>Residual, and deliberately not papered over: {@code X-Actor} itself is unauthenticated on
 *       the shipped {@code helix.security.mode=none} profile. This class makes actorType follow
 *       the principal, which is the identity the whole platform already binds the trail to; it does
 *       not invent a credential for that header. An AI agent that declares nothing while the
 *       directory is down is still stamped HUMAN — declaring {@code AI} is what makes that case
 *       loud.</li>
 * </ul>
 */
@Component
public class ActorTypeResolver {

    /** The ACTOR_ROLE role that marks a principal as an AI agent ({@link PrincipalKind#AI_AGENT_ROLE}). */
    public static final String AI_AGENT_ROLE = PrincipalKind.AI_AGENT_ROLE;

    private static final Logger log = LoggerFactory.getLogger(ActorTypeResolver.class);

    /** Null when config-service has no base-url configured (the bean is @ConditionalOnProperty). */
    private final ActorDirectory directory;

    public ActorTypeResolver(@Autowired(required = false) ActorDirectory directory) {
        this.directory = directory;
    }

    /**
     * The actorType of this request's principal, decided server-side and never from a body field:
     * its {@link PrincipalKind} on the trail's vocabulary — {@code SYSTEM} for a SERVICE principal (by
     * name, or declared by the ACTOR_ROLE master), {@code AI} for an AI_AGENT (declared, or holding the
     * role), {@code HUMAN} otherwise.
     */
    public String derive(String actor) {
        return actorTypeOf(kindOf(actor));
    }

    /**
     * The platform's principal kind for this actor ({@link ActorDirectory#principalKind}) with this
     * resolver's safe directions applied: the NAME rule answers without a directory read; a directory
     * that is absent, unavailable or throwing yields {@link PrincipalKind#HUMAN}, never a non-human kind
     * it could not prove.
     */
    public PrincipalKind kindOf(String actor) {
        PrincipalKind byName = PrincipalKind.byName(actor);
        if (byName != null) {
            return byName;
        }
        DirectoryPin.Pin pin = DirectoryPin.forActor(actor);
        if (pin != null) {
            return pin.kind();   // read before the write transaction opened (#302), with the same safe directions
        }
        if (directory == null) {
            return PrincipalKind.HUMAN;
        }
        try {
            PrincipalKind kind = directory.principalKind(actor);
            if (kind == null) {
                return PrincipalKind.HUMAN;
            }
            if (kind == PrincipalKind.HUMAN && holdsAiAgentRoleIgnoringCase(actor)) {
                // This resolver always read the role case-insensitively; ActorDirectory compares it exactly.
                // Kept, so the delegation never turns a principal this class read as AI into a HUMAN that a
                // humanGate stage would admit — it can only ever move a reading toward non-human.
                return PrincipalKind.AI_AGENT;
            }
            return kind;
        } catch (RuntimeException e) {
            log.warn("ACTOR_ROLE lookup failed for '{}' ({}) — reading it as HUMAN, not as a directory-declared"
                    + " SERVICE / AI_AGENT principal", actor, e.getMessage());
            return PrincipalKind.HUMAN;
        }
    }

    private boolean holdsAiAgentRoleIgnoringCase(String actor) {
        java.util.Set<String> roles = directory.rolesFor(actor);
        if (roles == null) {
            return false;
        }
        for (String role : roles) {
            if (AI_AGENT_ROLE.equalsIgnoreCase(role)) {
                return true;
            }
        }
        return false;
    }

    /** {@code SERVICE -> SYSTEM}, {@code AI_AGENT -> AI}, anything else {@code HUMAN}: the trail's names. */
    static String actorTypeOf(PrincipalKind kind) {
        if (kind == PrincipalKind.SERVICE) return "SYSTEM";
        if (kind == PrincipalKind.AI_AGENT) return "AI";
        return "HUMAN";
    }

    /**
     * Validate a body-declared {@code actorType} against the server's own derivation and REFUSE a
     * claim the server cannot corroborate. A blank/absent declaration is fine — the derivation
     * stands on its own; the declaration is only ever a cross-check, never a source of truth.
     *
     * @throws ApiException 400 when the value is outside {HUMAN, AI, SYSTEM} (unchanged), 403 when
     *                      it contradicts the principal's server-derived type
     */
    public void rejectUnprovenClaim(String declared, String actor) {
        if (declared == null || declared.isBlank()) {
            return;
        }
        String claimed = declared.trim().toUpperCase(Locale.ROOT);
        if (!"HUMAN".equals(claimed) && !"AI".equals(claimed) && !"SYSTEM".equals(claimed)) {
            throw ApiException.badRequest("actorType must be HUMAN, AI, or SYSTEM (got " + declared + ")");
        }
        PrincipalKind kind = kindOf(actor);
        String derived = actorTypeOf(kind);
        if (!claimed.equals(derived)) {
            throw ApiException.forbiddenAutonomy(
                    "actorType is derived from the request's principal, never from its body: '"
                    + (actor == null || actor.isBlank() ? "(blank X-Actor)" : actor)
                    + "' is a " + kind + " principal and resolves to " + derived + ", so a declared " + claimed
                    + " cannot be honoured. An AI agent must act as a principal the ACTOR_ROLE master declares"
                    + " principalKind AI_AGENT or grants the " + AI_AGENT_ROLE + " role; a system integration must"
                    + " act as a system principal (system / engine / system.* / engine.*) or one the ACTOR_ROLE"
                    + " master declares principalKind SERVICE.");
        }
    }

    /**
     * The NAME rule alone: blank, {@code system}/{@code engine}, or a dotted child of either. Delegates to
     * helix-common ({@link ActorIdentity#isSystemPrincipal}, i.e. {@link PrincipalKind#byName}) so there
     * is one copy of it. A directory-DECLARED service principal is not visible here — use {@link #kindOf}.
     */
    public static boolean isSystemPrincipal(String actor) {
        return ActorIdentity.isSystemPrincipal(actor);
    }
}
