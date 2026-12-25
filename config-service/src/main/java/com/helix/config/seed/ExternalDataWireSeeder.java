package com.helix.config.seed;

import com.helix.common.ingest.ExternalData;
import com.helix.common.ingest.wire.ExternalDataWires;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.ExternalDataMasterValidator;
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
 * U3 lane e (India adapters I): four REFERENCE {@code EXTERNAL_DATA_PROVIDER} records, one per synthetic wire mapping
 * of helix-common {@code ingest/wire/ExternalDataWires} — {@code REF_MCA_WIRE}, {@code REF_BUREAU_WIRE} (CIBIL),
 * {@code REF_CRILC_WIRE}, {@code REF_GSTN_WIRE}. Each is global, UNAPPROVED, UNCONNECTED ({@code baseUrl ""},
 * {@code host ""}, so no host is on the DATA egress channel) and ILLUSTRATIVE: a shape to copy, never a licensed
 * provider. No routing record is seeded or changed, so no governed order names them; the uat-only overlay
 * {@code config/overlays/india-wire-reference/} is the one place that would, and base never applies it.
 *
 * <p>Absent-only on type + key. {@code seedIfAbsent} does not validate, so each payload goes through the provider
 * gate ({@link ExternalDataMasterValidator}) first; a refused one stays absent and is logged.</p>
 */
@Component
@Order(48)
public class ExternalDataWireSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(ExternalDataWireSeeder.class);

    /** record key, domain, mapping code, the stub path the shape is served at, the label. */
    static final List<String[]> REFERENCES = List.of(
            new String[]{"REF_MCA_WIRE", "MCA", "SYNTH_REGISTRY_WIRE_1", "/wire/registry_v1", "company registry"},
            new String[]{"REF_BUREAU_WIRE", "CIBIL", "SYNTH_COMMERCIAL_BUREAU_WIRE_1", "/wire/commercial_bureau_v1",
                    "commercial bureau"},
            new String[]{"REF_CRILC_WIRE", "CRILC", "SYNTH_CRILC_WIRE_1", "/wire/crilc_v1", "large-credit repository"},
            new String[]{"REF_GSTN_WIRE", "GSTN", "SYNTH_GST_RETURNS_WIRE_1", "/wire/gst_returns_v1", "GST returns"});

    private final MasterDataService masters;
    private final ExternalDataMasterValidator validator;

    public ExternalDataWireSeeder(MasterDataService masters, ExternalDataMasterValidator validator) {
        this.masters = masters;
        this.validator = validator;
    }

    @Override
    public void run(String... args) {
        try {
            boolean rollout = populatedBeforeThisBoot();
            for (String[] r : REFERENCES) {
                if (masters.delivered(ExternalData.PROVIDER_MASTER, r[0], null)) {
                    // a record already delivered (seeded or authored) is never re-validated: a later, stricter validator
                    // must not log an error at every boot for a record this seeder will not touch (ChargesSeeder's pattern)
                    log.debug("Shipped reference provider {} is already delivered — not re-validated", r[0]);
                    continue;
                }
                Map<String, Object> payload = payload(r);
                try {
                    validator.validate(ExternalData.PROVIDER_MASTER, r[0], payload);
                } catch (RuntimeException e) {
                    log.error("Shipped reference provider {} is refused by its validator ({}) — leaving it absent", r[0],
                            e.getMessage());
                    continue;
                }
                try {
                    masters.seedIfAbsent(ExternalData.PROVIDER_MASTER, r[0], null, payload, rollout);
                } catch (RuntimeException e) {
                    log.error("Could not seed shipped reference provider {} — leaving it absent", r[0], e);
                }
            }
        } catch (RuntimeException e) {
            log.error("Wire reference provider seeding failed — the records not yet written stay absent", e);
        }
    }

    static Map<String, Object> payload(String[] r) {
        if (ExternalDataWires.find(r[2]) == null) throw new IllegalStateException("no wire mapping " + r[2]);
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("providerName", "Synthetic " + r[4] + " wire reference — not a licensed provider");
        p.put("domain", r[1]);
        p.put("wireMapping", r[2]);
        p.put("baseUrl", "");
        p.put("host", "");
        p.put("path", r[3]);
        p.put("licenceReference", "");
        p.put("coverage", "Synthetic reference shape; no licence held");
        Map<String, Object> quota = new LinkedHashMap<>();
        quota.put("calls", 100);
        quota.put("period", "MONTH");
        p.put("quota", quota);
        p.put("unitCost", 0.0);
        p.put("currency", "INR");
        p.put("refreshDays", 30);
        p.put("approved", false);
        p.put("timeoutMs", 5000);
        p.put("contractVersion", "1");
        p.put("illustrative", true);
        p.put("note", "U3 lane e reference: speaks the SYNTHETIC wire mapping " + r[2] + " (docs/INTEGRATIONS.md §2d-W). "
                + "Not connected and not approved, and named by no governed order: copy it for a bank's licensed provider.");
        return p;
    }

    /** True when the store held master records before this JVM started (as {@link DocumentAiDepthSeeder} decides it). */
    private boolean populatedBeforeThisBoot() {
        Instant started = Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime());
        for (MasterRecord m : masters.listActive("ACTOR_ROLE")) {
            if (m.getCreatedAt() != null && m.getCreatedAt().isBefore(started)) return true;
        }
        return false;
    }
}
