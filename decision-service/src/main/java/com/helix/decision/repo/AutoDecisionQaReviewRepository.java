package com.helix.decision.repo;

import com.helix.decision.entity.AutoDecisionQaReview;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface AutoDecisionQaReviewRepository extends JpaRepository<AutoDecisionQaReview, Long> {

    Optional<AutoDecisionQaReview> findByDecisionId(Long decisionId);

    List<AutoDecisionQaReview> findByStatusOrderByIdAsc(String status);

    List<AutoDecisionQaReview> findBySampledTrueAndTaskOpenedFalseOrderByIdAsc();

    List<AutoDecisionQaReview> findAllByOrderByIdAsc();

    List<AutoDecisionQaReview> findByApplicationReferenceOrderByIdDesc(String applicationReference);
}
