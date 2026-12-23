package com.helix.config.seed;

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
 * U1e: the ILLUSTRATIVE {@code EWS_TRIGGER/RATIO_DATA_GAP}, seeded DISABLED. When a bank enables it (maker-checker), the
 * early-warning scan raises one {@code RATIO_DATA_GAP} flag (MEDIUM) for an exposure whose NET_LEVERAGE or DSCR rule was
 * NOT_EVALUATED (the ratio is not a figure). Disabled, it changes no signal: the scan only states such a ratio
 * NOT_EVALUATED. Absent-only on type + key, as {@link ServicingSeeder} seeds; a delivery into a store that held master
 * records before this boot is audited, a first install is not.
 */
@Component
@Order(36)
public class EwsDataGapSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(EwsDataGapSeeder.class);

    static final String TYPE = "EWS_TRIGGER";
    static final String KEY = "RATIO_DATA_GAP";

    private final MasterDataService masters;

    public EwsDataGapSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    /** The shipped payload: disabled, illustrative. */
    static Map<String, Object> payload() {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("enabled", false);
        p.put("criticality", "MEDIUM");
        p.put("nature", "LAGGING");
        p.put("illustrative", true);
        p.put("description", "Flags an exposure whose NET_LEVERAGE or DSCR is not a figure (absent from the deal's latest "
                + "credit inputs, computed over no financial period, or a fallback value), so the early-warning ratio rule "
                + "was not evaluated. Shipped disabled.");
        return p;
    }

    @Override
    public void run(String... args) {
        boolean rollout = populatedBeforeThisBoot();
        try {
            masters.seedIfAbsent(TYPE, KEY, null, payload(), rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", TYPE, KEY, e);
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
