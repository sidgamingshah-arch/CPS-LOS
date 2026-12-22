package com.helix.common.audit;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;

/**
 * Read-only audit endpoints, automatically present in every service that includes
 * helix-common. Supports the examiner-ready trace requirement (PRD §13).
 */
@RestController
@RequestMapping("/api/audit")
public class AuditController {

    private final AuditService auditService;

    public AuditController(AuditService auditService) {
        this.auditService = auditService;
    }

    /**
     * Recent audit trail, with optional server-side filters. With no params this is the recent
     * window (unchanged). {@code actor} filters by USER NAME (contains); {@code q} is a free-text
     * COUNTERPARTY / text filter matching the summary (where names appear), subject id and actor;
     * {@code eventType}/{@code actorType}/{@code subjectType}/{@code subjectId} narrow further; and
     * {@code from}/{@code to} bound the time window.
     */
    @GetMapping
    public List<AuditEvent> recent(@RequestParam(required = false) String actor,
                                   @RequestParam(required = false) String eventType,
                                   @RequestParam(required = false) String actorType,
                                   @RequestParam(required = false) String subjectType,
                                   @RequestParam(required = false) String subjectId,
                                   @RequestParam(required = false) String q,
                                   @RequestParam(required = false) String from,
                                   @RequestParam(required = false) String to,
                                   @RequestParam(required = false) Integer limit) {
        return auditService.search(actor, eventType, actorType, subjectType, subjectId, q, from, to, limit);
    }

    /**
     * Theme M: the latest events of one exact event type (at most 1000, newest first) with the TOTAL this service holds,
     * so a reader can say when it saw only part of them. Unlike the search above, the window is that type's own events,
     * not the latest 1000 of every type. Read-only, the same posture as the other audit reads.
     */
    @GetMapping("/by-type")
    public java.util.Map<String, Object> byType(@RequestParam String eventType) {
        String t = eventType == null ? "" : eventType.trim();
        if (t.isEmpty()) throw com.helix.common.web.ApiException.badRequest("eventType is required");
        List<AuditEvent> events = auditService.latestOfType(t);
        java.util.Map<String, Object> out = new java.util.LinkedHashMap<>();
        out.put("eventType", t);
        out.put("total", auditService.countOfType(t));
        out.put("returned", events.size());
        out.put("events", events);
        return out;
    }

    /**
     * Theme R (user access and activity report): how many audit events each actor stamped in THIS service since
     * {@code since} (ISO-8601 instant; default 30 days ago), with the actor type and the latest one. A read; counts
     * only, never an event's detail.
     */
    @GetMapping("/actors")
    public java.util.Map<String, Object> actors(@RequestParam(required = false) String since) {
        java.time.Instant from;
        try {
            from = since == null || since.isBlank() ? java.time.Instant.now().minus(java.time.Duration.ofDays(30))
                    : java.time.Instant.parse(since.strip());
        } catch (java.time.format.DateTimeParseException e) {
            throw com.helix.common.web.ApiException.badRequest("since must be an ISO-8601 instant, e.g. 2026-12-01T00:00:00Z");
        }
        return auditService.actsByActor(from);
    }

    @GetMapping("/subject")
    public List<AuditEvent> forSubject(@RequestParam String type, @RequestParam String id) {
        return auditService.forSubject(type, id);
    }
}
