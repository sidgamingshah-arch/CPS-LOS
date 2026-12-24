package com.helix.config.seed;

import com.helix.common.org.OrgStructurePolicy;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.lang.management.ManagementFactory;
import java.time.Instant;
import java.util.Map;

/**
 * Org hierarchy I (week U1, lane f): the ILLUSTRATIVE {@code ORG_STRUCTURE/DEFAULT} (HO / ZONE / REGION / BRANCH) and the
 * one root unit {@code ORG_UNIT/HO}, both ACTIVE, seeded as {@link ServicingSeeder} seeds its records. Absent-only on
 * type + key: an install that authored its own levels or units keeps them. The structure is seeded before the unit, so
 * the unit's level is placed. A delivery into a store that held master records before this boot (a release roll-out)
 * is audited; a first install is not. Nothing reads a unit for routing, pools, lists or scope in U1.
 */
@Component
@Order(37)
public class OrgStructureSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(OrgStructureSeeder.class);

    private final MasterDataService masters;

    public OrgStructureSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        boolean rollout = populatedBeforeThisBoot();
        seed(OrgStructurePolicy.STRUCTURE_TYPE, OrgStructurePolicy.STRUCTURE_KEY, OrgStructurePolicy.seedStructure(),
                rollout);
        seed(OrgStructurePolicy.UNIT_TYPE, OrgStructurePolicy.SEED_ROOT_KEY, OrgStructurePolicy.seedRootUnit(), rollout);
    }

    private void seed(String type, String key, Map<String, Object> payload, boolean rollout) {
        try {
            masters.seedIfAbsent(type, key, null, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", type, key, e);
        }
    }

    /** True when the store held master records before this JVM started (as {@link ServicingSeeder} decides it). */
    private boolean populatedBeforeThisBoot() {
        Instant started = Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime());
        for (MasterRecord r : masters.listActive("ACTOR_ROLE")) {
            if (r.getCreatedAt() != null && r.getCreatedAt().isBefore(started)) return true;
        }
        return false;
    }
}
