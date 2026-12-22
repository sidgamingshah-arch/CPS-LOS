package com.helix.config.repo;

import com.helix.config.entity.TokenRevocation;
import org.springframework.data.jpa.repository.JpaRepository;

import java.time.Instant;
import java.util.List;
import java.util.Optional;

public interface TokenRevocationRepository extends JpaRepository<TokenRevocation, Long> {
    Optional<TokenRevocation> findByJti(String jti);

    List<TokenRevocation> findByExpiresAtAfterOrderByIdAsc(Instant now);

    long deleteByExpiresAtBefore(Instant cutoff);
}
