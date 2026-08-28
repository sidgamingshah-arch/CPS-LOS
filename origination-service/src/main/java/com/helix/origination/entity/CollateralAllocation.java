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

/**
 * One slice of an OBLIGOR-LEVEL collateral allocated to a deal (and optionally to a specific
 * facility) — the link that lets a single asset stand behind several borrowers or several deals.
 *
 * <p><b>The guard is the feature.</b> The sum of the {@code ACTIVE} allocations on a holding may
 * never exceed that holding's {@link Collateral#effectiveValue()} (market value net of the
 * supervisory haircut). Enforced server-side on every create and re-allocation, so an asset
 * cannot be pledged twice over — see {@code CollateralJourneyService.allocate}.
 *
 * <p>An allocation is a COVER REGISTER entry, not a deal-structure row: it deliberately does not
 * write {@code Collateral.applicationId} and is not read by the deal envelope or the capital
 * projection, so allocating an asset can never move an authoritative cover / RWA figure. A
 * deal-scoped collateral (one that already carries an {@code applicationId}) is wholly assigned
 * to its deal and is not allocatable here.
 */
@Entity
@Table(name = "collateral_allocations", indexes = {
        @Index(name = "idx_colalloc_collateral", columnList = "collateralId"),
        @Index(name = "idx_colalloc_app", columnList = "applicationReference")
})
@Getter
@Setter
public class CollateralAllocation {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long collateralId;

    private Long applicationId;

    @Column(nullable = false, length = 40)
    private String applicationReference;

    /** Facility the slice is earmarked against; null means it pools across the deal. */
    private Long facilityId;

    @Column(length = 40)
    private String facilityReference;

    /** Borrower the slice is allocated to — the multi-borrower dimension. */
    @Column(length = 40)
    private String counterpartyRef;

    @Column(length = 255)
    private String counterpartyName;

    @Column(nullable = false)
    private double allocatedAmount;

    @Column(length = 10)
    private String currency;

    @Column(nullable = false, length = 20)
    private String status = "ACTIVE";     // ACTIVE | RELEASED

    @Column(length = 400)
    private String note;

    @Column(nullable = false, length = 120)
    private String allocatedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant allocatedAt;

    @Column(length = 120)
    private String lastChangedBy;

    @UpdateTimestamp
    private Instant updatedAt;

    @Column(length = 120)
    private String releasedBy;

    private Instant releasedAt;

    /** How many times the allocated amount was re-allocated; every change is separately audited. */
    private int revisions;
}
