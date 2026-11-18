package com.helix.origination.dto;

import java.util.List;

public final class DocIntelDtos {

    private DocIntelDtos() {
    }

    public record ConfirmRequest(String note) {
    }

    public record RejectRequest(String reason) {
    }

    /** Normalise casual/dictated text into formal LEGAL or PLAIN business language. */
    public record NormaliseRequest(String text, String target) {     // target: LEGAL | PLAIN
    }

    /**
     * {@code llmDrafted} is the run's OWN observation of whether a model produced {@code rewritten}
     * — the same {@code r.usable()} the service's {@code audit.advisory(llmDrafted, ..)} stamp
     * follows. It is published because {@code advisory} is {@code true} on every response and
     * therefore says nothing about model involvement: without this field the screen had no honest
     * way to label the lane, and either over-claimed AI on the shipped {@code provider: none}
     * default or under-claimed DETERMINISTIC on a configured deployment. Both are the same defect.
     */
    public record NormaliseResponse(String target, String original, String rewritten, List<String> notes,
                                    boolean advisory, boolean llmDrafted) {
    }

    public record TranslateRequest(String text, String targetLanguage) {
    }

    /** {@code llmDrafted}: see {@link NormaliseResponse}. False whenever source == target, which
     *  returns the text verbatim without attempting a call at all. */
    public record TranslateResponse(String sourceLanguage, String targetLanguage, String original,
                                    String translated, double confidence, boolean advisory,
                                    boolean llmDrafted) {
    }

    public record DocCheckFinding(String level, String code, String message) {
    }

    /** {@code llmDrafted}: see {@link NormaliseResponse}. True only when the advisory redraft
     *  reworded at least one finding MESSAGE on this run; {@code passed} and every finding's
     *  level/code are deterministic on both branches. */
    public record DocCheckResponse(Long documentId, String classifiedType, boolean passed,
                                   List<DocCheckFinding> findings, boolean advisory,
                                   boolean llmDrafted) {
    }
}
