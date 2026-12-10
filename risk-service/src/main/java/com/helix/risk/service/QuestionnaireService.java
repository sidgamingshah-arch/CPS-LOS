package com.helix.risk.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.risk.dto.ModelDtos.AnswerInput;
import com.helix.risk.dto.QuestionnaireDtos.QuestionnaireView;
import com.helix.risk.dto.QuestionnaireDtos.Step;
import com.helix.risk.dto.QuestionnaireDtos.StepQuestion;
import com.helix.risk.dto.QuestionnaireDtos.SuggestionView;
import com.helix.risk.entity.ModelInstance;
import com.helix.risk.entity.QuestionnaireSuggestion;
import com.helix.risk.entity.Rating;
import com.helix.risk.model.AnswerSnapshot;
import com.helix.risk.model.ConstraintValidator;
import com.helix.risk.model.InstanceDefinition;
import com.helix.risk.model.ModelDefs;
import com.helix.risk.model.OptionResolver;
import com.helix.risk.model.Scorer;
import com.helix.risk.model.VisibilityEvaluator;
import com.helix.risk.repo.QuestionnaireSuggestionRepository;
import com.helix.risk.repo.RatingRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * The GUIDED DYNAMIC QUESTIONNAIRE — a stepped, section-by-section answering experience
 * over the deal's resolved {@code MODEL_DEFINITION}.
 *
 * <p><b>Nothing here is hard-coded.</b> Steps are the definition's sections, questions and
 * their types/options/weights/rules are the definition's questions, and the definition is
 * resolved LIVE on every call — so re-authoring the master (maker-checker) changes the
 * questions asked on the next read, while captured answers survive.</p>
 *
 * <p><b>Rules have teeth.</b> A question hidden by its own {@code visibleWhen} guard is
 * reported {@code askable=false} AND refused server-side: an attempt to answer it is a 400,
 * not a silently-ignored write. Visibility is evaluated against the answers AS THEY WILL
 * STAND after the submitted batch, so answering a gate question and its dependent together
 * in one step works, while answering a question the resulting state hides does not.</p>
 *
 * <p><b>Resumable.</b> Every step submission persists immediately through the model engine's
 * own answer path (never "on submit at the end"), so progress/completeness is server-side
 * truth and a half-finished questionnaire resumes exactly where it was left.</p>
 *
 * <p><b>Advisory.</b> The composite is the model engine's advisory figure; the authoritative
 * grade is echoed read-only and never written.</p>
 */
@Service
public class QuestionnaireService {

    private final ModelEngine engine;
    private final InstanceDefinition definitions;
    private final AnswerSnapshot snapshots;
    private final OptionResolver options;
    private final QuestionnaireSuggestionRepository suggestions;
    private final RatingRepository ratings;
    private final AuditService audit;

    public QuestionnaireService(ModelEngine engine, InstanceDefinition definitions,
                                AnswerSnapshot snapshots, OptionResolver options,
                                QuestionnaireSuggestionRepository suggestions,
                                RatingRepository ratings, AuditService audit) {
        this.engine = engine;
        this.definitions = definitions;
        this.snapshots = snapshots;
        this.options = options;
        this.suggestions = suggestions;
        this.ratings = ratings;
        this.audit = audit;
    }

    // ============================================================ read

    /** The guided flow for a deal (resolving + creating the instance on first visit). */
    @Transactional
    public QuestionnaireView view(String reference) {
        ModelInstance wf = engine.instance(reference);
        return build(wf, definitions.of(wf));
    }

    // ============================================================ answer one step

