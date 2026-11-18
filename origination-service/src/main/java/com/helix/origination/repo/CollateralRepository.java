package com.helix.origination.repo;

import com.helix.origination.entity.Collateral;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface CollateralRepository extends JpaRepository<Collateral, Long> {
    List<Collateral> findByApplicationId(Long applicationId);

    List<Collateral> findByFacilityId(Long facilityId);

    /** Holdings bound to a market instrument — the match key for a MARKET_DATA observation. */
    List<Collateral> findByInstrumentRef(String instrumentRef);

    /**
     * Holdings bound to a registry asset identifier — the match key for a COLLATERAL_REGISTRY
     * charge search, mirroring {@link #findByInstrumentRef}. An unbound holding is matched by
     * nothing, which the posture report surfaces as UNSEARCHED rather than hiding.
     */
    List<Collateral> findByRegistryAssetId(String registryAssetId);

    /** Every holding anchored to an obligor — deal-scoped and obligor-level alike. */
    List<Collateral> findByCounterpartyRefOrderByIdAsc(String counterpartyRef);

    /**
     * OBLIGOR-LEVEL holdings only (no owning application). Deliberately separate from
     * {@link #findByCounterpartyRefOrderByIdAsc} so a deal read can never pick up an
     * independently-held asset by accident.
     */
    List<Collateral> findByCounterpartyRefAndApplicationIdIsNullOrderByIdAsc(String counterpartyRef);
}
