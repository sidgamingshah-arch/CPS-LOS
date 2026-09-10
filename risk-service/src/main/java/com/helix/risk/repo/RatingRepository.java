package com.helix.risk.repo;

import com.helix.risk.entity.Rating;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface RatingRepository extends JpaRepository<Rating, Long> {
    /**
     * THE current rating row — the one "which row is current" rule every path in this service uses.
     * The (createdAt, id) tie-break is not optional — {@code @CreationTimestamp}
     * is stored truncated by SQLite, so two scoring runs inside one second share a timestamp and the
     * identity id is the only remaining sequence. Same currency rule as
     * {@code RatingTrailService.ROW_ORDER}, which is what makes the trail's authoritative snapshot
     * and this finder agree.</p>
     *
     * <p>There is deliberately NO tie-break-less variant. There used to be, and fifteen call sites
     * reached for it — including {@code RiskService.summary()}, which is the endpoint EVERY other
     * service reads a rating through ({@code GET /api/risk/{ref}}: the ERM export that labels its
     * output "the authoritative rating of record", the RAROC roll-up, the credit proposal, DoA, ICR,
     * copilot). Two callers each picking a different row of the same tie is how a confirmed
     * rating-modifier movement, or a maker-checker gate reading {@code gradeMovedBy}, ends up acting
     * on a row nothing else reads. Adding one back re-opens that.</p>
     */
    Optional<Rating> findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(String applicationReference);

    /** Every accumulated scoring run for one application, oldest first — the rating trail. */
    List<Rating> findByApplicationReferenceOrderByCreatedAtAsc(String applicationReference);

    List<Rating> findBySegment(String segment);
}