    /**
     * Capture answers for ONE step. Rejects an unknown question, a question that belongs to
     * a different step, and a question the model's own rules hide. Persists immediately.
     */
    @Transactional
    public QuestionnaireView answerStep(String reference, String sectionKey,
                                        List<AnswerInput> inputs, String actor) {
        requireActor(actor);
        ModelInstance wf = engine.instance(reference);
        InstanceDefinition.Resolved r = definitions.of(wf);
        ModelDefs.Def def = r.def();
        ModelDefs.Section section = def.sections().stream()
                .filter(s -> s.key().equals(sectionKey))
                .findFirst()
                .orElseThrow(() -> ApiException.notFound(
                        "No step '" + sectionKey + "' in model " + wf.getModelKey()));

        List<AnswerInput> batch = inputs == null ? List.of() : inputs;
        if (batch.isEmpty()) {
            throw ApiException.badRequest("No answers submitted for step '" + sectionKey + "'");
        }

        Map<String, String> before = snapshots.of(wf.getId()).scalar();
        // The answers as they WILL stand once this batch is applied — the state the
        // definition's visibility rules must be judged against.
        Map<String, String> projected = new LinkedHashMap<>(before);
        Set<String> sectionKeys = new HashSet<>();
        for (ModelDefs.Question q : section.questions()) {
            sectionKeys.add(q.key());
        }
        record Submitted(AnswerInput input, ModelDefs.Question question, boolean blank) {
        }
        List<Submitted> touched = new ArrayList<>();
        for (AnswerInput a : batch) {
            if (a.questionKey() == null || a.questionKey().isBlank()) {
                throw ApiException.badRequest("Every answer must name a questionKey");
            }
            ModelDefs.Question q = def.question(a.questionKey());
            if (q == null) {
                throw ApiException.badRequest("Unknown question '" + a.questionKey()
                        + "' — the model " + wf.getModelKey() + " v" + r.version() + " does not define it");
            }
            if (!sectionKeys.contains(q.key())) {
                throw ApiException.badRequest("Question '" + q.key() + "' does not belong to step '"
                        + sectionKey + "'");
            }
            boolean blank = a.value() == null || a.value().isBlank();
            touched.add(new Submitted(a, q, blank));
            if (!q.iterative()) {
                if (blank) {
                    projected.remove(q.key());      // clearing an answer is always allowed
                } else {
                    projected.put(q.key(), a.value());
                }
            }
        }

        // Two different situations end with a question the rules hide, and they must NOT be
        // treated alike:
        //   · hidden BEFORE this batch and still hidden after — the caller is answering a
        //     question the model says does not exist. REFUSED (400).
        //   · visible before and hidden BY THIS BATCH — the human is legitimately moving the gate
        //     (e.g. management depth Deep -> Thin, which retires the succession question). The
        //     dependent answer is CLEARED, not refused: the shipped UI re-submits every askable
        //     question in the step, so refusing here would make the gate impossible to switch off
        //     and dead-end the flow.
        // Either way no hidden question ends up holding an answer that could reach the score.
        List<AnswerInput> effective = new ArrayList<>();
        List<String> cleared = new ArrayList<>();
        for (Submitted t : touched) {
            ModelDefs.Question q = t.question();
            if (t.blank() || VisibilityEvaluator.visible(q.visibleWhen(), projected)) {
                effective.add(t.input());
                continue;                            // askable, or an outright clear
            }
            if (!VisibilityEvaluator.visible(q.visibleWhen(), before)) {
                throw ApiException.badRequest("Question '" + q.key() + "' is hidden by the model rule ["
                        + q.visibleWhen() + "] and cannot be answered");
            }
            effective.add(new AnswerInput(t.input().questionKey(), t.input().itemIndex(),
                    t.input().itemFieldKey(), null));
            if (!cleared.contains(q.key())) {
                cleared.add(q.key());
            }
        }

        engine.answer(reference, effective, "HUMAN", actor);
        ModelInstance saved = engine.instance(reference);
        QuestionnaireView view = build(saved, definitions.of(saved));
        audit.human(actor, "QUESTIONNAIRE_STEP_ANSWERED", "Application", reference,
                ("Step %s answered on %s (%d answer(s)%s) — %d/%d questions complete; "
                        + "advisory composite %s")
                        .formatted(sectionKey, saved.getModelKey(), batch.size(),
                                cleared.isEmpty() ? ""
                                        : ", cleared " + String.join(", ", cleared) + " now hidden by the model rules",
                                view.totalAnswered(), view.totalAskable(), view.compositeBand()),
                Map.of("step", sectionKey, "modelKey", saved.getModelKey(),
                        "answers", batch.size(), "clearedByRule", cleared,
                        "progressPct", view.progressPct(), "advisory", true));
        return view;
    }

