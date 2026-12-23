package com.helix.decision.repo;

import com.helix.decision.entity.RepaymentSchedule;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.util.List;
import java.util.Optional;

public interface RepaymentScheduleRepository extends JpaRepository<RepaymentSchedule, Long> {

    List<RepaymentSchedule> findByApplicationReferenceAndFacilityRefOrderByVersionNoDesc(String applicationReference,
                                                                                         String facilityRef);

    Optional<RepaymentSchedule> findFirstByApplicationReferenceAndFacilityRefAndStatus(String applicationReference,
                                                                                       String facilityRef, String status);

    List<RepaymentSchedule> findByAmendmentId(Long amendmentId);

    @Query("select coalesce(max(s.versionNo), 0) from RepaymentSchedule s "
            + "where s.applicationReference = :ref and s.facilityRef = :fac")
    int maxVersion(@Param("ref") String applicationReference, @Param("fac") String facilityRef);

    /** The status as stored, read as a scalar (never the managed entity) — the re-check under the lock. */
    @Query("select s.status from RepaymentSchedule s where s.id = :id")
    Optional<String> statusOf(@Param("id") Long id);

    /** The facility a schedule belongs to, as scalars — read before the lock to derive its key. */
    @Query("select s.applicationReference, s.facilityRef from RepaymentSchedule s where s.id = :id")
    List<Object[]> facilityOf(@Param("id") Long id);
}
