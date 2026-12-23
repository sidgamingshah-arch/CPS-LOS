package com.helix.decision.dto;

import java.util.Map;

public final class DocGenDtos {

    private DocGenDtos() {
    }

    public record GenerateRequest(String templateKey, Map<String, Object> variables) {
    }

    /**
     * Add a clause from TNC_MASTER (or a custom inline clause). Theme O: on a bilingual document a custom clause may carry
     * its second-language counterpart, {@code customTexts: {<lang>: {title, text}}}; it never reaches a model.
     */
    public record AddClauseRequest(String clauseRef, String tncRecordKey, String customTitle, String customText,
                                   Integer position, Map<String, Object> customTexts) {
    }

    /**
     * Edit a clause's text. Theme O: {@code language} absent edits the English text (and marks a bilingual document's
     * counterpart stale); a second language the document carries edits that column ({@code title} optional, required
     * when the clause has no counterpart yet).
     */
    public record EditClauseRequest(String text, String language, String title) {
    }

    public record ConfirmRequest(String comment) {
    }

    /**
     * Withdrawal of a generated document. The {@code reason} is MANDATORY once the document is
     * confirm-locked (CONFIRMED / ISSUED) — see
     * {@link com.helix.decision.service.DocGenService#withdraw} — and optional on a DRAFT, which
     * has no human sign-off to unwind.
     */
    public record WithdrawRequest(String reason) {
    }
}
