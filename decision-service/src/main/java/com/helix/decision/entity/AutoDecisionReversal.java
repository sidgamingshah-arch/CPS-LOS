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
 * BDB H.4: a person's reversal of an AUTOMATED decline — an OVERRIDE (a person holding the authority the case routes
 * to, within the policy's override window) or an APPEAL (the RM of record, within the appeal window). It records the
 * request and the DoA evaluated at the time; the case is then routed to people through the ordinary route (and, for an
 * override on a single-signatory tier, decided through the ordinary decide), on a NEW credit-decision row that names
 * the automated one in {@code supersedesDecisionId}. The automated decision row is never edited.
 *
 * <p>Status: OPEN (recorded, not yet routed) → ROUTED (a human route exists: {@code routedDecisionId}) → DECIDED (an
 * override decided by its overrider); ROUTE_FAILED when the route was refused after the request was recorded (the
 * reason kept; a new request may then be made).</p>
 */
@Entity
@Table(name = "auto_decision_reversals", indexes = {
        @Index(name = "idx_auto_reversals_ref", columnList = "applicationReference"),
        @Index(name = "idx_auto_reversals_decision", columnList = "decisionId")})
@Getter
@Setter
public class AutoDecisionReversal {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    /** The AUTOMATED decline reversed. */
    @Column(nullable = false)
    private Long decisionId;

    /** OVERRIDE | APPEAL. */
    @Column(nullable = false, length = 20)
    private String kind;

    @Column(nullable = false, length = 30)
    private String status;

    @Column(nullable = false, length = 120)
    private String requestedBy;

    /** The override's outcome (APPROVE | CONDITIONAL_APPROVE); null on an appeal. */
    @Column(length = 40)
    private String requestedOutcome;

    @Column(nullable = false, length = 2000)
    private String reason;

    @Column(length = 60)
    private String reasonCode;

    /** The pinned policy pack of the automated decision, and the window it states. */
    @Column(length = 120)
    private String packCode;
    private Integer packVersion;
    private Integer windowDays;
    private Instant windowEndsAt;

    /** The DoA evaluated at the request (the tier the case routes to now). */
    @Column(length = 60)
    private String requiredAuthority;
    @Column(length = 1000)
    private String doaRule;
    private Boolean committeeMode;
    /** The overrider's qualifying role (an override); null on an appeal. */
    @Column(length = 60)
    private String qualifyingRole;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    private Map<String, Object> doaEvaluation;

    private Long routedDecisionId;

    @Column(length = 1000)
    private String failureReason;

    @CreationTimestamp
    private Instant createdAt;

    private Instant closedAt;
}
