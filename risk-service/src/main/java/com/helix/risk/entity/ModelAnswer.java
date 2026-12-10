package com.helix.risk.entity;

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

import java.util.List;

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
     *
     * <p><b>Rows written before this distinction existed are deliberately NOT backfilled.</b> They
     * read {@code AI}, and on today's code every one of them was almost certainly produced by
     * StandaloneScorer, so {@code HEURISTIC} would be the truthful label — but "almost certainly"
     * is not a basis for rewriting a provenance. If any earlier version ever did route a genuine
     * model output through this column, a blanket rewrite would erase a TRUE attribution of a model
     * decision, which is the same class of error as the false one being fixed and the worse
     * direction to get wrong. Nothing is lost by leaving them: both values are recommendations to
     * {@link com.helix.risk.model.AnswerSnapshot#isRecommendation}, so every gate treats the old
     * rows exactly as it treats new ones, and the only residue is a cosmetic split in how two
     * historical rows describe themselves. A provenance you cannot verify is not one to restate.</p>
     *
     * <p>{@code AUTOSCORING} (module step 3a) is a third machine provenance: the Auto-scoring
     * module's answer to the question, carrying its evidence (see {@link #recommendationRunId}).
     * It is a recommendation exactly like the other two. Whether a MODEL produced it is the module
     * run's own record, kept on that run, never inferred from this value. The column was declared
     * {@code varchar(10)} and now holds this 11-character value; SQLite does not enforce a declared
     * length and Hibernate issues no DDL here, so the entity simply declares 12 (V109.10).</p>
     */
    @Column(length = 12)
    private String source;

    /**
     * Which machine proposed the recommendation that occupies — or occupied — this slot:
     * {@code AUTOSCORING} (the module's answer), {@code BUILT_IN} (the StandaloneScorer heuristic,
     * the labelled offline fallback), or {@code AUTOSCORING_OVERRIDDEN} (a named human answered a
     * DIFFERENT value over an Auto-scoring recommendation — the module's evidence is then shown as
     * what it proposed, never under the human's value). Kept through an adoption and a discard, so
     * an adopted value can still say whose recommendation it was. Null on rows written before
     * V109.10 (not backfilled) and on rows no machine ever spoke to.
     */
    @Column(name = "recommendation_origin", length = 24)
    private String recommendationOrigin;

    /**
     * The {@code autoscoring_runs} row whose frozen snapshot carries this slot's recommendation —
     * its citations for an Auto-scoring answer, or its fallback reason for a built-in one. Null for
     * a recommendation written with no Auto-scoring mapping in play.
     */
    @Column(name = "recommendation_run_id")
    private Long recommendationRunId;

    /**
     * The named human who ADOPTED an AI recommendation into this slot, or null when the value was
     * never AI-sourced. Set by the single upsert choke point whenever a HUMAN value replaces an
     * {@code AI} one — whichever endpoint the human used — so the adoption cannot be laundered by
     * taking a different call order. Drives the segregation of duties at model confirm: the human
     * who adopted an AI recommendation may not also sign the composite it feeds.
     */
    @Column(length = 80)
    private String adoptedBy;

    /**
     * The named human who REJECTED the machine recommendation that occupied this slot, or null
     * when none was rejected here. The counterpart to {@link #adoptedBy}: between them they record
     * that a human DISPOSED of a machine's proposal for this question, whichever way they decided.
     *
     * <p>Both bind the same segregation of duties at model confirm, because both describe the same
     * act. A human who takes a machine's number and a human who throws it away and types their own
     * have each made themselves the maker for a slot the machine spoke to first; the composite that
     * slot feeds still needs a second human to check it. Recording only the adoption left the
     * rejection route open: discard, re-type the recommended value, confirm alone.</p>
     */
    @Column(length = 80)
    private String disposedBy;

    /**
     * Every named human who EARLIER disposed of a machine recommendation in this slot and whose
     * stamp a later write replaced, oldest first, no repeats (V109.16). {@link #adoptedBy} and
     * {@link #disposedBy} each hold ONE actor, and the slot can be disposed of more than once: a
     * re-suggest writes a fresh recommendation into a value-less, already-disposed row, and that
     * recommendation is then adopted or discarded by someone else. Without this list the second
     * discard overwrote the first discarder and the fresh recommendation cleared the adopter, so a
     * human who had disposed of the machine's proposal dropped off the row — and could then type the
     * machine's own value and confirm the composite alone.
     *
     * <p>Whatever leaves {@code adoptedBy} / {@code disposedBy} lands here first (ModelEngine
     * {@code retainDisposer}), so {@link com.helix.risk.model.AnswerSnapshot} can read the slot's
     * disposers as a SET — current stamps plus these — which is what confirm bars. Never shrinks:
     * only a model re-resolve, which deletes every answer on the instance, starts it over. NULL on
     * rows written before V109.16 (read as empty, not backfilled).</p>
     */
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(name = "prior_disposers", length = 1000)
    private List<String> priorDisposers;

    /** For module-sourced or model-recommended answers: why this value/score (traceability). */
    @Column(length = 600)
    private String rationale;
}
