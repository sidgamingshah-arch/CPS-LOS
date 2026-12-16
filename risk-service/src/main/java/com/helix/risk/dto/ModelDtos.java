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
     * @param autoscoring     the latest Auto-scoring run on this instance (module step 3a): its status,
     *                        module case/run, whether the MODULE's run called a model, how many mapped
     *                        questions it answered and how many of those a model produced
     *                        ({@code recommendationsFromModel}), the built-in fallbacks and their
     *                        reasons — or null when no Auto-scoring map was ever in play here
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
                            boolean ratingModelOfRecord,
                            Map<String, Object> autoscoring) {
    }

    /**
     * Whether the Auto-scoring module can answer right now, for the screen's status chip.
     *
     * @param available         reachable, in CPS embedded mode, and advertising the answers endpoint
     * @param answerable        available and with an assessment client wired
     * @param primaryPath       AUTOSCORING when available, else BUILT_IN_FALLBACK
     * @param assessmentClient  the client the module has wired (e.g. its scripted fixture)
     * @param clientCallsAModel whether that client reaches a model at all (null when not reported) —
     *                          what any one run did is that run's own record
     */
    public record AutoscoringStatus(String module, boolean available, boolean answerable, String primaryPath,
                                    String assessmentClient, Boolean clientCallsAModel, String message) {
    }

    /**
     * One {@code autoscoring_runs} row: the frozen snapshot as stored ({@code snapshot}, the exact
     * string {@code snapshotSha256} hashes) and parsed ({@code snapshotView}).
     */
    public record AutoscoringRunView(Long id, String applicationReference, Long instanceId, String modelKey,
                                     int modelVersion, String mapRecordKey, Integer mapVersion,
                                     String mapJurisdiction, String moduleModelCode, String moduleCaseId,
                                     String moduleAssessmentRunId, String moduleExtractionRunId,
                                     String assessmentClient, boolean modelCalled, boolean replayed,
                                     String status, String fallbackReason, String packageSha256,
                                     String snapshot, String snapshotSha256, Map<String, Object> snapshotView,
                                     int answeredCount, int fallbackCount, int recommendationsFromModel,
                                     String requestedBy, boolean advisory, java.time.Instant createdAt) {
    }
}
