package com.helix.risk.model;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Deterministic weighted-composite scorer. Per scored+visible+answered question:
 * a 0-100 score (the chosen DROPDOWN option's score, or the first matching NUMBER
 * band). Per section: weighted mean of its scored questions. Overall: weighted
 * mean of sections that scored. Bands from the definition. No AI — given the
 * answers, the figure is fully reproducible.
 *
 * <h2>Provenance is an input, not a label</h2>
 * <p>{@link #score} takes the whole {@link AnswerSnapshot.State}, never a bare value map.
 * That is deliberate and is the point: a caller cannot hand this scorer a set of values
 * whose provenance it does not also know. Two things follow.</p>
 * <ol>
 *   <li>An AI-sourced value is not in {@link AnswerSnapshot.State#scalar()} at all, so it
 *       contributes nothing — there is no path from a recommendation to a question score.</li>
 *   <li>While any <b>scored, visible</b> question still carries an unadopted recommendation,
 *       the <b>composite is HELD</b>: {@code composite = 0} and {@code band = }
 *       {@value #BAND_HELD}, with the held keys named on the result. Scoring the remaining
 *       questions and publishing the mean would be a partial figure wearing a complete
 *       figure's clothes — and that figure can become the authoritative grade when the
 *       definition is the rating model of record. So it is withheld rather than guessed, and
 *       the holding is stated rather than inferred from a zero.</li>
 * </ol>
 * <p>(1) alone keeps the recommendation out of the arithmetic; (2) is what makes
 * {@code RiskService.modelOfRecordInstance} — which requires a composite greater than zero —
 * structurally unreachable for an instance that still carries one.</p>
 */
public final class Scorer {

    /** Band of a composite that was not computed because recommendations are outstanding. */
    public static final String BAND_HELD = "HELD";
    /** Band of a composite/section with nothing scorable in it at all. */
    public static final String BAND_NOT_SCORED = "N/A";

    private Scorer() { }

    /**
     * @param score null when the question is not scored, not answered, or HELD
     * @param held  true when the slot carries an unadopted AI recommendation, so the question
     *              is deliberately not scored — distinct from "answered but unscorable"
     */
    public record QuestionScore(String questionKey, Double score, boolean held) { }

    public record SectionScore(String sectionKey, double score, String band,
                               List<QuestionScore> questions, boolean held) { }

    /**
     * @param composite      the weighted composite, or 0 when {@code held} / nothing scored
     * @param band           the composite's band, {@value #BAND_HELD} or {@value #BAND_NOT_SCORED}
     * @param held           true when the composite was withheld rather than computed
     * @param heldQuestions  the scored, visible questions whose unadopted recommendation held it
     */
    public record Result(double composite, String band, List<SectionScore> sections,
                         boolean held, List<String> heldQuestions) { }

    /**
     * Scores a definition against a snapshot. The snapshot — not a bare map — is the argument
     * precisely so that the provenance of every value travels with it (see the class javadoc).
     */
    public static Result score(ModelDefs.Def def, AnswerSnapshot.State state,
                               java.util.function.Function<ModelDefs.Question, List<ModelDefs.Option>> options) {
        Map<String, String> answers = state.scalar();
        List<SectionScore> sectionScores = new java.util.ArrayList<>();
        List<String> heldQuestions = new java.util.ArrayList<>();
        double overallWeighted = 0, overallWeight = 0;
        for (ModelDefs.Section s : def.sections()) {
            List<QuestionScore> qScores = new java.util.ArrayList<>();
            double secWeighted = 0, secWeight = 0;
            boolean secHeld = false;
            for (ModelDefs.Question q : s.questions()) {
                if (!VisibilityEvaluator.visible(q.visibleWhen(), answers)) continue;
                // A slot holding an unadopted recommendation is NOT scored. The value is not in
                // `answers` either, so this branch only names what is already arithmetically
                // absent — and names it, so the view can say HELD instead of showing a bare null.
                if (state.held(q.key())) {
                    qScores.add(new QuestionScore(q.key(), null, true));
                    if (q.scored() && q.weight() > 0) {
                        secHeld = true;
                        heldQuestions.add(q.key());
                    }
                    continue;
                }
                Double qs = questionScore(q, answers.get(q.key()), options);
                qScores.add(new QuestionScore(q.key(), qs, false));
                if (qs != null && q.scored() && q.weight() > 0) {
                    secWeighted += qs * q.weight();
                    secWeight += q.weight();
                }
            }
            double secScore = secWeight > 0 ? round1(secWeighted / secWeight) : 0.0;
            String secBand = secWeight > 0 ? ModelDefs.bandFor(secScore, def.bands()) : BAND_NOT_SCORED;
            sectionScores.add(new SectionScore(s.key(), secScore, secBand, qScores, secHeld));
            if (secWeight > 0 && s.weight() > 0) {
                overallWeighted += secScore * s.weight();
                overallWeight += s.weight();
            }
        }
        boolean held = !heldQuestions.isEmpty();
        if (held) {
            return new Result(0.0, BAND_HELD, sectionScores, true, List.copyOf(heldQuestions));
        }
        double composite = overallWeight > 0 ? round1(overallWeighted / overallWeight) : 0.0;
        String band = overallWeight > 0 ? ModelDefs.bandFor(composite, def.bands()) : BAND_NOT_SCORED;
        return new Result(composite, band, sectionScores, false, List.of());
    }

    /** Null when the question is not scored or not answered. */
    public static Double questionScore(ModelDefs.Question q, String answer,
                                       java.util.function.Function<ModelDefs.Question, List<ModelDefs.Option>> options) {
        if (answer == null || answer.isBlank() || !q.scored()) return null;
        if (q.dropdown()) {
            for (ModelDefs.Option o : options.apply(q)) {
                if (o.label().equalsIgnoreCase(answer)) return o.score();
            }
            return null;   // answer not among the resolved options
        }
        if (q.number()) {
            double v;
            try { v = Double.parseDouble(answer); } catch (Exception e) { return null; }
            for (ModelDefs.ScoreBand b : q.scoreBands()) {
                if ("max".equals(b.edge()) && v <= b.threshold()) return b.score();
                if ("min".equals(b.edge()) && v >= b.threshold()) return b.score();
            }
            return null;
        }
        return null;
    }

    public static Map<String, Object> toMap(Result r) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("composite", r.composite());
        m.put("band", r.band());
        m.put("held", r.held());
        m.put("heldQuestions", r.heldQuestions());
        return m;
    }

    private static double round1(double v) { return Math.round(v * 10.0) / 10.0; }
}
