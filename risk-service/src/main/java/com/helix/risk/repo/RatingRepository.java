package com.helix.risk.repo;

import com.helix.risk.entity.Rating;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface RatingRepository extends JpaRepository<Rating, Long> {
    Optional<Rating> findFirstByApplicationReferenceOrderByCreatedAtDesc(String applicationReference);

    /**
     * The current row with the (createdAt, id) tie-break made explicit — {@code @CreationTimestamp}
     * is stored truncated by SQLite, so two scoring runs inside one second share a timestamp and the
     * identity id is the only remaining sequence. Same currency rule as
     * {@code RatingTrailService.ROW_ORDER}; used where picking the WRONG row of a tie would record a
     * false "previous grade of record".
     */
    Optional<Rating> findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(String applicationReference);

    /** Every accumulated scoring run for one application, oldest first — the rating trail. */
    List<Rating> findByApplicationReferenceOrderByCreatedAtAsc(String applicationReference);

    List<Rating> findBySegment(String segment);
}
