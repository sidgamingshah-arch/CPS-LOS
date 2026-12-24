package com.helix.decision.filing;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;

public interface ChargeFilingAttemptRepository extends JpaRepository<ChargeFilingAttempt, Long> {

    List<ChargeFilingAttempt> findByFilingIdOrderByIdAsc(Long filingId);

    @Query("select coalesce(max(a.attemptNo), 0) from ChargeFilingAttempt a where a.filingId = :id")
    int maxAttemptNo(@Param("id") Long filingId);

    List<ChargeFilingAttempt> findByFilingIdAndOutcomeOrderByIdAsc(Long filingId, String outcome);

    List<ChargeFilingAttempt> findByOutcomeOrderByIdAsc(String outcome);

    boolean existsByOutcome(String outcome);
}
