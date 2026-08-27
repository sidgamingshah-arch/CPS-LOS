package com.helix.decision.repo;

import com.helix.decision.entity.IcrCountryReview;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface IcrCountryReviewRepository extends JpaRepository<IcrCountryReview, Long> {

    Optional<IcrCountryReview> findByReviewRef(String reviewRef);

    boolean existsByReviewRef(String reviewRef);

    List<IcrCountryReview> findAllByOrderByCreatedAtDesc();

    List<IcrCountryReview> findByCountryOrderByCreatedAtDesc(String country);
}
