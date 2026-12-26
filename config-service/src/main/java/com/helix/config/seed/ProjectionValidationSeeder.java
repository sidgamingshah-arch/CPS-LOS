package com.helix.config.seed;

import com.helix.common.policy.ProjectionValidationPolicy;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.lang.management.ManagementFactory;
import java.time.Instant;

/**
 * Week U1, lane c: the ILLUSTRATIVE {@code PROJECTION_VALIDATION_POLICY/DEFAULT}, shipped NOT in force (payload
 * {@code active: false}; {@code seedIfAbsent} always creates an ACTIVE record, so "inactive" is the payload key). The
 * projection validation read answers {@code NOT_EVALUATED} until a bank approves a version of its own with
 * {@code active: true}. Absent-only on type + key; a delivery into a store that held master records before this boot is
 * audited, a first install is not ({@link ServicingSeeder}'s rule).
 */
@Component
@Order(34)
public class ProjectionValidationSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(ProjectionValidationSeeder.class);

    private final MasterDataService masters;

    public ProjectionValidationSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        try {
            masters.seedIfAbsent(ProjectionValidationPolicy.TYPE, ProjectionValidationPolicy.RECORD_KEY, null,
                    ProjectionValidationPolicy.seed(), populatedBeforeThisBoot());
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", ProjectionValidationPolicy.TYPE,
                    ProjectionValidationPolicy.RECORD_KEY, e);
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