    /**
     * The human gate at the end of the flow. Delegates to the model engine's own confirm
     * (which enforces the definition's mandatory / min / max constraints server-side and
     * stamps the human audit event), then returns the guided view.
     */
    @Transactional
    public QuestionnaireView confirm(String reference, String actor) {
        engine.confirm(reference, actor);
        ModelInstance wf = engine.instance(reference);
        return build(wf, definitions.of(wf));
    }

    // ============================================================ advisory suggestions (human gate)

    @Transactional(readOnly = true)
    public List<SuggestionView> listSuggestions(String reference) {
        return suggestions.findByApplicationReferenceOrderByIdAsc(reference).stream()
                .map(QuestionnaireService::toView)
                .toList();
    }

    /**
     * The HUMAN GATE on one advisory suggestion: the suggested value is written as a real
     * answer (source HUMAN — the human owns it now) and the row is marked CONFIRMED. This
     * is the ONLY path by which an auto-filled value can ever reach the composite.
     */
    @Transactional
    public QuestionnaireView confirmSuggestion(String reference, Long id, String actor) {
        requireActor(actor);
        ModelInstance wf = engine.instance(reference);
        InstanceDefinition.Resolved r = definitions.of(wf);
        QuestionnaireSuggestion s = load(reference, id);
        applyConfirmation(reference, wf, r.def(), s, actor);
        ModelInstance saved = engine.instance(reference);
        return build(saved, definitions.of(saved));
    }

    /**
     * Confirm a named set of suggestions, or every outstanding one when {@code ids} is empty.
     *
     * <p>Confirmations are applied in id order and each one changes the answers, so a later
     * suggestion can legitimately become un-confirmable mid-batch — confirming
     * {@code mgmt_depth = "Thin"} retires the succession question whose suggestion is still
     * queued. Such a suggestion is SKIPPED and reported, never allowed to abort the batch:
     * throwing here would roll back the valid confirmations too and leave "confirm all"
     * permanently unusable for that borrower.</p>
     */
    @Transactional
    public QuestionnaireView confirmSuggestions(String reference, List<Long> ids, String actor) {
        requireActor(actor);
        ModelInstance wf = engine.instance(reference);
        InstanceDefinition.Resolved r = definitions.of(wf);
        List<QuestionnaireSuggestion> targets;
        if (ids == null || ids.isEmpty()) {
            targets = suggestions.findByInstanceIdAndStatusOrderByIdAsc(
                    wf.getId(), QuestionnaireSuggestion.SUGGESTED);
        } else {
            targets = new ArrayList<>();
            for (Long id : ids) {
                targets.add(load(reference, id));
            }
        }
        int confirmed = 0;
        List<String> skipped = new ArrayList<>();
        for (QuestionnaireSuggestion s : targets) {
            String blocker = unconfirmableReason(wf, r.def(), s);
            if (blocker != null) {
                skipped.add(s.getQuestionKey() + " (" + blocker + ")");
                continue;
            }
            applyConfirmation(reference, wf, r.def(), s, actor);
            confirmed++;
        }
        if (!skipped.isEmpty()) {
            audit.human(actor, "QUESTIONNAIRE_SUGGESTIONS_SKIPPED", "Application", reference,
                    "%d of %d auto-fill suggestion(s) were left outstanding: %s"
                            .formatted(skipped.size(), targets.size(), String.join("; ", skipped)),
                    Map.of("confirmed", confirmed, "skipped", skipped));
        }
        ModelInstance saved = engine.instance(reference);
        return build(saved, definitions.of(saved));
    }

