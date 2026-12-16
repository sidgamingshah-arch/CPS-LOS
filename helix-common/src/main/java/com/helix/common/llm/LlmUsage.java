package com.helix.common.llm;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import org.hibernate.annotations.CreationTimestamp;

import java.time.Instant;

/**
 * Append-only record of a single LLM capability call — the token-usage ledger. Every AI capability
 * ("agent") funnels through {@code LlmClient.complete(...)}; the governed client writes one row here
 * per call, so usage is captured for EVERY task performed, whether a real provider answered (with
 * token counts) or the platform fell back deterministically (configured=false, zero tokens). One
 * {@code llm_usage} table per service (like {@code audit_events}); aggregated per capability/subject.
 *
 * <p>Descriptive telemetry only — never an authoritative figure and never on the request's critical
 * path (the write is fail-soft; a logging failure never breaks the capability).</p>
 */
@Entity
@Table(name = "llm_usage", indexes = {
        @Index(name = "idx_llm_usage_cap", columnList = "capability"),
        @Index(name = "idx_llm_usage_subject", columnList = "subjectRef"),
        @Index(name = "idx_llm_usage_at", columnList = "occurredAt")
})
public class LlmUsage {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(length = 40)
    private String service;

    @Column(length = 60)
    private String capability;

    private String subjectRef;

    @Column(length = 20)
    private String provider;

    private String model;

    private int promptTokens;
    private int completionTokens;
    private int totalTokens;

    private boolean configured;
    private boolean success;
    private long latencyMs;

    @Column(length = 200)
    private String error;

    /**
     * What the boundary made of the call (Theme C1–C3): {@code ANSWERED}, {@code ABSTAINED} (the model answered
     * with the abstention protocol — a safe outcome, never a figure), {@code QUARANTINED} (the answer was
     * withheld), {@code EGRESS_REFUSED} (the host is not approved; nothing was sent), {@code FAILED},
     * {@code NOT_CONFIGURED}. Null on a row written before the column existed.
     */
    @Column(length = 24)
    private String outcome;

    /** {@link LlmSafety#ledgerFlags()}: injection signals in / out, abstention, egress; null when none. */
    @Column(length = 200)
    private String safetyFlags;

    /**
     * Theme C4: whether a request was sent to a provider (or a cassette replayed) on this row. {@code false} for
     * provider {@code none}, a fenced replay, an egress refusal and an abstention the platform decided WITHOUT a
     * model call ({@link LlmUsageRecorder#recordAbstention}); null on a row written before the column existed.
     */
    private Boolean modelCall;

    /**
     * Theme C4: the operator's label for the model that answered ({@code helix.llm.model-label} / the
     * {@code LLM_CONFIG} master's {@code modelLabel}; a replay's cassette label). The governed price master
     * ({@code LLM_PRICE}) is keyed by provider + this label, never by the provider's model identifier. Null when no
     * label is declared (the call's cost is then not stated).
     */
    @Column(length = 80)
    private String modelLabel;

    /** Theme C4: the abstention's kind ({@link Abstention#KINDS}) when the outcome is ABSTAINED; null otherwise. */
    @Column(length = 40)
    private String abstentionKind;

    /**
     * Theme C4: the confidence the capability reported for the output this call produced
     * ({@link LlmClient#reportConfidence}); null when the capability states none.
     */
    private Double confidence;

    @CreationTimestamp
    @Column(updatable = false)
    private Instant occurredAt;

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }
    public String getService() { return service; }
    public void setService(String service) { this.service = service; }
    public String getCapability() { return capability; }
    public void setCapability(String capability) { this.capability = capability; }
    public String getSubjectRef() { return subjectRef; }
    public void setSubjectRef(String subjectRef) { this.subjectRef = subjectRef; }
    public String getProvider() { return provider; }
    public void setProvider(String provider) { this.provider = provider; }
    public String getModel() { return model; }
    public void setModel(String model) { this.model = model; }
    public int getPromptTokens() { return promptTokens; }
    public void setPromptTokens(int promptTokens) { this.promptTokens = promptTokens; }
    public int getCompletionTokens() { return completionTokens; }
    public void setCompletionTokens(int completionTokens) { this.completionTokens = completionTokens; }
    public int getTotalTokens() { return totalTokens; }
    public void setTotalTokens(int totalTokens) { this.totalTokens = totalTokens; }
    public boolean isConfigured() { return configured; }
    public void setConfigured(boolean configured) { this.configured = configured; }
    public boolean isSuccess() { return success; }
    public void setSuccess(boolean success) { this.success = success; }
    public long getLatencyMs() { return latencyMs; }
    public void setLatencyMs(long latencyMs) { this.latencyMs = latencyMs; }
    public String getError() { return error; }
    public void setError(String error) { this.error = error; }
    public String getOutcome() { return outcome; }
    public void setOutcome(String outcome) { this.outcome = outcome; }
    public String getSafetyFlags() { return safetyFlags; }
    public void setSafetyFlags(String safetyFlags) { this.safetyFlags = safetyFlags; }
    public Boolean getModelCall() { return modelCall; }
    public void setModelCall(Boolean modelCall) { this.modelCall = modelCall; }
    public String getModelLabel() { return modelLabel; }
    public void setModelLabel(String modelLabel) { this.modelLabel = modelLabel; }
    public String getAbstentionKind() { return abstentionKind; }
    public void setAbstentionKind(String abstentionKind) { this.abstentionKind = abstentionKind; }
    public Double getConfidence() { return confidence; }
    public void setConfidence(Double confidence) { this.confidence = confidence; }
    public Instant getOccurredAt() { return occurredAt; }
    public void setOccurredAt(Instant occurredAt) { this.occurredAt = occurredAt; }
}
