package com.helix.decision.repo;

import com.helix.decision.entity.AutoDecisionReversal;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface AutoDecisionReversalRepository extends JpaRepository<AutoDecisionReversal, Long> {

    List<AutoDecisionReversal> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    List<AutoDecisionReversal> findByDecisionIdOrderByIdDesc(Long decisionId);

    /** Every reversal, oldest first: the monitoring read and the report source group them by the decision reversed. */
    List<AutoDecisionReversal> findAllByOrderByIdAsc();
}
