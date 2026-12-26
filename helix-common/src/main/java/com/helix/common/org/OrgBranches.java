package com.helix.common.org;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.db.KeyedLock;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;

import java.util.Map;
import java.util.function.Function;

/**
 * Org hierarchy I (week U1, lane f): the rules a deal's branch and a counterparty's home branch share in origination
 * and counterparty-service. A branch, when stated, is an ACTIVE {@code ORG_UNIT} at level
 * {@link OrgStructurePolicy#BRANCH_LEVEL}, read strictly (an unreadable master is the caller's 502); null is allowed.
 * A reassignment is a named PERSON's act holding {@link ProtectedAction#ORG_BRANCH_REASSIGN}, with a reason, under
 * {@code KeyedLock("org-branch", <subject>)} as the first statement of its transaction.
 */
public final class OrgBranches {

    /** The check-then-act namespace of a branch reassignment (DEPLOYMENT-HA-DR §4). */
    public static final String LOCK = KeyedLock.register("org-branch");
    public static final int MAX_REASON = 500;

    private OrgBranches() { }

    /**
     * The branch code to record: null for null / blank, else the normalised code once {@code activeUnit} (the ACTIVE
     * ORG_UNIT record's payload for a key, or null when none; it throws 502 when config cannot be read) shows it is an
     * active branch. 400 naming {@code field} and the reason otherwise.
     */
    public static String requireBranch(String field, String raw, Function<String, Map<String, Object>> activeUnit) {
        String code = OrgStructurePolicy.normaliseCode(raw);
        if (code == null) return null;
        if (!OrgStructurePolicy.UNIT_CODE.matcher(code).matches()) {
            throw ApiException.badRequest(field + ": " + OrgStructurePolicy.branchRefusal(code, null));
        }
        String why = OrgStructurePolicy.branchRefusal(code, activeUnit.apply(code));
        if (why != null) throw ApiException.badRequest(field + ": " + why + ". Nothing was written.");
        return code;
    }

    /** The named person reassigning a branch: 400 without X-Actor, 403 for a non-person kind or a missing role. */
    public static String person(ActorDirectory directory, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: reassigning a branch is a named person's act");
        }
        String who = actor.strip();
        PrincipalKind kind = directory.principalKind(who);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("Reassigning a branch is a person's act; '" + who + "' is "
                    + (kind == null ? "of unknown kind (the directory cannot answer)" : "a " + kind.name()));
        }
        directory.require(who, ProtectedAction.ORG_BRANCH_REASSIGN);
        return who;
    }

    /** The reassignment's reason: required, plain text of at most {@value #MAX_REASON} characters (400 otherwise). */
    public static String reason(Object raw) {
        String r = raw == null ? "" : String.valueOf(raw).strip();
        if (r.isEmpty()) throw ApiException.badRequest("reason is required: say why the branch is reassigned");
        if (r.length() > MAX_REASON) {
            throw ApiException.badRequest("reason must be at most " + MAX_REASON + " characters");
        }
        return r;
    }

    /** The target branch of a reassignment: required (a reassignment never clears a branch). */
    public static String target(Object raw) {
        String s = raw instanceof String v ? v : null;
        if (OrgStructurePolicy.normaliseCode(s) == null) {
            throw ApiException.badRequest("branchCode is required: the ACTIVE branch the record moves to");
        }
        return s;
    }
}
