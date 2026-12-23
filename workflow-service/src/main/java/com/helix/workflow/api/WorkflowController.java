package com.helix.workflow.api;

import com.helix.common.web.ApiException;
import com.helix.workflow.entity.WorkflowApproval;
import com.helix.workflow.entity.WorkflowInstance;
import com.helix.workflow.entity.WorkflowStageState;
import com.helix.workflow.service.ActorTypeResolver;
import com.helix.workflow.service.WorkflowEngine;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/** Public surface — gateway routes {@code /workflow/**} → here via StripPrefix=1. */
@RestController
@RequestMapping("/api/workflow")
public class WorkflowController {

    private final WorkflowEngine engine;
    private final ActorTypeResolver actorTypes;
    /** Theme K: the RETURN_REASON list a send-back's reasonCode must name. */
    @org.springframework.beans.factory.annotation.Autowired
    private com.helix.workflow.client.WorkflowMasterClient masterClient;

    public WorkflowController(WorkflowEngine engine, ActorTypeResolver actorTypes) {
        this.engine = engine;
        this.actorTypes = actorTypes;
    }

    /** {@code facts} (Theme K): the deal's facts for the stages' {@code when} predicates (optional). */
    public record MaterialiseRequest(String applicationReference, String jurisdiction, String segment,
                                     java.util.Map<String, Object> facts, String onBehalfOf) {
    }

    /**
     * {@code actorType} is accepted for BACKWARD COMPATIBILITY and as a cross-check only — it is
     * never persisted. The engine derives the type from the request's principal
     * ({@link ActorTypeResolver}); a declaration that contradicts that derivation is refused with
     * 403 rather than silently ignored, so a forgery attempt is loud instead of invisible.
     */
    public record AdvanceRequest(String stageKey, String actorType, String note) {
    }

    public record BlockRequest(String reason) {
    }

    /** {@code reasonCode} (Theme K): optional governed RETURN_REASON code, validated before anything is written. */
    public record SendBackRequest(String toStageKey, String note, String reasonCode) {
    }

    public record WithdrawRequest(String note) {
    }

    /**
     * Convene a multi-actor approval gate on a stage. {@code actorType} is accepted only as the same
     * cross-check {@link AdvanceRequest} takes — it is never persisted; the engine derives the type
     * from the principal.
     */
    public record OpenGateRequest(String stageKey, Integer quorum, String excludedActor,
                                  String note, String actorType) {
    }

    /**
     * Record one actor's approval / dissent on a gate. There is deliberately NO "approving" or
     * "counts toward quorum" field: the engine derives that from {@code outcome} against the
     * canonical outcome enum, so a caller cannot tally a DECLINE toward a quorum.
     */
    public record ApprovalRequest(String outcome, String approverRole, String rationale,
                                  List<String> conditions, String note, String actorType, String onBehalfOf) {
    }

    @PostMapping("/instances")
    public WorkflowInstance materialise(@RequestBody MaterialiseRequest body,
                                         @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (body == null || body.applicationReference() == null || body.applicationReference().isBlank()) {
            throw ApiException.badRequest("applicationReference is required");
        }
        // Theme K: caller-supplied facts decide which stages exist, so only the owning SERVICE may send them (on
        // behalf of the person who created the deal). Anyone else's facts are ignored: the engine reads the deal.
        boolean service = com.helix.common.actor.PrincipalKind.byName(actor) == com.helix.common.actor.PrincipalKind.SERVICE
                && actor != null && !actor.isBlank();
        String by = service && body.onBehalfOf() != null && !body.onBehalfOf().isBlank() ? body.onBehalfOf() : actor;
        return engine.materialise(body.applicationReference(), body.jurisdiction(), body.segment(), by,
                service ? body.facts() : null);
    }

    @GetMapping("/instances")
    public List<WorkflowInstance> active() {
        return engine.activeInstances();
    }

    @GetMapping("/instances/{ref}")
    public Map<String, Object> view(@PathVariable("ref") String applicationReference) {
        return engine.view(applicationReference);
    }

    @PostMapping("/instances/{ref}/advance")
    public WorkflowInstance advance(@PathVariable("ref") String applicationReference,
                                     @RequestBody AdvanceRequest body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (body == null || body.stageKey() == null) {
            throw ApiException.badRequest("stageKey is required");
        }
        // THE FORGERY VECTOR, CLOSED. body.actorType() used to be passed straight through and
        // persisted onto completedByType / the transition row / the audit trail, so any caller
        // could stamp "AI" on an ordinary (non-gated) stage with no credential and no model. The
        // body no longer reaches the trail at all: the engine derives the type from the principal,
        // and a declaration that disagrees is refused here.
        actorTypes.rejectUnprovenClaim(body.actorType(), actor);
        return engine.advance(applicationReference, body.stageKey(), body.note(), actor);
    }

