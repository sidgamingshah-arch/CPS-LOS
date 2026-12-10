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

import java.time.Instant;
import java.time.LocalDate;

/**
 * One revaluation of a collateral — captures the previous and new market value,
 * the LTV that results, and whether the LTV breaches the configured threshold.
 * Advisory; the human still confirms whether to overwrite the live collateral
 * value. Alerts are stamped through
 * {@code audit.advisory(llmDrafted, "collateral-monitor", ...)}, so the trail records the source of
 * the LTV change AND whether a model actually drafted the alert narrative on that run: AI only when
 * one did, otherwise SYSTEM/engine with {@code modelCall: false}. A feed-driven revaluation is
 * {@code audit.engine} outright — its figure comes from the source system, not from a model.
 */
@Entity
@Table(name = "collateral_revaluations", indexes = {
        @Index(name = "idx_reval_collateral", columnList = "collateralId")
})
@Getter
@Setter
public class CollateralRevaluation {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long collateralId;

    /**
     * Deal the revalued holding belongs to. NULL for an OBLIGOR-LEVEL holding, which has no
     * application reference to stamp (V2 relaxed the V1 NOT NULL). Stamping a synthetic reference
     * instead would corrupt the meaning of the column and of every
     * {@code findByApplicationReference…} read, so the null is deliberate: read
     * {@link #getCollateralId()} to resolve the subject in that case.
     */
    @Column(length = 30)
    private String applicationReference;

    private double previousMarketValue;
    private double newMarketValue;
    private double drawnExposure;       // observed at the time of revaluation
    private double ltvBefore;
    private double ltvAfter;

    @Column(nullable = false, length = 30)
    private String trigger;             // VALUATION_UPDATE | FX_REVAL | EXPOSURE_INCREASE | PERIODIC | MARKET_DATA

    private LocalDate effectiveDate;

    /** True when the post-revaluation LTV exceeds the configured threshold. */
    private boolean ltvBreached;
    private double ltvThreshold;
    private String alertSeverity;       // INFO | WARN | BREACH

    private String note;
    private String triggeredBy;         // actor or "system"

    /** Whether a human accepted the new MV onto the live collateral row. */
    @Column(nullable = false, length = 20)
    private String confirmStatus = "PENDING"; // PENDING | APPLIED | REJECTED

    private String reviewedBy;
    private Instant reviewedAt;

    // ---- provenance of a FEED-DRIVEN revaluation (all nullable; null for a human capture) ----
    // Every column here is a nullable String / wrapper / date so ddl-auto=update can add it to an
    // already-populated SQLite table (a NOT NULL column with no default would be refused).

    /** Market instrument the observation was quoted for (ISIN / ticker / commodity code). */
    @Column(length = 60)
    private String instrumentRef;

    /** Canonical {@code SourceSystem} name, e.g. MARKET_DATA. */
    @Column(length = 40)
    private String sourceSystem;

    /** Vendor that supplied the observation ("simulated-market-data" in simulated mode). */
    @Column(length = 80)
    private String sourceVendor;

    /** Vendor-side reference — the ingestion idempotency key, so the figure traces to its payload. */
    @Column(length = 200)
    private String sourceReference;

    @Column(length = 20)
    private String sourcePayloadVersion;

    /** As-of date of the observation (distinct from the effective date of the revaluation). */
    private LocalDate observationAsOf;

    /** Raw quoted value before any quantity multiplication, for the figure -> source trace. */
    private Double observedUnitValue;

    @Column(length = 20)
    private String observedUnit;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
