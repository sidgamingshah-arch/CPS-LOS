package com.helix.config.seed;

import com.helix.common.ingest.ExternalData;
import com.helix.common.ingest.ExternalDataDomains;

import com.helix.common.individual.IndividualIdentityPolicySchema;
import com.helix.config.entity.MasterRecord;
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
 * Theme P (BDB week 3, lane d): the ILLUSTRATIVE {@code INDIVIDUAL_IDENTITY_POLICY/DEFAULT} — the accepted ID types
 * (CPR, PASSPORT, EMIRATES_ID, PAN), the manual document kinds, a 365-day validity and the CPR online check through
 * the seeded {@code BH_EKYC} domain. Absent-only on type + key, like {@link MasterSeeder} and
 * {@link DecisioningSeeder}; runs after both. A delivery into a store that was already populated before this boot
 * (a release roll-out into a running installation) is audited {@code MASTER_SEEDED}; a first install is not.
 */
@Component
@Order(29)
public class IndividualsSeeder implements CommandLineRunner {

    private static final Logger log = LoggerFactory.getLogger(IndividualsSeeder.class);

    private final MasterDataService masters;

    public IndividualsSeeder(MasterDataService masters) {
        this.masters = masters;
    }

    @Override
    public void run(String... args) {
        try {
            masters.seedIfAbsent(IndividualIdentityPolicySchema.TYPE, IndividualIdentityPolicySchema.RECORD_KEY, null,
                    IndividualIdentityPolicySchema.seed(), populatedBeforeThisBoot());
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", IndividualIdentityPolicySchema.TYPE,
                    IndividualIdentityPolicySchema.RECORD_KEY, e);
        }
        // Theme P (week 4): the person form's FIELD_POLICY — its fields are the register request's components, with NO
        // rule, so registration is unchanged until a bank authors one (maker-checker).
        seed("FIELD_POLICY", "INDIVIDUAL", fieldsOf("fullName", "idType", "issuingCountry", "nationalId", "nationality",
                "dateOfBirth", "idExpiry"));
        // Theme P (week 4, P2a): per-person screening as configuration — a SCREENING domain whose identifiers are entered
        // with the request (the person's name and nationality; never a date of birth), a contract-stub provider that is
        // UNAPPROVED and unconnected, and its routing. The individuals policy names it only once a bank adds a
        // screening block (maker-checker); until then screening a person is 409 INDIVIDUAL_SCREENING_NOT_CONFIGURED.
        seed(ExternalData.DOMAIN_MASTER, PERSON_SCREENING, personScreeningDomain());
        seed(ExternalData.PROVIDER_MASTER, "STUB_" + PERSON_SCREENING, stubProvider(PERSON_SCREENING));
        seed(ExternalData.ROUTING_MASTER, PERSON_SCREENING, routing("STUB_" + PERSON_SCREENING));
        // Theme P (week 4, P2b): the ID-expiry reminders' wording and routes — internal only (no _APPLICANT template, no
        // applicant leg): the counterparty's RM of record by name plus COMPLIANCE. The vars never carry the person's
        // name, date of birth or the expiry date.
        seed("EMAIL_TEMPLATE", "INDIVIDUAL_ID_EXPIRING", template(
                "An identity document is about to expire — {{individualRef}} on {{counterpartyRef}}",
                "{{individualRef}} ({{roleText}} of {{counterpartyName}}, {{counterpartyRef}}) holds a {{idType}} ending "
                        + "{{nationalIdMasked}} that expires within {{daysBefore}} days. Ask for the renewed document and "
                        + "record its ID&V before it lapses."));
        seed("EMAIL_TEMPLATE", "INDIVIDUAL_ID_EXPIRED", template(
                "An identity document has expired — {{individualRef}} on {{counterpartyRef}}",
                "{{individualRef}} ({{roleText}} of {{counterpartyName}}, {{counterpartyRef}}) holds a {{idType}} ending "
                        + "{{nationalIdMasked}} that has expired. The person's ID&V reads EXPIRED until a renewed document "
                        + "is recorded and verified."));
        seed("NOTIFICATION_ROUTE", "INDIVIDUAL_ID_EXPIRING", routeOf(List.of("COMPLIANCE")));
        seed("NOTIFICATION_ROUTE", "INDIVIDUAL_ID_EXPIRED", routeOf(List.of("COMPLIANCE")));
    }

    /** Absent-only on type + key; a failure leaves that one record absent and never stops the boot. */
    private void seed(String type, String key, Map<String, Object> payload) {
        try {
            masters.seedIfAbsent(type, key, null, payload, populatedBeforeThisBoot());
        } catch (RuntimeException e) {
            log.error("Could not seed shipped master {}/{} — leaving it absent", type, key, e);
        }
    }

    /** The person-screening domain's code (EXTERNAL_DATA_DOMAIN / provider STUB_ / routing). */
    static final String PERSON_SCREENING = "SCREENING_RT_PERSON";

    static Map<String, Object> personScreeningDomain() {
        Map<String, Object> name = new LinkedHashMap<>();
        name.put("key", "personName");
        name.put("label", "Person's full name");
        name.put("pattern", "^[\\p{L}][\\p{L} .'-]{1,119}$");
        name.put("source", "REQUEST");
        Map<String, Object> nat = new LinkedHashMap<>();
        nat.put("key", "nationality");
        nat.put("label", "Nationality (ISO 3166 alpha-2)");
        nat.put("pattern", "^[A-Z]{2}$");
        nat.put("source", "REQUEST");
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("label", "Real-time sanctions and watch-list screening of a person");
        p.put("sourceSystem", "SANCTIONS_SCREENING");
        p.put("owner", "COUNTERPARTY");
        p.put("landingConnector", "SCREENING");
        p.put("identifiers", new ArrayList<>(List.of("personName")));
        p.put("identifierTypes", new ArrayList<>(List.of(name, nat)));
        p.put("evidence", ExternalDataDomains.evidenceRule());
        Map<String, Object> fresh = new LinkedHashMap<>();
        fresh.put("servedFromRecord", false);
        p.put("freshness", fresh);
        // asked only through the individuals screening door, never the counterparty's external-data doors (d-privacy-2)
        p.put("personScreening", true);
        p.put("illustrative", true);
        p.put("note", "Theme P: a person (UBO, guarantor, key person) screened by name and nationality; the hits land OPEN "
                + "on the counterparty through the existing screening connector. No date of birth is sent. Asked only "
                + "through POST /counterparty/api/individuals/{ref}/screening.");
        String why = ExternalDataDomains.validate("SHIPPED_CHECK", p);
        if (why != null) throw new IllegalStateException("shipped domain " + PERSON_SCREENING + " fails its own payload gate: " + why);
        return p;
    }

    private static Map<String, Object> stubProvider(String domain) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("providerName", "Contract stub — " + domain + " (not a licensed provider)");
        p.put("domain", domain);
        p.put("baseUrl", "");
        p.put("host", "");
        p.put("path", "/v1/" + domain.toLowerCase(java.util.Locale.ROOT));
        p.put("licenceReference", "");
        p.put("coverage", "");
        Map<String, Object> quota = new LinkedHashMap<>();
        quota.put("calls", 100);
        quota.put("period", "MONTH");
        p.put("quota", quota);
        p.put("unitCost", 0.0);
        p.put("currency", "USD");
        p.put("refreshDays", 1);
        p.put("approved", false);
        p.put("timeoutMs", 5000);
        p.put("contractVersion", "1");
        p.put("illustrative", true);
        p.put("note", "Shipped placeholder (Theme P). Not connected and not approved: enter the bank's licensed provider "
                + "and have a second person approve it.");
        return p;
    }

    private static Map<String, Object> routing(String provider) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("order", new ArrayList<>(List.of(provider)));
        p.put("illustrative", true);
        return p;
    }

    private static Map<String, Object> template(String subject, String body) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("subject", subject);
        p.put("body", body);
        return p;
    }

    private static Map<String, Object> routeOf(List<String> roles) {
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("roles", new ArrayList<>(roles));
        return p;
    }

    /** A FIELD_POLICY field list with no rule on any field: {@code {fields: [{field: k}, ...]}}. */
    private static Map<String, Object> fieldsOf(String... keys) {
        List<Map<String, Object>> fields = new ArrayList<>();
        for (String k : keys) {
            Map<String, Object> f = new LinkedHashMap<>();
            f.put("field", k);
            fields.add(f);
        }
        Map<String, Object> p = new LinkedHashMap<>();
        p.put("fields", fields);
        return p;
    }

    /**
     * True when the store held master records before this JVM started: the earlier seeders of this boot have already
     * written a fresh install's records, so "anything present" is not the signal; a record created before the boot is.
     */
    private boolean populatedBeforeThisBoot() {
        Instant started = Instant.ofEpochMilli(ManagementFactory.getRuntimeMXBean().getStartTime());
        for (MasterRecord r : masters.listActive("ACTOR_ROLE")) {
            if (r.getCreatedAt() != null && r.getCreatedAt().isBefore(started)) return true;
        }
        return false;
    }
}
