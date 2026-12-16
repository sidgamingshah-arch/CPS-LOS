package com.helix.risk.entity;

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
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;
import java.util.Map;

/**
 * One captured version of a deal's multi-year projection — the append-only chain behind
 * projection VERSION CONTROL.
 *
 * <h2>Why a chain rather than a mutable row</h2>
 * <p>{@link Projection} is the analyst's live working set: its drivers move, and its grid
 * recomputes from whatever the template says today. That is right for a working set and wrong for
 * the record of what a credit decision was actually taken on. A version is therefore a SNAPSHOT —
 * the template key/version, the effective drivers and the computed grid as they stood — and a
 * re-run does not overwrite it: it creates the next version and points the predecessor at it
 * ({@link #supersededByVersionNo}).</p>
 *
 * <h2>The supersede lock</h2>
 * <p>Superseding a {@code CONFIRMED} predecessor is a governed act: it requires a written
 * {@link #supersedeReason} (409 without one) and a NAMED SECOND HUMAN — the actor superseding may
 * not be the actor who confirmed (403 {@code forbiddenAutonomy}) — and it stamps a HUMAN audit
 * event. Nothing else in the service may clear that lock: in particular a driver edit cannot,
 * because an endpoint with neither a reason requirement nor segregation of duties must not be able
 * to unlock an act that demands both. (A lock with a no-op key is not a lock: an empty
 * {@code {"drivers":{}}} POST used to reset the live projection to DRAFT and thereby free the
 * supersede, which is why the lock is now read off THIS row — the durable record — rather than off
 * the mutable working-set status.)</p>
 *
 * <p>Advisory throughout: a projection version holds no authoritative figure. The rating, capital
 * and pricing of record are untouched by anything on this table.</p>
 */
@Entity
@Table(name = "projection_versions", indexes = {
        @Index(name = "idx_projection_version_app", columnList = "applicationReference,versionNo"),
        @Index(name = "idx_projection_version_status", columnList = "applicationReference,status")
})
@Getter
@Setter
public class ProjectionVersion {

    /** Chain states. A version is CURRENT while it is not SUPERSEDED. */
    public static final String DRAFT = "DRAFT";
    public static final String CONFIRMED = "CONFIRMED";
    public static final String SUPERSEDED = "SUPERSEDED";

    /** Capture bases — what the snapshot is a projection OF. */
    public static final String BASIS_SOLO = "SOLO";
    public static final String BASIS_CONSOLIDATED = "CONSOLIDATED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    /** 1-based, monotonic per deal. */
    private int versionNo;

    @Column(nullable = false, length = 80)
    private String templateKey;

    private int templateVersion;

    private int horizonYears;

    @Column(nullable = false, length = 20)
    private String basis = BASIS_SOLO;

    private boolean advisory = true;

    /** The EFFECTIVE drivers (template defaults merged with the analyst's overrides) as captured. */
    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 4000)
    private Map<String, Object> drivers;

    /** The captured grid: {@code {"baseYear": {...}, "years": [{"year":1,"values":{...}}, …]}}. */
    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 16000)
    private Map<String, Object> snapshot;

    @Column(nullable = false, length = 20)
    private String status = DRAFT;

    /**
     * The version that replaced this one. NULL on the current version — it genuinely points at
     * nothing, which is not the same claim as pointing at version 0.
     */
    private Integer supersededByVersionNo;

    @Column(length = 500)
    private String supersedeReason;

    @Column(length = 80)
    private String supersededBy;

    private Instant supersededAt;

    @Column(length = 80)
    private String confirmedBy;

    private Instant confirmedAt;

    @Column(length = 80)
    private String createdBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
