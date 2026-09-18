package com.helix.risk.repo;

import com.helix.risk.entity.CapitalResult;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.Optional;

public interface CapitalResultRepository extends JpaRepository<CapitalResult, Long> {
    /**
     * The current capital row, ordered {@code (createdAt DESC, id DESC)} — the same tie-break rule
     * {@code RatingRepository} documents, for the same reason: SQLite truncates
     * {@code @CreationTimestamp}, so two runs inside one second tie. It matters here because
     * {@code RiskService.summary()} returns rating, capital and pricing TOGETHER: if the three
     * finders disagreed on how to break a tie, one summary could pair a rating from one scoring run
     * with the capital charge of another.
     */
    Optional<CapitalResult> findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(String applicationReference);
}
