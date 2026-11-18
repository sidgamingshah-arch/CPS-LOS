package com.helix.decision.repo;

import com.helix.decision.entity.RationaleSynthesis;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface RationaleSynthesisRepository extends JpaRepository<RationaleSynthesis, Long> {

    List<RationaleSynthesis> findByApplicationReferenceOrderByIdDesc(String applicationReference);
}
