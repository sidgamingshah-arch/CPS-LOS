package com.helix.config.service;

import com.helix.common.rbac.InProcessRoles;
import com.helix.common.security.LoginPolicy;
import com.helix.config.entity.MasterRecord;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

import java.util.Set;

/** config-service's roles for helix-common gates (Theme L API usage), resolved in-process like its governance controls. */
@Component
public class ConfigInProcessRoles implements InProcessRoles {

    private final GovernanceControlAuthority authority;
    private final ObjectProvider<MasterDataService> masters;

    public ConfigInProcessRoles(GovernanceControlAuthority authority, ObjectProvider<MasterDataService> masters) {
        this.authority = authority;
        this.masters = masters;
    }

    @Override
    public Set<String> rolesFor(String actor) {
        return authority.rolesFor(actor);
    }

    /** The ACTIVE LOGIN_POLICY, read in-process (the same read config-service's access gates make); built-in when none. */
    @Override
    public LoginPolicy stepUpPolicy() {
        MasterDataService m = masters.getIfAvailable();
        MasterRecord r = m == null ? null : m.findActive(LoginPolicy.TYPE, LoginPolicy.KEY).orElse(null);
        if (r == null || r.getPayload() == null) return LoginPolicy.builtIn();
        return LoginPolicy.from(LoginPolicy.KEY, r.getPayload(),
                "MASTER " + LoginPolicy.TYPE + "/" + LoginPolicy.KEY + " v" + r.getVersion());
    }
}
