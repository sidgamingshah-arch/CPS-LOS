package com.helix.decision.repo;

import com.helix.decision.entity.CommodityTrade;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface CommodityTradeRepository extends JpaRepository<CommodityTrade, Long> {

    List<CommodityTrade> findByApplicationReferenceOrderByIdAsc(String applicationReference);

    List<CommodityTrade> findByApplicationReferenceAndFacilityRefOrderByTradeNoAsc(String applicationReference,
                                                                                  String facilityRef);

    Optional<CommodityTrade> findFirstByApplicationReferenceAndFacilityRefOrderByTradeNoDesc(String applicationReference,
                                                                                            String facilityRef);
}
