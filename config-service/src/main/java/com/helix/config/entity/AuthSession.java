package com.helix.config.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.Getter;
import lombok.Setter;

import java.time.Instant;

/**
 * U4 lane d: one built-in session this service minted (V2.551), registered by its {@code jti} before the token is
 * handed out, so an approved leaver change can end every live session of the person. Never the token itself.
 */
@Entity
@Table(name = "auth_sessions")
@Getter
@Setter
public class AuthSession {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 64)
    private String jti;

    @Column(nullable = false, length = 120)
    private String subject;

    @Column(length = 80)
    private String username;

    /** LOGIN, STEP_UP or PASSWORD_CHANGE. */
    @Column(nullable = false, length = 20)
    private String kind;

    @Column(name = "issued_at", nullable = false)
    private Instant issuedAt;

    @Column(name = "expires_at", nullable = false)
    private Instant expiresAt;

    @Column(name = "ended_at")
    private Instant endedAt;

    @Column(name = "ended_by", length = 120)
    private String endedBy;

    @Column(name = "ended_reason", length = 200)
    private String endedReason;
}
