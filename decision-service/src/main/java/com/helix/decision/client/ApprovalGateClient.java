package com.helix.decision.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.security.StepUpGuard;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpStatusCodeException;
import org.springframework.web.client.RestClient;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The committee / DoA ladder's state machine, which lives in <b>workflow-service's
 * {@code WorkflowEngine}</b>. This service routes the deal and owns the delegated-authority matrix;
 * the engine owns the multi-actor gate — who may approve, who has approved, and whether the quorum
 * is met — so {@code block} / {@code unblock} / {@code send-back} / {@code withdraw} and the SLA
 * sweep act on a convened committee exactly as they act on any other stage.
 *
 * <h2>Why this client is FAIL-LOUD, unlike {@code com.helix.common.workflow.WorkflowClient}</h2>
 * <p>{@code WorkflowClient} is a best-effort <em>mirror</em>: a stage record that is lost to an
 * outage costs a tracker row, so it logs and skips. This client carries the committee's own state.
 * A swallowed failure here would mean a vote the committee believes it cast and the platform never
 * recorded, or a quorum nobody can read back — a governance act lost in silence. So every failure
 * raises: the engine's own 4xx (SoD, gate closed, not-human) is propagated with its status so the
 * caller sees the engine's refusal rather than a generic 400, and an unreachable engine is a
 * {@code 502 BAD_GATEWAY}. A committee that cannot be convened must say so, not proceed.</p>
 */
@Component
public class ApprovalGateClient {

    private static final Logger log = LoggerFactory.getLogger(ApprovalGateClient.class);

    private final RestClient workflow;

    /**
     * The lifecycle stage that hosts the approval gate. Configurable because the stage key belongs
     * to the WORKFLOW_DEFINITION pack, not to this code; {@code APPROVAL} is the key both seeded
     * packs ship ("DoA routing & named-human decision", humanGate=true).
     */
    private final String gateStageKey;

    public ApprovalGateClient(@Value("${helix.workflow-service.base-url}") String workflowUrl,
                              @Value("${helix.decision.approval-gate-stage:APPROVAL}") String gateStageKey) {
        this.workflow = HelixRestClients.build("decision.workflow", workflowUrl);
        this.gateStageKey = gateStageKey;
    }

    public String gateStageKey() {
        return gateStageKey;
    }

    /**
     * One recorded approval as the engine holds it.
     *
     * <p>Timestamps cross this boundary as the WIRE STRING, not as a parsed {@code Instant}. The
     * platform has already been bitten by cross-service timestamp parsing — see
     * {@code portfolio-service}'s {@code RatingHistoryClient}, which hand-parses three different
     * shapes — and nothing on this path needs to do date arithmetic: the value is relayed to the
     * Committee Room, which formats it. Re-serialising a parsed value is a chance to change it; a
     * relayed string is byte-identical to what the system of record holds.</p>
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record ApprovalDto(Long id, String stageKey, long entryStamp, String approver,
                              String approverType, String approverRole, String outcome,
                              boolean approving, String rationale, List<String> conditions,
                              String castAt, String recordedBy) {
    }

    /**
     * The engine's view of one gate. {@code armed} distinguishes "no gate" from "quorum 0". {@code lastConvener}
     * (Theme T) is who convened a declared-action stage's gate last: on an entered stage the engine lets only that
     * principal change an empty round's terms. Null on every other stage.
     */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record GateView(String applicationReference, String stageKey, String stageStatus,
                           String instanceStatus, boolean armed, int quorum, int approvals,
                           int dissents, boolean satisfied, String excludedActor, Long entryStamp,
                           String slaDueAt, boolean slaBreached, String blockedReason,
                           List<ApprovalDto> recordedApprovals, String approvalAction,
                           Integer approvalMinQuorum, String lastConvener) {

        public List<ApprovalDto> approvalsOrEmpty() {
            return recordedApprovals == null ? List.of() : recordedApprovals;
        }
    }

