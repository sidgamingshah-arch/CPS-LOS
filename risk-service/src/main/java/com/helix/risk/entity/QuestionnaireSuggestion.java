package com.helix.risk.entity;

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
import org.hibernate.annotations.UpdateTimestamp;

import java.time.Instant;

/**
 * One ADVISORY auto-fill suggestion for a guided-questionnaire answer on an
 * Existing-To-Bank (ETB) borrower.
 *
 * <p><b>Why this is a separate table and not a {@link ModelAnswer}.</b> The scoring
 * model's deterministic composite is computed from {@code model_answers} only. A
 * suggestion therefore lives here, in its own advisory row, and <em>cannot</em> reach
 * the score: nothing reads this table when scoring. A named human confirms a
 * suggestion, at which point the platform writes a real {@link ModelAnswer} through
 * the normal answer path (stamped {@code HUMAN}) — that human act is the only way an
 * AI suggestion ever influences a figure.</p>
 *
 * <p>Every row records the <b>provenance</b> of its value: which prior record the
 * suggestion was evidenced from (a prior confirmed questionnaire, a prior authoritative
 * rating, prior booked capital/exposure, the confirmed financial spread, or the deal /
 * borrower profile), so a reviewer can audit "where did this come from?" without
 * leaving the screen.</p>
 */
@Entity
@Table(name = "questionnaire_suggestions", indexes = {
        @Index(name = "idx_qsuggestion_instance", columnList = "instanceId"),
        @Index(name = "idx_qsuggestion_app", columnList = "applicationReference"),
        @Index(name = "idx_qsuggestion_status", columnList = "status")
})
@Getter
@Setter
public class QuestionnaireSuggestion {

    /** Lifecycle of a suggestion. Persisted as a String (never an ordinal). */
    public static final String SUGGESTED = "SUGGESTED";
    public static final String CONFIRMED = "CONFIRMED";
    public static final String REJECTED = "REJECTED";

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 30)
    private String applicationReference;

    /** The {@link ModelInstance} the suggestion belongs to. */
    @Column(nullable = false)
    private Long instanceId;

    @Column(nullable = false, length = 40)
    private String sectionKey;

    @Column(name = "question_key", nullable = false, length = 60)
    private String questionKey;

    /** Non-null only for ITERATIVE questions (the repeating-row index). */
    private Integer itemIndex;

    /** Non-null only for ITERATIVE item fields (which sub-field of the repeating row). */
    @Column(length = 60)
    private String itemFieldKey;

    @Column(length = 1000)
    private String suggestedValue;

    /** 0..1 — how strongly the evidence supports the suggested value. */
    private double confidence;

    /**
     * Provenance class: PRIOR_QUESTIONNAIRE | PRIOR_RATING | PRIOR_EXPOSURE |
     * SPREAD | BORROWER_PROFILE. The class says WHAT KIND of record backed the
     * suggestion; {@code provenanceRef} names the record itself.
     */
    @Column(nullable = false, length = 30)
    private String provenanceKind;

    /** The exact prior record the value came from, e.g. {@code APP-0007 · model instance 12}. */
    @Column(length = 200)
    private String provenanceRef;

    /** Human-readable justification of the evidence (quoted figures, never invented). */
    @Column(length = 600)
    private String provenanceDetail;

    @Column(nullable = false, length = 16)
    private String status = SUGGESTED;

    /** Always true — a suggestion is advisory until a named human confirms it. */
    @Column(nullable = false)
    private boolean advisory = true;

    /** The named human who confirmed / rejected. */
    @Column(length = 80)
    private String decidedBy;

    private Instant decidedAt;

    @Column(length = 400)
    private String decisionNote;

    // ---- authoritative rating snapshot at suggestion time (READ-ONLY, never written back) ----
    @Column(length = 5)
    private String gradeSnapshot;

    private double pdSnapshot;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant createdAt;

    @UpdateTimestamp
    private Instant updatedAt;
}
