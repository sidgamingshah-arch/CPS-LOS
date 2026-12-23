package com.helix.decision.repo;

import com.helix.decision.entity.FacilityClosure;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;
import java.util.Optional;

public interface FacilityClosureRepository extends JpaRepository<FacilityClosure, Long> {

    List<FacilityClosure> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    List<FacilityClosure> findByApplicationReferenceAndFacilityRefOrderByIdDesc(String applicationReference,
                                                                               String facilityRef);

    /** The facility's open closure (REQUESTED or APPROVED), if any — at most one by the partial unique index. */
    @Query("select c from FacilityClosure c where c.applicationReference = :ref and c.facilityRef = :fac"
            + " and c.status in ('REQUESTED', 'APPROVED')")
    Optional<FacilityClosure> openOf(@Param("ref") String ref, @Param("fac") String fac);

    /** Scalars, read before the lock to derive its key. */
    @Query("select c.applicationReference, c.facilityRef from FacilityClosure c where c.id = :id")
    List<Object[]> identityOf(@Param("id") Long id);
}
