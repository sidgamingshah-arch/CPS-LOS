package com.helix.copilot.dto;

import jakarta.validation.constraints.NotBlank;

import java.util.List;

public final class Dtos {

    private Dtos() {
    }

    public record AskRequest(@NotBlank String question, String reference) {
    }

    /** A grounded source reference for a fact in the answer (PRD §6.3/§6.6). */
    public record Citation(String source, String endpoint, String field) {
    }

    /**
     * A copilot answer. {@code llmDrafted} is the answer text's OWN provenance: {@code true} only
     * when a configured model actually rephrased the grounded facts on THIS call (the rewrite was
     * substituted for the deterministic composition), {@code false} for the deterministic grounded
     * answer and for every refusal / out-of-scope / need-a-reference reply, which return before any
     * model is reachable. It is the same observation the {@code COPILOT_ASK} audit stamp uses, never
     * inferred from configuration. Grounding, citations and the suggested action are unchanged by
     * it either way.
     *
     * <p>{@code promptSafety} (Theme C1–C3) is what the model boundary and the copilot's own guardrails
     * observed on this answer: injection suspected in the grounded facts or the question, the model's rewrite
     * withheld, an egress refusal, and any stated {@code abstention} (missing information, a question that
     * names two cases, a request a policy blocks). Null when there is nothing to report.</p>
     */
    public record CopilotAnswer(
            String persona,
            String role,
            String intent,
            String answer,
            boolean grounded,
            boolean refused,
            String refusalReason,
            String suggestedAction,
            List<Citation> citations,
            List<String> scope,
            boolean llmDrafted,
            java.util.Map<String, Object> promptSafety) {

        /** The pre-C1 shape: nothing for the safety block to report. */
        public CopilotAnswer(String persona, String role, String intent, String answer, boolean grounded,
                             boolean refused, String refusalReason, String suggestedAction, List<Citation> citations,
                             List<String> scope, boolean llmDrafted) {
            this(persona, role, intent, answer, grounded, refused, refusalReason, suggestedAction, citations, scope,
                    llmDrafted, null);
        }
    }
}
