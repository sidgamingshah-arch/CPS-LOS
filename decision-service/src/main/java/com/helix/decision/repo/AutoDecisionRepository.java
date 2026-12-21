package com.helix.decision.repo;

import com.helix.decision.entity.AutoDecision;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface AutoDecisionRepository extends JpaRepository<AutoDecision, Long> {

    List<AutoDecision> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    Optional<AutoDecision> findFirstByApplicationReferenceAndPackCodeAndPackVersionAndFingerprint(
            String applicationReference, String packCode, Integer packVersion, String fingerprint);
}
