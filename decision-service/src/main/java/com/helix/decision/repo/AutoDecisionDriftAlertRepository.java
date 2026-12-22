package com.helix.decision.repo;

import com.helix.decision.entity.AutoDecisionDriftAlert;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface AutoDecisionDriftAlertRepository extends JpaRepository<AutoDecisionDriftAlert, Long> {

    Optional<AutoDecisionDriftAlert> findByDedupeKey(String dedupeKey);

    List<AutoDecisionDriftAlert> findAllByOrderByIdDesc();
}
