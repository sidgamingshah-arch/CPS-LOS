package com.helix.common.notify;

import org.springframework.data.jpa.repository.JpaRepository;

import java.time.Instant;
import java.util.List;
import java.util.Optional;

public interface LifecycleNoticeRepository extends JpaRepository<LifecycleNotice, Long> {

    Optional<LifecycleNotice> findByIdempotencyKey(String idempotencyKey);

    List<LifecycleNotice> findByStatusAndNextAttemptAtLessThanEqualOrderByIdAsc(String status, Instant cutoff);

    List<LifecycleNotice> findBySubjectRefOrderByIdAsc(String subjectRef);

    List<LifecycleNotice> findTop200ByOrderByIdDesc();
}
