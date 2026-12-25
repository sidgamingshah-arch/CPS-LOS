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

import java.math.BigDecimal;
import java.time.Instant;

/**
 * U4 lane c: a governed guarantee scheme's cover on one facility, recorded BESIDE collateral (never a
 * {@code collaterals} row, so capital haircuts, the exposure norms, LTV, the CBS feed and the CAD security key never
 * see it). Proposed by one person from a served document of the application and confirmed by a different one. The
 * cover of record is the facility's latest CONFIRMED row; confirming a newer proposal marks the earlier confirmed row
 * SUPERSEDED (a confirmed row is never edited). A cover moves LGD only on a fresh rating under an LGD_MAP in force
 * that declares {@code guarantee_cover}; nothing here writes a figure, a status or a structure row. A guarantor is an
 * institution's name: no personal data.
 */
@Entity
@Table(name = "facility_guarantee_covers", indexes = {
        @Index(name = "idx_facility_guarantee_covers_facility", columnList = "applicationReference, facilityRef")})
@Getter
@Setter
public class FacilityGuaranteeCover {

    public static final String PROPOSED = "PROPOSED";
    public static final String CONFIRMED = "CONFIRMED";
    public static final String SUPERSEDED = "SUPERSEDED";
    public static final String WITHDRAWN = "WITHDRAWN";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false)
    private Long facilityId;

    @Column(nullable = false, length = 60)
    private String facilityRef;

    @Column(nullable = false, length = 40)
    private String schemeCode;

    @Column(nullable = false)
    private Integer schemeVersion;

    @Column(length = 40)
    private String schemeJurisdiction;

    @Column(nullable = false, precision = 10, scale = 4)
    private BigDecimal coverPct;

    @Column(precision = 22, scale = 4)
    private BigDecimal capAmount;

    @Column(length = 3)
    private String capCurrency;

    @Column(nullable = false, precision = 22, scale = 4)
    private BigDecimal facilityAmount;

    @Column(nullable = false, length = 3)
    private String facilityCurrency;

    @Column(nullable = false, precision = 22, scale = 4)
    private BigDecimal coverAmount;

    @Column(nullable = false, length = 3)
    private String currency;

    @Column(length = 4000)
    private String eligibilityBasis;

    @Column(nullable = false)
    private Long sourceDocumentId;

    @Column(length = 64)
    private String sourceSha256;

    @Column(nullable = false, length = 20)
    private String status;

    @Column(nullable = false, length = 120)
    private String proposedBy;

    @Column(nullable = false)
    private Instant proposedAt;

    @Column(length = 120)
    private String confirmedBy;

    private Instant confirmedAt;

    @Column(length = 120)
    private String withdrawnBy;

    private Instant withdrawnAt;

    @Column(length = 1000)
    private String withdrawReason;

    private Long supersededBy;

    @Column(length = 1000)
    private String note;
}
