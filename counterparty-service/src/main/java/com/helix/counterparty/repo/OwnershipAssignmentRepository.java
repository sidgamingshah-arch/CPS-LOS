package com.helix.counterparty.repo;

import com.helix.counterparty.entity.OwnershipAssignment;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface OwnershipAssignmentRepository extends JpaRepository<OwnershipAssignment, Long> {
    List<OwnershipAssignment> findByCounterpartyIdOrderByRequestedAtDesc(Long counterpartyId);

    List<OwnershipAssignment> findByCounterpartyIdAndStatus(Long counterpartyId, String status);

    List<OwnershipAssignment> findByBatchRefOrderByIdAsc(String batchRef);

    List<OwnershipAssignment> findByStatusOrderByRequestedAtDesc(String status);

    List<OwnershipAssignment> findByToRmIgnoreCaseAndStatus(String toRm, String status);
}
