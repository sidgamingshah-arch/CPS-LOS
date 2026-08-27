package com.helix.risk.api;

import com.helix.risk.dto.QuestionnaireDtos.AutofillResult;
import com.helix.risk.dto.QuestionnaireDtos.ConfirmSuggestionsRequest;
import com.helix.risk.dto.QuestionnaireDtos.QuestionnaireView;
import com.helix.risk.dto.QuestionnaireDtos.RejectSuggestionRequest;
import com.helix.risk.dto.QuestionnaireDtos.StepAnswerRequest;
import com.helix.risk.dto.QuestionnaireDtos.SuggestionView;
import com.helix.risk.service.QuestionnaireAutofillService;
import com.helix.risk.service.QuestionnaireService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Guided dynamic questionnaire API — the stepped answering experience over the deal's
 * resolved {@code MODEL_DEFINITION}, plus the ADVISORY ETB auto-fill and its human gate.
 *
 * <p>Governance boundary, visible in the routes themselves: the read / step-answer /
 * confirm paths carry NO AI gate — they work identically with every AI capability
 * switched off. Only {@code /autofill} is governed (403 when the {@code model-scoring}
 * capability is disabled), and its output is advisory until a named human confirms it.</p>
 */
@RestController
@RequestMapping("/api/risk")
public class QuestionnaireController {

    private final QuestionnaireService questionnaire;
    private final QuestionnaireAutofillService autofill;

    public QuestionnaireController(QuestionnaireService questionnaire,
                                   QuestionnaireAutofillService autofill) {
        this.questionnaire = questionnaire;
        this.autofill = autofill;
    }

    // ---- the guided flow (no AI gate: always available to a human) ----

    @GetMapping("/{reference}/questionnaire")
    public QuestionnaireView view(@PathVariable String reference) {
        return questionnaire.view(reference);
    }

    @PostMapping("/{reference}/questionnaire/steps/{sectionKey}")
    public QuestionnaireView answerStep(@PathVariable String reference,
                                        @PathVariable String sectionKey,
                                        @RequestBody StepAnswerRequest req,
                                        @RequestHeader(value = "X-Actor", defaultValue = "risk.analyst")
                                        String actor) {
        return questionnaire.answerStep(reference, sectionKey, req == null ? null : req.answers(), actor);
    }

    /** The human gate: enforces the definition's mandatory / min / max constraints server-side. */
    @PostMapping("/{reference}/questionnaire/confirm")
    public QuestionnaireView confirm(@PathVariable String reference,
                                     @RequestHeader("X-Actor") String actor) {
        return questionnaire.confirm(reference, actor);
    }

    // ---- advisory ETB auto-fill (governed) + its human gate ----

    @PostMapping("/{reference}/questionnaire/autofill")
    public AutofillResult autofill(@PathVariable String reference,
                                   @RequestHeader(value = "X-Actor", defaultValue = "risk.analyst")
                                   String actor) {
        return autofill.autofill(reference, actor);
    }

    @GetMapping("/{reference}/questionnaire/suggestions")
    public List<SuggestionView> suggestions(@PathVariable String reference) {
        return questionnaire.listSuggestions(reference);
    }

    @PostMapping("/{reference}/questionnaire/suggestions/{id}/confirm")
    public QuestionnaireView confirmSuggestion(@PathVariable String reference,
                                               @PathVariable Long id,
                                               @RequestHeader("X-Actor") String actor) {
        return questionnaire.confirmSuggestion(reference, id, actor);
    }

    @PostMapping("/{reference}/questionnaire/suggestions/{id}/reject")
    public QuestionnaireView rejectSuggestion(@PathVariable String reference,
                                              @PathVariable Long id,
                                              @RequestBody(required = false) RejectSuggestionRequest req,
                                              @RequestHeader("X-Actor") String actor) {
        return questionnaire.rejectSuggestion(reference, id, req == null ? null : req.reason(), actor);
    }

    /** Confirm a named set of suggestions, or every outstanding one when no ids are given. */
    @PostMapping("/{reference}/questionnaire/suggestions/confirm")
    public QuestionnaireView confirmSuggestions(@PathVariable String reference,
                                                @RequestBody(required = false)
                                                ConfirmSuggestionsRequest req,
                                                @RequestHeader("X-Actor") String actor) {
        return questionnaire.confirmSuggestions(reference, req == null ? null : req.ids(), actor);
    }
}
