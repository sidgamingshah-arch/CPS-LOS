package com.helix.common.llm;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;

import java.util.List;

/** Append-only LLM token-usage ledger (one table per service, auto-exposed via helix-common scan). */
public interface LlmUsageRepository extends JpaRepository<LlmUsage, Long> {
    List<LlmUsage> findTop500ByOrderByOccurredAtDesc();
    List<LlmUsage> findBySubjectRefOrderByOccurredAtDesc(String subjectRef);
    List<LlmUsage> findByCapabilityOrderByOccurredAtDesc(String capability);

    /**
     * Per-capability roll-up computed in the database, so the summary cost is bounded by the number
     * of distinct capabilities (~dozens) rather than the row count of this append-only table.
     * Each row: {@code [capability, calls, promptTokens, completionTokens, totalTokens, configuredCalls,
     * abstainedCalls, quarantinedCalls, egressRefusedCalls, injectionFlaggedCalls]} (the last four are the
     * Theme C safety outcomes, counted apart from answers — an abstention is a safe outcome, never a figure).
     */
    @Query("SELECT u.capability, COUNT(u), COALESCE(SUM(u.promptTokens),0), COALESCE(SUM(u.completionTokens),0), "
            + "COALESCE(SUM(u.totalTokens),0), COALESCE(SUM(CASE WHEN u.configured = true THEN 1 ELSE 0 END),0), "
            + "COALESCE(SUM(CASE WHEN u.outcome = 'ABSTAINED' THEN 1 ELSE 0 END),0), "
            + "COALESCE(SUM(CASE WHEN u.outcome = 'QUARANTINED' THEN 1 ELSE 0 END),0), "
            + "COALESCE(SUM(CASE WHEN u.outcome = 'EGRESS_REFUSED' THEN 1 ELSE 0 END),0), "
            + "COALESCE(SUM(CASE WHEN u.safetyFlags LIKE '%INJECTION_SUSPECTED%' THEN 1 ELSE 0 END),0) "
            + "FROM LlmUsage u GROUP BY u.capability")
    List<Object[]> aggregateByCapability();
}
