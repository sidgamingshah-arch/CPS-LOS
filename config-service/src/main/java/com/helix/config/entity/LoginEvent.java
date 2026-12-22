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
 * One sign-in event (Theme R): a success, a failure, a lockout, an unlock, a logout, a step-up, or a client
 * credentials token issued or refused. Who (the username as typed, the actor it resolved to, the client id), from
 * where (the caller's source address as the gateway saw it, the peer address, the user agent) and why (a reason
 * code). Never a password, a token, a token id or a client secret. Append-only: nothing updates or deletes a row.
 */
@Entity
@Table(name = "login_events", indexes = {
        @Index(name = "idx_login_events_user", columnList = "username"),
        @Index(name = "idx_login_events_actor", columnList = "actor_key"),
        @Index(name = "idx_login_events_at", columnList = "occurred_at"),
        @Index(name = "idx_login_events_client", columnList = "client_id")
})
@Getter
@Setter
public class LoginEvent {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** LOGIN_SUCCEEDED, LOGIN_FAILED, ACCOUNT_LOCKED, ACCOUNT_UNLOCKED, LOGOUT, STEP_UP_SUCCEEDED, STEP_UP_FAILED,
     * CLIENT_TOKEN_ISSUED, CLIENT_TOKEN_REFUSED. */
    @Column(name = "event_type", nullable = false, length = 32)
    private String eventType;

    /** The username as presented (trimmed, control characters removed, at most 80 characters). */
    @Column(length = 80)
    private String username;

    /** The actor the sign-in resolved to (null for an unknown username). */
    @Column(name = "actor_key", length = 120)
    private String actorKey;

    @Column(name = "client_id", length = 64)
    private String clientId;

    /** OK, BAD_PASSWORD, UNKNOWN_USER, INACTIVE, LOCKED, AUTO_UNLOCK, ADMIN_UNLOCK, BAD_SECRET, ... */
    @Column(length = 64)
    private String reason;

    @Column(name = "source_address", length = 64)
    private String sourceAddress;

    @Column(name = "peer_address", length = 64)
    private String peerAddress;

    @Column(name = "user_agent", length = 256)
    private String userAgent;

    @Column(name = "occurred_at", nullable = false)
    private Instant occurredAt;
}
