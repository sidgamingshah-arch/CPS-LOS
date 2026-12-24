package com.helix.config.repo;

import com.helix.config.entity.AuthSession;
import org.springframework.data.jpa.repository.JpaRepository;

import java.time.Instant;
import java.util.List;
import java.util.Optional;

public interface AuthSessionRepository extends JpaRepository<AuthSession, Long> {

    Optional<AuthSession> findByJti(String jti);

    /** The live (unexpired, not ended) sessions of a subject, compared ignoring case. */
    List<AuthSession> findBySubjectIgnoreCaseAndEndedAtIsNullAndExpiresAtAfterOrderByIdAsc(String subject, Instant now);

    List<AuthSession> findBySubjectIgnoreCaseOrderByIdDesc(String subject);

    long deleteByExpiresAtBefore(Instant cutoff);
}
