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

    @Column(length = 60)
    private String actor;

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
    public String getActor() { return actor; }
    public void setActor(String actor) { this.actor = actor; }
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
    public Instant getOccurredAt() { return occurredAt; }
    public void setOccurredAt(Instant occurredAt) { this.occurredAt = occurredAt; }
}
