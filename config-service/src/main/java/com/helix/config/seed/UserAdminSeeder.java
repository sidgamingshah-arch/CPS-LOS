package com.helix.config.seed;

import com.helix.config.client.UserAdminReadClient;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.lang.management.ManagementFactory;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * U4 lane d: the read-only service principal {@code system.user-admin} that reads a leaver's open work from workflow
 * and counterparty services. Absent-only on type + key (an existing record, however edited, is never touched); declared
 * SERVICE and granted only {@code REPORT_READER_SERVICE}, the read-only report grant. A delivery into a store that held
 * master records before this boot is audited, a first install is not.
 */
@Component
@Order(53)
public class UserAdminSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(UserAdminSeeder.class);

    private final MasterDataService masters;

    public UserAdminSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("displayName", "User administration readiness reader (read-only service principal)");
        payload.put("roles", List.of("REPORT_READER_SERVICE"));
        payload.put("principalKind", "SERVICE");
        try {
            masters.seedIfAbsent("ACTOR_ROLE", UserAdminReadClient.PRINCIPAL, null, payload, populatedBeforeThisBoot());
        } catch (RuntimeException e) {
            log.error("Could not seed ACTOR_ROLE/{} — leaving it absent (a leaver's readiness will read NOT_STATED)",
                    UserAdminReadClient.PRINCIPAL, e);
        }
    }

    private boolean populatedBeforeThisBoot() {
        Instant started = Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime());
        for (MasterRecord r : masters.listActive("ACTOR_ROLE")) {
            if (r.getCreatedAt() != null && r.getCreatedAt().isBefore(started)) return true;
        }
        return false;
    }
}
