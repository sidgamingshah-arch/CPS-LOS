package com.helix.config.seed;

import com.helix.common.policy.ExternalEwsTrigger;
import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.ExternalIntelligenceRules;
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
 * U3 lane c: two ILLUSTRATIVE external early-warning triggers, seeded DISABLED — {@code EWS_TRIGGER/EXTERNAL_ADVERSE_NEWS}
 * (adverse news items the hub's NEWS record states) and {@code EWS_TRIGGER/EXTERNAL_LITIGATION} (cases pending against
 * the obligor in the hub's LITIGATION record). Disabled, the scan does not read them and no signal moves; a bank sets
 * its own bands and enables one by maker-checker. Absent-only on type + key, as {@link EwsDataGapSeeder} seeds; unlike
 * {@code seedIfAbsent}, which does not validate, each payload is run through the gate's own rules first (the
 * {@link ExternalEwsTrigger} grammar and the domain's registry record) and is left absent, logged, when refused. The
 * D3 domain records are seeded at {@code @Order(20)}, before this.
 */
@Component
@Order(46)
public class ExternalIntelligenceSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(ExternalIntelligenceSeeder.class);

    static final String TYPE = "EWS_TRIGGER"; // ExternalEwsTrigger.MASTER_TYPE (a literal, so the catalogue check reads it)
    static final String NEWS_KEY = "EXTERNAL_ADVERSE_NEWS";
    static final String LITIGATION_KEY = "EXTERNAL_LITIGATION";

    private final MasterDataService masters;

    public ExternalIntelligenceSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    /** The shipped adverse-news trigger: disabled, illustrative bands. */
    static Map<String, Object> newsPayload() {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("enabled", false);
        p.put("illustrative", true);
        p.put("externalDomain", ExternalEwsTrigger.NEWS);
        p.put("measure", ExternalEwsTrigger.ADVERSE_ITEMS);
        p.put("thresholds", bands());
        p.put("criticality", "MEDIUM");
        p.put("nature", "LAGGING");
        p.put("description", "Flags an obligor whose current adverse-news record, as landed by the external data hub, "
                + "states adverse items at or above the band. Counts only: no headline or publisher text is read into the "
                + "signal. Shipped disabled; the bands are illustrative.");
        return p;
    }

    /** The shipped litigation trigger: disabled, illustrative bands. */
    static Map<String, Object> litigationPayload() {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("enabled", false);
        p.put("illustrative", true);
        p.put("externalDomain", ExternalEwsTrigger.LITIGATION);
        p.put("measure", ExternalEwsTrigger.PENDING_AS_RESPONDENT);
        p.put("thresholds", bands());
        p.put("criticality", "MEDIUM");
        p.put("nature", "LAGGING");
        p.put("description", "Flags an obligor whose current litigation record, as landed by the external data hub, "
                + "states cases pending against it (as respondent) at or above the band. Counts only: no case text is "
                + "read into the signal. Shipped disabled; the bands are illustrative.");
        return p;
    }

    private static Map<String, Object> bands() {
        Map<String, Object> th = new LinkedHashMap<>();
        th.put("amber", ">=1");
        th.put("red", ">=3");
        return th;
    }

    @Override
    public void run(String... args) {
        boolean rollout = populatedBeforeThisBoot();
        seed(NEWS_KEY, newsPayload(), rollout);
        seed(LITIGATION_KEY, litigationPayload(), rollout);
    }

    private void seed(String key, Map<String, Object> payload, boolean rollout) {
        // a seeder validates only a record it is about to insert: once delivered, the bank's record is the bank's
        if (masters.delivered(TYPE, key, null)) {
            log.debug("{}/{} already delivered; not re-validated", TYPE, key);
            return;
        }
        try {
            ExternalIntelligenceRules.check(key, payload, masters);
        } catch (ApiException e) {
            log.error("The shipped {}/{} is refused by its own gate ({}) — leaving it absent", TYPE, key, e.getMessage());
            return;
        }
        try {
            masters.seedIfAbsent(TYPE, key, null, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", TYPE, key, e);
        }
    }

    /** True when the store held master records before this JVM started (as {@link ServicingSeeder} decides it). */
    private boolean populatedBeforeThisBoot() {
        Instant started = Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime());
        List<MasterRecord> actors = masters.listActive("ACTOR_ROLE");
        for (MasterRecord r : actors) {
            if (r.getCreatedAt() != null && r.getCreatedAt().isBefore(started)) return true;
        }
        return false;
    }
}
