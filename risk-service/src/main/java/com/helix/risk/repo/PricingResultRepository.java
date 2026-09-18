package com.helix.risk.repo;

import com.helix.risk.entity.PricingResult;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;

import java.util.List;
import java.util.Optional;

public interface PricingResultRepository extends JpaRepository<PricingResult, Long> {
    /**
     * The current pricing row, ordered {@code (createdAt DESC, id DESC)} — see
     * {@code CapitalResultRepository} for why all three of {@code RiskService.summary()}'s finders
     * must break a tie the same way.
     */
    Optional<PricingResult> findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(String applicationReference);

    /**
     * Book-wide below-hurdle scan pushed into SQL: only the LATEST pricing row per application, and
     * only those below hurdle, widest gap first. Replaces the former full-table load + in-memory
     * dedup so the query scales with the below-hurdle set, not the entire pricing history.
     */
    @Query("SELECT p FROM PricingResult p WHERE p.belowHurdle = true AND p.createdAt = "
            + "(SELECT MAX(p2.createdAt) FROM PricingResult p2 WHERE p2.applicationReference = p.applicationReference) "
            + "ORDER BY (p.hurdleRaroc - p.raroc) DESC")
    List<PricingResult> findLatestBelowHurdle();
}
