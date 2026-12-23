package com.helix.decision.repo;

import com.helix.decision.entity.FacilityAmendment;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;
import java.util.Optional;

/** Theme Q: the servicing lane's reads of facility amendments (scalar status, the facility's servicing rows). */
public interface ServicingAmendmentRepository extends JpaRepository<FacilityAmendment, Long> {

    /** The amendment's status as stored now (a scalar read, never the managed instance). */
    @Query("select a.status from FacilityAmendment a where a.id = :id")
    Optional<String> statusOf(@Param("id") Long id);

    @Query("select a from FacilityAmendment a where a.applicationReference = :ref and a.facilityRef = :fac"
            + " and a.amendmentType in ('DEFERRAL', 'POSTPONEMENT', 'SETTLEMENT') order by a.id desc")
    List<FacilityAmendment> servicingOf(@Param("ref") String ref, @Param("fac") String fac);
}
