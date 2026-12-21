package com.helix.workflow.service;

import com.helix.common.notify.Notification;
import com.helix.common.notify.NotificationRepository;
import com.helix.common.notify.NotificationService;
import com.helix.workflow.client.WorkflowMasterClient;
import com.helix.workflow.client.WorkflowMasterClient.MasterRecordDto;
import com.helix.workflow.entity.WorkItem;
import com.helix.workflow.entity.WorkflowInstance;
import com.helix.workflow.entity.WorkflowStageState;
import com.helix.workflow.repo.WorkItemRepository;
import com.helix.workflow.repo.WorkflowInstanceRepository;
import com.helix.workflow.repo.WorkflowStageStateRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;

/**
 * SLA notices (Theme J): the people an SLA clock owes a notice to, and when.
 *
 * <p>A clock is an open work item with a due time ({@code dueAt}, from its {@code slaHours}), or a workflow stage with
 * an SLA that no open stage work item already carries. Its STATE is derived, never stored:</p>
 * <ul>
 *   <li>{@code ON_TRACK} — less than the governed share of {@code slaHours} has elapsed;</li>
 *   <li>{@code ABOUT_TO_BREACH} — at or past {@code SLA_NOTICE_POLICY.aboutToBreachShare} of {@code slaHours}
 *       (seeded 0.8), not yet due — the assignee is told (the pool supervisors when nobody holds it);</li>
 *   <li>{@code BREACHED} — past {@code dueAt} — the assignee, the pool supervisors (by name and by role) and the
 *       assignee's {@code USER_HIERARCHY} manager are told; then a reminder every {@code reminderEveryHours}, at most
 *       {@code maxReminders}, each one a level further up the hierarchy (the reminders escalate).</li>
 * </ul>
 *
 * <p>Each notice is sent ONCE per clock and state: the notification's dedupe key is the task, its due time, the state
 * and the reminder number, so a re-run sweep (or a second instance) re-reads the existing row. The policy is read
 * from config-service (maker-checker) once per sweep, outside every transaction; unreadable or absent, the built-in
 * default (0.8 / 24 h / 3) is used and labelled {@code BUILT_IN_DEFAULT}. Nothing here moves a task, a stage, an
 * instance or any figure — the flags the SLA sweep already sets are its own, unchanged.</p>
 */
@Service
public class SlaNoticeService {

    private static final Logger log = LoggerFactory.getLogger(SlaNoticeService.class);

    public static final String POLICY_TYPE = "SLA_NOTICE_POLICY";
    public static final String ABOUT_TO_BREACH = "ABOUT_TO_BREACH";
    public static final String BREACHED = "BREACHED";
    public static final String ON_TRACK = "ON_TRACK";
    public static final String NO_SLA = "NO_SLA";
    public static final String EV_ABOUT = "SLA_ABOUT_TO_BREACH";
    public static final String EV_BREACHED = "SLA_BREACHED";
    public static final String EV_REMINDER = "SLA_BREACH_REMINDER";
    public static final String SENDER = "system.sla-sweep";
    private static final List<String> OPEN_TASK = List.of("OPEN", "ASSIGNED");
    private static final List<String> OPEN_STAGE = List.of("IN_PROGRESS", "PENDING", "BLOCKED");
    /** The built-in policy when SLA_NOTICE_POLICY is unreadable or absent (= the seed). */
    public static final Policy BUILT_IN = new Policy(0.8, 24, 3, true, "BUILT_IN_DEFAULT", 0);

    private final WorkItemRepository items;
    private final WorkflowStageStateRepository stages;
    private final WorkflowInstanceRepository instances;
    private final ObjectProvider<WorkflowMasterClient> masters;
    private final ObjectProvider<NotificationService> notifications;
    private final ObjectProvider<NotificationRepository> notificationRows;
    private final TransactionTemplate tx;
    private volatile Policy lastPolicy = BUILT_IN;
    /** The share last read, for a task's derived {@code slaState} on its JSON (no HTTP, no bean needed). */
    private static volatile double currentShare = BUILT_IN.aboutToBreachShare();

    public static double currentShare() {
        return currentShare;
    }

    public SlaNoticeService(WorkItemRepository items, WorkflowStageStateRepository stages,
                            WorkflowInstanceRepository instances, ObjectProvider<WorkflowMasterClient> masters,
                            ObjectProvider<NotificationService> notifications,
                            ObjectProvider<NotificationRepository> notificationRows, PlatformTransactionManager txm) {
        this.items = items;
        this.stages = stages;
        this.instances = instances;
        this.masters = masters;
        this.notifications = notifications;
        this.notificationRows = notificationRows;
        this.tx = new TransactionTemplate(txm);
    }

