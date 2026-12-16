package com.helix.risk.repo;

import com.helix.risk.entity.ExternalRating;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface ExternalRatingRepository extends JpaRepository<ExternalRating, Long> {
    /** Newest first by id: the id is the arrival sequence (a same-second tie cannot reorder it). */
    List<ExternalRating> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    List<ExternalRating> findByCounterpartyRefOrderByIdAsc(String counterpartyRef);

    List<ExternalRating> findAllByOrderByIdAsc();
}
