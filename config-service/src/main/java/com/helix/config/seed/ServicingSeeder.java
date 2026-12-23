package com.helix.config.seed;

import com.helix.common.facility.ServicingPolicy;
import com.helix.common.policy.ReasonCodes;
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
import java.util.Map;

/**
 * Theme Q (BDB week 4, lane a): the ILLUSTRATIVE {@code SERVICING_POLICY/DEFAULT} — every servicing amendment type
 * DISABLED — and the three servicing {@code AMENDMENT_REASON} codes ({@code AR_DEFERRAL}, {@code AR_POSTPONEMENT},
 * {@code AR_SETTLEMENT}), seeded as {@link DecisioningSeeder} seeds its reason lists. Absent-only on type + key; a
 * delivery into a store that held master records before this boot (a release roll-out) is audited, a first install is
 * not.
 */
@Component
@Order(30)
public class ServicingSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(ServicingSeeder.class);

    private final MasterDataService masters;

    public ServicingSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        boolean rollout = populatedBeforeThisBoot();
        seed(ServicingPolicy.TYPE, ServicingPolicy.RECORD_KEY, ServicingPolicy.seed(), rollout);
        reason("AR_DEFERRAL", "Instalment deferral", rollout);
        reason("AR_POSTPONEMENT", "Repayment postponement", rollout);
        reason("AR_SETTLEMENT", "Settlement concession", rollout);
    }

    private void reason(String code, String label, boolean rollout) {
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("label", label);
        payload.put("active", true);
        payload.put("illustrative", true);
        seed(ReasonCodes.AMENDMENT, code, payload, rollout);
    }

    private void seed(String type, String key, Map<String, Object> payload, boolean rollout) {
        try {
            masters.seedIfAbsent(type, key, null, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", type, key, e);
        }
    }

    /** True when the store held master records before this JVM started (as {@link IndividualsSeeder} decides it). */
    private boolean populatedBeforeThisBoot() {
        Instant started = Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime());
        for (MasterRecord r : masters.listActive("ACTOR_ROLE")) {
            if (r.getCreatedAt() != null && r.getCreatedAt().isBefore(started)) return true;
        }
        return false;
    }
}