    /** Reject an advisory suggestion with a mandatory reason. Writes no answer. */
    @Transactional
    public QuestionnaireView rejectSuggestion(String reference, Long id, String reason, String actor) {
        requireActor(actor);
        if (reason == null || reason.isBlank()) {
            throw ApiException.badRequest("A reason is mandatory to reject an auto-fill suggestion");
        }
        QuestionnaireSuggestion s = load(reference, id);
        if (!QuestionnaireSuggestion.SUGGESTED.equals(s.getStatus())) {
            throw ApiException.conflict("Suggestion " + id + " is already " + s.getStatus());
        }
        s.setStatus(QuestionnaireSuggestion.REJECTED);
        s.setDecidedBy(actor);
        s.setDecidedAt(Instant.now());
        s.setDecisionNote(reason);
        suggestions.save(s);
        audit.human(actor, "QUESTIONNAIRE_SUGGESTION_REJECTED", "Application", reference,
                "Rejected the advisory auto-fill for '%s' (%s): %s — no answer written"
                        .formatted(s.getQuestionKey(), s.getProvenanceKind(), reason),
                Map.of("questionKey", s.getQuestionKey(), "suggestionId", id,
                        "provenanceKind", s.getProvenanceKind(), "reason", reason));
        ModelInstance wf = engine.instance(reference);
        return build(wf, definitions.of(wf));
    }

    /**
     * Why this suggestion cannot be confirmed right now, or null when it can. Evaluated against
     * the answers as they stand, so it re-decides on every iteration of a batch.
     */
    private String unconfirmableReason(ModelInstance wf, ModelDefs.Def def, QuestionnaireSuggestion s) {
        if (!QuestionnaireSuggestion.SUGGESTED.equals(s.getStatus())) {
            return "already " + s.getStatus();
        }
        ModelDefs.Question q = def.question(s.getQuestionKey());
        if (q == null) {
            return "the model no longer defines '" + s.getQuestionKey()
                    + "' — re-run auto-fill against the current model";
        }
        if (!VisibilityEvaluator.visible(q.visibleWhen(), snapshots.of(wf.getId()).scalar())) {
            return "now hidden by the model rule [" + q.visibleWhen() + "]";
        }
        return null;
    }

    private void applyConfirmation(String reference, ModelInstance wf, ModelDefs.Def def,
                                   QuestionnaireSuggestion s, String actor) {
        String blocker = unconfirmableReason(wf, def, s);
        if (blocker != null) {
            throw ApiException.conflict("Suggestion " + s.getId() + " cannot be confirmed: " + blocker);
        }
        // The human takes ownership of the value: it is persisted as a HUMAN answer.
        engine.answer(reference,
                List.of(new AnswerInput(s.getQuestionKey(), s.getItemIndex(), s.getItemFieldKey(),
                        s.getSuggestedValue())),
                "HUMAN", actor);
        s.setStatus(QuestionnaireSuggestion.CONFIRMED);
        s.setDecidedBy(actor);
        s.setDecidedAt(Instant.now());
        suggestions.save(s);
        audit.human(actor, "QUESTIONNAIRE_SUGGESTION_CONFIRMED", "Application", reference,
                ("Confirmed the advisory auto-fill for '%s' = '%s' (confidence %.2f, evidence %s: %s) "
                        + "— written as a HUMAN answer")
                        .formatted(s.getQuestionKey(), String.valueOf(s.getSuggestedValue()),
                                s.getConfidence(), s.getProvenanceKind(),
                                String.valueOf(s.getProvenanceRef())),
                Map.of("questionKey", s.getQuestionKey(), "suggestionId", s.getId(),
                        "value", String.valueOf(s.getSuggestedValue()),
                        "confidence", s.getConfidence(),
                        "provenanceKind", s.getProvenanceKind(),
                        "provenanceRef", String.valueOf(s.getProvenanceRef())));
    }

