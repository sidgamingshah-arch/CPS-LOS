package com.helix.risk.model;

import com.helix.risk.entity.ModelAnswer;
import com.helix.risk.repo.ModelAnswerRepository;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/**
 * The ONE reader that turns persisted {@link ModelAnswer} rows into the flat shapes the
 * deterministic evaluators consume: a scalar {@code questionKey -> value} map for
 * {@link Scorer} / {@link VisibilityEvaluator}, and per-ITERATIVE-question row counts +
 * item lists for {@link ConstraintValidator}.
 *
 * <p>Extracted deliberately: the scoring-model engine and the guided questionnaire both
 * need "what are the answers right now?", and two independent implementations of that
 * mapping would be free to drift — which for a credit-consequential score is a real
 * hazard (the questionnaire's completeness/visibility view would stop agreeing with the
 * engine's own scoring). Read-only: it never writes and never audits.</p>
 *
 * <h2>Machine-proposed rows are a SECOND PROJECTION, not part of the answer set</h2>
 * <p>A {@code source = "AI"}, {@code "HEURISTIC"} or {@code "AUTOSCORING"} row holds a <b>recommendation</b>,
 * not an answer. This reader
 * routes such rows into {@link State#recommended()} and <b>never</b> into
 * {@link State#scalar()} / {@link State#iterCounts()} / {@link State#iterItems()} — the
 * three maps every deterministic evaluator reads. That is the whole guarantee, and it is a
 * property of the DATA FLOW rather than of a check somewhere: there is no code path along
 * which an AI value reaches the scorer, the visibility grammar or the mandatory-question
 * validator, because the map they are handed does not contain it. It is the same structural
 * shape the guided questionnaire gets from keeping its suggestions in their own table
 * ({@code questionnaire_suggestions}), expressed here as two projections of one table —
 * which is what lets the engine render a recommendation beside the slot it is recommended
 * for without that recommendation counting as an answer.</p>
 *
 * <p>A named human ADOPTS a recommendation (ModelEngine {@code adopt}, or simply answering
 * the question), at which point the row is rewritten {@code source = "HUMAN"} with
 * {@code adoptedBy} stamped and it enters {@code scalar} like any other human answer. That
 * human act is the only way an AI recommendation ever reaches a figure.</p>
 */
@Component
public class AnswerSnapshot {

    /** {@link ModelAnswer#getSource()} value marking a row as a genuine model recommendation. */
    public static final String SOURCE_AI = "AI";
    /**
     * {@link ModelAnswer#getSource()} value marking a row as scored by a deterministic Java
     * heuristic ({@link StandaloneScorer}) rather than by a model call. Treated as a
     * RECOMMENDATION exactly like {@link #SOURCE_AI} — see {@link #isRecommendation} — because
     * what makes a value need a human is that no human proposed it, not which kind of machine did.
     */
    public static final String SOURCE_HEURISTIC = "HEURISTIC";
    /** {@link ModelAnswer#getSource()} value marking a row as a named human's own answer. */
    public static final String SOURCE_HUMAN = "HUMAN";
    /** {@link ModelAnswer#getSource()} value marking a row as a module-sourced datapoint. */
    public static final String SOURCE_SYSTEM = "SYSTEM";
    /**
     * {@link ModelAnswer#getSource()} value marking a row as the Auto-scoring module's answer to the
     * question, with its evidence (module step 3a). A RECOMMENDATION exactly like the other two
     * machine provenances; whether a model produced it is the module run's own record.
     */
    public static final String SOURCE_AUTOSCORING = "AUTOSCORING";

    /** {@link ModelAnswer#getRecommendationOrigin()}: the recommendation came from Auto-scoring. */
    public static final String ORIGIN_AUTOSCORING = "AUTOSCORING";
    /** ... from the built-in StandaloneScorer heuristic (the labelled offline fallback). */
    public static final String ORIGIN_BUILT_IN = "BUILT_IN";
    /** A named human answered a DIFFERENT value over an Auto-scoring recommendation. */
    public static final String ORIGIN_AUTOSCORING_OVERRIDDEN = "AUTOSCORING_OVERRIDDEN";

    private final ModelAnswerRepository answers;

    public AnswerSnapshot(ModelAnswerRepository answers) {
        this.answers = answers;
    }

