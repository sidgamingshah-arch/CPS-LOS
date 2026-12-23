package com.helix.portfolio.cbs;

import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;

public interface CbsDeliveryRepository extends JpaRepository<CbsDelivery, Long> {

    Optional<CbsDelivery> findByEndpointCodeAndIdempotencyKey(String endpointCode, String idempotencyKey);

    List<CbsDelivery> findByStatusInOrderByIdAsc(Collection<String> statuses);

    List<CbsDelivery> findAllByOrderByIdDesc();

    List<CbsDelivery> findByEndpointCodeAndAsOf(String endpointCode, String asOf);
}
