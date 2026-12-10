package com.helix.risk.repo;

import com.helix.risk.entity.ExternalRatingRequest;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface ExternalRatingRequestRepository extends JpaRepository<ExternalRatingRequest, Long> {
    List<ExternalRatingRequest> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    Optional<ExternalRatingRequest> findByRequestId(String requestId);
}
