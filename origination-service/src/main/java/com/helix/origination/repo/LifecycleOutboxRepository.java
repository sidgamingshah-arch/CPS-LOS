package com.helix.origination.repo;

import com.helix.origination.entity.LifecycleOutboxRow;
import org.springframework.data.jpa.repository.JpaRepository;

import java.time.Instant;
import java.util.List;

public interface LifecycleOutboxRepository extends JpaRepository<LifecycleOutboxRow, Long> {

    List<LifecycleOutboxRow> findByApplicationRefOrderByIdAsc(String applicationRef);

    List<LifecycleOutboxRow> findAllByOrderByIdAsc();

    List<LifecycleOutboxRow> findByStatusAndNextAttemptAtLessThanEqualOrderByIdAsc(String status, Instant now);
}
