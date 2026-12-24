package com.helix.decision.repo;

import com.helix.decision.entity.ChargeWaiver;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;

public interface ChargeWaiverRepository extends JpaRepository<ChargeWaiver, Long> {

    List<ChargeWaiver> findByApplicationReferenceOrderByIdAsc(String applicationReference);

    List<ChargeWaiver> findByApplicationReferenceAndFacilityRefAndChargeCodeOrderByIdDesc(String applicationReference,
                                                                                          String facilityRef,
                                                                                          String chargeCode);

    /** Scalars, read before the lock to build its key (never a status verdict). */
    @Query("select w.applicationReference, w.facilityRef, w.chargeCode, w.proposedBy from ChargeWaiver w"
            + " where w.id = :id")
    List<Object[]> identityOf(@Param("id") Long id);
}
