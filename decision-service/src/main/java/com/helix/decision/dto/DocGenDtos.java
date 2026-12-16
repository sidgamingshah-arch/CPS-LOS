package com.helix.decision.dto;

import java.util.Map;

public final class DocGenDtos {

    private DocGenDtos() {
    }

    public record GenerateRequest(String templateKey, Map<String, Object> variables) {
    }

    /** Add a clause from TNC_MASTER (or a custom inline clause). */
    public record AddClauseRequest(String clauseRef, String tncRecordKey, String customTitle, String customText,
                                   Integer position) {
    }

    public record EditClauseRequest(String text) {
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
