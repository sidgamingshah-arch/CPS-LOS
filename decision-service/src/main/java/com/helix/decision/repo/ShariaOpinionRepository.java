package com.helix.decision.repo;

import com.helix.decision.entity.ShariaOpinion;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ShariaOpinionRepository extends JpaRepository<ShariaOpinion, Long> {

    List<ShariaOpinion> findByReviewIdOrderByIdAsc(Long reviewId);

    /** Every projection of the deal, all rounds (idx_sharia_opinions_ref): a vote is matched by its engine approval id. */
    List<ShariaOpinion> findByApplicationReferenceOrderByIdAsc(String applicationReference);
}
