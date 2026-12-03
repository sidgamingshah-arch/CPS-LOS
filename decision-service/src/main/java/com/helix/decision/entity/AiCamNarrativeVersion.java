package com.helix.decision.entity;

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
 * One text an AI CAM narrative has held (Theme A3: redline editing with attribution). Version 1 is the AI draft
 * exactly as imported ({@code AI_DRAFT}, author the module, {@code authorKind} AI or SYSTEM per the module's own
 * record of model use); each person's edit APPENDS a {@code MANUAL} version carrying its author and the reason they
 * gave. Rows are never updated, so the AI draft survives every edit and the redline of draft against current is
 * always computable, word by word, with each word attributed to whoever wrote it.
 */
@Entity
@Table(name = "aicam_narrative_versions", indexes = {
        @Index(name = "idx_aicam_nv_narrative", columnList = "narrativeId")
})
@Getter
@Setter
public class AiCamNarrativeVersion {

    public static final String AI_DRAFT = "AI_DRAFT";
    public static final String MANUAL = "MANUAL";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long narrativeId;

    private Long memoId;

    @Column(nullable = false)
    private Integer versionNo;

    /** AI_DRAFT | MANUAL. */
    @Column(nullable = false, length = 20)
    private String source;

    @Lob
    @Column(nullable = false, length = 40000)
    private String content;

    @Column(nullable = false, length = 64)
    private String contentSha256;

    @Column(nullable = false, length = 120)
    private String author;

    /** HUMAN for a person's version; AI or SYSTEM for the draft, per the module's own record. */
    @Column(nullable = false, length = 10)
    private String authorKind;

    @Column(length = 2000)
    private String reason;

    /** The module's record of whether a model drafted the AI draft (null on a MANUAL version). */
    private Boolean modelCalled;

    /** The AI CAM section version this text was written to, when it was pushed to the module. */
    private Integer moduleVersionNo;

    private Integer flaggedCount;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;
}
