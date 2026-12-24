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
 * A wholesale credit application — the spine of the origination lifecycle
 * (PRD §5). Status advances through the staged pipeline; the spread must be
 * analyst-confirmed before it may feed rating/capital/pricing (PRD §4 HITL gate).
 */
@Entity
@Table(name = "loan_applications", indexes = {
        @Index(name = "idx_app_reference", columnList = "reference", unique = true),
        @Index(name = "idx_app_counterparty", columnList = "counterpartyRef")
})
@Getter
@Setter
public class LoanApplication {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, unique = true, length = 30)
    private String reference;

    @Column(nullable = false)
    private Long counterpartyId;

    @Column(nullable = false, length = 30)
    private String counterpartyRef;

    @Column(nullable = false)
    private String counterpartyName;

    @Column(nullable = false, length = 20)
    private String jurisdiction;

    @Column(nullable = false, length = 40)
    private String segment;

    /** Borrower sector (from the counterparty), resolved at create — drives sector-specific
     *  financial / projection / scoring-model templates. Nullable: legacy rows / unavailable. */
    @Column(length = 60)
    private String sector;

    @Column(nullable = false, length = 40)
    private String facilityType;

    @Column(nullable = false)
    private double requestedAmount;

    @Column(nullable = false, length = 5)
    private String currency;

    @Column(nullable = false)
    private int tenorMonths;

    private String purpose;

    // ---- collateral / security (feeds CRM in capital + LTV in structuring) ----
    private String collateralType;     // CASH, PROPERTY, RECEIVABLES, ...
    private double collateralValue;
    private boolean secured;

    /** Theme K / H: the product scheme tag the deal was originated under (NULL when none). */
    @Column(name = "scheme", length = 80)
    private String scheme;

    /** Theme I: the CODE_VALUE/CHANNEL code the application came through (NULL = not stated). */
    @Column(name = "source_channel", length = 40)
    private String sourceChannel;

    /** Org hierarchy I (U1, origination V106.390): the deal's branch, an ORG_UNIT code at level BRANCH (NULL = not
     *  stated). Left out of the JSON when NULL, so a deal with no branch reads byte-identical to before. */
    @Column(name = "branch_code", length = 32)
    @com.fasterxml.jackson.annotation.JsonInclude(com.fasterxml.jackson.annotation.JsonInclude.Include.NON_NULL)
    private String branchCode;

    /** Theme I: the channel's own application reference — written only by the channel intake (NULL otherwise). */
    @Column(name = "source_external_ref", length = 120)
    private String sourceExternalRef;

    @Column(nullable = false, length = 30)
    private String status;             // Enums.ApplicationStatus name

    /**
     * Who wrote {@link #status}, and on what evidence (LIFECYCLE-PLAN §2.1, origination V106.5):
     * {@code ORIGINATION} (create / spread / a human WITHDRAWN), {@code LIFECYCLE} (derived from
     * decision-service's history by {@code StatusOfRecord}) or {@code ADMIN_PATCH} (the fenced test-stack
     * fixture). NULL on a legacy row: unknown, and stated as such.
     */
    @Column(name = "status_basis", length = 20)
    private String statusBasis;

    /** The credit decision of record a {@code LIFECYCLE} status was derived from; null otherwise. */
    @Column(name = "status_decision_id")
    private Long statusDecisionId;

    /** When the status last changed (null on a legacy row). */
    @Column(name = "status_changed_at")
    private Instant statusChangedAt;

    /** The named actor the status change is attributed to (routedBy / decidedBy / the withdrawer). */
    @Column(name = "status_attributed_to", length = 80)
    private String statusAttributedTo;

    /** True once the analyst confirms the spread; reset by any material override. */
    private boolean spreadConfirmed;

    /** Set when this application was materialised by converting an approved In-Principle
     *  note (IPN-…). Nullable — most applications are raised directly. */
    @Column(length = 20)
    private String ipNoteRef;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
