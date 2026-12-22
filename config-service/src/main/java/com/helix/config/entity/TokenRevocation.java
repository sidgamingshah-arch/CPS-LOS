package com.helix.config.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * A signed-out session (review SEC-07, 2026-12-13): the {@code jti} of a token a logout revoked. The gateway
 * holds the unexpired rows in a periodically refreshed cache and refuses a bearer whose {@code jti} is here.
 * A row is useful only until {@link #expiresAt} (the token's own {@code exp}): after that the token is refused
 * as expired anyway, so the list served to the gateway leaves it out.
 */
@Entity
@Table(name = "auth_revocations", indexes = {
        @Index(name = "idx_auth_revocations_jti", columnList = "jti", unique = true),
        @Index(name = "idx_auth_revocations_exp", columnList = "expires_at")
})
@Getter
@Setter
public class TokenRevocation {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 64)
    private String jti;

    /** The token's subject (the actor who signed out). */
    @Column(nullable = false, length = 120)
    private String subject;

    /** The token's own expiry: past it the row protects nothing. */
    @Column(name = "expires_at", nullable = false)
    private Instant expiresAt;

    @Column(name = "revoked_at", nullable = false)
    private Instant revokedAt;

    /** The service principal that recorded it (the gateway). */
    @Column(name = "recorded_by", nullable = false, length = 120)
    private String recordedBy;
}
