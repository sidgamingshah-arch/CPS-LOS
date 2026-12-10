package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.notify.NotificationService;
import com.helix.common.web.ApiException;
import com.helix.decision.client.LimitClient;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.entity.Covenant;
import com.helix.decision.entity.CovenantAction;
import com.helix.decision.entity.CovenantSchedule;
import com.helix.decision.entity.CovenantTest;
import com.helix.decision.repo.CovenantActionRepository;
import com.helix.decision.repo.CovenantRepository;
import com.helix.decision.repo.CovenantScheduleRepository;
import com.helix.decision.repo.CovenantTestRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDate;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Covenant tracking workflow (PRD Covenant Tracking module). Each covenant gets a
 * monitoring schedule (frequency, period, grace). Driving the due date forwards
 * tests the covenant against the latest spread ratios and updates the state
 * machine: SCHEDULED → COMPLIANT / BREACHED / OVERDUE → WAIVED / EXTENDED.
 * Extensions and waivers go through a maker-checker request/decision flow with SoD.
 */
@Service
public class CovenantWorkflowService {

    private static final String SCHEDULED = "SCHEDULED";
    private static final String COMPLIANT = "COMPLIANT";
    private static final String BREACHED = "BREACHED";
    private static final String OVERDUE = "OVERDUE";
    private static final String WAIVED = "WAIVED";
    private static final String EXTENDED = "EXTENDED";
    /**
     * The metric the covenant is written on is absent from the deal's latest ratios. The period
     * was NOT tested: no {@link CovenantTest} row is written (there is no observed figure to put in
     * it — the old code wrote 0.0, which reads as COMPLIANT for every {@code <=} covenant), and the
     * due date does NOT advance, so the period stays owed until a figure exists.
     */
    private static final String NOT_TESTABLE = "NOT_TESTABLE";

    /** G1: the row lock behind this service's human decision gates on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    private final CovenantScheduleRepository schedules;
    private final CovenantActionRepository actions;
    private final CovenantRepository covenants;
    private final CovenantTestRepository tests;
    private final UpstreamClient upstream;
    private final LimitClient limits;
    private final AuditService audit;
    private final NotificationService notifications;

    public CovenantWorkflowService(CovenantScheduleRepository schedules, CovenantActionRepository actions,
                                   CovenantRepository covenants, CovenantTestRepository tests,
                                   UpstreamClient upstream, LimitClient limits, AuditService audit,
                                   NotificationService notifications) {
        this.schedules = schedules;
        this.actions = actions;
        this.covenants = covenants;
        this.tests = tests;
        this.upstream = upstream;
        this.limits = limits;
        this.audit = audit;
        this.notifications = notifications;
    }

    /** Enqueue a notification without ever failing the caller's business operation. */
    private void safeNotify(NotificationService.Enqueue cmd, String actor) {
        try {
            notifications.enqueue(cmd, actor);
        } catch (Exception e) {
            org.slf4j.LoggerFactory.getLogger(CovenantWorkflowService.class)
                    .warn("notification enqueue failed for {} ({})", cmd.eventType(), e.getMessage());
        }
    }

    /** Opens (or re-opens) a schedule for every active covenant on a deal. */
    @Transactional
    public List<CovenantSchedule> initialiseSchedules(String reference, LocalDate startDate, LocalDate endDate, String actor) {
        List<Covenant> covs = covenants.findByApplicationReference(reference).stream()
                .filter(Covenant::isActive).toList();
        List<CovenantSchedule> created = new ArrayList<>();
        for (Covenant c : covs) {
            if (schedules.findFirstByCovenantIdOrderByIdDesc(c.getId()).isPresent()) {
                continue;
            }
            CovenantSchedule s = new CovenantSchedule();
            s.setCovenantId(c.getId());
            s.setApplicationReference(reference);
            s.setMetric(c.getMetric());
            s.setTestFrequency(c.getTestFrequency() == null ? "QUARTERLY" : c.getTestFrequency());
            s.setStartDate(startDate);
            s.setEndDate(endDate);
            s.setCurrentDueDate(addPeriod(startDate, s.getTestFrequency()));
            s.setGraceDays(Math.max(0, c.getCurePeriodDays()));
            s.setStatus(SCHEDULED);
            created.add(schedules.save(s));
        }
        audit.engine("COVENANT_SCHEDULES_INIT", "Application", reference,
                "Initialised %d covenant schedule(s)".formatted(created.size()),
                Map.of("created", created.size()));
        return created;
    }

