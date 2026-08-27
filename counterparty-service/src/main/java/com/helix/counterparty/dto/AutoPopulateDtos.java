package com.helix.counterparty.dto;

import com.helix.common.ingest.Ingestion.Result;

import java.util.List;

/**
 * Vendor-shaped (raw) payloads and request/response records for the source-system AUTO-POPULATE,
 * inbound-DMS and NEWS feeds. Raw shapes deliberately use vendor field names (MCA / GSTN / a news
 * aggregator) — the connectors own the mapping onto the canonical shapes in
 * {@code com.helix.common.ingest.Canonical}.
 */
public final class AutoPopulateDtos {

    private AutoPopulateDtos() {
    }

    /**
     * Raw corporate-registry payload (MCA / UAE-registry style field names). Dates arrive as
     * strings because registries render them inconsistently; the connector parses them and warns
     * rather than failing when one is unusable.
     *
     * <p>{@code registrationAuthority} is the issuing registry office ("Registrar of Companies,
     * Mumbai") and {@code placeOfIncorporation} the city/state of the registered office — real
     * registries return both separately from the postal {@code registeredAddress}, and the
     * borrower-profile fields of the same name mean exactly these. Neither is ever inferred from
     * the address or from the vendor id.</p>
     */
    public record RawRegistryPayload(String companyName, String cin, String companyClass,
                                     String dateOfIncorporation, String companyStatus,
                                     String registrationAuthority, String placeOfIncorporation,
                                     String registeredAddress, String country,
                                     List<RawDirector> directors) {
        public record RawDirector(String name, String designation) {
        }
    }

    /** Raw GST / tax-registration payload (GSTN-style field names). */
    public record RawGstPayload(String gstin, String tradeName, Double turnover, String filingStatus,
                                String taxPeriod, String registrationDate) {
    }

    /** Raw news / adverse-media aggregator payload: zero or more stories about one entity. */
    public record RawNewsPayload(String entityName, List<RawStory> stories) {
        public record RawStory(String headline, String body, String link, String publisher,
                               String publishedOn, String topic, String tone, Double score) {
        }
    }

    /**
     * Raw source-system document payload: the bytes base64-encoded, exactly like the DMS
     * {@code POST /api/documents} upload contract, so an external system pushes a document the
     * same way a browser does.
     */
    public record RawSourceDocumentPayload(String docType, String filename, String contentType,
                                           String contentBase64) {
    }

    /** Human review of a news signal: the named disposition plus an optional remark. */
    public record NewsReviewRequest(String disposition, String note) {
    }

    /** Human accept / reject of an auto-populated profile field: an optional remark. */
    public record FieldReviewRequest(String note) {
    }

    /**
     * Outcome of the combined auto-populate run: one {@link Result} per feed attempted, in feed
     * order, plus the number of ADVISORY profile fields now awaiting a human accept. No
     * authoritative profile field is written by a run — {@code profileFieldsWritten} is always 0.
     */
    public record AutoPopulateRun(String counterpartyReference, List<Result> results,
                                  int pendingFields, int profileFieldsWritten) {
    }
}