    private QuestionnaireSuggestion load(String reference, Long id) {
        QuestionnaireSuggestion s = suggestions.findById(id)
                .orElseThrow(() -> ApiException.notFound("No auto-fill suggestion " + id));
        if (!reference.equals(s.getApplicationReference())) {
            throw ApiException.badRequest("Suggestion " + id + " belongs to "
                    + s.getApplicationReference() + ", not " + reference);
        }
        return s;
    }

    // ============================================================ view assembly

    /**
     * Builds the stepped view from the LIVE definition + the persisted answers, using the
     * very same deterministic evaluators the model engine scores with ({@link Scorer},
     * {@link ConstraintValidator}, {@link VisibilityEvaluator}) — so the progress the
     * questionnaire shows and the figure the engine computes can never disagree.
     */
    QuestionnaireView build(ModelInstance wf, InstanceDefinition.Resolved r) {
        ModelDefs.Def def = r.def();
        AnswerSnapshot.State st = snapshots.of(wf.getId());
        Scorer.Result scored = Scorer.score(def, st, options::resolve);
        ConstraintValidator.Result valid = ConstraintValidator.validate(def, st.scalar(), st.iterCounts());

        Map<String, Scorer.SectionScore> bySection = new LinkedHashMap<>();
        for (Scorer.SectionScore ss : scored.sections()) {
            bySection.put(ss.sectionKey(), ss);
        }
        Set<String> mandatoryKeys = def.constraints() == null
                ? Set.of() : new LinkedHashSet<>(def.constraints().mandatory());
        Map<String, List<SuggestionView>> pending = new LinkedHashMap<>();
        int pendingCount = 0;
        for (QuestionnaireSuggestion s : suggestions.findByInstanceIdAndStatusOrderByIdAsc(
                wf.getId(), QuestionnaireSuggestion.SUGGESTED)) {
            pending.computeIfAbsent(s.getQuestionKey(), k -> new ArrayList<>()).add(toView(s));
            pendingCount++;
        }

        List<Step> steps = new ArrayList<>();
        int totalAskable = 0;
        int totalAnswered = 0;
        int index = 0;
        for (ModelDefs.Section s : def.sections()) {
            Scorer.SectionScore ss = bySection.get(s.key());
            Map<String, Double> qScores = new LinkedHashMap<>();
            if (ss != null) {
                for (Scorer.QuestionScore qs : ss.questions()) {
                    qScores.put(qs.questionKey(), qs.score());
                }
            }
            List<StepQuestion> questions = new ArrayList<>();
            int askable = 0;
            int answered = 0;
            int outstanding = 0;
            for (ModelDefs.Question q : s.questions()) {
                boolean visible = VisibilityEvaluator.visible(q.visibleWhen(), st.scalar());
                boolean mandatory = q.required() || mandatoryKeys.contains(q.key());
                boolean isAnswered = answered(q, st);
                if (visible) {
                    askable++;
                    if (isAnswered) {
                        answered++;
                    }
                    if (mandatory && !isAnswered) {
                        outstanding++;
                    } else if (q.iterative() && q.min() != null
                            && st.iterCounts().getOrDefault(q.key(), 0) < q.min()) {
                        outstanding++;      // a repeating group short of its own minimum
                    }
                }
                questions.add(question(q, st, visible, mandatory, qScores.get(q.key()),
                        pending.getOrDefault(q.key(), List.of())));
            }
            // "Complete" means nothing MANDATORY is outstanding — an unanswered optional
            // question is progress still to make, not a block, so it must not pin the stepper.
            boolean complete = outstanding == 0;
            steps.add(new Step(s.key(), s.label(), s.kind(), index++, s.weight(),
                    askable, answered, outstanding, complete,
                    ss == null ? null : ss.score(), ss == null ? "N/A" : ss.band(), questions));
            totalAskable += askable;
            totalAnswered += answered;
        }
        // Resume point: the first step that still BLOCKS confirmation, else the first with
        // anything left to answer, else the last step (the flow is finished).
        String resume = steps.stream().filter(x -> x.outstandingMandatory() > 0).findFirst()
                .or(() -> steps.stream().filter(x -> x.answered() < x.askable()).findFirst())
                .map(Step::key)
                .orElse(steps.isEmpty() ? null : steps.get(steps.size() - 1).key());

        Rating rating = ratings
                .findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(wf.getApplicationReference())
                .orElse(null);
        double progress = totalAskable == 0 ? 0.0
                : Math.round(totalAnswered * 1000.0 / totalAskable) / 10.0;
        return new QuestionnaireView(wf.getApplicationReference(), wf.getModelKey(), r.version(),
                def.displayName(), wf.getStatus(), steps, steps.size(),
                totalAskable, totalAnswered, progress, resume,
                valid.valid(), valid.errors(), scored.composite(), scored.band(), true,
                rating == null ? null : rating.getFinalGrade(),
                rating == null ? null : rating.getPd(), pendingCount, wf.getConfirmedBy());
    }

