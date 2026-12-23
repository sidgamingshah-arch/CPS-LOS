package com.helix.portfolio.repo;

import com.helix.portfolio.entity.EclResult;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

public interface EclResultRepository extends JpaRepository<EclResult, Long> {
    Optional<EclResult> findFirstByApplicationReferenceOrderByCreatedAtDesc(String applicationReference);

    /** Theme Q (Q3): every saved run of an exposure, newest first (the history read keeps each row's staging pin). */
    java.util.List<EclResult> findByApplicationReferenceOrderByIdDesc(String applicationReference);
}
