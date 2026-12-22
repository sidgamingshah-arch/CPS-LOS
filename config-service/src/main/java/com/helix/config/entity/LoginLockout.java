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
 * The failure count and lock of one username (Theme R). {@code lockedAt} set and {@code unlockedAt} null (or before
 * it) means locked; {@code lockedUntil} null means until an access administrator lifts it.
 */
@Entity
@Table(name = "login_lockouts", indexes = {
        @Index(name = "idx_login_lockouts_user", columnList = "username", unique = true)
})
@Getter
@Setter
public class LoginLockout {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    @Column(nullable = false, length = 80)
    private String username;

    @Column(name = "failure_count", nullable = false)
    private int failureCount;

    @Column(name = "window_started_at")
    private Instant windowStartedAt;

    @Column(name = "locked_at")
    private Instant lockedAt;

    @Column(name = "locked_until")
    private Instant lockedUntil;

    @Column(name = "unlocked_at")
    private Instant unlockedAt;

    @Column(name = "unlocked_by", length = 120)
    private String unlockedBy;

    @Column(name = "unlock_reason", length = 500)
    private String unlockReason;

    @Column(name = "updated_at")
    private Instant updatedAt;

    /** True while the lock holds at {@code now}. */
    public boolean lockedAt(Instant now) {
        if (lockedAt == null) return false;
        if (unlockedAt != null && !unlockedAt.isBefore(lockedAt)) return false;
        return lockedUntil == null || lockedUntil.isAfter(now);
    }
}
