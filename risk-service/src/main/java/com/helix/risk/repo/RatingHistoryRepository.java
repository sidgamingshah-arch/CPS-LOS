package com.helix.risk.repo;

import com.helix.risk.entity.RatingHistory;
import org.springframework.data.jpa.repository.JpaRepository;

import java.time.Instant;
import java.util.List;
import java.util.Optional;

/**
 * Read/insert access to the append-only {@code rating_history} table.
 *
 * <p>There is deliberately NO update or delete method — the table is the immutable record of every
 * grade movement, and JPA's inherited {@code save} is used only to INSERT a fresh row.</p>
 *
 * <p>Every ordering is {@code (occurredAt, id)}: SQLite stores the {@code @CreationTimestamp}
 * truncated, so two transitions inside one request can share a timestamp and the identity id is the
 * only remaining sequence. All queries are DERIVED (no HQL) so the ordering is expressed once, in
 * the method name, and cannot drift from the dialect.</p>
 */
public interface RatingHistoryRepository extends JpaRepository<RatingHistory, Long> {

    List<RatingHistory> findByApplicationReferenceOrderByOccurredAtAscIdAsc(String applicationReference);

    List<RatingHistory> findByCounterpartyRefOrderByOccurredAtAscIdAsc(String counterpartyRef);

    List<RatingHistory> findAllByOrderByOccurredAtAscIdAsc();

    /**
     * Book-wide history up to and including {@code upperBound} — the feed a period-over-period
     * matrix needs: it must see the rows BEFORE the window to establish the opening grade, so the
     * bound is an upper bound only.
     */
    List<RatingHistory> findByOccurredAtLessThanEqualOrderByOccurredAtAscIdAsc(Instant upperBound);

    /** The most recent transition for an application — the source of the carry-forward jurisdiction. */
    Optional<RatingHistory> findFirstByApplicationReferenceOrderByOccurredAtDescIdDesc(String applicationReference);

    boolean existsByApplicationReference(String applicationReference);

    /**
     * The latest transition of one event type on one rating row. Used for the PROPOSED row, whose
     * PD pin (stamped at scoring, or backfilled by risk V109.15 from the scoring-time pdSource) names the
     * calibration a rating was RATED under even when the rating row itself carries no PD pin.
     */
    Optional<RatingHistory> findFirstByRatingIdAndEventTypeOrderByIdDesc(Long ratingId, String eventType);
}
