package com.helix.risk.repo;

import com.helix.risk.entity.RarocCase;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

/**
 * Standalone RAROC cases. Deliberately the ONLY repository the standalone workflow writes
 * through: a case never persists a {@code PricingResult} / {@code CapitalResult}, so a quote
 * can never touch a real application's authoritative figures.
 */
public interface RarocCaseRepository extends JpaRepository<RarocCase, Long> {

    Optional<RarocCase> findByCaseRef(String caseRef);

    boolean existsByCaseRef(String caseRef);

    List<RarocCase> findAllByOrderByIdDesc();

    /** Cases a human has ATTACHED to this deal (an unattached case has a NULL reference). */
    List<RarocCase> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    /** Cases whose inputs were seeded from this deal — provenance, not ownership. */
    List<RarocCase> findBySeededFromReferenceOrderByIdDesc(String seededFromReference);
}
