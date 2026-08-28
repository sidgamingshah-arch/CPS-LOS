package com.helix.origination.entity;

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
import org.hibernate.annotations.CreationTimestamp;
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;
import java.util.Map;

/**
 * One advisory monitoring item raised over a held collateral — the pre/post-disbursement
 * collateral trigger register.
 *
 * <p><b>A trigger raises a visible item; it never moves a figure.</b> Every row here is
 * {@code advisory = true}. It does not touch the holding's market value, its haircut, its
 * perfection status or any capital input — the scan is a read of the register plus the configured
 * thresholds, and its only write is this row. A human acknowledges or closes an item; the
 * remediation itself (a fresh valuation, a renewed policy, a perfection step) happens on the
 * existing governed paths.
 *
 * <p>{@link #thresholdSource} and {@link #thresholdValue} record WHICH configured threshold
 * raised the item, so re-authoring the COLLATERAL_MASTER visibly moves the trigger instead of
 * silently changing behaviour behind a code constant.
 */
@Entity
@Table(name = "collateral_monitoring_items", indexes = {
        @Index(name = "idx_colmon_collateral", columnList = "collateralId"),
        @Index(name = "idx_colmon_status", columnList = "status"),
        @Index(name = "idx_colmon_cp", columnList = "counterpartyRef")
})
@Getter
@Setter
public class CollateralMonitoringItem {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long collateralId;

    @Column(length = 40)
    private String counterpartyRef;

    /** Deal the holding sits in (deal-scoped) or was allocated to; null for an unallocated asset. */
    @Column(length = 40)
    private String applicationReference;

    /**
     * VALUATION_STALE | INSURANCE_EXPIRY | PERFECTION_OVERDUE | LTV_DRIFT
     * | MARGIN_SHORTFALL | ALLOCATION_OVER_COVER
     */
    @Column(nullable = false, length = 40)
    private String triggerType;

    /** PRE_DISBURSEMENT | POST_DISBURSEMENT — derived from the deal state, not captured. */
    @Column(nullable = false, length = 24)
    private String phase;

    @Column(nullable = false, length = 12)
    private String severity;              // INFO | WARN | BREACH

    @Column(nullable = false, length = 16)
    private String status = "OPEN";       // OPEN | ACKNOWLEDGED | CLOSED

    /** Always true — this register is advisory by construction. */
    private boolean advisory = true;

    /** Where the threshold came from, e.g. {@code COLLATERAL_MASTER.valuationMaxAgeDays}. */
    @Column(length = 160)
    private String thresholdSource;

    private Double thresholdValue;

    private Double observedValue;

    @Column(nullable = false, length = 500)
    private String summary;

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 3000)
    private Map<String, Object> detail;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant raisedAt;

    /** Refreshed each time a scan still sees the condition — an open item is not duplicated. */
    private Instant lastSeenAt;

    private int occurrences = 1;

    @Column(length = 120)
    private String acknowledgedBy;

    private Instant acknowledgedAt;

    @Column(length = 120)
    private String closedBy;

    private Instant closedAt;

    @Column(length = 400)
    private String closeNote;

    @UpdateTimestamp
    private Instant updatedAt;
}
