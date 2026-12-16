package com.helix.common.llm;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/**
 * Writes one {@link LlmUsage} row per LLM capability call. FAIL-SOFT by contract: a logging failure
 * is swallowed (warn-logged) and never propagates, so token accounting can never break a capability
 * or a business transaction. Joins the caller's transaction when there is one (no REQUIRES_NEW — the
 * SQLite single-writer pool would deadlock), otherwise the save auto-commits on its own.
 */
@Service
public class LlmUsageRecorder {

    private static final Logger log = LoggerFactory.getLogger(LlmUsageRecorder.class);

    private final LlmUsageRepository repo;
    private final String service;

    public LlmUsageRecorder(LlmUsageRepository repo,
                            @Value("${spring.application.name:unknown}") String service) {
        this.repo = repo;
        this.service = service;
    }

    /**
     * The last row written on this thread, so the capability that made the call can attach the confidence it
     * reports for the output ({@link #reportConfidence}). Calls are synchronous on the request thread; the row is
     * forgotten once annotated or replaced by the next call.
     */
    private static final ThreadLocal<LlmUsage> LAST = new ThreadLocal<>();

    public void record(LlmRequest request, LlmResult result, String provider, long latencyMs) {
        record(request, result, provider, latencyMs, null, null);
    }

    /**
     * One row per call. {@code modelLabel}: the operator's label for the model (the price master's key with the
     * provider), null when none is declared. {@code modelCall}: whether a request was sent to a provider or a
     * cassette replayed (null = not stated by the caller).
     */
    public void record(LlmRequest request, LlmResult result, String provider, long latencyMs,
                       String modelLabel, Boolean modelCall) {
        try {
            LlmUsage u = new LlmUsage();
            u.setService(service);
            u.setCapability(request == null ? null : request.capability());
            u.setSubjectRef(request == null ? null : request.subjectRef());
            u.setProvider(provider);
            u.setLatencyMs(latencyMs);
            u.setModelLabel(trim(modelLabel, 80));
            u.setModelCall(modelCall);
            if (result != null) {
                u.setModel(result.model());
                u.setConfigured(result.configured());
                u.setSuccess(result.usable());
                u.setError(trim(result.error()));
                u.setOutcome(outcome(result));
                u.setSafetyFlags(result.safetyOrNone().ledgerFlags());
                Abstention a = result.safetyOrNone().abstention();
                if (a != null && "ABSTAINED".equals(u.getOutcome())) {
                    u.setAbstentionKind(a.kind());
                }
                LlmResult.TokenUsage t = result.usage();
                if (t != null) {
                    u.setPromptTokens(t.promptTokens());
                    u.setCompletionTokens(t.completionTokens());
                    u.setTotalTokens(t.totalTokens());
                }
            }
            LAST.set(repo.save(u));
        } catch (Exception e) {
            LAST.remove();
            log.warn("LLM usage logging failed (capability={}): {}",
                    request == null ? "?" : request.capability(), e.getMessage());
        }
    }

    /**
     * Theme C4: an abstention the capability decided WITHOUT a model call — outcome {@code ABSTAINED},
     * {@code modelCall=false}, configured false, zero tokens and latency, the abstention's kind, and the safety flags
     * {@code ABSTAINED:<KIND>,NO_MODEL_CALL}. {@code provider} is the effective provider the call would have used (so
     * a lane reading its own rows sees its provider), never evidence that one was called. Fail-soft.
     */
    public void recordAbstention(String capability, String subjectRef, String provider, Abstention abstention) {
        try {
            LlmUsage u = new LlmUsage();
            u.setService(service);
            u.setCapability(capability);
            u.setSubjectRef(subjectRef);
            u.setProvider(provider);
            u.setLatencyMs(0L);
            u.setConfigured(false);
            u.setSuccess(false);
            u.setModelCall(false);
            u.setOutcome("ABSTAINED");
            String kind = abstention == null ? Abstention.MISSING_INFORMATION : abstention.kind();
            u.setAbstentionKind(kind);
            u.setSafetyFlags("ABSTAINED:" + kind + ",NO_MODEL_CALL");
            repo.save(u);
            LAST.remove();
        } catch (Exception e) {
            log.warn("LLM usage logging failed (capability={}, no-call abstention): {}", capability, e.getMessage());
        }
    }

    /**
     * Theme C4: attach the confidence the capability reports for its output to the row its call just wrote on this
     * thread (same capability, no confidence yet). A no-op when there is no such row. Fail-soft.
     */
    public void reportConfidence(String capability, double confidence) {
        try {
            LlmUsage u = LAST.get();
            if (u == null || u.getConfidence() != null || capability == null
                    || !capability.equals(u.getCapability()) || Double.isNaN(confidence)) {
                return;
            }
            u.setConfidence(Math.max(0d, Math.min(1d, confidence)));
            repo.save(u);
        } catch (Exception e) {
            log.warn("LLM usage confidence annotation failed (capability={}): {}", capability, e.getMessage());
        } finally {
            LAST.remove();
        }
    }

    /** The ledger's outcome for a result (see {@link LlmUsage#getOutcome()}). */
    static String outcome(LlmResult r) {
        LlmSafety s = r.safetyOrNone();
        if (s.egressRefused()) return "EGRESS_REFUSED";
        if (s.quarantined()) return "QUARANTINED";
        if (r.usable()) return s.abstention() != null ? "ABSTAINED" : "ANSWERED";
        if (!r.configured() && r.error() == null) return "NOT_CONFIGURED";
        return "FAILED";
    }

    private static String trim(String s) {
        if (s == null) return null;
        return s.length() > 200 ? s.substring(0, 200) : s;
    }

    private static String trim(String s, int max) {
        if (s == null || s.isBlank()) return null;
        return s.length() > max ? s.substring(0, max) : s;
    }
}
