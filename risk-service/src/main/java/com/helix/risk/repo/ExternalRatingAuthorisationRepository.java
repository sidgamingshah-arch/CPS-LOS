package com.helix.risk.repo;

import com.helix.risk.entity.ExternalRatingAuthorisation;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ExternalRatingAuthorisationRepository extends JpaRepository<ExternalRatingAuthorisation, Long> {
    List<ExternalRatingAuthorisation> findByApplicationReferenceOrderByIdDesc(String applicationReference);
}
