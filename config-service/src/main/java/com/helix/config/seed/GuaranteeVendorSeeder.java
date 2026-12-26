package com.helix.config.seed;

import com.helix.common.facility.GuaranteeSchemePolicy;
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
 * U4 lane c: ONE invented, GLOBAL, INACTIVE, ILLUSTRATIVE {@code GUARANTEE_SCHEME/ILLUSTRATIVE_GUARANTEE} — no cap, no
 * fee code, no eligibility. It covers nothing (inactive), and no shipped LGD_MAP declares a {@code guarantee_cover}
 * block, so no rating, price or capital figure moves. No jurisdiction's real scheme content ships on base. The agency
 * masters are untouched: no shipped agency record carries an {@code empanelment} block.
 *
 * <p>Absent-only on type + key (a delivered record is never re-validated or re-written); the payload is run through
 * {@link GuaranteeSchemePolicy#problems} first and the record is left absent (logged) if it is refused.</p>
 */
@Component
@Order(52)
public class GuaranteeVendorSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(GuaranteeVendorSeeder.class);

    static final String KEY = "ILLUSTRATIVE_GUARANTEE";

    private final MasterDataService masters;

    public GuaranteeVendorSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    /** The shipped, illustrative, inactive scheme: every value invented. */
    static Map<String, Object> illustrativeScheme() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("label", "Illustrative guarantee scheme (not a real scheme; every value invented)");
        m.put("guarantor", "Illustrative guarantor");
        m.put("coverPct", 0.5);
        m.put("illustrative", true);
        m.put("active", false);
        return m;
    }

    @Override
    public void run(String... args) {
        String type = GuaranteeSchemePolicy.TYPE;
        try {
            if (masters.delivered(type, KEY, null)) {
                log.debug("Shipped master {}/{} is already delivered — not re-validated", type, KEY);
                return;
            }
            Map<String, Object> payload = illustrativeScheme();
            List<String> problems = GuaranteeSchemePolicy.problems(KEY, payload);
            if (!problems.isEmpty()) {
                log.error("The shipped {}/{} is refused by its own schema ({}) — leaving it absent", type, KEY, problems);
                return;
            }
            masters.seedIfAbsent(type, KEY, null, payload, populatedBeforeThisBoot());
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent: {}", type, KEY, e.getMessage());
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
