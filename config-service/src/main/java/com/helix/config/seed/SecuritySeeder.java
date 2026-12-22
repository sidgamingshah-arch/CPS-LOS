package com.helix.config.seed;

import com.helix.common.security.LoginPolicy;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.util.List;
import java.util.Map;

/**
 * Theme R: the shipped LOGIN_POLICY (the built-in values, step-up OFF) and the regression's sign-in probe
 * {@code security.probe} (an RM with no other role; e2e_login_hardening locks and unlocks it, so no persona another
 * suite signs in as is ever locked). Absent-only, after {@link MasterSeeder}.
 */
@Component
@Order(22)
public class SecuritySeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(SecuritySeeder.class);

    private final MasterDataService masters;

    public SecuritySeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        boolean rollout = !masters.listActive("ACTOR_ROLE").isEmpty();
        seed(LoginPolicy.TYPE, LoginPolicy.KEY, LoginPolicy.seedPayload(), rollout);
        seed("ACTOR_ROLE", "security.probe", Map.of("displayName", "Sign-in probe (regression)", "roles", List.of("RM")), rollout);
    }

    private void seed(String type, String key, Map<String, Object> payload, boolean rollout) {
        try {
            masters.seedIfAbsent(type, key, null, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", type, key, e);
        }
    }
}
