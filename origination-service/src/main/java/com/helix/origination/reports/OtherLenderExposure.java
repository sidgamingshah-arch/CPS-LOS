package com.helix.origination.reports;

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

import java.time.Instant;
import java.time.LocalDate;

/**
 * The deal's multiple-banking record (E2): another lender's sanctioned facility to the borrower. A row exists ONLY
 * because a named person confirmed a sanction-letter finding into it (never the person who ran the analysis); it
 * quotes the page and line it came from. Nothing writes it automatically.
 */
@Entity
@Table(name = "other_lender_exposures", indexes = @Index(name = "idx_ole_application", columnList = "applicationRef"))
@Getter
@Setter
public class OtherLenderExposure {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationRef;

    @Column(length = 60)
    private String counterpartyRef;

    @Column(length = 200)
    private String lender;

    @Column(length = 200)
    private String facilityType;

    private Double sanctionedAmount;

    @Column(length = 3)
    private String currency;

    private LocalDate sanctionDate;

    @Column(length = 500)
    private String security;

    private Long sourceReportId;

    private Long sourceFindingId;

    private Integer page;

    @Column(length = 1000)
    private String quote;

    @Column(nullable = false, length = 120)
    private String confirmedBy;

    private Instant confirmedAt;

    @Column(length = 500)
    private String note;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
