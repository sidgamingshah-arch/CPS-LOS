package com.helix.risk.dto;

import com.helix.risk.dto.ModelDtos.AnswerInput;

import java.util.List;
import java.util.Map;

/**
 * DTOs for the GUIDED DYNAMIC QUESTIONNAIRE — the stepped answering experience over a
 * resolved {@code MODEL_DEFINITION} — and for the ETB advisory auto-fill that proposes
 * (never writes) answers for a borrower the platform already knows.
 *
 * <p>Records throughout (project convention). The acting identity always comes from the
 * {@code X-Actor} header, never a body field.</p>
 */
public final class QuestionnaireDtos {

    private QuestionnaireDtos() {
    }

    /**
     * One question as the guided flow presents it. {@code askable} is the authority on
     * whether it may be answered at all: a question hidden by the definition's own
     * {@code visibleWhen} rule is not askable, and the server REFUSES an answer for it.
     */
    public record StepQuestion(String key, String type, String label, double weight,
                               boolean required, boolean mandatory, boolean askable,
                               String visibleWhen, String source, String prompt,
                               String answer, String answerSource, String rationale, Double score,
                               List<Map<String, Object>> options, String optionsFromMaster,
                               List<Map<String, Object>> scoreBands, Integer min, Integer max,
                               List<Map<String, Object>> itemFields, List<Map<String, Object>> items,
                               List<SuggestionView> suggestions) {
    }

    /**
     * One step of the flow — a section of the definition. {@code outstandingMandatory}
     * drives the "what still blocks me?" nudge and {@code complete} drives the stepper.
     */
    public record Step(String key, String label, String kind, int index, double weight,
                       int askable, int answered, int outstandingMandatory, boolean complete,
                       Double sectionScore, String sectionBand, List<StepQuestion> questions) {
    }

    /**
     * The whole guided flow for one deal: the resolved model, the steps, live progress,
     * the resume point, the server-side constraint verdict, the ADVISORY composite, and a
     * read-only echo of the authoritative grade the questionnaire never writes to.
     *
     * <p>Deliberately carries NO {@code gradeUnchanged} flag. A single read has no before/after
     * to compare, so such a field could only ever be a hard-coded {@code true} — an assertion
     * that proves nothing while looking like a check. The genuinely-computed one lives on
     * {@link AutofillResult}, which does have both sides of an advisory run to compare.</p>
     */
    public record QuestionnaireView(String applicationReference, String modelKey, int modelVersion,
                                    String displayName, String status,
                                    List<Step> steps, int stepCount,
                                    int totalAskable, int totalAnswered, double progressPct,
                                    String resumeStepKey,
                                    boolean valid, List<String> errors,
                                    double compositeScore, String compositeBand, boolean advisory,
                                    String authoritativeGrade, Double authoritativePd,
                                    int pendingSuggestions, String confirmedBy) {
    }

    /** Answers submitted for ONE step. Persisted immediately — the flow is resumable. */
    public record StepAnswerRequest(List<AnswerInput> answers) {
    }

    /** One advisory suggestion, with the provenance of the evidence behind it. */
    public record SuggestionView(Long id, String questionKey, String sectionKey,
                                 Integer itemIndex, String itemFieldKey,
                                 String suggestedValue, double confidence,
                                 String provenanceKind, String provenanceRef, String provenanceDetail,
                                 String status, boolean advisory,
                                 String decidedBy, String decisionNote) {
    }

    /**
     * The outcome of an auto-fill run. {@code compositeScoreBefore == compositeScoreAfter}
     * and {@code gradeUnchanged} are the run's own proof that nothing authoritative moved:
     * suggestions live in their own advisory table and are invisible to the scorer until a
     * named human confirms one.
     */
    public record AutofillResult(String applicationReference, boolean existingToBank,
                                 int priorApplications, int suggested, int skipped,
                                 List<String> evidence, List<String> notes,
                                 List<SuggestionView> suggestions,
                                 String authoritativeGrade, Double authoritativePd,
                                 boolean gradeUnchanged, boolean advisory,
                                 double compositeScoreBefore, double compositeScoreAfter) {
    }

    /** Confirm a specific set of suggestions; empty/absent {@code ids} means every SUGGESTED row. */
    public record ConfirmSuggestionsRequest(List<Long> ids) {
    }

    /** Mandatory reason on rejecting a suggestion (blank is refused 400 by the service). */
    public record RejectSuggestionRequest(String reason) {
    }
}
