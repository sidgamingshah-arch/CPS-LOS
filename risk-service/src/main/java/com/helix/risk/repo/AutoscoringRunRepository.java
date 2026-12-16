package com.helix.risk.repo;

import com.helix.risk.entity.AutoscoringRun;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface AutoscoringRunRepository extends JpaRepository<AutoscoringRun, Long> {

    Optional<AutoscoringRun> findFirstByInstanceIdOrderByIdDesc(Long instanceId);

    List<AutoscoringRun> findByApplicationReferenceOrderByIdDesc(String applicationReference);
}
