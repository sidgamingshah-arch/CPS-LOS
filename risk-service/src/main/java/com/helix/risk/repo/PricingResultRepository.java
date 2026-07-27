package com.helix.risk.repo;

import com.helix.risk.entity.PricingResult;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface PricingResultRepository extends JpaRepository<PricingResult, Long> {
    Optional<PricingResult> findFirstByApplicationReferenceOrderByCreatedAtDesc(String applicationReference);

    /** Newest-first over the whole book — the copilot's book-wide below-hurdle scan dedups to latest-per-app. */
    List<PricingResult> findAllByOrderByCreatedAtDesc();
}
