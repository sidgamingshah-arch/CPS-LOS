package com.helix.decision.repo;

import com.helix.decision.entity.CreditDecision;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface CreditDecisionRepository extends JpaRepository<CreditDecision, Long> {
    Optional<CreditDecision> findFirstByApplicationReferenceOrderByCreatedAtDesc(String applicationReference);

    List<CreditDecision> findByApplicationReferenceOrderByCreatedAtDesc(String applicationReference);

    /** Book-wide queue of decisions awaiting an approver / committee (the copilot's "pending approvals"). */
    List<CreditDecision> findByStatusOrderByCreatedAtDesc(String status);

    /**
     * Every decision of the given applications, newest first (ties by id) — ONE query for the obligor aggregate's
     * siblings, read when a route is formed and again when it is written; the first row per reference is that
     * application's latest decision.
     */
    List<CreditDecision> findByApplicationReferenceInOrderByCreatedAtDescIdDesc(
            java.util.Collection<String> applicationReferences);
}
