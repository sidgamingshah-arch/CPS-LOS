package com.helix.decision.repo;

import com.helix.decision.entity.ChannelDecision;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface ChannelDecisionRepository extends JpaRepository<ChannelDecision, Long> {
    List<ChannelDecision> findByApplicationReferenceOrderByIdAsc(String applicationReference);

    boolean existsByApplicationReference(String applicationReference);

    /** The latest request that ran the automated lane and was answered REFER (its facts key is set). */
    Optional<ChannelDecision> findFirstByApplicationReferenceAndFactsKeyIsNotNullOrderByIdDesc(String applicationReference);
}
