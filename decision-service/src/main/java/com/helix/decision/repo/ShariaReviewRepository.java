package com.helix.decision.repo;

import com.helix.decision.entity.ShariaReview;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface ShariaReviewRepository extends JpaRepository<ShariaReview, Long> {

    Optional<ShariaReview> findFirstByApplicationReferenceOrderByRoundNoDesc(String applicationReference);

    List<ShariaReview> findByApplicationReferenceOrderByRoundNoAsc(String applicationReference);

    /** Theme T3: the rounds of one facility amendment, latest first. */
    List<ShariaReview> findByAmendmentIdOrderByRoundNoDesc(Long amendmentId);
}
