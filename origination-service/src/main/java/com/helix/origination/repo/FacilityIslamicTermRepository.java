package com.helix.origination.repo;

import com.helix.origination.entity.FacilityIslamicTerm;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface FacilityIslamicTermRepository extends JpaRepository<FacilityIslamicTerm, Long> {
    List<FacilityIslamicTerm> findByApplicationReferenceOrderByIdAsc(String applicationReference);

    List<FacilityIslamicTerm> findByApplicationReferenceAndFacilityIdOrderByIdAsc(String applicationReference, Long facilityId);
}
