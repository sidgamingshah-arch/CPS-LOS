package com.helix.config.seed;

import com.helix.common.ingest.ExternalData;
import com.helix.common.ingest.ExternalDataDomains;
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
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * U4 lane e (India adapters II).
 *
 * <ul>
 *   <li>The {@code IN_CONSUMER_BUREAU} domain: a consumer bureau for registered persons, global, scoped to IN-RBI,
 *       ILLUSTRATIVE, {@code personFacts: true} (asked only through the individuals bureau door), on a PAN entered with
 *       the request (never served from record, never a date of birth), with its facts at the {@code report.*} paths.
 *       One contract-stub provider {@code STUB_IN_CONSUMER_BUREAU} (UNAPPROVED, UNCONNECTED) and a routing record naming
 *       it. Nothing can be called until a bank enters its licensed provider, a second person approves it, and its host
 *       is on the DATA egress channel; and no individuals policy names the domain (the consumerBureau block ships
 *       absent).</li>
 *   <li>Five REFERENCE providers, one per synthetic mapping II ({@code REF_LITIGATION_WIRE}, {@code REF_NEWS_WIRE},
 *       {@code REF_SANCTIONS_WIRE}, {@code REF_CONSUMER_BUREAU_WIRE}, {@code REF_PERSON_SANCTIONS_WIRE}): global,
 *       UNAPPROVED, UNCONNECTED, ILLUSTRATIVE, named by no routing order.</li>
 * </ul>
 *
 * <p>Absent-only on type + key; every payload goes through its master's gate first, and a refused one stays absent and
 * is logged. Runs after the individuals seeder, so the person-screening domain exists for its reference provider.</p>
 */
