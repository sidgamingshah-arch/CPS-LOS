package com.helix.counterparty.service;

import com.helix.common.privacy.DataProtectionSeeds;
import com.helix.common.privacy.PersonalDataCatalog;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The borrower-side personal data counterparty-service holds (G3): a counterparty's personal identifiers and contact
 * persons (PAN, TAN, EPF / ESIC numbers, email, phone, key persons, associates) and its beneficial owners who are
 * people. A retention act needs the relationship to have ENDED (lifecycle CLOSED, DROPPED or DISCARDED); a live
 * relationship is still serving its purpose. The counterparty's reference, legal name, KYC status and every figure stay
 * (they are referenced by records of record), and the audit trail is never in scope.
 */
@Component
public class CounterpartyPersonalData implements PersonalDataCatalog {

    /** U4 lane e: a person's consumer-bureau reports (the report rows, and the hub records they pin). */
    public static final String INDIVIDUAL_BUREAU_CHECKS = "INDIVIDUAL_BUREAU_CHECKS";
    public static final String INDIVIDUAL_BUREAU_REPORTS = "INDIVIDUAL_BUREAU_REPORTS";

    static final String ENDED = "lifecycle_status IN ('CLOSED', 'DROPPED', 'DISCARDED')";

    @Override
    public List<Category> categories() {
        Map<String, String> anon = new LinkedHashMap<>();
        anon.put("pan", "[ANONYMISED]");
        anon.put("tan", "[ANONYMISED]");
        anon.put("epf_number", "[ANONYMISED]");
        anon.put("esic_number", "[ANONYMISED]");
        anon.put("email", "[ANONYMISED]");
        anon.put("phone", "[ANONYMISED]");
        anon.put("key_persons", "[]");
        anon.put("associates", "[]");
        Map<String, String> match = new LinkedHashMap<>();
        match.put("COUNTERPARTY_REF", "reference = ?");
        match.put("PAN", "upper(pan) = upper(?)");
        match.put("NAME", "lower(legal_name) = lower(?)");
        match.put("EMAIL", "lower(email) = lower(?)");
        Category ids = new Category(DataProtectionSeeds.COUNTERPARTY_IDENTIFIERS,
                "Counterparty identifiers and contact persons", "counterparties", "id", null,
                List.of("reference", "legal_name", "legal_form", "pan", "gstin", "cin", "registration_no", "tan", "email",
                        "phone", "key_persons", "kyc_status", "lifecycle_status", "rm_id", "last_activity_at"),
                anon, "coalesce(last_activity_at, updated_at, created_at)", ENDED, "reference", match, false,
                "Personal identifiers of the borrower side and its contact / key persons; the reference, legal name, "
                        + "KYC status and figures stay as records of record");

        Map<String, String> uboAnon = new LinkedHashMap<>();
        uboAnon.put("name", "[ANONYMISED]");
        Map<String, String> uboMatch = new LinkedHashMap<>();
        uboMatch.put("COUNTERPARTY_REF", "counterparty_id IN (SELECT c.id FROM counterparties c WHERE c.reference = ?)");
        Category ubo = new Category(DataProtectionSeeds.BENEFICIAL_OWNERS, "Beneficial owners who are persons", "ubo_nodes",
                "id", "node_type = 'PERSON'", List.of("node_key", "name", "country", "effective_ownership", "ubo"), uboAnon,
                "(SELECT coalesce(c.last_activity_at, c.updated_at, c.created_at) FROM counterparties c WHERE c.id = ubo_nodes.counterparty_id)",
                "(SELECT c.lifecycle_status FROM counterparties c WHERE c.id = ubo_nodes.counterparty_id) IN ('CLOSED', 'DROPPED', 'DISCARDED')",
                "(SELECT c.reference FROM counterparties c WHERE c.id = ubo_nodes.counterparty_id)", uboMatch, false,
                "The people in a counterparty's ownership graph; the ownership shares stay (the graph is a record of record)");
        // Theme P: the individuals register. A person may be acted on only when NO counterparty they are linked to (by
        // any role, active or ended) is live; the subject is the person's reference. The encrypted identity columns are
        // shown decrypted on an export (the masked national ID, never the clear one, the index or the fingerprint).
        // A person's rows are matched for an access export by THEIR reference only: a COUNTERPARTY_REF would export the
        // identity of every co-guarantor, UBO and key person ever linked to that counterparty to one requester. A
        // SUBJECT legal hold on any counterparty the person is or was linked to holds their rows too (relatedRefs), since
        // that relationship decides their retention.
        String noLiveLink = "NOT EXISTS (SELECT 1 FROM individual_roles r JOIN counterparties c ON c.id = r.counterparty_id"
                + " WHERE r.individual_id = %s AND (c.lifecycle_status IS NULL OR c.lifecycle_status NOT IN ('CLOSED',"
                + " 'DROPPED', 'DISCARDED')))";
        // The KYC obligation runs from the END of the person's last relationship, not from their registration: the clock is
        // the latest of the row's own time, every linked counterparty's last activity and every role's end (review F1).
        String lastRelationship = "(SELECT max(t) FROM (SELECT %s AS t FROM %s"
                + " UNION ALL SELECT coalesce(c.last_activity_at, c.updated_at, c.created_at) FROM individual_roles r"
                + " JOIN counterparties c ON c.id = r.counterparty_id WHERE r.individual_id = %s"
                + " UNION ALL SELECT r.ended_at FROM individual_roles r WHERE r.individual_id = %s) u)";
        Map<String, String> indAnon = new LinkedHashMap<>();
        indAnon.put("full_name", "[ANONYMISED]");
        indAnon.put("national_id", "[ANONYMISED]");
        indAnon.put("national_id_masked", "[ANONYMISED]");
        indAnon.put("nationality", "[ANONYMISED]");
        indAnon.put("date_of_birth", "[ANONYMISED]");
        indAnon.put("id_expiry", "[ANONYMISED]");
        indAnon.put("id_index", null);
        indAnon.put("identity_fingerprint", null);
        Map<String, String> indMatch = new LinkedHashMap<>();
        indMatch.put("INDIVIDUAL_REF", "reference = ?");
        Category individuals = new Category(DataProtectionSeeds.INDIVIDUALS,
                "Individuals: business owners, guarantors and key persons", "individuals", "id", null,
                List.of("reference", "full_name", "id_type", "issuing_country", "national_id_masked", "nationality",
                        "date_of_birth", "id_expiry"),
                indAnon, lastRelationship.formatted("coalesce(i2.updated_at, i2.created_at)", "individuals i2 WHERE i2.id = individuals.id",
                        "individuals.id", "individuals.id"), noLiveLink.formatted("individuals.id"), "reference",
                indMatch, false,
                "The people linked to counterparties as UBOs, guarantors or key persons (name, national ID, nationality, "
                        + "date of birth, ID expiry — encrypted at rest); the reference and roles stay",
                "SELECT r.individual_id AS dp_id, r.counterparty_ref AS dp_ref FROM individual_roles r");

        Map<String, String> idvAnon = new LinkedHashMap<>();
        idvAnon.put("facts", "{}");
        idvAnon.put("subject_masked", "[ANONYMISED]");
        idvAnon.put("decision_reason", "[ANONYMISED]");
        idvAnon.put("identity_fingerprint", null);
        Map<String, String> idvMatch = new LinkedHashMap<>();
        idvMatch.put("INDIVIDUAL_REF", "individual_ref = ?");
        Category idv = new Category(DataProtectionSeeds.INDIVIDUAL_IDV_CHECKS,
                "Identity verification (ID&V) checks of individuals", "individual_idv_checks", "id", null,
                List.of("individual_ref", "method", "status", "document_kind", "domain", "subject_masked", "match_result",
                        "facts", "recorded_at", "decided_by", "decided_at", "valid_until"),
                idvAnon, lastRelationship.formatted("coalesce(k2.decided_at, k2.recorded_at)",
                        "individual_idv_checks k2 WHERE k2.id = individual_idv_checks.id", "individual_idv_checks.individual_id",
                        "individual_idv_checks.individual_id"), noLiveLink.formatted("individual_idv_checks.individual_id"),
                "individual_ref", idvMatch, false,
                "Each person's manual and online ID&V checks (the registry's stated facts, the masked subject); the "
                        + "status, method and evidence hashes stay",
                "SELECT k.id AS dp_id, r.counterparty_ref AS dp_ref FROM individual_idv_checks k"
                        + " JOIN individual_roles r ON r.individual_id = k.individual_id");

        // A person's roles: the only personal content is why a role ended (free text, encrypted at rest). The role, its
        // counterparty and its dates stay (the link is a record of record); the subject and eligibility are the person's.
        Map<String, String> roleAnon = new LinkedHashMap<>();
        roleAnon.put("end_reason", "[ANONYMISED]");
        Map<String, String> roleMatch = new LinkedHashMap<>();
        roleMatch.put("INDIVIDUAL_REF", "individual_ref = ?");
        Category roles = new Category(DataProtectionSeeds.INDIVIDUAL_ROLES,
                "Roles of individuals on counterparties", "individual_roles", "id", null,
                List.of("individual_ref", "counterparty_ref", "role", "designation", "application_ref", "created_at",
                        "ended_at", "end_reason"),
                roleAnon, lastRelationship.formatted("coalesce(r2.ended_at, r2.created_at)",
                        "individual_roles r2 WHERE r2.id = individual_roles.id", "individual_roles.individual_id",
                        "individual_roles.individual_id"), noLiveLink.formatted("individual_roles.individual_id"),
                "individual_ref", roleMatch, false,
                "Each person's UBO / guarantor / key-person roles on counterparties (the reason a role ended, encrypted "
                        + "at rest); the role, its counterparty and its dates stay",
                "SELECT r.id AS dp_id, r2.counterparty_ref AS dp_ref FROM individual_roles r"
                        + " JOIN individual_roles r2 ON r2.individual_id = r.individual_id");
        // Theme P (week 4): decisions on absorption candidates. The only personal content is the dismiss / reopen reason
        // (free text, encrypted at rest); a LINKED row names a person, matched by THEIR reference only. A row with no
        // person follows its counterparty's relationship; a row naming a person follows the person's last relationship.
        Map<String, String> absAnon = new LinkedHashMap<>();
        absAnon.put("reason", "[ANONYMISED]");
        Map<String, String> absMatch = new LinkedHashMap<>();
        absMatch.put("INDIVIDUAL_REF", "individual_id = (SELECT i.id FROM individuals i WHERE i.reference = ?)");
        String cpNotLive = "NOT EXISTS (SELECT 1 FROM counterparties c WHERE c.id = individual_absorptions.counterparty_id"
                + " AND (c.lifecycle_status IS NULL OR c.lifecycle_status NOT IN ('CLOSED', 'DROPPED', 'DISCARDED')))";
        Category absorptions = new Category(DataProtectionSeeds.INDIVIDUAL_ABSORPTIONS,
                "Absorption decisions on people named elsewhere", "individual_absorptions", "id", null,
                List.of("source_kind", "outcome", "application_ref", "reason", "decided_by", "decided_at"),
                absAnon, "CASE WHEN individual_absorptions.individual_id IS NULL THEN (SELECT coalesce(c.last_activity_at,"
                        + " c.updated_at, c.created_at) FROM counterparties c WHERE c.id = individual_absorptions.counterparty_id)"
                        + " ELSE " + lastRelationship.formatted("a2.decided_at",
                        "individual_absorptions a2 WHERE a2.id = individual_absorptions.id", "individual_absorptions.individual_id",
                        "individual_absorptions.individual_id") + " END",
                "((individual_absorptions.individual_id IS NULL AND " + cpNotLive + ") OR (individual_absorptions.individual_id"
                        + " IS NOT NULL AND " + noLiveLink.formatted("individual_absorptions.individual_id") + "))",
                "coalesce((SELECT i.reference FROM individuals i WHERE i.id = individual_absorptions.individual_id),"
                        + " (SELECT c.reference FROM counterparties c WHERE c.id = individual_absorptions.counterparty_id))",
                absMatch, false,
                "Each decision to link, dismiss or reopen a person named in a profile, the UBO graph or a deal (the dismiss /"
                        + " reopen reason, encrypted at rest); the source kind, outcome and dates stay",
                "SELECT a.id AS dp_id, c.reference AS dp_ref FROM individual_absorptions a"
                        + " JOIN counterparties c ON c.id = a.counterparty_id"
                        + " UNION ALL SELECT a.id AS dp_id, r.counterparty_ref AS dp_ref FROM individual_absorptions a"
                        + " JOIN individual_roles r ON r.individual_id = a.individual_id");
        // Theme P (week 4, P2a): per-person screenings. The masked subject is the only personal content (the last three
        // characters of the name the hub's call log holds); the result, counts, record pins and dates stay. The hits
        // themselves are the counterparty's screening hits (outside this catalog, as before).
        Map<String, String> scrAnon = new LinkedHashMap<>();
        scrAnon.put("subject_masked", "[ANONYMISED]");
        scrAnon.put("identity_fingerprint", null);
        Map<String, String> scrMatch = new LinkedHashMap<>();
        scrMatch.put("INDIVIDUAL_REF", "individual_ref = ?");
        Category screenings = new Category(DataProtectionSeeds.INDIVIDUAL_SCREENINGS,
                "Screenings of individuals", "individual_screenings", "id", null,
                List.of("individual_ref", "counterparty_ref", "domain", "subject_masked", "result", "match_count",
                        "outcome", "recorded_at"),
                scrAnon, lastRelationship.formatted("s2.recorded_at",
                        "individual_screenings s2 WHERE s2.id = individual_screenings.id", "individual_screenings.individual_id",
                        "individual_screenings.individual_id"), noLiveLink.formatted("individual_screenings.individual_id"),
                "individual_ref", scrMatch, false,
                "Each person's sanctions / PEP screenings on a counterparty (the masked subject the call log holds); the "
                        + "result, hit count, record pins and dates stay",
                "SELECT s.id AS dp_id, r.counterparty_ref AS dp_ref FROM individual_screenings s"
                        + " JOIN individual_roles r ON r.individual_id = s.individual_id");
        // Week U3 (lane d): the Account Aggregator consent register. The customer's AA handle is encrypted at rest and
        // exported MASKED only (an export shows an encrypted column decrypted, so the clear column and its index are never
        // on the export list); the consent's terms, its CONSENT_RECORD pin and its status stay as records of record.
        Map<String, String> aaAnon = new LinkedHashMap<>();
        aaAnon.put("customer_handle", "[ANONYMISED]");
        aaAnon.put("customer_handle_masked", "[ANONYMISED]");
        aaAnon.put("customer_handle_index", null);
        Map<String, String> aaMatch = new LinkedHashMap<>();
        aaMatch.put("COUNTERPARTY_REF", "counterparty_ref = ?");
        Category aaConsents = new Category(DataProtectionSeeds.AA_CONSENTS, "Account Aggregator consents", "aa_consents",
                "id", null, List.of("reference", "counterparty_ref", "aa_provider_code", "consent_handle",
                        "customer_handle_masked", "purpose_code", "fi_types", "data_from", "data_to", "consent_start",
                        "consent_expiry", "fetch_type", "frequency_unit", "frequency_value", "consent_record_key", "status",
                        "registered_at"), aaAnon,
                "(SELECT coalesce(c.last_activity_at, c.updated_at, c.created_at) FROM counterparties c WHERE c.reference = aa_consents.counterparty_ref)",
                "(SELECT c.lifecycle_status FROM counterparties c WHERE c.reference = aa_consents.counterparty_ref) IN ('CLOSED', 'DROPPED', 'DISCARDED')",
                "counterparty_ref", aaMatch, false,
                "The Account Aggregator consents registered for a counterparty (the customer's AA handle, encrypted at rest "
                        + "and shown masked); the terms, the CONSENT_RECORD pin and the status stay");
        // U4 lane e: a person's consumer-bureau reports. The row pins the masked ID and copies the report's facts; both
        // are anonymised like an ID&V check's, and the result status, record pins, consent pin and dates stay.
        Map<String, String> burAnon = new LinkedHashMap<>();
        burAnon.put("facts", "{}");
        burAnon.put("subject_masked", "[ANONYMISED]");
        burAnon.put("identity_fingerprint", null);
        Map<String, String> burMatch = new LinkedHashMap<>();
        burMatch.put("INDIVIDUAL_REF", "individual_ref = ?");
        Category bureauChecks = new Category(INDIVIDUAL_BUREAU_CHECKS,
                "Consumer-bureau reports on individuals", "individual_bureau_checks", "id", null,
                List.of("individual_ref", "counterparty_ref", "domain", "result_status", "as_of", "subject_masked", "facts",
                        "evidence_stored_doc_id", "recorded_at"),
                burAnon, lastRelationship.formatted("b2.recorded_at",
                        "individual_bureau_checks b2 WHERE b2.id = individual_bureau_checks.id",
                        "individual_bureau_checks.individual_id", "individual_bureau_checks.individual_id"),
                noLiveLink.formatted("individual_bureau_checks.individual_id"),
                "individual_ref", burMatch, false,
                "Each person's consumer-bureau reports on a counterparty (the masked ID the call log holds, the report's "
                        + "facts); the result status, record pins, consent pin and dates stay",
                "SELECT b.id AS dp_id, r.counterparty_ref AS dp_ref FROM individual_bureau_checks b"
                        + " JOIN individual_roles r ON r.individual_id = b.individual_id");
        // ...and the hub's own landed records of those reports (subject_kind INDIVIDUAL), matched through the report row
        // that pins them. A record no report row pins (STALE or UNATTRIBUTABLE after it landed) follows its counterparty
        // reference, as the absorptions category's rows with no person do.
        String burPerson = "(SELECT b.individual_id FROM individual_bureau_checks b WHERE b.hub_record_id = external_data_records.id)";
        String repCpClock = "(SELECT coalesce(c.last_activity_at, c.updated_at, c.created_at) FROM counterparties c"
                + " WHERE c.reference = external_data_records.counterparty_ref)";
        String repCpNotLive = "NOT EXISTS (SELECT 1 FROM counterparties c WHERE c.reference = external_data_records.counterparty_ref"
                + " AND (c.lifecycle_status IS NULL OR c.lifecycle_status NOT IN ('CLOSED', 'DROPPED', 'DISCARDED')))";
        Map<String, String> repAnon = new LinkedHashMap<>();
        repAnon.put("data", "{}");
        repAnon.put("summary", "{}");
        repAnon.put("subject_masked", "[ANONYMISED]");
        Map<String, String> repMatch = new LinkedHashMap<>();
        repMatch.put("INDIVIDUAL_REF", "id IN (SELECT b.hub_record_id FROM individual_bureau_checks b WHERE b.individual_ref = ?)");
        Category bureauReports = new Category(INDIVIDUAL_BUREAU_REPORTS,
                "Consumer-bureau records of individuals held by the external data hub", "external_data_records", "id",
                "subject_kind = 'INDIVIDUAL'",
                List.of("counterparty_ref", "domain", "provider_code", "result_status", "subject_masked", "data",
                        "fetched_at"),
                repAnon, "CASE WHEN " + burPerson + " IS NULL THEN " + repCpClock + " ELSE "
                        + lastRelationship.formatted("x2.fetched_at",
                        "external_data_records x2 WHERE x2.id = external_data_records.id", burPerson, burPerson) + " END",
                "((" + burPerson + " IS NULL AND " + repCpNotLive + ") OR (" + burPerson + " IS NOT NULL AND "
                        + noLiveLink.formatted(burPerson) + "))",
                "coalesce((SELECT b.individual_ref FROM individual_bureau_checks b WHERE b.hub_record_id = external_data_records.id),"
                        + " external_data_records.counterparty_ref)",
                repMatch, false,
                "The hub's landed consumer-bureau records of a person (the masked ID, the report's data and summary); the "
                        + "domain, provider, result status, pins and dates stay",
                "SELECT x.id AS dp_id, x.counterparty_ref AS dp_ref FROM external_data_records x WHERE x.subject_kind = 'INDIVIDUAL'"
                        + " UNION ALL SELECT b.hub_record_id AS dp_id, r.counterparty_ref AS dp_ref FROM individual_bureau_checks b"
                        + " JOIN individual_roles r ON r.individual_id = b.individual_id");
        return List.of(ids, ubo, individuals, idv, roles, absorptions, screenings, aaConsents, bureauChecks, bureauReports);
    }
}
