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

/**
 * One captured answer for a question on a {@link ModelInstance}. For ITERATIVE
 * questions there is one row per (questionKey, itemIndex, itemFieldKey); for all
 * other types {@code itemIndex} is null and {@code itemFieldKey} is null.
 */
@Entity
@Table(name = "model_answers", indexes = {
        @Index(name = "idx_model_answer_instance", columnList = "instanceId")
})
@Getter
@Setter
public class ModelAnswer {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false)
    private Long instanceId;

    @Column(nullable = false, length = 40)
    private String sectionKey;

    @Column(name = "question_key", nullable = false, length = 60)
    private String questionKey;

    /** Non-null only for ITERATIVE questions (the row index within the repeating group). */
    private Integer itemIndex;

    /** Non-null only for ITERATIVE item fields (which sub-field of the repeating row). */
    @Column(length = 60)
    private String itemFieldKey;

    @Column(length = 1000)
    private String valueText;

    private Double valueNum;

    /**
     * Where the value came from: SYSTEM (read verbatim from the figure another module owns) |
     * HEURISTIC (scored by StandaloneScorer — a deterministic Java function, NOT a model call) |
     * AI (recommended by a genuine model call) | HUMAN (entered or confirmed by a named person).
     *
     * <p><b>This field is load-bearing, not a label.</b> Both machine provenances —
     * {@code HEURISTIC} and {@code AI} — mean the row holds a <em>recommendation</em>, not an
     * answer: {@link com.helix.risk.model.AnswerSnapshot} routes such a row into the advisory
     * {@code recommended} projection and it never appears in the {@code scalar} map that
     * {@link com.helix.risk.model.Scorer}, {@link com.helix.risk.model.VisibilityEvaluator} and
     * {@link com.helix.risk.model.ConstraintValidator} consume. So a machine-proposed value cannot
     * score, cannot drive a visibility rule and cannot satisfy a mandatory question.</p>
     *
     * <p>{@code HEURISTIC} and {@code AI} are kept apart for one reason only: what the audit trail
     * is allowed to say. StandaloneScorer calls no model, so its output is stamped
     * {@code audit.engine} with {@code modelCall: false} — recording {@code actorType = AI} there
     * would assert a model decision that never happened, which is the one thing the
     * HUMAN / AI / SYSTEM trail exists to make impossible. They are NOT kept apart for scoring:
     * determinism makes a value reproducible, not authorised, and neither was proposed by a
     * human.</p>
     */
    @Column(length = 10)
    private String source;

    /**
     * The named human who ADOPTED an AI recommendation into this slot, or null when the value was
     * never AI-sourced. Set by the single upsert choke point whenever a HUMAN value replaces an
     * {@code AI} one — whichever endpoint the human used — so the adoption cannot be laundered by
     * taking a different call order. Drives the segregation of duties at model confirm: the human
     * who adopted an AI recommendation may not also sign the composite it feeds.
     */
    @Column(length = 80)
    private String adoptedBy;

    /** For module-sourced or model-recommended answers: why this value/score (traceability). */
    @Column(length = 600)
    private String rationale;
}
