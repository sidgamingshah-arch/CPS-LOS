package com.helix.counterparty.repo;

import com.helix.counterparty.entity.SegmentReclassification;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface SegmentReclassificationRepository extends JpaRepository<SegmentReclassification, Long> {

    List<SegmentReclassification> findByCounterpartyIdOrderByIdDesc(Long counterpartyId);

    List<SegmentReclassification> findByCounterpartyIdAndStatus(Long counterpartyId, String status);
}
