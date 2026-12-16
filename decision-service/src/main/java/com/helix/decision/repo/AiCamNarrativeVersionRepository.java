package com.helix.decision.repo;

import com.helix.decision.entity.AiCamNarrativeVersion;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface AiCamNarrativeVersionRepository extends JpaRepository<AiCamNarrativeVersion, Long> {

    List<AiCamNarrativeVersion> findByNarrativeIdOrderByVersionNoAsc(Long narrativeId);
}
