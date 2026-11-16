package com.helix.risk.dto;

import java.util.List;
import java.util.Map;

public class ModelDtos {

    /** One answer to submit. {@code itemIndex}/{@code itemFieldKey} only for ITERATIVE questions. */
    public record AnswerInput(String questionKey, Integer itemIndex, String itemFieldKey, String value) {
    }

    public record AnswerRequest(List<AnswerInput> answers) {
    }

    /**
     * Which outstanding AI recommendations a named human is taking ownership of. An empty or
     * absent {@code questionKeys} means every outstanding one.
     */
    public record AdoptRequest(List<String> questionKeys) {
    }

    /**
     * Which outstanding AI recommendations a named human is rejecting, and why. The reason is
     * mandatory — a rejected AI value leaves no answer behind, so the trail must say why.
     */
    public record DiscardRequest(List<String> questionKeys, String reason) {
    }

    /**
     * The full render of a model instance for a deal: the resolved definition
     * (with resolved options + computed visibility + current answers + per-question
     * scores), the section/overall composite + band, the constraint validation,
     * and the authoritative grade (read-only — the model never moves it, except on the
     * explicitly opted-in {@code ratingModelOfRecord} path, which requires a CONFIRMED
     * instance and therefore an answer set with no AI-sourced value left in it).
     *
     * @param compositeScore  the deterministic weighted composite; 0 when {@code compositeHeld}
     * @param compositeBand   its band, or {@code HELD} / {@code N/A} when not computed
     * @param compositeHeld   true when the composite was WITHHELD because an AI recommendation is
     *                        still unadopted — distinct from a genuine composite of zero, which
     *                        the band and this flag together keep readable
     * @param heldQuestions   the scored, visible questions whose unadopted recommendation held it
     * @param outstandingRecommendations EVERY question still carrying an unadopted recommendation,
     *                        hidden and dropped keys included. A superset of {@code heldQuestions}
     *                        (which is only what holds the COMPOSITE) and exactly the set a named
     *                        human has to adopt or discard before the model can be confirmed, so a
     *                        screen offering those actions must drive them from THIS list
     * @param ratingModelOfRecord whether this definition's composite, once CONFIRMED, becomes the
     *                        authoritative grade — i.e. whether this screen is advisory or of record
     */
    public record ModelView(String applicationReference, String modelKey, int modelVersion,
                            String displayName, String status,
                            double compositeScore, String compositeBand, boolean advisory,
                            boolean valid, int answeredCount, List<String> errors,
                            List<Map<String, Object>> sections,
                            String authoritativeGrade, boolean gradeUnchanged,
                            String confirmedBy,
                            boolean compositeHeld, List<String> heldQuestions,
                            List<String> outstandingRecommendations,
                            boolean ratingModelOfRecord) {
    }
}
