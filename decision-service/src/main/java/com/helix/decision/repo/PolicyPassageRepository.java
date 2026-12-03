package com.helix.decision.repo;

import com.helix.decision.entity.PolicyPassage;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Collection;
import java.util.List;

public interface PolicyPassageRepository extends JpaRepository<PolicyPassage, Long> {

    List<PolicyPassage> findByDocumentIdOrderByOrdinalAsc(Long documentId);

    List<PolicyPassage> findByDocumentIdIn(Collection<Long> documentIds);
}
