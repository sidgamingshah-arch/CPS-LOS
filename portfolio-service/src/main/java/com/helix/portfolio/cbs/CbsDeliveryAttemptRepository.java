package com.helix.portfolio.cbs;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;

public interface CbsDeliveryAttemptRepository extends JpaRepository<CbsDeliveryAttempt, Long> {

    List<CbsDeliveryAttempt> findByDeliveryIdOrderByIdAsc(Long deliveryId);

    long countByDeliveryId(Long deliveryId);

    /** The delivery's highest running attempt number so far (0 when none): the next row takes this + 1. */
    @Query("select coalesce(max(a.attemptNo), 0) from CbsDeliveryAttempt a where a.deliveryId = :id")
    int maxAttemptNo(@Param("id") Long deliveryId);

    /** The posts recorded IN_FLIGHT at their claim whose outcome was never written. */
    List<CbsDeliveryAttempt> findByDeliveryIdAndOutcomeOrderByIdAsc(Long deliveryId, String outcome);

    /** Every row with this outcome (IN_FLIGHT: the posts whose outcome was never written, of any delivery). */
    List<CbsDeliveryAttempt> findByOutcomeOrderByIdAsc(String outcome);

    boolean existsByOutcome(String outcome);
}