@Component
@Order(54)
public class IndiaAdaptersSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(IndiaAdaptersSeeder.class);

    public static final String DOMAIN = "IN_CONSUMER_BUREAU";
    public static final String STUB = "STUB_IN_CONSUMER_BUREAU";

    /** record key, domain, mapping code, the stub path the shape is served at, the label. */
    static final List<String[]> REFERENCES = List.of(
            new String[]{"REF_LITIGATION_WIRE", "LITIGATION", "SYNTH_LITIGATION_WIRE_1", "/wire/litigation_v1", "litigation"},
            new String[]{"REF_NEWS_WIRE", "NEWS", "SYNTH_NEWS_WIRE_1", "/wire/news_v1", "adverse news"},
            new String[]{"REF_SANCTIONS_WIRE", "SCREENING_RT", "SYNTH_SANCTIONS_WIRE_1", "/wire/sanctions_v1", "sanctions screening"},
            new String[]{"REF_CONSUMER_BUREAU_WIRE", DOMAIN, "SYNTH_CONSUMER_BUREAU_WIRE_1", "/wire/consumer_bureau_v1",
                    "consumer bureau"},
            new String[]{"REF_PERSON_SANCTIONS_WIRE", "SCREENING_RT_PERSON", "SYNTH_PERSON_SANCTIONS_WIRE_1",
                    "/wire/person_sanctions_v1", "person screening"});

    private final MasterDataService masters;
    private final ExternalDataMasterValidator validator;

    public IndiaAdaptersSeeder(MasterDataService masters, ExternalDataMasterValidator validator) {
        this.masters = masters;
        this.validator = validator;
    }

    @Override
    public void run(String... args) {
        try {
            boolean rollout = populatedBeforeThisBoot();
            seed(ExternalData.DOMAIN_MASTER, DOMAIN, domainPayload(), rollout);
            seed(ExternalData.PROVIDER_MASTER, STUB, stubPayload(), rollout);
            Map<String, Object> routing = new LinkedHashMap<>();
            routing.put("order", new ArrayList<>(List.of(STUB)));
            routing.put("illustrative", true);
            seed(ExternalData.ROUTING_MASTER, DOMAIN, routing, rollout);
            for (String[] r : REFERENCES) seed(ExternalData.PROVIDER_MASTER, r[0], referencePayload(r), rollout);
        } catch (RuntimeException e) {
            log.error("India adapters II seeding failed — the records not yet written stay absent", e);
        }
    }

    private void seed(String type, String key, Map<String, Object> payload, boolean rollout) {
        if (masters.delivered(type, key, null)) {
            // a record already delivered (seeded or authored) is never re-validated: a seeder validates only a record it
            // is about to insert (as ExternalDataWireSeeder does), so a moved record it cross-reads logs no false ERROR
            log.debug("Shipped {}/{} is already delivered — not re-validated", type, key);
            return;
        }
        try {
            validator.validate(type, key, payload);
        } catch (RuntimeException e) {
            log.error("Shipped {}/{} is refused by its validator ({}) — leaving it absent", type, key, e.getMessage());
            return;
        }
        try {
            masters.seedIfAbsent(type, key, null, payload, rollout);
        } catch (RuntimeException e) {
            log.error("Could not seed shipped {}/{} — leaving it absent", type, key, e);
        }
    }

    static Map<String, Object> domainPayload() {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("label", "Consumer credit bureau report (individual)");
        p.put("sourceSystem", "CREDIT_BUREAU");
        p.put("owner", "COUNTERPARTY");
        p.put("landingConnector", ExternalDataDomains.FACTS);
        p.put("identifiers", new ArrayList<>(List.of("panNumber")));
        Map<String, Object> pan = new LinkedHashMap<>();
        pan.put("key", "panNumber");
        pan.put("label", "Permanent account number (PAN) of the person");
        pan.put("pattern", "^[A-Z]{5}[0-9]{4}[A-Z]$");
        pan.put("source", "REQUEST");
        p.put("identifierTypes", new ArrayList<>(List.of(pan)));
        p.put("evidence", ExternalDataDomains.evidenceRule());
        Map<String, Object> fresh = new LinkedHashMap<>();
        fresh.put("servedFromRecord", false);
        p.put("freshness", fresh);
        p.put("facts", new ArrayList<>(List.of(
                fact("fileStatus", "report.fileStatus", "TEXT", true, "File status"),
                fact("score", "report.score", "NUMBER", false, "Bureau score"),
                fact("enquiriesLast12m", "report.enquiriesLast12m", "NUMBER", false, "Enquiries, last 12 months"),
                fact("overdueAccounts", "report.overdueAccounts", "NUMBER", false, "Overdue accounts"),
                fact("overdueAmount", "report.overdueAmount", "NUMBER", false, "Overdue amount"),
                fact("overdueCurrency", "report.overdueCurrency", "TEXT", false, "Overdue currency"))));
        p.put("jurisdictions", new ArrayList<>(List.of("IN-RBI")));
        p.put("personFacts", true);
        p.put("illustrative", true);
        p.put("note", "U4 lane e (illustrative): a consumer bureau for registered persons, asked only through the "
                + "individuals bureau door with the person's consent; a synthetic shape, never a licensed schema.");
        String why = ExternalDataDomains.validate("SHIPPED_CHECK", p);
        if (why != null) throw new IllegalStateException("shipped domain " + DOMAIN + " fails its own payload gate: " + why);
        return p;
    }

    private static Map<String, Object> fact(String key, String path, String type, boolean required, String label) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("key", key);
        m.put("path", path);
        m.put("type", type);
        m.put("required", required);
        m.put("label", label);
        return m;
    }

    private static Map<String, Object> base(String name, String domain, String path) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("providerName", name);
        p.put("domain", domain);
        p.put("baseUrl", "");
        p.put("host", "");
        p.put("path", path);
        p.put("licenceReference", "");
        p.put("coverage", "");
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
        return p;
    }

    static Map<String, Object> stubPayload() {
        Map<String, Object> p = base("Contract stub — " + DOMAIN + " (not a licensed provider)", DOMAIN,
                "/v1/" + DOMAIN.toLowerCase(java.util.Locale.ROOT));
        p.put("note", "Shipped placeholder (U4 lane e). Not connected and not approved: enter the bank's licensed "
                + "provider and have a second person approve it.");
        return p;
    }

    static Map<String, Object> referencePayload(String[] r) {
        if (ExternalDataWires.find(r[2]) == null) throw new IllegalStateException("no wire mapping " + r[2]);
        Map<String, Object> p = base("Synthetic " + r[4] + " wire reference — not a licensed provider", r[1], r[3]);
        p.put("wireMapping", r[2]);
        p.put("coverage", "Synthetic reference shape; no licence held");
        p.put("note", "U4 lane e reference: speaks the SYNTHETIC wire mapping " + r[2] + " (docs/INTEGRATIONS.md §2d-W). "
                + "Not connected and not approved, and named by no governed order: copy it for a bank's licensed provider.");
        return p;
    }

    /** True when the store held master records before this JVM started (as {@link ExternalDataWireSeeder} decides it). */
    private boolean populatedBeforeThisBoot() {
        Instant started = Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime());
        for (MasterRecord m : masters.listActive("ACTOR_ROLE")) {
            if (m.getCreatedAt() != null && m.getCreatedAt().isBefore(started)) return true;
        }
        return false;
    }
}
