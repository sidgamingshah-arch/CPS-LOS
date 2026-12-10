package com.helix.origination.entity;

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
 * One FinExtract extraction run on a deal's financial statement, and — once a named human adopts it —
 * the BATCH that drafted the spread (decision D-A1: one run is one batch).
 *
 * <p>Lifecycle: {@code RUNNING} (module still extracting) → {@code READY} (CPS holds a frozen
 * snapshot of the module's figures, mapped onto the canonical chart; ADVISORY, nothing has reached a
 * figure of record) → {@code ADOPTED} (a named human accepted the batch; a DRAFT spread was built from
 * it and still needs a second human to confirm) or {@code REJECTED}. {@code FAILED} when the module's
 * run failed. {@code SUPERSEDED} when a later adoption rebuilt the spread.</p>
 *
 * <p>The snapshot is CPS's own copy, pulled server-side from the module and hashed. A later review in
 * the module does not change what was adopted: the adopted figures are exactly {@link #snapshotSha256}.</p>
 */
@Entity
@Table(name = "finextract_runs", indexes = {
        @Index(name = "idx_finextract_runs_app", columnList = "applicationReference"),
        @Index(name = "idx_finextract_runs_module_run", columnList = "moduleRunId")
})
@Getter
@Setter
public class FinExtractRun {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    @Column(nullable = false, length = 255)
    private String fileName;

    /** The statement's bytes as stored in CPS's own DMS (DOCUMENT_STORED). */
    private Long storedDocId;

    @Column(length = 64)
    private String contentSha256;

    @Column(nullable = false, length = 64)
    private String moduleDocumentId;

    @Column(nullable = false, length = 160)
    private String moduleRunId;

    /** RUNNING | READY | FAILED | ADOPTED | REJECTED | SUPERSEDED */
    @Column(nullable = false, length = 20)
    private String status;

    @Column(nullable = false, length = 120)
    private String startedBy;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant startedAt;

    private Instant snapshotAt;

    /** The module's line-item set + template the run was pinned to, e.g. output_csv_indas v1. */
    @Column(length = 200)
    private String moduleRulebook;

    /** "deterministic" or "llm" — how the MODULE mapped printed captions onto its chart. */
    @Column(length = 30)
    private String moduleMappingStrategy;

    /** True when the module's run called a model (its own llm_calls > 0). */
    @Column(nullable = false)
    private boolean modelCalled;

    /** The run always starts and stays advisory until a human adopts it. */
    @Column(nullable = false)
    private boolean advisory = true;

    /** Figures the snapshot maps onto an input line of the canonical chart, across all periods. */
    private Integer mappedFigureCount;

    /** Printed lines the snapshot could not place (no mapping, conflict, unit review). */
    private Integer unmappedCount;

    @Lob
    @Column(length = 400000)
    private String snapshot;

    @Column(length = 64)
    private String snapshotSha256;

    @Column(length = 2000)
    private String error;

    // ------------------------------------------------------------------ the human gate

    @Column(length = 120)
    private String adoptedBy;

    private Instant adoptedAt;

    /** STANDALONE | CONSOLIDATED — chosen by the adopter for this deal. */
    @Column(length = 20)
    private String adoptedBasis;

    /** How many figures the adoption accepted as ONE batch. */
    private Integer adoptedFigureCount;

    /** The spread version the adoption drafted (source FINEXTRACT). */
    private Integer spreadVersionNo;

    @Column(length = 120)
    private String rejectedBy;

    private Instant rejectedAt;

    @Column(length = 500)
    private String decisionNote;
}
