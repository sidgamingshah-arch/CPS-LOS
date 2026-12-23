package com.helix.config.seed;

import com.helix.common.individual.IndividualIdentityPolicySchema;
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
 * Theme P (BDB week 3, lane d): the ILLUSTRATIVE {@code INDIVIDUAL_IDENTITY_POLICY/DEFAULT} — the accepted ID types
 * (CPR, PASSPORT, EMIRATES_ID, PAN), the manual document kinds, a 365-day validity and the CPR online check through
 * the seeded {@code BH_EKYC} domain. Absent-only on type + key, like {@link MasterSeeder} and
 * {@link DecisioningSeeder}; runs after both. A delivery into a store that was already populated before this boot
 * (a release roll-out into a running installation) is audited {@code MASTER_SEEDED}; a first install is not.
 */
@Component
@Order(29)
public class IndividualsSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(IndividualsSeeder.class);

    private final MasterDataService masters;

    public IndividualsSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        try {
            masters.seedIfAbsent(IndividualIdentityPolicySchema.TYPE, IndividualIdentityPolicySchema.RECORD_KEY, null,
                    IndividualIdentityPolicySchema.seed(), populatedBeforeThisBoot());
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", IndividualIdentityPolicySchema.TYPE,
                    IndividualIdentityPolicySchema.RECORD_KEY, e);
        }
    }

    /**
     * True when the store held master records before this JVM started: the earlier seeders of this boot have already
     * written a fresh install's records, so "anything present" is not the signal; a record created before the boot is.
     */
    private boolean populatedBeforeThisBoot() {
        Instant started = Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime());
        for (MasterRecord r : masters.listActive("ACTOR_ROLE")) {
            if (r.getCreatedAt() != null && r.getCreatedAt().isBefore(started)) return true;
        }
        return false;
    }
}
