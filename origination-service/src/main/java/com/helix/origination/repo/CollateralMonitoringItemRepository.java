package com.helix.origination.repo;

import com.helix.origination.entity.CollateralMonitoringItem;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface CollateralMonitoringItemRepository extends JpaRepository<CollateralMonitoringItem, Long> {

    List<CollateralMonitoringItem> findByCollateralIdOrderByIdDesc(Long collateralId);

    /** The open/acknowledged item of a given kind on a holding — the idempotency key of a scan. */
    Optional<CollateralMonitoringItem> findFirstByCollateralIdAndTriggerTypeAndStatusNotOrderByIdDesc(
            Long collateralId, String triggerType, String status);

    List<CollateralMonitoringItem> findByCounterpartyRefOrderByIdDesc(String counterpartyRef);

    List<CollateralMonitoringItem> findByApplicationReferenceOrderByIdDesc(String applicationReference);
}
