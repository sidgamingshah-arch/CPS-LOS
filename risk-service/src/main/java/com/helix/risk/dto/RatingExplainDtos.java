package com.helix.risk.dto;

import jakarta.validation.constraints.NotBlank;

import java.util.List;

/**
 * DTOs for RATING EXPLAINABILITY and for the risk-entity MANUAL REFERENCE.
 *
 * <p>Every number in an explanation is RECOMPUTED from the rating's persisted
 * {@code scoreBreakdown} and the same grade ladder the rating path used — no model
 * narrates a figure. The optional LLM prose is a separate, clearly-flagged field that
 * sits ON TOP of these figures.</p>
 */
public final class RatingExplainDtos {

    private RatingExplainDtos() {
    }

    /** One scorecard factor's contribution to the score, recomputed from the breakdown. */
    public record FactorContribution(String key, int rank, double value, double score, double weight,
                                     double contribution, double contributionPct) {
    }

    /** One rung of the score→grade ladder actually used to grade this rating. */
    public record GradeStep(String grade, double minScore) {
    }

    /**
     * A factor whose contribution CARRIES the grade across a band boundary: strip its
     * contribution out and the deterministic grade changes.
     */
    public record BoundaryDriver(String key, double contribution, double scoreWithoutFactor,
                                 String gradeWithoutFactor, Integer notchesLost) {
    }

    /** The grade range a single factor can swing, holding every other factor fixed. */
    public record FactorSwing(String key, double weight,
                              double worstCaseScore, String worstCaseGrade,
                              double bestCaseScore, String bestCaseGrade) {
    }

    /** Points to the next grade up / down from the current score on the resolved ladder. */
    public record GradeDistance(String grade, double cutoff, double points) {
    }

    /**
     * The full deterministic explanation of a grade.
     *
     * @param explainsAuthoritativeScore false when the grade of record came from the
     *        qualitative model composite (MODEL_OF_RECORD) rather than the scorecard —
     *        the factor table then explains the quantitative reference, not the grade.
     * @param ladderSource where the score→grade ladder came from: the pack label that graded the
     *        rating, {@code BUILT_IN}, or {@code MASTER_SCALE}.
     * @param ladderMatchesRating false when the ladder that actually graded this rating is no
     *        longer obtainable (its pack has been re-versioned, or config-service is degraded).
     * @param bandAnalysisAvailable true only when the factors graded the deal AND the ladder is
     *        provably the grading one. When false the distances and boundary drivers are WITHHELD
     *        (null / empty) rather than computed on a ladder that did not grade the rating —
     *        right-looking wrong figures are worse than absent ones.
     */
    public record RatingExplanation(String applicationReference, Long ratingId,
                                    String modelGrade, String finalGrade, double pd,
                                    double authoritativeScore, String gradeSource,
                                    String scorecardSource, boolean explainsAuthoritativeScore,
                                    double explainedScore, double recomputedScore,
                                    double reconciliationDelta, double reconciliationTolerance,
                                    boolean reconciles,
                                    List<FactorContribution> factors, List<GradeStep> ladder,
                                    String ladderSource, boolean ladderMatchesRating,
                                    boolean bandAnalysisAvailable,
                                    GradeDistance distanceToUpgrade, GradeDistance distanceToDowngrade,
                                    List<BoundaryDriver> boundaryDrivers, List<FactorSwing> swings,
                                    boolean overridden, int overrideNotches, String reasonCode,
                                    String summary, boolean deterministic) {
    }

    /**
     * Advisory prose over an unchanged explanation. {@code aiDrafted} is false when no
     * external model is configured (the platform default) — the deterministic summary is
     * then returned verbatim and nothing is stamped as an AI output.
     */
    public record RatingNarrative(String applicationReference, boolean aiDrafted, String llmModel,
                                  String narrative, boolean advisory,
                                  String authoritativeGrade, double authoritativePd,
                                  boolean gradeUnchanged, RatingExplanation deterministicBasis) {
    }

    /** Record a manual reference / justification against the deal's rating. */
    public record RecordReferenceRequest(@NotBlank String referenceType,
                                         String referenceLabel,
                                         String referenceValue,
                                         String referenceSource,
                                         String referenceAsOf,
                                         @NotBlank String justification) {
    }

    /** Mandatory reason on withdrawing a reference. */
    public record WithdrawReferenceRequest(String reason) {
    }
}
