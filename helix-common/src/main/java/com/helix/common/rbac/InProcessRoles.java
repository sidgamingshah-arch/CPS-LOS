package com.helix.common.rbac;

import java.util.Set;

/**
 * The roles of an actor where the service OWNS the ACTOR_ROLE master and so carries no {@link ActorDirectory}
 * (config-service). A helix-common gate that needs roles reads the directory where there is one, else this.
 */
public interface InProcessRoles {

    /** The actor's roles; empty when the actor holds none. */
    Set<String> rolesFor(String actor);

    /**
     * The governed LOGIN_POLICY in force, read in-process (Theme R step-up), so a helix-common gate resolved here runs
     * the same step-up rule as {@code ActorDirectory.requireStepUp}. Null when this service cannot say (no step-up is
     * applied on that branch).
     */
    default com.helix.common.security.LoginPolicy stepUpPolicy() {
        return null;
    }
}
