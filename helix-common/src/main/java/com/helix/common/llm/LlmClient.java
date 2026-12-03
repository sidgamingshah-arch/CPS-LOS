package com.helix.common.llm;

/**
 * SPI for an external LLM chat completion. There is exactly one bean: {@link GovernedLlmClient}
 * ({@link LlmConfig}). It resolves the effective configuration per call and returns
 * {@link LlmResult#notConfigured()} on {@code provider: none}, dispatches to {@link HttpLlmClient} for a
 * real provider, and to {@link CassetteLlmClient} for the TEST-ONLY {@code recorded} replay.
 * ({@link NoneLlmClient} is never instantiated.) Callers depend only on this interface and branch on
 * {@link LlmResult#usable()} — so wiring in a real model never changes their grounding, citation,
 * human-gate or refusal behaviour.
 *
 * <p>Implementations MUST be fail-soft: {@code complete} never throws and never blocks
 * beyond the configured timeout; on any error it returns a non-{@code usable} result so
 * the caller falls back to its deterministic path.</p>
 */
public interface LlmClient {

    /** Perform a grounded completion. Never throws; returns a non-usable result on any failure. */
    LlmResult complete(LlmRequest request);

    /** True when the effective provider is not {@code none}. */
    default boolean enabled() {
        return false;
    }
}
