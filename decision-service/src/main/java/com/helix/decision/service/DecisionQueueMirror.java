package com.helix.decision.service;

import com.helix.common.audit.AuditEvent;
import com.helix.common.audit.AuditService;
import com.helix.common.workflow.TaskClient;
import com.helix.common.workflow.TaskClient.MirrorClose;
import com.helix.common.workflow.TaskClient.MirrorOutcome;
import com.helix.decision.entity.CadCase;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.entity.Deviation;
import com.helix.decision.entity.Noting;
import com.helix.decision.repo.CadCaseRepository;
import com.helix.decision.repo.CreditDecisionRepository;
import com.helix.decision.repo.DeviationRepository;
import com.helix.decision.repo.NotingRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;
import java.util.stream.Collectors;

/**
 * REAL QUEUE ITEMS FOR REAL WORK (REVIEW-ASSESSMENT (i)#17). A routed credit decision and an opened CAD case
 * used to create no WorkItem, so My Workspace showed an empty approval inbox beside pending decisions (the
 * demo seeder faked tasks instead). This mirrors the two domain events into workflow-service's task queues:
 * <ul>
 *   <li>credit decision routed PENDING_APPROVAL → {@code CREDIT_DECISION_APPROVAL} on {@code approval.queue},
 *       dedupe {@code DEC:<decisionId>}, payload naming the required authority / committee mode / quorum;
 *       CLOSED when the decision is DECIDED;</li>
 *   <li>CAD case opened → {@code CAD_DOCUMENTATION} on {@code cad.queue}, dedupe {@code CAD:<caseId>};
 *       CLOSED when the case COMPLETES (and, idempotently, again at LIMIT_RELEASED).</li>
 * </ul>
 *
 * <h2>The queue closes on the domain act (queue-closes-on-domain-act)</h2>
 * <p>The close used to be a person's completion posted AS THE DECIDER. approval.queue is round-robin, so the
 * row was usually assigned to somebody else (credit.officer / credit.committee) — and workflow-service rightly
 * refuses a person completing another person's task. The client swallowed that 403, so for credit.officer 49
 * of 81 open items were approvals for deals already DECIDED; CAD_DOCUMENTATION rows likewise stayed open past
 * LIMIT_RELEASED (the CAD checker is never the cad.queue maker). The close is now this service closing ITS OWN
 * mirror as its SERVICE principal ({@code system.decision-service}) on workflow-service's system-mirror path,
 * naming the human who performed the act in {@code onBehalfOf}; the engine's still-open stage-entry rows for
 * the same deal up to the act's stage ({@code APPROVAL} on decide, {@code DOCUMENTATION} on CAD complete) are
 * retired on the same act. A refusal is never silent: {@link TaskClient#closeMirror} logs it at WARN and
 * stamps {@code QUEUE_MIRROR_CLOSE_FAILED} on this service's audit trail. {@link #reconcile} closes the rows
 * whose domain act happened before this fix.</p>
 *
 * <p><b>Advisory task tracking only.</b> The CreditDecision / CadCase is authoritative; a WorkItem never gates
 * it. Every call is FAIL-SOFT and is made only OUTSIDE a database transaction — the callers invoke it after the
 * domain write has committed (the controller, after the service returns), so the single-connection SQLite pool
 * is never held across the workflow-service HTTP call and a queue failure can never roll back the domain act.</p>
 */
@Component
public class DecisionQueueMirror {

    private static final Logger log = LoggerFactory.getLogger(DecisionQueueMirror.class);

    static final String DECISION_SUBJECT = "CreditDecision";
    static final String DECISION_TASK = "CREDIT_DECISION_APPROVAL";
    static final String DECISION_QUEUE = "approval.queue";
    static final String CAD_SUBJECT = "CadCase";
    static final String CAD_TASK = "CAD_DOCUMENTATION";
    static final String CAD_QUEUE = "cad.queue";
    static final String DEVIATION_TASK = "CAD_DEVIATION_APPROVAL";
    static final String NOTING_SUBJECT = "Noting";
    static final String NOTING_TASK = "NOTING_APPROVAL";
    /** The lifecycle stage a CAD completion closes through (the seeded WORKFLOW_DEFINITION's documentation stage). */
    static final String DOCUMENTATION_STAGE = "DOCUMENTATION";

