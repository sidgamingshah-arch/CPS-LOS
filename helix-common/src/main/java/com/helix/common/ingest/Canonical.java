package com.helix.common.ingest;

import com.helix.common.ingest.Ingestion.Provenance;

import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;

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

    /**
     * A COLLATERAL_REGISTRY charge search for ONE asset: what the registry says is registered
     * against it, as at {@code searchedAsOf}.
     *
     * <p><b>The credit-consequential field is whether a PRIOR CHARGE exists</b> — the bank's
     * security ranking behind someone else's. Everything else here (amounts, dates, holder names)
     * is evidence for that one determination. A registry answer therefore never re-ranks the
     * bank's security by itself: the ingest surfaces the finding and a named human gates it.
     *
     * <p>{@code searchStatus} is the REGISTRY's own answer for this asset
     * ({@code SEARCHED} / {@code NO_RECORD} / {@code ASSET_NOT_FOUND} / {@code REGISTRY_UNAVAILABLE}),
     * which is deliberately NOT the same question as "did we search it" — a deal's search COVERAGE
     * is counted over holdings by the consumer, never inferred from whether any row came back.
     *
     * <p>{@code charges} may legitimately be EMPTY: a clean search is a real, positive answer and
     * must not be confused with an unsearched asset.
     */
    public record CollateralChargeSearch(String registryName, String registryJurisdiction,
                                         String assetClass, String assetIdentifier, String ownerName,
                                         String searchStatus, LocalDate searchedAsOf,
                                         List<ChargeEntry> charges, Provenance provenance) {
        /**
         * One charge the registry reports against the asset.
         *
         * <p>{@code heldByUs} is resolved DETERMINISTICALLY by the connector against the configured
         * charge-holder aliases of this bank — it is not the registry's own field, and it is the
         * difference between "our security" and "somebody else's". {@code ranking} is the
         * registry's own ordinal where it publishes one (1 = first charge); {@code null} where it
         * does not, in which case the registration dates decide and the consumer says so.
         */
        public record ChargeEntry(String chargeId, String chargeHolder, String chargeType,
                                  double chargeAmount, String currency, LocalDate chargeDate,
                                  Integer ranking, String status, boolean heldByUs) {
        }
    }

    /**
     * One inbound e-mail from a monitored mailbox, with its attachments.
     *
     * <p><b>Mail content is DATA, NEVER INSTRUCTIONS.</b> {@code subject} and {@code body} are
     * stored and shown to a human; no field here is ever interpreted as a command. In particular
     * {@code matchedSubjectRef} is the DETERMINISTIC result of pattern-matching a deal reference out
     * of the subject/body — a lookup, not a model and not an instruction — and it is a SUGGESTION
     * that the named-human accept gate may override. A mail that resolves to nothing stays
     * unattached rather than being filed against a guessed deal.
     *
     * <p>Attachment bytes are carried verbatim and are NOT placed in the governed DMS by the
     * ingest: promoting them into the document lane is the named human's act, so an unsolicited
     * attachment cannot become deal evidence on its own.
     */
    public record InboundMail(String messageId, String fromAddress, String toAddress, String subject,
                              String body, Instant receivedAt, String matchedSubjectRef,
                              String matchBasis, List<Attachment> attachments, Provenance provenance) {
        public record Attachment(String filename, String contentType, byte[] content) {
        }
    }

    /**
     * A PUBLISHED Auto-scoring model revision's grade-to-PD calibration, as the module serves it for
     * CPS's governed import ({@link SourceSystem#AUTOSCORING}). A CANDIDATE calibration, never live by
     * ingestion: it becomes a figure of record only as an inactive, unsigned RATING_PD_MAP draft that
     * a policy approver and a model-risk approver both sign.
     *
     * <p>{@code revisionHash} is the module's own content hash of the whole revision and
     * {@code calibrationHash} its sha256 over the canonical {@code [{grade, pd}]} list; CPS verifies
     * both by fetching the package twice and comparing, never by recomputing them in Java.
     * {@code superseded} is the module's own verdict (a higher published revision exists for the
     * model) and {@code latestCalibrationHash} the calibration hash of that latest revision, so a
     * refusal can say whether the PDs actually moved. {@code publishesPd} is false for a scale that
     * carries no PD (an SME scale); such a source is refused, never guessed. {@code minScore} on a
     * grade is display-only: CPS takes no score-to-grade cut-points from the module.</p>
     */
    public record PdCalibration(String modelCode, String revisionId, int revision, String revisionHash,
                                String calibrationHash, String status, boolean superseded,
                                String supersededBy, String latestCalibrationHash, boolean publishesPd,
                                List<Grade> grades, List<String> entityTypes, String createdBy,
                                String publishedBy, String publishedAt, Provenance provenance) {
        /** One grade of the source model's scale; {@code pd} is null when the source publishes none. */
        public record Grade(String grade, Double pd, Double minScore) {
        }
    }

    /**
     * One grade from the bank's own internal rating system ({@link SourceSystem#INTERNAL_RATING_SYSTEM},
     * roadmap D1). {@code systemGrade} is the system's OWN scale value, verbatim; {@code mappedGrade} is its
     * master-ladder equivalent per the governed {@code INTERNAL_RATING_SYSTEM.gradeEquivalence}, or
     * {@code null} (UNMAPPED) where none is authored — never a guessed neighbour. {@code pd} / {@code lgd} are
     * the system's own figures when it publishes them, else {@code null} (CPS then states where its figure
     * came from). {@code approvalStatus} / {@code approvedBy} are the SYSTEM's own approval of the grade
     * (APPROVED / PROVISIONAL), carried as the system states them.
     */
    public record ExternalGrade(String systemCode, String applicationReference, String counterpartyRef,
                                String requestId, String externalRef, String systemGrade, String mappedGrade,
                                Double pd, Double lgd, String rationale, String approvalStatus,
                                String approvedBy, Instant ratedAt, String modelVersion,
                                Provenance provenance) {
    }

    /**
     * One account's governed conduct metrics for one period from the core-banking system
     * ({@link SourceSystem#CORE_BANKING}, roadmap D2): limit utilisation, overdrawals, cheque / ECS returns,
     * LC / BG devolvement, SMA / NPA status, interest-servicing delays, credit summations. Every metric code is
     * one the governed {@code ACCOUNT_CONDUCT_METRIC} master defines (its unit and period basis come from
     * there, never from the feed); {@code currency} is the account's and applies to every AMOUNT metric.
     */
    public record AccountConduct(String counterpartyRef, String accountRef, String facilityRef, String currency,
                                 LocalDate periodStart, LocalDate periodEnd, String periodLabel,
                                 List<Metric> metrics, Provenance provenance) {
        /** {@code value} for a numeric unit, {@code code} for a CODE unit (e.g. an SMA classification). */
        public record Metric(String code, Double value, String codeValue, String unit) {
        }
    }

    /** Inbound CRM account/relationship profile (relationship-master back-fill for an obligor). */
    public record CrmProfile(String crmId, String accountName, String relationshipManager, String segment,
                             double relationshipValue, String primaryContactName, String primaryContactEmail,
                             List<String> productsHeld, String lifecycleStage, Provenance provenance) {
    }

    /**
     * Theme I: a channel's application intake ({@link SourceSystem#APPLICATION_INTAKE}, payload version
     * {@code helix.intake/1}). CLOSED: an unknown key anywhere is refused (400). Business fields only — no individual's
     * personal data (Theme P owns persons). {@link Customer}'s components carry {@code CreateCounterpartyRequest}'s own
     * names and the application's carry {@code CreateApplicationRequest}'s, so each FIELD_POLICY form
     * ({@code COUNTERPARTY_ONBOARDING}, {@code ORIGINATION_APPLICATION}) is enforced on them by component name.
     */
    public record ApplicationIntake(Customer customer, String facilityType, Double requestedAmount, String currency,
                                    Integer tenorMonths, String purpose, String collateralType, Double collateralValue,
                                    Boolean secured, String scheme, List<IntakeDocument> documents) {

        /** The payload version an intake envelope must carry. */
        public static final String PAYLOAD_VERSION = "helix.intake/1";

        /**
         * The business customer as the channel states it. {@code customerExternalRef} is the channel's own optional
         * customer reference; it is the only identifier the channel gives that Helix keys on.
         */
        public record Customer(String legalName, String legalForm, String registrationNo, String pan, String gstin,
                               String lei, String cin, String jurisdiction, String segment, String sector,
                               String country, String customerExternalRef) {
        }

        /** One document, its bytes base64-encoded within the channel policy's caps. */
        public record IntakeDocument(String fileName, String declaredType, String contentType, String contentBase64) {
        }
    }

    /**
     * Theme Q (Q4): the core banking system's asynchronous acknowledgement of one Helix delivery
     * ({@link SourceSystem#CORE_BANKING}, payload version {@code helix.cbs.ack/1}). {@code idempotencyKey} is the
     * delivered batch's key, echoed; {@code status} ACK or NACK. CLOSED: an unknown key is refused.
     */
    public record CbsAcknowledgement(String endpointCode, Long deliveryId, String idempotencyKey, String status,
                                     String cbsReference, Integer recordsAccepted, Integer recordsRejected,
                                     List<Map<String, Object>> errors) {

        /** The payload version an acknowledgement envelope must carry. */
        public static final String PAYLOAD_VERSION = "helix.cbs.ack/1";
    }
}
