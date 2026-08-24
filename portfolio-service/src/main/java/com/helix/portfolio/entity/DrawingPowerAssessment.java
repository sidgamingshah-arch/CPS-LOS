package com.helix.portfolio.entity;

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
import org.hibernate.annotations.ColumnDefault;
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;
import java.util.Map;

/**
 * Working-capital drawing-power assessment from a borrowing-base / stock statement
 * (RBI DP norms). Advisory + deterministic: DP = stock×(1−stockMargin) +
 * debtors×(1−debtorMargin) − creditors, capped at the sanctioned limit. It flags a
 * shortfall when the outstanding exceeds DP but never mutates the limit ledger —
 * the authoritative utilisation figure is unchanged (the AI/advisory-vs-authoritative
 * split, here with a deterministic advisory output).
 */
@Entity
@Table(name = "drawing_power_assessments", indexes = {
        @Index(name = "idx_dp_app_facility", columnList = "applicationReference,facilityRef")
})
@Getter
@Setter
public class DrawingPowerAssessment {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 60)
    private String applicationReference;

    @Column(nullable = false, length = 60)
    private String facilityRef;

    private double stock;
    private double debtors;
    private double creditors;
    private double stockMarginPct;
    private double debtorMarginPct;

    // @ColumnDefault is required for MIGRATION, not cosmetics: these are primitives, so Hibernate
    // emits NOT NULL, and SQLite REFUSES "ALTER TABLE ... ADD COLUMN <x> NOT NULL" with no default
    // on a table that already holds rows ("Cannot add a NOT NULL column with default value NULL").
    // With ddl-auto=update and no halt_on_error, that failure is only WARNed — the service starts
    // and then every DP insert fails on the missing columns. The default makes the ALTER succeed and
    // backfills existing assessments with 0, which is the truthful value (they carried no aged
    // exclusion). Verified against a populated drawing_power_assessments table.
    /** Portion of book debts aged beyond {@link #debtorAgeingDays} — ineligible under RBI DP norms. */
    @ColumnDefault("0")
    private double debtorsOver90Days;
    /** Ageing threshold (days) applied to book debts; resolved from the PROVISIONING pack. */
    @ColumnDefault("0")
    private int debtorAgeingDays;
    /** Debtor base actually carried into the margin calculation (debtors − aged, floored at 0). */
    @ColumnDefault("0")
    private double eligibleDebtors;

    /**
     * The facility type that drove {@link #facilityClassification} — the assessed facility's own
     * type, falling back to the deal-level type when the facility cannot be resolved. Recorded so
     * the assessment is self-describing about WHICH type produced the fund/non-fund basis.
     * Nullable (String), so it migrates onto an existing table without a default.
     */
    @Column(length = 60)
    private String facilityType;

    /** FUND_BASED / NON_FUND_BASED / UNKNOWN — resolved from the FACILITY_MASTER config master. */
    @Column(length = 40)
    private String facilityClassification;

    private double drawingPower;
    private double sanctionedLimit;
    private double outstanding;
    private double shortfall;
    private boolean capped;

    @Column(nullable = false)
    private boolean advisory = true;

    private String currency;
    private String provisioningPackCode;
    private int provisioningPackVersion;

    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 2000)
    private Map<String, Object> components;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
