package com.helix.common.rbac;

import java.util.Set;

/**
 * The roles of an actor where the service OWNS the ACTOR_ROLE master and so carries no {@link ActorDirectory}
 * (config-service). A helix-common gate that needs roles reads the directory where there is one, else this.
 */
public interface InProcessRoles {

    /** The actor's roles; empty when the actor holds none. */
    Set<String> rolesFor(String actor);
}
