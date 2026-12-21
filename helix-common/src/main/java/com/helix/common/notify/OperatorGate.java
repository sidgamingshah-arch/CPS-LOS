package com.helix.common.notify;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import org.springframework.beans.factory.ObjectProvider;

/**
 * Theme J: the operator levers (a notice sweep, a sweep run-now) are a named PERSON's act. The principal KIND decides
 * (P0-3c), never the name alone: a system / engine name, a declared SERVICE identity or an AI_AGENT holder is 403
 * {@code forbiddenAutonomy}; an unknown kind (fail-open directory outage) is refused too — a lever is never pulled on
 * an identity nobody could resolve. With no directory configured the name rule alone applies.
 */
final class OperatorGate {

    private OperatorGate() {
    }

    static String requirePerson(ObjectProvider<ActorDirectory> directory, String actor, String what) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required to " + what);
        }
        String a = actor.trim();
        ActorDirectory d = directory == null ? null : directory.getIfAvailable();
        PrincipalKind kind = d == null ? PrincipalKind.byName(a) : d.principalKind(a);
        if (d == null && kind == null) kind = PrincipalKind.HUMAN;
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("Only a named person may " + what + "; '" + a + "' is "
                    + (kind == null ? "an identity the directory could not resolve" : "a " + kind + " principal"));
        }
        return a;
    }
}
