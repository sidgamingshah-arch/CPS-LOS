package com.helix.config.entity;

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
import java.time.LocalDate;
import java.util.Map;

/**
 * A versioned, effective-dated rule pack (PRD §10). Changes require dual sign-off
 * (policy + model risk) before they may be activated.
 */
@Entity
@Table(name = "rule_packs", indexes = {
        @Index(name = "idx_rulepack_lookup", columnList = "jurisdiction,type,active"),
        @Index(name = "idx_rulepack_code_version", columnList = "code,version")
})
@Getter
@Setter
public class RulePack {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 100)
    private String code;            // e.g. rbi_sa_directions_2026

    @Column(nullable = false, length = 40)
    private String type;            // CAPITAL_SA, ECRA_MAPPING, PROVISIONING, DOA_MATRIX, ...

    @Column(nullable = false, length = 20)
    private String jurisdiction;    // IN-RBI, AE-CBUAE, GLOBAL

    @Column(nullable = false)
    private int version;

    @Column(nullable = false)
    private LocalDate effectiveFrom;

    @Column(nullable = false)
    private boolean active;

    /** Structured rule content, consumed by downstream engines. */
    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(nullable = false, length = 16000)
    private Map<String, Object> payload;

    // ---- dual sign-off governance (PRD §10/§11) ----
    private String policySignedOffBy;
    private Instant policySignedOffAt;
    private String modelRiskSignedOffBy;
    private Instant modelRiskSignedOffAt;

    /** Maker who authored this draft version (maker-checker, layered on the dual sign-off).
     *  Nullable: legacy rows are null; seeded packs are 'seed'. A null author never equals a
     *  real sign-off actor, so the author != signer guard is a no-op for them. */
    @Column(length = 120)
    private String createdBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    // ---- stale guard + impact-preview evidence (config V2, REVIEW-ASSESSMENT (f)/(i)#13) ----

    /**
     * The line's head when this version was drafted: the highest ACTIVE version of the same
     * (jurisdiction, type). {@code 0} = the line had no active pack. {@code null} = drafted before
     * config V2 (not recorded), so the activating sign-off falls back to version order and
     * activation time. The ACTIVATING sign-off is refused 409 when the head has moved since — the
     * guard against last-signer-wins silently reverting a newer version.
     */
    @Column(name = "based_on_version")
    private Integer basedOnVersion;

    /** Who recorded viewing risk-service's Calibration Impact Preview for this version (null = nobody). */
    @Column(name = "preview_ack_by", length = 120)
    private String previewAckBy;

    /** When that acknowledgement was recorded. */
    @Column(name = "preview_ack_at")
    private Instant previewAckAt;

    /** sha256 (hex) of the preview body the acknowledger saw. */
    @Column(name = "preview_sha256", length = 64)
    private String previewSha256;

    /** A pack is governance-approved only when both control functions have signed. */
    public boolean isFullySignedOff() {
        return policySignedOffBy != null && modelRiskSignedOffBy != null;
    }

    /**
     * True when this version came through the Auto-scoring calibration import (its payload carries
     * a {@code calibration} object whose source is AUTOSCORING). Hand-authored packs carry none —
     * the create path refuses a hand-made {@code calibration} key, so it cannot be forged.
     */
    public boolean isImported() {
        return payload != null && payload.get("calibration") instanceof Map<?, ?> c
                && "AUTOSCORING".equals(String.valueOf(c.get("source")));
    }
}