    @Transactional(readOnly = true)
    public List<CovenantSchedule> list(String reference) {
        return schedules.findByApplicationReferenceOrderByCurrentDueDateAsc(reference);
    }

    /**
     * Tests every schedule on the deal whose current period is DUE (currentDueDate <= today) against
     * the latest ratios, once, and advances that schedule by exactly one period. Deterministic date
     * rules (REVIEW-ASSESSMENT (i)#15):
     * <ul>
     *   <li>A schedule not yet due is not tested and its due date does not move — re-running the
     *       sweep is idempotent until the next period falls due (the old code tested every schedule
     *       on every call and pushed its due date a period further each time).</li>
     *   <li>A due date beyond the schedule's {@code endDate} is past the covenant's life: not tested.</li>
     *   <li>A schedule whose covenant has been deactivated is not tested.</li>
     *   <li>A missing ratio is {@code NOT_TESTABLE} — never 0.0 — with no test row and no advance.</li>
     *   <li>A schedule several periods behind is tested for its OLDEST owed period only; each run
     *       tests one period, because the latest ratios are one observation, not a history.</li>
     * </ul>
     * Only the schedules actually evaluated (tested or found NOT_TESTABLE) are returned.
     */
    @Transactional
    public List<CovenantSchedule> runDue(String reference, String actor) {
        List<CovenantSchedule> ss = schedules.findByApplicationReferenceOrderByCurrentDueDateAsc(reference);
        var inputs = upstream.creditInputs(reference);
        Map<String, Double> ratios = inputs.ratios() == null ? Map.of() : inputs.ratios();
        LocalDate today = LocalDate.now();
        List<CovenantSchedule> updated = new ArrayList<>();
        for (CovenantSchedule s : ss) {
            LocalDate due = s.getCurrentDueDate();
            if (due == null || due.isAfter(today)) {
                continue;                       // period not yet due — nothing to test, nothing to move
            }
            if (s.getEndDate() != null && due.isAfter(s.getEndDate())) {
                continue;                       // past the covenant's life
            }
            Covenant c = covenants.findById(s.getCovenantId()).orElse(null);
            if (c == null || !c.isActive()) continue;
            Double observedOrNull = ratios.get(s.getMetric());
            if (observedOrNull == null || observedOrNull.isNaN() || observedOrNull.isInfinite()) {
                // lastTestedAt is deliberately NOT touched: nothing was tested. The event is written
                // once per owed period (the due date is held, so a schedule already NOT_TESTABLE is
                // still on the same period) — a daily sweep must not flood the trail.
                boolean firstForPeriod = !NOT_TESTABLE.equals(s.getStatus());
                s.setStatus(NOT_TESTABLE);
                updated.add(schedules.save(s));
                if (!firstForPeriod) {
                    continue;
                }
                Map<String, Object> nt = new java.util.LinkedHashMap<>();
                nt.put("metric", c.getMetric());
                nt.put("status", NOT_TESTABLE);
                nt.put("dueDate", due.toString());
                nt.put("reason", "metric absent from the deal's latest ratios");
                nt.put("pastGrace", today.isAfter(due.plusDays(s.getGraceDays())));
                audit.engine("COVENANT_NOT_TESTABLE", "Application", reference,
                        "%s %s %s due %s: no observed %s on the latest spread -> NOT_TESTABLE (due date held)"
                                .formatted(c.getMetric(), c.getOperator(), c.getThreshold(), due, c.getMetric()),
                        nt);
                continue;
            }
            double observed = observedOrNull;
            boolean passed = satisfies(observed, c.getOperator(), c.getThreshold());
            CovenantTest t = new CovenantTest();
            t.setCovenantId(c.getId());
            t.setApplicationReference(reference);
            t.setMetric(c.getMetric());
            t.setOperator(c.getOperator());
            t.setThreshold(c.getThreshold());
            t.setObserved(observed);
            t.setPassed(passed);
            t.setSource(c.getSource() == null ? "borrower_management_accounts" : c.getSource());
            t.setBreachSeverity(c.getBreachSeverity());
            tests.save(t);
            String newStatus;
            if (passed) {
                newStatus = COMPLIANT;
            } else if (today.isAfter(due.plusDays(s.getGraceDays()))) {
                newStatus = OVERDUE;
            } else {
                newStatus = BREACHED;
            }
            LocalDate next = addPeriod(due, s.getTestFrequency());
            s.setStatus(newStatus);
            s.setLastTestedAt(today);
            s.setCurrentDueDate(next);
            updated.add(schedules.save(s));
            audit.engine("COVENANT_TESTED", "Application", reference,
                    "%s %s %s vs observed %.2f -> %s (period due %s, next %s)".formatted(c.getMetric(),
                            c.getOperator(), c.getThreshold(), observed, newStatus, due, next),
                    Map.of("metric", c.getMetric(), "passed", passed, "status", newStatus,
                            "periodDue", due.toString(), "nextDue", next.toString()));
            if (BREACHED.equals(newStatus) || OVERDUE.equals(newStatus)) {
                String action = c.getOnBreach() == null || c.getOnBreach().isEmpty()
                        ? "review" : String.join(", ", c.getOnBreach());
                safeNotify(new NotificationService.Enqueue("COVENANT_BREACH", "COVENANT_BREACH",
                        "Application", reference, "cov:" + c.getId() + ":test:" + due,
                        inputs.jurisdiction(), Map.of("borrower", inputs.counterpartyName(),
                        "metric", c.getMetric(), "operator", c.getOperator(), "threshold", c.getThreshold(),
                        "result", observed, "asOf", today.toString(), "action", action), null), actor);
            }
        }
        return updated;
    }

