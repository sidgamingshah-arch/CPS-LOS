package com.helix.origination.entity;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;

/**
 * One COLLATERAL_REGISTRY charge search against ONE holding — an ADVISORY record of what the
 * registry said, never a change to the bank's security.
 *
 * <p><b>The credit-consequential field is {@link #priorChargeReported}</b>: whether the bank's
 * charge ranks behind somebody else's. The ingest writes that finding HERE and nothing on the
 * {@link Collateral}; a registry answer that silently re-ranked the bank's security would be an
 * unauthenticated third party moving a credit-consequential attribute. The named-human review gate
 * ({@code acknowledge} / {@code dismiss}) is the sole writer of
 * {@code Collateral.priorChargeStatus}, and it is SoD-guarded against the ingesting actor.
 *
 * <p>{@link #registrySearchStatus} is the REGISTRY's own answer for this asset. It is deliberately
 * NOT the same question as "was this deal searched": a deal's search COVERAGE is counted over its
 * holdings by {@code chargePosture}, never inferred from whether any search row came back. An empty
 * {@link #charges} list is a real, positive, clean answer — it must never be read as "not searched".
 *
 * <p>DETERMINISTIC: no model is called anywhere on this path; the ingest is stamped
 * {@code audit.engine} (SYSTEM) and the review gate {@code audit.human}.
 */
@Entity
@Table(name = "collateral_charge_searches", indexes = {
        @Index(name = "idx_charge_search_collateral", columnList = "collateralId"),
        @Index(name = "idx_charge_search_app", columnList = "applicationReference")
})
@Getter
@Setter
public class CollateralChargeSearch {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long collateralId;

    /** Deal the searched holding belongs to. NULL for an OBLIGOR-LEVEL holding, which has none. */
    @Column(length = 30)
    private String applicationReference;

    @Column(length = 40)
    private String counterpartyRef;

    // ---------------------------------------------------------------- what the registry answered

    @Column(length = 120)
    private String registryName;

    @Column(length = 20)
    private String registryJurisdiction;

    @Column(length = 40)
    private String assetClass;

    /** Registry-side asset identifier searched (title/survey number, vehicle registration, …). */
    @Column(length = 120)
    private String assetIdentifier;

    @Column(length = 200)
    private String ownerName;

    /**
     * The registry's own answer, verbatim: SEARCHED | NO_RECORD | ASSET_NOT_FOUND |
     * REGISTRY_UNAVAILABLE, the connector's NO_STATUS_REPORTED when the payload carried neither a
     * status nor a charge, or any other spelling the registry sent. Only SEARCHED and NO_RECORD are
     * completed searches — see {@code CollateralRegistryConnector.searchPerformed}.
     */
    @Column(nullable = false, length = 30)
    private String registrySearchStatus;

    private LocalDate searchedAsOf;

    @Column(nullable = false)
    private int chargesReported;

    /** Every charge the registry returned, verbatim (holder / type / amount / date / ranking). */
    @Convert(converter = JsonAttributeConverters.ObjectListConverter.class)
    @Column(length = 8000)
    private List<Map<String, Object>> charges;

    // ---------------------------------------------------------------- the finding

    /** THE credit-consequential determination: does the bank rank behind another charge holder? */
    @Column(nullable = false)
    private boolean priorChargeReported;

    /** Whether the registry shows a charge held by this bank at all. */
    @Column(nullable = false)
    private boolean bankChargeFound;

    /** Why {@link #priorChargeReported} is what it is — ranking ordinal, dates, or no bank charge. */
    @Column(length = 300)
    private String priorChargeBasis;

    @Column(length = 200)
    private String priorChargeHolder;

    private Double priorChargeAmount;

    private LocalDate priorChargeDate;

    private Integer priorChargeRanking;

    // ---------------------------------------------------------------- governance

    @Column(nullable = false)
    private boolean advisory = true;

    /**
     * PENDING (a prior charge is reported and awaits a named human) | ACKNOWLEDGED | DISMISSED |
     * NOT_REQUIRED (a clean search — there is no finding to gate).
     */
    @Column(nullable = false, length = 20)
    private String reviewStatus = "PENDING";

    @Column(length = 120)
    private String ingestedBy;

    @Column(length = 120)
    private String reviewedBy;

    private Instant reviewedAt;

    @Column(length = 500)
    private String reviewNote;

    /**
     * Set on an ACKNOWLEDGED row when a named human, ruling on a LATER finding for the same holding,
     * explicitly superseded this ruling ({@code supersedesSearchId} on the review request). NULL means
     * the ruling stands. The row's own {@link #reviewStatus} is never rewritten — the ruling a human
     * made stays on file; this records only that a later, stated ruling replaced it. Written by the
     * review gate only (V105.10).
     */
    private Long supersededBySearchId;

    // ---------------------------------------------------------------- delivery provenance

    @Column(nullable = false, length = 40)
    private String sourceSystem;

    @Column(length = 80)
    private String sourceVendor;

    @Column(length = 200)
    private String sourceReference;

    @Column(length = 20)
    private String sourcePayloadVersion;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
