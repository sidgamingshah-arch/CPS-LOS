package com.helix.risk.repo;

import com.helix.risk.entity.RatingReviewItem;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;

public interface RatingReviewItemRepository extends JpaRepository<RatingReviewItem, Long> {

    /** The sweep's idempotency lookup: one item per rating, ever. */
    Optional<RatingReviewItem> findByRatingId(Long ratingId);

    List<RatingReviewItem> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    List<RatingReviewItem> findByStatusOrderByDueDateAsc(String status);

    List<RatingReviewItem> findByStatusInOrderByDueDateAsc(Collection<String> statuses);

    List<RatingReviewItem> findByOrderByDueDateAsc();
}
