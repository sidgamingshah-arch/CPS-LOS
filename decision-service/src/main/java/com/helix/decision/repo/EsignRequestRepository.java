package com.helix.decision.repo;

import com.helix.decision.entity.EsignRequest;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;

public interface EsignRequestRepository extends JpaRepository<EsignRequest, Long> {

    Optional<EsignRequest> findByRequestRef(String requestRef);

    Optional<EsignRequest> findByOpenDocumentKey(String openDocumentKey);

    List<EsignRequest> findByGeneratedDocumentIdOrderByIdAsc(Long generatedDocumentId);

    List<EsignRequest> findByStatusInOrderByIdAsc(Collection<String> statuses);
}
