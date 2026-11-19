package com.helix.risk.entity;

import jakarta.persistence.Column;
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

/**
 * One {@code /model/suggest} that consulted — or tried to consult — the Auto-scoring module for a
 * deal's mapped questions (module step 3a).
 *
 * <p>ADVISORY, always. Nothing on this row is an answer: the questions it covers land as
 * recommendations ({@code AUTOSCORING} rows, or {@code HEURISTIC} built-in fallbacks) that a named
 * human adopts or discards one by one, and a different human confirms. The row exists so a reader of
 * any one recommendation can see where it came from — the module's case and run, the client the module
 * ran, whether THAT run called a model, every citation with its quote — or why the built-in heuristic
 * answered instead.</p>
 *
 * <p>{@link #snapshot} is CPS's own copy of what the module returned, frozen when the row is written and
 * hashed into {@link #snapshotSha256}; there is no update path afterwards. A later change in the module
 * (a re-assessment there) does not change what was shown, or adopted, here.</p>
 */
@Entity
@Table(name = "autoscoring_runs", indexes = {
        @Index(name = "idx_autoscoring_runs_app", columnList = "applicationReference"),
        @Index(name = "idx_autoscoring_runs_instance", columnList = "instanceId")
})
@Getter
@Setter
public class AutoscoringRun {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    @Column(nullable = false)
    private Long instanceId;

    /** The MODEL_DEFINITION record key and version the mapped questions were read from. */
    @Column(nullable = false, length = 80)
    private String modelKey;

    @Column(nullable = false)
    private int modelVersion;

    /** The AUTOSCORING_MAP record that mapped them (its version is pinned here). */
    @Column(length = 80)
    private String mapRecordKey;

    private Integer mapVersion;

    @Column(length = 20)
    private String mapJurisdiction;

    @Column(length = 40)
    private String moduleModelCode;

    @Column(length = 64)
    private String moduleCaseId;

    @Column(length = 64)
    private String moduleAssessmentRunId;

    @Column(length = 64)
    private String moduleExtractionRunId;

    /** The client the MODULE ran (e.g. its scripted fixture), as the module reported it. */
    @Column(length = 120)
    private String assessmentClient;

    /** The module's own record of whether its run called a model — never CPS configuration. */
    @Column(nullable = false)
    private boolean modelCalled;

    /** True when the module replayed an answer it had already issued for this package. */
    @Column(nullable = false)
    private boolean replayed;

    /** NOT_CONSULTED | UNREACHABLE | TIMEOUT | REFUSED | CONSULTED */
    @Column(nullable = false, length = 20)
    private String status;

    /** Why the module was not consulted, or failed; "CODE" or "CODE: detail". */
    @Column(length = 600)
    private String fallbackReason;

    @Column(length = 64)
    private String packageSha256;

    @Lob
    @Column(length = 400000)
    private String snapshot;

    @Column(length = 64)
    private String snapshotSha256;

    /** Mapped questions that received an Auto-scoring recommendation on this run. */
    @Column(nullable = false)
    private int answeredCount;

    /** Questions the built-in heuristic recommended instead (mapped or not). */
    @Column(nullable = false)
    private int fallbackCount;

    /** Of the Auto-scoring recommendations written, how many a model actually produced. */
    @Column(nullable = false)
    private int recommendationsFromModel;

    @Column(length = 80)
    private String requestedBy;

    @Column(nullable = false)
    private boolean advisory = true;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
