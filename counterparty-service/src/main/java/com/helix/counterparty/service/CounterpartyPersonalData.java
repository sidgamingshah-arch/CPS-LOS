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
        return List.of(ids, ubo);
    }
}
