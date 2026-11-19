package com.helix.origination.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;
import java.time.LocalDate;

/**
 * Collateral / security as a first-class entity (PRD §7 Collateral). Multiple
 * items per application, each independently valued and perfected. The supervisory
 * haircut and perfection status feed CRM in the capital projection (PRD §6).
 *
 * <p><b>Two shapes of holding.</b> A DEAL-SCOPED collateral carries an
 * {@link #applicationId} and belongs wholly to that deal — the historical shape, and the only
 * one the deal envelope / capital projection ever reads. An OBLIGOR-LEVEL holding carries a
 * {@link #counterpartyRef} and NO application: the asset exists before, and independently of,
 * any single deal, and is attached to deals through the separate
 * {@link CollateralAllocation} register (which caps the sum of the allocations at the asset's
 * {@link #effectiveValue()}). Nothing about the deal-scoped path changed when
 * {@code applicationId} became nullable: the deal reads are still
 * {@code findByApplicationId}, so an obligor-level holding is invisible to them until a human
 * allocates it, and the authoritative cover/capital figures are untouched.
 */
@Entity
@Table(name = "collaterals", indexes = {
        @Index(name = "idx_collateral_app", columnList = "applicationId"),
        @Index(name = "idx_collateral_facility", columnList = "facilityId"),
        @Index(name = "idx_collateral_cp", columnList = "counterpartyRef")
})
@Getter
@Setter
public class Collateral {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /**
     * Owning application for a DEAL-SCOPED collateral. NULL for an obligor-level holding — an
     * asset held against the obligor rather than one deal (V2 migration relaxed the V1 NOT NULL
     * by rebuilding the table, which SQLite requires). Every consumer that reads collateral for
     * a deal filters on this column, so a null here means "not part of any deal's structure"
     * rather than "unknown deal".
     */
    private Long applicationId;

    /** Facility-specific collateral if set; otherwise pools to the application. */
    private Long facilityId;

    /**
     * Obligor this asset belongs to. Mandatory for an obligor-level holding (it is the only
     * anchor such a holding has); optional, and normally null, on a deal-scoped row whose obligor
     * is already implied by the application.
     */
    @Column(length = 40)
    private String counterpartyRef;

    @Column(length = 255)
    private String counterpartyName;

    /**
     * Regime the holding is governed by. A deal-scoped collateral inherits its application's
     * jurisdiction; an obligor-level holding carries its own, because there is no deal to read it
     * from and every threshold resolution (LTV, monitoring ages) is jurisdiction-scoped.
     */
    @Column(length = 20)
    private String jurisdiction;

    /** Currency the market value is expressed in; informational (no FX conversion happens here). */
    @Column(length = 5)
    private String currency;

    @Column(nullable = false, length = 40)
    private String collateralType;     // CASH, PROPERTY, RECEIVABLES, EQUITY_LISTED, GOVT_SECURITIES, …

    @Column(nullable = false)
    private String description;

    @Column(nullable = false)
    private double marketValue;

    private LocalDate valuationDate;

    private String valuationSource;

    /**
     * Optional market-instrument identifier (ISIN / ticker / commodity code) that binds this
     * holding to an inbound MARKET_DATA observation. NULLABLE by design: a nullable String can
     * be added by {@code ddl-auto=update} to an already-populated SQLite table, where a NOT NULL
     * column with no default would be refused. Unbound collateral is simply never matched by a
     * feed (the ingestion surfaces that as a warning rather than dropping the observation).
     */
    @Column(length = 60)
    private String instrumentRef;

    /**
     * Units held of {@link #instrumentRef}, when the feed quotes a PER-UNIT price. Nullable —
     * with no quantity on file the observation is taken as the TOTAL market value of the holding.
     */
    private Double instrumentQuantity;

    /** Supervisory haircut as a fraction (0..1); used by the capital projection. */
    @Column(nullable = false)
    private double haircut;

    /** Owner of the collateral (borrower / promoter / third party). */
    private String owner;

    private String location;

    /** PRD §9: charge registered / mortgage perfected, etc. Drives CRM eligibility. */
    @Column(nullable = false, length = 30)
    private String perfectionStatus;   // NOT_PERFECTED, IN_PROGRESS, PERFECTED

    private LocalDate perfectionDate;

    // ---------------------------------------------------------------- insurance cover
    // Captured through the collateral-journey insurance endpoint (a named-human act) and read by
    // the monitoring scan's INSURANCE_EXPIRY check. All nullable: an asset need not be insured.

