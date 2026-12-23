package com.helix.portfolio.cbs;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface CbsDeliveryAttemptRepository extends JpaRepository<CbsDeliveryAttempt, Long> {

    List<CbsDeliveryAttempt> findByDeliveryIdOrderByIdAsc(Long deliveryId);

    long countByDeliveryId(Long deliveryId);
}
