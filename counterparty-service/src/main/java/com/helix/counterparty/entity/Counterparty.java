package com.helix.counterparty.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Lob;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * A verified, risk-rated counterparty identity (PRD §7 Counterparty object).
 * KYC state and CDD tier are first-class; group/UBO linkage lives in the UBO graph.
 */
@Entity
@Table(name = "counterparties", indexes = {
        @Index(name = "idx_cp_reference", columnList = "reference", unique = true)
})
@Getter
@Setter
public class Counterparty {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, unique = true, length = 30)
    private String reference;

    @Column(nullable = false)
    private String legalName;

    @Column(length = 60)
    private String legalForm;          // PRIVATE_LTD, PUBLIC_LTD, LLP, PARTNERSHIP, ...

    private String registrationNo;     // CIN / trade licence number

    // ---- statutory identifiers (optional; format-validated via the VALIDATION_PARAMETER
    // master when supplied — COUNTERPARTY_IDENTIFIERS domain). Feed dedup + hygiene RAG. ----
    @Column(length = 10)
    private String pan;                // India Permanent Account Number (AAAAA9999A)

    @Column(length = 15)
    private String gstin;              // India GST identification number (check-digited)

    @Column(length = 20)
    private String lei;                // ISO 17442 Legal Entity Identifier (mod-97)

    @Column(length = 21)
    private String cin;                // India Corporate Identification Number

    @Column(length = 20)
    private String jurisdiction;       // IN-RBI | AE-CBUAE — drives CDD rule pack

    @Column(length = 60)
    private String segment;            // Enums.Segment name

    private String sector;
    private String country;

    /**
     * Borrower-level Level-1 presentation currency — the currency the borrower's
     * financials are analysed/normalised into across periods. Defaults from the
     * country/jurisdiction when not supplied; surfaced to spreading so a
     * multi-currency borrower has one consistent analysis currency.
     */
    @Column(length = 5)
    private String presentationCurrency;

    @Column(length = 20)
    private String cddTier;            // SIMPLIFIED | STANDARD | ENHANCED

    @Column(length = 20)
    private String kycStatus;          // Enums.KycStatus name

    // ---- risk flags feeding CDD intensity & screening (PRD §1). The catalogue of flags is now
    // config-driven (RISK_FLAG master); the six historical flags keep typed columns for parity,
    // and any additional config-defined flag is stored in extraRiskFlags below. ----
    private boolean listedEntity;
    private boolean regulatedFi;
    private boolean pep;
    private boolean adverseMedia;
    private boolean highRiskJurisdiction;
    private boolean complexOwnership;

    /** Config-defined risk flags beyond the six typed booleans (RISK_FLAG key -> boolean). */
    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 2000)
    private Map<String, Object> extraRiskFlags = new LinkedHashMap<>();

    private LocalDate reKycDueDate;

    private String verifiedBy;
    private Instant verifiedAt;

    // ---- credit-initiation lifecycle (prospect -> obligor) ----
    @Column(length = 20)
    private String recordType = "OBLIGOR";   // PROSPECT | OBLIGOR (existing flow defaults to OBLIGOR)

    @Column(length = 20)
    private String lifecycleStatus = "ACTIVE"; // DRAFT | ACTIVE | DROPPED | DISCARDED | CLOSED

    @Column(length = 20)
    private String borrowerType;             // NTB | ETB | DUAL_OBLIGOR

    private String rmId;                      // default RM = creator; reassignable via workflow

    /** Org hierarchy I (U1, counterparty V109.390): the home branch, an ORG_UNIT code at level BRANCH (NULL = not
     *  stated). Left out of the JSON when NULL, so a counterparty with no home branch reads byte-identical to before. */
    @Column(name = "home_branch_code", length = 32)
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private String homeBranchCode;
    @Column(length = 60)
    private String createdBy;                 // maker (creator) — anchors maker≠checker on sign-off/approve
    private Long groupId;                     // tagged group, if any

    private String industry;
    private String subIndustry;
    private String businessSegment;
    private String subSegment;

    private String externalId;                // CRM / core-banking obligor id mapping
    private String droppedReason;
    private Instant lastActivityAt;

    // ---- relending to a closed obligor (R10-F) ----
    // Set ONLY by the governed reopen transition (CounterpartyLifecycleService.relend), which is
    // the sole path out of the CLOSED terminal. Mirrors the existing verifiedBy/verifiedAt pair:
    // the record itself says who brought the relationship back for new business, and why, without
    // joining the lifecycle history. All three are nullable — a relationship that was never
    // reopened has no truthful value to default to.
    @Column(length = 60)
    private String reopenedBy;
    private Instant reopenedAt;
    @Column(length = 1000)
    private String reopenReason;

    // ======================= Extended borrower profile (R4-D) =======================
    // The stored fields behind the seven config-governed profile tabs. Whether a tab is
    // MANDATORY (and which fields count toward completeness) is DATA in the BORROWER_PROFILE_POLICY
    // master (per jurisdiction+segment), never a code branch. Repeating child records persist as
    // JSON lists (typed DTO records mediate the API) — same idea as extraRiskFlags.

    // ---- Constitution & registration ----
    private LocalDate incorporationDate;
    private LocalDate commencementDate;
    private String registrationAuthority;         // ROC / registrar of companies
    private String placeOfIncorporation;
    @Column(length = 30)
    private String ownershipType;                 // PRIVATE | PUBLIC | PSU | GOVERNMENT | MNC | FAMILY_OWNED | JV
    @Column(length = 20)
    private String listingStatus;                 // LISTED | UNLISTED
    private String stockExchange;
    private String stockTicker;
    private Double marketCap;
    private Integer employeeCount;
    @Column(length = 15) private String tan;                 // India TAN
    @Column(length = 15) private String iec;                 // Import-Export Code
    @Column(length = 25) private String udyamRegistration;   // MSME / Udyam registration
    @Column(length = 15) private String dunsNumber;
    @Column(length = 25) private String epfNumber;
    @Column(length = 25) private String esicNumber;
    @Column(length = 15) private String swiftBic;            // financial institutions
    private String regulatoryLicenceNo;

    // ---- Addresses & contact ----
    private String phone;
    private String email;
    private String website;
    /** {addressType(REGISTERED|CORPORATE|COMMUNICATION|PLANT|BRANCH), line1, line2, city, state, country, postalCode, primary}. */
    @Lob
    @Convert(converter = JsonAttributeConverters.ObjectListConverter.class)
    private List<Map<String, Object>> addresses = new ArrayList<>();

    // ---- Business profile ----
    @Column(length = 20) private String industryCodeType;    // NIC_2008 | NAICS | SIC | ISIC
    private String industryCode;
    @Column(length = 1000) private String natureOfBusiness;
    @Column(length = 1000) private String productsServices;
    private Integer yearsInBusiness;
    private String installedCapacity;
    private Double capacityUtilisationPct;
    private Double exportPct;
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 2000) private List<String> keyCustomers = new ArrayList<>();
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 2000) private List<String> keySuppliers = new ArrayList<>();

    // ---- Management & governance ----
    /** {personType(DIRECTOR|PROMOTER|KMP), name, designation, din, sinceDate, experienceYears, background, netWorth, pep}. */
    @Lob
    @Convert(converter = JsonAttributeConverters.ObjectListConverter.class)
    private List<Map<String, Object>> keyPersons = new ArrayList<>();
    private String statutoryAuditorName;
    private String auditorFirm;
    private LocalDate auditorSince;
    private boolean lastAuditQualified;
    @Column(length = 1000) private String auditQualificationNote;

    // ---- Ownership & group ----
    /** {holderCategory(PROMOTER|PUBLIC|INSTITUTIONAL|FOREIGN|GOVERNMENT|OTHER), holderName, percentage, pledgedPercentage}. */
    @Lob
    @Convert(converter = JsonAttributeConverters.ObjectListConverter.class)
    private List<Map<String, Object>> shareholding = new ArrayList<>();
    /** {name, relationshipType(PARENT|SUBSIDIARY|ASSOCIATE|JV|RELATED_PARTY), stakePct, country, hasExposure, notes}. */
    @Lob
    @Convert(converter = JsonAttributeConverters.ObjectListConverter.class)
    private List<Map<String, Object>> associates = new ArrayList<>();

    // ---- Banking & credit relationships ----
    @Column(length = 20) private String bankingArrangement;  // SOLE | MULTIPLE | CONSORTIUM
    private String leadBank;
    private LocalDate dealingSince;
    @Column(length = 2000) private String accountConductSummary;
    /** {lenderName, facilityType, sanctionedLimit, outstanding, security, conduct, asOfDate}. */
    @Lob
    @Convert(converter = JsonAttributeConverters.ObjectListConverter.class)
    private List<Map<String, Object>> existingFacilities = new ArrayList<>();
    @Column(length = 30) private String bureauName;          // CIBIL_COMMERCIAL | CRIF | EXPERIAN
    private Integer bureauScore;
    private LocalDate bureauReportDate;
    /** {agency(CRISIL|ICRA|CARE|MOODYS|SP|FITCH), rating, outlook, ratedInstrument, ratingDate}. */
    @Lob
    @Convert(converter = JsonAttributeConverters.ObjectListConverter.class)
    private List<Map<String, Object>> externalRatings = new ArrayList<>();
    @Column(length = 10) private String defaulterStatus;     // NONE | SMA0 | SMA1 | SMA2 | NPA
    private boolean willfulDefaulter;
    private boolean crilcReported;
    @Column(length = 1000) private String pendingLitigation;
    private boolean statutoryDuesDefault;

    // ---- Compliance & regulatory ----
    @Column(length = 20) private String fatcaStatus;
    @Column(length = 20) private String crsStatus;
    @Column(length = 5) private String taxResidencyCountry;
    @Column(length = 10) private String msmeCategory;        // MICRO | SMALL | MEDIUM | NA
    private boolean prioritySector;
    private String prioritySectorCategory;
    private boolean relatedPartyLending;                     // RBI 20(1) directors' interest
    @Column(length = 10) private String customerRiskCategory; // LOW | MEDIUM | HIGH

    // ---- Theme I: the channel a prospect came through (null = not stated: every pre-Theme-I row, every person's create) ----
    @Column(name = "source_channel", length = 40) private String sourceChannel;
    /** The channel's own customer reference, when it gave one. Written only by the channel intake. */
    @Column(name = "source_external_ref", length = 120) private String sourceExternalRef;
    /** The named person who adopted a channel prospect as its maker (the obligor approval's SoD anchor). */
    @Column(name = "intake_adopted_by", length = 120) private String intakeAdoptedBy;
    @Column(name = "intake_adopted_at") private Instant intakeAdoptedAt;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
