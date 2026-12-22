package com.helix.decision.repo;

import com.helix.decision.entity.AutoDecision;
import org.springframework.data.repository.Repository;

import java.util.List;
import java.util.Optional;

/** BDB H.5 — read-only queries over the automated-decision evaluations, for QA sampling and monitoring. */
public interface AutoDecisionReads extends Repository<AutoDecision, Long> {

    Optional<AutoDecision> findFirstByDecisionId(Long decisionId);

    List<AutoDecision> findAllByOrderByIdAsc();
}
