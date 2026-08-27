package com.helix.decision.dto;

import java.util.Map;

/** Request DTOs for the document version chain + per-stage notification surfaces (R9-G). */
public final class DocVersionDtos {

    private DocVersionDtos() {
    }

    /**
     * Generate a pre-populated document and append it as the next version of its chain.
     *
     * @param templateKey     DOC_TEMPLATE_MASTER recordKey (case-insensitive; the canonical key
     *                        identifies the chain)
     * @param variables       optional caller overrides; they win over pre-population, which is why
     *                        the version records both the vars and the untouched field ledger
     * @param supersedeReason MANDATORY when the current version is confirm-LOCKED — the named
     *                        human's stated reason for overriding a completed sign-off. Ignored
     *                        when nothing is locked.
     */
    public record CommitVersionRequest(String templateKey, Map<String, Object> variables,
                                       String supersedeReason) {
    }

    /** Record a lifecycle-stage transition and fire the stage's bound EMAIL_TEMPLATE. */
    public record StageTransitionRequest(String stage, String note) {
    }
}
