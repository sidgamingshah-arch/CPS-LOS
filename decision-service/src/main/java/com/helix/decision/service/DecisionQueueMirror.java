package com.helix.decision.service;

import com.helix.common.workflow.TaskClient;
import com.helix.decision.entity.CreditDecision;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;
import org.springframework.transaction.support.TransactionSynchronizationManager;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * REAL QUEUE ITEMS FOR REAL WORK (REVIEW-ASSESSMENT (i)#17). A routed credit decision and an opened CAD case
 * used to create no WorkItem, so My Workspace showed an empty approval inbox beside pending decisions (the
 * demo seeder faked tasks instead). This mirrors the two domain events into workflow-service's task queues:
 * <ul>
 *   <li>credit decision routed PENDING_APPROVAL → {@code CREDIT_DECISION_APPROVAL} on {@code approval.queue},
 *       dedupe {@code DEC:<decisionId>}, payload naming the required authority / committee mode / quorum;
 *       completed (by that dedupe key, as the decider) when the decision is DECIDED;</li>
 *   <li>CAD case opened → {@code CAD_DOCUMENTATION} on {@code cad.queue}, dedupe {@code CAD:<caseId>};
 *       completed (as the checker) when the case COMPLETES.</li>
 * </ul>
 *
 * <p><b>Advisory task tracking only.</b> The CreditDecision / CadCase is authoritative; a WorkItem never gates
 * it. Every call is FAIL-SOFT ({@link TaskClient} swallows and logs transport failures; anything else is caught
 * and logged here) and is made only OUTSIDE a database transaction — the callers invoke it after the domain
 * write has committed (the controller, after the service returns), so the single-connection SQLite pool is
 * never held across the workflow-service HTTP call and a queue failure can never roll back the domain act.</p>
 */
@Component
public class DecisionQueueMirror {

    private static final Logger log = LoggerFactory.getLogger(DecisionQueueMirror.class);

    static final String DECISION_TASK = "CREDIT_DECISION_APPROVAL";
    static final String DECISION_QUEUE = "approval.queue";
    static final String CAD_TASK = "CAD_DOCUMENTATION";
    static final String CAD_QUEUE = "cad.queue";

    private final ObjectProvider<TaskClient> tasks;

    public DecisionQueueMirror(ObjectProvider<TaskClient> tasks) {
        this.tasks = tasks;
    }

    static String decisionKey(CreditDecision d) {
        return "DEC:" + d.getId();
    }

    static String cadKey(Long caseId) {
        return "CAD:" + caseId;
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
        run("route " + d.getApplicationReference(), client -> client.createTask("CreditDecision",
                d.getApplicationReference(), DECISION_TASK, DECISION_QUEUE, null, decisionKey(d), null, actor,
                payload));
    }

    /** After a decide committed: a DECIDED decision closes its approval-queue item. */
    public void onDecided(CreditDecision d, String actor) {
        if (d == null || d.getId() == null || !"DECIDED".equals(d.getStatus())) return;
        run("decide " + d.getApplicationReference(), client -> client.complete(decisionKey(d),
                "Credit decision #" + d.getId() + " " + d.getOutcome() + " by " + actor, actor));
    }

    /** After a CAD case opened (its persistence committed): a documentation-queue item. */
    public void onCadOpened(Long caseId, String applicationRef, String checklistKey, int items, String actor) {
        if (caseId == null || applicationRef == null) return;
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("cadCaseId", caseId);
        payload.put("checklistKey", checklistKey);
        payload.put("items", items);
        run("CAD open " + applicationRef, client -> client.createTask("CadCase", applicationRef, CAD_TASK,
                CAD_QUEUE, null, cadKey(caseId), null, actor, payload));
    }

    /** After a CAD case completed: its documentation-queue item closes. */
    public void onCadCompleted(Long caseId, String actor) {
        if (caseId == null) return;
        run("CAD complete #" + caseId, client -> client.complete(cadKey(caseId),
                "CAD case #" + caseId + " completed by " + actor, actor));
    }

    private void run(String what, java.util.function.Consumer<TaskClient> call) {
        TaskClient client = tasks.getIfAvailable();
        if (client == null) return;
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            // Never across the single SQLite connection: a caller inside a transaction is a wiring bug.
            log.warn("queue mirror for {} skipped: called inside a DB transaction", what);
            return;
        }
        try {
            call.accept(client);
        } catch (RuntimeException e) {
            log.warn("queue mirror for {} failed ({}) — the domain record is unaffected", what, e.getMessage());
        }
    }
}