    /** Book-wide list of covenant schedules currently in breach or overdue (remediation is human-decided). */
    @Transactional(readOnly = true)
    public List<CovenantSchedule> breaches() {
        return schedules.findByStatusInOrderByCurrentDueDateAsc(List.of(BREACHED, OVERDUE));
    }

    /** Surfaces schedules whose next due date is within {@code days} days from today. */
    @Transactional(readOnly = true)
    public List<CovenantSchedule> upcoming(int days) {
        LocalDate today = LocalDate.now();
        LocalDate horizon = today.plusDays(Math.max(1, days));
        return schedules.findByCurrentDueDateBetweenAndStatusNot(today, horizon, WAIVED);
    }

    /** Emits a near-due alert per schedule (template-driven, audited). */
    @Transactional
    public int sendUpcomingAlerts(int days, String actor) {
        List<CovenantSchedule> due = upcoming(days);
        for (CovenantSchedule s : due) {
            // No NOTIFICATION_SENT claim here. The enqueue below records the truth on the trail —
            // NOTIFICATION_ENQUEUED, then NOTIFICATION_DISPATCHED with the actual outcome, FAILED
            // included. A hand-written "sent" line beside it can never be wrong, so on a delivery
            // failure the trail would carry both "sent" and "failed" for one event and an auditor
            // reading the first would conclude it went out.
            safeNotify(new NotificationService.Enqueue("COVENANT_DUE", "COVENANT_DUE",
                    "Application", s.getApplicationReference(),
                    "schedule:" + s.getId() + ":due:" + s.getCurrentDueDate(), null,
                    Map.of("borrower", s.getApplicationReference(), "metric", s.getMetric(),
                            "dueDate", s.getCurrentDueDate().toString()), null), actor);
        }
        return due.size();
    }

    // --------------------------------------------------- request / decide

    @Transactional
    public CovenantAction requestExtension(Long scheduleId, LocalDate newDueDate, String reason, String actor) {
        CovenantSchedule s = get(scheduleId);
        if (!newDueDate.isAfter(s.getCurrentDueDate())) {
            throw ApiException.badRequest("Extension must be later than current due date " + s.getCurrentDueDate());
        }
        return openAction(s, "REQUEST_EXTENSION", reason, newDueDate, actor);
    }

    @Transactional
    public CovenantAction requestWaiver(Long scheduleId, String reason, String actor) {
        return openAction(get(scheduleId), "REQUEST_WAIVER", reason, null, actor);
    }

    @Transactional
    public CovenantAction freezeAccounts(Long scheduleId, String reason, String actor) {
        return openAction(get(scheduleId), "FREEZE_ACCOUNTS", reason, null, actor);
    }

    private CovenantAction openAction(CovenantSchedule s, String action, String reason,
                                       LocalDate newDueDate, String actor) {
        CovenantAction a = new CovenantAction();
        a.setScheduleId(s.getId());
        a.setAction(action);
        a.setStatus("PENDING");
        a.setNewDueDate(newDueDate);
        a.setReason(reason);
        a.setRequestedBy(actor);
        CovenantAction saved = actions.save(a);
        audit.human(actor, "COVENANT_ACTION_REQUESTED", "CovenantSchedule", String.valueOf(s.getId()),
                "%s on %s: %s".formatted(action, s.getMetric(), reason),
                Map.of("action", action));
        return saved;
    }

