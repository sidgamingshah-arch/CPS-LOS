package com.helix.common.audit;

import org.springframework.data.jpa.repository.JpaRepository;

import java.time.Instant;
import java.util.Collection;
import java.util.List;

public interface AuditEventRepository extends JpaRepository<AuditEvent, Long> {

    List<AuditEvent> findBySubjectTypeAndSubjectIdOrderByOccurredAtDesc(String subjectType, String subjectId);

    List<AuditEvent> findTop200ByOrderByOccurredAtDesc();

    /** Wider window used only when a filter is applied (search over actor / counterparty / event / date). */
    List<AuditEvent> findTop1000ByOrderByOccurredAtDesc();

    /** Theme C4: the human-gate events of a period (the AI telemetry joins AI outputs to their gates by these). */
    List<AuditEvent> findByEventTypeInAndOccurredAtGreaterThanEqualAndOccurredAtLessThanOrderByOccurredAtAsc(
            Collection<String> eventTypes, Instant from, Instant to);

    /** Theme C4: the edit events of given outputs (any time), to tell an edited-then-confirmed output apart. */
    List<AuditEvent> findByEventTypeInAndSubjectTypeAndSubjectIdIn(Collection<String> eventTypes, String subjectType,
                                                                  Collection<String> subjectIds);

    /** Theme M: the latest events of ONE type (exact), and how many the service holds — a report states a truncation. */
    List<AuditEvent> findTop1000ByEventTypeOrderByOccurredAtDesc(String eventType);

    long countByEventType(String eventType);

    /** Theme R access report: [actor, actorType, count, max(occurredAt)] per actor since a time. */
    @org.springframework.data.jpa.repository.Query("select e.actor, e.actorType, count(e), max(e.occurredAt) from AuditEvent e "
            + "where e.occurredAt >= ?1 group by e.actor, e.actorType")
    List<Object[]> actsByActorSince(java.time.Instant since);
}
