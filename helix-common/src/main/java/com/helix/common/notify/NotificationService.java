package com.helix.common.notify;

import com.helix.common.http.HelixRestClients;
import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The governed notification lane. {@link #enqueue} resolves an {@code EMAIL_TEMPLATE},
 * renders it deterministically from caller-supplied (already-authoritative) figures,
 * persists an idempotent outbox row, dispatches it through the pluggable
 * {@link NotificationTransport} (default {@link OutboxTransport}), and stamps a
 * {@code NOTIFICATION_ENQUEUED} SYSTEM audit event alongside. No AI, no figure mutation.
 *
 * <p>Idempotent per {@code (eventType, subjectRef, dedupeKey)} — re-firing a sweep returns
 * the existing row. A missing template degrades to a raw fallback body (never throws), and
 * a transport failure marks the row FAILED without propagating. Callers should still wrap
 * {@code enqueue} in a try/catch so a notification never fails the business operation.</p>
 *
 * <p><b>Schedule-later</b>: the {@code enqueue(cmd, actor, scheduleAt)} overload persists a
 * SCHEDULED row (no transport dispatch) when {@code scheduleAt} is in the future; the
 * {@link NotificationSweeper} (or {@code POST /api/notifications/sweep}) dispatches it once
 * due via {@link #dispatchDueScheduled()}. A null/past {@code scheduleAt} keeps the original
 * immediate-dispatch behaviour byte-identical.</p>
 *
 * <p><b>Auto-reminders</b>: when the NOTIFICATION_ROUTE master payload for the eventType
 * carries {@code {reminderEveryHours, maxReminders}} (or the caller passes them explicitly),
 * the row is marked reminder-eligible and {@link #sweepReminders()} re-enqueues reminder
 * notifications as NEW rows with the dedupeKey suffixed {@code #r<N>} — idempotent per
 * suffix, capped by {@code maxReminders}. Reminder rows never carry reminder config
 * themselves (no reminder-of-reminder chains).</p>
 */
@Service
public class NotificationService {

    private static final Logger log = LoggerFactory.getLogger(NotificationService.class);
    private static final Pattern TOKEN = Pattern.compile("\\{\\{\\s*([a-zA-Z0-9_.]+)\\s*}}");
    private static final SecureRandom RANDOM = new SecureRandom();
    /** Default relative base for the approve/reject action links rendered into the body. */
    private static final String DEFAULT_ACTION_LINK_BASE = "/api/notifications/action/";

    private final NotificationRepository repo;
    private final AuditService audit;
    private final NotificationTransport transport;
    private final ObjectProvider<NotificationTemplateResolver> resolver;
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    public NotificationService(NotificationRepository repo, AuditService audit,
                               NotificationTransport transport,
                               ObjectProvider<NotificationTemplateResolver> resolver) {
        this.repo = repo;
        this.audit = audit;
        this.transport = transport;
        this.resolver = resolver;
    }

    /**
     * A notification to enqueue; {@code recipientRoles}/{@code jurisdiction}/{@code recipients}
     * may be null. {@code recipients} are explicit addressees (an email/phone used verbatim, or an
     * actor name resolved via the NOTIFICATION_CONTACT master) — additive over the role-based
     * routing and only consulted by a real transport. The 8-arg constructor (no explicit
     * recipients) preserves every existing caller unchanged.
     */
    public record Enqueue(String eventType, String templateKey, String subjectType, String subjectRef,
                          String dedupeKey, String jurisdiction, Map<String, Object> vars,
                          List<String> recipientRoles, List<String> recipients) {

        /** Back-compat: enqueue with role-based routing only (no explicit recipient addresses). */
        public Enqueue(String eventType, String templateKey, String subjectType, String subjectRef,
                       String dedupeKey, String jurisdiction, Map<String, Object> vars,
                       List<String> recipientRoles) {
            this(eventType, templateKey, subjectType, subjectRef, dedupeKey, jurisdiction, vars,
                    recipientRoles, null);
        }
    }

    /**
     * Opt-in actionable-approval config (email-actionable approve/reject, CLoM F12). When passed to
     * {@link #enqueue(Enqueue, String, Instant, Integer, Integer, ApprovalAction)} the row is minted
     * two one-time approve/reject tokens (single-use, hashed at rest exactly like the query
     * external-response token) and the approve/reject links are injected into the render vars
     * BEFORE rendering so they land in the outbound body. This is strictly additive: no existing
     * caller passes it, so every ordinary notification stays byte-identical.
     *
     * @param linkBaseUrl    optional base for the rendered human-facing action links
     *                       (default {@code /api/notifications/action/}); the raw token is appended
     * @param approveRouteUrl optional absolute callback URL POSTed fail-soft when APPROVE is recorded
     * @param rejectRouteUrl  optional absolute callback URL POSTed fail-soft when REJECT is recorded
     */
    public record ApprovalAction(String linkBaseUrl, String approveRouteUrl, String rejectRouteUrl) {
    }

    @Transactional
    public Notification enqueue(Enqueue cmd, String actor) {
        return enqueue(cmd, actor, null);
    }

    /**
     * Fail-soft enqueue: the shared form of the {@code safeNotify} wrapper every caller writes by
     * hand. Returns empty instead of propagating, so a notification cannot fail the business
     * operation that triggered it.
     *
     * <p><b>Exactly what this does and does not guarantee.</b> The failure mode that actually
     * happens in production — the transport cannot deliver — never reaches here: {@link
     * #dispatchAndRecord} catches it and the row is persisted {@code FAILED}, so the caller's
     * transaction commits with the failure recorded. This wrapper additionally absorbs
     * PRE-PERSISTENCE failures (template resolution, token rendering, recipient routing), which is
     * the case the {@code Optional.empty()} return exists for.</p>
     *
     * <p>It deliberately does NOT promise to rescue a failure at the persistence layer. This method
     * joins the caller's transaction — SQLite is single-writer, so {@code REQUIRES_NEW} would
     * deadlock the one-connection pool — and per the JPA contract an {@code EntityManager} must be
     * discarded once it has thrown, so a failed {@code repo.save} leaves the transaction
     * rollback-only and the caller's own commit will fail. That is the honest outcome: better than
     * committing business rows through a broken session. Callers should describe their guarantee in
     * those terms rather than as "any notification failure is survivable".</p>
     */
    @Transactional
    public Optional<Notification> enqueueFailSoft(Enqueue cmd, String actor) {
        try {
            return Optional.ofNullable(enqueue(cmd, actor, null));
        } catch (Exception e) {
            log.warn("notification enqueue failed for {} ({}) — business operation unaffected",
                    cmd == null ? "(null)" : cmd.eventType(), e.getMessage());
            return Optional.empty();
        }
    }

    /**
     * Drops the cached {@code EMAIL_TEMPLATE} / {@code NOTIFICATION_ROUTE} snapshot so a
     * just-approved master edit (a new template, or a new stage binding on an existing one) takes
     * effect immediately instead of after the TTL. Mirrors
     * {@code POST /api/governance/ai/cache/invalidate}. Never throws; a no-op where no resolver
     * bean exists (config-service base-url unset).
     */
    public boolean invalidateTemplateCache() {
        NotificationTemplateResolver r = resolver.getIfAvailable();
        if (r == null) return false;
        r.invalidate();
        return true;
    }

    /**
     * Enqueue with optional deferred dispatch: a future {@code scheduleAt} persists the row
     * SCHEDULED (transport dispatch deferred to the sweep); null/past dispatches immediately
     * exactly as {@link #enqueue(Enqueue, String)} always has.
     */
    @Transactional
    public Notification enqueue(Enqueue cmd, String actor, Instant scheduleAt) {
        return enqueue(cmd, actor, scheduleAt, null, null);
    }

    /**
     * Full overload: explicit {@code reminderEveryHours}/{@code maxReminders} (both required
     * to take effect) override the NOTIFICATION_ROUTE master's reminder policy for this row.
     */
    @Transactional
    public Notification enqueue(Enqueue cmd, String actor, Instant scheduleAt,
                                Integer reminderEveryHours, Integer maxReminders) {
        return enqueueInternal(cmd, actor, scheduleAt, reminderEveryHours, maxReminders, true, null, null);
    }

    /**
     * Enqueue on a named CHANNEL (Theme J: an applicant's governed channel preference, {@code EMAIL} or {@code SMS}).
     * The row's {@code channel} is stamped so the transport router delivers it on that channel only; everything else
     * is {@link #enqueue(Enqueue, String)}. A null / blank channel is the default ({@code EMAIL}) — byte-identical.
     */
    @Transactional
    public Notification enqueueOnChannel(Enqueue cmd, String actor, String channel) {
        return enqueueInternal(cmd, actor, null, null, null, true, null, channel);
    }

    /**
     * Actionable-approval overload (CLoM F12): a non-null {@code approval} mints one-time
     * approve/reject tokens, injects the links into the render vars, and persists their hashes on
     * the row so the addressed recipient can approve/reject straight from the notification. A null
     * {@code approval} is exactly {@link #enqueue(Enqueue, String, Instant, Integer, Integer)} —
     * every existing caller is unaffected.
     */
    @Transactional
    public Notification enqueue(Enqueue cmd, String actor, Instant scheduleAt,
                                Integer reminderEveryHours, Integer maxReminders,
                                ApprovalAction approval) {
        return enqueueInternal(cmd, actor, scheduleAt, reminderEveryHours, maxReminders, true, approval, null);
    }

    private Notification enqueueInternal(Enqueue cmd, String actor, Instant scheduleAt,
                                         Integer reminderEveryHours, Integer maxReminders,
                                         boolean applyRouteReminderPolicy, ApprovalAction approval,
                                         String channel) {
        String idem = cmd.eventType() + "|" + safe(cmd.subjectRef()) + "|" + safe(cmd.dedupeKey());
        // G1: on PostgreSQL a concurrent enqueue of the same key waits here and then reads the first one; a no-op on
        // SQLite, where the single connection already serialised it. uq_notify_idem is the database backstop.
        if (keyedLock != null) keyedLock.lock("notification", idem);
        Notification existing = repo.findByIdempotencyKey(idem).orElse(null);
        if (existing != null) return existing;   // idempotent — never duplicate

        // Actionable approve/reject (CLoM F12): mint the one-time tokens BEFORE rendering so the
        // links land in the body (mirrors the query external-response token). Plain notifications
        // pass approval == null and this block is skipped — the vars/body are byte-identical.
        Map<String, Object> vars = new LinkedHashMap<>(cmd.vars() == null ? Map.of() : cmd.vars());
        String rawApprove = null;
        String rawReject = null;
        if (approval != null) {
            rawApprove = newActionToken();
            rawReject = newActionToken();
            String base = (approval.linkBaseUrl() != null && !approval.linkBaseUrl().isBlank())
                    ? approval.linkBaseUrl() : DEFAULT_ACTION_LINK_BASE;
            vars.put("approveToken", rawApprove);
            vars.put("rejectToken", rawReject);
            vars.put("approveLink", base + rawApprove);
            vars.put("rejectLink", base + rawReject);
        }
        NotificationTemplateResolver r = resolver.getIfAvailable();
        String subject, body;
        boolean templateFound = false;
        if (r != null) {
            var tpl = r.template(cmd.templateKey(), cmd.jurisdiction());
            if (tpl.isPresent()) {
                subject = render(tpl.get().subject(), vars);
                body = render(tpl.get().body(), vars);
                templateFound = true;
            } else {
                subject = fallbackSubject(cmd);
                body = fallbackBody(cmd, vars);
            }
        } else {
            subject = fallbackSubject(cmd);
            body = fallbackBody(cmd, vars);
        }
        if (!templateFound) {
            safeAudit("NOTIFICATION_TEMPLATE_MISSING", cmd.subjectType(), cmd.subjectRef(),
                    "No EMAIL_TEMPLATE '" + cmd.templateKey() + "' — raw fallback body used",
                    Map.of("templateKey", String.valueOf(cmd.templateKey()), "eventType", cmd.eventType()));
        }

        List<String> roles = cmd.recipientRoles() != null && !cmd.recipientRoles().isEmpty()
                ? cmd.recipientRoles()
                : (r == null ? List.of() : r.recipientRoles(cmd.eventType(), cmd.jurisdiction()));

        Notification n = new Notification();
        n.setEventType(cmd.eventType());
        if (channel != null && !channel.isBlank()) n.setChannel(channel.strip().toUpperCase(java.util.Locale.ROOT));
        n.setSubjectType(cmd.subjectType());
        n.setSubjectRef(cmd.subjectRef());
        n.setDedupeKey(cmd.dedupeKey());
        n.setIdempotencyKey(idem);
        n.setTemplateKey(cmd.templateKey());
        n.setRecipientRoles(roles);
        n.setRecipients(cmd.recipients());   // explicit addressees (null for role-only callers — unchanged)
        // Governance: the raw one-time token must never be persisted or serialised (only its hash is,
        // mirroring QueryThread.responseToken). Redact it from the stored rendered copy and strip the
        // token/link entries from the persisted vars; the raw token/link ride out only on the transient
        // carriers set on the returned object below (delivered out-of-band by the transport).
        String rawApproveLink = (String) vars.get("approveLink");
        String rawRejectLink = (String) vars.get("rejectLink");
        if (rawApprove != null && subject != null) subject = subject.replace(rawApprove, "***");
        if (rawApprove != null && body != null) body = body.replace(rawApprove, "***");
        if (rawReject != null && subject != null) subject = subject.replace(rawReject, "***");
        if (rawReject != null && body != null) body = body.replace(rawReject, "***");
        Map<String, Object> storedVars = new LinkedHashMap<>(vars);
        storedVars.keySet().removeAll(List.of("approveToken", "rejectToken", "approveLink", "rejectLink"));
        n.setRenderedSubject(subject);
        n.setRenderedBody(body);
        n.setVars(storedVars);
        n.setTransport(transport.name());
        n.setStatus("PENDING");
        n.setCreatedBy(actor == null ? "system" : actor);
        applyReminderConfig(n, cmd, r, reminderEveryHours, maxReminders, applyRouteReminderPolicy);

        if (approval != null) {
            // Persist only the token HASHES. The raw tokens/links are set on the TRANSIENT carriers of
            // this in-memory object so the enqueuer / a real outbound transport can deliver them
            // out-of-band; they are never persisted, so a later GET of the outbox cannot return a
            // usable token. Mark the row PENDING; the route URLs are stored (JsonIgnore) for the
            // fail-soft callback on decide.
            n.setApproveTokenHash(hashToken(rawApprove));
            n.setRejectTokenHash(hashToken(rawReject));
            n.setActionState("PENDING");
            n.setActionApproveUrl(approval.approveRouteUrl());
            n.setActionRejectUrl(approval.rejectRouteUrl());
            n.setApproveToken(rawApprove);
            n.setRejectToken(rawReject);
            n.setApproveLink(rawApproveLink);
            n.setRejectLink(rawRejectLink);
        }

        if (scheduleAt != null && scheduleAt.isAfter(Instant.now())) {
            n.setStatus("SCHEDULED");
            n.setScheduledFor(scheduleAt);
            Notification scheduled = repo.save(n);
            safeAudit("NOTIFICATION_SCHEDULED", cmd.subjectType(), cmd.subjectRef(),
                    "%s notification SCHEDULED for %s via %s%s".formatted(cmd.eventType(), scheduleAt,
                            scheduled.getTransport(), roles.isEmpty() ? "" : " to " + String.join(", ", roles)),
                    Map.of("eventType", cmd.eventType(), "templateKey", String.valueOf(cmd.templateKey()),
                            "status", scheduled.getStatus(), "scheduledFor", String.valueOf(scheduleAt),
                            "recipientRoles", roles, "notificationId", scheduled.getId()));
            return scheduled;
        }

        Notification saved = repo.save(n);
        dispatchAndRecord(saved);
        Notification done = repo.save(saved);

        safeAudit("NOTIFICATION_ENQUEUED", cmd.subjectType(), cmd.subjectRef(),
                "%s notification %s via %s%s".formatted(cmd.eventType(), done.getStatus(),
                        done.getTransport(), roles.isEmpty() ? "" : " to " + String.join(", ", roles)),
                Map.of("eventType", cmd.eventType(), "templateKey", String.valueOf(cmd.templateKey()),
                        "status", done.getStatus(), "transport", done.getTransport(),
                        "recipientRoles", roles, "notificationId", done.getId()));
        return done;
    }

    /** Runs the transport and records the outcome on the row. Never throws. */
    private void dispatchAndRecord(Notification saved) {
        try {
            NotificationTransport.Result res = transport.dispatch(saved);
            saved.setStatus(res.status());
            saved.setProviderRef(res.providerRef());
            saved.setFailureReason(res.failureReason());
            if ("SENT".equals(res.status())) saved.setSentAt(Instant.now());
        } catch (Exception e) {
            saved.setStatus("FAILED");
            saved.setFailureReason(UpstreamErrors.reason(e));
            log.warn("notification transport failed for {} ({})", saved.getIdempotencyKey(), e.getMessage());
        }
    }

    /**
     * Marks the row reminder-eligible when the caller passed an explicit cadence+cap, or —
     * for non-reminder rows — when the NOTIFICATION_ROUTE payload carries
     * {@code {reminderEveryHours, maxReminders}}. Both values are required; never throws.
     */
    private void applyReminderConfig(Notification n, Enqueue cmd, NotificationTemplateResolver r,
                                     Integer reminderEveryHours, Integer maxReminders,
                                     boolean applyRouteReminderPolicy) {
        Integer every = reminderEveryHours;
        Integer max = maxReminders;
        if ((every == null || max == null) && applyRouteReminderPolicy && r != null) {
            try {
                var policy = r.reminderPolicy(cmd.eventType(), cmd.jurisdiction());
                if (policy.isPresent()) {
                    every = policy.get().reminderEveryHours();
                    max = policy.get().maxReminders();
                }
            } catch (Exception e) {
                log.warn("reminder policy lookup failed for {} ({})", cmd.eventType(), e.getMessage());
            }
        }
        if (every == null || max == null || every < 0 || max <= 0) return;
        n.setReminderEveryHours(every);
        n.setMaxReminders(max);
        n.setRemindersSent(0);
    }

    // =============================================================== sweep jobs

    /**
     * Sweep job (a): dispatch SCHEDULED rows whose {@code scheduledFor} has arrived through
     * the normal transport path, flipping them to the normal recorded status (SENT/FAILED).
     * Returns the number of rows dispatched. Short transaction; safe to re-run (a dispatched
     * row leaves the SCHEDULED state, so re-running is a no-op).
     */
    @Transactional
    public int dispatchDueScheduled() {
        List<Notification> due = repo.findByStatusAndScheduledForLessThanEqualOrderByIdAsc(
                "SCHEDULED", Instant.now());
        int dispatched = 0;
        for (Notification n : due) {
            dispatchAndRecord(n);
            Notification done = repo.save(n);
            safeAudit("NOTIFICATION_DISPATCHED", done.getSubjectType(), done.getSubjectRef(),
                    "Scheduled %s notification dispatched %s via %s".formatted(done.getEventType(),
                            done.getStatus(), done.getTransport()),
                    Map.of("eventType", done.getEventType(), "status", done.getStatus(),
                            "scheduledFor", String.valueOf(done.getScheduledFor()),
                            "notificationId", done.getId()));
            dispatched++;
        }
        return dispatched;
    }

    /**
     * Sweep job (b): for dispatched (SENT) rows explicitly marked reminder-eligible, enqueue
     * a NEW reminder notification with the dedupeKey suffixed {@code #r<N>} once the cadence
     * ({@code reminderEveryHours}; 0 = every sweep) has elapsed, capped by {@code maxReminders}.
     * Idempotent — the suffixed dedupeKey dedupes re-runs, and the parent's counters advance
     * only when a reminder is due. Reminder rows never carry reminder config themselves.
     * Returns the number of reminders created.
     */
    @Transactional
    public int sweepReminders() {
        Instant now = Instant.now();
        int created = 0;
        for (Notification parent : repo.findByStatusAndReminderEveryHoursIsNotNullOrderByIdAsc("SENT")) {
            Integer every = parent.getReminderEveryHours();
            Integer max = parent.getMaxReminders();
            if (every == null || max == null) continue;
            int sent = parent.getRemindersSent() == null ? 0 : parent.getRemindersSent();
            if (sent >= max) {                               // capped — retire from future scans
                parent.setReminderEveryHours(null);
                repo.save(parent);
                continue;
            }
            Instant baseline = parent.getLastReminderAt() != null ? parent.getLastReminderAt()
                    : (parent.getSentAt() != null ? parent.getSentAt() : parent.getCreatedAt());
            if (baseline == null || baseline.plusSeconds(every * 3600L).isAfter(now)) continue; // not due
            int seq = sent + 1;
            Map<String, Object> vars = new LinkedHashMap<>(
                    parent.getVars() == null ? Map.<String, Object>of() : parent.getVars());
            vars.put("reminderNumber", seq);
            vars.put("reminderOfNotificationId", parent.getId());
            // Jurisdiction is not persisted on the row; reminders render the default-jurisdiction template.
            Enqueue reminder = new Enqueue(parent.getEventType(), parent.getTemplateKey(),
                    parent.getSubjectType(), parent.getSubjectRef(),
                    safe(parent.getDedupeKey()) + "#r" + seq, null, vars, parent.getRecipientRoles());
            enqueueInternal(reminder, "system", null, null, null, false, null, parent.getChannel());
            parent.setRemindersSent(seq);
            parent.setLastReminderAt(now);
            if (seq >= max) parent.setReminderEveryHours(null);   // reached cap — retire from future scans
            repo.save(parent);
            created++;
        }
        return created;
    }

    /**
     * Lists the outbox, filtered by any COMBINATION of status / eventType / subjectRef.
     *
     * <p>The filters are <b>conjunctive</b>: every supplied one is applied. They used to be
     * mutually exclusive — the first non-blank parameter won and the others were silently discarded
     * — so {@code ?eventType=X&subjectRef=Y} answered with every X regardless of subject. A caller
     * cannot tell a filter was ignored, which is the dangerous part: the notification centre would
     * show another borrower's rows under a subject filter, and a test asserting "one row for this
     * subject" passes alone and fails the moment anything else in the system emits the same event.
     *
     * <p><b>What is bounded and what is not.</b> The most selective supplied filter drives the
     * query — a subjectRef (one borrower/deal) is narrower than an eventType (that event across
     * every subject), which is narrower than a status — and any remaining filter is applied over
     * its rows:
     * <ul>
     *   <li><b>{@code subjectRef}, alone or combined — UNBOUNDED and exact</b>
     *       ({@link NotificationRepository#findBySubjectRefOrderByIdDesc}). This is the audit-shaped
     *       question, "every notification ever sent about this borrower", and it must answer with
     *       all of them. It used to be served by scanning the most recent 200 rows, so on a busy
     *       outbox anything older simply vanished from the answer with nothing to tell the caller it
     *       had been truncated.</li>
     *   <li><b>{@code eventType} or {@code status} with no subjectRef — UNBOUNDED</b>, via their
     *       own derived finders.</li>
     *   <li><b>No filter at all — BOUNDED</b> to the most recent 200 rows
     *       ({@link NotificationRepository#findTop200ByOrderByIdDesc}). That is the notification-centre
     *       bell's recent-activity window, where a fixed window is the point, and it is now the only
     *       bounded path in this method.</li>
     * </ul>
     */
    @Transactional(readOnly = true)
    public List<Notification> list(String status, String eventType, String subjectRef) {
        String st = blankToNull(status);
        String ev = blankToNull(eventType);
        String ref = blankToNull(subjectRef);
        List<Notification> base;
        if (ref != null) {
            base = repo.findBySubjectRefOrderByIdDesc(ref);             // unbounded + exact
        } else if (ev != null) {
            base = repo.findByEventTypeOrderByIdDesc(ev);               // unbounded
        } else if (st != null) {
            base = repo.findByStatusOrderByIdDesc(st.toUpperCase());    // unbounded
        } else {
            return repo.findTop200ByOrderByIdDesc();                    // the only bounded path
        }
        int supplied = (st == null ? 0 : 1) + (ev == null ? 0 : 1) + (ref == null ? 0 : 1);
        if (supplied == 1) {
            return base;   // the driving finder already answered exactly; nothing left to narrow by
        }
        List<Notification> out = new ArrayList<>();
        for (Notification n : base) {
            if (st != null && !st.equalsIgnoreCase(n.getStatus())) continue;
            if (ev != null && !ev.equals(n.getEventType())) continue;
            if (ref != null && !ref.equals(n.getSubjectRef())) continue;
            out.add(n);
        }
        return out;
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s;
    }

    @Transactional(readOnly = true)
    public Notification get(Long id) {
        return repo.findById(id).orElse(null);
    }

    // =============================================================== read-state (notification-center)

    /**
     * Count of unread notifications, optionally scoped to a {@code recipient} and/or {@code role}.
     * With no scope this is a fast {@code COUNT(*) WHERE read_at IS NULL}; with a scope the unread
     * rows are filtered in code because recipients/roles are persisted as JSON list columns.
     * Purely additive — enqueue/dispatch/reminder paths are untouched.
     */
    @Transactional(readOnly = true)
    public long unreadCount(String recipient, String role) {
        boolean noScope = (recipient == null || recipient.isBlank()) && (role == null || role.isBlank());
        if (noScope) return repo.countByReadAtIsNull();
        return repo.findByReadAtIsNullOrderByIdDesc().stream()
                .filter(n -> addressedTo(n, recipient, role))
                .count();
    }

    /**
     * Mark one notification read (human action, X-Actor). Idempotent — an already-read row keeps
     * its original {@code readAt}/{@code readBy}. Never deletes; the row stays in the outbox list.
     *
     * <p><b>Recipient ownership.</b> An enumerable id is not enough: to flip an unread row to read
     * the actor must be one of the row's {@code recipients} or hold one of its {@code recipientRoles}
     * (else {@code 403}). An already-read row is returned unchanged for any caller — there is no
     * read-state to flip, so idempotency is preserved without opening a forgery surface.</p>
     */
    @Transactional
    public Notification markRead(Long id, String actor) {
        Notification n = repo.findById(id).orElse(null);
        if (n == null) return null;
        if (n.getReadAt() != null) return n;            // idempotent — already read stays read (no flip to guard)
        String by = actor == null || actor.isBlank() ? "system" : actor;
        if (!addressedTo(n, by, by)) {
            throw ApiException.forbiddenAutonomy("Actor '" + by + "' is not a recipient of notification "
                    + id + " and cannot mark it read");
        }
        n.setReadAt(Instant.now());
        n.setReadBy(by);
        Notification saved = repo.save(n);
        safeHumanAudit(by, "NOTIFICATION_READ", saved.getSubjectType(), saved.getSubjectRef(),
                "%s notification marked read".formatted(saved.getEventType()),
                Map.of("eventType", String.valueOf(saved.getEventType()), "notificationId", saved.getId(),
                        "readBy", by));
        return saved;
    }

    /**
     * Mark every unread notification read that the {@code actor} is actually a recipient of (by id
     * or by one of its {@code recipientRoles}) — never someone else's inbox. An optional
     * {@code recipient} param can narrow further within the actor's own notifications. Returns how
     * many rows flipped. Idempotent — already-read rows are skipped, so re-running returns 0.
     */
    @Transactional
    public int markAllRead(String recipient, String actor) {
        String by = actor == null || actor.isBlank() ? "system" : actor;
        Instant now = Instant.now();
        boolean scoped = recipient != null && !recipient.isBlank();
        int count = 0;
        for (Notification n : repo.findByReadAtIsNullOrderByIdDesc()) {
            if (!addressedTo(n, by, by)) continue;                       // actor may only clear its own
            if (scoped && !addressedTo(n, recipient, recipient)) continue; // optional caller narrowing
            n.setReadAt(now);
            n.setReadBy(by);
            repo.save(n);
            count++;
        }
        if (count > 0) {
            safeHumanAudit(by, "NOTIFICATION_READ_ALL", "Notification", scoped ? recipient : "all",
                    "%d notification(s) marked read".formatted(count),
                    Map.of("count", count, "recipient", scoped ? recipient : ""));
        }
        return count;
    }

    // =============================================================== email-actionable approve/reject (F12)

    /**
     * Record the addressed recipient's approve/reject decision straight from the one-time link in an
     * actionable-approval notification (CLoM F12). The path {@code token} is the sole credential —
     * possession of it IS proof the caller is the addressed recipient the link was mailed to (SoD),
     * mirroring the query external-response callback.
     *
     * <p><b>Token governance.</b> The token is looked up by its SHA-256 hash against the live
     * approve/reject hashes. A blank/unknown/expired/replayed token resolves to nothing (the hashes
     * are cleared on the first decision) and is a {@code 403 forbiddenAutonomy}. A row that is no
     * longer {@code PENDING} an action is likewise a {@code 403}. On success BOTH hashes are cleared
     * so a replay of either link — approve OR reject — is rejected (single-use per notification), the
     * decision + comment are stamped {@code audit.human}, and any configured subject callback URL is
     * POSTed best-effort ({@link #routeDecision}); routing degrading NEVER unwinds the recorded human
     * intent.</p>
     */
    @Transactional
    public Notification recordAction(String token, String comment, String actor) {
        String who = (actor == null || actor.isBlank()) ? "external" : actor;
        if (token == null || token.isBlank()) {
            throw ApiException.forbiddenAutonomy("A notification action link requires its one-time token");
        }
        String hash = hashToken(token);
        Notification n = repo.findByApproveTokenHash(hash).orElse(null);
        String kind = "APPROVE";
        if (n == null) {
            n = repo.findByRejectTokenHash(hash).orElse(null);
            kind = "REJECT";
        }
        if (n == null || !"PENDING".equals(n.getActionState())) {
            // Unknown / expired / already-actioned / replayed — the link is single-use.
            throw ApiException.forbiddenAutonomy(
                    "Invalid, expired or already-used notification action link — it is single-use");
        }
        boolean approved = "APPROVE".equals(kind);
        n.setActionState(approved ? "APPROVED" : "REJECTED");
        n.setActionKind(kind);
        n.setActionActor(who);
        n.setActionComment(comment);
        n.setActionDecidedAt(Instant.now());
        n.setApproveTokenHash(null);   // single-use — both links die on the first recorded decision
        n.setRejectTokenHash(null);
        Notification saved = repo.save(n);

        safeHumanAudit(who, approved ? "NOTIFICATION_ACTION_APPROVE" : "NOTIFICATION_ACTION_REJECT",
                saved.getSubjectType(), saved.getSubjectRef(),
                "%s notification %s by %s via one-time action link".formatted(
                        saved.getEventType(), approved ? "APPROVED" : "REJECTED", who),
                Map.of("eventType", String.valueOf(saved.getEventType()), "notificationId", saved.getId(),
                        "decision", approved ? "APPROVE" : "REJECT", "actor", who,
                        "comment", comment == null ? "" : comment));

        // Best-effort fan-out to the subject's decision endpoint / mirrored work-item. Fail-soft:
        // the human intent is already durably recorded above — routing is never allowed to unwind it.
        routeDecision(approved ? saved.getActionApproveUrl() : saved.getActionRejectUrl(),
                approved ? "APPROVE" : "REJECT", comment, who, saved);
        return saved;
    }

    /**
     * Best-effort POST of a recorded decision to an absolute subject callback URL. Never throws
     * (a routing outage can never fail the business operation), mirroring {@code TaskClient}.
     */
    private void routeDecision(String url, String decision, String comment, String actor, Notification n) {
        if (url == null || url.isBlank()) return;
        try {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("decision", decision);
            body.put("comment", comment == null ? "" : comment);
            body.put("actor", actor);
            body.put("subjectType", n.getSubjectType());
            body.put("subjectRef", n.getSubjectRef());
            body.put("eventType", n.getEventType());
            HelixRestClients.build("common.notification-action-route", null).post().uri(url)
                    .header("X-Actor", actor == null ? "system" : actor)
                    .body(body)
                    .retrieve().toBodilessEntity();
        } catch (Exception e) {
            log.warn("notification action routing to {} skipped ({})", url, e.getMessage());
        }
    }

    /** True iff a row is addressed to {@code recipient} or {@code role} (either JSON list may carry it). */
    private static boolean addressedTo(Notification n, String recipient, String role) {
        if (listHas(n.getRecipients(), recipient) || listHas(n.getRecipientRoles(), recipient)) return true;
        return listHas(n.getRecipientRoles(), role) || listHas(n.getRecipients(), role);
    }

    private static boolean listHas(List<String> list, String value) {
        return value != null && !value.isBlank() && list != null && list.contains(value);
    }

    private String render(String template, Map<String, Object> vars) {
        if (template == null) return "";
        Matcher m = TOKEN.matcher(template);
        StringBuilder sb = new StringBuilder();
        while (m.find()) {
            Object v = vars.get(m.group(1));
            m.appendReplacement(sb, Matcher.quoteReplacement(v == null ? "" : String.valueOf(v)));
        }
        m.appendTail(sb);
        return sb.toString();
    }

    private String fallbackSubject(Enqueue cmd) {
        return cmd.eventType().replace('_', ' ') + (cmd.subjectRef() == null ? "" : " — " + cmd.subjectRef());
    }

    /**
     * The body when no EMAIL_TEMPLATE renders one: the event and subject, then one {@code "Label: value"}
     * line per variable — a list joined with {@code ", "}, a map as {@code "Key value"} pairs — never a
     * {@code key=value} dump or a Java collection's toString.
     */
    private String fallbackBody(Enqueue cmd, Map<String, Object> vars) {
        StringBuilder sb = new StringBuilder(cmd.eventType().replace('_', ' '));
        if (cmd.subjectRef() != null) sb.append(" for ").append(cmd.subjectRef());
        if (!vars.isEmpty()) sb.append('\n').append(HumanText.lines(vars));
        return sb.toString();
    }

    private void safeAudit(String eventType, String subjectType, String subjectRef, String summary,
                           Map<String, Object> detail) {
        try {
            audit.engine(eventType, subjectType, subjectRef, summary, detail);
        } catch (Exception e) {
            log.warn("could not stamp {} audit ({})", eventType, e.getMessage());
        }
    }

    /** HUMAN-actor variant for the read-state gates (a named user clicked "read"). Never throws. */
    private void safeHumanAudit(String actor, String eventType, String subjectType, String subjectRef,
                                String summary, Map<String, Object> detail) {
        try {
            audit.human(actor, eventType, subjectType, subjectRef, summary, detail);
        } catch (Exception e) {
            log.warn("could not stamp {} audit ({})", eventType, e.getMessage());
        }
    }

    /** A cryptographically-random, URL-safe one-time action token (256 bits of entropy). */
    private static String newActionToken() {
        byte[] bytes = new byte[32];
        RANDOM.nextBytes(bytes);
        return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
    }

    /** SHA-256 (hex) of a raw token — only the hash is ever persisted on the row. */
    private static String hashToken(String raw) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(md.digest(raw.getBytes(StandardCharsets.UTF_8)));
        } catch (Exception e) {
            throw new IllegalStateException("SHA-256 unavailable", e);   // never on a standard JRE
        }
    }

    private static String safe(String s) {
        return s == null ? "" : s;
    }
}
