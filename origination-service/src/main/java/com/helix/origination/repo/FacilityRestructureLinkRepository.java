package com.helix.origination.repo;

import com.helix.origination.entity.FacilityRestructureLink;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;
import java.util.Optional;

public interface FacilityRestructureLinkRepository extends JpaRepository<FacilityRestructureLink, Long> {

    Optional<FacilityRestructureLink> findFirstByClosesApplicationReferenceAndClosesFacilityRefAndStatus(
            String closesApplicationReference, String closesFacilityRef, String status);

    @Query("select l from FacilityRestructureLink l where l.applicationReference = :ref"
            + " or l.closesApplicationReference = :ref order by l.id desc")
    List<FacilityRestructureLink> involving(@Param("ref") String applicationReference);

    /** The ids of the ACTIVE links naming (ref, facilityRef) on either side: a linked facility is never removed. */
    @Query("select l.id from FacilityRestructureLink l where l.status = 'ACTIVE' and ((l.applicationReference = :ref"
            + " and l.facilityRef = :fac) or (l.closesApplicationReference = :ref and l.closesFacilityRef = :fac))"
            + " order by l.id")
    List<Long> activeNaming(@Param("ref") String applicationReference, @Param("fac") String facilityRef);

    /** The status as stored, as a scalar (the re-check under the lock). */
    @Query("select l.status from FacilityRestructureLink l where l.id = :id")
    Optional<String> statusOf(@Param("id") Long id);
}
