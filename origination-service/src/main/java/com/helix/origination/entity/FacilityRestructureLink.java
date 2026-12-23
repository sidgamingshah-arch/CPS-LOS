package com.helix.origination.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * Theme Q A5 (origination V106.270): a facility of a restructuring deal names the facility of record it takes out. The
 * facility taken out closes only as RESTRUCTURED, and only once the restructuring deal is decided; its balance is repaid
 * by an ordinary repayment (nothing is transferred). ACTIVE → WITHDRAWN; at most one ACTIVE link per facility taken out
 * ({@code ux_restructure_link_active}, both lines).
 */
@Entity
@Table(name = "facility_restructure_links")
@Getter
@Setter
public class FacilityRestructureLink {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** The restructuring deal and its facility. */
    @Column(nullable = false, length = 60) private String applicationReference;
    @Column(nullable = false, length = 60) private String facilityRef;
    /** The facility of record it takes out. */
    @Column(nullable = false, length = 60) private String closesApplicationReference;
    @Column(nullable = false, length = 60) private String closesFacilityRef;
    @Column(length = 60) private String counterpartyRef;
    /** ACTIVE · WITHDRAWN */
    @Column(nullable = false, length = 20) private String status;
    @Column(nullable = false, length = 400) private String reason;
    @Column(nullable = false, length = 120) private String createdBy;
    @Column(nullable = false) private Instant createdAt;
    @Column(length = 120) private String withdrawnBy;
    private Instant withdrawnAt;
    @Column(length = 400) private String withdrawReason;
}