    private StepQuestion question(ModelDefs.Question q, AnswerSnapshot.State st, boolean visible,
                                  boolean mandatory, Double score, List<SuggestionView> pending) {
        List<Map<String, Object>> opts = new ArrayList<>();
        if (q.dropdown()) {
            for (ModelDefs.Option o : options.resolve(q)) {
                opts.add(Map.of("label", o.label(), "score", o.score()));
            }
        }
        List<Map<String, Object>> bands = new ArrayList<>();
        if (q.number() && q.scoreBands() != null) {
            for (ModelDefs.ScoreBand b : q.scoreBands()) {
                bands.add(Map.of(b.edge(), b.threshold(), "score", b.score()));
            }
        }
        List<Map<String, Object>> fields = new ArrayList<>();
        if (q.iterative() && q.itemFields() != null) {
            for (ModelDefs.ItemField f : q.itemFields()) {
                fields.add(Map.of("key", f.key(), "type", String.valueOf(f.type()),
                        "label", String.valueOf(f.label())));
            }
        }
        boolean module = q.source() != null && q.source().isModule();
        return new StepQuestion(q.key(), q.type(), q.label(), q.weight(), q.required(), mandatory,
                visible, q.visibleWhen(), module ? q.source().ref() : "STANDALONE",
                q.source() == null ? null : q.source().prompt(),
                q.iterative() ? null : st.scalar().get(q.key()),
                q.iterative() ? null : st.source().get(q.key()),
                q.iterative() ? null : st.rationale().get(q.key()),
                score, opts, q.optionsFromMaster(), bands, q.min(), q.max(), fields,
                q.iterative() ? st.iterItems().getOrDefault(q.key(), List.of()) : List.of(),
                pending);
    }

    private static boolean answered(ModelDefs.Question q, AnswerSnapshot.State st) {
        if (q.iterative()) {
            return st.iterCounts().getOrDefault(q.key(), 0) > 0;
        }
        String v = st.scalar().get(q.key());
        return v != null && !v.isBlank();
    }

    /** Entity → wire view. Shared with the auto-fill service so both surfaces read alike. */
    public static SuggestionView toView(QuestionnaireSuggestion s) {
        return new SuggestionView(s.getId(), s.getQuestionKey(), s.getSectionKey(),
                s.getItemIndex(), s.getItemFieldKey(), s.getSuggestedValue(), s.getConfidence(),
                s.getProvenanceKind(), s.getProvenanceRef(), s.getProvenanceDetail(),
                s.getStatus(), s.isAdvisory(), s.getDecidedBy(), s.getDecisionNote());
    }

    private static void requireActor(String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named human actor is required to answer or gate the questionnaire");
        }
    }
}