    /** The governed policy: the about-to-breach share of slaHours and the breach reminders. */
    public record Policy(double aboutToBreachShare, int reminderEveryHours, int maxReminders,
                         boolean escalateUpHierarchy, String basis, int version) {
        public Map<String, Object> view() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("aboutToBreachShare", aboutToBreachShare);
            m.put("reminderEveryHours", reminderEveryHours);
            m.put("maxReminders", maxReminders);
            m.put("escalateUpHierarchy", escalateUpHierarchy);
            m.put("basis", basis);
            if (version > 0) m.put("version", version);
            return m;
        }
    }

    /** The policy last read by a sweep (no HTTP): what a read inside a transaction states a clock's state with. */
    public Policy cachedPolicy() {
        return lastPolicy;
    }

    /** The derived state of one clock at {@code now}. */
    public static String state(Instant dueAt, Integer slaHours, Instant now, double share) {
        if (dueAt == null || slaHours == null || slaHours <= 0) return NO_SLA;
        if (!now.isBefore(dueAt)) return BREACHED;
        long slaSeconds = slaHours * 3600L;
        Instant warnAt = dueAt.minusSeconds(slaSeconds).plusSeconds(Math.round(slaSeconds * share));
        return now.isBefore(warnAt) ? ON_TRACK : ABOUT_TO_BREACH;
    }

    /** {@link #state} under the last policy read, for the SLA views. */
    public String stateNow(Instant dueAt, Integer slaHours, Instant now) {
        return state(dueAt, slaHours, now, lastPolicy.aboutToBreachShare());
    }

    private Policy readPolicy(Map<String, List<MasterRecordDto>> snap) {
        List<MasterRecordDto> recs = snap.getOrDefault(POLICY_TYPE, List.of());
        for (MasterRecordDto r : recs) {
            if (!"DEFAULT".equalsIgnoreCase(r.recordKey()) || r.payload() == null) continue;
            Map<String, Object> p = r.payload();
            Double share = num(p.get("aboutToBreachShare"));
            if (share == null || !(share > 0 && share < 1)) break;   // invalid -> built-in (the validator refuses it)
            Double every = num(p.get("reminderEveryHours"));
            Double max = num(p.get("maxReminders"));
            boolean up = !Boolean.FALSE.equals(p.get("escalateUpHierarchy"));
            return new Policy(share, every == null || every < 1 ? BUILT_IN.reminderEveryHours() : every.intValue(),
                    max == null || max < 0 ? BUILT_IN.maxReminders() : max.intValue(), up, "MASTER", r.version());
        }
        return BUILT_IN;
    }

    /**
     * One notice pass at {@code now} over every open clock (or only {@code subjectRef}'s). OUTSIDE every transaction:
     * the masters are read once here, then each notice is enqueued in its own short transaction (the notification
     * outbox's own). Returns counts per notice kind. Never throws on one bad clock.
     */
    public Map<String, Object> sweep(Instant now, String subjectRef) {
        return sweep(now, subjectRef, false);
    }

    /**
     * {@code whatIf}: a test-gated evaluation at a chosen instant. Its notices carry a {@code whatif:} dedupe namespace,
     * so a what-if never stands in for (and never suppresses) the real notice the live sweep sends when the state is
     * actually reached; what-ifs are still once per clock and state among themselves.
     */
    public Map<String, Object> sweep(Instant now, String subjectRef, boolean whatIf) {
        Map<String, Object> out = new LinkedHashMap<>();
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            out.put("skipped", "called inside a transaction: the SLA notice pass runs outside one");
            return out;
        }
        NotificationService ns = notifications.getIfAvailable();
        WorkflowMasterClient mc = masters.getIfAvailable();
        Map<String, List<MasterRecordDto>> snap = mc == null ? Map.of()
                : mc.snapshot(List.of("ASSIGNMENT_POOL", "USER_HIERARCHY", POLICY_TYPE));
        Policy policy = readPolicy(snap);
        lastPolicy = policy;
        currentShare = policy.aboutToBreachShare();
        out.put("policy", policy.view());
        out.put("asOf", now.toString());
        out.put("whatIf", whatIf);
        int about = 0, breached = 0, reminders = 0, already = 0, unaddressed = 0, failed = 0;
        List<Clock> clocks = tx.execute(s -> clocks(subjectRef));
        for (Clock c : clocks == null ? List.<Clock>of() : clocks) {
            String st = state(c.dueAt(), c.slaHours(), now, policy.aboutToBreachShare());
            if (!ABOUT_TO_BREACH.equals(st) && !BREACHED.equals(st)) continue;
            List<Send> sends = new ArrayList<>();
            if (ABOUT_TO_BREACH.equals(st)) {
                sends.add(new Send(EV_ABOUT, 0));
            } else {
                sends.add(new Send(EV_BREACHED, 0));
                long hoursOver = Duration.between(c.dueAt(), now).toHours();
                if (policy.reminderEveryHours() > 0 && policy.maxReminders() > 0) {
                    int k = (int) Math.min(policy.maxReminders(), hoursOver / policy.reminderEveryHours());
                    if (k >= 1) sends.add(new Send(EV_REMINDER, k));
                }
            }
            for (Send sd : sends) {
                Audience a = audience(c, sd.reminder(), sd.event(), snap, policy);
                if (a.people().isEmpty() && a.roles().isEmpty()) {
                    unaddressed++;
                    continue;
                }
                Map<String, Object> vars = vars(c, now, policy, a, sd.reminder());
                String dedupe = (whatIf ? "whatif:" : "") + "sla:" + c.key() + ":" + c.dueAt().getEpochSecond() + ":" + st
                        + (sd.reminder() > 0 ? "#r" + sd.reminder() : "");
                try {
                    String idem = sd.event() + "|" + c.subjectRef() + "|" + dedupe;
                    NotificationRepository nr = notificationRows.getIfAvailable();
                    if (nr != null && nr.findByIdempotencyKey(idem).isPresent()) {
                        already++;   // once per clock and state: this notice was sent by an earlier sweep
                        continue;
                    }
                    Notification n = ns == null ? null : ns.enqueue(new NotificationService.Enqueue(sd.event(),
                            sd.event(), c.subjectType(), c.subjectRef(), dedupe, null, vars, a.roles(), a.people()),
                            SENDER);
                    if (n == null) {
                        unaddressed++;
                    } else {
                        switch (sd.event()) {
                            case EV_ABOUT -> about++;
                            case EV_BREACHED -> breached++;
                            default -> reminders++;
                        }
                    }
                } catch (RuntimeException e) {
                    failed++;
                    log.warn("SLA notice {} for {} could not be enqueued ({}) — the next sweep retries it",
                            sd.event(), c.key(), e.getMessage());
                }
            }
        }
        out.put("clocks", clocks == null ? 0 : clocks.size());
        out.put("aboutToBreachNotices", about);
        out.put("breachNotices", breached);
        out.put("reminderNotices", reminders);
        out.put("alreadySent", already);
        out.put("unaddressed", unaddressed);
        out.put("failed", failed);
        return out;
    }

    private record Send(String event, int reminder) {
    }

    /** One SLA clock: a task's or a stage's. */
    record Clock(String key, String kind, String taskRef, String taskType, String subjectType, String subjectRef,
                 String queueKey, String assignee, Integer slaHours, Instant dueAt) {
    }

    private record Audience(List<String> people, List<String> roles, String manager, List<String> escalatedTo) {
    }

    private List<Clock> clocks(String subjectRef) {
        List<Clock> out = new ArrayList<>();
        java.util.Set<String> stageRowsCarried = new java.util.HashSet<>();
        for (WorkItem wi : items.findByStatusInAndDueAtNotNullOrderByIdAsc(OPEN_TASK)) {
            if (subjectRef != null && !subjectRef.equals(wi.getSubjectRef())) continue;
            if (wi.getTaskType() != null && wi.getTaskType().startsWith("STAGE_")) {
                stageRowsCarried.add(wi.getSubjectRef() + "|" + wi.getTaskType().substring(6));
            }
            out.add(new Clock("task:" + wi.getTaskRef(), "TASK", wi.getTaskRef(), wi.getTaskType(),
                    wi.getSubjectType() == null ? "WorkItem" : wi.getSubjectType(),
                    wi.getSubjectRef() == null ? wi.getTaskRef() : wi.getSubjectRef(), wi.getQueueKey(),
                    wi.getAssignee(), wi.getSlaHours(), wi.getDueAt()));
        }
        Map<Long, WorkflowInstance> active = new java.util.HashMap<>();
        for (WorkflowStageState s : stages.findBySlaDueAtBeforeAndStatusIn(Instant.parse("9999-12-31T00:00:00Z"),
                OPEN_STAGE)) {
            if (s.getSlaDueAt() == null || s.getSlaHours() <= 0) continue;
            WorkflowInstance wf = active.computeIfAbsent(s.getInstanceId(),
                    id -> instances.findById(id).orElse(null));
            if (wf == null || !"ACTIVE".equals(wf.getStatus())) continue;
            if (subjectRef != null && !subjectRef.equals(wf.getApplicationReference())) continue;
            if (stageRowsCarried.contains(wf.getApplicationReference() + "|" + s.getStageKey())) continue;
            out.add(new Clock("stage:" + s.getId(), "STAGE", null, "STAGE " + s.getStageKey(), "Application",
                    wf.getApplicationReference(), s.getQueueKey(), null, s.getSlaHours(), s.getSlaDueAt()));
        }
        return out;
    }

    private Audience audience(Clock c, int reminder, String event, Map<String, List<MasterRecordDto>> snap,
                              Policy policy) {
        LinkedHashSet<String> people = new LinkedHashSet<>();
        LinkedHashSet<String> roles = new LinkedHashSet<>();
        List<String> supervisors = new ArrayList<>();
        List<String> supervisorRoles = new ArrayList<>();
        if (c.queueKey() != null) {
            for (MasterRecordDto r : snap.getOrDefault("ASSIGNMENT_POOL", List.of())) {
                if (!c.queueKey().equalsIgnoreCase(r.recordKey()) || r.payload() == null) continue;
                supervisors.addAll(strings(r.payload().get("supervisors")));
                supervisorRoles.addAll(strings(r.payload().get("supervisorRoles")));
                break;
            }
        }
        boolean assigned = c.assignee() != null && !c.assignee().isBlank();
        if (assigned) people.add(c.assignee().strip());
        String manager = assigned ? supervisorOf(c.assignee(), snap) : null;
        List<String> escalated = new ArrayList<>();
        if (EV_ABOUT.equals(event)) {
            if (!assigned) {   // nobody holds it: the pool's supervisors are the ones who can act before it breaches
                people.addAll(supervisors);
                roles.addAll(supervisorRoles);
            }
        } else {
            people.addAll(supervisors);
            roles.addAll(supervisorRoles);
            if (manager != null) {
                people.add(manager);
                escalated.add(manager);
            }
            if (reminder > 0 && policy.escalateUpHierarchy()) {
                String up = manager;
                for (int i = 0; i < reminder && up != null; i++) {
                    String next = supervisorOf(up, snap);
                    if (next == null || people.stream().anyMatch(next::equalsIgnoreCase)) break;
                    people.add(next);
                    escalated.add(next);
                    up = next;
                }
            }
            escalated.addAll(0, supervisors);
        }
        return new Audience(List.copyOf(people), List.copyOf(roles), manager, escalated);
    }

    private static String supervisorOf(String actor, Map<String, List<MasterRecordDto>> snap) {
        if (actor == null) return null;
        for (MasterRecordDto r : snap.getOrDefault("USER_HIERARCHY", List.of())) {
            if (!actor.strip().equalsIgnoreCase(r.recordKey()) || r.payload() == null) continue;
            Object sup = r.payload().get("supervisor");
            String s = sup == null ? null : String.valueOf(sup).strip();
            return s == null || s.isEmpty() || s.equalsIgnoreCase(actor.strip()) ? null : s;
        }
        return null;
    }

    private static Map<String, Object> vars(Clock c, Instant now, Policy policy, Audience a, int reminder) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("clock", c.kind());
        v.put("taskRef", c.taskRef() == null ? c.key() : c.taskRef());
        v.put("taskType", c.taskType() == null ? "Task" : c.taskType());
        v.put("subjectRef", c.subjectRef());
        v.put("queueKey", c.queueKey() == null ? "no queue" : c.queueKey());
        v.put("assignee", c.assignee());
        v.put("assigneeText", c.assignee() == null || c.assignee().isBlank() ? "unassigned" : c.assignee());
        v.put("slaHours", String.valueOf(c.slaHours()));
        v.put("dueAt", c.dueAt().toString());
        long slaSeconds = c.slaHours() * 3600L;
        long elapsed = Duration.between(c.dueAt().minusSeconds(slaSeconds), now).getSeconds();
        v.put("elapsedPct", String.valueOf(Math.round(100.0 * elapsed / slaSeconds)));
        v.put("aboutToBreachPct", String.valueOf(Math.round(policy.aboutToBreachShare() * 100)));
        v.put("policyBasis", policy.basis());
        v.put("manager", a.manager());
        v.put("escalatedTo", a.escalatedTo());
        v.put("escalatedToText", a.escalatedTo().isEmpty() ? "nobody further (no supervisor or manager is mapped)"
                : String.join(", ", a.escalatedTo()));
        if (now.isAfter(c.dueAt())) v.put("hoursOverdue", String.valueOf(Duration.between(c.dueAt(), now).toHours()));
        if (reminder > 0) v.put("reminderNumber", String.valueOf(reminder));
        return v;
    }

    private static List<String> strings(Object v) {
        List<String> out = new ArrayList<>();
        if (v instanceof List<?> l) {
            for (Object o : l) if (o != null && !String.valueOf(o).isBlank()) out.add(String.valueOf(o).strip());
        }
        return out;
    }

    private static Double num(Object v) {
        if (v instanceof Number n) return n.doubleValue();
        if (v == null) return null;
        try {
            return Double.valueOf(String.valueOf(v).trim());
        } catch (NumberFormatException e) {
            return null;
        }
    }

}
