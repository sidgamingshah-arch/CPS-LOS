package com.helix.decision.repo;

import com.helix.decision.entity.ChannelDecision;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ChannelDecisionRepository extends JpaRepository<ChannelDecision, Long> {
    List<ChannelDecision> findByApplicationReferenceOrderByIdAsc(String applicationReference);

    boolean existsByApplicationReference(String applicationReference);
}
