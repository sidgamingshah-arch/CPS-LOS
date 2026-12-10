package com.helix.decision.entity;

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

import java.time.Instant;
import java.util.Map;

/**
 * What a named RM did with a book opportunity (F4): TAKEN or DISMISSED, always with a reason, and the score as the
 * server computed it at that moment ({@code scoreSnapshot}: every factor, weight and fact, and the policy version that
 * weighed them). {@code status} TAKEN | DISMISSED | CONVERTED — CONVERTED only when a named person links an
 * application that origination holds for the same counterparty, created after the action. The platform never contacts
 * anyone; this row is the RM's own record.
 */
@Entity
@Table(name = "opportunity_actions", indexes = {
        @Index(name = "idx_opp_action_cp", columnList = "counterpartyRef"),
        @Index(name = "idx_opp_action_rm", columnList = "rmId")
})
@Getter
@Setter
public class OpportunityAction {

    public static final String TAKEN = "TAKEN";
    public static final String DISMISSED = "DISMISSED";
    public static final String CONVERTED = "CONVERTED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String counterpartyRef;
    @Column(length = 300)
    private String counterpartyName;
    @Column(length = 120)
    private String rmId;

    @Column(nullable = false, length = 40)
    private String opportunityType;

    @Column(nullable = false, length = 20)
    private String action;

    @Column(nullable = false, length = 1000)
    private String reason;

    @Column(nullable = false, length = 120)
    private String actedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant actedAt;

    private Double score;
    @Column(length = 20)
    private String band;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 40000)
    private Map<String, Object> scoreSnapshot;

    @Column(length = 80)
    private String policySource;

    @Column(nullable = false, length = 20)
    private String status;

    @Column(length = 40)
    private String conversionRef;
    @Column(length = 120)
    private String convertedBy;
    private Instant convertedAt;
    @Column(length = 1000)
    private String conversionNote;
}
