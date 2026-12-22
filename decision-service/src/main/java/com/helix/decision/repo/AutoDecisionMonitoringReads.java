package com.helix.decision.repo;

import com.helix.decision.entity.CreditDecision;
import org.springframework.data.repository.Repository;

import java.util.List;

/**
 * BDB H.5 — the read-only queries the automated-decision monitoring and QA sweep run over credit decisions, kept beside
 * (not inside) {@link CreditDecisionRepository} so the monitoring adds no method to the decision repository.
 */
public interface AutoDecisionMonitoringReads extends Repository<CreditDecision, Long> {

    List<CreditDecision> findByDecisionModeOrderByIdAsc(String decisionMode);

    List<CreditDecision> findByStatusOrderByIdAsc(String status);
}
