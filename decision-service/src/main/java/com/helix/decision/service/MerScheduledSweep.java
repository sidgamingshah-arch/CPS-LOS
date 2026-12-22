package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.notify.ScheduledSweep;
import com.helix.common.notify.ScheduledSweepRunner;
import com.helix.common.workflow.TaskClient;
import com.helix.decision.entity.MerItem;
import com.helix.decision.repo.MerItemRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Theme J: the MER register on a schedule. One pass = the existing ageing sweep (OPEN / SUBMITTED past due -> OVERDUE
 * -> ESCALATED, each notice idempotent per item and due date), the near-due reminders (idempotent per item and due
 * date), and RENEWAL items inside their reminder window mirrored as a WorkItem for their owner (queue {@code MER},
 * task {@code MER_RENEWAL}, dedupe {@code mer:<id>:cycle:<n>} — one task per item per renewal cycle).
 *
 * <p>Runs through {@link ScheduledSweepRunner} (ClusterLock.runIfFree), so one instance sweeps per tick. A mirror the
 * workflow service refuses is stamped {@code MER_RENEWAL_TASK_FAILED} and retried on the next pass — never swallowed.
 * Nothing here touches a credit figure, an application status or a decision.</p>
 */
@Component
public class MerScheduledSweep implements ScheduledSweep {

    static final String NAME = "mer-sweep";
    static final String PRINCIPAL = "system.mer-sweep";
    private static final List<String> ACTIVE = List.of("OPEN", "SUBMITTED", "OVERDUE", "ESCALATED");

    private final MerService mer;
    private final MerItemRepository items;
    private final ObjectProvider<TaskClient> tasks;
    private final ScheduledSweepRunner runner;
    private final AuditService audit;
    private final boolean enabled;
    private final int reminderWindowDays;

    public MerScheduledSweep(MerService mer, MerItemRepository items, ObjectProvider<TaskClient> tasks,
                             ScheduledSweepRunner runner, AuditService audit,
                             @Value("${helix.mer.scheduled-sweep.enabled:true}") boolean enabled,
                             @Value("${helix.mer.scheduled-sweep.reminder-window-days:30}") int reminderWindowDays) {
        this.mer = mer;
        this.items = items;
        this.tasks = tasks;
        this.runner = runner;
        this.audit = audit;
        this.enabled = enabled;
        this.reminderWindowDays = Math.max(1, reminderWindowDays);
    }

    @Override
    public String name() {
        return NAME;
    }

    /** Daily by default (02:17 server time); infrequent on purpose — the run-now endpoint is the operator's lever. */
    @Scheduled(cron = "${helix.mer.scheduled-sweep.cron:0 17 2 * * *}")
    public void tick() {
        if (enabled) runner.run(NAME, "SCHEDULE", 0, () -> runOnce(PRINCIPAL));
    }

    @Override
    public Map<String, Object> runOnce(String actor) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("ageing", mer.sweep(PRINCIPAL));
        out.put("remindersSent", mer.sendReminders(reminderWindowDays, PRINCIPAL));
        out.putAll(renewalTasks());
        out.put("triggeredBy", actor);
        return out;
    }

    /** Renewal items inside their own reminder window become a WorkItem for the owner, once per cycle. */
    Map<String, Object> renewalTasks() {
        LocalDate today = LocalDate.now();
        TaskClient client = tasks.getIfAvailable();
        int mirrored = 0;
        List<String> failed = new ArrayList<>();
        int considered = 0;
        for (MerItem m : items.findByStatusInOrderByDueDateAsc(ACTIVE)) {
            if (!"RENEWAL".equalsIgnoreCase(m.getCategory()) || m.getDueDate() == null) continue;
            if (today.plusDays(Math.max(0, m.getReminderDaysBefore())).isBefore(m.getDueDate())) continue;
            considered++;
            if (client == null) {
                failed.add(String.valueOf(m.getId()));
                continue;
            }
            Map<String, Object> payload = new LinkedHashMap<>();
            payload.put("merItemId", m.getId());
            payload.put("applicationReference", m.getApplicationReference());
            payload.put("itemType", m.getItemType());
            payload.put("description", m.getDescription());
            payload.put("dueDate", m.getDueDate().toString());
            payload.put("cycle", m.getCycleCount());
            String err = client.tryCreateTask("MerItem", String.valueOf(m.getId()), "MER_RENEWAL", "MER",
                    blankToNull(m.getOwner()), dedupe(m), null, PRINCIPAL, payload);
            if (err == null) {
                mirrored++;
            } else {
                failed.add(String.valueOf(m.getId()));
                audit.engine("MER_RENEWAL_TASK_FAILED", "MerItem", String.valueOf(m.getId()),
                        "Renewal work item for '%s' (owner %s) could not be mirrored; retried next sweep: %s"
                                .formatted(m.getDescription(), m.getOwner(), err),
                        Map.of("dedupeKey", dedupe(m)));
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("renewalsInWindow", considered);
        out.put("renewalTasksMirrored", mirrored);
        out.put("renewalTasksFailed", failed);
        return out;
    }

    static String dedupe(MerItem m) {
        return "mer:" + m.getId() + ":cycle:" + m.getCycleCount();
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s.trim();
    }
}
