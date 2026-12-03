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

import java.time.Instant;
import java.util.Map;

/**
 * One version of a deal's FACILITY ASSESSMENT (roadmap Theme B1–B3): the method chosen per facility by the
 * governed ASSESSMENT_METHOD pack, each step's working, the assessed limit and its variance against the
 * requested amount — computed deterministically (no model in the figure path) and PINNED to the pack code +
 * version it ran under, as a rating pins its calibration.
 *
 * <p>Append-only: a re-run writes the next {@link #versionNo}; no figure, input or working of an earlier row is
 * ever rewritten. The only later writes are the human gate ({@link #confirmedBy} / {@link #confirmedAt}) and the
 * status pointer of the earlier assessment of record (CONFIRMED → SUPERSEDED).</p>
 *
 * <p>Advisory to the credit decision: nothing reads these limits into the rating, capital, pricing or routing of
 * record.</p>
 */
@Entity
@Table(name = "facility_assessments", indexes = {
        @Index(name = "idx_facility_assessment_app", columnList = "applicationReference,versionNo"),
        @Index(name = "idx_facility_assessment_status", columnList = "applicationReference,status")
})
@Getter
@Setter
public class FacilityAssessment {

    public static final String DRAFT = "DRAFT";
    public static final String CONFIRMED = "CONFIRMED";
    public static final String SUPERSEDED = "SUPERSEDED";

    public static final String RESOLUTION_ACTIVE = "ACTIVE";
    public static final String RESOLUTION_PINNED_RERUN = "PINNED_RERUN";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    /** 1-based, monotonic per deal. */
    @Column(nullable = false)
    private int versionNo;

    @Column(nullable = false, length = 20)
    private String status = DRAFT;

    @Column(nullable = false)
    private boolean advisory = true;

    @Column(length = 20)
    private String jurisdiction;

    @Column(nullable = false, length = 5)
    private String currency;

    @Column(nullable = false, length = 24)
    private String moneyBasis;

    private Long packId;

    @Column(nullable = false, length = 100)
    private String packCode;

    @Column(nullable = false)
    private int packVersion;

    @Column(nullable = false)
    private boolean packIllustrative;

    /** ACTIVE (the pack active at run time) or PINNED_RERUN (the pin of {@link #rerunOfVersionNo}). */
    @Column(nullable = false, length = 20)
    private String packResolution;

    private Integer rerunOfVersionNo;

    @Column(nullable = false)
    private int spreadVersionNo;

    @Column(length = 20)
    private String spreadPeriodLabel;

    @Column(length = 120)
    private String spreadConfirmedBy;

    /** sha256 of the spread values the run read — the confirm gate compares it against a fresh read. */
    @Column(nullable = false, length = 64)
    private String spreadFingerprint;

    /** The confirmed projection version read, or null when no selected method reads a projection. */
    private Integer projectionVersionNo;

    @Column(nullable = false)
    private int facilityCount;

    @Column(nullable = false)
    private int assessedCount;

    /** False while any facility a method was selected for lacks an input (it then cannot be confirmed). */
    @Column(nullable = false)
    private boolean complete;

    /** Sum of the assessed limits, in {@link #currency}; null when no facility was assessed. */
    private Double totalAssessed;

    /** Sum of the requested amounts of the assessed facilities, in {@link #currency}. */
    private Double totalRequested;

    @Column(nullable = false, length = 40)
    private String engineVersion;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 60000)
    private Map<String, Object> inputs;

    @Lob
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 400000)
    private Map<String, Object> result;

    @Column(nullable = false, length = 64)
    private String resultSha256;

    @Column(length = 500)
    private String note;

    /** The named person who ran it — the MAKER the confirmer must differ from. */
    @Column(nullable = false, length = 120)
    private String runBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @Column(length = 120)
    private String confirmedBy;

    private Instant confirmedAt;

    private Integer supersededByVersionNo;
}
