package com.helix.origination.repo;

import com.helix.origination.entity.Collateral;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface CollateralRepository extends JpaRepository<Collateral, Long> {
    List<Collateral> findByApplicationId(Long applicationId);

    List<Collateral> findByFacilityId(Long facilityId);

    /** Holdings bound to a market instrument — the match key for a MARKET_DATA observation. */
    List<Collateral> findByInstrumentRef(String instrumentRef);
}
