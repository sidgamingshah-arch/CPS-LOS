package com.helix.config.seed;

import com.helix.common.retrieval.HybridRetrievalPolicy;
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
 * Week U5 (lane d): the ILLUSTRATIVE, global {@code HYBRID_RETRIEVAL/DEFAULT} — SHADOW-ready but {@code enabled:false},
 * the bundled concept embedder, reciprocal-rank fusion with illustrative numbers. Absent-only on type + key, as
 * {@link CommitteeMeetingSeeder} seeds; unlike {@code seedIfAbsent}, which does not validate, the payload is run through
 * {@link HybridRetrievalPolicy#problems} first and the record is left absent (logged) if it is refused. A delivery into
 * a store that held master records before this boot (a release roll-out) is audited, a first install is not.
 */
@Component
@Order(59)
public class HybridRetrievalSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(HybridRetrievalSeeder.class);

    private final MasterDataService masters;

    public HybridRetrievalSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        Map<String, Object> payload = HybridRetrievalPolicy.seed();
        List<String> problems = HybridRetrievalPolicy.problems(HybridRetrievalPolicy.RECORD_KEY, payload);
        if (!problems.isEmpty()) {
            log.error("The shipped {}/{} is refused by its own schema ({}) — leaving it absent",
                    HybridRetrievalPolicy.TYPE, HybridRetrievalPolicy.RECORD_KEY, problems);
            return;
        }
        try {
            masters.seedIfAbsent(HybridRetrievalPolicy.TYPE, HybridRetrievalPolicy.RECORD_KEY, null, payload,
                    populatedBeforeThisBoot());
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", HybridRetrievalPolicy.TYPE,
                    HybridRetrievalPolicy.RECORD_KEY, e);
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
