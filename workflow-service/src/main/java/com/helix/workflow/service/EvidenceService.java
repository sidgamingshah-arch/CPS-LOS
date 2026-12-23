package com.helix.workflow.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditEvent;
import com.helix.common.audit.AuditService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.workflow.client.CounterpartyEvidenceClient;
import com.helix.workflow.client.DecisionEvidenceClient;
import com.helix.workflow.client.RiskEvidenceClient;
import com.helix.workflow.client.SpreadMakerClient;
import com.helix.workflow.entity.WorkItem;
import com.helix.workflow.entity.WorkflowInstance;
import com.helix.workflow.entity.WorkflowStageState;
import com.helix.workflow.entity.WorkflowTransition;
import com.helix.workflow.repo.WorkflowInstanceRepository;
import com.helix.workflow.repo.WorkflowStageStateRepository;
import com.helix.workflow.repo.WorkflowTransitionRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.EnumMap;
import java.util.EnumSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * THE ENGINE'S STAGES MOVE ON REAL DOMAIN ACTS (LIFECYCLE-PLAN §5, P0-1b). A domain service posts THAT an act
 * happened ({@code {act, evidenceRef}}); the engine re-fetches the act, and the earlier stages' evidence, from
 * the OWNERS and closes stages COMPLETE with basis EVIDENCED. The body never supplies an attribution, an
 * outcome or a time: every one of those is read from the owner's record.
 *
 * <h2>Order of operations (the binding Correction)</h2>
 * <ol>
 *   <li>Kind gate FIRST: the caller is a SERVICE principal that owns an act, else 403 (stamped); then the body
 *       must be a JSON object (400), the kill switch is read, the act is parsed, and the caller must own THAT
 *       act (403).</li>
 *   <li>Re-fetch the act OUTSIDE any transaction: an upstream outage is 502 with nothing changed; a ref that
 *       does not resolve to that act on this application is 409 {@code EVIDENCE_NOT_FOUND} (stamped).</li>
 *   <li>Fetch the catch-up evidence for the open stages before the act's stage (from the pack when the
 *       instance does not exist yet), and the assignment masters, still outside any transaction: a 502 here
 *       writes nothing, not even the instance.</li>
 *   <li>Apply in ONE short {@link TransactionTemplate} (pinned to the master snapshot, so no HTTP call is made
 *       inside it) that materialises a missing instance and re-reads it.</li>
 * </ol>
 *
 * <p><b>A total deadline before the write.</b> The poster waits on this request with its own bounded read
 * (helix-common {@code WorkflowClient}, 20 s), and the reads above are each bounded but sequential, so a slow
 * but answering owner could keep this request reading past the poster's bound: the poster would report the
 * sync FAILED (502) while the engine went on to apply the act. So the whole request has a wall-clock deadline,
 * {@code helix.workflow.evidence.deadline-ms} (default 15 000, below the poster's bound), checked once every
 * read is done and BEFORE the write transaction: past it the act is refused 502 {@code EVIDENCE_DEADLINE} with nothing
 * written (no stage, no instance, no audit line). The write itself makes no HTTP call, so an act the engine
 * applies is answered well inside the poster's bound; one it does not is re-delivered or derived by the
 * reconcile (which has no deadline: nobody waits on it with a bound).</p>
 *
 * <p>{@code completedBy} is always the recorder ({@code completedByType SYSTEM}); {@code attributedTo} /
 * {@code attributedToKind} are their own columns, resolved by the engine, never copied into completedBy.
 * There is never an {@code audit.human} for an evidence close.</p>
 */
@Service
public class EvidenceService {

    private static final Logger log = LoggerFactory.getLogger(EvidenceService.class);

    static final String DECISION_SERVICE = "system.decision-service";
    static final String ORIGINATION_SERVICE = "system.origination-service";
    /** The recorder for reconcile: the engine deriving acts from their owners on its own. */
    static final String RECONCILER = "system.workflow-service";

    /** The domain acts the evidence endpoint accepts, each with its one owner and the role it moves. */
    public enum Act {
        CREDIT_DECISION_ROUTED(DECISION_SERVICE, LifecycleRole.APPROVAL),
        CREDIT_DECISION_DECIDED(DECISION_SERVICE, LifecycleRole.APPROVAL),
        CAD_COMPLETED(DECISION_SERVICE, LifecycleRole.DOCUMENTATION),
        CAD_LIMIT_RELEASED(DECISION_SERVICE, LifecycleRole.LIMIT_SETUP_BOOKING),
        APPLICATION_WITHDRAWN(ORIGINATION_SERVICE, null),
        /**
         * BDB H.4: a person's override / appeal of an AUTOMATED decline reopens the lifecycle that decline ended
         * (evidence {@code reversal:<id>}, re-fetched from decision-service). Only a DECLINED instance whose decline
         * was that automated decision is reopened; the human route that follows is ordinary ROUTED evidence.
         */
        AUTO_DECISION_REVERSED(DECISION_SERVICE, null),
        AUTO_DECISION_REVERSAL_FAILED(DECISION_SERVICE, null);

        final String owner;
        final LifecycleRole role;

        Act(String owner, LifecycleRole role) {
            this.owner = owner;
            this.role = role;
        }

        static Act parse(Object raw) {
            if (raw == null) return null;
            try {
                return Act.valueOf(String.valueOf(raw).trim().toUpperCase(Locale.ROOT));
            } catch (IllegalArgumentException e) {
                return null;
            }
        }
    }

    public enum CatchUpMode { OFF, NOT_RECORDED }

    /**
     * One piece of re-fetched evidence: the owner's record for one stage (or for the act itself). A CAD act's
     * evidence also carries its case's cycle: {@code cycleAt} (the case's createdAt) and {@code cycleDecisionId}
     * (the approved credit decision the case was opened for, as decision-service records it; null on a legacy
     * case) — see {@link #cycleStaleReason}.
     */
    record Ev(String evidenceKind, String evidenceRef, Instant occurredAt, String attributedTo,
              String attributedToKind, String maker, Instant cycleAt, Long cycleDecisionId) {
        Ev(String evidenceKind, String evidenceRef, Instant occurredAt, String attributedTo,
           String attributedToKind, String maker) {
            this(evidenceKind, evidenceRef, occurredAt, attributedTo, attributedToKind, maker, null, null);
        }
    }

    /** The act as the OWNER records it. */
    record ActEvidence(Act act, String evidenceRef, Ev ev, String outcome, String decisionMode) {
    }

    /** What one apply did (the response and reconcile's counters). */
    static final class Applied {
        String outcome;
        /** What the applied evidence did: CLOSED | ENTERED | SENT_BACK | DECLINED | WITHDRAWN (null when nothing). */
        String effect;
        String stageKey;
        final List<String> evidenced = new ArrayList<>();
        final List<String> notRecorded = new ArrayList<>();
        final List<Map<String, Object>> gaps = new ArrayList<>();
        final List<String> stale = new ArrayList<>();
        int rowsClosed;
        int changes;
        String currentStageKey;
        String instanceStatus;
    }

    /**
     * The roles a catch-up fetches evidence for. PRICING and CREDIT_PROPOSAL joined with owner decision D-L2 (d)
     * (2026-12-03): each now has an explicit named person's act — the price of record ACCEPTED (risk-service) and the
     * credit proposal SIGNED OFF (decision-service) — so they close on re-fetched evidence like SPREAD_CONFIRM and
     * RATING, instead of sitting as a gap behind the credit decision. KYC_CDD is unchanged.
     */
    private static final Set<LifecycleRole> FETCHABLE = EnumSet.of(LifecycleRole.INTAKE, LifecycleRole.KYC_CDD,
            LifecycleRole.SPREADING, LifecycleRole.SPREAD_CONFIRM, LifecycleRole.RATING,
            LifecycleRole.CAPITAL_PROJECTION, LifecycleRole.PRICING, LifecycleRole.CREDIT_PROPOSAL,
            LifecycleRole.APPROVAL, LifecycleRole.DOCUMENTATION, LifecycleRole.LIMIT_SETUP_BOOKING);

    private static final Set<String> RECONCILE_STEERING = Set.of("evidenceref", "act", "status", "outcome",
            "attributedto", "occurredat", "decisionid");

    private final WorkflowEngine engine;
    private final WorkflowInstanceRepository instances;
    private final WorkflowStageStateRepository stages;
    private final WorkflowTransitionRepository transitions;
    private final WorkItemService workItems;
    private final AuditService audit;
    private final ActorTypeResolver actorTypes;
    private final ActorDirectory directory;
    private final DecisionEvidenceClient decisions;
    private final RiskEvidenceClient risk;
    private final CounterpartyEvidenceClient counterparties;
    private final SpreadMakerClient origination;
    private final com.helix.workflow.client.DefinitionClient definitions;
    private final TransactionTemplate tx;
    private final boolean enabled;
    private final CatchUpMode mode;
    /** {@code helix.workflow.evidence.deadline-ms}: the evidence request's total wall-clock budget before its write. */
    private final long deadlineMs;
    /**
     * {@code helix.workflow.evidence.reconcile-roles} (an owner call, opt-in): the roles one of which the caller of
     * {@code POST /evidence/reconcile} must hold. Empty (the default) = any named X-Actor, as before.
     */
    private final Set<String> reconcileRoles;

    public EvidenceService(WorkflowEngine engine, WorkflowInstanceRepository instances,
                           WorkflowStageStateRepository stages, WorkflowTransitionRepository transitions,
                           WorkItemService workItems, AuditService audit, ActorTypeResolver actorTypes,
                           @Autowired(required = false) ActorDirectory directory,
                           DecisionEvidenceClient decisions, RiskEvidenceClient risk,
                           CounterpartyEvidenceClient counterparties, SpreadMakerClient origination,
                           com.helix.workflow.client.DefinitionClient definitions,
                           PlatformTransactionManager txManager,
                           @Value("${helix.workflow.evidence.enabled:true}") boolean enabled,
                           @Value("${helix.workflow.evidence.catch-up:OFF}") String catchUp,
                           @Value("${helix.workflow.evidence.deadline-ms:15000}") long deadlineMs,
                           @Value("${helix.workflow.evidence.reconcile-roles:}") String reconcileRoles) {
        this.engine = engine;
        this.instances = instances;
        this.stages = stages;
        this.transitions = transitions;
        this.workItems = workItems;
        this.audit = audit;
        this.actorTypes = actorTypes;
        this.directory = directory;
        this.decisions = decisions;
        this.risk = risk;
        this.counterparties = counterparties;
        this.origination = origination;
        this.definitions = definitions;
        this.tx = new TransactionTemplate(txManager);
        this.enabled = enabled;
        CatchUpMode m;
        try {
            m = CatchUpMode.valueOf(catchUp == null ? "OFF" : catchUp.trim().toUpperCase(Locale.ROOT));
        } catch (IllegalArgumentException e) {
            log.warn("helix.workflow.evidence.catch-up={} is not OFF or NOT_RECORDED; using OFF", catchUp);
            m = CatchUpMode.OFF;
        }
        this.mode = m;
        this.deadlineMs = deadlineMs;
        Set<String> roles = new java.util.TreeSet<>();
        if (reconcileRoles != null) {
            for (String r : reconcileRoles.split(",")) {
                if (!r.isBlank()) roles.add(r.trim().toUpperCase(Locale.ROOT));
            }
        }
        this.reconcileRoles = Set.copyOf(roles);
    }

    public CatchUpMode mode() {
        return mode;
    }

    // =============================================================== POST /instances/{ref}/evidence

    private static final ObjectMapper JSON = new ObjectMapper();

    /**
     * Record one domain act as evidence, from the raw request body. Never {@code @Transactional}: every
     * upstream read (the act, the catch-up evidence, the pack and the assignment masters) happens before the
     * one short write transaction, and that transaction is pinned to the master snapshot, so the single
     * SQLite connection is never held across an HTTP call.
     */
    public Map<String, Object> evidenceRaw(String ref, String rawBody, String actor) {
        long startedNanos = System.nanoTime();   // the deadline counts the whole request
        // 1. KIND GATE FIRST — before the body, the kill switch or the act name is even looked at.
        requireActOwnerKind(ref, actor);
        Object parsed;
        try {
            parsed = rawBody == null || rawBody.isBlank() ? null : JSON.readValue(rawBody, Object.class);
        } catch (Exception e) {
            throw ApiException.badRequest("EVIDENCE_BODY_UNREADABLE: the evidence body is not JSON; send"
                    + " {act, evidenceRef}");
        }
        if (parsed != null && !(parsed instanceof Map<?, ?>)) {
            throw ApiException.badRequest("EVIDENCE_BODY_UNREADABLE: the evidence body must be a JSON object"
                    + " {act, evidenceRef}, not a " + (parsed instanceof List<?> ? "list" : "plain value"));
        }
        @SuppressWarnings("unchecked")
        Map<String, Object> body = (Map<String, Object>) parsed;
        return evidence(ref, body, actor, startedNanos);
    }

    /** The first gate: a SERVICE principal that owns at least one act. A human or an AI agent never records one. */
    private void requireActOwnerKind(String ref, String actor) {
        PrincipalKind kind = kindOf(actor);
        boolean named = actor != null && !actor.isBlank();
        boolean anOwner = named && java.util.Arrays.stream(Act.values())
                .anyMatch(a -> a.owner.equalsIgnoreCase(actor.trim()));
        if (kind != PrincipalKind.SERVICE || !anOwner) {
            List<String> owners = new ArrayList<>();
            for (Act a : Act.values()) if (!owners.contains(a.owner)) owners.add(a.owner);
            throw refuse(ref, actor, null, null, HttpStatus.FORBIDDEN, "FORBIDDEN",
                    "Only an act's owning SERVICE principal (" + HumanText.list(owners) + ") records lifecycle"
                            + " evidence; " + (!named ? "no X-Actor was given"
                            : "'" + actor + "' is " + (kind == null ? "an unresolved principal" : "a " + kind
                            + " principal") + (kind == PrincipalKind.SERVICE ? " that owns no act" : ""))
                            + ". The engine re-fetches every act from its owner; nobody types one in");
        }
    }

    /** Record one domain act as evidence (the body already read as an object). */
    public Map<String, Object> evidence(String ref, Map<String, Object> body, String actor) {
        return evidence(ref, body, actor, System.nanoTime());
    }

    private Map<String, Object> evidence(String ref, Map<String, Object> body, String actor, long startedNanos) {
        requireActOwnerKind(ref, actor);
        Map<String, Object> b = body == null ? Map.of() : body;
        List<String> ignored = new ArrayList<>();
        for (String k : b.keySet()) {
            if (!"act".equals(k) && !"evidenceRef".equals(k)) ignored.add(k);
        }
        Object rawAct = b.get("act");
        String evidenceRef = b.get("evidenceRef") == null ? null : String.valueOf(b.get("evidenceRef")).trim();
        if (!enabled) {
            throw refuse(ref, actor, rawAct, evidenceRef, HttpStatus.CONFLICT, "EVIDENCE_DISABLED",
                    "EVIDENCE_DISABLED: the evidence path is switched off (helix.workflow.evidence.enabled=false)");
        }
        Act act = Act.parse(rawAct);
        if (act == null) {
            throw refuse(ref, actor, rawAct, evidenceRef, HttpStatus.CONFLICT, "UNKNOWN_ACT",
                    "UNKNOWN_ACT: '" + rawAct + "' is not a domain act this engine records (expected one of "
                            + HumanText.list(List.of(Act.values())) + ")");
        }
        // The caller must own THIS act (a SERVICE principal that owns another act is still refused).
        if (!act.owner.equalsIgnoreCase(actor.trim())) {
            throw refuse(ref, actor, act, evidenceRef, HttpStatus.FORBIDDEN, "FORBIDDEN",
                    "Only " + act.owner + " (a SERVICE principal) records " + act + "; '" + actor + "' is a"
                            + " SERVICE principal but not that act's owner. The engine re-fetches every act from"
                            + " its owner; nobody types one in");
        }
        if (evidenceRef == null || evidenceRef.isBlank()) {
            throw refuse(ref, actor, act, evidenceRef, HttpStatus.CONFLICT, "EVIDENCE_NOT_FOUND",
                    "EVIDENCE_NOT_FOUND: an evidenceRef naming the owner's record is required for " + act);
        }
        // 2. RE-FETCH the act from its owner, outside any transaction (502 propagates, nothing changed).
        JsonNode app = origination.application(ref);
        ActEvidence ae;
        try {
            ae = fetchAct(ref, act, evidenceRef, app);
        } catch (EvidenceNotFound nf) {
            throw refuse(ref, actor, act, evidenceRef, HttpStatus.CONFLICT, "EVIDENCE_NOT_FOUND",
                    "EVIDENCE_NOT_FOUND: " + nf.getMessage() + " — nothing was closed");
        }
        Applied done;
        try {
            done = apply(ref, ae, actor, app, startedNanos);
        } catch (ApiException e) {
            if (e.getStatus() == HttpStatus.FORBIDDEN || e.getStatus() == HttpStatus.CONFLICT) {
                stampRefused(ref, actor, act, evidenceRef, e.getStatus().value(), e.getMessage());
            }
            throw e;
        }
        Map<String, Object> out = describe(ref, ae, actor, done);
        out.put("ignoredFields", ignored);
        return out;
    }

    // =============================================================== POST /evidence/reconcile

    /**
     * Derive every act from its owners (decision history, then the deal's CAD cases, then the application
     * status) and apply it through the same path; close legacy stage rows whose stage is closed or whose
     * instance ended. Accepts NO evidence: a steering key is a 400 before anything is read or written.
     */
    public Map<String, Object> reconcile(String ref, Map<String, String> query, Map<String, Object> body,
                                         String requestedBy) {
        List<String> steering = new ArrayList<>();
        for (Map<String, ?> m : List.<Map<String, ?>>of(query == null ? Map.of() : query,
                body == null ? Map.of() : body)) {
            for (String k : m.keySet()) {
                if (RECONCILE_STEERING.contains(k.toLowerCase(Locale.ROOT))) steering.add(k);
            }
        }
        if (!steering.isEmpty()) {
            throw ApiException.badRequest("RECONCILE_DERIVES_EVIDENCE: reconcile derives every act from its owners"
                    + " and accepts no evidence; remove " + HumanText.list(steering) + ". Nothing was read or written");
        }
        if (requestedBy == null || requestedBy.isBlank()) {
            throw ApiException.badRequest("A named X-Actor is required to run the evidence reconcile");
        }
        requireReconcileRole(requestedBy);
        if (!enabled) {
            throw ApiException.conflict("EVIDENCE_DISABLED: the evidence path is switched off"
                    + " (helix.workflow.evidence.enabled=false), so reconcile derives nothing");
        }
        List<WorkflowInstance> targets;
        if (ref != null && !ref.isBlank()) {
            targets = instances.findByApplicationReference(ref.trim()).map(List::of).orElse(List.of());
        } else {
            targets = instances.findAll();
        }
        int examined = 0, evidenced = 0, notRecorded = 0, staleCount = 0, rowsClosed = 0, changed = 0;
        List<Map<String, Object>> failures = new ArrayList<>();
        List<Map<String, Object>> moved = new ArrayList<>();
        for (WorkflowInstance snap : targets) {
            String r = snap.getApplicationReference();
            examined++;
            try {
                List<Applied> results = new ArrayList<>();
                if ("ACTIVE".equals(snap.getStatus())) {
                    results.addAll(reconcileActs(r));
                }
                int legacy = closeLegacyRows(r);
                rowsClosed += legacy;
                changed += legacy;
                for (Applied a : results) {
                    evidenced += a.evidenced.size();
                    notRecorded += a.notRecorded.size();
                    staleCount += a.stale.size();
                    rowsClosed += a.rowsClosed;
                    changed += a.changes;
                    if (a.changes > 0) {
                        Map<String, Object> m = new LinkedHashMap<>();
                        m.put("applicationReference", r);
                        m.put("outcome", a.outcome);
                        m.put("stagesEvidenced", a.evidenced);
                        m.put("stagesNotRecorded", a.notRecorded);
                        m.put("currentStageKey", a.currentStageKey);
                        moved.add(m);
                    }
                }
            } catch (RuntimeException e) {
                Map<String, Object> f = new LinkedHashMap<>();
                f.put("applicationReference", r);
                f.put("reason", e.getMessage());
                failures.add(f);
                log.warn("evidence reconcile skipped {} ({})", r, e.getMessage());
            }
        }
        Map<String, Object> report = new LinkedHashMap<>();
        report.put("requestedBy", requestedBy);
        report.put("catchUpMode", mode.name());
        report.put("examined", examined);
        report.put("stagesEvidenced", evidenced);
        report.put("stagesNotRecorded", notRecorded);
        report.put("stale", staleCount);
        report.put("rowsClosed", rowsClosed);
        report.put("changed", changed);
        report.put("moved", moved);
        report.put("failures", failures);
        Map<String, Object> detail = new LinkedHashMap<>(report);
        detail.remove("moved");
        detail.put("failures", failures.size());
        String summary = "Evidence reconcile: " + examined + " examined, " + changed + " change(s), requested by "
                + requestedBy;
        tx.executeWithoutResult(s -> audit.engine("WORKFLOW_EVIDENCE_RECONCILED", "WorkflowInstance",
                ref == null || ref.isBlank() ? "*" : ref, summary, detail));
        return report;
    }

    /**
     * The opt-in reconcile role gate ({@code helix.workflow.evidence.reconcile-roles}). Unset: any named X-Actor
     * may run the reconcile (it derives every act from the owners and accepts no evidence, so the caller steers
     * nothing). Set: the caller must hold one of the roles per the ACTOR_ROLE directory, and the gate is
     * FAIL-CLOSED — a directory outage under the fail-closed posture is the posture's 403, and an outage under a
     * governed fail-open posture (no answer at all) is refused too, since nothing then shows the caller holds the
     * role. Runs before anything is read or written, outside any transaction (the directory is an HTTP read).
     */
    private void requireReconcileRole(String requestedBy) {
        if (reconcileRoles.isEmpty()) {
            return;
        }
        if (directory == null) {
            throw ApiException.forbiddenAutonomy("RECONCILE_ROLE_REQUIRED: the evidence reconcile is limited to "
                    + HumanText.sorted(reconcileRoles) + " (helix.workflow.evidence.reconcile-roles), and no ACTOR_ROLE"
                    + " directory is wired on this service to show that '" + requestedBy + "' holds one; refused."
                    + " Nothing was read or written");
        }
        Set<String> held = directory.rolesFor(requestedBy);   // a fail-closed outage throws the posture's 403 here
        if (held == null) {
            throw ApiException.forbiddenAutonomy("RECONCILE_ROLE_REQUIRED: the ACTOR_ROLE directory cannot be read, so"
                    + " '" + requestedBy + "' cannot be shown to hold one of " + HumanText.sorted(reconcileRoles)
                    + " (helix.workflow.evidence.reconcile-roles); this gate fails closed. Nothing was read or written");
        }
        if (held.stream().noneMatch(reconcileRoles::contains)) {
            throw ApiException.forbiddenAutonomy("RECONCILE_ROLE_REQUIRED: '" + requestedBy + "' does not hold a role"
                    + " permitted to run the evidence reconcile (needs one of " + HumanText.sorted(reconcileRoles)
                    + "; has " + HumanText.sorted(held) + ") — helix.workflow.evidence.reconcile-roles."
                    + " Nothing was read or written");
        }
    }

    private List<Applied> reconcileActs(String ref) {
        List<Applied> out = new ArrayList<>();
        JsonNode app = origination.application(ref);
        List<JsonNode> history = decisions.history(ref);
        JsonNode newest = null;
        for (JsonNode d : history) {
            if (newest == null || d.path("id").asLong() > newest.path("id").asLong()) newest = d;
        }
        if (newest != null) {
            String dref = "decision:" + newest.path("id").asLong();
            Act act = "DECIDED".equalsIgnoreCase(newest.path("status").asText())
                    ? Act.CREDIT_DECISION_DECIDED : Act.CREDIT_DECISION_ROUTED;
            out.add(applyDerived(ref, act, dref, app));
        }
        List<JsonNode> cases = decisions.cadCases(ref);
        JsonNode latest = cases.isEmpty() ? null : cases.get(cases.size() - 1);
        if (latest != null) {
            String st = latest.path("status").asText("");
            String cref = "cad:" + latest.path("id").asLong();
            if ("COMPLETED".equals(st) || "LIMIT_RELEASED".equals(st)) {
                out.add(applyDerived(ref, Act.CAD_COMPLETED, cref, app));
            }
            if ("LIMIT_RELEASED".equals(st)) {
                out.add(applyDerived(ref, Act.CAD_LIMIT_RELEASED, cref, app));
            }
        }
        if (app != null && "WITHDRAWN".equalsIgnoreCase(app.path("status").asText())) {
            out.add(applyDerived(ref, Act.APPLICATION_WITHDRAWN, "application:" + ref, app));
        }
        return out;
    }

    private Applied applyDerived(String ref, Act act, String evidenceRef, JsonNode app) {
        try {
            ActEvidence ae = fetchAct(ref, act, evidenceRef, app);
            return apply(ref, ae, RECONCILER, app, null);
        } catch (EvidenceNotFound nf) {
            Applied a = new Applied();
            a.outcome = "EVIDENCE_NOT_FOUND";
            return a;
        } catch (ApiException e) {
            if (e.getStatus() == HttpStatus.CONFLICT) {
                Applied a = new Applied();
                a.outcome = e.getMessage();
                return a;
            }
            throw e;
        }
    }

    /** Close legacy open STAGE_ rows whose stage is closed, or whose instance has ended. */
    private int closeLegacyRows(String ref) {
        Integer n = tx.execute(s -> {
            WorkflowInstance wf = instances.findByApplicationReference(ref).orElse(null);
            if (wf == null) return 0;
            boolean ended = !"ACTIVE".equals(wf.getStatus());
            int closed = 0;
            if (ended) {
                closed += workItems.closeEngineStageRows(ref, null, "WITHDRAWN", RECONCILER,
                        "WORKFLOW_" + wf.getStatus(), "LEGACY_RECONCILE").size();
            } else {
                for (WorkflowStageState st : stages.findByInstanceIdOrderByOrdinalAsc(wf.getId())) {
                    if ("COMPLETE".equals(st.getStatus())) {
                        closed += workItems.closeEngineStageRows(ref, st.getStageKey(), "COMPLETED",
                                st.getAttributedTo() != null ? st.getAttributedTo()
                                        : st.getCompletedBy() != null ? st.getCompletedBy() : RECONCILER,
                                "WORKFLOW_STAGE_CLOSED", "LEGACY_RECONCILE").size();
                    } else if ("SKIPPED".equals(st.getStatus())) {
                        closed += workItems.closeEngineStageRows(ref, st.getStageKey(), "WITHDRAWN", RECONCILER,
                                "WORKFLOW_STAGE_SKIPPED", "LEGACY_RECONCILE").size();
                    } else if ("PENDING".equals(st.getStatus()) && st.getRearmedAt() != null) {
                        // A RE-ARMED PENDING stage (a send-back or a re-route reset it) holds no live entry: its
                        // open row is a leftover. (An unblocked stage back at PENDING was never re-armed.)
                        closed += workItems.closeEngineStageRows(ref, st.getStageKey(), "WITHDRAWN", RECONCILER,
                                "WORKFLOW_STAGE_REARMED", "LEGACY_RECONCILE").size();
                    }
                }
            }
            return closed;
        });
        return n == null ? 0 : n;
    }

    // =============================================================== re-fetch (outside any transaction)

    /** The ref does not resolve to that act on this application. */
    static final class EvidenceNotFound extends RuntimeException {
        EvidenceNotFound(String m) {
            super(m);
        }
    }

    private ActEvidence fetchAct(String ref, Act act, String evidenceRef, JsonNode app) {
        switch (act) {
            case CREDIT_DECISION_ROUTED, CREDIT_DECISION_DECIDED -> {
                long id = idOf(evidenceRef, "decision:");
                JsonNode row = null;
                for (JsonNode d : decisions.history(ref)) {
                    if (d.path("id").asLong(-1) == id) row = d;
                }
                if (row == null) {
                    throw new EvidenceNotFound("decision #" + id + " is not a credit decision of " + ref);
                }
                String status = row.path("status").asText("");
                if (act == Act.CREDIT_DECISION_ROUTED) {
                    String by = text(row, "routedBy");
                    return new ActEvidence(act, evidenceRef, new Ev(act.name(), evidenceRef,
                            instant(row, "createdAt"), by, kindName(by), null), null, text(row, "decisionMode"));
                }
                if (!"DECIDED".equalsIgnoreCase(status)) {
                    throw new EvidenceNotFound("decision #" + id + " of " + ref + " is " + status + ", not DECIDED");
                }
                String outcome = row.path("outcome").asText("").toUpperCase(Locale.ROOT);
                String by = text(row, "decidedBy");
                String mode = text(row, "decisionMode");
                String kind = decidedByKind(row, by);
                String kindOfEvidence = "DECLINE".equals(outcome) ? "CREDIT_DECISION_DECLINED" : act.name();
                // BDB week 3: an AUTOMATED approval closes APPROVAL only through this narrow, re-fetched admission
                // (closable): the row states its policy and its two distinct signers, who ride on the evidence as
                // `maker`. The trail stays SYSTEM, attributed to policy:<code>@<v>.
                String signers = automatedApprovalSigners(row, outcome);
                if (signers != null) kindOfEvidence = AUTOMATED_APPROVAL_EVIDENCE;
                return new ActEvidence(act, evidenceRef, new Ev(kindOfEvidence, evidenceRef,
                        instant(row, "decidedAt"), by, kind, signers), outcome, mode);
            }
            case CAD_COMPLETED, CAD_LIMIT_RELEASED -> {
                long id = idOf(evidenceRef, "cad:");
                JsonNode cas = null;
                for (JsonNode c : decisions.cadCases(ref)) {
                    if (c.path("id").asLong(-1) == id) cas = c;
                }
                if (cas == null) {
                    throw new EvidenceNotFound("CAD case #" + id + " is not a CAD case of " + ref);
                }
                String st = cas.path("status").asText("");
                boolean ok = act == Act.CAD_COMPLETED
                        ? ("COMPLETED".equals(st) || "LIMIT_RELEASED".equals(st)) : "LIMIT_RELEASED".equals(st);
                if (!ok) {
                    throw new EvidenceNotFound("CAD case #" + id + " of " + ref + " is " + st + ", not "
                            + (act == Act.CAD_COMPLETED ? "COMPLETED" : "LIMIT_RELEASED"));
                }
                Ev ev = cadLine(ref, act == Act.CAD_COMPLETED ? "CAD_COMPLETED" : "CAD_LIMIT_RELEASE",
                        instant(cas, "createdAt"), act.name(), evidenceRef, id, decisionIdOf(cas));
                if (ev == null) {
                    throw new EvidenceNotFound("decision-service records no "
                            + (act == Act.CAD_COMPLETED ? "CAD_COMPLETED" : "CAD_LIMIT_RELEASE")
                            + " act for CAD case #" + id + " of " + ref);
                }
                return new ActEvidence(act, evidenceRef, ev, null, null);
            }
            case AUTO_DECISION_REVERSED, AUTO_DECISION_REVERSAL_FAILED -> {
                long id = idOf(evidenceRef, "reversal:");
                JsonNode rv = decisions.reversal(id);
                if (rv == null || !ref.equals(text(rv, "applicationReference"))) {
                    throw new EvidenceNotFound("reversal #" + id + " is not an override / appeal of " + ref);
                }
                long declined = rv.path("decisionId").asLong(-1);
                JsonNode row = null;
                for (JsonNode d : decisions.history(ref)) {
                    if (d.path("id").asLong(-2) == declined) row = d;
                }
                String reversedOutcome = row == null ? "" : row.path("outcome").asText("").toUpperCase(Locale.ROOT);
                if (row == null || !"AUTOMATED".equalsIgnoreCase(text(row, "decisionMode"))
                        || !"DECIDED".equalsIgnoreCase(row.path("status").asText(""))
                        || !("DECLINE".equals(reversedOutcome) || "APPROVE".equals(reversedOutcome)
                        || "CONDITIONAL_APPROVE".equals(reversedOutcome))) {
                    throw new EvidenceNotFound("reversal #" + id + " names decision #" + declined
                            + ", which is not an AUTOMATED decline or approval of " + ref);
                }
                String status = rv.path("status").asText("");
                if (act == Act.AUTO_DECISION_REVERSAL_FAILED && !"ROUTE_FAILED".equals(status)) {
                    throw new EvidenceNotFound("reversal #" + id + " of " + ref + " is " + status + ", not ROUTE_FAILED");
                }
                String by = text(rv, "requestedBy");
                // decisionMode carries the reversal's status: a ROUTE_FAILED reversal never reopens a lifecycle.
                // BDB week 3: `maker` carries the reversed decision's outcome (DECLINE / APPROVE / CONDITIONAL_APPROVE).
                return new ActEvidence(act, evidenceRef, new Ev(act.name(), evidenceRef, instant(rv, "createdAt"), by,
                        kindName(by), reversedOutcome), "decision:" + declined, status);
            }
            case APPLICATION_WITHDRAWN -> {
                if (!("application:" + ref).equals(evidenceRef)) {
                    throw new EvidenceNotFound("'" + evidenceRef + "' is not application:" + ref);
                }
                if (app == null) throw new EvidenceNotFound("origination holds no application " + ref);
                String st = app.path("status").asText("");
                if (!"WITHDRAWN".equalsIgnoreCase(st)) {
                    throw new EvidenceNotFound("application " + ref + " is " + st + ", not WITHDRAWN");
                }
                String by = text(app, "statusAttributedTo");
                Instant at = instant(app, "statusChangedAt");
                if (at == null) at = instant(app, "updatedAt");
                return new ActEvidence(act, evidenceRef, new Ev(act.name(), evidenceRef, at, by,
                        by == null ? null : kindName(by), null), null, null);
            }
            default -> throw new EvidenceNotFound("unsupported act " + act);
        }
    }

    /**
     * decision-service's own audit line for a CAD act (the case records no completer). A line whose detail names
     * a {@code caseId} belongs to that case only; a line naming none (a legacy line) is matched by time, as
     * before. {@code caseDecisionId} is the case's own decisionId (null on a legacy case), carried as the
     * evidence's cycle.
     */
    private Ev cadLine(String ref, String eventType, Instant notBefore, String evidenceKind, String evidenceRef,
                       long caseId, Long caseDecisionId) {
        JsonNode best = null;
        for (JsonNode e : decisions.applicationAudit(ref)) {
            if (!eventType.equals(e.path("eventType").asText())) continue;
            JsonNode lineCase = e.path("detail").path("caseId");
            if (!lineCase.isMissingNode() && !lineCase.isNull() && !lineCase.asText("").isBlank()
                    && lineCase.asLong(Long.MIN_VALUE) != caseId) {
                continue;   // another case's line
            }
            Instant at = instant(e, "occurredAt");
            if (notBefore != null && at != null && at.isBefore(notBefore)) continue;
            if (best == null || (at != null && at.isAfter(instant(best, "occurredAt")))) best = e;
        }
        if (best == null) return null;
        String by = text(best, "actor");
        // The act belongs to the cycle its CASE was opened in: the approved decision the case records
        // (cycleDecisionId), else — a legacy case — the case's createdAt (cycleAt). See cycleStaleReason.
        return new Ev(evidenceKind, evidenceRef, instant(best, "occurredAt"), by, kindName(by), null, notBefore,
                caseDecisionId);
    }

    /** A CAD case's {@code decisionId} as decision-service serves it, verbatim; null when absent (legacy). */
    static Long decisionIdOf(JsonNode cas) {
        if (cas == null) return null;
        JsonNode v = cas.path("decisionId");
        if (v.isMissingNode() || v.isNull()) return null;
        if (v.canConvertToLong()) return v.asLong();
        String t = v.asText("").trim();
        if (t.isEmpty()) return null;
        try {
            return Long.parseLong(t);
        } catch (NumberFormatException e) {
            return null;
        }
    }

    /**
     * {@code decidedBy} as an attribution: the literal {@code COMMITTEE} is a HUMAN act only on a committee-mode
     * decision (origination's DECIDER_NOT_HUMAN rule); on any other row it is decision-service's own SYSTEM
     * finalisation, never a person.
     */
    private String decidedByKind(JsonNode row, String by) {
        // BDB H.3: an AUTOMATED decision is decided by a signed policy ("policy:<code>@<version>"), never a person.
        if ("AUTOMATED".equalsIgnoreCase(text(row, "decisionMode")) || (by != null && by.startsWith("policy:"))) {
            return "SYSTEM";
        }
        if ("COMMITTEE".equalsIgnoreCase(by)) {
            return row.path("committeeMode").asBoolean(false)
                    || "COMMITTEE".equalsIgnoreCase(text(row, "decisionMode")) ? "HUMAN" : "SYSTEM";
        }
        return kindName(by);
    }

    /**
     * A CAD act belongs to the DECISION cycle its CASE was opened in; a superseded cycle's act is STALE_EVIDENCE
     * and closes nothing, however late the completion line itself is. Returns why it is stale, or null.
     *
     * <ul>
     *   <li><b>The case records its decision</b> ({@code cycleDecisionId}): the act is current only when that
     *       decision is APPROVAL's decision of record — the DECIDED evidence that closed APPROVAL (its
     *       {@code evidenceRef} {@code decision:<id>}), or that this very apply's catch-up closes it with
     *       ({@link #approvalOfRecord}). APPROVAL open with nothing closing it (re-armed by a re-route, a REFER or
     *       a send-back) holds no decision of record, so the act is stale.</li>
     *   <li><b>A legacy case</b> (no decisionId), or an APPROVAL closed WITHOUT a decision reference (the
     *       committee gate's votes, a manual close): bound by time, as before — a case opened before APPROVAL was
     *       re-armed is a superseded cycle's case. A send-back that re-arms only DOCUMENTATION or a later stage is
     *       rework inside the SAME approval: its one CAD case stays current, and a completion line from before
     *       that send-back is already refused by the act's own {@code stale} check.</li>
     * </ul>
     */
    static String cycleStaleReason(List<WorkflowStageState> all, Ev ev, String approvalOfRecord) {
        if (ev == null) return null;
        if (ev.cycleDecisionId() != null && approvalOfRecord != null) {
            String bound = "decision:" + ev.cycleDecisionId();
            if (bound.equals(approvalOfRecord)) return null;
            return "belongs to a superseded decision cycle: its case was opened for decision #" + ev.cycleDecisionId()
                    + ", and " + (NO_DECISION_OF_RECORD.equals(approvalOfRecord)
                    ? "APPROVAL holds no decision of record (it is open and nothing closes it)"
                    : "APPROVAL's decision of record is " + approvalOfRecord);
        }
        if (ev.cycleAt() == null) return null;
        for (WorkflowStageState s : all) {
            if (!LifecycleRole.APPROVAL.name().equals(s.getLifecycleRole())) continue;
            if (s.getRearmedAt() != null && ev.cycleAt().isBefore(s.getRearmedAt())) {
                return "belongs to a superseded decision cycle (its case was opened before APPROVAL was re-armed)";
            }
        }
        return null;
    }

    /** {@link #approvalOfRecord}: APPROVAL is open and nothing in this apply closes it. */
    static final String NO_DECISION_OF_RECORD = "";

    /**
     * APPROVAL's decision of record as this apply leaves it, for binding a CAD act by its case's decisionId:
     * the {@code decision:<id>} evidence that closed APPROVAL (basis EVIDENCED), else — APPROVAL still open — the
     * catch-up evidence this apply closes it with (the same conditions the catch-up loop applies), else
     * {@link #NO_DECISION_OF_RECORD}. {@code null} when no binding by id is possible (no APPROVAL stage, APPROVAL
     * closed without a decision reference, or BLOCKED — a human hold, which the act then meets as STAGE_BLOCKED),
     * so the legacy time rule applies.
     */
    private String approvalOfRecord(List<WorkflowStageState> all, Map<LifecycleRole, Ev> fetched) {
        WorkflowStageState appr = byRole(all, LifecycleRole.APPROVAL);
        if (appr == null || "BLOCKED".equals(appr.getStatus())) return null;
        if (isClosed(appr)) {
            String ref = appr.getEvidenceRef();
            return WorkflowEngine.BASIS_EVIDENCED.equals(appr.getCompletionBasis()) && ref != null
                    && ref.startsWith("decision:") ? ref : null;
        }
        Ev se = fetched == null ? null : fetched.get(LifecycleRole.APPROVAL);
        if (se != null && isOpen(appr) && !stale(appr, se.occurredAt()) && !engine.approvalGateOpen(appr)
                && closable(appr, se)) {
            return se.evidenceRef();
        }
        return NO_DECISION_OF_RECORD;
    }

    /** One read per role, for the open stages before the act's stage. Absent evidence is simply not in the map. */
    private Map<LifecycleRole, Ev> fetchCatchUp(String ref, Set<LifecycleRole> roles, JsonNode app) {
        Map<LifecycleRole, Ev> out = new EnumMap<>(LifecycleRole.class);
        if (roles.isEmpty()) return out;
        if (roles.contains(LifecycleRole.INTAKE) || roles.contains(LifecycleRole.SPREADING)
                || roles.contains(LifecycleRole.SPREAD_CONFIRM)) {
            List<JsonNode> versions = origination.spreadVersions(ref);
            if (!versions.isEmpty()) {
                JsonNode first = versions.get(0);
                JsonNode last = versions.get(versions.size() - 1);
                String firstBy = text(first, "createdBy");
                out.put(LifecycleRole.INTAKE, new Ev("SPREAD_VERSION_CREATED",
                        "spread-version:" + ref + ":" + first.path("versionNo").asInt(), instant(first, "createdAt"),
                        firstBy, kindName(firstBy), null));
                String lastBy = text(last, "createdBy");
                String vref = "spread-version:" + ref + ":" + last.path("versionNo").asInt();
                out.put(LifecycleRole.SPREADING, new Ev("SPREAD_VERSION_CREATED", vref,
                        instant(last, "createdAt"), lastBy, kindName(lastBy), null));
                String conf = text(last, "confirmedBy");
                if (conf != null) {
                    out.put(LifecycleRole.SPREAD_CONFIRM, new Ev("SPREAD_CONFIRMED", vref,
                            instant(last, "confirmedAt"), conf, kindName(conf), lastBy));
                }
            }
        }
        if (roles.contains(LifecycleRole.KYC_CDD) && app != null && app.path("counterpartyId").canConvertToLong()
                && !app.path("counterpartyId").isNull()) {
            long cpId = app.path("counterpartyId").asLong();
            JsonNode cp = counterparties.counterparty(cpId);
            if (cp != null && "VERIFIED".equalsIgnoreCase(cp.path("kycStatus").asText())) {
                String by = text(cp, "verifiedBy");
                out.put(LifecycleRole.KYC_CDD, new Ev("KYC_VERIFIED", "counterparty:" + cpId,
                        instant(cp, "verifiedAt"), by, kindName(by), null));
            }
        }
        // ONE risk read serves RATING, CAPITAL_PROJECTION and PRICING (the request's deadline counts every read).
        if (roles.contains(LifecycleRole.RATING) || roles.contains(LifecycleRole.CAPITAL_PROJECTION)
                || roles.contains(LifecycleRole.PRICING)) {
            JsonNode sum = risk.summary(ref);
            if (sum != null) {
                // PRICING (D-L2 (d)): the price of record — the summary's CURRENT pricing row — accepted by a named
                // person. Acceptance is per row, so a re-price (a new, unaccepted row) is no evidence until accepted.
                JsonNode pricing = sum.path("pricing");
                String acceptedBy = pricing.isObject() ? text(pricing, "acceptedBy") : null;
                if (acceptedBy != null && !pricing.path("id").isMissingNode() && !pricing.path("id").isNull()) {
                    out.put(LifecycleRole.PRICING, new Ev("PRICING_ACCEPTED", "pricing:" + pricing.path("id").asText(),
                            instant(pricing, "acceptedAt"), acceptedBy, kindName(acceptedBy), null));
                }
                JsonNode rating = sum.path("rating");
                if (rating.isObject() && rating.path("confirmed").asBoolean(false)) {
                    String by = text(rating, "confirmedBy");
                    out.put(LifecycleRole.RATING, new Ev("RATING_CONFIRMED", "rating:" + rating.path("id").asText(ref),
                            instant(rating, "confirmedAt"), by, kindName(by), null));
                }
                JsonNode capital = sum.path("capital");
                if (capital.isObject()) {
                    out.put(LifecycleRole.CAPITAL_PROJECTION, new Ev("CAPITAL_PROJECTED",
                            "capital:" + capital.path("id").asText(ref), instant(capital, "createdAt"), null,
                            "SYSTEM", null));
                }
            }
        }
        // CREDIT_PROPOSAL (D-L2 (d)): the credit proposal of record — its LATEST version — signed off by a named person.
        // A re-generate writes a new, unsigned version, so an older version's signature is no evidence for the current
        // document. The generator rides along as the maker: closable() refuses a sign-off by the version's generator.
        if (roles.contains(LifecycleRole.CREDIT_PROPOSAL)) {
            JsonNode cp = decisions.creditProposal(ref);
            String signer = cp == null ? null : text(cp, "signedOffBy");
            if (signer != null && cp.path("version").canConvertToInt()) {
                out.put(LifecycleRole.CREDIT_PROPOSAL, new Ev("CREDIT_PROPOSAL_SIGNED_OFF",
                        "proposal:" + ref + ":v" + cp.path("version").asInt(), instant(cp, "signedOffAt"), signer,
                        kindName(signer), text(cp, "generatedBy")));
            }
        }
        if (roles.contains(LifecycleRole.APPROVAL)) {
            JsonNode best = null;
            for (JsonNode d : decisions.history(ref)) {
                String o = d.path("outcome").asText("");
                if ("DECIDED".equalsIgnoreCase(d.path("status").asText())
                        && ("APPROVE".equals(o) || "CONDITIONAL_APPROVE".equals(o))) {
                    if (best == null || d.path("id").asLong() > best.path("id").asLong()) best = d;
                }
            }
            if (best != null) {
                String by = text(best, "decidedBy");
                String kind = decidedByKind(best, by);
                String signers = automatedApprovalSigners(best, best.path("outcome").asText(""));
                out.put(LifecycleRole.APPROVAL, new Ev(signers != null ? AUTOMATED_APPROVAL_EVIDENCE
                        : Act.CREDIT_DECISION_DECIDED.name(), "decision:" + best.path("id").asLong(),
                        instant(best, "decidedAt"), by, kind, signers));
            }
        }
        if (roles.contains(LifecycleRole.DOCUMENTATION) || roles.contains(LifecycleRole.LIMIT_SETUP_BOOKING)) {
            List<JsonNode> cases = decisions.cadCases(ref);
            JsonNode latest = cases.isEmpty() ? null : cases.get(cases.size() - 1);
            if (latest != null) {
                String st = latest.path("status").asText("");
                String cref = "cad:" + latest.path("id").asLong();
                long caseId = latest.path("id").asLong();
                Long caseDecision = decisionIdOf(latest);
                if (roles.contains(LifecycleRole.DOCUMENTATION)
                        && ("COMPLETED".equals(st) || "LIMIT_RELEASED".equals(st))) {
                    Ev ev = cadLine(ref, "CAD_COMPLETED", instant(latest, "createdAt"), Act.CAD_COMPLETED.name(), cref,
                            caseId, caseDecision);
                    if (ev != null) out.put(LifecycleRole.DOCUMENTATION, ev);
                }
                if (roles.contains(LifecycleRole.LIMIT_SETUP_BOOKING) && "LIMIT_RELEASED".equals(st)) {
                    Ev ev = cadLine(ref, "CAD_LIMIT_RELEASE", instant(latest, "createdAt"),
                            Act.CAD_LIMIT_RELEASED.name(), cref, caseId, caseDecision);
                    if (ev != null) out.put(LifecycleRole.LIMIT_SETUP_BOOKING, ev);
                }
            }
        }
        return out;
    }

    // =============================================================== apply

    /**
     * @param startedNanos when the evidence request began ({@link System#nanoTime}), for the deadline; null for the
     *                     reconcile, which nobody waits on with a bound
     */
    private Applied apply(String ref, ActEvidence ae, String recordedBy, JsonNode app, Long startedNanos) {
        boolean catchUp = ae.act() != Act.APPLICATION_WITHDRAWN && ae.act() != Act.AUTO_DECISION_REVERSED
                && ae.act() != Act.AUTO_DECISION_REVERSAL_FAILED
                && !(ae.act() == Act.CREDIT_DECISION_DECIDED && "REFER".equals(ae.outcome()));
        Set<LifecycleRole> roles = EnumSet.noneOf(LifecycleRole.class);
        boolean anyQueue;
        com.helix.workflow.dto.WorkflowDefinitionDto def = null;
        WorkflowInstance snap = instances.findByApplicationReference(ref).orElse(null);
        if (snap == null) {
            // 3. Missing instance: the pack is resolved first, outside any transaction. Nothing is written for
            // an act the deal's pack has no stage for (or a withdrawal of a lifecycle that never started).
            if (app == null) {
                throw ApiException.conflict("EVIDENCE_NOT_FOUND: origination holds no application " + ref
                        + ", so there is no lifecycle to record " + ae.act() + " on");
            }
            final JsonNode appRead = app;
            def = StageWhen.filter(definitions.resolve(text(app, "jurisdiction"), text(app, "segment")),
                    () -> appRead).def();   // Theme K: per-stage `when` predicates
            boolean hasRole = ae.act().role != null && def.stages().stream().anyMatch(st ->
                    LifecycleRole.resolve(st.get("lifecycleRole"), String.valueOf(st.get("key"))) == ae.act().role);
            if (!hasRole) {
                Applied none = new Applied();
                none.outcome = ae.act().role == null ? "NO_INSTANCE" : "NO_STAGE_FOR_ROLE";
                return none;
            }
            anyQueue = def.stages().stream().anyMatch(st -> st.get("queueKey") != null
                    && !String.valueOf(st.get("queueKey")).isBlank());
            // Every stage of a fresh instance is open: the roles before the act's stage are fetched.
            if (catchUp) {
                for (Map<String, Object> st : def.stages()) {
                    LifecycleRole r = LifecycleRole.resolve(st.get("lifecycleRole"), String.valueOf(st.get("key")));
                    if (r == ae.act().role) break;
                    if (r != null && FETCHABLE.contains(r)) roles.add(r);
                }
            }
        } else {
            List<WorkflowStageState> snapStages = stages.findByInstanceIdOrderByOrdinalAsc(snap.getId());
            anyQueue = snapStages.stream().anyMatch(st -> st.getQueueKey() != null && !st.getQueueKey().isBlank());
            WorkflowStageState target = ae.act().role == null ? null : byRole(snapStages, ae.act().role);
            if (target != null && catchUp) {
                for (WorkflowStageState s : snapStages) {
                    if (s.getOrdinal() >= target.getOrdinal()) break;
                    LifecycleRole r = LifecycleRole.parse(s.getLifecycleRole());
                    if (r != null && FETCHABLE.contains(r) && isOpen(s)) roles.add(r);
                }
            }
        }
        // Review b-correctness-2: a failed reversal of an automated APPROVAL re-closes APPROVAL from that approval's own
        // DECIDED evidence, re-read from decision-service here like any catch-up (see reopenUndone).
        if (ae.act() == Act.AUTO_DECISION_REVERSAL_FAILED && approvalReversed(ae)) roles.add(LifecycleRole.APPROVAL);
        // 4. Catch-up evidence and the assignment masters, still outside any transaction (a 502 writes nothing).
        Map<LifecycleRole, Ev> fetched = fetchCatchUp(ref, roles, app);
        Map<String, List<com.helix.workflow.client.WorkflowMasterClient.MasterRecordDto>> masters =
                engine.masterSnapshot(anyQueue);
        // Every read is done: past the request's deadline the act is refused with NOTHING written, so the poster
        // (whose own read is bounded above the deadline) never reports FAILED an act the engine then applies.
        requireWithinDeadline(ref, ae, startedNanos);
        // 5. Apply in ONE short transaction (materialising a missing instance first) that re-reads the instance.
        final com.helix.workflow.dto.WorkflowDefinitionDto pack = def;
        final String jur = text(app, "jurisdiction");
        final String seg = text(app, "segment");
        return engine.pinnedMasters(masters, () -> tx.execute(status -> {
            // Re-checked once the one SQLite connection is held: time spent WAITING for it (another write holding
            // it) counts against the deadline too. A throw here rolls the transaction back before anything is written.
            requireWithinDeadline(ref, ae, startedNanos);
            if (pack != null) engine.materialiseWith(ref, jur, seg, RECONCILER, pack);
            return applyInTx(ref, ae, recordedBy, fetched);
        }));
    }

    /** 502 EVIDENCE_DEADLINE when the request has spent its deadline; called before the write transaction and again as its
     *  first statement (after the connection is acquired) — nothing is written either way. */
    private void requireWithinDeadline(String ref, ActEvidence ae, Long startedNanos) {
        if (startedNanos == null || deadlineMs <= 0) return;
        long spentMs = (System.nanoTime() - startedNanos) / 1_000_000L;
        if (spentMs <= deadlineMs) return;
        log.warn("evidence {} {} on {} refused: {} ms of upstream reads, past the {} ms deadline — nothing written",
                ae.act(), ae.evidenceRef(), ref, spentMs, deadlineMs);
        throw new ApiException(HttpStatus.BAD_GATEWAY, "EVIDENCE_DEADLINE: recording " + ae.act() + " "
                + ae.evidenceRef() + " on " + ref + " took " + spentMs + " ms of upstream reads, past the engine's "
                + deadlineMs + " ms evidence deadline (helix.workflow.evidence.deadline-ms), so nothing was written."
                + " The act stays recorded by its owner; a re-delivery or the evidence reconcile applies it");
    }

    private Applied applyInTx(String ref, ActEvidence ae, String recordedBy, Map<LifecycleRole, Ev> fetched) {
        Applied out = new Applied();
        WorkflowInstance wf = instances.findByApplicationReference(ref).orElseThrow();
        List<WorkflowStageState> all = stages.findByInstanceIdOrderByOrdinalAsc(wf.getId());
        Act act = ae.act();
        Ev ev = ae.ev();
        if (act == Act.AUTO_DECISION_REVERSED) {
            return reopened(wf, all, ae, recordedBy, out);
        }
        if (act == Act.AUTO_DECISION_REVERSAL_FAILED) {
            return reopenUndone(wf, all, ae, recordedBy, out, fetched);
        }
        if (!"ACTIVE".equals(wf.getStatus())) {
            boolean redelivery = (act == Act.APPLICATION_WITHDRAWN && "WITHDRAWN".equals(wf.getStatus()))
                    || (act == Act.CREDIT_DECISION_DECIDED && "DECLINE".equals(ae.outcome())
                        && "DECLINED".equals(wf.getStatus()));
            if (redelivery) {
                return finish(out, wf, "ALREADY_EVIDENCED", null);
            }
            throw ApiException.conflict("INSTANCE_TERMINAL: the workflow of " + ref + " is " + wf.getStatus()
                    + "; " + act + " cannot move a lifecycle that has ended");
        }
        if (act == Act.APPLICATION_WITHDRAWN) {
            return withdrawn(wf, ae, recordedBy, out);
        }
        WorkflowStageState target = byRole(all, act.role);
        if (target == null) {
            return finish(out, wf, "NO_STAGE_FOR_ROLE", null);
        }
        out.stageKey = target.getStageKey();
        // A human hold is never overridden: a BLOCKED target refuses the act (nothing is written).
        if ("BLOCKED".equals(target.getStatus())) {
            throw blocked(ref, target, act);
        }
        // Staleness of the act itself against its stage's current arming, and (a CAD act) of its case's cycle:
        // the case's decision against APPROVAL's decision of record (a legacy case: its createdAt against the
        // re-arm). Computed once, before anything moves; the catch-up below closes APPROVAL only as predicted.
        String approvalRecord = approvalOfRecord(all, fetched);
        String cycleWhy = cycleStaleReason(all, ev, approvalRecord);
        if (stale(target, ev.occurredAt()) || cycleWhy != null) {
            boolean own = stale(target, ev.occurredAt());
            stampStale(wf, target, ev, recordedBy, out, act + " " + ae.evidenceRef()
                    + (own ? " predates the re-arming of " + target.getStageKey() : " " + cycleWhy), approvalRecord);
            return finish(out, wf, "STALE_EVIDENCE", target.getStageKey());
        }
        if (act == Act.CREDIT_DECISION_DECIDED && "REFER".equals(ae.outcome())) {
            return refer(wf, all, target, ae, recordedBy, out);
        }
        if (act == Act.CREDIT_DECISION_ROUTED && isClosed(target)) {
            boolean sameDecision = ae.evidenceRef().equals(target.getEvidenceRef());
            boolean older = target.getCompletedAt() != null && ev.occurredAt() != null
                    && !ev.occurredAt().isAfter(target.getCompletedAt());
            if (sameDecision || older) {
                return finish(out, wf, "ALREADY_EVIDENCED", target.getStageKey());
            }
            // A re-route of a decided deal: send the lifecycle back to APPROVAL as SYSTEM and re-enter it.
            rearm(wf, all, target, ev.occurredAt(), recordedBy, ev.attributedTo(),
                    "Re-routed by " + ae.evidenceRef() + ": APPROVAL re-armed", out);
            target.setStatus("PENDING");
        }
        // BLOCKED stops catch-up in both modes: a human hold is never overridden.
        for (WorkflowStageState s : all) {
            if (s.getOrdinal() >= target.getOrdinal()) break;
            if ("BLOCKED".equals(s.getStatus())) {
                throw blocked(ref, s, act);
            }
        }
        // Catch-up (§5.4): close the closable set in ordinal order; everything else is a gap.
        List<WorkflowStageState> gaps = new ArrayList<>();
        List<String> gapReasons = new ArrayList<>();
        for (WorkflowStageState s : all) {
            if (s.getOrdinal() >= target.getOrdinal()) break;
            if (!isOpen(s)) continue;
            LifecycleRole role = LifecycleRole.parse(s.getLifecycleRole());
            Ev se = role == null ? null : fetched.get(role);
            String why;
            if (role == null || !role.evidenceClosable()) why = "NOT_EVIDENCE_DRIVEN";
            else if (se == null) why = "NO_RECORDED_ACT";
            else if (stale(s, se.occurredAt()) || cycleStaleReason(all, se, approvalRecord) != null) {
                why = "STALE_EVIDENCE";
                String cycle = cycleStaleReason(all, se, approvalRecord);
                stampStale(wf, s, se, recordedBy, out, se.evidenceKind() + " " + se.evidenceRef()
                        + (stale(s, se.occurredAt()) || cycle == null
                        ? " predates the current arming of " + s.getStageKey() : " " + cycle), approvalRecord);
            } else if (engine.approvalGateOpen(s)) why = "GATE_OPEN";
            else if (!closable(s, se)) why = "EVIDENCE_NOT_ATTRIBUTABLE";
            else why = null;
            if (why == null) {
                // The stage row closes on behalf of the stage's OWN attributed human; the act's human only when
                // the stage's evidence names nobody (CAPITAL_PROJECTION is the engine's own computation).
                closeEvidenced(wf, s, se, recordedBy, out,
                        se.attributedTo() != null ? se.attributedTo() : ev.attributedTo());
            } else {
                Map<String, Object> g = new LinkedHashMap<>();
                g.put("stageKey", s.getStageKey());
                g.put("reason", why);
                if (se != null) g.put("evidenceRef", se.evidenceRef());
                out.gaps.add(g);
                gaps.add(s);
                gapReasons.add(why);
            }
        }
        // Gaps follow the catch-up mode. NOT_RECORDED retires them only behind a re-fetched HUMAN act, and only
        // a gap for which NO record exists: a refused (not attributable), stale or gate-held record leaves the
        // stage OPEN and the catch-up stops there (the cursor waits at it, GAP_BEHIND_ACT). An APPROVAL-role
        // stage is never retired: it closes only through DECIDED evidence or the gate's votes.
        if (mode == CatchUpMode.NOT_RECORDED && "HUMAN".equals(ev.attributedToKind())) {
            for (int i = 0; i < gaps.size(); i++) {
                WorkflowStageState g = gaps.get(i);
                String why = gapReasons.get(i);
                boolean noRecord = "NO_RECORDED_ACT".equals(why) || "NOT_EVIDENCE_DRIVEN".equals(why);
                if (!noRecord || LifecycleRole.APPROVAL.name().equals(g.getLifecycleRole())
                        || engine.approvalGateOpen(g)) {
                    break;
                }
                retireNotRecorded(wf, g, ae, recordedBy, out, why);
            }
            out.gaps.removeIf(m -> out.notRecorded.contains(String.valueOf(m.get("stageKey"))));
        }
        // The act's own stage.
        boolean closingAct = act != Act.CREDIT_DECISION_ROUTED;
        String targetHeld = null;
        if (closingAct) {
            if (isClosed(target)) {
                // Already closed: by the committee gate's HUMAN votes, or by this very evidence before. Untouched.
            } else if (!act.role.evidenceClosable() || engine.approvalGateOpen(target)) {
                targetHeld = "GATE_OPEN";
            } else if (!closable(target, ev)) {
                targetHeld = "EVIDENCE_NOT_ATTRIBUTABLE";
            } else {
                closeEvidenced(wf, target, ev, recordedBy, out, ev.attributedTo());
            }
            if (targetHeld != null) {
                Map<String, Object> g = new LinkedHashMap<>();
                g.put("stageKey", target.getStageKey());
                g.put("reason", targetHeld);
                out.gaps.add(g);
                stampHeld(wf, target, ev, recordedBy, targetHeld);
            }
            if ("DECLINE".equals(ae.outcome())) {
                return declined(wf, ae, recordedBy, out);
            }
        }
        // Cursor: only the resulting cursor stage is entered (fireStageEntryHook runs once).
        placeCursor(wf, all, target, closingAct, ev, recordedBy, out);
        if (out.changes == 0) {
            if (targetHeld != null) {
                // The act's own stage was NOT closed (its record is not attributable, or a gate holds it): a
                // distinct outcome, never the idempotent "already evidenced" (its engine line is stamped once).
                return finish(out, wf, targetHeld, target.getStageKey());
            }
            // The same act and ref again: nothing moved, so nothing is written and nothing is stamped.
            return finish(out, wf, "ALREADY_EVIDENCED", target.getStageKey());
        }
        wf.setLastEvidenceAct(act.name());
        wf.setLastEvidenceAt(Instant.now());
        engine.rollupSlaBreach(wf);
        instances.save(wf);
        out.effect = closingAct && isClosed(target) ? "CLOSED" : "ENTERED";
        return finish(out, wf, "EVIDENCED", target.getStageKey());
    }

    private void placeCursor(WorkflowInstance wf, List<WorkflowStageState> all, WorkflowStageState target,
                             boolean closingAct, Ev ev, String recordedBy, Applied out) {
        Instant at = ev.occurredAt() == null ? Instant.now() : ev.occurredAt();
        WorkflowStageState firstOpen = null;
        for (WorkflowStageState s : all) {
            if (s.getOrdinal() > target.getOrdinal()) break;
            if (closingAct && s.getOrdinal() == target.getOrdinal()) break;
            if (s.getOrdinal() == target.getOrdinal()) break;
            if (isOpen(s) || "BLOCKED".equals(s.getStatus())) { firstOpen = s; break; }
        }
        WorkflowStageState current = null;
        for (WorkflowStageState s : all) {
            if (s.getStageKey().equals(wf.getCurrentStageKey())) current = s;
        }
        if (firstOpen != null) {
            // The cursor waits at the FIRST GAP. Never rewind a cursor already IN_PROGRESS further on (a
            // convened committee moved it forward without closing the stages it passed).
            if (current != null && "IN_PROGRESS".equals(current.getStatus())
                    && current.getOrdinal() > firstOpen.getOrdinal()) {
                return;
            }
            if (!WorkflowEngine.SLA_GAP.equals(firstOpen.getSlaBasis()) || !"IN_PROGRESS".equals(firstOpen.getStatus())) {
                boolean wasPending = "PENDING".equals(firstOpen.getStatus());
                firstOpen.setStatus("IN_PROGRESS");
                if (firstOpen.getEnteredAt() == null) firstOpen.setEnteredAt(at);
                firstOpen.setSlaDueAt(null);
                firstOpen.setSlaBasis(WorkflowEngine.SLA_GAP);
                stages.save(firstOpen);
                wf.setCurrentStageKey(firstOpen.getStageKey());
                out.changes++;
                if (wasPending) engine.fireStageEntryHook(wf.getApplicationReference(), firstOpen, recordedBy);
            }
            return;
        }
        WorkflowStageState enter;
        if (!closingAct) {
            enter = target;   // ROUTED: the act's stage itself is the cursor.
        } else if (!isClosed(target)) {
            enter = target;   // the act's stage is still open (gate or not attributable): it is the cursor.
        } else {
            enter = null;
            for (WorkflowStageState s : all) {
                if (s.getOrdinal() <= target.getOrdinal()) continue;
                if (isOpen(s)) { enter = s; break; }
            }
            if (enter == null) return;
        }
        if ("IN_PROGRESS".equals(enter.getStatus())) {
            if (!enter.getStageKey().equals(wf.getCurrentStageKey())
                    && (current == null || current.getOrdinal() < enter.getOrdinal() || !isOpen(current))) {
                wf.setCurrentStageKey(enter.getStageKey());
                out.changes++;
            }
            return;
        }
        if (!"PENDING".equals(enter.getStatus())) return;
        enter.setStatus("IN_PROGRESS");
        enter.setEnteredAt(at);
        WorkflowEngine.armSla(enter, at);
        stages.save(enter);
        wf.setCurrentStageKey(enter.getStageKey());
        engine.coEnterParallelSiblings(all, enter, at);
        engine.fireStageEntryHook(wf.getApplicationReference(), enter, recordedBy);
        out.changes++;
        WorkflowTransition t = new WorkflowTransition();
        t.setInstanceId(wf.getId());
        t.setFromStageKey(target.getStageKey());
        t.setToStageKey(enter.getStageKey());
        t.setKind("EVIDENCED");
        t.setActor(recordedBy);
        t.setActorType("SYSTEM");
        t.setNote("Entered " + enter.getStageKey() + " on " + ev.evidenceKind() + " " + ev.evidenceRef()
                + (ev.attributedTo() == null ? "" : " (attributed to " + ev.attributedTo() + ")"));
        transitions.save(t);
    }

    private void closeEvidenced(WorkflowInstance wf, WorkflowStageState s, Ev ev, String recordedBy, Applied out,
                                String actHuman) {
        Instant at = ev.occurredAt() == null ? Instant.now() : ev.occurredAt();
        // A stage reached and done by the owner's act at `at` was entered no later than that: never record a
        // completion BEFORE the entry (the tracker may have materialised the stage after the act happened).
        if (s.getEnteredAt() != null && s.getEnteredAt().isAfter(at)) s.setEnteredAt(at);
        s.setStatus("COMPLETE");
        s.setCompletedAt(at);
        s.setCompletedBy(recordedBy);
        s.setCompletedByType("SYSTEM");
        s.setCompletionBasis(WorkflowEngine.BASIS_EVIDENCED);
        s.setAttributedTo(ev.attributedTo());
        s.setAttributedToKind(ev.attributedToKind());
        s.setEvidenceKind(ev.evidenceKind());
        s.setEvidenceRef(ev.evidenceRef());
        s.setEvidencedAt(Instant.now());
        s.setNote("Evidenced: " + ev.evidenceKind() + " " + ev.evidenceRef()
                + (ev.attributedTo() == null ? "" : ", attributed to " + ev.attributedTo()));
        // Judged at the act's occurredAt, never at "now".
        if (s.getSlaDueAt() != null && at.isAfter(s.getSlaDueAt())) s.setSlaBreached(true);
        stages.save(s);
        out.rowsClosed += workItems.closeEngineStageRows(wf.getApplicationReference(), s.getStageKey(), "COMPLETED",
                actHuman != null ? actHuman : ev.attributedTo() != null ? ev.attributedTo() : recordedBy,
                ev.evidenceKind(), WorkflowEngine.BASIS_EVIDENCED).size();
        out.evidenced.add(s.getStageKey());
        out.changes++;
        WorkflowTransition t = new WorkflowTransition();
        t.setInstanceId(wf.getId());
        t.setFromStageKey(s.getStageKey());
        t.setToStageKey(s.getStageKey());
        t.setKind("EVIDENCED");
        t.setActor(recordedBy);
        t.setActorType("SYSTEM");
        t.setNote(trim(s.getNote()));
        transitions.save(t);
        audit.engine("WORKFLOW_STAGE_EVIDENCED", "WorkflowInstance", wf.getApplicationReference(),
                "Stage " + s.getStageKey() + " evidenced by " + ev.evidenceKind() + " " + ev.evidenceRef()
                        + (ev.attributedTo() == null ? "" : ", attributed to " + ev.attributedTo()),
                evidenceDetail(s.getStageKey(), ev, recordedBy));
    }

    private void retireNotRecorded(WorkflowInstance wf, WorkflowStageState s, ActEvidence ae, String recordedBy,
                                   Applied out, String gapReason) {
        Ev ev = ae.ev();
        Instant at = ev.occurredAt() == null ? Instant.now() : ev.occurredAt();
        if (s.getEnteredAt() != null && s.getEnteredAt().isAfter(at)) s.setEnteredAt(at);
        s.setStatus("SKIPPED");
        s.setCompletedAt(at);
        s.setCompletedBy(recordedBy);
        s.setCompletedByType("SYSTEM");
        s.setCompletionBasis(WorkflowEngine.BASIS_NOT_RECORDED);
        s.setAttributedTo(null);
        s.setAttributedToKind(null);
        s.setEvidenceKind(ae.act().name());
        s.setEvidenceRef(ae.evidenceRef());
        s.setEvidencedAt(Instant.now());
        s.setNote("Passed without a recorded act (NOT_RECORDED, " + gapReason + "), behind " + ae.act() + " "
                + ae.evidenceRef() + " by " + ev.attributedTo() + ". "
                + ("NOT_EVIDENCE_DRIVEN".equals(gapReason)
                    ? "This stage is not evidence-driven and no completion was recorded for it"
                    : "Its owner holds no record of this stage's act, so no completion was recorded")
                + "; this claims no check happened or was waived");
        if (s.getSlaDueAt() != null && at.isAfter(s.getSlaDueAt())) s.setSlaBreached(true);
        stages.save(s);
        out.rowsClosed += workItems.closeEngineStageRows(wf.getApplicationReference(), s.getStageKey(), "WITHDRAWN",
                ev.attributedTo(), ae.act().name(), WorkflowEngine.BASIS_NOT_RECORDED).size();
        out.notRecorded.add(s.getStageKey());
        out.changes++;
        WorkflowTransition t = new WorkflowTransition();
        t.setInstanceId(wf.getId());
        t.setFromStageKey(s.getStageKey());
        t.setToStageKey(s.getStageKey());
        t.setKind("NOT_RECORDED");
        t.setActor(recordedBy);
        t.setActorType("SYSTEM");
        t.setNote(trim(s.getNote()));
        transitions.save(t);
        Map<String, Object> d = evidenceDetail(s.getStageKey(), ev, recordedBy);
        d.put("onBehalfOf", ev.attributedTo());
        d.put("catchUpMode", mode.name());
        d.put("gapReason", gapReason);
        audit.engine("WORKFLOW_STAGE_NOT_RECORDED", "WorkflowInstance", wf.getApplicationReference(),
                "Stage " + s.getStageKey() + " passed without a recorded act behind " + ae.act() + " "
                        + ae.evidenceRef(), d);
    }

    /** REFER: send back as SYSTEM to the rework stage; APPROVAL is re-armed. Idempotent with the gate's own. */
    private Applied refer(WorkflowInstance wf, List<WorkflowStageState> all, WorkflowStageState approval,
                          ActEvidence ae, String recordedBy, Applied out) {
        Ev ev = ae.ev();
        if (approval.getRearmedAt() != null && ev.occurredAt() != null
                && !ev.occurredAt().isAfter(approval.getRearmedAt())) {
            return finish(out, wf, "ALREADY_EVIDENCED", approval.getStageKey());
        }
        WorkflowStageState rework = byRole(all, LifecycleRole.CREDIT_PROPOSAL);
        if (rework == null || rework.getOrdinal() >= approval.getOrdinal()) {
            rework = null;
            for (WorkflowStageState s : all) {
                if (s.getOrdinal() == approval.getOrdinal() - 1) rework = s;
            }
        }
        if (rework == null) {
            return finish(out, wf, "NO_STAGE_FOR_ROLE", approval.getStageKey());
        }
        WorkflowStageState cursor = null;
        for (WorkflowStageState s : all) {
            if (s.getStageKey().equals(wf.getCurrentStageKey())) cursor = s;
        }
        if (cursor != null && cursor.getOrdinal() <= rework.getOrdinal() && "PENDING".equals(approval.getStatus())) {
            return finish(out, wf, "ALREADY_EVIDENCED", approval.getStageKey());   // the gate's sendBackToGate did it
        }
        rearm(wf, all, rework, ev.occurredAt(), recordedBy, ev.attributedTo(),
                "Referred by " + ae.evidenceRef() + (ev.attributedTo() == null ? "" : " (" + ev.attributedTo() + ")")
                        + ": back to " + rework.getStageKey() + " for rework", out);
        Instant at = ev.occurredAt() == null ? Instant.now() : ev.occurredAt();
        rework.setStatus("IN_PROGRESS");
        rework.setEnteredAt(at);
        WorkflowEngine.armSla(rework, at);
        stages.save(rework);
        wf.setCurrentStageKey(rework.getStageKey());
        engine.fireStageEntryHook(wf.getApplicationReference(), rework, recordedBy);
        wf.setLastEvidenceAct(ae.act().name());
        wf.setLastEvidenceAt(Instant.now());
        instances.save(wf);
        out.effect = "SENT_BACK";
        return finish(out, wf, "EVIDENCED", rework.getStageKey());
    }

    /**
     * Re-arm {@code from} and every stage after it (the engine's re-do vocabulary, as SYSTEM): each returns to
     * PENDING with its evidence cleared and {@code rearmed_at} stamped at the act's time, and its open stage rows
     * are withdrawn. The caller enters whichever stage becomes the cursor.
     */
    private void rearm(WorkflowInstance wf, List<WorkflowStageState> all, WorkflowStageState from, Instant at,
                       String recordedBy, String onBehalfOf, String note, Applied out) {
        Instant when = at == null ? Instant.now() : at;
        String fromKey = wf.getCurrentStageKey();
        // A human hold is never overridden: a BLOCKED stage this re-arm would reset refuses the act (before
        // anything is written; the caller's transaction rolls back).
        for (WorkflowStageState s : all) {
            if (s.getOrdinal() >= from.getOrdinal() && "BLOCKED".equals(s.getStatus())) {
                throw blocked(wf.getApplicationReference(), s, null);
            }
        }
        for (WorkflowStageState s : all) {
            if (s.getOrdinal() < from.getOrdinal()) continue;
            if ("PENDING".equals(s.getStatus()) && s.getRearmedAt() != null && !when.isAfter(s.getRearmedAt())) continue;
            s.setStatus("PENDING");
            s.setEnteredAt(null);
            s.setCompletedAt(null);
            s.setCompletedBy(null);
            s.setCompletedByType(null);
            s.setSlaDueAt(null);
            s.setSlaBasis(null);
            s.setSlaBreached(false);
            WorkflowEngine.clearEvidence(s, when);
            stages.save(s);
            // A re-armed stage's open entry row is withdrawn; re-entering it mints a fresh one.
            out.rowsClosed += workItems.closeEngineStageRows(wf.getApplicationReference(), s.getStageKey(),
                    "WITHDRAWN", onBehalfOf == null ? recordedBy : onBehalfOf, "WORKFLOW_REARMED", "REARMED").size();
        }
        out.changes++;
        WorkflowTransition t = new WorkflowTransition();
        t.setInstanceId(wf.getId());
        t.setFromStageKey(fromKey);
        t.setToStageKey(from.getStageKey());
        t.setKind("SENT_BACK");
        t.setActor(recordedBy);
        t.setActorType("SYSTEM");
        t.setNote(trim(note));
        transitions.save(t);
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("from", fromKey == null ? "" : fromKey);
        d.put("toStageKey", from.getStageKey());
        d.put("attributedTo", onBehalfOf == null ? "" : onBehalfOf);
        d.put("recordedBy", recordedBy);
        audit.engine("WORKFLOW_SENT_BACK", "WorkflowInstance", wf.getApplicationReference(), note, d);
    }

    private Applied declined(WorkflowInstance wf, ActEvidence ae, String recordedBy, Applied out) {
        Ev ev = ae.ev();
        wf.setStatus("DECLINED");
        wf.setCompletedAt(ev.occurredAt() == null ? Instant.now() : ev.occurredAt());
        wf.setLastEvidenceAct(ae.act().name());
        wf.setLastEvidenceAt(Instant.now());
        engine.rollupSlaBreach(wf);
        instances.save(wf);
        out.rowsClosed += workItems.closeEngineStageRows(wf.getApplicationReference(), null, "WITHDRAWN",
                ev.attributedTo() == null ? recordedBy : ev.attributedTo(), "CREDIT_DECISION_DECLINED", null).size();
        out.changes++;
        WorkflowTransition t = new WorkflowTransition();
        t.setInstanceId(wf.getId());
        t.setFromStageKey(wf.getCurrentStageKey());
        t.setToStageKey(null);
        t.setKind("DECLINED");
        t.setActor(recordedBy);
        t.setActorType("SYSTEM");
        t.setNote("Declined by " + ae.evidenceRef() + (ev.attributedTo() == null ? "" : " (" + ev.attributedTo() + ")"));
        transitions.save(t);
        audit.engine("WORKFLOW_DECLINED", "WorkflowInstance", wf.getApplicationReference(),
                "Lifecycle DECLINED by " + ae.evidenceRef(), evidenceDetail(wf.getCurrentStageKey(), ev, recordedBy));
        out.effect = "DECLINED";
        return finish(out, wf, "EVIDENCED", wf.getCurrentStageKey());
    }

    /**
     * BDB H.4: reopens a lifecycle an AUTOMATED decline ended, on a person's override / appeal of that decline. The
     * instance goes back to ACTIVE with APPROVAL RE-ARMED at the reversal's time, so a late or repeated delivery of the
     * automated decline's own DECIDED evidence is stale from here on, and the human route that follows enters APPROVAL
     * through its own ROUTED evidence. When the decline had not reached the engine yet (instance still ACTIVE), APPROVAL
     * is re-armed all the same, for the same reason. Idempotent: a re-delivery is ALREADY_EVIDENCED. A reversal whose
     * route failed never reopens (REVERSAL_ROUTE_FAILED). Refused (409) when the instance ended in any other way, or was
     * declined by another decision.
     */
    private Applied reopened(WorkflowInstance wf, List<WorkflowStageState> all, ActEvidence ae, String recordedBy,
                             Applied out) {
        String declinedBy = ae.outcome();   // "decision:<id>" of the automated decline the reversal names
        if (reopenedBy(wf, ae.evidenceRef())) {
            return finish(out, wf, "ALREADY_EVIDENCED", wf.getCurrentStageKey());
        }
        if ("ROUTE_FAILED".equals(ae.decisionMode())) {
            return finish(out, wf, "REVERSAL_ROUTE_FAILED", wf.getCurrentStageKey());
        }
        boolean wasDeclined = "DECLINED".equals(wf.getStatus());
        if (!wasDeclined && !"ACTIVE".equals(wf.getStatus())) {
            throw ApiException.conflict("INSTANCE_TERMINAL: the workflow of " + wf.getApplicationReference() + " is "
                    + wf.getStatus() + "; only a lifecycle an automated decline ended is reopened by " + ae.evidenceRef());
        }
        if (wasDeclined) {
            WorkflowTransition declined = null;
            for (WorkflowTransition t : transitions.findByInstanceIdOrderByIdAsc(wf.getId())) {
                if ("DECLINED".equals(t.getKind())) declined = t;
            }
            if (declined == null || declined.getNote() == null || declinedBy == null
                    || !declined.getNote().contains(declinedBy + " ") && !declined.getNote().endsWith(declinedBy)) {
                throw ApiException.conflict("REOPEN_NOT_APPLICABLE: the workflow of " + wf.getApplicationReference()
                        + " was not ended by " + declinedBy + " (" + (declined == null ? "no DECLINED transition"
                        : declined.getNote()) + "), so " + ae.evidenceRef() + " does not reopen it");
            }
        }
        Ev ev = ae.ev();
        WorkflowStageState approval = byRole(all, LifecycleRole.APPROVAL);
        if (approval != null) {
            if ("BLOCKED".equals(approval.getStatus())) throw blocked(wf.getApplicationReference(), approval, ae.act());
            rearm(wf, all, approval, ev.occurredAt(), recordedBy, ev.attributedTo(),
                    "Reversal " + ae.evidenceRef() + " of " + declinedBy + ": APPROVAL re-armed", out);
            wf.setCurrentStageKey(approval.getStageKey());
        }
        wf.setStatus("ACTIVE");
        wf.setCompletedAt(null);
        wf.setLastEvidenceAct(ae.act().name());
        wf.setLastEvidenceAt(Instant.now());
        instances.save(wf);
        out.changes++;
        WorkflowTransition t = new WorkflowTransition();
        t.setInstanceId(wf.getId());
        t.setFromStageKey(null);
        t.setToStageKey(wf.getCurrentStageKey());
        t.setKind("REOPENED");
        t.setActor(recordedBy);
        t.setActorType("SYSTEM");
        boolean approvalReversed = "APPROVE".equals(ev.maker()) || "CONDITIONAL_APPROVE".equals(ev.maker());
        t.setNote("Reopened by " + ae.evidenceRef() + " (" + (ev.attributedTo() == null ? "not stated" : ev.attributedTo())
                + "), reversing " + declinedBy + (approvalReversed ? " (an automated approval: APPROVAL and every later"
                + " stage re-armed)" : wasDeclined ? "" : " (the decline had not reached the engine yet)"));
        transitions.save(t);
        Map<String, Object> d = evidenceDetail(wf.getCurrentStageKey(), ev, recordedBy);
        d.put("reverses", declinedBy);
        d.put("wasDeclined", wasDeclined);
        d.put("reversedOutcome", ev.maker() == null ? "DECLINE" : ev.maker());
        audit.engine("WORKFLOW_REOPENED", "WorkflowInstance", wf.getApplicationReference(),
                "Lifecycle reopened by " + ae.evidenceRef() + ", reversing the automated "
                        + (approvalReversed ? "approval " : "decline ") + declinedBy, d);
        out.effect = "REOPENED";
        return finish(out, wf, "EVIDENCED", wf.getCurrentStageKey());
    }

    private boolean reopenedBy(WorkflowInstance wf, String evidenceRef) {
        return transitions.findByInstanceIdOrderByIdAsc(wf.getId()).stream()
                .anyMatch(t -> "REOPENED".equals(t.getKind()) && t.getNote() != null
                        && t.getNote().contains(evidenceRef + " "));
    }

    /** BDB week 3: the reversal's evidence names an automated APPROVAL (its {@code maker} is the reversed outcome). */
    private static boolean approvalReversed(ActEvidence ae) {
        String m = ae.ev() == null ? null : ae.ev().maker();
        return "APPROVE".equals(m) || "CONDITIONAL_APPROVE".equals(m);
    }

    /**
     * BDB H.4: the reversal reopened the lifecycle but its human route was then refused, so the automated decline is
     * still the decision of record: the instance returns to DECLINED (APPROVAL stays re-armed). Applied only while
     * nothing has entered APPROVAL since (a later reversal's route did) — otherwise NOT_APPLICABLE, nothing written.
     * A failed reversal of an automated APPROVAL is {@link #approvalReopenUndone}.
     */
    private Applied reopenUndone(WorkflowInstance wf, List<WorkflowStageState> all, ActEvidence ae, String recordedBy,
                                 Applied out, Map<LifecycleRole, Ev> fetched) {
        String declinedBy = ae.outcome();
        if (approvalReversed(ae)) {
            return approvalReopenUndone(wf, all, ae, recordedBy, out, fetched);
        }
        if ("DECLINED".equals(wf.getStatus())) return finish(out, wf, "ALREADY_EVIDENCED", null);
        if (!"ACTIVE".equals(wf.getStatus()) || !reopenedBy(wf, ae.evidenceRef())) {
            return finish(out, wf, "NOT_APPLICABLE", wf.getCurrentStageKey());
        }
        WorkflowStageState approval = byRole(all, LifecycleRole.APPROVAL);
        if (approval != null && !"PENDING".equals(approval.getStatus())) {
            return finish(out, wf, "NOT_APPLICABLE", approval.getStageKey());
        }
        Ev ev = ae.ev();
        wf.setStatus("DECLINED");
        wf.setCompletedAt(Instant.now());
        wf.setLastEvidenceAct(ae.act().name());
        wf.setLastEvidenceAt(Instant.now());
        instances.save(wf);
        out.rowsClosed += workItems.closeEngineStageRows(wf.getApplicationReference(), null, "WITHDRAWN", recordedBy,
                "CREDIT_DECISION_DECLINED", null).size();
        out.changes++;
        WorkflowTransition t = new WorkflowTransition();
        t.setInstanceId(wf.getId());
        t.setFromStageKey(wf.getCurrentStageKey());
        t.setToStageKey(null);
        t.setKind("DECLINED");
        t.setActor(recordedBy);
        t.setActorType("SYSTEM");
        // Names the decline first, so a later reversal of the same decision reopens it again.
        t.setNote("Declined by " + declinedBy + " (the route of " + ae.evidenceRef() + " was refused; the automated"
                + " decline stands)");
        transitions.save(t);
        Map<String, Object> d = evidenceDetail(wf.getCurrentStageKey(), ev, recordedBy);
        d.put("decline", declinedBy);
        audit.engine("WORKFLOW_REOPEN_UNDONE", "WorkflowInstance", wf.getApplicationReference(),
                "Lifecycle DECLINED again: the route of " + ae.evidenceRef() + " was refused, " + declinedBy
                        + " stands", d);
        out.effect = "DECLINED";
        return finish(out, wf, "EVIDENCED", null);
    }

    /**
     * BDB week 3 (review b-correctness-2): a failed reversal of an automated APPROVAL never declines the lifecycle — the
     * approval stands. Its {@code AUTO_DECISION_REVERSED} evidence re-armed APPROVAL and every later stage, so that
     * approval's own DECIDED evidence now predates the re-arm and nothing would ever close APPROVAL again: the CAD
     * case opened on the approval would meet a lifecycle stuck before DOCUMENTATION for good. This puts it back,
     * append-only: APPROVAL is closed (EVIDENCED, the policy admission) from the approval's DECIDED evidence re-read
     * from decision-service, and the cursor enters the next open stage. Its re-arm time is kept, so a late delivery of
     * anything older stays stale. Applied only while the lifecycle is still as THIS reversal left it — ACTIVE, reopened
     * by it, APPROVAL PENDING and re-armed no later than it, no gate open — and the approval re-read is still the one the
     * reversal named and closable; otherwise NOT_APPLICABLE, nothing written (a later route entered APPROVAL, or a later
     * reversal re-armed it). A re-delivery once APPROVAL is closed on that approval is ALREADY_EVIDENCED.
     */
    private Applied approvalReopenUndone(WorkflowInstance wf, List<WorkflowStageState> all, ActEvidence ae,
                                         String recordedBy, Applied out, Map<LifecycleRole, Ev> fetched) {
        String approvedBy = ae.outcome();   // "decision:<id>" of the automated approval the reversal named
        WorkflowStageState approval = byRole(all, LifecycleRole.APPROVAL);
        if (approval == null) return finish(out, wf, "NOT_APPLICABLE", wf.getCurrentStageKey());
        if (isClosed(approval)) {
            return finish(out, wf, approvedBy != null && approvedBy.equals(approval.getEvidenceRef())
                    ? "ALREADY_EVIDENCED" : "NOT_APPLICABLE", approval.getStageKey());
        }
        Ev reversal = ae.ev();
        Ev se = fetched == null ? null : fetched.get(LifecycleRole.APPROVAL);
        boolean asLeft = "ACTIVE".equals(wf.getStatus()) && reopenedBy(wf, ae.evidenceRef())
                && "PENDING".equals(approval.getStatus())
                && (approval.getRearmedAt() == null || reversal.occurredAt() == null
                    || !approval.getRearmedAt().isAfter(reversal.occurredAt()));
        if (!asLeft || se == null || approvedBy == null || !approvedBy.equals(se.evidenceRef())
                || engine.approvalGateOpen(approval) || !closable(approval, se)) {
            return finish(out, wf, "NOT_APPLICABLE", approval.getStageKey());
        }
        closeEvidenced(wf, approval, se, recordedBy, out, se.attributedTo());
        // The next stage is entered NOW (its SLA runs from the engine's re-entry, not from the approval's decidedAt).
        Ev entry = new Ev(se.evidenceKind(), se.evidenceRef(), Instant.now(), se.attributedTo(), se.attributedToKind(),
                se.maker());
        placeCursor(wf, all, approval, true, entry, recordedBy, out);
        wf.setLastEvidenceAct(ae.act().name());
        wf.setLastEvidenceAt(Instant.now());
        instances.save(wf);
        out.changes++;
        Map<String, Object> d = evidenceDetail(approval.getStageKey(), se, recordedBy);
        d.put("approval", approvedBy);
        d.put("reversal", ae.evidenceRef());
        d.put("rearmedAt", approval.getRearmedAt() == null ? "" : approval.getRearmedAt().toString());
        audit.engine("WORKFLOW_REOPEN_UNDONE", "WorkflowInstance", wf.getApplicationReference(),
                "APPROVAL closed again on " + approvedBy + ": the route of " + ae.evidenceRef()
                        + " was refused, so the automated approval stands", d);
        out.effect = "APPROVAL_RESTORED";
        return finish(out, wf, "EVIDENCED", approval.getStageKey());
    }

    private Applied withdrawn(WorkflowInstance wf, ActEvidence ae, String recordedBy, Applied out) {
        Ev ev = ae.ev();
        wf.setStatus("WITHDRAWN");
        wf.setCompletedAt(ev.occurredAt() == null ? Instant.now() : ev.occurredAt());
        wf.setLastEvidenceAct(ae.act().name());
        wf.setLastEvidenceAt(Instant.now());
        instances.save(wf);
        out.rowsClosed += workItems.closeEngineStageRows(wf.getApplicationReference(), null, "WITHDRAWN",
                ev.attributedTo() == null ? recordedBy : ev.attributedTo(), "APPLICATION_WITHDRAWN", null).size();
        out.changes++;
        WorkflowTransition t = new WorkflowTransition();
        t.setInstanceId(wf.getId());
        t.setFromStageKey(wf.getCurrentStageKey());
        t.setToStageKey(null);
        t.setKind("WITHDRAWN");
        t.setActor(recordedBy);
        t.setActorType("SYSTEM");
        t.setNote("Withdrawn: origination records " + wf.getApplicationReference() + " WITHDRAWN"
                + (ev.attributedTo() == null ? "" : " by " + ev.attributedTo()));
        transitions.save(t);
        audit.engine("WORKFLOW_WITHDRAWN", "WorkflowInstance", wf.getApplicationReference(),
                "Lifecycle WITHDRAWN on the application's own WITHDRAWN status",
                evidenceDetail(wf.getCurrentStageKey(), ev, recordedBy));
        out.effect = "WITHDRAWN";
        return finish(out, wf, "EVIDENCED", wf.getCurrentStageKey());
    }

    // =============================================================== guard clause 5 + helpers

    /**
     * Guard contract clause 5 (see {@link WorkflowEngine}): an evidence closure of a humanGate or autonomy=D
     * stage is admitted only when the engine-resolved attributedToKind is HUMAN, and SPREAD_CONFIRM only when
     * the confirmer is not the maker. PRICING and CREDIT_PROPOSAL (D-L2 (d)) close only on a named HUMAN's act
     * whatever the pack declares for their gate (each IS a person's act: the price accepted, the proposal signed
     * off), and CREDIT_PROPOSAL only when the signer is not the version's generator — the owner's own SoD rule,
     * re-checked on the evidence. (Re-fetch is structural: {@link Ev} only ever comes from an owner read.)
     */
    static boolean closable(WorkflowStageState s, Ev ev) {
        boolean gated = s.isHumanGate() || "D".equalsIgnoreCase(s.getAutonomy());
        if (gated && !"HUMAN".equals(ev.attributedToKind()) && !automatedApprovalAdmitted(s, ev)) return false;
        boolean personAct = LifecycleRole.PRICING.name().equals(s.getLifecycleRole())
                || LifecycleRole.CREDIT_PROPOSAL.name().equals(s.getLifecycleRole());
        if (personAct && (ev.attributedTo() == null || !"HUMAN".equals(ev.attributedToKind()))) return false;
        if (LifecycleRole.SPREAD_CONFIRM.name().equals(s.getLifecycleRole())
                || LifecycleRole.CREDIT_PROPOSAL.name().equals(s.getLifecycleRole())) {
            if (ev.attributedTo() == null) return false;
            if (ev.maker() != null && ev.maker().equalsIgnoreCase(ev.attributedTo())) return false;
        }
        return true;
    }

    /** BDB week 3: the evidence kind of an admitted AUTOMATED approval (see {@link #automatedApprovalSigners}). */
    static final String AUTOMATED_APPROVAL_EVIDENCE = "CREDIT_DECISION_DECIDED_BY_POLICY";

    /**
     * BDB week 3, lane b — the narrow admission: only the APPROVAL stage, only a DECIDED act re-fetched from decision
     * whose row is an AUTOMATED APPROVE / CONDITIONAL_APPROVE stating its policy and two distinct signers. Every other
     * humanGate / autonomy D stage is unchanged (a non-HUMAN act never closes it).
     */
    static boolean automatedApprovalAdmitted(WorkflowStageState s, Ev ev) {
        return LifecycleRole.APPROVAL.name().equals(s.getLifecycleRole())
                && AUTOMATED_APPROVAL_EVIDENCE.equals(ev.evidenceKind())
                && "SYSTEM".equals(ev.attributedToKind())
                && ev.attributedTo() != null && ev.attributedTo().startsWith("policy:")
                && ev.maker() != null && !ev.maker().isBlank();
    }

    /**
     * The two signers of an AUTOMATED approval row ("a, b"), or null when the row is not one: AUTOMATED, outcome APPROVE /
     * CONDITIONAL_APPROVE, decidedBy {@code policy:<code>@<v>}, {@code decidedByPolicy} stated, and {@code authorisedBy}
     * naming two distinct people.
     */
    static String automatedApprovalSigners(JsonNode row, String outcome) {
        if (row == null || !"AUTOMATED".equalsIgnoreCase(text(row, "decisionMode"))) return null;
        if (!"APPROVE".equals(outcome) && !"CONDITIONAL_APPROVE".equals(outcome)) return null;
        String by = text(row, "decidedBy");
        String policy = text(row, "decidedByPolicy");
        String auth = text(row, "authorisedBy");
        if (by == null || !by.startsWith("policy:") || policy == null || auth == null) return null;
        List<String> people = new ArrayList<>();
        for (String p : auth.split(",")) {
            String t = p.strip();
            if (!t.isEmpty() && people.stream().noneMatch(x -> x.equalsIgnoreCase(t))) people.add(t);
        }
        return people.size() >= 2 ? String.join(", ", people) : null;
    }

    /** 409 STAGE_BLOCKED (the orchestrator stamps WORKFLOW_EVIDENCE_REFUSED): a human hold is never overridden. */
    private static ApiException blocked(String ref, WorkflowStageState s, Act act) {
        return ApiException.conflict("STAGE_BLOCKED: stage " + s.getStageKey() + " of " + ref + " is BLOCKED ("
                + (s.getBlockedReason() == null ? "a human hold" : s.getBlockedReason()) + "); "
                + (act == null ? "this act" : act.name()) + " does not override a human hold, and nothing was changed");
    }

    /**
     * WORKFLOW_EVIDENCE_STALE, once per (stage, evidence, arming): a re-delivery or a reconcile re-run of the same
     * stale evidence is not newly stale, so it is neither stamped nor counted again.
     */
    private void stampStale(WorkflowInstance wf, WorkflowStageState s, Ev ev, String recordedBy, Applied out,
                            String summary, String approvalOfRecord) {
        String armed = s.getRearmedAt() == null ? "" : s.getRearmedAt().toString();
        if (stampedBefore(wf.getApplicationReference(), "WORKFLOW_EVIDENCE_STALE", s.getStageKey(), ev.evidenceRef(),
                "rearmedAt", armed)) {
            return;
        }
        out.stale.add(s.getStageKey());
        Map<String, Object> d = evidenceDetail(s.getStageKey(), ev, recordedBy);
        d.put("rearmedAt", armed);
        d.put("cycleAt", ev.cycleAt() == null ? "" : ev.cycleAt().toString());
        d.put("cycleDecisionId", ev.cycleDecisionId() == null ? "" : String.valueOf(ev.cycleDecisionId()));
        d.put("approvalOfRecord", approvalOfRecord == null ? "" : approvalOfRecord);
        audit.engine("WORKFLOW_EVIDENCE_STALE", "WorkflowInstance", wf.getApplicationReference(), trim(summary), d);
    }

    /** WORKFLOW_EVIDENCE_NOT_APPLIED, once per (stage, evidence, reason): the act's own stage was not closed. */
    private void stampHeld(WorkflowInstance wf, WorkflowStageState s, Ev ev, String recordedBy, String reason) {
        if (stampedBefore(wf.getApplicationReference(), "WORKFLOW_EVIDENCE_NOT_APPLIED", s.getStageKey(),
                ev.evidenceRef(), "reason", reason)) {
            return;
        }
        Map<String, Object> d = evidenceDetail(s.getStageKey(), ev, recordedBy);
        d.put("reason", reason);
        audit.engine("WORKFLOW_EVIDENCE_NOT_APPLIED", "WorkflowInstance", wf.getApplicationReference(),
                "Stage " + s.getStageKey() + " was not closed by " + ev.evidenceKind() + " " + ev.evidenceRef() + ": "
                        + ("GATE_OPEN".equals(reason) ? "an open approval gate holds it (a gate closes by its votes)"
                        : "the owner's record is not attributable to a person who may close it"
                        + (ev.attributedTo() == null ? "" : " (" + ev.attributedTo() + ", "
                        + (ev.attributedToKind() == null ? "unresolved" : ev.attributedToKind()) + ")")), d);
    }

    private boolean stampedBefore(String ref, String eventType, String stageKey, String evidenceRef,
                                  String extraKey, String extraValue) {
        for (AuditEvent e : audit.forSubject("WorkflowInstance", ref)) {
            if (!eventType.equals(e.getEventType()) || e.getDetail() == null) continue;
            Map<String, Object> d = e.getDetail();
            if (String.valueOf(stageKey).equals(String.valueOf(d.get("stageKey")))
                    && String.valueOf(evidenceRef).equals(String.valueOf(d.get("evidenceRef")))
                    && String.valueOf(extraValue).equals(String.valueOf(d.get(extraKey)))) {
                return true;
            }
        }
        return false;
    }

    static boolean stale(WorkflowStageState s, Instant occurredAt) {
        return s.getRearmedAt() != null && occurredAt != null && occurredAt.isBefore(s.getRearmedAt());
    }

    static boolean isOpen(WorkflowStageState s) {
        return "PENDING".equals(s.getStatus()) || "IN_PROGRESS".equals(s.getStatus());
    }

    static boolean isClosed(WorkflowStageState s) {
        return "COMPLETE".equals(s.getStatus()) || "SKIPPED".equals(s.getStatus());
    }

    static WorkflowStageState byRole(List<WorkflowStageState> all, LifecycleRole role) {
        if (role == null) return null;
        for (WorkflowStageState s : all) {
            if (role.name().equals(s.getLifecycleRole())) return s;
        }
        return null;
    }

    private PrincipalKind kindOf(String actor) {
        PrincipalKind byName = PrincipalKind.byName(actor);
        if (byName != null) return byName;
        if (directory == null) return PrincipalKind.HUMAN;
        return directory.principalKind(actor);
    }

    /** HUMAN | AI | SYSTEM for an attributed principal, by the engine's own resolver; null for nobody named. */
    private String kindName(String actor) {
        if (actor == null || actor.isBlank()) return null;
        return actorTypes.derive(actor);
    }

    private Applied finish(Applied out, WorkflowInstance wf, String outcome, String stageKey) {
        out.outcome = outcome;
        if (stageKey != null && out.stageKey == null) out.stageKey = stageKey;
        out.currentStageKey = wf.getCurrentStageKey();
        out.instanceStatus = wf.getStatus();
        return out;
    }

    private Map<String, Object> describe(String ref, ActEvidence ae, String recordedBy, Applied done) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("outcome", done.outcome);
        out.put("effect", done.effect);
        out.put("applicationReference", ref);
        out.put("act", ae.act().name());
        out.put("evidenceRef", ae.evidenceRef());
        out.put("decisionOutcome", ae.outcome());
        out.put("stageKey", done.stageKey);
        out.put("attributedTo", ae.ev().attributedTo());
        out.put("attributedToKind", ae.ev().attributedToKind());
        out.put("occurredAt", ae.ev().occurredAt() == null ? null : ae.ev().occurredAt().toString());
        out.put("recordedBy", recordedBy);
        out.put("catchUpMode", mode.name());
        out.put("stagesEvidenced", done.evidenced);
        out.put("stagesNotRecorded", done.notRecorded);
        out.put("gaps", done.gaps);
        out.put("stale", done.stale);
        out.put("rowsClosed", done.rowsClosed);
        out.put("currentStageKey", done.currentStageKey);
        out.put("instanceStatus", done.instanceStatus);
        return out;
    }

    private static Map<String, Object> evidenceDetail(String stageKey, Ev ev, String recordedBy) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("stageKey", stageKey == null ? "" : stageKey);
        d.put("attributedTo", ev.attributedTo() == null ? "" : ev.attributedTo());
        d.put("attributedToKind", ev.attributedToKind() == null ? "" : ev.attributedToKind());
        d.put("evidenceKind", ev.evidenceKind());
        d.put("evidenceRef", ev.evidenceRef());
        d.put("occurredAt", ev.occurredAt() == null ? "" : ev.occurredAt().toString());
        d.put("recordedBy", recordedBy);
        return d;
    }

    private ApiException refuse(String ref, String actor, Object act, String evidenceRef, HttpStatus status,
                                String code, String message) {
        stampRefused(ref, actor, act, evidenceRef, status.value(), message);
        return status == HttpStatus.FORBIDDEN ? ApiException.forbiddenAutonomy(message)
                : new ApiException(status, message);
    }

    /** WORKFLOW_EVIDENCE_REFUSED in its own short transaction (the orchestrator holds none). */
    private void stampRefused(String ref, String actor, Object act, String evidenceRef, int httpStatus, String message) {
        try {
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("caller", actor == null ? "" : actor);
            PrincipalKind k = null;
            try {
                k = kindOf(actor);
            } catch (RuntimeException ignored) {
                // the kind is only reported here
            }
            d.put("callerKind", k == null ? "UNKNOWN" : k.name());
            d.put("act", act == null ? "" : String.valueOf(act));
            d.put("evidenceRef", evidenceRef == null ? "" : evidenceRef);
            d.put("httpStatus", httpStatus);
            d.put("message", trim(message));
            tx.executeWithoutResult(s -> audit.engine("WORKFLOW_EVIDENCE_REFUSED", "WorkflowInstance",
                    ref == null ? "" : ref, "Evidence refused (" + httpStatus + "): " + trim(message), d));
        } catch (RuntimeException e) {
            log.warn("could not stamp WORKFLOW_EVIDENCE_REFUSED for {} ({})", ref, e.getMessage());
        }
    }

    private static long idOf(String evidenceRef, String prefix) {
        if (evidenceRef == null || !evidenceRef.startsWith(prefix)) {
            throw new EvidenceNotFound("'" + evidenceRef + "' is not a " + prefix + "<id> reference");
        }
        try {
            return Long.parseLong(evidenceRef.substring(prefix.length()).trim());
        } catch (NumberFormatException e) {
            throw new EvidenceNotFound("'" + evidenceRef + "' is not a " + prefix + "<id> reference");
        }
    }

    static String text(JsonNode n, String field) {
        if (n == null) return null;
        JsonNode v = n.path(field);
        if (v.isMissingNode() || v.isNull()) return null;
        String s = v.asText();
        return s == null || s.isBlank() ? null : s.trim();
    }

    static Instant instant(JsonNode n, String field) {
        if (n == null) return null;
        JsonNode v = n.path(field);
        if (v.isMissingNode() || v.isNull()) return null;
        if (v.isNumber()) {
            double secs = v.asDouble();
            return Instant.ofEpochSecond((long) secs, (long) ((secs - Math.floor(secs)) * 1_000_000_000L));
        }
        try {
            return Instant.parse(v.asText());
        } catch (RuntimeException e) {
            return null;
        }
    }

    private static String trim(String s) {
        if (s == null) return "";
        return s.length() > 390 ? s.substring(0, 390) + "…" : s;
    }

    /** Every open item of a deal, for the owner verdict (quoted by {@link WorkflowEngine#view}). */
    List<WorkItem> itemsOf(String ref) {
        return workItems.forDeal(ref);
    }
}
