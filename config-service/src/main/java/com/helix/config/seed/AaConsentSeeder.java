package com.helix.config.seed;

import com.helix.common.ingest.AaConsentPolicy;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.CommandLineRunner;
import org.springframework.core.annotation.Order;
import org.springframework.stereotype.Component;

import java.lang.management.ManagementFactory;
import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * Week U3 (lane d): the ILLUSTRATIVE, global {@code AA_CONSENT_POLICY/DEFAULT}, shipped OFF ({@code active: false}) — so
 * no Account Aggregator consent can be registered and no AA fetch happens until a bank approves its own version.
 * Absent-only on type + key, as {@link CommitteeMeetingSeeder} seeds; unlike {@code seedIfAbsent}, which does not
 * validate, the payload is run through {@link AaConsentPolicy#problems} first and the record is left absent (logged) if
 * it is refused.
 */
@Component
@Order(47)
public class AaConsentSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(AaConsentSeeder.class);

    private final MasterDataService masters;

    public AaConsentSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        Map<String, Object> payload = AaConsentPolicy.seed();
        List<String> problems = AaConsentPolicy.problems(AaConsentPolicy.RECORD_KEY, payload);
        if (!problems.isEmpty()) {
            log.error("The shipped {}/{} is refused by its own schema ({}) — leaving it absent",
                    AaConsentPolicy.TYPE, AaConsentPolicy.RECORD_KEY, problems);
            return;
        }
        try {
            masters.seedIfAbsent(AaConsentPolicy.TYPE, AaConsentPolicy.RECORD_KEY, null, payload,
                    populatedBeforeThisBoot());
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", AaConsentPolicy.TYPE,
                    AaConsentPolicy.RECORD_KEY, e);
        }
    }

    /** True when the store held master records before this JVM started (as {@link CommitteeMeetingSeeder} decides it). */
    private boolean populatedBeforeThisBoot() {
        Instant started = Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime());
        for (MasterRecord r : masters.listActive("ACTOR_ROLE")) {
            if (r.getCreatedAt() != null && r.getCreatedAt().isBefore(started)) return true;
        }
        return false;
    }
}
