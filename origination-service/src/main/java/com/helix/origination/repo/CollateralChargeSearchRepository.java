package com.helix.origination.repo;

import com.helix.origination.entity.CollateralChargeSearch;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface CollateralChargeSearchRepository extends JpaRepository<CollateralChargeSearch, Long> {

    /** Every search ever run against one holding, newest first (searches are append-only). */
    List<CollateralChargeSearch> findByCollateralIdOrderByIdDesc(Long collateralId);

    List<CollateralChargeSearch> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    /**
     * Searches for a set of holdings in one read — the charge-posture coverage count fans out over
     * every holding on a deal, including OBLIGOR-LEVEL ones allocated to it, which do not share the
     * deal's {@code applicationReference}.
     */
    List<CollateralChargeSearch> findByCollateralIdInOrderByIdDesc(List<Long> collateralIds);
}