    /**
     * True for the provenance that makes a row a RECOMMENDATION rather than an answer.
     *
     * <p>Both machine provenances qualify, and the distinction between them is deliberately not
     * load-bearing here. {@link #SOURCE_AI} is a model recommendation; {@link #SOURCE_HEURISTIC}
     * is {@link StandaloneScorer}, a deterministic Java function over the deal's own figures with
     * no model call anywhere in it. They differ in what the audit trail must say — claiming a
     * model acted when none did is fabricated evidence, so the heuristic path stamps
     * {@code audit.engine} with {@code modelCall: false} — but they do NOT differ in what the
     * scorer may consume. The reason a machine-proposed value is held out of the answer set is
     * that <em>no human proposed it</em>; a Java heuristic over {@code gradeStrength} is no more a
     * credit judgement someone made than a model's output is. Being deterministic makes it
     * reproducible, not authorised.</p>
     *
     * <p>Widening this one predicate is what gives a heuristic row every governance rule the
     * engine already applies to a model recommendation: it stays out of {@code scalar}, it cannot
     * satisfy a mandatory question, it withholds the composite, it may not overwrite a human
     * answer, and a human writing over it is recorded as an adoption.</p>
     */
    public static boolean isRecommendation(String source) {
        // AUTOSCORING joins the other two by this one predicate, and that is the whole of how an
        // Auto-scoring answer inherits every gate: kept out of `scalar`, the composite withheld,
        // no mandatory question satisfied, no human answer overwritten, answering over it recorded
        // as an adoption, /confirm refused while one is outstanding, the adopter barred from
        // confirming, and RiskService.modelOfRecordInstance refusing the instance.
        return SOURCE_AI.equalsIgnoreCase(source) || SOURCE_HEURISTIC.equalsIgnoreCase(source)
                || SOURCE_AUTOSCORING.equalsIgnoreCase(source);
    }

    /**
     * @param scalar      answered non-iterative questions, {@code questionKey -> value}.
     *                    <b>HUMAN and SYSTEM rows only</b> — see the class javadoc. This is the
     *                    map handed to {@link Scorer}, {@link VisibilityEvaluator} and
     *                    {@link ConstraintValidator}.
     * @param source      where the value in each slot came from (HUMAN | AI | SYSTEM), over ALL
     *                    rows including recommendations, so a renderer can label the slot
     * @param rationale   per-slot rationale for AI / module-sourced values, over ALL rows
     * @param iterCounts  per-ITERATIVE-question row count (recommendations excluded)
     * @param iterItems   per-ITERATIVE-question rows, each a field map plus {@code _index}
     *                    (recommendations excluded)
     * @param recommended unadopted AI recommendations on scalar questions,
     *                    {@code questionKey -> recommended value}. Read by nothing deterministic.
     * @param recommendedKeys every question key carrying an unadopted recommendation, scalar and
     *                    iterative alike — the set the confirm gate refuses on
     * @param disposedBy  the named human who REJECTED the recommendation that was in a slot,
     *                    {@code questionKey -> actor}. Read from value-less rows too, exactly like
     *                    {@code adoptedBy} and for the same reason — a rejected recommendation
     *                    leaves no value but must leave its accountability
     * @param adoptedBy   the named human who adopted an AI recommendation into a slot,
     *                    {@code questionKey -> actor}; absent when the slot was never AI-sourced.
     *                    The ONE map read from value-less rows too, so a key can appear here while
     *                    the question reads unanswered everywhere else — that is a slot a human
     *                    adopted and later emptied, and the stamp outliving the value is the point
     * @param origin      which machine proposed the recommendation a scalar slot holds or held
     *                    (AUTOSCORING | BUILT_IN | AUTOSCORING_OVERRIDDEN), read from value-less rows
     *                    too, like {@code adoptedBy}. Display and audit only; read by nothing
     *                    deterministic
     * @param recommendationRunId the autoscoring_runs row carrying that recommendation's evidence or
     *                    fallback reason, {@code questionKey -> id}; read from value-less rows too
     * @param disposers   EVERY named human who disposed of a machine recommendation in a question's
     *                    slot, whichever way they decided and however many times the slot was
     *                    refilled, {@code questionKey -> actors}: the {@code adoptedBy}, the
     *                    {@code disposedBy} and the {@code priorDisposers} of every row under the key,
     *                    value-less rows included. The set the confirm-time segregation of duties
     *                    bars — see {@link #disposers()}
     */
    public record State(Map<String, String> scalar, Map<String, String> source,
                        Map<String, String> rationale, Map<String, Integer> iterCounts,
                        Map<String, List<Map<String, Object>>> iterItems,
                        Map<String, String> recommended, Set<String> recommendedKeys,
                        Map<String, String> adoptedBy, Map<String, String> disposedBy,
                        Map<String, String> origin, Map<String, Long> recommendationRunId,
                        Map<String, Set<String>> disposers) {

        /**
         * The named humans who DISPOSED of a machine recommendation in each slot — the adopter and
         * the rejecter alike, because the confirm-time segregation of duties treats the two acts
         * identically: each makes that human the maker for a slot a machine spoke to first.
         *
         * <p>A SET per question, never one actor per key. One slot can carry several: a discard
         * leaves the row value-less with {@code disposedBy} stamped, a re-suggest writes a fresh
         * recommendation into that same row, and a second human then adopts it (both stamps on one
         * row) or discards it (the first stamp retired to {@code priorDisposers}). This used to be a
         * {@code Map<String, String>} built as {@code putAll(adoptedBy)} then
         * {@code putAll(disposedBy)}, so a row carrying both stamps kept only the discarder, and the
         * adopter confirmed the composite their own adoption fed — while the model view, publishing
         * both stamps, showed them barred.</p>
         */
        @Override
        public Map<String, Set<String>> disposers() {
            return disposers;
        }

        /** The value sitting in a question's slot, answer or recommendation, for rendering only. */
        public String slotValue(String questionKey) {
            String v = scalar.get(questionKey);
            return v != null ? v : recommended.get(questionKey);
        }

        /** True when this question's slot holds an unadopted AI recommendation. */
        public boolean held(String questionKey) {
            return recommendedKeys.contains(questionKey);
        }
    }

