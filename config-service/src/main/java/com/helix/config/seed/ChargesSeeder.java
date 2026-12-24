package com.helix.config.seed;

import com.helix.common.charges.ChargeSchedulePolicy;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.LanguageMasterValidator;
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
 * U2 lane e: the charges schedule's shipped records, absent-only, each payload validated before it is inserted (a
 * shipped record the gate would refuse is logged and left absent, never seeded around the gate).
 *
 * <ul>
 *   <li>{@code TAX_RATE/GST} scoped to IN-RBI: rate 0.18, ILLUSTRATIVE and {@code active: false} — not in force, and it
 *       shadows any global GST for IN-RBI deals (no fall-back). A bank states its own tax rate through maker-checker;
 *       no rate is a code literal anywhere.</li>
 *   <li>No {@code CHARGE_SCHEDULE} is seeded: with no schedule in force the charges read lists no line.</li>
 *   <li>{@code DOC_CLAUSE_TEXT en:charges_schedule} (resource {@value #CLAUSE_RESOURCE}), ACTIVE and illustrative: the
 *       optional clause a template may name. No shipped DOC_TEMPLATE_MASTER names it.</li>
 * </ul>
 */
@Component
@Order(42)
public class ChargesSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(ChargesSeeder.class);

    static final String CLAUSE_RESOURCE = "i18n/doc-clause-text-charges-en.json";
    static final String TAX_JURISDICTION = "IN-RBI";

    private final MasterDataService masters;
    private final LanguageMasterValidator language;

    public ChargesSeeder(MasterDataService masters, LanguageMasterValidator language) {
        this.masters = masters;
        this.language = language;
    }

    @Override
    public void run(String... args) {
        boolean rollout = populatedBeforeThisBoot();
        seed(ChargeSchedulePolicy.TAX_TYPE, "GST", TAX_JURISDICTION, gst(), rollout);
        DocumentLanguageSeeder.records(CLAUSE_RESOURCE).forEach((clauseKey, payload) ->
                seed(LanguageMasterValidator.DOC_CLAUSE_TEXT, payload.get("language") + ":" + clauseKey, null,
                        payload, rollout));
    }

    /**
     * The shipped, ILLUSTRATIVE and NOT-IN-FORCE tax rate. Being the IN-RBI record of GST, it also shadows any global
     * GST for IN-RBI deals (a retired deal-jurisdiction record never falls back to the global one), so a schedule naming
     * GST reads TAX_RATE_NOT_STATED there until the bank authors an in-force IN-RBI version. The label says so.
     */
    static Map<String, Object> gst() {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("label", "Goods and services tax (illustrative, not in force; while this IN-RBI record is not in force,"
                + " no global GST applies to IN-RBI deals)");
        m.put("rate", 0.18);
        m.put("illustrative", true);
        m.put("active", false);
        return m;
    }

    private void seed(String type, String key, String jurisdiction, Map<String, Object> payload, boolean rollout) {
        try {
            if (masters.delivered(type, key, jurisdiction)) {
                log.debug("Shipped master {}/{} is already delivered — not re-validated", type, key);
                return;
            }
            ChargeSchedulePolicy.validate(type, key, payload);
            language.validate(type, key, payload);
            masters.seedIfAbsent(type, key, jurisdiction, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent: {}", type, key, e.getMessage());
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
