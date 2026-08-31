package com.helix.risk.repo;

import com.helix.risk.entity.RatingModifier;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface RatingModifierRepository extends JpaRepository<RatingModifier, Long> {

    List<RatingModifier> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    List<RatingModifier> findByRatingIdAndStatusOrderByIdAsc(Long ratingId, String status);

    List<RatingModifier> findByStatusOrderByIdDesc(String status);
}
