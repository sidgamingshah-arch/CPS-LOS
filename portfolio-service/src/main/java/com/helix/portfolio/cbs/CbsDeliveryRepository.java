package com.helix.portfolio.cbs;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.Collection;
import java.util.List;
import java.util.Optional;

public interface CbsDeliveryRepository extends JpaRepository<CbsDelivery, Long> {

    Optional<CbsDelivery> findByEndpointCodeAndIdempotencyKey(String endpointCode, String idempotencyKey);

    List<CbsDelivery> findByStatusInOrderByIdAsc(Collection<String> statuses);

    List<CbsDelivery> findAllByOrderByIdDesc();

    List<CbsDelivery> findByEndpointCodeAndAsOf(String endpointCode, String asOf);

    /**
     * The row's lock key ({@code endpoint|idempotencyKey}) as a scalar projection: it loads no entity, so the row
     * read AFTER the lock is a fresh read, never an instance managed before the lock (DEPLOYMENT-HA-DR §4).
     */
    @Query("select concat(d.endpointCode, '|', d.idempotencyKey) from CbsDelivery d where d.id = :id")
    Optional<String> lockKeyOf(@Param("id") Long id);
}
