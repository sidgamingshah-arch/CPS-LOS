package com.helix.decision.repo;

import com.helix.decision.entity.DocumentStageEvent;
import org.springframework.data.jpa.repository.JpaRepository;

import java.util.List;
import java.util.Optional;

public interface DocumentStageEventRepository extends JpaRepository<DocumentStageEvent, Long> {

    /** Append-only stage history for a deal, newest first. */
    List<DocumentStageEvent> findByApplicationReferenceOrderByIdDesc(String applicationReference);

    Optional<DocumentStageEvent> findFirstByApplicationReferenceOrderByIdDesc(String applicationReference);

    /**
     * How many times this deal has already been transitioned INTO this stage. Feeds the
     * per-attempt notification dedupe key: a stage can legitimately be re-entered (a re-issued
     * document, a retry after a delivery failure), and each recorded transition must get its own
     * notification rather than silently reusing the first one's outcome.
     */
    long countByApplicationReferenceAndStage(String applicationReference, String stage);
}