    @PostMapping("/instances/{ref}/stages/{key}/record")
    public WorkflowInstance record(@PathVariable("ref") String applicationReference,
                                    @PathVariable("key") String stageKey,
                                    @RequestBody(required = false) AdvanceRequest body,
                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        // Same rule as advance(): the declared actorType is cross-checked and discarded, never
        // persisted. The field stays on the request record for BACKWARD COMPATIBILITY with any
        // out-of-tree caller; helix-common's WorkflowClient.record(..) no longer has an actorType
        // parameter at all, precisely because that client swallows-and-logs — a caller sending a
        // type that disagreed with its own principal got a 403 it logged and skipped, so the stage
        // went UNRECORDED while the call returned normally. The server derives the type; nobody
        // needs to send it.
        //
        // Role-gated exactly like advance() (WorkflowEngine.requireMayAdvance): a WORKFLOW_ADVANCE
        // holder, or the stage's ROUTED OWNER on that stage alone (its queueKey's ASSIGNMENT_POOL —
        // e.g. the analyst on SPREAD_CONFIRM), and the routed owner only while the stage is the
        // IN_PROGRESS cursor and, on a humanGate stage, never as the maker of what it checks. This
        // comment used to say record() was NOT gated; the engine has gated it since the
        // record()/advance() twin was closed.
        String note = body == null ? null : body.note();
        actorTypes.rejectUnprovenClaim(body == null ? null : body.actorType(), actor);
        return engine.record(applicationReference, stageKey, note, actor);
    }

    @PostMapping("/instances/{ref}/stages/{key}/block")
    public WorkflowStageState block(@PathVariable("ref") String applicationReference,
                                     @PathVariable("key") String stageKey,
                                     @RequestBody BlockRequest body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        String reason = body == null ? null : body.reason();
        if (reason == null || reason.isBlank()) {
            throw ApiException.badRequest("A reason is required to block a stage");
        }
        return engine.block(applicationReference, stageKey, reason, actor);
    }

    @PostMapping("/instances/{ref}/stages/{key}/unblock")
    public WorkflowStageState unblock(@PathVariable("ref") String applicationReference,
                                       @PathVariable("key") String stageKey,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return engine.unblock(applicationReference, stageKey, actor);
    }

    @PostMapping("/instances/{ref}/send-back")
    public WorkflowInstance sendBack(@PathVariable("ref") String applicationReference,
                                     @RequestBody SendBackRequest body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (body == null || body.toStageKey() == null || body.toStageKey().isBlank()) {
            throw ApiException.badRequest("toStageKey is required");
        }
        String reasonCode = null;
        if (body.reasonCode() != null && !body.reasonCode().isBlank()) {
            java.util.List<java.util.Map<String, Object>> rows = new java.util.ArrayList<>();
            for (var m : masterClient.listActiveStrict(com.helix.common.policy.ReasonCodes.RETURN)) {
                rows.add(java.util.Map.of("recordKey", m.recordKey(),
                        "payload", m.payload() == null ? java.util.Map.of() : m.payload()));
            }
            var usable = com.helix.common.policy.ReasonCodes.usable(rows);
            reasonCode = com.helix.common.policy.ReasonCodes.normalise(body.reasonCode());
            if (!usable.containsKey(reasonCode)) {
                throw ApiException.badRequest("REASON_CODE_UNKNOWN: " + body.reasonCode() + " is not an active "
                        + com.helix.common.policy.ReasonCodes.RETURN + " code, so the send-back was not recorded"
                        + " (the governed codes: " + (usable.isEmpty() ? "none"
                        : com.helix.common.web.HumanText.sorted(usable.keySet())) + ")");
            }
        }
        return engine.sendBack(applicationReference, body.toStageKey(), body.note(), reasonCode, actor);
    }

    /**
     * The Workflow Tracker's process-level "Withdraw case": ends the workflow (terminal) without touching the
     * application's status. The owning RM's act (owner decision 2026-12-03) — see {@link WorkflowEngine#withdraw}.
     */
    @PostMapping("/instances/{ref}/withdraw")
    public WorkflowInstance withdraw(@PathVariable("ref") String applicationReference,
                                     @RequestBody(required = false) WithdrawRequest body,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        String note = body == null ? null : body.note();
        return engine.withdraw(applicationReference, note, actor);
    }

