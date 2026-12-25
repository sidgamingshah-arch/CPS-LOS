package com.helix.origination.service;

import com.helix.common.privacy.DataProtectionSeeds;
import com.helix.common.privacy.PersonalDataCatalog;
import org.springframework.stereotype.Component;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The borrower-side personal data origination-service holds (G3): the deal's documents (their extracted text is what
 * carries the personal data — names, identifiers, addresses) and their machine translations. A retention act needs the
 * application to be over (DECLINED or WITHDRAWN); an application still being appraised, sanctioned or monitored is
 * serving its purpose. The stored bytes in the DMS are not altered here (they are a deployment's archive store), the
 * figures of record (spreads, facilities, collateral) are not personal-data categories, and the audit trail is never
 * in scope.
 */
@Component
public class OriginationPersonalData implements PersonalDataCatalog {

    static final String ENDED = "(SELECT a.status FROM loan_applications a WHERE a.id = %s) IN ('DECLINED', 'WITHDRAWN')";

    @Override
    public List<Category> categories() {
        Map<String, String> docAnon = new LinkedHashMap<>();
        docAnon.put("extracted_text", "[ANONYMISED]");
        Map<String, String> docMatch = new LinkedHashMap<>();
        docMatch.put("COUNTERPARTY_REF", "application_id IN (SELECT a.id FROM loan_applications a WHERE a.counterparty_ref = ?)");
        docMatch.put("APPLICATION_REF", "application_id IN (SELECT a.id FROM loan_applications a WHERE a.reference = ?)");
        Category docs = new Category(DataProtectionSeeds.DEAL_DOCUMENTS, "Deal documents (extracted text)", "documents", "id",
                null, List.of("file_name", "classified_type", "extraction_method", "uploaded_at"), docAnon, "uploaded_at",
                ENDED.formatted("documents.application_id"),
                "(SELECT a.counterparty_ref FROM loan_applications a WHERE a.id = documents.application_id)", docMatch, false,
                "The text read from each uploaded document; the document of record itself stays in the DMS");

        Map<String, String> trAnon = new LinkedHashMap<>();
        trAnon.put("content", "{\"blocks\":[],\"anonymised\":true}");
        Map<String, String> trMatch = new LinkedHashMap<>();
        trMatch.put("COUNTERPARTY_REF", "application_ref IN (SELECT a.reference FROM loan_applications a WHERE a.counterparty_ref = ?)");
        trMatch.put("APPLICATION_REF", "application_ref = ?");
        Category tr = new Category(DataProtectionSeeds.DOCUMENT_TRANSLATIONS, "Machine translations of deal documents",
                "document_translations", "id", null,
                List.of("document_id", "file_name", "target_language", "status", "review_status", "requested_at"), trAnon,
                "requested_at",
                "(SELECT a.status FROM loan_applications a WHERE a.reference = document_translations.application_ref) IN ('DECLINED', 'WITHDRAWN')",
                "(SELECT a.counterparty_ref FROM loan_applications a WHERE a.reference = document_translations.application_ref)",
                trMatch, true, "Advisory machine translations (E3); derived from the documents, never of record");
        // Week U3 (lane d): Account Aggregator statements landed beside the spread. The summary repeats the account
        // identifier (fipName / accountRef), so it is cleared with the data; only a DECLINED / WITHDRAWN application's
        // statements are ever eligible, and a record with no application never is.
        Map<String, String> aaAnon = new LinkedHashMap<>();
        aaAnon.put("data", "{\"anonymised\":true}");
        aaAnon.put("summary", "{\"anonymised\":true}");
        Map<String, String> aaMatch = new LinkedHashMap<>();
        aaMatch.put("COUNTERPARTY_REF", "counterparty_ref = ?");
        aaMatch.put("APPLICATION_REF", "application_ref = ?");
        Category aa = new Category(DataProtectionSeeds.AA_STATEMENTS, "Account Aggregator statements",
                "external_data_records", "id", "domain = 'AA'",
                List.of("counterparty_ref", "application_ref", "provider_code", "provider_reference", "as_of", "fetched_at",
                        "aa_consent_ref", "summary", "data"), aaAnon, "fetched_at",
                "(SELECT a.status FROM loan_applications a WHERE a.reference = external_data_records.application_ref) IN ('DECLINED', 'WITHDRAWN')",
                "counterparty_ref", aaMatch, false,
                "Statements of the borrower's accounts at other banks, delivered by an Account Aggregator under the "
                        + "customer's consent (the AA consent named); the record's reference, provider and dates stay");
        return List.of(docs, tr, aa);
    }
}
