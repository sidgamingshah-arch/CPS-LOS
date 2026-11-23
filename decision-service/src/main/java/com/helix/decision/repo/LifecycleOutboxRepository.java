package com.helix.decision.repo;

import com.helix.decision.entity.LifecycleOutboxRow;
import org.springframework.data.jpa.repository.JpaRepository;

import java.time.Instant;
import java.util.List;

public interface LifecycleOutboxRepository extends JpaRepository<LifecycleOutboxRow, Long> {

    List<LifecycleOutboxRow> findByApplicationRefOrderByIdAsc(String applicationRef);

    List<LifecycleOutboxRow> findAllByOrderByIdAsc();

    List<LifecycleOutboxRow> findByStatusAndNextAttemptAtLessThanEqualOrderByIdAsc(String status, Instant now);

    /** The rows one act wrote: its act and its evidence reference ({@code decision:<id>} / {@code cad:<id>}). */
    List<LifecycleOutboxRow> findByApplicationRefAndActAndEvidenceRefOrderByIdAsc(String applicationRef, String act,
                                                                                   String evidenceRef);
}
