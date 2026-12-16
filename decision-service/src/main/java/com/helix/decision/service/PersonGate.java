package com.helix.decision.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import org.springframework.stereotype.Component;

/**
 * "Is this a person?" for the human gates that check no role (P0-3c): the principal KIND, not the name. A
 * {@code system.*} / {@code engine.*} principal, an identity DECLARED SERVICE or AI_AGENT, or an AI_AGENT role
 * holder is refused 403 {@code forbiddenAutonomy} naming its kind; an outage under the fail-open posture (kind
 * unknown) is not refused here, as {@link DecisionService}'s credit-authority check does not refuse it. The
 * directory read can reach config-service, so call this OUTSIDE any transaction.
 */
@Component
public class PersonGate {

    private final ActorDirectory roles;

    public PersonGate(ActorDirectory roles) {
        this.roles = roles;
    }

    public void requirePerson(String actor, String act) {
        PrincipalKind byName = PrincipalKind.byName(actor);
        PrincipalKind kind = byName != null ? byName : roles.principalKind(actor);
        if (kind != null && !kind.isHuman()) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: %s is a named person's act")
                    .formatted(actor, kind, act));
        }
    }
}
