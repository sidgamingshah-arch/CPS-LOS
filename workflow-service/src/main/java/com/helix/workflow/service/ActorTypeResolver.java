package com.helix.workflow.service;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import java.util.Locale;
import java.util.Set;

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
 * otherwise (never trust the body)"). This is that rule, shared, plus the one AI case below.</p>
 *
 * <h2>The legitimate AI case</h2>
 * <p>Refusing every AI claim would replace over-claiming with UNDER-claiming: an AI agent
 * integration that genuinely advances a stage would be recorded as a named human (if it acts under
 * its own name) or as SYSTEM (if it borrows a system principal), and a real AI act would vanish
 * from the trail. So an AI agent can still be recorded as AI — it just has to BE one, server-side:
 * the principal must hold the {@value #AI_AGENT_ROLE} role in the {@code ACTOR_ROLE} master, which
 * is maker-checker governed in config-service and resolved through {@link ActorDirectory}. No new
 * property, no new master type and no configuration branch is invented for this; it is the same
 * directory that already answers "may this actor act at all?" everywhere else, and under
 * {@code helix.security.mode=oidc|ldap} that lookup is answered from the request's VERIFIED
 * credential ({@code AuthContext}) rather than the directory at all.</p>
 *
 * <h2>Failure directions</h2>
 * <ul>
 *   <li>Directory unavailable ({@code rolesFor} returns {@code null} on the fail-open posture) or
 *       throwing (fail-closed posture): the AI claim is UNPROVEN, never granted. An outage can
 *       never mint an AI attribution.</li>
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

    /** The ACTOR_ROLE role that marks a principal as an AI agent rather than a person. */
    public static final String AI_AGENT_ROLE = "AI_AGENT";

    private static final Logger log = LoggerFactory.getLogger(ActorTypeResolver.class);

    /** Null when config-service has no base-url configured (the bean is @ConditionalOnProperty). */
    private final ActorDirectory directory;

    public ActorTypeResolver(@Autowired(required = false) ActorDirectory directory) {
        this.directory = directory;
    }

    /**
     * The actorType of this request's principal, decided server-side and never from a body field.
     * {@code SYSTEM} for a system principal, {@code AI} for a directory-recognised AI agent,
     * {@code HUMAN} otherwise.
     */
    public String derive(String actor) {
        if (isSystemPrincipal(actor)) {
            return "SYSTEM";
        }
        return isRecognisedAiAgent(actor) ? "AI" : "HUMAN";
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
        String derived = derive(actor);
        if (!claimed.equals(derived)) {
            throw ApiException.forbiddenAutonomy(
                    "actorType is derived from the request's principal, never from its body: '"
                    + (actor == null || actor.isBlank() ? "(blank X-Actor)" : actor)
                    + "' resolves to " + derived + ", so a declared " + claimed
                    + " cannot be honoured. An AI agent must act as a principal the ACTOR_ROLE"
                    + " master grants the " + AI_AGENT_ROLE + " role; a system integration must act"
                    + " as a system principal (system / engine / system.* / engine.*).");
        }
    }

    /** A non-human service principal: blank, {@code system}/{@code engine}, or a dotted child of either. */
    public static boolean isSystemPrincipal(String actor) {
        if (actor == null || actor.isBlank()) {
            return true;
        }
        String a = actor.trim().toLowerCase(Locale.ROOT);
        return a.equals("system") || a.equals("engine")
                || a.startsWith("system.") || a.startsWith("engine.");
    }

    /**
     * True only when the governed directory POSITIVELY recognises this principal as an AI agent.
     * Unknown actor, unroled actor, directory outage (null) and a fail-closed 403 all mean
     * "not proven" — the safe direction, since the alternative is minting AI attribution from an
     * absence of information.
     */
    private boolean isRecognisedAiAgent(String actor) {
        if (directory == null) {
            return false;
        }
        try {
            Set<String> roles = directory.rolesFor(actor);
            if (roles == null) {
                return false;
            }
            for (String role : roles) {
                if (AI_AGENT_ROLE.equalsIgnoreCase(role)) {
                    return true;
                }
            }
            return false;
        } catch (RuntimeException e) {
            log.warn("ACTOR_ROLE lookup failed for '{}' ({}) — not recognising it as an AI agent",
                    actor, e.getMessage());
            return false;
        }
    }
}
