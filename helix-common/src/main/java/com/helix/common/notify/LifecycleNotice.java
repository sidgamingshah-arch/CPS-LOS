package com.helix.common.notify;

import com.helix.common.util.JsonAttributeConverters;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Index;
import jakarta.persistence.Table;

import java.time.Instant;
import java.util.List;
import java.util.Map;

/**
 * One lifecycle NOTICE owed by a domain act (Theme J): written IN THE ACT'S OWN TRANSACTION beside the act's
 * lifecycle-outbox rows, so it commits with the act or not at all, and delivered after the commit by
 * {@link LifecycleNoticeService} into the ordinary {@link NotificationService} outbox. The row is the record that the
 * notice is owed: PENDING until its notifications are enqueued (ENQUEUED, with their ids), retried with backoff on a
 * failed enqueue, FAILED only after the maximum attempts — never silently dropped.
 *
 * <p>Idempotent on {@code (eventType, subjectRef, dedupeKey)}: an act that re-runs records its notice once. Nothing
 * here is a figure or a status of record; a notice never moves one.</p>
 */
@Entity
@Table(name = "lifecycle_notices", indexes = {
        @Index(name = "uq_lifecycle_notice_idem", columnList = "idempotency_key", unique = true),
        @Index(name = "idx_lifecycle_notice_due", columnList = "status,next_attempt_at"),
        @Index(name = "idx_lifecycle_notice_subject", columnList = "subject_ref")
})
public class LifecycleNotice {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    private Long id;

    /** LIFECYCLE_ROUTED, LIFECYCLE_DECLINED, ... — also the NOTIFICATION_ROUTE record key and the template key. */
    @Column(name = "event_type", nullable = false, length = 80)
    private String eventType;

    @Column(name = "subject_type", nullable = false, length = 60)
    private String subjectType;

    @Column(name = "subject_ref", nullable = false, length = 120)
    private String subjectRef;

    @Column(name = "dedupe_key", nullable = false, length = 200)
    private String dedupeKey;

    @Column(name = "idempotency_key", nullable = false, length = 400)
    private String idempotencyKey;

    @Column(length = 20)
    private String jurisdiction;

    /** The applicant's counterparty, when the act knows it (else an enricher may state it at delivery). */
    @Column(name = "counterparty_ref", length = 120)
    private String counterpartyRef;

    /** Named people the act itself addresses (the RM of record, the router, the decider), beside the route's roles. */
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(length = 1000)
    private List<String> recipients;

    /** The act's own facts, quoted verbatim into the template (never computed here). */
    @Convert(converter = JsonAttributeConverters.MapConverter.class)
    @Column(length = 8000)
    private Map<String, Object> vars;

    /** PENDING | ENQUEUED | FAILED. */
    @Column(nullable = false, length = 20)
    private String status = "PENDING";

    @Column(nullable = false)
    private int attempts;

    @Column(name = "next_attempt_at")
    private Instant nextAttemptAt;

    @Column(name = "last_attempt_at")
    private Instant lastAttemptAt;

    @Column(name = "last_error", length = 1000)
    private String lastError;

    /** The notifications rows this notice enqueued (internal notice first, then one per applicant channel). */
    @Convert(converter = JsonAttributeConverters.StringListConverter.class)
    @Column(name = "notification_ids", length = 1000)
    private List<String> notificationIds;

    /** What happened to the applicant leg: e.g. {@code EMAIL,SMS}, {@code NOT_ROUTED}, {@code NOT_STATED: ...}. */
    @Column(name = "applicant_outcome", length = 400)
    private String applicantOutcome;

    @Column(name = "recorded_by", length = 120)
    private String recordedBy;

    @Column(name = "created_at", nullable = false)
    private Instant createdAt;

    @Column(name = "enqueued_at")
    private Instant enqueuedAt;

    public Long getId() { return id; }
    public void setId(Long id) { this.id = id; }
    public String getEventType() { return eventType; }
    public void setEventType(String eventType) { this.eventType = eventType; }
    public String getSubjectType() { return subjectType; }
    public void setSubjectType(String subjectType) { this.subjectType = subjectType; }
    public String getSubjectRef() { return subjectRef; }
    public void setSubjectRef(String subjectRef) { this.subjectRef = subjectRef; }
    public String getDedupeKey() { return dedupeKey; }
    public void setDedupeKey(String dedupeKey) { this.dedupeKey = dedupeKey; }
    public String getIdempotencyKey() { return idempotencyKey; }
    public void setIdempotencyKey(String idempotencyKey) { this.idempotencyKey = idempotencyKey; }
    public String getJurisdiction() { return jurisdiction; }
    public void setJurisdiction(String jurisdiction) { this.jurisdiction = jurisdiction; }
    public String getCounterpartyRef() { return counterpartyRef; }
    public void setCounterpartyRef(String counterpartyRef) { this.counterpartyRef = counterpartyRef; }
    public List<String> getRecipients() { return recipients; }
    public void setRecipients(List<String> recipients) { this.recipients = recipients; }
    public Map<String, Object> getVars() { return vars; }
    public void setVars(Map<String, Object> vars) { this.vars = vars; }
    public String getStatus() { return status; }
    public void setStatus(String status) { this.status = status; }
    public int getAttempts() { return attempts; }
    public void setAttempts(int attempts) { this.attempts = attempts; }
    public Instant getNextAttemptAt() { return nextAttemptAt; }
    public void setNextAttemptAt(Instant nextAttemptAt) { this.nextAttemptAt = nextAttemptAt; }
    public Instant getLastAttemptAt() { return lastAttemptAt; }
    public void setLastAttemptAt(Instant lastAttemptAt) { this.lastAttemptAt = lastAttemptAt; }
    public String getLastError() { return lastError; }
    public void setLastError(String lastError) { this.lastError = lastError; }
    public List<String> getNotificationIds() { return notificationIds; }
    public void setNotificationIds(List<String> notificationIds) { this.notificationIds = notificationIds; }
    public String getApplicantOutcome() { return applicantOutcome; }
    public void setApplicantOutcome(String applicantOutcome) { this.applicantOutcome = applicantOutcome; }
    public String getRecordedBy() { return recordedBy; }
    public void setRecordedBy(String recordedBy) { this.recordedBy = recordedBy; }
    public Instant getCreatedAt() { return createdAt; }
    public void setCreatedAt(Instant createdAt) { this.createdAt = createdAt; }
    public Instant getEnqueuedAt() { return enqueuedAt; }
    public void setEnqueuedAt(Instant enqueuedAt) { this.enqueuedAt = enqueuedAt; }
}