    @Transactional
    public CovenantAction decide(Long actionId, boolean approve, String comment, String actor) {
        // G1: lock BEFORE the first read, so a second concurrent decider re-reads a decided action (409).
        keyedLock.lock("covenant-action", actionId);
        CovenantAction a = actions.findById(actionId)
                .orElseThrow(() -> ApiException.notFound("No action: " + actionId));
        if (!"PENDING".equals(a.getStatus())) {
            throw ApiException.conflict("Action already decided");
        }
        if (actor.equalsIgnoreCase(a.getRequestedBy())) {
            throw ApiException.forbiddenAutonomy("Approver cannot be the requester (segregation of duties)");
        }
        a.setDecidedBy(actor);
        a.setDecidedAt(java.time.Instant.now());
        a.setDecisionComment(comment);
        if (!approve) {
            a.setStatus("REJECTED");
            audit.human(actor, "COVENANT_ACTION_REJECTED", "CovenantAction", String.valueOf(actionId),
                    "Rejected " + a.getAction(), Map.of());
            return actions.save(a);
        }
        a.setStatus("APPROVED");
        CovenantSchedule s = get(a.getScheduleId());
        switch (a.getAction()) {
            case "REQUEST_EXTENSION" -> {
                s.setOriginalDueDate(s.getCurrentDueDate());
                s.setCurrentDueDate(a.getNewDueDate());
                s.setStatus(EXTENDED);
                schedules.save(s);
            }
            case "REQUEST_WAIVER" -> {
                s.setStatus(WAIVED);
                schedules.save(s);
            }
            case "FREEZE_ACCOUNTS", "FREEZE_DISBURSEMENT" -> {
                // REAL feed to limit-service: freeze the obligor's limit nodes for this
                // application (status -> FROZEN, honoured as a hard-stop on UTILISE/RESERVE).
                // Governance SIDE-EFFECT of the already-committed approval — a limit-service
                // outage or a not-yet-built tree must never roll back the covenant decision.
                LimitClient.AppStatusResultDto frozen = limits.freezeApplication(
                        s.getApplicationReference(), a.getAction() + ": " + a.getReason(), actor);
                if (frozen.affectedCount() < 0) {
                    audit.engine("LIMIT_FREEZE_SKIPPED", "Application", s.getApplicationReference(),
                            "limit-service unavailable; limits NOT frozen for %s (covenant %s stands, retry freeze)"
                                    .formatted(s.getApplicationReference(), a.getAction()),
                            Map.of("metric", s.getMetric(), "action", a.getAction(), "outcome", "SKIPPED"));
                } else {
                    audit.engine("LIMIT_FREEZE_TRIGGER", "Application", s.getApplicationReference(),
                            "Froze %d/%d limit node(s) for %s (%s on %s) -> limit-service".formatted(
                                    frozen.affectedCount(), frozen.totalNodes(),
                                    s.getApplicationReference(), a.getAction(), s.getMetric()),
                            Map.of("metric", s.getMetric(), "reason", a.getReason(),
                                    "frozenCount", frozen.affectedCount(), "totalNodes", frozen.totalNodes()));
                }
            }
            default -> { }
        }
        audit.human(actor, "COVENANT_ACTION_APPROVED", "CovenantAction", String.valueOf(actionId),
                "Approved %s for %s".formatted(a.getAction(), s.getMetric()),
                Map.of("action", a.getAction(), "scheduleStatus", s.getStatus()));
        return actions.save(a);
    }

    @Transactional(readOnly = true)
    public List<CovenantAction> actionsFor(Long scheduleId) {
        return actions.findByScheduleIdOrderByRequestedAtDesc(scheduleId);
    }

    private CovenantSchedule get(Long id) {
        return schedules.findById(id).orElseThrow(() -> ApiException.notFound("No schedule: " + id));
    }

    private LocalDate addPeriod(LocalDate from, String freq) {
        return switch (freq == null ? "QUARTERLY" : freq.toUpperCase()) {
            case "MONTHLY" -> from.plus(1, ChronoUnit.MONTHS);
            case "HALF_YEARLY", "SEMI_ANNUAL" -> from.plus(6, ChronoUnit.MONTHS);
            case "ANNUAL" -> from.plus(1, ChronoUnit.YEARS);
            default -> from.plus(3, ChronoUnit.MONTHS);
        };
    }

    private boolean satisfies(double observed, String op, double threshold) {
        return switch (op) {
            case ">=" -> observed >= threshold;
            case ">" -> observed > threshold;
            case "<=" -> observed <= threshold;
            case "<" -> observed < threshold;
            case "==" -> Math.abs(observed - threshold) < 1e-9;
            default -> true;
        };
    }
}