    @Column(length = 80)
    private String insurancePolicyRef;

    @Column(length = 160)
    private String insurerName;

    private LocalDate insuranceExpiry;

    // ---------------------------------------------------------------- charge registry
    // Everything in this block is written by a NAMED HUMAN, never by the COLLATERAL_REGISTRY feed.
    // The registry's answer lands on its own advisory CollateralChargeSearch row; a registry-
    // reported prior charge must not silently re-rank the bank's security, so the re-ranking is
    // recorded here only when a human has ruled on the finding.

    /**
     * Registry-side identifier for this asset (title/survey number, vehicle registration, charge
     * folio). Bound by a named human — the registry cannot be searched for an asset the bank has
     * not identified, and guessing an identifier would produce a search of the wrong asset. NULL
     * means this holding has never been bound, so it is reported UNSEARCHED (and named) by
     * {@code chargePosture} rather than quietly excluded from the coverage count.
     */
    @Column(length = 120)
    private String registryAssetId;

    /**
     * The bank's ruling on a registry-reported prior charge: {@code CONFIRMED} (the bank does rank
     * behind someone) or {@code DISMISSED}. NULL means NO HUMAN HAS RULED — including after a
     * registry search has reported one, which is the whole point: the feed surfaces, the human
     * gates. It is never set by an ingest.
     *
     * <p>A SINGLE slot over many findings, so it is not the record of every ruling — each search
     * row's own {@code reviewStatus} is, and the posture counts from those. A CONFIRMED value here is
     * replaced only by a ruling that explicitly supersedes it; a later dismissal of another finding
     * leaves it standing (see {@code CollateralRegistryService#reviewFinding}).
     */
    @Column(length = 20)
    private String priorChargeStatus;

    /** The bank's own charge ranking as the ruling human recorded it (1 = first charge). */
    private Integer chargeRanking;

    /** The {@code CollateralChargeSearch} the ruling was made against — the evidence trail. */
    private Long priorChargeSearchId;

    @Column(length = 120)
    private String priorChargeConfirmedBy;

    private Instant priorChargeConfirmedAt;

    // ---------------------------------------------------------------- climate risk (advisory)
    // Physical / transition risk bands for the asset. NON-AUTHORITATIVE until a second named
    // human confirms them ({@link #climateConfirmedBy} set) — the band values themselves come
    // from the governed CODE_VALUE band sets, not from a code constant, and the source of the
    // assessment is recorded so a reported band always traces back to who said it and when.
    // Nothing here feeds a figure: no haircut, no market value, no capital input.

    @Column(length = 40)
    private String climatePhysicalBand;

    @Column(length = 40)
    private String climateTransitionBand;

    /** Dominant hazard behind the physical band (FLOOD / CYCLONE / HEAT_STRESS / …), free text. */
    @Column(length = 120)
    private String climateHazard;

    /** Provenance of the assessment — vendor report id, model name, or the surveyor who assessed. */
    @Column(length = 200)
    private String climateSource;

    /**
     * Which governed band set(s) actually VALIDATED this capture ({@code CODE_VALUE} domain names,
     * comma-joined when both did), or {@code UNCONFIGURED} when neither band was validated because
     * no band set is authored — so a reader can always tell a governed band from an unvalidated
     * free-text one, including when only one of the two sets exists.
     */
    @Column(length = 160)
    private String climateBandDomain;

    private LocalDate climateAsOf;

    @Column(length = 120)
    private String climateCapturedBy;

    private Instant climateCapturedAt;

    /** Set only by the human confirm gate; while null the climate attributes stay advisory. */
    @Column(length = 120)
    private String climateConfirmedBy;

    private Instant climateConfirmedAt;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;

    /** Effective coverage after the haircut. */
    public double effectiveValue() {
        return marketValue * (1 - haircut);
    }

    /** True when this asset is held against the obligor rather than inside one deal's structure. */
    public boolean obligorLevel() {
        return applicationId == null;
    }

    /**
     * True when climate attributes exist but no human has confirmed them yet. Keyed on EITHER band
     * being present, because a transition-band-only assessment is a valid capture — testing only
     * the physical band reported such a holding as confirmed while nobody had confirmed anything.
     */
    public boolean climateAdvisory() {
        return (climatePhysicalBand != null || climateTransitionBand != null)
                && climateConfirmedBy == null;
    }
}
