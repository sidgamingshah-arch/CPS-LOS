package com.helix.common.llm;

import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/**
 * Wires the single governed {@link LlmClient} for every service (picked up via helix-common's
 * {@code com.helix} component scan). {@link GovernedLlmClient} is that one bean: it resolves the
 * EFFECTIVE config at call time ({@link LlmConfigClient} = boot {@code helix.llm.*} overlaid by the
 * admin-editable {@code LLM_CONFIG} master), dispatches to a real {@link HttpLlmClient} when a
 * provider is configured (else returns {@link LlmResult#notConfigured()} — the byte-identical
 * {@code provider=none} default), and records per-call token usage ({@link LlmUsageRecorder}).
 *
 * <p>So a provider can be switched on/off from the LLM-configuration admin screen at runtime, and
 * every call is metered — without changing any caller: they still depend only on {@link LlmClient}
 * and branch on {@link LlmResult#usable()}.</p>
 */
@Configuration
@EnableConfigurationProperties(LlmProperties.class)
public class LlmConfig {

    /**
     * {@code helix.llm.safety.withhold-unsafe-answers} (default true, boot-only): a model answer the boundary
     * screens as unsafe (an override / role-change / exfiltration directive, an echo of the case data's
     * approval / figure / status directive, a web address the data does not contain) is withheld and the
     * capability falls back to its deterministic output. False only flags it (Theme C1).
     */
    @Bean
    public LlmClient llmClient(LlmConfigClient configClient, LlmUsageRecorder usageRecorder,
                               LlmEgressPolicy egressPolicy,
                               org.springframework.beans.factory.ObjectProvider<com.helix.common.audit.AuditService> audit,
                               @org.springframework.beans.factory.annotation.Value(
                                       "${helix.llm.safety.withhold-unsafe-answers:true}") boolean withholdUnsafeAnswers) {
        return new GovernedLlmClient(configClient, usageRecorder, egressPolicy, audit, withholdUnsafeAnswers);
    }
}
