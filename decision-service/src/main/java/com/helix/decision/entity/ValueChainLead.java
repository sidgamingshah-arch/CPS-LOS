package com.helix.decision.entity;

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

/**
 * A supplier / customer lead drawn from a counterparty's value-chain data (F4): a name the borrower profile or a
 * supply-chain programme states, proposed by the counterparty's RM, approved or rejected by a DIFFERENT person holding
 * {@code value-chain-lead-approve}. Proposed only when the governed {@code OPPORTUNITY_SCORING} policy allows leads at
 * all. {@code contacted} is always false: the platform never contacts anyone; an approved lead is a named RM's
 * permission to approach.
 */
@Entity
@Table(name = "value_chain_leads", indexes = {
        @Index(name = "idx_vcl_source", columnList = "sourceCounterpartyRef")
})
@Getter
@Setter
public class ValueChainLead {

    public static final String PROPOSED = "PROPOSED";
    public static final String APPROVED = "APPROVED";
    public static final String REJECTED = "REJECTED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String sourceCounterpartyRef;
    @Column(length = 300)
    private String sourceCounterpartyName;

    @Column(nullable = false, length = 300)
    private String leadName;

    /** CUSTOMER | SUPPLIER */
    @Column(nullable = false, length = 20)
    private String relation;

    /** Where the name is stated (the profile list or the programme), quoted. */
    @Column(nullable = false, length = 1000)
    private String evidence;

    @Column(nullable = false, length = 20)
    private String status = PROPOSED;

    @Column(nullable = false, length = 120)
    private String proposedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant proposedAt;

    @Column(length = 1000)
    private String proposalNote;

    @Column(length = 120)
    private String decidedBy;
    private Instant decidedAt;
    @Column(length = 1000)
    private String decisionNote;

    @Column(length = 80)
    private String policySource;

    private boolean contacted = false;
}
