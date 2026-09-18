package com.helix.common.ingest;

import com.helix.common.ingest.Ingestion.Provenance;

import java.time.LocalDate;
import java.util.List;

/**
 * Canonical, jurisdiction-agnostic shapes that external source data is mapped onto
 * (PRD §7/§8). These are the contracts a connector must produce; each carries
 * provenance so every downstream figure traces to its source and version.
 */
public final class Canonical {

    private Canonical() {
    }

    /** Credit bureau pull (CIBIL / Experian / Equifax …). */
    public record BureauReport(String subjectName, String identifier, Integer creditScore, String scoreModel,
                               int inquiriesLast6m, int delinquenciesLast24m, int openTradelines,
                               double totalOutstanding, Integer oldestAccountMonths, Provenance provenance) {
    }

    /**
     * Corporate registry record (MCA / UAE registry).
     *
     * <p>{@code registrationAuthority} is the issuing registry office the record was filed with
     * ("Registrar of Companies, Mumbai") and {@code placeOfIncorporation} the city/state of the
     * registered office — both are distinct, separately-returned registry attributes, and both are
     * what the borrower profile means by those field names. They are deliberately NOT derived from
     * {@code registeredAddress} (a postal address) or from the vendor id.</p>
     */
    public record RegistryRecord(String legalName, String registrationNo, String legalForm,
                                 LocalDate incorporationDate, String status, String registrationAuthority,
                                 String placeOfIncorporation, String registeredAddress,
                                 String country, List<Director> directors, List<OwnershipEdge> ownership,
                                 Provenance provenance) {
        public record Director(String name, String role) {
        }

        /** Declared ownership edge — parent owns child by pct (0..1). */
        public record OwnershipEdge(String parentKey, String parentName, String childKey,
                                    double ownershipPct, String holderType) {
        }
    }

    /**
     * GST / tax filing summary. {@code legalName} is the registered trade name and
     * {@code registrationDate} the date the registration took effect — both are the fields a
     * real tax-authority lookup returns alongside the filing hygiene, and both are what the
     * borrower-profile auto-populate path can legitimately evidence from a tax registration.
     */
    public record GstRecord(String gstin, String legalName, double annualTurnover, String filingStatus,
                            String lastReturnPeriod, LocalDate registrationDate, Provenance provenance) {
    }

    /** Sanctions / PEP / adverse-media screening result. */
    public record ScreeningResult(String subjectName, List<Hit> hits, Provenance provenance) {
        public record Hit(String listSource, String matchedName, double matchScore, String severity,
                          List<String> matchedAttributes) {
        }
    }

    /** Core-banking facility position & conduct (booking round-trip + servicing). */
    public record CoreBankingPosition(String facilityRef, double limit, double drawn, double undrawn,
                                      String currency, int daysPastDue, Double conductScore, String status,
                                      Provenance provenance) {
    }

    /** A repayment event from the servicing system (principal/interest split, value-dated). */
    public record RepaymentEvent(String facilityRef, double amount, double principalComponent,
                                 double interestComponent, String currency, LocalDate valueDate,
                                 String externalRef, Provenance provenance) {
    }

    /** A single market-data observation (for SA-CCR/CVA inputs, peer/macro). */
    public record MarketDataPoint(String instrument, LocalDate asOf, double value, String unit,
                                  Provenance provenance) {
    }

    /**
     * A single external credit rating published by a rating agency for an obligor (or one of its
     * issues). The agency's OWN scale value is carried verbatim ({@code agencyScaleValue}) — it is
     * deliberately NOT translated here, because the agency-scale → internal-master-ladder notch
     * equivalence is authored CONFIG (an {@code EXTERNAL_RATING_EQUIVALENCE} master), not connector
     * code. A value with no authored equivalence must stay UNMAPPED rather than be guessed onto a
     * nearby grade.
     */
    public record IssuerRating(String agencyCode, String agencyName, String subjectName,
                               String subjectIdentifier, String agencyScaleValue, String ratingType,
                               String issueIdentifier, String outlook, String ratingAction,
                               LocalDate ratingAsOf, Boolean solicited, String watchStatus,
                               Provenance provenance) {
    }

    /**
     * A news / adverse-media pull for a subject: zero or more stories. Each item is an ADVISORY
     * SIGNAL ONLY — it raises something for a named human to review and never becomes, clears or
     * reopens a {@link ScreeningResult.Hit}. Screening hits carry real dispositions and gate CDD
     * sign-off, so the two lanes stay strictly separate.
     *
     * <p>{@code relevance} is the VENDOR's own 0..1 score, clamped into range (0.5 when the vendor
     * supplies none). It orders the review queue and is never a credit figure. {@code category} and
     * {@code sentiment} are the aggregator's own labels where it supplies them; where it does not,
     * a deterministic keyword classifier fills them in — a fixed word list, no model anywhere in
     * this path. The classifier never touches {@code relevance}.</p>
     */
    public record NewsFeed(String subjectName, List<Item> items, Provenance provenance) {
        public record Item(String headline, String summary, String url, String publisher,
                           LocalDate publishedOn, String category, String sentiment, double relevance) {
        }
    }

    /**
     * A document fetched FROM a source system (registry certificate, tax return, bureau report),
     * destined for the platform's single governed DMS lane ({@code com.helix.common.dms}) with its
     * provenance attached. A fetched document is EVIDENCE, never a decision.
     */
    public record FetchedDocument(String subjectRef, String docType, String filename,
                                  String contentType, byte[] content, Provenance provenance) {
    }

    /**
     * One source-evidenced borrower-profile field: the EXACT borrower-profile field key, the value
     * as the source renders it (string form — coerced on accept), and a short evidence note naming
     * the source attribute it came from. ADVISORY until a named human accepts it — an unaccepted
     * sourced field is never the authoritative profile value.
     */
    public record SourcedField(String fieldKey, String value, String evidence, Provenance provenance) {
    }

    /** Inbound CRM account/relationship profile (relationship-master back-fill for an obligor). */
    public record CrmProfile(String crmId, String accountName, String relationshipManager, String segment,
                             double relationshipValue, String primaryContactName, String primaryContactEmail,
                             List<String> productsHeld, String lifecycleStage, Provenance provenance) {
    }
}
