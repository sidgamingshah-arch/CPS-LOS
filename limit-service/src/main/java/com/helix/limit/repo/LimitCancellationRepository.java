package com.helix.limit.repo;

import com.helix.limit.entity.LimitCancellation;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;
import java.util.Optional;

public interface LimitCancellationRepository extends JpaRepository<LimitCancellation, Long> {

    List<LimitCancellation> findByApplicationRefOrderByIdDesc(String applicationRef);

    Optional<LimitCancellation> findFirstBySourceRef(String sourceRef);

    Optional<LimitCancellation> findFirstByLimitNodeIdAndStatus(Long limitNodeId, String status);

    /** Scalars, read before the partition lock to derive its keys (an application / facility never changes). */
    @Query("select c.applicationRef, c.facilityRef from LimitCancellation c where c.id = :id")
    List<Object[]> identityOf(@Param("id") Long id);
}