    /** Idempotent lifecycle materialisation, so a gate can be convened even if origination's was lost. */
    public void ensureInstance(String reference, String jurisdiction, String segment, String actor) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("applicationReference", reference);
        body.put("jurisdiction", jurisdiction);
        body.put("segment", segment);
        call(() -> workflow.post().uri("/api/workflow/instances")
                .header("X-Actor", actorOrSystem(actor))
                .headers(StepUpGuard::propagate)   // Theme R: the engine re-checks a step-up on the person's act
                .body(body).retrieve().toBodilessEntity(),
                "materialise the lifecycle for " + reference);
    }

    /** Arm the gate (idempotent for identical terms). {@code excludedActor} is the SoD exclusion. */
    public GateView openGate(String reference, String stageKey, int quorum, String excludedActor,
                             String note, String actor) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("stageKey", stageKey);
        body.put("quorum", quorum);
        body.put("excludedActor", excludedActor);
        body.put("note", note);
        return call(() -> workflow.post().uri("/api/workflow/instances/{r}/approval-gates", reference)
                .header("X-Actor", actorOrSystem(actor))
                .headers(StepUpGuard::propagate)   // Theme R: the engine re-checks a step-up on the person's act
                .body(body).retrieve().body(GateView.class),
                "open the approval gate on " + stageKey + " for " + reference);
    }

    /**
     * Record one approval. No {@code approving}/{@code actorType} is sent: the engine derives both
     * (from the canonical outcome enum and from the principal), which is the point of routing the
     * committee through it rather than re-implementing the quorum here.
     */
    public GateView recordApproval(String reference, String stageKey, String outcome, String approverRole,
                                   String rationale, List<String> conditions, String actor) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("outcome", outcome);
        body.put("approverRole", approverRole);
        body.put("rationale", rationale);
        body.put("conditions", conditions);
        return call(() -> workflow.post()
                .uri("/api/workflow/instances/{r}/approval-gates/{k}/record", reference, stageKey)
                .header("X-Actor", actorOrSystem(actor))
                .headers(StepUpGuard::propagate)   // Theme R: the engine re-checks a step-up on the person's act
                .body(body).retrieve().body(GateView.class),
                "record an approval on " + stageKey + " for " + reference);
    }

    /**
     * Theme T (T1a): record a Sharia board vote on behalf of the named scholar. The engine takes a vote on a stage
     * declared SHARIA_BOARD_VOTE only from this service's principal ({@code system.decision-service}, on its
     * {@code helix.workflow.sharia-vote.recorders} list) with {@code onBehalfOf}; it then checks the scholar (a person,
     * the SHARIA_BOARD role, its step-up against the propagated header, the excluded convener, one vote per person) and
     * stores approver = the scholar, recorded_by = this service. Committees keep {@link #recordApproval}.
     */
    public GateView recordApprovalOnBehalf(String reference, String stageKey, String outcome, String approverRole,
                                           String rationale, List<String> conditions, String scholar) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("outcome", outcome);
        body.put("approverRole", approverRole);
        body.put("rationale", rationale);
        body.put("conditions", conditions);
        body.put("onBehalfOf", scholar);
        return call(() -> workflow.post()
                .uri("/api/workflow/instances/{r}/approval-gates/{k}/record", reference, stageKey)
                .header("X-Actor", SHARIA_VOTE_RECORDER)
                .headers(StepUpGuard::propagate)   // Theme R: the engine re-checks the scholar's step-up
                .body(body).retrieve().body(GateView.class),
                "record a Sharia board opinion on " + stageKey + " for " + reference);
    }

    /** The principal decision-service records a Sharia vote as (the engine's default recorder list names it). */
    public static final String SHARIA_VOTE_RECORDER = "system.decision-service";

    public GateView gate(String reference, String stageKey) {
        return read(() -> workflow.get()
                .uri("/api/workflow/instances/{r}/approval-gates/{k}", reference, stageKey)
                .retrieve().body(GateView.class),
                "read the approval gate on " + stageKey + " for " + reference);
    }

    /**
     * Every approval ever recorded on the gate, superseded rounds included, in id order (the
     * engine's append-only ledger). This — not {@link #gate} — is how a DECIDED committee decision's
     * votes are read: {@link #gate} returns only the stage's CURRENT round, which a send-back to or
     * past the stage empties after the decision has been taken. Fail-loud like every other read
     * here: an unreadable history is a 502, never an empty list.
     */
    public List<ApprovalDto> history(String reference, String stageKey) {
        ApprovalDto[] rows = read(() -> workflow.get()
                .uri("/api/workflow/instances/{r}/approval-gates/{k}/history", reference, stageKey)
                .retrieve().body(ApprovalDto[].class),
                "read the approval history of " + stageKey + " for " + reference);
        return rows == null ? List.of() : java.util.Arrays.asList(rows);
    }

    /**
     * Send the lifecycle back to the gate stage. Used only to re-convene a committee on a deal whose
     * gate stage already closed (a RE-ROUTE after an earlier approval): the engine's own vocabulary
     * for "this stage must be redone" is a send-back, and it is what voids the superseded round —
     * the approvals are scoped to the stage's entry, so re-entry starts from zero without deleting
     * anything.
     */
    public void sendBackToGate(String reference, String stageKey, String note, String actor) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("toStageKey", stageKey);
        body.put("note", note);
        call(() -> workflow.post().uri("/api/workflow/instances/{r}/send-back", reference)
                .header("X-Actor", actorOrSystem(actor))
                .headers(StepUpGuard::propagate)   // Theme R: the engine re-checks a step-up on the person's act
                .body(body).retrieve().toBodilessEntity(),
                "send " + reference + " back to " + stageKey);
    }

    private static String actorOrSystem(String actor) {
        return actor == null || actor.isBlank() ? "system" : actor;
    }

    /**
     * Propagate the engine's answer faithfully. A 4xx is the engine's governance refusal and keeps
     * its status (403 SoD stays a 403, never a generic 400); anything else is an unreachable or
     * broken engine, which is a 502 — never a silent success.
     */
    private <T> T call(java.util.function.Supplier<T> op, String what) {
        return call(op, what, true);
    }

    /**
     * {@link #call} for a READ ({@link #gate}, {@link #history}): the same propagation, without the write paths'
     * "the action was NOT recorded" clause. A read records nothing, and a caller that quotes its failure after an act
     * the engine DID record (a read-back) must not be told the act was not recorded.
     */
    private <T> T read(java.util.function.Supplier<T> op, String what) {
        return call(op, what, false);
    }

    private <T> T call(java.util.function.Supplier<T> op, String what, boolean write) {
        try {
            return op.get();
        } catch (HttpStatusCodeException e) {
            HttpStatus status = HttpStatus.resolve(e.getStatusCode().value());
            if (status != null && status.is4xxClientError()) {
                // The engine's own message (its SoD / authority wording passes through), never its body.
                UpstreamErrors.Refusal r = UpstreamErrors.refusal("workflow-service", e);
                throw new ApiException(status, "Workflow engine refused to " + what + ": "
                        + (r.message() != null ? r.message() : r.text()));
            }
            log.warn("workflow engine error while trying to {} ({})", what, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "Workflow engine failed to " + what + " (" + e.getStatusCode() + ")"
                    + (write ? " — the committee's state lives in the engine, so the action was NOT recorded" : ""));
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            log.warn("workflow engine unreachable while trying to {} ({})", what, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "Workflow engine unreachable — could not " + what
                    + (write ? "; the committee's state lives in the engine, so the action was NOT recorded" : "")
                    + " (" + UpstreamErrors.reason("workflow-service", e) + ")");
        }
    }

}
