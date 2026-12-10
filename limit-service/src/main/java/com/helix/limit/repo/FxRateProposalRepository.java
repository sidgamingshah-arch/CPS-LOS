package com.helix.limit.repo;

import com.helix.limit.entity.FxRateProposal;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

public interface FxRateProposalRepository extends JpaRepository<FxRateProposal, Long> {
    Optional<FxRateProposal> findByProposalRef(String proposalRef);

    long countByStatus(String status);
}
