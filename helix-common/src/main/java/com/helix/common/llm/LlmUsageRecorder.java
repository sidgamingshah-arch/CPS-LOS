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

    public void record(LlmRequest request, LlmResult result, String provider, long latencyMs) {
        try {
            LlmUsage u = new LlmUsage();
            u.setService(service);
            u.setCapability(request == null ? null : request.capability());
            u.setSubjectRef(request == null ? null : request.subjectRef());
            u.setProvider(provider);
            u.setLatencyMs(latencyMs);
            if (result != null) {
                u.setModel(result.model());
                u.setConfigured(result.configured());
                u.setSuccess(result.usable());
                u.setError(trim(result.error()));
                u.setOutcome(outcome(result));
                u.setSafetyFlags(result.safetyOrNone().ledgerFlags());
                LlmResult.TokenUsage t = result.usage();
                if (t != null) {
                    u.setPromptTokens(t.promptTokens());
                    u.setCompletionTokens(t.completionTokens());
                    u.setTotalTokens(t.totalTokens());
                }
            }
            repo.save(u);
        } catch (Exception e) {
            log.warn("LLM usage logging failed (capability={}): {}",
                    request == null ? "?" : request.capability(), e.getMessage());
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
}
