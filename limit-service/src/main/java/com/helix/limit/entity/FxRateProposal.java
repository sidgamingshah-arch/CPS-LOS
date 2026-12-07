package com.helix.limit.entity;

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

import java.time.Instant;
import java.util.ArrayList;
import java.util.List;

/** A maker-checker FX move: PENDING until a second person APPROVES / REJECTS it, or the maker WITHDRAWS it. */
@Entity
@Table(name = "fx_rate_proposals", indexes = {
        @Index(name = "uk_fx_rate_proposals_ref", columnList = "proposalRef", unique = true),
        @Index(name = "idx_fx_rate_proposals_status", columnList = "status")
})
@Getter
@Setter
public class FxRateProposal {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** The public id ({@code FXP-xxxxxxxx}). */
    @Column(nullable = false, length = 40)
    private String proposalRef;

    @Column(nullable = false, length = 3)
    private String currency;

    @Column(nullable = false)
    private double proposedRate;

    private Double rateAtProposal;

    @Column(nullable = false)
    private long basedOnVersion;

    private Double movePct;

    @Column(nullable = false, length = 2000)
    private String reason;

    @Column(nullable = false, length = 120)
    private String proposedBy;

    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 1000)
    private List<String> proposedByRoles = new ArrayList<>();

    @Column(nullable = false)
    private Instant proposedAt;

    @Column(nullable = false, length = 20)
    private String status;

    @Column(length = 120)
    private String decidedBy;

    private Instant decidedAt;

    @Column(length = 2000)
    private String decisionNote;
}
