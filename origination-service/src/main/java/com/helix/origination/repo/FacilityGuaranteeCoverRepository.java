package com.helix.origination.repo;

import com.helix.origination.entity.FacilityGuaranteeCover;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface FacilityGuaranteeCoverRepository extends JpaRepository<FacilityGuaranteeCover, Long> {
    List<FacilityGuaranteeCover> findByApplicationReferenceOrderByIdAsc(String applicationReference);

    List<FacilityGuaranteeCover> findByApplicationReferenceAndFacilityIdOrderByIdAsc(String applicationReference,
                                                                                    Long facilityId);
}
