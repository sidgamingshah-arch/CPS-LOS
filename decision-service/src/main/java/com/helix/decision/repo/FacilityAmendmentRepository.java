package com.helix.decision.repo;

import com.helix.decision.entity.FacilityAmendment;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;

public interface FacilityAmendmentRepository extends JpaRepository<FacilityAmendment, Long> {
    List<FacilityAmendment> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    List<FacilityAmendment> findByApplicationReferenceAndFacilityRefAndStatus(
            String applicationReference, String facilityRef, String status);

    /** The facility an amendment belongs to, as scalars — read before the lock to derive its key (e-r2-1). */
    @Query("select a.applicationReference, a.facilityRef from FacilityAmendment a where a.id = :id")
    List<Object[]> facilityOf(@Param("id") Long id);
}
