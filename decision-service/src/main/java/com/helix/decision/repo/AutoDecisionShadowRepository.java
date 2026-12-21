package com.helix.decision.repo;

import com.helix.decision.entity.AutoDecisionShadow;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface AutoDecisionShadowRepository extends JpaRepository<AutoDecisionShadow, Long> {

    List<AutoDecisionShadow> findByApplicationReferenceOrderByIdDesc(String applicationReference);
}
