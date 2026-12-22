package com.helix.decision.repo;

import com.helix.decision.entity.ShariaOpinion;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ShariaOpinionRepository extends JpaRepository<ShariaOpinion, Long> {

    List<ShariaOpinion> findByReviewIdOrderByIdAsc(Long reviewId);
}