    private final ObjectProvider<TaskClient> tasks;
    private final CreditDecisionRepository decisions;
    private final CadCaseRepository cadCases;
    private final DeviationRepository deviations;
    private final NotingRepository notings;
    private final AuditService audit;
    /** The stage hosting the approval gate — the stage a DECIDED decision closes through. */
    private final String approvalStage;

    public DecisionQueueMirror(ObjectProvider<TaskClient> tasks, CreditDecisionRepository decisions,
                               CadCaseRepository cadCases, DeviationRepository deviations, NotingRepository notings,
                               AuditService audit,
                               @Value("${helix.decision.approval-gate-stage:APPROVAL}") String approvalStage) {
        this.tasks = tasks;
        this.decisions = decisions;
        this.cadCases = cadCases;
        this.deviations = deviations;
        this.notings = notings;
        this.audit = audit;
        this.approvalStage = approvalStage == null || approvalStage.isBlank() ? "APPROVAL" : approvalStage.trim();
    }

    static String decisionKey(CreditDecision d) {
        return "DEC:" + d.getId();
    }

    static String cadKey(Long caseId) {
        return "CAD:" + caseId;
    }

    static String deviationKey(Long deviationId) {
        return "DEV:" + deviationId;
    }

    static String notingKey(String notingRef) {
        return "NTG:" + notingRef;
    }

    /** After a route committed: a pending decision is an approval-queue item. */
    public void onRouted(CreditDecision d, String actor) {
        if (d == null || d.getId() == null || !"PENDING_APPROVAL".equals(d.getStatus())) return;
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("decisionId", d.getId());
        payload.put("requiredAuthority", d.getRequiredAuthority());
        payload.put("committeeMode", d.isCommitteeMode());
        payload.put("quorumRequired", d.getQuorumRequired());
        payload.put("routedExposure", d.getRoutedExposure());
        payload.put("counterpartyName", d.getCounterpartyName());
        run("route " + d.getApplicationReference(), client -> {
            client.createTask(DECISION_SUBJECT, d.getApplicationReference(), DECISION_TASK, DECISION_QUEUE, null,
                    decisionKey(d), null, actor, payload);
            return null;
        });
    }

    /**
     * After a decide committed: a DECIDED decision closes its approval-queue item — as this service, on behalf
     * of the human whose request performed the act (for a committee, the member whose vote closed the round;
     * {@code decidedBy} is then COMMITTEE) — and retires the deal's stage-entry rows through the approval stage.
     */
    public MirrorOutcome onDecided(CreditDecision d, String actor) {
        if (d == null || d.getId() == null || !"DECIDED".equals(d.getStatus())) return null;
        return run("decide " + d.getApplicationReference(), client -> client.closeMirror(decisionClose(d,
                blank(actor) ? d.getDecidedBy() : actor, "CREDIT_DECISION_DECIDED", true)));
    }

    /** After a CAD case opened (its persistence committed): a documentation-queue item. */
    public void onCadOpened(Long caseId, String applicationRef, String checklistKey, int items, String actor) {
        if (caseId == null || applicationRef == null) return;
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("cadCaseId", caseId);
        payload.put("checklistKey", checklistKey);
        payload.put("items", items);
        run("CAD open " + applicationRef, client -> {
            client.createTask(CAD_SUBJECT, applicationRef, CAD_TASK, CAD_QUEUE, null, cadKey(caseId), null, actor,
                    payload);
            return null;
        });
    }

