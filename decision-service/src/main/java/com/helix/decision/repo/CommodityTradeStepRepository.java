package com.helix.decision.repo;

import com.helix.decision.entity.CommodityTradeStep;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface CommodityTradeStepRepository extends JpaRepository<CommodityTradeStep, Long> {

    List<CommodityTradeStep> findByTradeIdOrderByIdAsc(Long tradeId);

    Optional<CommodityTradeStep> findFirstByTradeIdAndStepOrderByIdDesc(Long tradeId, String step);

    boolean existsByTradeIdAndStep(Long tradeId, String step);

    boolean existsByOnceKey(String onceKey);
}
