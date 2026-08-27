package com.helix.risk.repo;

import com.helix.risk.entity.RatingReference;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface RatingReferenceRepository extends JpaRepository<RatingReference, Long> {

    List<RatingReference> findByApplicationReferenceOrderByIdDesc(String applicationReference);
}
