package com.helix.decision.repo;

import com.helix.decision.entity.EsignStep;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface EsignStepRepository extends JpaRepository<EsignStep, Long> {

    List<EsignStep> findByRequestKindAndRequestIdOrderBySeqAsc(String requestKind, Long requestId);

    long countByRequestKindAndRequestId(String requestKind, Long requestId);
}
