package com.helix.risk.repo;

import com.helix.risk.entity.FacilityAssessment;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface FacilityAssessmentRepository extends JpaRepository<FacilityAssessment, Long> {

    /** The whole chain, oldest first. */
    List<FacilityAssessment> findByApplicationReferenceOrderByVersionNoAsc(String applicationReference);

    Optional<FacilityAssessment> findByApplicationReferenceAndVersionNo(String applicationReference, int versionNo);

    /** The highest version ever written — the source of the next version number and the "latest" rule. */
    Optional<FacilityAssessment> findFirstByApplicationReferenceOrderByVersionNoDesc(String applicationReference);

    /** The assessment of record: the highest CONFIRMED version. */
    Optional<FacilityAssessment> findFirstByApplicationReferenceAndStatusOrderByVersionNoDesc(String applicationReference,
                                                                                              String status);
}
