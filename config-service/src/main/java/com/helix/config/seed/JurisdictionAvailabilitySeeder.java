package com.helix.config.seed;

import com.helix.config.entity.MasterRecord;
import com.helix.config.service.JurisdictionAvailabilityValidator;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.lang.management.ManagementFactory;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * U1a: the shipped {@code JURISDICTION_AVAILABILITY} records — AE-CBUAE and BH-CBB {@code {onboarding: false}}, both
 * ACTIVE and global, so neither is offered on the onboarding screens until a bank turns it on through maker-checker.
 * IN-RBI has no record: an absent record means the jurisdiction is offered. Absent-only on type + key, as
 * {@link ServicingSeeder} seeds; it does not validate, because the jurisdiction profiles the validator reads are created
 * later by the unordered {@link RulePackSeeder}. Absent-only seeding also delivers both records into an existing store at
 * its next boot (audited as a roll-out), which hides BH-CBB there too.
 */
@Component
@Order(32)
public class JurisdictionAvailabilitySeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(JurisdictionAvailabilitySeeder.class);

    private final MasterDataService masters;

    public JurisdictionAvailabilitySeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        boolean rollout = populatedBeforeThisBoot();
        hidden("AE-CBUAE", rollout);
        hidden("BH-CBB", rollout);
    }

    private void hidden(String profile, boolean rollout) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("onboarding", false);
        try {
            masters.seedIfAbsent(JurisdictionAvailabilityValidator.TYPE, profile, null, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", JurisdictionAvailabilityValidator.TYPE,
                    profile, e);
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
