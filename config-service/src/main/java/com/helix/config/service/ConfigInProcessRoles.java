package com.helix.config.service;

import com.helix.common.rbac.InProcessRoles;
import org.springframework.stereotype.Component;

import java.util.Set;

/** config-service's roles for helix-common gates (Theme L API usage), resolved in-process like its governance controls. */
@Component
public class ConfigInProcessRoles implements InProcessRoles {

    private final GovernanceControlAuthority authority;

    public ConfigInProcessRoles(GovernanceControlAuthority authority) {
        this.authority = authority;
    }

    @Override
    public Set<String> rolesFor(String actor) {
        return authority.rolesFor(actor);
    }
}