    // ---- multi-actor approval gates (committee / DoA ladder) ----

    @PostMapping("/instances/{ref}/approval-gates")
    public WorkflowEngine.GateView openApprovalGate(
            @PathVariable("ref") String applicationReference,
            @RequestBody OpenGateRequest body,
            @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (body == null || body.stageKey() == null || body.stageKey().isBlank()) {
            throw ApiException.badRequest("stageKey is required to open an approval gate");
        }
        if (body.quorum() == null) {
            throw ApiException.badRequest("quorum is required to open an approval gate");
        }
        actorTypes.rejectUnprovenClaim(body.actorType(), actor);
        return engine.openApprovalGate(applicationReference, body.stageKey(), body.quorum(),
                body.excludedActor(), body.note(), actor);
    }

    @PostMapping("/instances/{ref}/approval-gates/{key}/record")
    public WorkflowEngine.GateView recordApproval(
            @PathVariable("ref") String applicationReference,
            @PathVariable("key") String stageKey,
            @RequestBody ApprovalRequest body,
            @RequestHeader(value = "X-Actor", required = false) String actor) {
        if (body == null || body.outcome() == null || body.outcome().isBlank()) {
            throw ApiException.badRequest("outcome is required to record an approval");
        }
        actorTypes.rejectUnprovenClaim(body.actorType(), actor);
        return engine.recordApproval(applicationReference, stageKey, body.outcome(),
                body.approverRole(), body.rationale(), body.conditions(), body.note(), actor, body.onBehalfOf());
    }

    @GetMapping("/instances/{ref}/approval-gates/{key}")
    public WorkflowEngine.GateView approvalGate(@PathVariable("ref") String applicationReference,
                                                @PathVariable("key") String stageKey) {
        return engine.approvalGate(applicationReference, stageKey);
    }

    /** Append-only history of every approval round on this gate (superseded rounds included). */
    @GetMapping("/instances/{ref}/approval-gates/{key}/history")
    public List<WorkflowApproval> approvalHistory(@PathVariable("ref") String applicationReference,
                                                  @PathVariable("key") String stageKey) {
        return engine.approvalHistory(applicationReference, stageKey);
    }

    @GetMapping("/sla-breaches")
    public List<Map<String, Object>> slaBreaches() {
        return engine.slaBreaches();
    }

    /**
     * The SLA sweep: flags overdue stages ({@code flagged}, as before) and sends the SLA notices the open clocks owe
     * ({@code notices}: about-to-breach, breach, escalating reminders — each once per clock and state). TEST / OPS:
     * {@code asOf} (an ISO instant, with {@code subjectRef}) evaluates only the notice pass at that instant for that
     * one subject and flags nothing; it exists only where {@code helix.notify.test-enqueue-enabled=true}.
     */
    @PostMapping("/sla-sweep")
    public Map<String, Object> sweep(@RequestParam(required = false) String asOf,
                                     @RequestParam(required = false) String subjectRef) {
        if (asOf == null || asOf.isBlank()) {
            return engine.slaSweepWithNotices(null, null);
        }
        if (!slaAsOfEnabled) {
            throw com.helix.common.web.ApiException.badRequest("asOf is a test / ops evaluation, available only with"
                    + " helix.notify.test-enqueue-enabled=true");
        }
        if (subjectRef == null || subjectRef.isBlank()) {
            throw com.helix.common.web.ApiException.badRequest("asOf needs subjectRef: a what-if is evaluated for one"
                    + " subject, never the whole book");
        }
        java.time.Instant at;
        try {
            at = java.time.Instant.parse(asOf.strip());
        } catch (java.time.format.DateTimeParseException e) {
            throw com.helix.common.web.ApiException.badRequest("asOf must be an ISO-8601 instant, e.g."
                    + " 2026-12-21T10:00:00Z");
        }
        return engine.slaSweepWithNotices(at, subjectRef.strip());
    }

    @org.springframework.beans.factory.annotation.Value("${helix.notify.test-enqueue-enabled:false}")
    private boolean slaAsOfEnabled;

    /**
     * Test/ops hook for the generalized auto-movement sweep (config-driven auto-advance /
     * auto-lapse). Mirrors {@code /sla-sweep}; returns the number of cases moved. A no-op
     * unless a stage / work-item explicitly declared an auto key.
     */
    @PostMapping("/auto-movement/sweep")
    public Map<String, Object> autoMovementSweep() {
        int n = engine.autoMovementSweepNow();
        return Map.of("moved", n);
    }
}
