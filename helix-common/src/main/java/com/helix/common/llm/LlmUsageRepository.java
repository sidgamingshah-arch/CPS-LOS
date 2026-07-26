package com.helix.common.llm;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

/** Append-only LLM token-usage ledger (one table per service, auto-exposed via helix-common scan). */
public interface LlmUsageRepository extends JpaRepository<LlmUsage, Long> {
    List<LlmUsage> findTop500ByOrderByOccurredAtDesc();
    List<LlmUsage> findBySubjectRefOrderByOccurredAtDesc(String subjectRef);
    List<LlmUsage> findByCapabilityOrderByOccurredAtDesc(String capability);
}
