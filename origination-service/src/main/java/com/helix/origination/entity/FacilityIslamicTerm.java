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
 * Theme T6: an Islamic facility's contract term as entered from a served document and confirmed by a second person
 * (today one term: a Musharaka's {@code PROFIT_SHARING_RATIO}, the bank's and the customer's share of the profit). An
 * ENTERED row counts for nothing; the term of record is the latest CONFIRMED row. A CONFIRMED row is never edited: a
 * change is a new row, and the row it replaces becomes SUPERSEDED with {@code supersededBy}. Losses are never a term
 * (they follow the capital contributions). No figure of record moves here: pricing quotes the confirmed ratio beside
 * the price.
 */
@Entity
@Table(name = "facility_islamic_terms", indexes = {
        @Index(name = "idx_facility_islamic_terms_facility", columnList = "applicationReference, facilityRef")})
@Getter
@Setter
public class FacilityIslamicTerm {

    public static final String ENTERED = "ENTERED";
    public static final String CONFIRMED = "CONFIRMED";
    public static final String SUPERSEDED = "SUPERSEDED";
    public static final String PROFIT_SHARING_RATIO = "PROFIT_SHARING_RATIO";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false)
    private Long facilityId;

    @Column(nullable = false, length = 60)
    private String facilityRef;

    @Column(nullable = false, length = 20)
    private String contract;

    @Column(nullable = false, length = 40)
    private String termKey;

    @Column(nullable = false, precision = 10, scale = 4)
    private BigDecimal bankShare;

    @Column(nullable = false, precision = 10, scale = 4)
    private BigDecimal customerShare;

    @Column(nullable = false)
    private Long sourceDocumentId;

    @Column(length = 64)
    private String sourceSha256;

    @Column(nullable = false, length = 20)
    private String status;

    @Column(nullable = false, length = 120)
    private String enteredBy;

    @Column(nullable = false)
    private Instant enteredAt;

    @Column(length = 120)
    private String confirmedBy;

    private Instant confirmedAt;

    private Long supersededBy;

    @Column(length = 1000)
    private String note;
}
