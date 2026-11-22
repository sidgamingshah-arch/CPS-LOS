package com.helix.decision.repo;

import com.helix.decision.entity.CadCase;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface CadCaseRepository extends JpaRepository<CadCase, Long> {
    Optional<CadCase> findFirstByApplicationRefOrderByIdDesc(String applicationRef);

    List<CadCase> findByStatusOrderByCreatedAtAsc(String status);

    /** Every CAD case opened for one deal, oldest first (the case view and {@code GET /api/cad/cases?applicationRef=}). */
    List<CadCase> findByApplicationRefOrderByIdAsc(String applicationRef);
}
