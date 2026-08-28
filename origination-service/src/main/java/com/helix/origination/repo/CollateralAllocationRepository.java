package com.helix.origination.repo;

import com.helix.origination.entity.CollateralAllocation;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface CollateralAllocationRepository extends JpaRepository<CollateralAllocation, Long> {

    List<CollateralAllocation> findByCollateralIdOrderByIdAsc(Long collateralId);

    /** The live slices on a holding — the only ones that count towards the over-allocation cap. */
    List<CollateralAllocation> findByCollateralIdAndStatus(Long collateralId, String status);

    List<CollateralAllocation> findByApplicationReferenceAndStatus(String applicationReference, String status);
}