    /**
     * After a CAD case completed (or released its limits — the same close, idempotent): its documentation-queue
     * item closes as this service on behalf of the CAD checker, with the deal's stage-entry rows through
     * documentation.
     */
    public MirrorOutcome onCadClosed(Long caseId, String applicationRef, String domainAct, String actor) {
        if (caseId == null || blank(applicationRef)) return null;
        // Only the COMPLETION retires the deal's stage rows. The limit release is the idempotent re-close of the
        // case's own row: by then a DOCUMENTATION stage row can only be a later re-entry, which is live work.
        boolean sweepStages = "CAD_COMPLETED".equals(domainAct);
        return run("CAD " + domainAct + " #" + caseId, client -> client.closeMirror(cadClose(caseId, applicationRef,
                domainAct, actor, sweepStages)));
    }

    // ---------------------------------------------------------------------------------------------- reconcile

    /**
     * Close the mirror rows whose domain act ALREADY happened — the rows the swallowed 403 left open before
     * this fix (and any a workflow-service outage left behind since). Reads this service's own records, never
     * the queue's: a DECIDED decision's {@code DEC:} row, a COMPLETED / LIMIT_RELEASED CAD case's {@code CAD:}
     * row, a decided deviation's {@code DEV:} row and a decided noting's {@code NTG:} row are closed on the
     * system-mirror path on behalf of whoever performed the act (as recorded on the domain record or, for a
     * CAD completion, on this service's CAD_COMPLETED audit line). Stage-entry rows are retired only for an
     * application's LATEST decision / case — a superseded decision must not close a live re-routed round.
     * Idempotent: a closed row answers ALREADY_CLOSED. Must be called outside a transaction.
     */
    public Map<String, Object> reconcile(String requestedBy) {
        Map<String, Object> report = new LinkedHashMap<>();
        if (tasks.getIfAvailable() == null) {
            report.put("skipped", "workflow-service is not configured for this service (no TaskClient)");
            return report;
        }
        List<MirrorClose> closes = new ArrayList<>();

        // Credit decisions — the LATEST decision per application also retires the stage rows through approval.
        Map<String, CreditDecision> latest = decisions.findAll().stream()
                .filter(d -> d.getApplicationReference() != null)
                .collect(Collectors.toMap(CreditDecision::getApplicationReference, Function.identity(),
                        (a, b) -> newer(a, b), LinkedHashMap::new));
        Set<Long> latestIds = latest.values().stream().map(CreditDecision::getId).collect(Collectors.toSet());
        for (CreditDecision d : decisions.findByStatusOrderByCreatedAtDesc("DECIDED")) {
            if (d.getApplicationReference() == null || d.getId() == null) continue;
            // Stage rows only up to the decision's own time: a row a later re-entry opened is live work. With no
            // recorded decidedAt (a legacy row) that bound is unknown, so no stage row is swept at all.
            boolean sweepStages = latestIds.contains(d.getId()) && d.getDecidedAt() != null;
            closes.add(decisionClose(d, blank(d.getDecidedBy()) ? "unrecorded" : d.getDecidedBy(),
                    "CREDIT_DECISION_DECIDED", sweepStages).stagesOpenedBefore(d.getDecidedAt()));
        }
        // CAD cases. The case records no completer and CAD_COMPLETED names only the application, so the
        // application's LATEST CAD_COMPLETED line is attributed to its LATEST case alone; an earlier case of the
        // same application (a renewal) is closed on behalf of "unrecorded" rather than of the wrong person.
        Map<String, Long> latestCase = new LinkedHashMap<>();
        for (CadCase c : cadCases.findAll()) {
            if (c.getApplicationRef() == null) continue;
            latestCase.merge(c.getApplicationRef(), c.getId(), Math::max);
        }
        for (String status : List.of("COMPLETED", "LIMIT_RELEASED")) {
            for (CadCase c : cadCases.findByStatusOrderByCreatedAtAsc(status)) {
                if (c.getApplicationRef() == null) continue;
                boolean latestOfApp = c.getId().equals(latestCase.get(c.getApplicationRef()));
                AuditEvent done = latestOfApp ? latestAudit("Application", c.getApplicationRef(), "CAD_COMPLETED")
                        : null;
                // Stages only with a known completion time (the bound) — never an unbounded sweep.
                boolean sweepStages = latestOfApp && done != null && done.getOccurredAt() != null;
                // The act named is the one the attributed actor performed: the COMPLETION (a LIMIT_RELEASED case
                // was completed first, and its row is the documentation row the completion disposed of).
                closes.add(cadClose(c.getId(), c.getApplicationRef(), "CAD_COMPLETED",
                        done == null ? "unrecorded" : done.getActor(), sweepStages)
                        .stagesOpenedBefore(done == null ? null : done.getOccurredAt()));
            }
        }
        // CAD deviations decided at L2 (APPROVED) or rejected. A rejection records no rejecter on the row (an
        // L2 rejection leaves approverL2 empty and approverL1 is the person who APPROVED at L1), so the rejecter is
        // read from the deviation's own CAD_DEVIATION_REJECTED audit line.
        Map<Long, String> caseApp = cadCases.findAll().stream().filter(c -> c.getApplicationRef() != null)
                .collect(Collectors.toMap(CadCase::getId, CadCase::getApplicationRef, (a, b) -> a));
        for (Deviation dv : deviations.findAll()) {
            if (!"APPROVED".equals(dv.getStatus()) && !"REJECTED".equals(dv.getStatus())) continue;
            String app = caseApp.get(dv.getCadCaseId());
            if (app == null) continue;
            String by;
            if ("REJECTED".equals(dv.getStatus())) {
                AuditEvent rej = latestAudit("CadDeviation", String.valueOf(dv.getId()), "CAD_DEVIATION_REJECTED");
                by = rej == null ? "unrecorded" : rej.getActor();
            } else {
                by = blank(dv.getApproverL2()) ? "unrecorded" : dv.getApproverL2();
            }
            closes.add(deviationClose(dv, app, by));
        }
        // Notings whose approval is disposed of — attributed to the act that disposed of the APPROVAL row.
        for (Noting n : notings.findAll()) {
            if (n.getStatus() == null) continue;
            switch (n.getStatus()) {
                case APPROVED, REJECTED -> closes.add(notingClose(n, n.getDecidedBy(),
                        "NOTING_" + n.getStatus().name()));
                case AUTHORIZED -> closes.add(notingClose(n, n.getAuthorisedBy(), "NOTING_AUTHORIZED"));
                // A reversal comes AFTER the approval (reverse() sets no decider); the row was the approval's, so
                // it is closed on behalf of whoever approved it — or CAD-authorised it, when that was owed.
                case REVERSED -> closes.add(!blank(n.getAuthorisedBy())
                        ? notingClose(n, n.getAuthorisedBy(), "NOTING_AUTHORIZED")
                        : notingClose(n, n.getDecidedBy(), "NOTING_APPROVED"));
                case WITHDRAWN -> closes.add(notingClose(n, n.getRaisedBy(), "NOTING_WITHDRAWN").withdrawn());
                default -> { }
            }
        }

        Map<String, Integer> byOutcome = new LinkedHashMap<>();
        List<Map<String, Object>> failures = new ArrayList<>();
        int rowsClosed = 0;
        int stageRowsClosed = 0;
        for (MirrorClose mc : closes) {
            MirrorOutcome o = run("reconcile " + mc.dedupeKey(), client -> client.closeMirror(mc));
            String outcome = o == null ? "SKIPPED" : o.outcome();
            byOutcome.merge(outcome, 1, Integer::sum);
            if (o != null) {
                rowsClosed += o.closedTaskRefs().size();
                stageRowsClosed += o.stageRowsClosed().size();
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
        }
        report.put("examined", closes.size());
        report.put("rowsClosed", rowsClosed);
        report.put("stageRowsClosed", stageRowsClosed);
        report.put("byOutcome", byOutcome);
        report.put("failures", failures);
        report.put("requestedBy", requestedBy);
        Map<String, Object> detail = new LinkedHashMap<>(report);
        detail.remove("failures");
        detail.put("failureCount", failures.size());
        audit.engine("QUEUE_MIRROR_RECONCILED", TaskClient.MIRROR_SUBJECT, "decision-service",
                "Queue mirrors reconciled against decided records: %d examined, %d row(s) + %d stage row(s) closed, %d failure(s); requested by %s"
                        .formatted(closes.size(), rowsClosed, stageRowsClosed, failures.size(), requestedBy),
                detail);
        return report;
    }

    // ---------------------------------------------------------------------------------------------- closes

    private MirrorClose decisionClose(CreditDecision d, String onBehalfOf, String act, boolean withStages) {
        String note = "Credit decision #" + d.getId() + " " + d.getOutcome()
                + (blank(d.getDecidedBy()) ? "" : " — decided by " + d.getDecidedBy())
                + (blank(d.getDeciderRole()) ? "" : " (" + d.getDeciderRole() + ")");
        MirrorClose mc = MirrorClose.of(DECISION_SUBJECT, d.getApplicationReference(), DECISION_TASK, decisionKey(d),
                onBehalfOf, act, note);
        return withStages ? mc.throughStage(blank(d.getApprovalGateStageKey()) ? approvalStage
                : d.getApprovalGateStageKey()) : mc;
    }

    private MirrorClose cadClose(Long caseId, String applicationRef, String act, String onBehalfOf,
                                 boolean withStages) {
        MirrorClose mc = MirrorClose.of(CAD_SUBJECT, applicationRef, CAD_TASK, cadKey(caseId),
                blank(onBehalfOf) ? "unrecorded" : onBehalfOf, act, "CAD case #" + caseId + " " + act);
        return withStages ? mc.throughStage(DOCUMENTATION_STAGE) : mc;
    }

    static MirrorClose deviationClose(Deviation dv, String applicationRef, String onBehalfOf) {
        return MirrorClose.of(CAD_SUBJECT, applicationRef, DEVIATION_TASK, deviationKey(dv.getId()),
                blank(onBehalfOf) ? "unrecorded" : onBehalfOf, "CAD_DEVIATION_" + dv.getStatus(),
                dv.getType() + " deviation #" + dv.getId() + " " + dv.getStatus());
    }

    static MirrorClose notingClose(Noting n, String onBehalfOf, String act) {
        return MirrorClose.of(NOTING_SUBJECT, n.getNotingRef(), NOTING_TASK, notingKey(n.getNotingRef()),
                blank(onBehalfOf) ? "unrecorded" : onBehalfOf, act, n.getNotingType() + " " + n.getStatus());
    }

    /**
     * The subject's latest audit line of {@code eventType} — who performed an act the domain row does not
     * record, and when. Null when the trail has none (or cannot be read).
     */
    private AuditEvent latestAudit(String subjectType, String subjectId, String eventType) {
        try {
            return audit.forSubject(subjectType, subjectId).stream()
                    .filter(e -> eventType.equals(e.getEventType()))
                    .max(Comparator.comparing(AuditEvent::getId))
                    .orElse(null);
        } catch (RuntimeException e) {
            return null;
        }
    }

    private static CreditDecision newer(CreditDecision a, CreditDecision b) {
        if (a.getCreatedAt() != null && b.getCreatedAt() != null && !a.getCreatedAt().equals(b.getCreatedAt())) {
            return a.getCreatedAt().isAfter(b.getCreatedAt()) ? a : b;
        }
        return a.getId() >= b.getId() ? a : b;
    }

    private <T> T run(String what, Function<TaskClient, T> call) {
        TaskClient client = tasks.getIfAvailable();
        if (client == null) return null;
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            // Never across the single SQLite connection: a caller inside a transaction is a wiring bug.
            log.warn("queue mirror for {} skipped: called inside a DB transaction", what);
            return null;
        }
        try {
            return call.apply(client);
        } catch (RuntimeException e) {
            log.warn("queue mirror for {} failed ({}) — the domain record is unaffected", what, e.getMessage());
            return null;
        }
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }
}