    public State of(Long instanceId) {
        Map<String, String> scalar = new LinkedHashMap<>();
        Map<String, String> source = new LinkedHashMap<>();
        Map<String, String> rationale = new LinkedHashMap<>();
        Map<String, Integer> iterCounts = new LinkedHashMap<>();
        Map<String, List<Map<String, Object>>> iterItems = new LinkedHashMap<>();
        Map<String, String> recommended = new LinkedHashMap<>();
        Set<String> recommendedKeys = new LinkedHashSet<>();
        Map<String, String> adoptedBy = new LinkedHashMap<>();
        Map<String, String> disposedBy = new LinkedHashMap<>();
        Map<String, String> origin = new LinkedHashMap<>();
        Map<String, Long> recommendationRunId = new LinkedHashMap<>();
        Map<String, Set<String>> disposers = new LinkedHashMap<>();

        // group iterative item fields by (questionKey, itemIndex)
        Map<String, TreeMap<Integer, Map<String, Object>>> iter = new LinkedHashMap<>();
        for (ModelAnswer a : answers.findByInstanceIdOrderByIdAsc(instanceId)) {
            // A VALUE-LESS row is an ABSENT answer, not an empty one. Such a row exists only to
            // carry provenance a deletion would destroy: when a named human empties a slot they had
            // adopted an AI recommendation into, or REJECTS the recommendation that was sitting in
            // one, the row stays behind holding `adoptedBy` / `disposedBy`, because those stamps
            // are the whole of the confirm-time segregation of duties and deleting one would hand
            // one actor both halves of the maker-checker pair. It enters NO evaluator
            // input — not scalar, not recommended, not the iterative counts — so "unanswered" is
            // what every deterministic reader sees, and no null is ever put into a value map.
            if (a.getAdoptedBy() != null) adoptedBy.put(a.getQuestionKey(), a.getAdoptedBy());
            if (a.getDisposedBy() != null) disposedBy.put(a.getQuestionKey(), a.getDisposedBy());
            // The SoD set reads every stamp on every row under the key — the current adopter, the
            // current discarder AND every disposer an earlier write retired — and never lets one
            // displace another (see State#disposers).
            addDisposer(disposers, a.getQuestionKey(), a.getAdoptedBy());
            addDisposer(disposers, a.getQuestionKey(), a.getDisposedBy());
            if (a.getPriorDisposers() != null) {
                for (String p : a.getPriorDisposers()) addDisposer(disposers, a.getQuestionKey(), p);
            }
            if (a.getItemIndex() == null && a.getRecommendationOrigin() != null) {
                origin.put(a.getQuestionKey(), a.getRecommendationOrigin());
            }
            if (a.getItemIndex() == null && a.getRecommendationRunId() != null) {
                recommendationRunId.put(a.getQuestionKey(), a.getRecommendationRunId());
            }
            if (a.getValueText() == null || a.getValueText().isBlank()) continue;
            boolean recommendation = isRecommendation(a.getSource());
            if (a.getSource() != null) source.put(a.getQuestionKey(), a.getSource());
            if (a.getRationale() != null) rationale.put(a.getQuestionKey(), a.getRationale());
            if (recommendation) recommendedKeys.add(a.getQuestionKey());
            if (a.getItemIndex() == null) {
                // THE SPLIT: a recommendation never enters the map the evaluators read.
                if (recommendation) {
                    recommended.put(a.getQuestionKey(), a.getValueText());
                } else {
                    scalar.put(a.getQuestionKey(), a.getValueText());
                }
            } else if (!recommendation) {
                iter.computeIfAbsent(a.getQuestionKey(), k -> new TreeMap<>())
                        .computeIfAbsent(a.getItemIndex(), k -> new LinkedHashMap<>())
                        .put(a.getItemFieldKey() == null ? "value" : a.getItemFieldKey(), a.getValueText());
            }
        }
        for (var e : iter.entrySet()) {
            iterCounts.put(e.getKey(), e.getValue().size());
            List<Map<String, Object>> items = new ArrayList<>();
            for (var row : e.getValue().entrySet()) {
                Map<String, Object> item = new LinkedHashMap<>(row.getValue());
                item.put("_index", row.getKey());
                items.add(item);
            }
            iterItems.put(e.getKey(), items);
        }
        return new State(scalar, source, rationale, iterCounts, iterItems,
                recommended, recommendedKeys, adoptedBy, disposedBy, origin, recommendationRunId, disposers);
    }

    /** Adds one named disposer to a question's set; blank is no one, and case never makes two. */
    private static void addDisposer(Map<String, Set<String>> disposers, String questionKey, String actor) {
        if (actor == null || actor.isBlank()) return;
        Set<String> set = disposers.computeIfAbsent(questionKey, k -> new LinkedHashSet<>());
        for (String known : set) {
            if (known.equalsIgnoreCase(actor)) return;
        }
        set.add(actor);
    }
}
