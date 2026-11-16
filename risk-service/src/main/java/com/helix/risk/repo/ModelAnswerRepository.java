package com.helix.risk.repo;

import com.helix.risk.entity.ModelAnswer;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ModelAnswerRepository extends JpaRepository<ModelAnswer, Long> {

    List<ModelAnswer> findByInstanceIdOrderByIdAsc(Long instanceId);

    /**
     * Rows holding an AI RECOMMENDATION rather than an answer. Used at the one place a model
     * composite can become the authoritative grade (RiskService.modelOfRecordInstance) to refuse
     * an instance that still carries an unadopted recommendation — including an instance confirmed
     * before the adoption gate existed, which no in-memory recomputation would catch.
     */
    List<ModelAnswer> findByInstanceIdAndSourceOrderByIdAsc(Long instanceId, String source);
}
