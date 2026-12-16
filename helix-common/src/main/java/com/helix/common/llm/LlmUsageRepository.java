package com.helix.common.llm;

import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.time.Instant;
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
     * abstainedCalls, quarantinedCalls, egressRefusedCalls, injectionFlaggedCalls, noCallAbstentions]} (the
     * Theme C safety outcomes, counted apart from answers — an abstention is a safe outcome, never a figure).
     *
     * <p>Theme C4: a row the capability wrote for an abstention decided WITHOUT a model call
     * ({@code modelCall = false} and outcome ABSTAINED) is not a call: it is counted only in the last column, so
     * {@code calls} / {@code abstainedCalls} keep their meaning (calls through the chokepoint; abstentions a model
     * stated) and the recorded lane's "every call was a replay hit" check is unchanged.</p>
     */
    @Query("SELECT u.capability, "
            + "COALESCE(SUM(CASE WHEN u.modelCall = false AND u.outcome = 'ABSTAINED' THEN 0 ELSE 1 END),0), "
            + "COALESCE(SUM(u.promptTokens),0), COALESCE(SUM(u.completionTokens),0), "
            + "COALESCE(SUM(u.totalTokens),0), COALESCE(SUM(CASE WHEN u.configured = true THEN 1 ELSE 0 END),0), "
            + "COALESCE(SUM(CASE WHEN u.outcome = 'ABSTAINED' AND (u.modelCall IS NULL OR u.modelCall = true) "
            + "THEN 1 ELSE 0 END),0), "
            + "COALESCE(SUM(CASE WHEN u.outcome = 'QUARANTINED' THEN 1 ELSE 0 END),0), "
            + "COALESCE(SUM(CASE WHEN u.outcome = 'EGRESS_REFUSED' THEN 1 ELSE 0 END),0), "
            + "COALESCE(SUM(CASE WHEN u.safetyFlags LIKE '%INJECTION_SUSPECTED%' THEN 1 ELSE 0 END),0), "
            + "COALESCE(SUM(CASE WHEN u.modelCall = false AND u.outcome = 'ABSTAINED' THEN 1 ELSE 0 END),0) "
            + "FROM LlmUsage u GROUP BY u.capability")
    List<Object[]> aggregateByCapability();

    /** Theme C4: the rows of a period, oldest first, bounded by the page (the telemetry reads one period). */
    @Query("SELECT u FROM LlmUsage u WHERE u.occurredAt >= :from AND u.occurredAt < :to ORDER BY u.occurredAt ASC, u.id ASC")
    List<LlmUsage> inPeriod(@Param("from") Instant from, @Param("to") Instant to, Pageable page);

    /** Theme C4: drill-down — the calls of one capability (optionally one outcome) in a period, newest first. */
    @Query("SELECT u FROM LlmUsage u WHERE u.occurredAt >= :from AND u.occurredAt < :to "
            + "AND (:capability IS NULL OR u.capability = :capability) "
            + "AND (:outcome IS NULL OR u.outcome = :outcome) ORDER BY u.occurredAt DESC, u.id DESC")
    List<LlmUsage> callsInPeriod(@Param("from") Instant from, @Param("to") Instant to,
                                 @Param("capability") String capability, @Param("outcome") String outcome,
                                 Pageable page);
}
