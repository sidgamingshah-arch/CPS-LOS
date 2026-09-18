package com.helix.common.notify;

import org.springframework.data.jpa.repository.JpaRepository;

import java.time.Instant;
import java.util.List;
import java.util.Optional;

public interface NotificationRepository extends JpaRepository<Notification, Long> {

    Optional<Notification> findByIdempotencyKey(String idempotencyKey);

    List<Notification> findTop200ByOrderByIdDesc();

    List<Notification> findByStatusOrderByIdDesc(String status);

    List<Notification> findByEventTypeOrderByIdDesc(String eventType);

    /**
     * Every row for one subject, newest first — deliberately UNBOUNDED. A subjectRef-scoped outbox
     * query is an audit-shaped question ("every notification ever sent about this borrower") and must
     * not silently truncate; it used to be answered from {@link #findTop200ByOrderByIdDesc()}, which
     * drops anything older than the recent window without saying so.
     *
     * <p><b>Unindexed, knowingly.</b> {@code event_type} and {@code status} each have their own index
     * ({@code idx_notify_event} / {@code idx_notify_status}), but the only subject index is
     * {@code idx_notify_subject (subject_type, subject_ref)} — its leading column is {@code subject_type},
     * which this predicate does not supply, so SQLite answers this with a table scan. It is still the
     * right driver for a subject-scoped read: the scan runs in rowid-descending order (so the
     * {@code ORDER BY id DESC} needs no sort) and the predicate is evaluated in the engine, so only
     * the subject's handful of rows are hydrated — whereas driving off {@code event_type} and
     * filtering the subject out in Java would hydrate every row that event ever produced. Removing
     * the scan needs an index on {@code (subject_ref)}, i.e. a Flyway migration in every service that
     * carries the {@code notifications} table (it ships in helix-common, so that is all of them).
     */
    List<Notification> findBySubjectRefOrderByIdDesc(String subjectRef);

    List<Notification> findBySubjectTypeAndSubjectRefOrderByIdDesc(String subjectType, String subjectRef);

    /** SCHEDULED rows whose deferred dispatch time has arrived (sweep job a). */
    List<Notification> findByStatusAndScheduledForLessThanEqualOrderByIdAsc(String status, Instant cutoff);

    /** Reminder-eligible rows in a given status (sweep job b filters cadence/cap in code). */
    List<Notification> findByStatusAndReminderEveryHoursIsNotNullOrderByIdAsc(String status);

    /** Fast unread total (notification-center) when no recipient/role scope is applied. */
    long countByReadAtIsNull();

    /** Unread rows, newest first — the recipient/role scope (JSON list columns) is filtered in code. */
    List<Notification> findByReadAtIsNullOrderByIdDesc();

    /** Resolve the row carrying a live approve token by its SHA-256 hash (email-actionable approval). */
    Optional<Notification> findByApproveTokenHash(String approveTokenHash);

    /** Resolve the row carrying a live reject token by its SHA-256 hash (email-actionable approval). */
    Optional<Notification> findByRejectTokenHash(String rejectTokenHash);
}
