package com.helix.config.seed;

import com.helix.common.llm.NarrativeMetricTerms;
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
 * U1 lane d: the ILLUSTRATIVE {@code NARRATIVE_METRIC_TERMS/DEFAULT} behind the AI CAM figure-attribution check
 * ({@code cps-figure-attribution/1}), ACTIVE: it can only hold an AI-drafted narrative section for a named person; it
 * never moves a figure. Absent-only on type + key, as {@link ServicingSeeder} seeds; a delivery into a store that held
 * master records before this boot (a release roll-out) is audited, a first install is not. The seeded payload passes
 * {@link NarrativeMetricTerms#validate} (the suite re-submits it through the API to prove it).
 */
@Component
@Order(35)
public class NarrativeChecksSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(NarrativeChecksSeeder.class);

    private final MasterDataService masters;

    public NarrativeChecksSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        boolean rollout = populatedBeforeThisBoot();
        try {
            masters.seedIfAbsent(NarrativeMetricTerms.TYPE, NarrativeMetricTerms.RECORD_KEY, null,
                    NarrativeMetricTerms.seed(), rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", NarrativeMetricTerms.TYPE,
                    NarrativeMetricTerms.RECORD_KEY, e);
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
