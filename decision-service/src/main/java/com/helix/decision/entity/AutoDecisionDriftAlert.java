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
 * BDB H.5 — one drift alert: an automated lane's metric outside its pack's {@code driftThresholds} over a window.
 * Append-only and idempotent on {@code dedupeKey} ({@code drift:<pack>:<scheme>:<metric>:<windowEnd>}): a window is
 * alerted once however often the sweep runs. The alert is a notice and an audit event; it changes nothing.
 */
@Entity
@Table(name = "auto_decision_drift_alerts", indexes = {
        @Index(name = "idx_auto_drift_pack", columnList = "packCode")})
@Getter
@Setter
public class AutoDecisionDriftAlert {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 300)
    private String dedupeKey;

    @Column(nullable = false, length = 120)
    private String packCode;

    @Column(nullable = false)
    private Integer packVersion;

    @Column(length = 80)
    private String schemeCode;

    @Column(nullable = false, length = 60)
    private String metric;

    private Double observed;

    private Double threshold;

    @Column(length = 30)
    private String windowStart;

    @Column(length = 30)
    private String windowEnd;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    private Map<String, Object> detail;

    @Column(length = 120)
    private String raisedBy;

    @CreationTimestamp
    private Instant createdAt;
}
