package com.helix.config.security;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.common.security.LoginPolicy;
import com.helix.common.security.StepUpGuard;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.GovernanceControlAuthority;
import com.helix.config.service.MasterDataService;
import org.springframework.beans.factory.ObjectProvider;
import com.helix.config.service.RulePackSignoffAuthority;
import org.springframework.stereotype.Component;

import java.util.Set;

/**
 * The person-and-role gate on the Theme R access acts (unlock, client revocation and secret issue, the access
 * report), resolved IN-PROCESS from this service's own ACTOR_ROLE master like {@link GovernanceControlAuthority}
 * (no outage branch: the directory is local). A missing X-Actor is 400; a system / engine / API-client principal,
 * an AI_AGENT holder or an identity DECLARED SERVICE / AI_AGENT is 403 {@code forbiddenAutonomy}; a person without
 * one of the action's roles is 403.
 */
@Component
public class AccessAdminAuthority {

    private final GovernanceControlAuthority directory;
    private final ObjectProvider<MasterDataService> masters;

    public AccessAdminAuthority(GovernanceControlAuthority directory, ObjectProvider<MasterDataService> masters) {
        this.directory = directory;
        this.masters = masters;
    }

    /** The LOGIN_POLICY in force, read in-process (the step-up list covers config-service's own access acts too). */
    LoginPolicy stepUpPolicy() {
        MasterDataService m = masters.getIfAvailable();
        MasterRecord r = m == null ? null : m.findActive(LoginPolicy.TYPE, LoginPolicy.KEY).orElse(null);
        if (r == null || r.getPayload() == null) return LoginPolicy.builtIn();
        return LoginPolicy.from(LoginPolicy.KEY, r.getPayload(), "MASTER " + LoginPolicy.TYPE + "/" + LoginPolicy.KEY + " v" + r.getVersion());
    }

    /** 400 with no actor; 403 unless a named person. Returns the canonical actor. */
    public String requirePerson(String actor, String act) {
        if (ActorIdentity.isAbsent(actor)) throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act");
        String a = ActorIdentity.canonicalise(actor);
        if (PrincipalKind.isApiClient(a)) {
            throw ApiException.forbiddenAutonomy("'" + a + "' is a registered API client (principal kind SERVICE), not a person: "
                    + act + " is a named person's act");
        }
        if (ActorIdentity.isSystemPrincipal(a)) {
            throw ApiException.forbiddenAutonomy("'" + a + "' is a system principal, not a person: " + act + " is a named person's act");
        }
        Set<String> roles = directory.rolesFor(a);
        if (roles.contains(RulePackSignoffAuthority.AI_AGENT_ROLE)) {
            throw ApiException.forbiddenAutonomy("'" + a + "' holds the AI_AGENT role: " + act + " is a named person's act");
        }
        PrincipalKind declared = directory.declaredKind(a);
        if (declared != null && !declared.isHuman()) {
            throw ApiException.forbiddenAutonomy("'" + a + "' is declared principalKind " + declared.name()
                    + " in the ACTOR_ROLE master, not a person: " + act + " is a named person's act");
        }
        return a;
    }

    /** {@link #requirePerson} plus one of the action's roles (the enum's set; config-service resolves in-process). */
    public String require(String actor, ProtectedAction action, String act) {
        String a = requirePerson(actor, act);
        Set<String> roles = directory.rolesFor(a);
        if (roles.stream().noneMatch(action.allowedRoles()::contains)) {
            throw ApiException.forbiddenAutonomy("'" + a + "' may not " + act + ": " + action.key() + " needs one of "
                    + HumanText.sorted(action.allowedRoles()) + " (holds " + HumanText.sorted(roles) + ") — see the ACTOR_ROLE master");
        }
        StepUpGuard.enforce(stepUpPolicy(), action);
        return a;
    }

    public boolean holds(String actor, ProtectedAction action) {
        return directory.rolesFor(actor).stream().anyMatch(action.allowedRoles()::contains);
    }
}
