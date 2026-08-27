package com.helix.counterparty.repo;

import com.helix.counterparty.entity.NewsSignal;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;

public interface NewsSignalRepository extends JpaRepository<NewsSignal, Long> {

    List<NewsSignal> findByCounterpartyIdOrderByIdDesc(Long counterpartyId);

    List<NewsSignal> findByCounterpartyIdAndReviewStatusOrderByIdDesc(Long counterpartyId, String reviewStatus);
}
