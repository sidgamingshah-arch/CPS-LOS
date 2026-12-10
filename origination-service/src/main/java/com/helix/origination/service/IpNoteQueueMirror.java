package com.helix.origination.service;

import com.helix.common.audit.AuditService;
import com.helix.common.workflow.TaskClient;
import com.helix.common.workflow.TaskClient.MirrorClose;
import com.helix.common.workflow.TaskClient.MirrorOutcome;
import com.helix.origination.entity.IpNote;
import com.helix.origination.repo.IpNoteRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Reconciles origination-service's queue mirror — the {@code IP_NOTE_APPROVAL} row of an IP note
 * ({@code IPN:<ipNoteRef>}, and any rework row a send-back opened under it) — with the notes themselves
 * (queue-closes-on-domain-act). The same repair decision-service and risk-service got: a note that is already
 * disposed of closes its row, as this service's SERVICE principal on behalf of whoever acted.
 *
 * <ul>
 *   <li>APPROVED / CONVERTED → COMPLETED on behalf of the approver ({@code decidedBy}), act IP_NOTE_APPROVED
 *       (a converted note was approved first; conversion opens no approval row).</li>
 *   <li>REJECTED → COMPLETED on behalf of the decider, act IP_NOTE_REJECTED.</li>
 *   <li>WITHDRAWN → WITHDRAWN on behalf of the raiser, act IP_NOTE_WITHDRAWN — only for a note that was
 *       submitted (an IP_NOTE_SUBMITTED line on its trail): a DRAFT withdrawn before submission never had a row.</li>
 *   <li>DRAFT and PENDING_APPROVAL are skipped: no row yet, or the row is live work.</li>
 * </ul>
 *
 * <p>CLOSE-ONLY and idempotent (an already-closed row is ALREADY_CLOSED, an identity with no row NO_TASK); it
 * never opens a task and never writes an IP note. A refused close is REPORTED (and stamped
 * QUEUE_MIRROR_CLOSE_FAILED by {@link TaskClient#closeMirror}), never skipped. Must run outside a transaction:
 * the HTTP calls never hold the single SQLite connection.</p>
 */
@Component
public class IpNoteQueueMirror {

    static final String TASK_TYPE = "IP_NOTE_APPROVAL";

    private final ObjectProvider<TaskClient> tasks;
    private final IpNoteRepository ipNotes;
    private final AuditService audit;

    public IpNoteQueueMirror(ObjectProvider<TaskClient> tasks, IpNoteRepository ipNotes, AuditService audit) {
        this.tasks = tasks;
        this.ipNotes = ipNotes;
        this.audit = audit;
    }

    public Map<String, Object> reconcile(String requestedBy) {
        Map<String, Object> report = new LinkedHashMap<>();
        TaskClient client = tasks.getIfAvailable();
        if (client == null) {
            report.put("skipped", "workflow-service is not configured for this service (no TaskClient)");
            return report;
        }
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            report.put("skipped", "called inside a DB transaction (wiring bug) — nothing reconciled");
            return report;
        }
        List<MirrorClose> closes = new ArrayList<>();
        for (IpNote n : ipNotes.findAllByOrderByCreatedAtDesc()) {
            if (n.getStatus() == null || blank(n.getIpNoteRef())) continue;
            String ref = n.getIpNoteRef();
            switch (n.getStatus()) {
                case APPROVED, CONVERTED -> closes.add(close(n, n.getDecidedBy(), "IP_NOTE_APPROVED"));
                case REJECTED -> closes.add(close(n, n.getDecidedBy(), "IP_NOTE_REJECTED"));
                case WITHDRAWN -> {
                    if (wasSubmitted(ref)) closes.add(close(n, n.getRaisedBy(), "IP_NOTE_WITHDRAWN").withdrawn());
                }
                default -> { }   // DRAFT: no row yet; PENDING_APPROVAL: the row is live work
            }
        }

        Map<String, Integer> byOutcome = new LinkedHashMap<>();
        List<Map<String, Object>> failures = new ArrayList<>();
        int rowsClosed = 0;
        for (MirrorClose mc : closes) {
            MirrorOutcome o = client.closeMirror(mc);
            byOutcome.merge(o.outcome(), 1, Integer::sum);
            rowsClosed += o.closedTaskRefs() == null ? 0 : o.closedTaskRefs().size();
            if (o.failed()) {
                Map<String, Object> f = new LinkedHashMap<>();
                f.put("dedupeKey", mc.dedupeKey());
                f.put("subjectRef", mc.subjectRef());
                f.put("outcome", o.outcome());
                f.put("httpStatus", o.httpStatus());
                f.put("message", o.message());
                failures.add(f);
            }
        }
        report.put("examined", closes.size());
        report.put("rowsClosed", rowsClosed);
        report.put("byOutcome", byOutcome);
        report.put("failures", failures);
        report.put("requestedBy", requestedBy);
        Map<String, Object> detail = new LinkedHashMap<>(report);
        detail.remove("failures");
        detail.put("failureCount", failures.size());
        audit.engine("QUEUE_MIRROR_RECONCILED", TaskClient.MIRROR_SUBJECT, "origination-service",
                "Queue mirrors reconciled against disposed-of IP notes: %d examined, %d row(s) closed, %d failure(s); requested by %s"
                        .formatted(closes.size(), rowsClosed, failures.size(), requestedBy),
                detail);
        return report;
    }

    /** The same identity {@code IpNoteService} closes on the act: subject IpNote / ref, IP_NOTE_APPROVAL, IPN:ref. */
    private static MirrorClose close(IpNote n, String onBehalfOf, String act) {
        return MirrorClose.of("IpNote", n.getIpNoteRef(), TASK_TYPE, "IPN:" + n.getIpNoteRef(),
                blank(onBehalfOf) ? "unrecorded" : onBehalfOf, act,
                "IP note " + n.getIpNoteRef() + " " + n.getStatus());
    }

    /** A withdrawn note had an approval row only if it was submitted first — its trail says so. */
    private boolean wasSubmitted(String ipNoteRef) {
        try {
            return audit.forSubject("IpNote", ipNoteRef).stream()
                    .anyMatch(e -> "IP_NOTE_SUBMITTED".equals(e.getEventType()));
        } catch (RuntimeException e) {
            return true;   // unreadable trail: attempt the close — a note with no row answers NO_TASK, harmlessly
        }
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }
}
