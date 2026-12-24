package com.helix.decision.committee;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.security.AuthContext;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.Set;
import java.util.TreeSet;

/**
 * Week U2 (lane f): the person and role checks of every committee meeting door. Each reads the directory, which can
 * reach config-service, so each is called OUTSIDE any write transaction.
 *
 * <p><b>Decision (conservative).</b> Every check reads {@code principalKind} / {@code rolesFor} first, and a null answer
 * (the fail-open posture's outage answer, which {@code ActorDirectory.require} and {@code PersonGate} let through) is
 * 503 here, never a pass. Under the shipped fail-closed posture the directory itself refuses (403) first.</p>
 */
@Component
public class CommitteePeople {

    private final ActorDirectory roles;

    public CommitteePeople(ActorDirectory roles) {
        this.roles = roles;
    }

    /** The X-Actor of a write: 400 when absent or blank; the stripped name otherwise. */
    public static String requireActor(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act");
        }
        return actor.strip();
    }

    /** The normalised form two names are compared in (an attendee key). */
    public static String key(String name) {
        String c = ActorIdentity.canonicalise(name);
        return (c == null ? "" : c).toLowerCase(Locale.ROOT);
    }

    /** 403 for a non-person principal kind, 503 when the directory cannot say what kind it is. */
    public void requirePerson(String who, String act) {
        PrincipalKind byName = PrincipalKind.byName(who);
        PrincipalKind kind = byName != null ? byName : roles.principalKind(who);
        if (kind == null) throw unreadable(who);
        if (!kind.isHuman()) {
            throw ApiException.forbiddenAutonomy("'%s' resolves as a %s principal: %s is a named person's act"
                    .formatted(who, kind, act));
        }
    }

    /** The person's roles as the directory holds them now; 503 when it cannot say. */
    public Set<String> rolesOf(String who) {
        Set<String> r = roles.rolesFor(who);
        if (r == null) throw unreadable(who);
        return new TreeSet<>(r);
    }

    /** A person as the directory holds them: its own record key and the roles under it. */
    public record Resolved(String name, Set<String> roles) {
    }

    /**
     * F7: resolve a name typed for a THIRD party (an attendee, an incoming secretary or chair) to the directory's own
     * record — matched as {@code ActorIdentity.same} matches, so "CRO" is the record "cro" — and read its roles under
     * that key ({@code rolesFor} matches the key exactly). A name the directory does not hold is 400
     * PERSON_NOT_IN_DIRECTORY, never stored with no roles; a name two records match is 400 PERSON_AMBIGUOUS. The
     * caller authenticated by a credential (oidc / ldap) is known by that credential. 503 when the directory cannot say.
     */
    public Resolved resolve(String who, String act) {
        return find(who, act).orElseThrow(() -> ApiException.badRequest("PERSON_NOT_IN_DIRECTORY: '" + who + "' is"
                + " not a person the actor directory holds, so their roles cannot be read for " + act + "; name a"
                + " person by their directory name; nothing was recorded"));
    }

    /**
     * {@link #resolve} without the refusal of a name the directory does not hold: empty for such a name (the caller
     * decides the refusal), 400 PERSON_AMBIGUOUS for a name two records match, 503 when the directory cannot say.
     */
    public Optional<Resolved> find(String who, String act) {
        List<String> keys = roles.recordKeysNaming(who);
        if (keys == null) throw unreadable(who);
        if (keys.isEmpty()) {
            AuthContext.Identity authed = AuthContext.current();
            if (authed != null && ActorIdentity.same(authed.actor(), who)) {
                return Optional.of(new Resolved(authed.actor(), rolesOf(authed.actor())));
            }
            return Optional.empty();
        }
        if (keys.size() > 1) {
            throw ApiException.badRequest("PERSON_AMBIGUOUS: '" + who + "' matches " + HumanText.list(keys)
                    + " in the actor directory, so whose roles count for " + act + " cannot be said; the directory"
                    + " must hold one record per person; nothing was recorded");
        }
        String key = keys.get(0);
        return Optional.of(new Resolved(key, rolesOf(key)));
    }

    /** {@link ActorDirectory#require} (step-up first), after a null roles answer has been refused (503). */
    public void requireRole(String who, ProtectedAction action) {
        rolesOf(who);
        roles.require(who, action);
    }

    /**
     * Whether a THIRD party (never the caller, so never asked to step up) holds a role permitted for {@code action}:
     * read through {@code rolesFor}; 503 when the directory cannot say.
     */
    public boolean holds(String who, ProtectedAction action) {
        Set<String> r = rolesOf(who);
        Set<String> permitted = roles.allowedRolesFor(action);
        return r.stream().anyMatch(permitted::contains);
    }

    public Set<String> allowedRoles(ProtectedAction action) {
        return new TreeSet<>(roles.allowedRolesFor(action));
    }

    public String describeAllowed(ProtectedAction action) {
        return HumanText.sorted(roles.allowedRolesFor(action));
    }

    private static ApiException unreadable(String who) {
        return new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "The actor directory cannot be read, so whether '" + who
                + "' is a person holding the roles this act needs cannot be verified; nothing was recorded");
    }
}
