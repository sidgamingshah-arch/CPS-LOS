package com.helix.decision.entity;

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
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;
import java.util.Map;

/**
 * A post-sanction facility amendment — increase / decrease / tenor extension —
 * routed through the same DoA matrix that sanctioned the deal. The required
 * authority is computed from the POST-amendment total application exposure and
 * the current rating grade; the approver must hold a role of at least that
 * authority rank (RBAC) and differ from the proposer (SoD).
 *
 * <p>Lifecycle: PROPOSED → APPROVED (applied to origination + limit tree) or
 * REJECTED. One open amendment per facility at a time.</p>
 */
@Entity
@Table(name = "facility_amendments", indexes = {
        @Index(name = "idx_amend_app_facility", columnList = "applicationReference,facilityRef"),
        @Index(name = "idx_amend_status", columnList = "status")
})
@Getter
@Setter
public class FacilityAmendment {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false, length = 60)
    private String facilityRef;

    /** INCREASE · DECREASE · TENOR_EXTENSION · MIXED · (Theme Q) DEFERRAL · POSTPONEMENT · SETTLEMENT */
    @Column(nullable = false, length = 20)
    private String amendmentType;

    @Column(nullable = false, precision = 22, scale = 2) private java.math.BigDecimal currentAmount = com.helix.common.money.Money.ZERO;
    @Column(precision = 22, scale = 2) private java.math.BigDecimal proposedAmount;
    @Column(nullable = false) private int currentTenorMonths;
    private Integer proposedTenorMonths;

    /** Post-amendment total application exposure the DoA routing was computed on. */
    @Column(nullable = false, precision = 22, scale = 2) private java.math.BigDecimal routedExposure = com.helix.common.money.Money.ZERO;

    @Column(nullable = false, length = 8)
    private String currency;

    /**
     * THE FX SNAPSHOT THE ROUTING WAS CONVERTED AT (decision V99.7.40) — the same pin a credit decision records
     * as {@code routingBasis.fxSnapshot} ({@code RoutingFxPin}): limit-service's {@code snapshotVersion}, its
     * base, and per conversion leg the rate, provenance method / version, who wrote it and who approved it.
     * NULL when the post-amendment deal total needed no conversion (every facility already in the DoA
     * matrix's currency), and on every amendment proposed before this column existed — never backfilled,
     * because a back-derived snapshot would be invented evidence. NULL-preserving converter on purpose (see
     * {@link CreditDecision#getRoutingBasis()}).
     */
    @Lob
    @Convert(converter = CreditDecision.NullableJsonMapConverter.class)
    @Column(name = "fx_snapshot", length = 8000)
    private Map<String, Object> fxSnapshot;

    /**
     * THE EXPOSURE NORMS THE AMENDMENT WAS ROUTED ON (B4, decision V99.7.70) — the amendment twin of a credit
     * decision's {@code routingBasis.exposureNorms}: limit-service's evaluation of the POST-amendment facilities
     * (verbatim) and the escalation a breach caused. NULL when the amendment does not increase the exposure (a
     * decrease or a tenor change is not evaluated) and on every amendment proposed before this column existed —
     * never backfilled. NULL-preserving converter on purpose (see {@link CreditDecision#getRoutingBasis()}).
     */
    @Lob
    @Convert(converter = CreditDecision.NullableJsonMapConverter.class)
    @Column(name = "exposure_norms", length = 16000)
    private Map<String, Object> exposureNorms;

    @Column(length = 400)
    private String reason;

    /** Theme K: the governed AMENDMENT_REASON code the proposer named (NULL when none). */
    @Column(name = "reason_code", length = 60)
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private String reasonCode;

    /** DoA authority required to approve (RM_HEAD / CREDIT_OFFICER / CREDIT_COMMITTEE / BOARD_COMMITTEE). */
    @Column(nullable = false, length = 30)
    private String requiredAuthority;

    @Column(length = 200)
    private String ruleApplied;

    /** PROPOSED · APPROVED · REJECTED */
    @Column(nullable = false, length = 20)
    private String status = "PROPOSED";

    @Column(nullable = false, length = 80)
    private String proposedBy;

    @CreationTimestamp
    private Instant proposedAt;

    @Column(length = 80) private String decidedBy;
    private Instant decidedAt;
    @Column(length = 400) private String decisionComment;

    /**
     * Theme Q (decision V99.8.273): a servicing amendment's terms (DEFERRAL / POSTPONEMENT / SETTLEMENT) as proposed;
     * NULL on every other amendment, and absent from its JSON, so their output is unchanged.
     */
    @Lob
    @Convert(converter = CreditDecision.NullableJsonMapConverter.class)
    @Column(name = "servicing_terms", length = 8000)
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private Map<String, Object> servicingTerms;

    /** Theme Q: the settlement quote a SETTLEMENT amendment concedes on (NULL otherwise). */
    @Column(name = "settlement_quote_id")
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private Long settlementQuoteId;

    /** Theme Q: the DRAFT schedule version a DEFERRAL / POSTPONEMENT amendment would activate (NULL otherwise). */
    @Column(name = "schedule_version_id")
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private Long scheduleVersionId;

    /** Stamped once origination + limit-service have both applied the change. */
    private Instant appliedAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
