package com.helix.common.llm;

/**
 * A single grounded chat completion request. The {@code systemPrompt} carries the
 * capability's governance instruction (advisory, do not invent figures, …); the
 * {@code userPrompt} carries the deterministically-retrieved facts the model must
 * summarise. {@code modelOverride} / {@code maxTokens} / {@code temperature} are
 * optional per-call overrides; when null the {@link LlmProperties} defaults apply.
 */
public record LlmRequest(
        String capability,
        String systemPrompt,
        String userPrompt,
        String modelOverride,
        Integer maxTokens,
        Double temperature,
        String subjectRef) {

    /** Backward-compatible 6-arg constructor (subjectRef null) — preserves existing call sites. */
    public LlmRequest(String capability, String systemPrompt, String userPrompt,
                      String modelOverride, Integer maxTokens, Double temperature) {
        this(capability, systemPrompt, userPrompt, modelOverride, maxTokens, temperature, null);
    }

    /** Convenience factory for the common case (defaults for model / tokens / temperature). */
    public static LlmRequest of(String capability, String systemPrompt, String userPrompt) {
        return new LlmRequest(capability, systemPrompt, userPrompt, null, null, null, null);
    }

    /** Same, tagged with the task/subject it serves (e.g. a deal reference) for per-task usage attribution. */
    public static LlmRequest of(String capability, String systemPrompt, String userPrompt, String subjectRef) {
        return new LlmRequest(capability, systemPrompt, userPrompt, null, null, null, subjectRef);
    }

    /** Return a copy tagged with the given task/subject reference. */
    public LlmRequest withSubject(String ref) {
        return new LlmRequest(capability, systemPrompt, userPrompt, modelOverride, maxTokens, temperature, ref);
    }
}
