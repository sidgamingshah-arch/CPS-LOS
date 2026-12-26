package com.helix.workflow.service;

import com.helix.common.audit.AuditService;
import com.helix.common.model.Enums;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.workflow.client.DefinitionClient;
import com.helix.workflow.client.SpreadMakerClient;
import com.helix.workflow.client.WorkflowMasterClient;
import com.helix.workflow.dto.WorkflowDefinitionDto;
import com.helix.workflow.entity.WorkItem;
import com.helix.workflow.entity.WorkflowApproval;
import com.helix.workflow.entity.WorkflowInstance;
import com.helix.workflow.entity.WorkflowStageState;
import com.helix.workflow.entity.WorkflowTransition;
import com.helix.workflow.dto.TaskDtos.CreateTaskRequest;
import com.helix.workflow.repo.WorkflowApprovalRepository;
import com.helix.workflow.repo.WorkflowInstanceRepository;
import com.helix.workflow.repo.WorkflowStageStateRepository;
import com.helix.workflow.repo.WorkflowTransitionRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;

/**
 * The engine: materialise stage states from the pack, advance/record transitions
 * under the pack-declared guard contract, and sweep SLAs.
 *
 * <p><b>Guard contract</b> (the governed core):
 * <ol>
 *   <li>Ordering — no skipping a stage whose {@code humanGate=true}, by anyone; and no
 *       non-{@code HUMAN} principal may skip an {@code autonomy=D} stage either.</li>
 *   <li>Named human on gates — {@code humanGate=true} stages require a
 *       {@code HUMAN} actorType; blank/{@code SYSTEM}/{@code AI} is 403. That actorType is
 *       DERIVED from the request's principal by {@link ActorTypeResolver} and never declared
 *       by the caller, so the gate cannot be talked around with a body field.</li>
 *   <li>Autonomy honoured — {@code autonomy=A} stages may be completed by
 *       {@code AI}/{@code SYSTEM}; {@code D} or any {@code humanGate} demands
 *       {@code HUMAN}. "Completed" means CLOSED BY ANY PATH: a non-HUMAN principal can neither
 *       complete such a stage nor retire it as SKIPPED — not by {@link #advance} (its target, or
 *       the carry over the stages before it), {@link #record}, {@link #recordApproval}, a
 *       satisfied parallel-group join, or the auto-movement sweep. See
 *       {@link #requireNonHumanMayClose}.</li>
 *   <li>Authoritative-figure invariant — the engine stores stage status only,
 *       never credit figures. (Verified by e2e.)</li>
 *   <li>Evidence closure (LIFECYCLE-PLAN §5.8) — an evidence closure ({@link EvidenceService}) is the ONLY
 *       way a non-HUMAN principal completes a {@code humanGate} or {@code autonomy=D} stage, and it is admitted
 *       only when ALL of these hold: the engine itself re-fetched the act from its owner (the caller supplies
 *       an act name and a reference, never an attribution, an outcome or a time); the engine-resolved
 *       {@code attributedToKind} is HUMAN; for SPREAD_CONFIRM the confirmer is not the maker (and, D-L2 (d), for
 *       CREDIT_PROPOSAL the signer is not the version's generator; PRICING and CREDIT_PROPOSAL close only on a
 *       HUMAN's act whatever their gate flags declare); and no open
 *       approval gate sits on the stage (a gate is closed by its votes, never by evidence). Otherwise the
 *       stage is left open ({@code EVIDENCE_NOT_ATTRIBUTABLE}) and the catch-up mode decides it. The recorder
 *       is {@code completedBy} (SYSTEM); the domain human is {@code attributedTo}, never copied into
 *       completedBy. {@link #advance} and {@link #record} keep the WORKFLOW_ADVANCE gate and the routed-owner
 *       door unchanged.</li>
 * </ol>
 *
 * <p>{@link #record(String, String, String, String)} is the lower-bar
 * strangler path: domain services CALL this to assert "X happened" without
 * having to satisfy the strict ordering check. The full guard contract runs on
 * {@link #advance(String, String, String, String)}.</p>
 */
@Service
public class WorkflowEngine {

    /** G1: the database lock behind this service's check-then-act sections on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    private static final Logger log = LoggerFactory.getLogger(WorkflowEngine.class);

    private final WorkflowInstanceRepository instances;
    private final WorkflowStageStateRepository stages;
    private final WorkflowTransitionRepository transitions;
    /** The engine's own multi-actor approval ledger — see {@link #recordApproval}. */
    private final WorkflowApprovalRepository approvals;
    private final DefinitionClient definitions;
    private final AuditService audit;

    /**
     * Server-side authority on WHAT KIND of actor acted. Every actorType in this engine comes from
     * here and from the request's principal — never from a caller-supplied field (see
     * {@link ActorTypeResolver} for the forgery vector this closes).
     */
    private final ActorTypeResolver actorTypes;

    /**
     * Server-side authority on WHETHER a principal may advance at all, as opposed to what KIND of
     * principal it is. Null only when config-service has no base-url configured (the bean is
     * {@code @ConditionalOnProperty}); workflow-service always sets one, and a directory OUTAGE is
     * handled inside {@link ActorDirectory#require} (fail-open with a WARN), not here.
     */
    private final ActorDirectory directory;

    /**
     * Optional case-management mirror. When a stage declares a {@code queueKey},
     * entering it auto-creates a WorkItem — a best-effort mirror that must NEVER
     * fail the domain transition (every call is wrapped in try/catch + log). Same
     * module / same DB / same transaction (mirrors how {@code AuditService} joins the
     * caller's transaction). Creating the row reads the ASSIGNMENT_POOL / OOO_CALENDAR
     * masters from config-service, and so does the routed-owner door: every engine write path that
     * can reach either ({@link #materialise}, {@link #advance}, {@link #record}, {@link #openApprovalGate},
     * {@link #recordApproval}, {@link #sendBack}, the auto-movement sweep, the evidence path) prefetches them
     * BEFORE its one transaction and runs it pinned to that snapshot ({@link #writeTx}), so no HTTP call is
     * made while the single SQLite connection is held. The ACTOR_ROLE directory's answers about the request's
     * principal (its kind, its roles, the one re-read for an unknown one, the gated actions' roles) are read
     * there too and replayed inside ({@link DirectoryPin}); so is origination's spread-maker read when a
     * routed owner may close SPREAD_CONFIRM, and the owning-RM read (origination, then counterparty-service)
     * {@link #withdraw} makes. {@link #block}, {@link #unblock}, {@link #withdraw}
     * and the SLA sweep read no master; the master client refuses an unpinned read inside a transaction anyway.
     */
    private final WorkItemService workItems;

    /**
     * Who made an application's spread (origination-service, read-only). Consulted ONLY when a
     * stage's routed owner — not a {@code WORKFLOW_ADVANCE} holder — would close {@code SPREAD_CONFIRM},
     * so that the door admitting the analyst to "a second human confirmed the spread" never admits
     * the human who made it. See {@link #requireRoutedOwnerIsNotMaker}.
     */
    private final SpreadMakerClient spreadMakers;

    /**
     * The owner-only rule of {@link #withdraw} (owner decision 2026-12-03): only the deal's owning RM — the
     * counterparty's RM of record — ends its workflow. Reads origination and counterparty-service, so it is asked
     * before the write transaction opens, never inside it.
     */
    private final WithdrawOwnerGuard withdrawOwner;

    /**
     * Per-item short transaction for the auto-movement sweep. Default REQUIRED propagation (NOT
     * REQUIRES_NEW): the sweep orchestrator is non-transactional, so each call opens its own
     * fresh transaction and commits before the next — the single-connection SQLite pool never
     * deadlocks, and one failing item cannot roll back the others.
     */
    private final TransactionTemplate txTemplate;

    /**
     * Master guard for the auto-movement sweep. Defaults TRUE: it is safe because the sweep only
     * ever touches stages / items that EXPLICITLY declared an auto key, and no existing seeded
     * pack or task does — so a default-on sweep is a strict no-op on today's data. Flip to false
     * via {@code helix.workflow.auto-movement.enabled} (env {@code HELIX_WORKFLOW_AUTOMOVEMENT_ENABLED}).
     */
    private final boolean autoMovementEnabled;

    public WorkflowEngine(WorkflowInstanceRepository instances, WorkflowStageStateRepository stages,
                          WorkflowTransitionRepository transitions, WorkflowApprovalRepository approvals,
                          DefinitionClient definitions,
                          AuditService audit, ActorTypeResolver actorTypes,
                          @Autowired(required = false) ActorDirectory directory,
                          @Autowired(required = false) WorkItemService workItems,
                          SpreadMakerClient spreadMakers,
                          WithdrawOwnerGuard withdrawOwner,
                          @Autowired(required = false) WorkflowMasterClient masters,
                          PlatformTransactionManager txManager,
                          @Value("${helix.workflow.auto-movement.enabled:true}") boolean autoMovementEnabled,
                          @Value("${helix.workflow.evidence.catch-up:OFF}") String evidenceCatchUpMode) {
        this.withdrawOwner = withdrawOwner;
        this.instances = instances;
        this.stages = stages;
        this.transitions = transitions;
        this.approvals = approvals;
        this.definitions = definitions;
        this.audit = audit;
        this.actorTypes = actorTypes;
        this.directory = directory;
        this.workItems = workItems;
        this.spreadMakers = spreadMakers;
        this.masters = masters;
        this.txTemplate = new TransactionTemplate(txManager);
        this.autoMovementEnabled = autoMovementEnabled;
        this.evidenceCatchUpMode = evidenceCatchUpMode == null ? "OFF" : evidenceCatchUpMode.trim().toUpperCase(Locale.ROOT);
    }

    /** The assignment masters, prefetched OUTSIDE a write transaction and pinned inside it (no HTTP in a tx). */
    private final WorkflowMasterClient masters;

    /** {@code helix.workflow.evidence.catch-up}, quoted on {@code view().tracking} (EvidenceService applies it). */
    private final String evidenceCatchUpMode;

    // =============================================================== materialise

    /**
     * Idempotent: if an instance already exists for this application reference,
     * returns the existing view (no re-materialise). Pins the resolved pack's
     * {@code code}+{@code version}.
     *
     * <p>Never {@code @Transactional}: the pack and the assignment masters are read FIRST, outside any
     * transaction, and the write runs in one short transaction pinned to that snapshot, so the single SQLite
     * connection is never held across an HTTP call.</p>
     */
    public WorkflowInstance materialise(String applicationReference, String jurisdiction,
                                         String segment, String actor) {
        return materialise(applicationReference, jurisdiction, segment, actor, null);
    }

    /** As above; {@code facts} (Theme K) answer the stages' {@code when} predicates without reading the deal back. */
    public WorkflowInstance materialise(String applicationReference, String jurisdiction,
                                         String segment, String actor, Map<String, Object> facts) {
        Optional<WorkflowInstance> existing = instances.findByApplicationReference(applicationReference);
        if (existing.isPresent()) return existing.get();
        WorkflowDefinitionDto resolvedDef = definitions.resolve(jurisdiction, segment);
        // Theme K: per-stage `when` predicates, evaluated once here, OUTSIDE the write transaction (the application
        // is read only when a stage declares one).
        WorkflowDefinitionDto def = StageWhen.filter(resolvedDef, () -> {
            if (facts != null && !facts.isEmpty()) {
                Map<String, Object> f = new java.util.LinkedHashMap<>(facts);
                if (jurisdiction != null) f.putIfAbsent("jurisdiction", jurisdiction);
                if (segment != null) f.putIfAbsent("segment", segment);
                return new com.fasterxml.jackson.databind.ObjectMapper().valueToTree(f);
            }
            return spreadMakers == null ? null : spreadMakers.application(applicationReference);
        }, facilityTypes).def();
        Map<String, List<WorkflowMasterClient.MasterRecordDto>> snap = masterSnapshot(def.stages().stream()
                .anyMatch(st -> st.get("queueKey") != null && !String.valueOf(st.get("queueKey")).isBlank()));
        DirectoryPin.Pin pin = pinActor(actor);   // the actorType of the MATERIALISED row, read outside (#302)
        java.util.function.Supplier<WorkflowInstance> body = () -> pinnedMasters(snap, () -> txTemplate.execute(status ->
                materialiseWith(applicationReference, jurisdiction, segment, actor, def)));
        return pin == null ? body.get() : DirectoryPin.pinned(pin, body);
    }

    /** Prefetch the assignment masters (outside any transaction) when a stage entry may mint a row. */
    Map<String, List<WorkflowMasterClient.MasterRecordDto>> masterSnapshot(boolean needed) {
        if (!needed || masters == null) return null;
        return masters.snapshot(WorkflowMasterClient.ASSIGNMENT_TYPES);
    }

    <T> T pinnedMasters(Map<String, List<WorkflowMasterClient.MasterRecordDto>> snap,
                        java.util.function.Supplier<T> work) {
        return masters == null ? work.get() : masters.pinned(snap, work);
    }

    /**
     * A write path's ONE transaction, opened only AFTER the assignment masters were read (outside any
     * transaction) when the deal's lifecycle routes a stage to a queue - entering such a stage mints its row
     * through the pool and OOO masters, and the routed-owner door reads the pool - and run pinned to that
     * snapshot: every master read inside the transaction is answered from it and none leaves the process. A
     * slow or hung config-service therefore delays only this request (by the master client's bounded
     * timeouts), never another deal's read waiting on the one connection. A lifecycle with no queue-keyed
     * stage reads no master and takes no snapshot. Same propagation as the {@code @Transactional} it
     * replaces (REQUIRED, rolled back on any runtime exception).
     */
    private <T> T writeTx(String applicationReference, String actor, String closingStageKey,
                          java.util.function.Supplier<T> work) {
        DirectoryPin.Pin pin = pinActor(actor);
        if (pin != null && applicationReference != null && spreadMakers != null
                && SPREAD_CONFIRM_STAGE.equals(closingStageKey) && pin.mayNeedRoutedOwnerDoor()) {
            // The routed-owner door on SPREAD_CONFIRM asks origination who made the spread: asked here, outside
            // the transaction, only when the principal is one WORKFLOW_ADVANCE would refuse (#302).
            pin = pin.withMakers(applicationReference,
                    DirectoryPin.Answer.of(() -> spreadMakers.makersOf(applicationReference)));
        }
        java.util.function.Supplier<T> body = () -> {
            if (masters != null && routesToAQueue(applicationReference)) {
                return masters.prefetched(WorkflowMasterClient.ASSIGNMENT_TYPES,
                        () -> txTemplate.execute(status -> work.get()));
            }
            return txTemplate.execute(status -> work.get());
        };
        return pin == null ? body.get() : DirectoryPin.pinned(pin, body);
    }

    /**
     * The ACTOR_ROLE directory's answers about this principal, read now - OUTSIDE the transaction - and
     * replayed inside it by {@link #requireRole}, {@link #isRoutedOwner}, the actor-type resolver and the
     * work-item service ({@link DirectoryPin}). A slow or hung config-service then delays only this request,
     * never another deal's read waiting on the one SQLite connection (#302). Null with no directory wired.
     */
    private DirectoryPin.Pin pinActor(String actor) {
        return directory == null ? null : DirectoryPin.take(directory, actorTypes, actor);
    }

    /** {@link #block}, {@link #unblock}, {@link #withdraw}: one transaction, the principal pinned before it. */
    private <T> T actorTx(String actor, java.util.function.Supplier<T> work) {
        return writeTx(null, actor, null, work);
    }

    /** Read OUTSIDE the write transaction: whether this deal's lifecycle declares any queue-keyed stage. */
    private boolean routesToAQueue(String applicationReference) {
        if (applicationReference == null) return false;
        return instances.findByApplicationReference(applicationReference)
                .map(wf -> anyQueue(stages.findByInstanceIdOrderByOrdinalAsc(wf.getId())))
                .orElse(false);
    }

    private static boolean anyQueue(List<WorkflowStageState> all) {
        return all.stream().anyMatch(st -> st.getQueueKey() != null && !st.getQueueKey().isBlank());
    }

    /**
     * Materialise from an ALREADY-RESOLVED pack in the CALLER's transaction (no HTTP here): the evidence
     * path resolves the pack and its catch-up evidence first, then materialises and applies in one write.
     */
    WorkflowInstance materialiseWith(String applicationReference, String jurisdiction, String segment,
                                     String actor, WorkflowDefinitionDto def) {
        // G1: one instance per deal. On PostgreSQL a concurrent materialisation waits here and then finds the first
        // one (the unique application_reference index is the backstop); a no-op on SQLite.
        if (keyedLock != null) keyedLock.lock("workflow-instance", applicationReference);
        return instances.findByApplicationReference(applicationReference).orElseGet(() -> {
            WorkflowInstance wf = new WorkflowInstance();
            wf.setApplicationReference(applicationReference);
            wf.setDefinitionCode(def.code());
            wf.setDefinitionVersion(def.version());
            wf.setJurisdiction(jurisdiction);
            wf.setSegment(segment);
            wf.setStatus("ACTIVE");
            wf.setStartedAt(Instant.now());
            WorkflowInstance saved = instances.save(wf);

            int ordinal = 0;
            String firstKey = null;
            for (Map<String, Object> s : def.stages()) {
                WorkflowStageState state = new WorkflowStageState();
                state.setInstanceId(saved.getId());
                state.setOrdinal(ordinal);
                String key = String.valueOf(s.get("key"));
                state.setStageKey(key);
                // The stage's lifecycle ROLE (LIFECYCLE-PLAN §5.1): the declared lifecycleRole when it is in
                // the vocabulary, else the key when it is, else none (not evidence-driven).
                LifecycleRole role = LifecycleRole.resolve(s.get("lifecycleRole"), key);
                state.setLifecycleRole(role == null ? null : role.name());
                state.setLabel(String.valueOf(s.getOrDefault("label", key)));
                state.setAutonomy(String.valueOf(s.getOrDefault("autonomy", "—")));
                state.setAiAllowed(Boolean.TRUE.equals(s.get("ai")));
                state.setHumanGate(Boolean.TRUE.equals(s.get("humanGate")));
                Object slaRaw = s.get("slaHours");
                state.setSlaHours(slaRaw instanceof Number n ? n.intValue() : 24);
                // OPTIONAL additive keys — null/absent for every existing seeded pack, so the
                // engine keeps its strict linear behaviour byte-identical when they are absent.
                Object pg = s.get("parallelGroup");
                state.setParallelGroup(pg == null ? null : String.valueOf(pg));
                Object jp = s.get("joinPolicy");
                state.setJoinPolicy(jp == null ? null : String.valueOf(jp));
                Object qk = s.get("queueKey");
                state.setQueueKey(qk == null ? null : String.valueOf(qk));
                // OPTIONAL auto-movement keys — null/absent for every existing seeded pack, so
                // the auto-movement sweep is a strict no-op on today's lifecycles.
                state.setAutoAdvanceAfterHours(s.get("autoAdvanceAfterHours") instanceof Number aa ? aa.intValue() : null);
                state.setAutoLapseAfterHours(s.get("autoLapseAfterHours") instanceof Number al ? al.intValue() : null);
                Object lts = s.get("autoLapseToStatus");
                state.setAutoLapseToStatus(lts == null ? null : String.valueOf(lts));
                // Theme T: the OPTIONAL approval block {action, minQuorum} (validated at draft and sign-off by
                // config-service). Absent everywhere else, so every other stage is materialised exactly as before.
                if (s.get("approval") instanceof Map<?, ?> ap) {
                    Object act = ap.get("action");
                    state.setApprovalAction(act == null ? null : String.valueOf(act).trim().toUpperCase(Locale.ROOT));
                    state.setApprovalMinQuorum(ap.get("minQuorum") instanceof Number mq ? mq.intValue() : null);
                }
                state.setStatus("PENDING");
                stages.save(state);
                if (ordinal == 0) {
                    firstKey = key;
                    // Auto-enter the first stage so the lifecycle has a current position immediately.
                    state.setStatus("IN_PROGRESS");
                    state.setEnteredAt(Instant.now());
                    armSla(state, state.getEnteredAt());
                }
                ordinal++;
            }
            saved.setCurrentStageKey(firstKey);
            instances.save(saved);

            // Co-enter any parallel-group siblings of the first stage, and fire the
            // stage-entry task mirror. Both are no-ops for linear packs (no parallelGroup /
            // no queueKey), preserving the existing materialise behaviour exactly.
            List<WorkflowStageState> materialised = stages.findByInstanceIdOrderByOrdinalAsc(saved.getId());
            for (WorkflowStageState first : materialised) {
                if ("IN_PROGRESS".equals(first.getStatus())) {
                    coEnterParallelSiblings(materialised, first, Instant.now());
                    fireStageEntryHook(applicationReference, first, actor);
                    break;
                }
            }

            WorkflowTransition tx = new WorkflowTransition();
            tx.setInstanceId(saved.getId());
            tx.setToStageKey(firstKey);
            tx.setKind("MATERIALISED");
            tx.setActor(actor == null ? "system" : actor);
            // Through the SAME resolver as advance() and record(), not a null-check. `actor == null
            // ? SYSTEM : HUMAN` called every non-null principal a human, so a literal "system" or
            // "engine" caller — the usual materialiser, since this runs on first touch of a deal —
            // was recorded HUMAN on the append-only transition row while the very next statement
            // stamped audit.engine (SYSTEM) in the same transaction. The row and the trail
            // contradicted each other about the same act, which is precisely the falsification the
            // engine's own javadoc calls unacceptable; it survived here because this was the one
            // actorType site left outside the "single server-side authority" the resolver exists to
            // be. Every actorType in this engine now comes from one place.
            tx.setActorType(actorTypes.derive(actor));
            tx.setNote("Materialised " + def.stages().size() + " stages from " + def.code() + " v" + def.version());
            transitions.save(tx);

            Map<String, Object> matDetail = new java.util.LinkedHashMap<>(Map.of("definitionCode", def.code(),
                    "definitionVersion", def.version(),
                    "jurisdiction", jurisdiction == null ? "" : jurisdiction,
                    "segment", segment == null ? "" : segment,
                    "stageCount", def.stages().size()));
            boolean anyExcluded = def.excludedStages() != null && !def.excludedStages().isEmpty();
            if (anyExcluded) matDetail.put("excludedStages", def.excludedStages());
            audit.engine("WORKFLOW_MATERIALISED", "WorkflowInstance", applicationReference,
                    "Materialised " + def.stages().size() + " stages from " + def.code()
                            + (anyExcluded ? " (" + def.excludedStages().size() + " stage(s) excluded by their `when`)" : ""),
                    anyExcluded ? matDetail : Map.of("definitionCode", def.code(), "definitionVersion", def.version(),
                            "jurisdiction", jurisdiction == null ? "" : jurisdiction,
                            "segment", segment == null ? "" : segment,
                            "stageCount", def.stages().size()));
            return saved;
        });
    }

    // =============================================================== advance (the guarded path)

    public WorkflowInstance advance(String applicationReference, String targetStageKey,
                                     String note, String actor) {
        return writeTx(applicationReference, actor, targetStageKey,
                () -> advanceInTx(applicationReference, targetStageKey, note, actor));
    }

    private WorkflowInstance advanceInTx(String applicationReference, String targetStageKey,
                                         String note, String actor) {
        WorkflowInstance wf = require(applicationReference);
        if (!"ACTIVE".equals(wf.getStatus())) {
            throw ApiException.conflict("Workflow is " + wf.getStatus());
        }
        List<WorkflowStageState> all = stages.findByInstanceIdOrderByOrdinalAsc(wf.getId());
        if (all.isEmpty()) throw ApiException.conflict("No stages materialised on " + applicationReference);

        WorkflowStageState target = null;
        for (WorkflowStageState s : all) {
            if (s.getStageKey().equals(targetStageKey)) { target = s; break; }
        }
        if (target == null) {
            throw ApiException.badRequest("Stage '" + targetStageKey + "' is not part of this workflow");
        }
        if ("COMPLETE".equals(target.getStatus()) || "SKIPPED".equals(target.getStatus())) {
            throw ApiException.conflict("Stage " + targetStageKey + " is already " + target.getStatus());
        }
        // The actorType is the SERVER's reading of the principal, not the caller's declaration about
        // itself. Derived BEFORE the ordering loop, because the carry rule below depends on it.
        String actorType = actorTypes.derive(actor);
        // 1. Ordering — every PENDING stage before this with humanGate=true blocks a skip.
        List<WorkflowStageState> carried = new ArrayList<>();
        for (WorkflowStageState s : all) {
            if (s.getOrdinal() >= target.getOrdinal()) break;
            if (s.isHumanGate() && !"COMPLETE".equals(s.getStatus()) && !"SKIPPED".equals(s.getStatus())) {
                throw ApiException.conflict("Cannot advance past a human-gated PENDING stage: "
                        + s.getStageKey() + " is " + s.getStatus());
            }
            // TWIN of the gate check on the target below, and the reason this loop is the place for
            // it: the carry step further down marks every earlier non-terminal stage SKIPPED, so a
            // check that lived only on the target would let an advance past an open committee RETIRE
            // it without its quorum. Refused BEFORE anything is mutated, so nothing is half-done.
            requireApprovalQuorumMet(s, "skipped by an advance to " + targetStageKey);
            if (!"COMPLETE".equals(s.getStatus()) && !"SKIPPED".equals(s.getStatus())) {
                carried.add(s);
            }
        }
        // ...and the SAME reasoning for autonomy=D. The target guard below 403s a non-HUMAN on a D
        // stage, but the carry marked an OPEN D stage before the target SKIPPED with no check at all:
        // on both seeded packs PRICING is autonomy=D with humanGate=false, so an engine.* principal,
        // a recognised AI agent, or a denied human presenting system.* could advance CREDIT_PROPOSAL
        // (autonomy=C) and retire the pricing decision unseen. Refused before anything is mutated.
        requireNonHumanMayClose(carried, actorType, "skipped by an advance to " + targetStageKey);

        // 2 & 3. Guard contract on the target stage itself.
        if (target.isHumanGate() && !"HUMAN".equals(actorType)) {
            throw ApiException.forbiddenAutonomy(
                    "Stage " + targetStageKey + " is human-gated — actor must be HUMAN, got " + actorType);
        }
        if ("D".equalsIgnoreCase(target.getAutonomy()) && !"HUMAN".equals(actorType)) {
            throw ApiException.forbiddenAutonomy(
                    "Stage " + targetStageKey + " has autonomy=D (decision gate) — actor must be HUMAN");
        }
        if (("A".equalsIgnoreCase(target.getAutonomy()) || "C".equalsIgnoreCase(target.getAutonomy()))
                && "HUMAN".equals(actorType) && actor != null && !actor.isBlank()) {
            // Humans can still ratify autonomous/consulting stages — that is fine.
        }
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named actor (X-Actor header) is required to advance a workflow stage");
        }
        // 4. Quorum — a stage carrying an approval gate completes when its quorum of recorded
        // approvals is met, never because one caller advanced it. Inert for every stage that
        // carries no gate (the whole of every seeded pack), so this is additive.
        requireApprovalQuorumMet(target, "completed by advance");

        // 4. AUTHORIZATION. Everything above decides WHAT KIND of principal acted; this decides
        // WHETHER it may move this lifecycle at all. ProtectedAction.WORKFLOW_ADVANCE existed in
        // helix-common and was enforced NOWHERE — `grep -rn WORKFLOW_ADVANCE` hit only the enum —
        // so a COMPLIANCE-only actor (second line of defence) could drive a credit deal through
        // every non-gated stage, correctly stamped HUMAN the whole way. The actorType gates above
        // do not help: a second-line human IS a human.
        String routedQueue = requireMayAdvance(actorType, actor, target);
        // Admitted as the stage's ROUTED OWNER, not as a WORKFLOW_ADVANCE holder — so admitted on
        // THIS stage alone, and only while the lifecycle is AT it (IN_PROGRESS, the cursor). A PENDING
        // target would be closed out of order; advancing it would also retire the stages before it,
        // which are not this principal's to close.
        requireRoutedOwnerOnLiveStage(routedQueue, actor, wf, target, all, "advance");
        requireRoutedOwnerClosesOnlyItsStage(routedQueue, actor, targetStageKey, carried,
                "advancing it now would also skip");
        // The parallel-group twin of the carry rule: a satisfied ANY/QUORUM join RETIRES the group's
        // still-open siblings, so completing an ordinary sibling must not let a non-HUMAN principal
        // retire a humanGate / autonomy=D one. Checked here, before anything is mutated.
        List<WorkflowStageState> joinRetires = joinWouldRetire(all, target);
        requireNonHumanMayClose(joinRetires, actorType,
                "retired by the parallel-group join when " + targetStageKey + " completes");
        requireRoutedOwnerClosesOnlyItsStage(routedQueue, actor, targetStageKey, joinRetires,
                "completing it would also retire, through its parallel-group join,");
        // ...and the last door: completing the LIFECYCLE. A stage still open when the instance goes
        // COMPLETED is retired for good (advance refuses a non-ACTIVE instance), and one can be open
        // behind the cursor — convening an approval gate moves the cursor forward without closing the
        // stages it passes. A non-HUMAN principal may not end a lifecycle that way.
        List<WorkflowStageState> stranded = strandedByCompletion(all, target);
        requireNonHumanMayClose(stranded, actorType,
                "left open for good by completing the lifecycle at " + targetStageKey);
        requireRoutedOwnerClosesOnlyItsStage(routedQueue, actor, targetStageKey, stranded,
                "completing it would end the lifecycle and leave open for good");
        // ...and a routed owner never confirms what it made itself (the one remote read, so last).
        requireRoutedOwnerIsNotMaker(routedQueue, actor, applicationReference, target);

        // Carry: any PENDING stage *strictly before* target is marked SKIPPED (only legal when no humanGate sat in between, which we checked).
        Instant now = Instant.now();
        for (WorkflowStageState s : all) {
            if (s.getOrdinal() >= target.getOrdinal()) break;
            if (!"COMPLETE".equals(s.getStatus()) && !"SKIPPED".equals(s.getStatus())) {
                s.setStatus("SKIPPED");
                s.setCompletedAt(now);
                s.setCompletionBasis(BASIS_CARRIED);
                stages.save(s);
                closeStageRows(applicationReference, s.getStageKey(), "WITHDRAWN", actor,
                        "WORKFLOW_STAGE_CARRIED", BASIS_CARRIED);
            }
        }

        // Complete target.
        target.setStatus("COMPLETE");
        target.setCompletedAt(now);
        target.setCompletedBy(actor);
        target.setCompletedByType(actorType);
        target.setCompletionBasis(BASIS_MANUAL);
        target.setNote(note);
        if (target.getSlaDueAt() != null && now.isAfter(target.getSlaDueAt())) {
            target.setSlaBreached(true);
        }
        stages.save(target);
        closeStageRows(applicationReference, targetStageKey, "COMPLETED", actor,
                "WORKFLOW_STAGE_ADVANCED", BASIS_MANUAL);

        // Enter next stage — parallel-group aware. For a linear pack (no parallelGroup)
        // this reduces byte-for-byte to the original "first PENDING after target" logic.
        EnterResult entered = advanceCursorAfterComplete(all, target, wf, now, applicationReference,
                actor, actorType);
        WorkflowStageState next = entered.next();
        if (entered.instanceCompleted()) {
            wf.setStatus("COMPLETED");
            wf.setCompletedAt(now);
        }
        rollupSlaBreach(wf);
        instances.save(wf);

        WorkflowTransition tx = new WorkflowTransition();
        tx.setInstanceId(wf.getId());
        tx.setFromStageKey(targetStageKey);
        tx.setToStageKey(next == null ? (entered.instanceCompleted() ? null : wf.getCurrentStageKey())
                : next.getStageKey());
        tx.setKind(entered.instanceCompleted() ? "COMPLETED" : "ADVANCED");
        tx.setActor(actor);
        tx.setActorType(actorType);
        tx.setNote(note);
        transitions.save(tx);

        // ATTRIBUTION. The three arms of stampActed(..) are not three guesses about the same act:
        // actorType is the SERVER's reading of the principal (ActorTypeResolver), and the SAME
        // value is on the stage's completedByType and on the WorkflowTransition row written just
        // above, so the audit trail and the domain rows can no longer disagree about who acted.
        //
        // Its AI arm is NOT the llmDrafted defect and must not be rewritten to audit.advisory(..):
        // workflow-service injects no LlmClient, reads no helix.llm.* property and calls no model
        // on any path, so there is no "did a model answer" observation to branch on. What selects
        // it is the ACTOR_ROLE master declaring this principal an AI agent — a governed,
        // maker-checker fact resolved server-side, no longer the caller's own say-so about itself
        // (the body-declared actorType that used to select it was forgeable on every ordinary
        // stage). The event's detail states the narrower claim explicitly: an AI agent acted,
        // observedModelCall=false. Rewriting this arm to engine/SYSTEM would be the opposite-
        // direction falsification — it would contradict those two rows and erase a real AI act.
        //
        // WHAT THIS BRANCH IS NOT. An earlier comment here claimed the shipped default "cannot
        // reach this line". That was FALSE, and the platform's own UI was the counter-example:
        // WorkflowTracker derived actorType from the stage's `aiAllowed` PERMISSION flag, so every
        // human click on an AI-permitted stage was stamped an AI act carrying the clicking human's
        // username. The UI now sends HUMAN for a human click; this resolver is why it no longer
        // matters what it sends.
        //
        // The governance gates stay upstream and are unchanged: a humanGate stage and an
        // autonomy-[D] stage both 403 an AI actor — including a directory-recognised one.
        Map<String, Object> advDetail = new LinkedHashMap<>();
        advDetail.put("stageKey", targetStageKey);
        advDetail.put("nextStageKey", next == null ? "" : next.getStageKey());
        if (routedQueue != null) {
            // The admission basis, on the trail: this principal holds no WORKFLOW_ADVANCE role and was
            // admitted because the stage's own queue routes to it — an examiner can tell the two apart.
            advDetail.put("routedOwnerQueue", routedQueue);
        }
        stampActed(actorType, actor, "WORKFLOW_STAGE_ADVANCED", applicationReference,
                "Stage " + targetStageKey + " completed"
                        + ("HUMAN".equals(actorType) ? "" : " by " + actorType + " principal " + actor)
                        + (routedQueue == null ? "" : " by its routed owner (queue " + routedQueue + ")")
                        + "; entered " + (next == null ? "(end)" : next.getStageKey()),
                advDetail);
        return wf;
    }

    /**
     * The authorization gate on the two paths that CLOSE a stage on one principal's say-so:
     * {@link #advance} and {@link #record}. Returns {@code null} when the principal was admitted by
     * {@link ProtectedAction#WORKFLOW_ADVANCE} (or is not a HUMAN — see below), or the stage's
     * {@code queueKey} when it was admitted ONLY as that stage's routed owner.
     *
     * <h2>Two ways in, one per question</h2>
     * <ul>
     *   <li><b>{@code WORKFLOW_ADVANCE}</b> — the operational roles that may move a credit deal
     *       through ANY stage (RM / CREDIT_OPS / CREDIT_OFFICER / CREDIT_HEAD / RM_HEAD /
     *       TREASURY_OPS / CAD_OPS / COLLECTIONS_OPS / CREDIT_COMMITTEE). Routing a deal is their
     *       act; an analyst's or a compliance officer's it is not.</li>
     *   <li><b>The stage's routed owner</b> — a stage that declares a {@code queueKey} is ROUTED: the
     *       pack sends the deal into that queue's {@code ASSIGNMENT_POOL}, and the platform's own
     *       case-management surface already lets that pool's members and supervisors claim and
     *       complete the task entering the stage mints. Refusing those same principals the stage
     *       itself was the over-restriction: both seeded packs route {@code SPREAD_CONFIRM}
     *       ("Analyst confirms canonical spread", humanGate) into {@code analyst.queue}, whose
     *       only member is an ANALYST — a role {@code WORKFLOW_ADVANCE} deliberately omits — so
     *       the stage's own owner was 403'd on it. The admission is PER STAGE: it reads that stage's
     *       queue only, so an analyst is still refused on RATING (no queue) or APPROVAL
     *       ({@code approval.queue}, which does not route to it); and {@link #advance} refuses it
     *       if completing the stage would also SKIP an earlier one, which is routing again. The
     *       principal must also be a record the directory holds — a name only a pool lists is not
     *       admitted. The pool is a maker-checker master; de-roling a person without removing them
     *       from the pools that name them leaves them that queue's routed owner, exactly as it
     *       already leaves them able to claim its tasks.
     *       <br>Two further limits, both enforced by the callers before anything is mutated: the door
     *       opens only while the stage is the lifecycle's IN_PROGRESS cursor on an ACTIVE instance
     *       ({@link #requireRoutedOwnerOnLiveStage} — no out-of-order {@link #record}, no advance of a
     *       PENDING stage), and on a {@code humanGate} stage never for the MAKER of what the gate
     *       checks ({@link #requireRoutedOwnerIsNotMaker} — the analyst who entered the spread is not
     *       "a second human" confirming it).</li>
     * </ul>
     * <p>{@link #openApprovalGate} is NOT given the routed-owner door: convening a committee is the
     * router's act, so it stays {@code WORKFLOW_ADVANCE} alone.</p>
     *
     * <h2>Which principals it covers, and why not all of them</h2>
     * <ul>
     *   <li><b>HUMAN</b> — hard-gated here. A human is a human to every actorType check, so only the
     *       directory can tell a credit officer from a compliance officer.</li>
     *   <li><b>AI</b> — NOT role-gated, because it is already directory-gated upstream: a principal
     *       is only typed AI when ACTOR_ROLE positively grants it {@code AI_AGENT}
     *       ({@link ActorTypeResolver}), and the pack's {@code autonomy} field is the governed
     *       statement of which stages a non-human may close. Requiring it to ALSO hold a human
     *       operational role would deny every legitimate agent on an {@code autonomy=A} stage: the
     *       under-claiming mirror, refusing a case the pack explicitly permits.</li>
     *   <li><b>SYSTEM</b> — NOT role-gated, because {@code system.*} / {@code engine.*} is a
     *       NAMESPACE rather than a directory record, so the directory has no answer to give and a
     *       hard gate would deny on absence of information rather than on information. The autonomy
     *       contract is the real control for it.</li>
     * </ul>
     *
     * <p><b>What the autonomy contract confines a non-HUMAN principal to — exactly.</b> It may close
     * (complete, or retire as SKIPPED) only stages that are neither {@code humanGate} nor
     * {@code autonomy=D}. That holds on EVERY path that closes a stage: {@link #advance} (its target,
     * and the carry over the stages before it), {@link #record}, {@link #recordApproval}, a satisfied
     * parallel-group join retiring siblings, and the auto-movement sweep — each runs
     * {@link #requireNonHumanMayClose} (or the equivalent target check) before it mutates anything,
     * and {@link #advanceCursorAfterComplete} re-checks the join as a backstop for any future
     * caller.</p>
     *
     * <p><b>The lifecycle-moving paths that close no stage carry the same HUMAN gate.</b>
     * {@link #block} / {@link #unblock}, {@link #sendBack} and {@link #withdraw} each call
     * {@link #requireRole} with {@code WORKFLOW_ADVANCE} (they have no routed-owner door: pausing,
     * rewinding or ending a deal is routing it, whoever owns a stage of it). They used to ask nobody,
     * so a COMPLIANCE-only officer or a name the directory does not hold — 403 on advance — could
     * end, rewind, resurrect or pause the same deal with a 200, and during a directory outage too.</p>
     *
     * <p><b>The residue, stated rather than hidden:</b> a human the directory would deny can still
     * act by presenting a {@code system.*} principal — but doing so costs it the HUMAN type, so it can
     * close no {@code humanGate} or {@code autonomy=D} stage by any path above, and the trail records
     * SYSTEM rather than that person's name. What such a principal CAN still do is close ordinary
     * stages, block / unblock a stage, convene an approval gate (which arms a committee, it does not
     * decide one) and send an ACTIVE lifecycle back (which RE-ARMS every stage after the target — a gate
     * is reopened, never closed; a terminal instance is refused). It can no longer WITHDRAW an instance:
     * since the owner decision of 2026-12-03 {@link #withdraw} is the owning RM's act, a named person's,
     * and refuses every non-HUMAN principal. On the shipped {@code helix.security.mode=none} profile
     * {@code X-Actor} is unauthenticated anyway (see {@link ActorTypeResolver}'s "Failure
     * directions"); this gate narrows who may act, it does not invent a credential for that header.</p>
     *
     * <p><b>{@link #record} carries this gate too.</b> The case once made for leaving it open was a
     * domain service asserting "stage X happened" after its OWN gate ran, as whoever performed that
     * act — the ANALYST who spread the financials, say. That caller does not exist
     * ({@code WorkflowClient.record} has no production call site), and the analyst it was meant to
     * protect is now admitted where it is the stage's routed owner, rather than everywhere.</p>
     */
    private String requireMayAdvance(String actorType, String actor, WorkflowStageState stage) {
        try {
            requireRole(actorType, actor, ProtectedAction.WORKFLOW_ADVANCE, stage.getStageKey());
            return null;
        } catch (ApiException denied) {
            // Theme R: a person who must re-authenticate is not admitted by the routed-owner door instead.
            if (denied instanceof com.helix.common.security.StepUpGuard.StepUpRequired) throw denied;
            if (isRoutedOwner(actorType, actor, stage)) {
                return stage.getQueueKey();
            }
            throw denied;
        }
    }

    /**
     * Whether {@code stage} is ROUTED to this HUMAN principal: the stage declares a {@code queueKey}
     * whose ASSIGNMENT_POOL admits the principal (member or supervisor, by name or by the pool's
     * roles — the same rule the case-management surface applies to the task the stage mints), AND
     * the ACTOR_ROLE directory POSITIVELY holds a record for the principal. It is consulted only
     * after {@link ProtectedAction#WORKFLOW_ADVANCE} refused, so the directory answered: a name only
     * a pool lists (empty roles) is not admitted, and neither is anyone while the directory cannot
     * answer (null roles — a fail-open outage never reaches here because {@code require} already
     * let the principal through; a fail-closed posture throws from {@code rolesFor} and so denies).
     */
    private boolean isRoutedOwner(String actorType, String actor, WorkflowStageState stage) {
        if (!"HUMAN".equals(actorType) || workItems == null || directory == null) return false;
        String queueKey = stage.getQueueKey();
        if (queueKey == null || queueKey.isBlank() || actor == null || actor.isBlank()) return false;
        DirectoryPin.Pin pin = DirectoryPin.forActor(actor);
        java.util.Set<String> held = pin != null && pin.roles() != null ? pin.roles().get() : directory.rolesFor(actor);
        if (held == null || held.isEmpty()) return false;
        return workItems.routesTo(queueKey, actor);
    }

    /**
     * The routed-owner door admits a principal to close ITS stage and nothing else. When the
     * transition would also close other stages as a side effect — the carry SKIP over the stages
     * before the target, a parallel-group join retiring siblings, or the lifecycle completing over
     * stages still open — that is routing the deal again, the {@code WORKFLOW_ADVANCE} act, so it is
     * refused (403, before anything is mutated) naming the stages it would have closed.
     * A no-op for a principal admitted by {@code WORKFLOW_ADVANCE} ({@code routedQueue == null}).
     */
    private static void requireRoutedOwnerClosesOnlyItsStage(String routedQueue, String actor,
                                                              String stageKey,
                                                              List<WorkflowStageState> alsoClosed,
                                                              String how) {
        if (routedQueue == null || alsoClosed == null || alsoClosed.isEmpty()) return;
        throw ApiException.forbiddenAutonomy("'" + actor + "' is the routed owner of " + stageKey
                + " (queue " + routedQueue + ") and may close that stage only — " + how + " "
                + alsoClosed.stream().map(WorkflowStageState::getStageKey).toList()
                + ", which it does not own (needs workflow-advance)");
    }

    /**
     * The routed-owner door admits a principal to close its stage WHEN THE LIFECYCLE REACHES IT: the
     * instance is ACTIVE, the stage is IN_PROGRESS, and it is the cursor (or a co-entered sibling in
     * the cursor's parallel group, which is the lifecycle's current position just as much). Anything
     * else — a PENDING stage, a BLOCKED one, a stage behind or ahead of the cursor — would be closed
     * out of order, and ordering is the router's call, the {@code WORKFLOW_ADVANCE} act. 403 before
     * anything is mutated. A no-op for a principal admitted by {@code WORKFLOW_ADVANCE}
     * ({@code routedQueue == null}), whose {@link #record} keeps its out-of-order latitude.
     *
     * <p>Why it matters beyond tidiness: {@link #record} skips the ordering guard and only applied
     * the routed-owner limits when the recorded stage WAS the cursor, so the analyst could record
     * {@code SPREAD_CONFIRM} COMPLETE with the cursor at INTAKE and no spread in existence; the
     * lifecycle then walked from SPREADING straight to RATING, the gate never entered.</p>
     */
    private static void requireRoutedOwnerOnLiveStage(String routedQueue, String actor, WorkflowInstance wf,
                                                      WorkflowStageState stage, List<WorkflowStageState> all,
                                                      String verb) {
        if (routedQueue == null || isLiveStage(wf, stage, all)) return;
        String cursor = wf.getCurrentStageKey();
        throw ApiException.forbiddenAutonomy("'" + actor + "' is the routed owner of " + stage.getStageKey()
                + " (queue " + routedQueue + ") and may " + verb + " it only while the lifecycle is AT it — "
                + stage.getStageKey() + " is " + stage.getStatus()
                + ("ACTIVE".equals(wf.getStatus()) ? "" : " on a " + wf.getStatus() + " instance")
                + " and the lifecycle is at " + (cursor == null ? "(none)" : cursor)
                + "; closing a stage out of order is routing the deal (needs workflow-advance)");
    }

    /** The stage IS the lifecycle's current position: ACTIVE instance, IN_PROGRESS, cursor or its co-entered sibling. */
    private static boolean isLiveStage(WorkflowInstance wf, WorkflowStageState stage, List<WorkflowStageState> all) {
        if (!"ACTIVE".equals(wf.getStatus()) || !"IN_PROGRESS".equals(stage.getStatus())) return false;
        String cursor = wf.getCurrentStageKey();
        if (cursor == null) return false;
        if (cursor.equals(stage.getStageKey())) return true;
        if (stage.getParallelGroup() == null) return false;
        for (WorkflowStageState s : all) {
            if (cursor.equals(s.getStageKey())) return stage.getParallelGroup().equals(s.getParallelGroup());
        }
        return false;
    }

    /** The human-gated stage whose subject — the application's spread — the engine can check the maker of. */
    static final String SPREAD_CONFIRM_STAGE = "SPREAD_CONFIRM";

    /**
     * A routed owner never closes a {@code humanGate} stage as the MAKER of what that gate checks.
     *
     * <p>A {@code humanGate} is a named-human check, and the routed-owner door was opened for one:
     * both seeded packs route {@code SPREAD_CONFIRM} ("Analyst confirms canonical spread") to
     * {@code analyst.queue}. But that queue's member, {@code analyst.user}, is also the platform's
     * default spread MAKER — so the door let the person who entered the figures close the gate whose
     * meaning is "a second human confirmed them", while origination's own confirm refused the very
     * same act (403 "maker must differ from checker") and left the spread unconfirmed. The trail then
     * recorded a confirmation by the maker.</p>
     *
     * <ul>
     *   <li><b>{@code SPREAD_CONFIRM}</b> — the makers are read from origination-service
     *       ({@link SpreadMakerClient}): the latest spread version's author (for a FinExtract
     *       version, its adopter) and every cell-override author, the same principals origination's
     *       confirm refuses. A maker is 403. No application / no spread version is 409 (nothing to
     *       confirm). A version that records no author is 403 (a second human cannot be shown).
     *       Origination unable to answer is 502: whether this principal made the spread is unknown,
     *       so it is not admitted on an assumption.</li>
     *   <li><b>Any other {@code humanGate} stage</b> — the engine has no domain read that names who
     *       made what the gate checks, so the routed-owner door does not open on it (403). None of
     *       the seeded pools needs it there (each such queue's members hold a {@code WORKFLOW_ADVANCE}
     *       role); a pack wanting a non-advance role to close one routes it through a stage the engine
     *       can maker-check, or grants the role.</li>
     *   <li>A stage without {@code humanGate} is not a second-human check, so nothing to verify.</li>
     * </ul>
     *
     * <p>Scope, stated: this governs the routed-owner door only. A {@code WORKFLOW_ADVANCE} holder
     * closing {@code SPREAD_CONFIRM} is not maker-checked here; the release of the figures to rating
     * is origination's own confirm, which applies maker != checker to everyone. Called after every
     * local check, because it is the one remote read on the path.</p>
     */
    private void requireRoutedOwnerIsNotMaker(String routedQueue, String actor, String applicationReference,
                                              WorkflowStageState stage) {
        if (routedQueue == null || !stage.isHumanGate()) return;
        String key = stage.getStageKey();
        if (!SPREAD_CONFIRM_STAGE.equals(key)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' is the routed owner of " + key + " (queue "
                    + routedQueue + "), a human-gated stage, but the engine cannot establish that it did not"
                    + " make what " + key + " checks — so the routed-owner door does not open on it"
                    + " (needs workflow-advance)");
        }
        if (spreadMakers == null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "Cannot establish who made the spread of "
                    + applicationReference + " (no origination reader is wired), so its routed owner '" + actor
                    + "' is not admitted to " + key + " as a second human; a workflow-advance holder may close it");
        }
        Optional<SpreadMakerClient.SpreadMakers> found;
        try {
            DirectoryPin.Pin pin = DirectoryPin.current();
            found = pin != null && pin.makers() != null && applicationReference.equals(pin.makersRef())
                    ? pin.makers().get()     // read before the transaction opened (#302)
                    : spreadMakers.makersOf(applicationReference);
        } catch (SpreadMakerClient.Unverifiable e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "Cannot establish who made the spread of "
                    + applicationReference + " (" + e.getMessage() + "), so its routed owner '" + actor
                    + "' is not admitted to " + key + " as a second human — retry when origination-service"
                    + " answers, or have a workflow-advance holder close it");
        }
        if (found.isEmpty()) {
            throw ApiException.conflict("Nothing to confirm: origination-service holds no spread for "
                    + applicationReference + ", so its routed owner '" + actor + "' cannot close " + key
                    + " (a second human confirming the spread) — post the spread first");
        }
        SpreadMakerClient.SpreadMakers m = found.get();
        if (m.latestMaker() == null) {
            throw ApiException.forbiddenAutonomy("Spread version " + m.latestVersionNo() + " of "
                    + applicationReference + " records nobody as its author, so a confirmation of it by '"
                    + actor + "' (routed owner of " + key + ") cannot be shown to come from a second human");
        }
        if (m.isMaker(actor)) {
            String act = m.isOverrideAuthorOnly(actor) ? "overrode a figure on"
                    : "FINEXTRACT".equalsIgnoreCase(m.latestSource()) ? "adopted the FinExtract batch that drafted"
                    : "entered";
            throw ApiException.forbiddenAutonomy("'" + actor + "' " + act + " spread version "
                    + m.latestVersionNo() + " of " + applicationReference + " and is the routed owner of " + key
                    + " (queue " + routedQueue + ") — that door admits a second human to confirm a spread"
                    + " somebody ELSE made; maker must differ from checker");
        }
    }

    /**
     * The directory gate every HUMAN-moving path of this engine shares ({@link #advance},
     * {@link #record}, {@link #openApprovalGate}, {@link #recordApproval}, {@link #block},
     * {@link #unblock}, {@link #sendBack}, {@link #withdraw}). AI / SYSTEM principals are governed by
     * humanGate + autonomy (see {@link #requireMayAdvance}'s javadoc).
     *
     * <p>One refetch, and only for a principal the cached snapshot holds NO record for: the snapshot
     * has a TTL, so a principal authored seconds ago is absent from it rather than denied by it.
     * A principal the directory DOES hold, with the wrong roles, is refused on the first answer.</p>
     */
    private void requireRole(String actorType, String actor, ProtectedAction action, String stageKey) {
        if (!"HUMAN".equals(actorType)) {
            return;
        }
        if (directory == null) {
            log.warn("ACTOR_ROLE directory not wired — cannot authorise '{}' for {} on stage {}",
                    actor, action.key(), stageKey);
            return;
        }
        DirectoryPin.Pin pin = DirectoryPin.forActor(actor);
        // Theme R: a LOGIN_POLICY step-up on this action, first, as ActorDirectory.require asks it — replayed from the
        // pin (asked before the transaction opened) or, unpinned, asked of the directory now. Its refusal is typed
        // (StepUpRequired), so no caller retries it through another door.
        if (pin == null || !pin.replayStepUp(action)) directory.requireStepUp(actor, action);
        if (pin != null && pin.roles() != null) {
            // Answered from what was read BEFORE the transaction opened (#302), the one re-read for a principal
            // the snapshot held no record for included: the same check ActorDirectory.require makes.
            java.util.Set<String> roles = pin.roles().get();   // a fail-closed outage throws here, as rolesFor would
            if (roles == null) {
                log.warn("ACTOR_ROLE directory unavailable and no snapshot cached — allowing '{}' for {} (fail-open)",
                        actor, action.key());
                return;
            }
            java.util.Set<String> permitted = pin.allowed().get(action);
            if (permitted == null) permitted = action.allowedRoles();
            if (roles.stream().noneMatch(permitted::contains)) {
                throw ApiException.forbiddenAutonomy(
                        "Actor '" + actor + "' does not hold a role permitted to perform " + action.key()
                        + " (needs one of " + HumanText.sorted(permitted) + "; has " + HumanText.sorted(roles)
                        + ") — see the ACTOR_ROLE + ACTION_ROLE masters");
            }
            return;
        }
        try {
            directory.require(actor, action);
        } catch (ApiException denied) {
            if (denied instanceof com.helix.common.security.StepUpGuard.StepUpRequired) throw denied;
            java.util.Set<String> held = directory.rolesFor(actor);
            if (held == null || !held.isEmpty()) {
                throw denied;
            }
            directory.refreshForUnknownActor();   // expire, never drop (an unknown name must not empty the directory)
            directory.require(actor, action);
        }
    }

    // =============================================================== record (best-effort)

    /**
     * Assert that the named stage happened, without enforcing the ORDERING guard (it skips no other
     * stage, so there is nothing for that guard to protect). Every other guard {@link #advance} runs
     * runs here too: a named actor; {@code humanGate} and {@code autonomy=D} demand a HUMAN; the
     * {@code WORKFLOW_ADVANCE} / routed-owner authorization ({@link #requireMayAdvance}); an open
     * approval gate is not closed by one caller; and, when recording the cursor stage moves the
     * lifecycle on, a non-HUMAN may not retire a humanGate / autonomy=D parallel sibling through
     * the join ({@link #requireNonHumanMayClose}).
     */
    public WorkflowInstance record(String applicationReference, String stageKey,
                                    String note, String actor) {
        return writeTx(applicationReference, actor, stageKey,
                () -> recordInTx(applicationReference, stageKey, note, actor));
    }

    private WorkflowInstance recordInTx(String applicationReference, String stageKey,
                                        String note, String actor) {
        WorkflowInstance wf = require(applicationReference);
        WorkflowStageState stage = stages.findByInstanceIdAndStageKey(wf.getId(), stageKey)
                .orElseThrow(() -> ApiException.badRequest("Stage '" + stageKey + "' not on this workflow"));
        if ("COMPLETE".equals(stage.getStatus())) {
            // Already recorded — idempotent.
            return wf;
        }
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named actor (X-Actor header) is required to record a workflow stage");
        }
        if (!"ACTIVE".equals(wf.getStatus())) {
            // advance() has always refused a non-ACTIVE instance; record() did not, so recording the
            // cursor stage of a WITHDRAWN deal walked its stages on and — at the last one — set the
            // instance COMPLETED, turning a withdrawal into a completion; it also marked a SKIPPED
            // stage of a COMPLETED instance COMPLETE. A terminal lifecycle is not written to.
            throw ApiException.conflict("Workflow is " + wf.getStatus()
                    + " — a stage can only be recorded on an ACTIVE instance");
        }
        String actorType = actorTypes.derive(actor);
        if (stage.isHumanGate() && !"HUMAN".equals(actorType)) {
            throw ApiException.forbiddenAutonomy(
                    "Stage " + stageKey + " is human-gated — cannot record as " + actorType);
        }
        if ("D".equalsIgnoreCase(stage.getAutonomy()) && !"HUMAN".equals(actorType)) {
            throw ApiException.forbiddenAutonomy(
                    "Stage " + stageKey + " has autonomy=D (decision gate) — cannot record as " + actorType);
        }
        // AUTHORIZATION — the same WORKFLOW_ADVANCE gate advance() applies. record() used to be
        // the ungated twin: it skips the ORDERING check, and it also skipped this one, so a human
        // the directory denies (a compliance officer, an analyst, a name it does not hold) could
        // mark any stage COMPLETE — humanGate stages included, since such a person IS a human —
        // and move the cursor. The case for leaving it open rested on domain-service callers
        // asserting their own already-gated acts; WorkflowClient.record has no such caller.
        // A stage's ROUTED OWNER (its queue's pool) is admitted on that stage — see requireMayAdvance.
        String routedQueue = requireMayAdvance(actorType, actor, stage);
        List<WorkflowStageState> all = stages.findByInstanceIdOrderByOrdinalAsc(wf.getId());
        // record() skips the ORDERING check — for a WORKFLOW_ADVANCE holder. The routed owner is not
        // one: it was admitted to close ITS stage when the lifecycle reaches it, so it may record that
        // stage only while it is the IN_PROGRESS cursor. Without this, analyst.user recorded
        // SPREAD_CONFIRM COMPLETE with the cursor still at INTAKE and no spread in existence — and the
        // lifecycle later walked past the gate without ever entering it.
        requireRoutedOwnerOnLiveStage(routedQueue, actor, wf, stage, all, "record");
        // TWIN of the advance() guard: record() is the lower-bar strangler path, but "lower bar"
        // means it skips the ORDERING check, not the quorum. A domain service asserting
        // "the approval happened" must not close a committee that has not voted.
        requireApprovalQuorumMet(stage, "recorded by a single actor");
        // Recording the CURSOR stage moves the lifecycle through advanceCursorAfterComplete, whose
        // satisfied join retires the group's open siblings — the same door advance() checks.
        boolean movesCursor = stageKey.equals(wf.getCurrentStageKey());
        if (movesCursor) {
            List<WorkflowStageState> joinRetires = joinWouldRetire(all, stage);
            requireNonHumanMayClose(joinRetires, actorType,
                    "retired by the parallel-group join when " + stageKey + " is recorded");
            requireRoutedOwnerClosesOnlyItsStage(routedQueue, actor, stageKey, joinRetires,
                    "recording it would also retire, through its parallel-group join,");
            // ...and the lifecycle-completion door (see advance): recording the last open cursor
            // stage takes the instance to COMPLETED, retiring every stage still open behind it.
            List<WorkflowStageState> stranded = strandedByCompletion(all, stage);
            requireNonHumanMayClose(stranded, actorType,
                    "left open for good by completing the lifecycle at " + stageKey);
            requireRoutedOwnerClosesOnlyItsStage(routedQueue, actor, stageKey, stranded,
                    "recording it would end the lifecycle and leave open for good");
        }
        requireRoutedOwnerIsNotMaker(routedQueue, actor, applicationReference, stage);
        Instant now = Instant.now();
        if (stage.getEnteredAt() == null) {
            stage.setEnteredAt(now);
            armSla(stage, now);
        }
        stage.setStatus("COMPLETE");
        stage.setCompletionBasis(BASIS_MANUAL);
        stage.setCompletedAt(now);
        stage.setCompletedBy(actor);
        stage.setCompletedByType(actorType);
        stage.setNote(note);
        if (stage.getSlaDueAt() != null && now.isAfter(stage.getSlaDueAt())) {
            stage.setSlaBreached(true);
        }
        stages.save(stage);
        closeStageRows(applicationReference, stageKey, "COMPLETED", actor, "WORKFLOW_STAGE_RECORDED", BASIS_MANUAL);

        // If recording the currentStage, advance the cursor through the SAME parallel-aware
        // helper advance() uses, so a join policy is honoured rather than the old single-stage
        // next-pending. For a linear pack (no parallelGroup) this is byte-identical to the
        // previous "first PENDING after this stage, else complete the instance" behaviour.
        if (movesCursor) {
            // Re-read after the save, as before this change: the checks above ran on the
            // pre-mutation list; the cursor helper counts the just-completed stage as closed.
            all = stages.findByInstanceIdOrderByOrdinalAsc(wf.getId());
            EnterResult entered = advanceCursorAfterComplete(all, stage, wf, now, applicationReference,
                    actor, actorType);
            if (entered.instanceCompleted()) {
                wf.setStatus("COMPLETED");
                wf.setCompletedAt(now);
            }
            rollupSlaBreach(wf);
            instances.save(wf);
        }

        WorkflowTransition tx = new WorkflowTransition();
        tx.setInstanceId(wf.getId());
        tx.setFromStageKey(stageKey);
        tx.setToStageKey(wf.getCurrentStageKey());
        tx.setKind("RECORDED");
        tx.setActor(actor);
        tx.setActorType(actorType);
        tx.setNote(note);
        transitions.save(tx);

        // ATTRIBUTION (defect fixed): this stamped audit.engine() — actor "engine", actorType
        // SYSTEM — for EVERY recorded stage, including one a named human recorded, while the
        // WorkflowTransition row and the stage's completedByType persisted the real actorType in
        // the SAME transaction. One act, two contradictory records, and the audit trail — the one
        // an examiner reads — held the false one. The stamp now follows the type those rows carry.
        Map<String, Object> recDetail = new LinkedHashMap<>();
        recDetail.put("stageKey", stageKey);
        recDetail.put("actorType", actorType);
        if (routedQueue != null) {
            recDetail.put("routedOwnerQueue", routedQueue);   // admitted as the stage's routed owner
        }
        stampActed(actorType, actor, "WORKFLOW_STAGE_RECORDED", applicationReference,
                "Recorded " + stageKey + " by " + actorType
                        + (routedQueue == null ? "" : " (routed owner, queue " + routedQueue + ")"),
                recDetail);
        return wf;
    }

    // =============================================================== approval gates (committee / DoA)

    /**
     * What the engine knows about ONE multi-actor approval gate. {@code armed} distinguishes
     * "this stage carries no gate" from "it carries one that is not yet satisfied" — a caller must
     * never have to read that from a zero.
     */
    public record GateView(String applicationReference, String stageKey, String stageStatus,
                           String instanceStatus, boolean armed, int quorum, int approvals,
                           int dissents, boolean satisfied, String excludedActor, Long entryStamp,
                           Instant slaDueAt, boolean slaBreached, String blockedReason,
                           List<WorkflowApproval> recordedApprovals, String approvalAction,
                           Integer approvalMinQuorum, String lastConvener) {
    }

    /**
     * Arm (or re-arm, idempotently) a multi-actor approval gate on an existing stage of an existing
     * instance. This is how a committee / DoA ladder is CONVENED: the quorum and the proposer
     * exclusion are per-deal facts (amount x grade x deviation, resolved by the DoA matrix), so they
     * arrive here rather than being read off the lifecycle template.
     *
     * <p>From this point the committee IS a stage: {@code block} pauses it, {@code unblock} resumes
     * it with its votes intact, {@code send-back} voids the round and re-arms it, {@code withdraw}
     * ends it, and the SLA sweep flags it — none of that is re-implemented for committees, because
     * it is the same machinery.</p>
     *
     * <p>Lower-bar path, like {@link #record}: it does NOT enforce the ordering guard, because a deal
     * reaching its approval tier is asserted by the domain service that routed it. It only ever moves
     * the cursor FORWARD onto the gate, never backwards over a lifecycle that has passed it.</p>
     */
    public GateView openApprovalGate(String applicationReference, String stageKey, int quorum,
                                     String excludedActor, String note, String actor) {
        return writeTx(applicationReference, actor, null,
                () -> openApprovalGateInTx(applicationReference, stageKey, quorum, excludedActor, note, actor));
    }

    private GateView openApprovalGateInTx(String applicationReference, String stageKey, int quorum,
                                          String excludedActor, String note, String actor) {
        if (quorum < 1) {
            throw ApiException.badRequest("An approval gate needs a quorum of at least 1 (got " + quorum + ")");
        }
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named actor (X-Actor header) is required to open an approval gate");
        }
        String openedByType = actorTypes.derive(actor);
        // Convening a committee moves the lifecycle onto its approval stage, so it is a
        // WORKFLOW_ADVANCE act like any other; it was accepted from any principal, blank included.
        // Deliberately WITHOUT the routed-owner door requireMayAdvance opens on advance/record:
        // convening is the ROUTER's act, not the stage owner's.
        requireRole(openedByType, actor, ProtectedAction.WORKFLOW_ADVANCE, stageKey);
        WorkflowInstance wf = require(applicationReference);
        if (!"ACTIVE".equals(wf.getStatus())) {
            throw ApiException.conflict("Workflow is " + wf.getStatus()
                    + " — an approval gate can only be opened on an ACTIVE instance");
        }
        WorkflowStageState stage = requireStage(wf, stageKey);
        if ("COMPLETE".equals(stage.getStatus()) || "SKIPPED".equals(stage.getStatus())) {
            throw ApiException.conflict("Stage " + stageKey + " is already " + stage.getStatus()
                    + " — an approval gate cannot be opened on a closed stage");
        }
        if (stage.getParallelGroup() != null) {
            // Deliberate refusal, not an oversight: a satisfied sibling join RETIRES the group's
            // still-open stages as SKIPPED, which would close an approval gate without its quorum.
            // Refusing the combination is honest; silently allowing it would ship a gate that a
            // sibling can walk through.
            throw ApiException.badRequest("Stage " + stageKey + " belongs to parallel group '"
                    + stage.getParallelGroup() + "' — a satisfied sibling join would SKIP it and retire"
                    + " the approval gate without its quorum, so a gate may not be opened there");
        }
        if (stage.getApprovalMinQuorum() != null && quorum < stage.getApprovalMinQuorum()) {
            // Theme T: the stage's declared minimum (a Sharia board needs at least two scholars) binds every convener.
            throw ApiException.conflict("Stage " + stageKey + " declares a minimum quorum of "
                    + stage.getApprovalMinQuorum() + " — a gate cannot be opened on it at quorum " + quorum);
        }
        String excluded = blankToNull(excludedActor);
        boolean alreadyArmed = stage.getApprovalQuorum() != null;
        // A gate whose stage is PENDING or has no entry stamp needs ENTERING, even on identical
        // terms — that is precisely the state a send-back leaves behind (approvalQuorum survives,
        // the round is voided with enteredAt). Short-circuiting it as "already armed" would arm a
        // committee that can never vote: recordApproval requires IN_PROGRESS, so the deal would sit
        // convened-but-mute with no way forward.
        boolean needsEntry = "PENDING".equals(stage.getStatus()) || stage.getEnteredAt() == null;
        if (alreadyArmed) {
            boolean sameTerms = stage.getApprovalQuorum() == quorum
                    && java.util.Objects.equals(stage.getApprovalExcludedActor(), excluded);
            if (sameTerms && !needsEntry) {
                return gateView(wf, stage);     // idempotent re-open — the same gate is already armed
            }
            // Terms may be corrected only while the round is empty. Changing a quorum (or who is
            // excluded) after a vote has been cast would let a caller move the bar it is already
            // being measured against — in BOTH directions: lowering it would mint a quorum that was
            // never reached, raising it would void one that was.
            if (!gateApprovals(stage).isEmpty()) {
                throw ApiException.conflict("Approval gate " + stageKey + " already has "
                        + gateApprovals(stage).size() + " recorded approval(s) at quorum "
                        + stage.getApprovalQuorum() + " — its terms cannot be changed mid-round");
            }
            // An empty LIVE round may be corrected — by the principal who convened it, and nobody
            // else. Otherwise anyone could re-arm a convened committee at a lower quorum or with
            // the proposer's exclusion removed before the first vote. A round a send-back voided
            // (needsEntry) is a fresh convening, which any authorised principal may perform.
            if (!needsEntry) {
                String convener = lastConvener(wf, stageKey);
                if (convener != null && !convener.equalsIgnoreCase(actor)) {
                    throw ApiException.forbiddenAutonomy("Approval gate " + stageKey
                            + " was convened by '" + convener + "' — only its convener may change its"
                            + " terms (quorum " + stage.getApprovalQuorum() + " -> " + quorum + ")");
                }
            }
        }

        Instant now = Instant.now();
        stage.setApprovalQuorum(quorum);
        stage.setApprovalExcludedActor(excluded);
        boolean entered = false;
        if ("PENDING".equals(stage.getStatus())) {
            stage.setStatus("IN_PROGRESS");
            entered = true;
        }
        if (stage.getEnteredAt() == null) {
            // The entry stamp is what scopes the round; the gate's SLA clock starts with it.
            stage.setEnteredAt(now);
            armSla(stage, now);
        }
        stages.save(stage);

        if (entered && stage.getOrdinal() > cursorOrdinal(wf)) {
            // FORWARD only. Convening the committee is the lifecycle arriving at this stage; it must
            // never rewind a cursor that has already gone past it.
            wf.setCurrentStageKey(stageKey);
            instances.save(wf);
        }

        WorkflowTransition tx = new WorkflowTransition();
        tx.setInstanceId(wf.getId());
        tx.setFromStageKey(stageKey);
        tx.setToStageKey(stageKey);
        tx.setKind("GATE_OPENED");
        tx.setActor(actor);
        tx.setActorType(openedByType);
        tx.setNote(note == null || note.isBlank()
                ? "Approval gate opened on " + stageKey + " — quorum " + quorum : note);
        transitions.save(tx);

        stampActed(openedByType, actor, "WORKFLOW_APPROVAL_GATE_OPENED", applicationReference,
                "Approval gate opened on " + stageKey + " — quorum " + quorum
                        + (excluded == null ? "" : ", proposer '" + excluded + "' excluded from voting"),
                Map.of("stageKey", stageKey, "quorum", quorum,
                        "excludedActor", excluded == null ? "" : excluded));
        if (entered) {
            fireStageEntryHook(applicationReference, stage, actor);
        }
        return gateView(wf, stage);
    }

    /**
     * Record ONE named actor's approval (or dissent) on an armed gate. Every governance decision on
     * this path is the engine's, not the caller's:
     * <ul>
     *   <li>actorType is {@link ActorTypeResolver}'s reading of the principal — the single
     *       server-side authority — and the humanGate / autonomy=D guards are applied to it, so an
     *       AI or SYSTEM principal is refused on a human-gated committee exactly as it is on any
     *       other human-gated stage;</li>
     *   <li>whether a vote COUNTS is derived from the canonical outcome enum here, never declared
     *       by the body (see {@link #isApprovingOutcome});</li>
     *   <li>SoD — the excluded proposer is refused, and the uniqueness of
     *       {@code (instance, stage, entryStamp, approver)} is what stops a second vote;</li>
     *   <li>quorum is evaluated by the SAME {@link JoinPolicy} the parallel-group join uses.</li>
     * </ul>
     * On satisfaction the stage COMPLETES and the cursor advances through the same helper the human
     * {@link #advance} path uses.
     */
    public GateView recordApproval(String applicationReference, String stageKey, String outcome,
                                   String approverRole, String rationale, List<String> conditions,
                                   String note, String actor) {
        return recordApproval(applicationReference, stageKey, outcome, approverRole, rationale, conditions, note,
                actor, null);
    }

    /**
     * {@link #recordApproval} with Theme T's {@code onBehalfOf} (T1a). On a stage declared {@code SHARIA_BOARD_VOTE}
     * the vote is taken ONLY from a SERVICE principal named on {@code helix.workflow.sharia-vote.recorders}
     * (decision-service, which ran the Sharia review's own checks first), on behalf of the named scholar; every check
     * after that reads the scholar. Anyone else voting there directly (a scholar, an unlisted service, an AI agent) is
     * 403 {@code SHARIA_VOTE_THROUGH_DECISION_ONLY} and nothing is written. On every other stage {@code onBehalfOf} is
     * 400 {@code ON_BEHALF_NOT_ACCEPTED} (a service never casts a committee vote) and the path is byte-identical.
     * The scholar is pinned before the transaction opens (#302), so the role and step-up reads replay the pin.
     */
    public GateView recordApproval(String applicationReference, String stageKey, String outcome,
                                   String approverRole, String rationale, List<String> conditions,
                                   String note, String actor, String onBehalfOf) {
        String pinned = onBehalfOf != null && !onBehalfOf.isBlank() ? onBehalfOf.strip() : actor;
        return writeTx(applicationReference, pinned, null, () -> recordApprovalInTx(applicationReference, stageKey,
                outcome, approverRole, rationale, conditions, note, actor, onBehalfOf));
    }

    /** The cached facility-type vocabulary, read only for a Sharia stage's {@code when} (Theme T, T1b). */
    @Autowired(required = false)
    private com.helix.common.facility.FacilityTypeResolver facilityTypes;

    /** {@code helix.workflow.sharia-vote.recorders}: the SERVICE principals that may record a Sharia vote (T1a). */
    private java.util.Set<String> shariaVoteRecorders = java.util.Set.of("system.decision-service");

    @Autowired
    void setShariaVoteRecorders(@Value("${helix.workflow.sharia-vote.recorders:system.decision-service}") String csv) {
        java.util.Set<String> out = new java.util.LinkedHashSet<>();
        if (csv != null) {
            for (String s : csv.split(",")) if (!s.isBlank()) out.add(s.strip().toLowerCase(Locale.ROOT));
        }
        this.shariaVoteRecorders = java.util.Set.copyOf(out);
    }

    private GateView recordApprovalInTx(String applicationReference, String stageKey, String outcome,
                                        String approverRole, String rationale, List<String> conditions,
                                        String note, String actor, String onBehalfOf) {
        if (outcome == null || outcome.isBlank()) {
            throw ApiException.badRequest("An outcome is required to record an approval");
        }
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy(
                    "A named actor (X-Actor header) is required to record an approval");
        }
        WorkflowInstance wf = require(applicationReference);
        if (!"ACTIVE".equals(wf.getStatus())) {
            throw ApiException.conflict("Workflow is " + wf.getStatus()
                    + " — no approval can be recorded on it");
        }
        WorkflowStageState stage = requireStage(wf, stageKey);
        if (stage.getApprovalQuorum() == null) {
            throw ApiException.badRequest("Stage " + stageKey
                    + " carries no approval gate — open one before recording approvals");
        }
        if (!"IN_PROGRESS".equals(stage.getStatus())) {
            throw ApiException.conflict("Approval gate " + stageKey + " is " + stage.getStatus()
                    + ("BLOCKED".equals(stage.getStatus()) && stage.getBlockedReason() != null
                        ? " (" + stage.getBlockedReason() + ")" : "")
                    + " — no approval can be recorded on it");
        }
        if (stage.getEnteredAt() == null) {
            throw ApiException.conflict("Approval gate " + stageKey
                    + " has no entry stamp — it was never entered, so there is no round to vote in");
        }
        // Validate the OUTCOME before the identity checks, so a malformed request is a 400 whoever
        // sends it, rather than being reported as an SoD violation it is not.
        boolean approving = isApprovingOutcome(outcome);

        String actorType = actorTypes.derive(actor);
        // Theme T (T1a): a stage declared SHARIA_BOARD_VOTE takes its vote ONLY through decision-service's Sharia
        // review (the listed SERVICE recorder), on behalf of a named scholar; from here on `actor` / `actorType` are
        // the scholar's. Checked BEFORE the humanGate / autonomy-D checks, which would otherwise refuse the SERVICE
        // recorder first with a generic 403. Every other stage is byte-identical, and takes no onBehalfOf.
        String recordedBy = null;
        if (voteAction(stage) == ProtectedAction.SHARIA_BOARD_VOTE) {
            String caller = actor.strip();
            if (!shariaVoteRecorders.contains(caller.toLowerCase(Locale.ROOT))
                    || actorTypes.kindOf(caller) != com.helix.common.actor.PrincipalKind.SERVICE) {
                throw ApiException.forbiddenAutonomy("SHARIA_VOTE_THROUGH_DECISION_ONLY: stage " + stageKey
                        + " is the Sharia board's, and a Sharia opinion is recorded only through the Sharia review "
                        + "(POST /decision/api/sharia/" + applicationReference + "/opinions), which checks the scholar, "
                        + "the RM of record, the convener and the round first. '" + caller + "' cannot vote on the "
                        + "workflow gate directly; nothing was recorded");
            }
            if (onBehalfOf == null || onBehalfOf.isBlank()) {
                throw ApiException.badRequest("onBehalfOf is required: a Sharia board vote is recorded on behalf of "
                        + "the named scholar who gave it");
            }
            recordedBy = caller;
            actor = onBehalfOf.strip();
            actorType = actorTypes.derive(actor);
            if (!"HUMAN".equals(actorType)) {
                throw ApiException.forbiddenAutonomy("A Sharia board vote is a named scholar's act, and '" + actor
                        + "' is not a person (" + actorType + "); nothing was recorded");
            }
        } else if (onBehalfOf != null && !onBehalfOf.isBlank()) {
            throw ApiException.badRequest("ON_BEHALF_NOT_ACCEPTED: stage " + stageKey + " takes a vote only from the "
                    + "person who casts it; onBehalfOf is accepted only on a stage declared SHARIA_BOARD_VOTE");
        }
        if (stage.isHumanGate() && !"HUMAN".equals(actorType)) {
            throw ApiException.forbiddenAutonomy("Stage " + stageKey
                    + " is human-gated — an approval must be recorded by a HUMAN, got " + actorType);
        }
        if ("D".equalsIgnoreCase(stage.getAutonomy()) && !"HUMAN".equals(actorType)) {
            throw ApiException.forbiddenAutonomy("Stage " + stageKey
                    + " has autonomy=D (decision gate) — an approval must be recorded by a HUMAN, got "
                    + actorType);
        }
        // AUTHORIZATION. A vote completes the approval stage once quorum is met, so it must come
        // from a principal the directory holds in a sanctioning role. It ran no role check at all,
        // so a compliance officer or a name the directory does not hold counted toward quorum.
        // Whether the holder's rank meets THIS deal's required authority stays decision-service's
        // call (it re-checks every approver before it finalises a credit decision).
        // Theme T: a stage that DECLARES its vote action (approval.action) is voted under that action instead, so a
        // credit-committee member cannot vote on the Sharia board and a Sharia scholar cannot vote on the committee.
        requireRole(actorType, actor, voteAction(stage), stageKey);
        String excluded = stage.getApprovalExcludedActor();
        if (excluded != null && excluded.equalsIgnoreCase(actor)) {
            throw ApiException.forbiddenAutonomy("'" + excluded
                    + "' proposed this approval gate and cannot also approve it");
        }
        long entryStamp = stage.getEnteredAt().toEpochMilli();
        for (WorkflowApproval a : gateApprovals(stage)) {
            if (actor.equalsIgnoreCase(a.getApprover())) {
                throw ApiException.forbiddenAutonomy("'" + actor
                        + "' has already recorded an approval on gate " + stageKey);
            }
        }
        // THE VOTE THAT MEETS THE QUORUM CLOSES THE STAGE, and when the gate is the cursor stage that
        // close moves the lifecycle — possibly to COMPLETED, retiring every stage still open behind
        // the cursor (convening the gate moved the cursor forward without closing them). A non-HUMAN
        // principal may vote on an ordinary (non-humanGate, non-D) gate, so the same autonomy
        // contract advance()/record() apply is checked HERE, before the vote is persisted, rather
        // than left to the advanceCursorAfterComplete backstop (which would roll the vote back with a
        // 403 only after it had been written).
        if (!"HUMAN".equals(actorType) && stageKey.equals(wf.getCurrentStageKey())) {
            int neededNow = Math.max(1, stage.getApprovalQuorum());
            int approvingNow = (int) approvingCount(gateApprovals(stage)) + (approving ? 1 : 0);
            if (JoinPolicy.satisfied("QUORUM:" + neededNow, approvingNow, neededNow)) {
                List<WorkflowStageState> allNow = stages.findByInstanceIdOrderByOrdinalAsc(wf.getId());
                requireNonHumanMayClose(joinWouldRetire(allNow, stage), actorType,
                        "retired by the parallel-group join when this vote satisfies gate " + stageKey);
                requireNonHumanMayClose(strandedByCompletion(allNow, stage), actorType,
                        "left open for good by completing the lifecycle when this vote satisfies gate "
                                + stageKey);
            }
        }

        WorkflowApproval appr = new WorkflowApproval();
        appr.setInstanceId(wf.getId());
        appr.setStageKey(stageKey);
        appr.setEntryStamp(entryStamp);
        appr.setApprover(actor);
        appr.setApproverType(actorType);
        appr.setApproverRole(blankToNull(approverRole));
        appr.setOutcome(outcome.trim().toUpperCase(Locale.ROOT));
        appr.setApproving(approving);
        appr.setRationale(rationale);
        appr.setConditions(conditions == null ? List.of() : conditions);
        appr.setRecordedBy(recordedBy);
        approvals.save(appr);

        int needed = Math.max(1, stage.getApprovalQuorum());
        List<WorkflowApproval> round = gateApprovals(stage);
        int approvalCount = (int) approvingCount(round);
        boolean satisfied = JoinPolicy.satisfied("QUORUM:" + needed, approvalCount, needed);
        Instant now = Instant.now();

        WorkflowTransition tx = new WorkflowTransition();
        tx.setInstanceId(wf.getId());
        tx.setFromStageKey(stageKey);
        tx.setToStageKey(stageKey);
        tx.setKind("APPROVAL_RECORDED");
        tx.setActor(actor);
        tx.setActorType(actorType);
        tx.setNote((approving ? "Approval " : "Dissent ") + appr.getOutcome() + " (" + approvalCount
                + " of " + needed + ")" + (note == null || note.isBlank() ? "" : " — " + note));
        transitions.save(tx);
        Map<String, Object> recordedDetail = Map.of("stageKey", stageKey, "outcome", appr.getOutcome(),
                "approving", approving, "approvals", approvalCount, "quorum", needed);
        if (recordedBy != null) {
            recordedDetail = new java.util.LinkedHashMap<>(recordedDetail);
            recordedDetail.put("recordedBy", recordedBy);
        }
        stampActed(actorType, actor, "WORKFLOW_APPROVAL_RECORDED", applicationReference,
                appr.getOutcome() + " recorded on gate " + stageKey + " by " + actor
                        + (recordedBy == null ? "" : " (recorded by " + recordedBy + ")")
                        + " — " + approvalCount + " of " + needed + " approval(s)",
                recordedDetail);

        if (satisfied) {
            stage.setStatus("COMPLETE");
            stage.setCompletedAt(now);
            stage.setCompletedBy(actor);
            stage.setCompletedByType(actorType);
            stage.setNote("Approval gate satisfied — " + approvalCount + " of " + needed + " approval(s)");
            stage.setCompletionBasis(BASIS_GATE);
            if (stage.getSlaDueAt() != null && now.isAfter(stage.getSlaDueAt())) {
                stage.setSlaBreached(true);
            }
            stages.save(stage);
            closeStageRows(applicationReference, stageKey, "COMPLETED", actor,
                    "WORKFLOW_APPROVAL_QUORUM_MET", BASIS_GATE);

            WorkflowStageState next = null;
            boolean instanceCompleted = false;
            // Same rule as record(..): only the CURSOR stage moves the cursor. A gate completed
            // while the lifecycle sits further back must not drag the cursor forward over the
            // stages in between.
            if (stageKey.equals(wf.getCurrentStageKey())) {
                List<WorkflowStageState> all = stages.findByInstanceIdOrderByOrdinalAsc(wf.getId());
                // A gate never sits in a parallel group (openApprovalGate refuses it), so no join can
                // retire a sibling here, and the lifecycle-completion door was checked before the
                // vote was persisted (above); the helper re-checks both anyway, as for every caller.
                EnterResult entered = advanceCursorAfterComplete(all, stage, wf, now,
                        applicationReference, actor, actorType);
                next = entered.next();
                instanceCompleted = entered.instanceCompleted();
                if (instanceCompleted) {
                    wf.setStatus("COMPLETED");
                    wf.setCompletedAt(now);
                }
            }
            rollupSlaBreach(wf);
            instances.save(wf);

            WorkflowTransition done = new WorkflowTransition();
            done.setInstanceId(wf.getId());
            done.setFromStageKey(stageKey);
            done.setToStageKey(next == null ? (instanceCompleted ? null : wf.getCurrentStageKey())
                    : next.getStageKey());
            done.setKind(instanceCompleted ? "COMPLETED" : "APPROVAL_SATISFIED");
            done.setActor(actor);
            done.setActorType(actorType);
            done.setNote("Quorum " + needed + " met by " + approvalCount + " approval(s)");
            transitions.save(done);
            stampActed(actorType, actor, "WORKFLOW_APPROVAL_QUORUM_MET", applicationReference,
                    "Approval gate " + stageKey + " satisfied — " + approvalCount + " of " + needed
                            + " approval(s); entered " + (next == null ? "(unchanged)" : next.getStageKey()),
                    Map.of("stageKey", stageKey, "approvals", approvalCount, "quorum", needed,
                            "nextStageKey", next == null ? "" : next.getStageKey()));
        }
        return gateView(wf, stage);
    }

    /** Read-only view of one gate (and of a stage that carries none — {@code armed} says which). */
    @Transactional(readOnly = true)
    public GateView approvalGate(String applicationReference, String stageKey) {
        WorkflowInstance wf = require(applicationReference);
        return gateView(wf, requireStage(wf, stageKey));
    }

    /** Every approval ever recorded on this gate, superseded rounds included (append-only). */
    @Transactional(readOnly = true)
    public List<WorkflowApproval> approvalHistory(String applicationReference, String stageKey) {
        WorkflowInstance wf = require(applicationReference);
        return approvals.findByInstanceIdAndStageKeyOrderByIdAsc(
                wf.getId(), requireStage(wf, stageKey).getStageKey());
    }

    // =============================================================== block / unblock

    /**
     * Pause a stage. Role-gated by {@link ProtectedAction#WORKFLOW_ADVANCE} for a HUMAN principal,
     * exactly like {@link #advance}: blocking the cursor stage stops the deal as surely as refusing to
     * advance it, and blocking an approval gate stops the committee voting. It used to ask nobody —
     * a COMPLIANCE-only officer, or a name the directory does not hold, who is 403 on advance, could
     * block a deal's approval gate, and (asking no directory) could do so during an outage. A named
     * actor is required too; a blank X-Actor derives SYSTEM, which no lifecycle-moving path accepts
     * as an identity.
     */
    public WorkflowStageState block(String applicationReference, String stageKey,
                                     String reason, String actor) {
        return actorTx(actor, () -> blockInTx(applicationReference, stageKey, reason, actor));
    }

    private WorkflowStageState blockInTx(String applicationReference, String stageKey,
                                         String reason, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named actor (X-Actor) is required to block a workflow stage");
        }
        WorkflowInstance wf = require(applicationReference);
        WorkflowStageState s = stages.findByInstanceIdAndStageKey(wf.getId(), stageKey)
                .orElseThrow(() -> ApiException.badRequest("Stage '" + stageKey + "' not on this workflow"));
        String blockedByType = actorTypes.derive(actor);
        requireRole(blockedByType, actor, ProtectedAction.WORKFLOW_ADVANCE, stageKey);
        if ("COMPLETE".equals(s.getStatus()) || "SKIPPED".equals(s.getStatus())) {
            throw ApiException.conflict("Cannot block a " + s.getStatus() + " stage");
        }
        s.setStatus("BLOCKED");
        s.setBlockedReason(reason);
        stages.save(s);
        WorkflowTransition tx = new WorkflowTransition();
        tx.setInstanceId(wf.getId());
        tx.setFromStageKey(stageKey);
        tx.setToStageKey(stageKey);
        tx.setKind("BLOCKED");
        tx.setActor(actor);
        tx.setActorType(blockedByType);
        tx.setNote(reason);
        transitions.save(tx);
        // Same contradiction record() carried: audit.human(..) regardless of the actorType on the
        // transition row written in this transaction, passing the literal "system" as the HUMAN.
        stampActed(blockedByType, actor, "WORKFLOW_STAGE_BLOCKED", applicationReference,
                "Blocked " + stageKey + " — " + reason, Map.of("stageKey", stageKey));
        return s;
    }

    /** Resume a BLOCKED stage. The same named-actor + {@code WORKFLOW_ADVANCE} gate as {@link #block}. */
    public WorkflowStageState unblock(String applicationReference, String stageKey, String actor) {
        return actorTx(actor, () -> unblockInTx(applicationReference, stageKey, actor));
    }

    private WorkflowStageState unblockInTx(String applicationReference, String stageKey, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named actor (X-Actor) is required to unblock a workflow stage");
        }
        WorkflowInstance wf = require(applicationReference);
        WorkflowStageState s = stages.findByInstanceIdAndStageKey(wf.getId(), stageKey)
                .orElseThrow(() -> ApiException.badRequest("Stage '" + stageKey + "' not on this workflow"));
        String unblockedByType = actorTypes.derive(actor);
        requireRole(unblockedByType, actor, ProtectedAction.WORKFLOW_ADVANCE, stageKey);
        if (!"BLOCKED".equals(s.getStatus())) {
            throw ApiException.conflict("Stage is not BLOCKED");
        }
        // An armed approval gate that had already been ENTERED resumes IN_PROGRESS even when the
        // cursor has moved elsewhere: dropping it back to PENDING would leave a convened committee
        // unable to vote for the rest of the deal's life (recordApproval requires IN_PROGRESS), with
        // no way back short of a send-back. Additive — inert for every stage with no gate.
        boolean resumeGate = s.getApprovalQuorum() != null && s.getEnteredAt() != null;
        s.setStatus(stageKey.equals(wf.getCurrentStageKey()) || resumeGate ? "IN_PROGRESS" : "PENDING");
        s.setBlockedReason(null);
        stages.save(s);
        WorkflowTransition tx = new WorkflowTransition();
        tx.setInstanceId(wf.getId());
        tx.setFromStageKey(stageKey);
        tx.setToStageKey(stageKey);
        tx.setKind("UNBLOCKED");
        tx.setActor(actor);
        tx.setActorType(unblockedByType);
        transitions.save(tx);
        stampActed(unblockedByType, actor, "WORKFLOW_STAGE_UNBLOCKED", applicationReference,
                "Unblocked " + stageKey, Map.of("stageKey", stageKey));
        return s;
    }

    // =============================================================== send-back / withdraw (append-only)

    /**
     * ADDITIVE, append-only: re-arm the workflow to a prior stage. The target stage
     * returns to IN_PROGRESS and every stage strictly after it is reset to PENDING
     * (so any downstream {@code humanGate} must be re-satisfied). History is never
     * deleted — a SENT_BACK transition row is appended and the earlier transitions
     * remain. Backward-compatible: existing packs never call this path.
     *
     * <p><b>Who, and on what.</b> Role-gated by {@link ProtectedAction#WORKFLOW_ADVANCE} for a HUMAN
     * principal, like {@link #advance}: rewinding a deal re-opens every stage after the target and
     * voids an approval round, which is routing the deal. And only an ACTIVE instance can be sent
     * back (409 otherwise). This used to set the instance ACTIVE unconditionally, so a send-back was
     * also a RESURRECTION: a WITHDRAWN (or COMPLETED, or LAPSED) lifecycle — terminal by its own
     * contract — came back to life at the target stage, on the say-so of a principal the directory
     * would refuse an advance.</p>
     */
    public WorkflowInstance sendBack(String applicationReference, String toStageKey, String note, String actor) {
        return sendBack(applicationReference, toStageKey, note, null, actor);
    }

    /** As above, with a governed RETURN_REASON code the caller already validated (Theme K; null = none). */
    public WorkflowInstance sendBack(String applicationReference, String toStageKey, String note, String reasonCode,
                                     String actor) {
        return writeTx(applicationReference, actor, null,
                () -> sendBackInTx(applicationReference, toStageKey, note, reasonCode, actor));
    }

    private WorkflowInstance sendBackInTx(String applicationReference, String toStageKey, String note,
                                          String reasonCode, String actor) {
        if (toStageKey == null || toStageKey.isBlank()) {
            throw ApiException.badRequest("toStageKey is required to send a workflow back");
        }
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named actor (X-Actor) is required to send a workflow back");
        }
        WorkflowInstance wf = require(applicationReference);
        String sentBackByType = actorTypes.derive(actor);
        requireRole(sentBackByType, actor, ProtectedAction.WORKFLOW_ADVANCE, toStageKey);
        if (!"ACTIVE".equals(wf.getStatus())) {
            throw ApiException.conflict("Workflow is " + wf.getStatus()
                    + " — only an ACTIVE instance can be sent back (a terminal lifecycle is not re-opened)");
        }
        List<WorkflowStageState> all = stages.findByInstanceIdOrderByOrdinalAsc(wf.getId());
        WorkflowStageState target = null;
        for (WorkflowStageState s : all) {
            if (s.getStageKey().equals(toStageKey)) { target = s; break; }
        }
        if (target == null) {
            throw ApiException.badRequest("Stage '" + toStageKey + "' is not part of this workflow");
        }
        // Send-back must go BACKWARDS: the target must sit strictly before the current frontier,
        // never at/ahead of it (that would jump the lifecycle forward past still-PENDING gates).
        int frontier = -1;
        for (WorkflowStageState s : all) {
            if (s.getStageKey().equals(wf.getCurrentStageKey())) { frontier = s.getOrdinal(); break; }
        }
        if (frontier < 0) {
            for (WorkflowStageState s : all) {
                if ("COMPLETE".equals(s.getStatus()) || "IN_PROGRESS".equals(s.getStatus())) {
                    frontier = Math.max(frontier, s.getOrdinal());
                }
            }
        }
        if (target.getOrdinal() >= frontier) {
            throw ApiException.conflict("Send-back must target a stage strictly before the current stage ("
                    + wf.getCurrentStageKey() + ") — cannot jump forward to " + toStageKey);
        }
        String from = wf.getCurrentStageKey();
        Instant now = Instant.now();
        for (WorkflowStageState s : all) {
            if (s.getOrdinal() >= target.getOrdinal()) {
                // A re-armed stage's open entry row is withdrawn (the evidence path's rearm does the same);
                // re-entering the target mints a fresh one below.
                closeStageRows(applicationReference, s.getStageKey(), "WITHDRAWN", actor, "WORKFLOW_SENT_BACK",
                        "SENT_BACK");
            }
            if (s.getOrdinal() == target.getOrdinal()) {
                s.setStatus("IN_PROGRESS");
                s.setEnteredAt(now);
                armSla(s, now);
                s.setCompletedAt(null);
                s.setCompletedBy(null);
                s.setCompletedByType(null);
                s.setBlockedReason(null);
                s.setSlaBreached(false);
                clearEvidence(s, now);
                stages.save(s);
            } else if (s.getOrdinal() > target.getOrdinal()
                    && ("COMPLETE".equals(s.getStatus()) || "SKIPPED".equals(s.getStatus())
                        || "BLOCKED".equals(s.getStatus()) || "IN_PROGRESS".equals(s.getStatus()))) {
                // Re-arm the humanGate: the downstream work must be redone.
                s.setStatus("PENDING");
                s.setEnteredAt(null);
                s.setCompletedAt(null);
                s.setCompletedBy(null);
                s.setCompletedByType(null);
                s.setSlaDueAt(null);
                s.setSlaBasis(null);
                s.setSlaBreached(false);
                s.setBlockedReason(null);
                clearEvidence(s, now);
                stages.save(s);
            }
        }
        // The instance is ACTIVE (checked above), so its status is left alone: the old unconditional
        // setStatus("ACTIVE") / setCompletedAt(null) here is what re-opened terminal lifecycles.
        wf.setCurrentStageKey(toStageKey);
        instances.save(wf);

        WorkflowTransition tx = new WorkflowTransition();
        tx.setInstanceId(wf.getId());
        tx.setFromStageKey(from);
        tx.setToStageKey(toStageKey);
        tx.setKind("SENT_BACK");
        tx.setActor(actor);
        // Was hard-coded "HUMAN" (with a matching audit.human) for whoever held X-Actor — true for
        // the named humans that drive rework, false for a system principal, and asserted either
        // way. Derived (above, before the role gate), like every other actorType in this engine.
        tx.setActorType(sentBackByType);
        tx.setNote(note);
        transitions.save(tx);

        stampActed(sentBackByType, actor, "WORKFLOW_SENT_BACK", applicationReference,
                "Sent back from " + from + " to " + toStageKey + (reasonCode == null ? "" : " (" + reasonCode + ")"),
                reasonCode == null ? Map.of("from", from == null ? "" : from, "toStageKey", toStageKey)
                        : Map.of("from", from == null ? "" : from, "toStageKey", toStageKey, "reasonCode", reasonCode));
        fireStageEntryHook(applicationReference, target, actor);
        return wf;
    }

    /**
     * ADDITIVE, append-only: withdraw (cancel) an in-flight instance — the Workflow Tracker's process-level
     * "Withdraw case". Terminal; the transition history is preserved, and the application's own status is not
     * touched. (The DEAL's withdrawal is origination's PATCH, which reaches this engine as APPLICATION_WITHDRAWN
     * evidence re-fetched from origination — {@link EvidenceService} — and never calls this method.)
     *
     * <p>Who may withdraw, checked in this order, and every check BEFORE anything is written:</p>
     * <ol>
     *   <li>a named actor (403);</li>
     *   <li>a named PERSON: a SYSTEM or AI principal is 403 {@code forbiddenAutonomy}, as origination refuses one a deal
     *       withdrawal. No service calls this endpoint, so a system principal here is only a name typed into
     *       {@code X-Actor} (unauthenticated under {@code helix.security.mode=none}); exempting it would let anyone
     *       step around the owner rule below by sending {@code X-Actor: system.anything}. This closes, for withdraw,
     *       the system-principal residue {@link #requireMayAdvance} documents;</li>
     *   <li>{@link ProtectedAction#WORKFLOW_ADVANCE}: ending a deal is at least as consequential as moving it one stage
     *       (it once needed nothing but a non-blank X-Actor, so a name the directory does not hold could withdraw);</li>
     *   <li>an ACTIVE instance (409);</li>
     *   <li>the owner rule ({@link WithdrawOwnerGuard}: {@code helix.workflow.withdraw.owner-only}, default ON — owner
     *       decision 2026-12-03): only the deal's owning RM, the counterparty's RM of record. An absent or departed RM
     *       is handled by an RM head REASSIGNING the counterparty, never by widening who withdraws.</li>
     * </ol>
     *
     * <p><b>No HTTP call inside the transaction.</b> Checks 1-4 run first, outside it (the principal's directory
     * answers pinned, so they ask nothing twice); then the owner is read from origination and counterparty-service,
     * still outside; only then does the one write transaction open, re-running 1-4 against the instance as it then
     * stands (an evidence withdrawal in between is a 409, never a second WITHDRAWN).</p>
     */
    public WorkflowInstance withdraw(String applicationReference, String note, String actor) {
        requireNamedWithdrawer(actor);
        DirectoryPin.Pin pin = pinActor(actor);
        java.util.function.Supplier<WorkflowInstance> body = () -> {
            requireMayWithdraw(require(applicationReference), actor);
            WithdrawOwnerGuard.Verdict verdict = withdrawOwner.require(applicationReference, actor);
            return actorTx(actor, () -> withdrawInTx(applicationReference, note, actor, verdict));
        };
        return pin == null ? body.get() : DirectoryPin.pinned(pin, body);
    }

    private static void requireNamedWithdrawer(String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named actor (X-Actor) is required to withdraw a workflow");
        }
    }

    /** Checks 2-4 of {@link #withdraw} (no write, no HTTP but the pinned directory); returns the derived actorType. */
    private String requireMayWithdraw(WorkflowInstance wf, String actor) {
        String withdrawnByType = actorTypes.derive(actor);
        if (!"HUMAN".equals(withdrawnByType)) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as %s %s principal: withdrawing a case's workflow is "
                    + "a named person's act%s — a deal's own withdrawal reaches the workflow as origination's "
                    + "APPLICATION_WITHDRAWN evidence, never through this endpoint").formatted(actor,
                    "AI".equals(withdrawnByType) ? "an" : "a", withdrawnByType,
                    withdrawOwner.ownerOnly() ? ", its owning RM's (owner-only)" : ""));
        }
        requireRole(withdrawnByType, actor, ProtectedAction.WORKFLOW_ADVANCE, wf.getCurrentStageKey());
        if (!"ACTIVE".equals(wf.getStatus())) {
            throw ApiException.conflict("Workflow is " + wf.getStatus() + " — only an ACTIVE instance can be withdrawn");
        }
        return withdrawnByType;
    }

    private WorkflowInstance withdrawInTx(String applicationReference, String note, String actor,
                                          WithdrawOwnerGuard.Verdict verdict) {
        requireNamedWithdrawer(actor);
        WorkflowInstance wf = require(applicationReference);
        String withdrawnByType = requireMayWithdraw(wf, actor);
        Instant now = Instant.now();
        wf.setStatus("WITHDRAWN");
        wf.setCompletedAt(now);
        instances.save(wf);
        closeStageRows(applicationReference, null, "WITHDRAWN", actor, "WORKFLOW_WITHDRAWN", null);
        WorkflowTransition tx = new WorkflowTransition();
        tx.setInstanceId(wf.getId());
        tx.setFromStageKey(wf.getCurrentStageKey());
        tx.setToStageKey(null);
        tx.setKind("WITHDRAWN");
        tx.setActor(actor);
        tx.setActorType(withdrawnByType);
        tx.setNote(note);
        transitions.save(tx);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("stageKey", wf.getCurrentStageKey() == null ? "" : wf.getCurrentStageKey());
        // How the withdrawer was admitted (OWNER / OVERRIDE_ROLE / WORKFLOW_ADVANCE with owner-only off), and the
        // owning RM read before the transaction — the trail names whose deal it was when it ended.
        detail.put("withdrawAuthority", verdict.basis().name());
        if (verdict.owner() != null) detail.put("owningRm", verdict.owner());
        stampActed(withdrawnByType, actor, "WORKFLOW_WITHDRAWN", applicationReference,
                "Withdrew workflow at " + wf.getCurrentStageKey(), detail);
        return wf;
    }

    // =============================================================== reads

    @Transactional(readOnly = true)
    public WorkflowInstance require(String applicationReference) {
        return instances.findByApplicationReference(applicationReference)
                .orElseThrow(() -> ApiException.notFound("No workflow instance for " + applicationReference));
    }

    @Transactional(readOnly = true)
    public Map<String, Object> view(String applicationReference) {
        WorkflowInstance wf = require(applicationReference);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("instance", wf);
        List<WorkflowStageState> all = stages.findByInstanceIdOrderByOrdinalAsc(wf.getId());
        out.put("stages", all);
        out.put("transitions", transitions.findByInstanceIdOrderByIdAsc(wf.getId()));
        out.put("tracking", tracking(wf, all));
        return out;
    }

    /**
     * Whether the tracker FOLLOWS the deal's domain evidence, its stage SLA and its owner verdict
     * (LIFECYCLE-PLAN §5.11), computed here, once; readers (the case view, the case header) only quote it.
     * {@code followsEvidence} needs at least one recorded act AND no stage before the cursor still open.
     */
    Map<String, Object> tracking(WorkflowInstance wf, List<WorkflowStageState> all) {
        WorkflowStageState cursor = null;
        for (WorkflowStageState s : all) {
            if (s.getStageKey().equals(wf.getCurrentStageKey())) cursor = s;
        }
        WorkflowStageState gap = null;
        if (cursor != null) {
            for (WorkflowStageState s : all) {
                if (s.getOrdinal() >= cursor.getOrdinal()) break;
                if ("PENDING".equals(s.getStatus()) || "IN_PROGRESS".equals(s.getStatus())
                        || "BLOCKED".equals(s.getStatus())) { gap = s; break; }
            }
        }
        boolean anyAct = wf.getLastEvidenceAct() != null;
        boolean follows = anyAct && gap == null;
        String gapStageKey = null;
        String gapReason = null;
        if (!follows) {
            if (!anyAct) {
                gapStageKey = cursor == null ? null : cursor.getStageKey();
                gapReason = "no domain act has been recorded for this deal yet, so the tracker does not follow it";
            } else {
                gapStageKey = gap.getStageKey();
                gapReason = "the tracker waits at " + gap.getStageKey() + ": no completion is recorded for it, while"
                        + " the deal's latest act is " + wf.getLastEvidenceAct();
            }
        } else if (cursor != null && SLA_GAP.equals(cursor.getSlaBasis())) {
            gapStageKey = cursor.getStageKey();
            gapReason = "the tracker waits at " + cursor.getStageKey() + ": no completion is recorded for it, while"
                    + " the deal's latest act is " + wf.getLastEvidenceAct();
            follows = false;
        }
        Map<String, Object> t = new LinkedHashMap<>();
        t.put("followsEvidence", follows);
        t.put("gapStageKey", gapStageKey);
        t.put("gapReason", gapReason);
        t.put("lastEvidenceAct", wf.getLastEvidenceAct());
        t.put("lastEvidenceAt", wf.getLastEvidenceAt());
        t.put("catchUpMode", evidenceCatchUpMode);
        Map<String, Object> sla = new LinkedHashMap<>();
        if (!"ACTIVE".equals(wf.getStatus())) {
            // An ended lifecycle has no live stage clock: no due date, never breached, whatever the cursor says.
            sla.put("stageKey", cursor == null ? null : cursor.getStageKey());
            sla.put("lifecycleRole", cursor == null ? null : cursor.getLifecycleRole());
            sla.put("slaBasis", "CLOSED");
            sla.put("reason", "the lifecycle is " + wf.getStatus());
            sla.put("slaDueAt", null);
            sla.put("slaBreached", false);
            sla.put("dueAt", null);
            sla.put("breached", false);
        } else if (cursor != null) {
            sla.put("stageKey", cursor.getStageKey());
            sla.put("lifecycleRole", cursor.getLifecycleRole());
            sla.put("enteredAt", cursor.getEnteredAt());
            sla.put("slaHours", cursor.getSlaHours());
            sla.put("slaDueAt", cursor.getSlaDueAt());
            sla.put("slaBreached", cursor.isSlaBreached());
            sla.put("slaBasis", cursor.getSlaBasis() != null ? cursor.getSlaBasis()
                    : cursor.getSlaHours() <= 0 ? SLA_NONE : SLA_DECLARED);
        }
        t.put("stageSla", sla);
        Map<String, Object> gate = null;
        if (cursor != null && cursor.getApprovalQuorum() != null) {
            List<WorkflowApproval> round = gateApprovals(cursor);
            gate = new LinkedHashMap<>();
            gate.put("mode", "COMMITTEE");
            gate.put("quorum", Math.max(1, cursor.getApprovalQuorum()));
            long approving = approvingCount(round);
            gate.put("votesCast", round.size());
            gate.put("approvals", approving);
            gate.put("dissents", round.size() - approving);
        }
        List<WorkItem> items = workItems == null ? List.of() : workItems.forDeal(wf.getApplicationReference());
        t.put("owner", OwnerVerdict.compute(wf, cursor, items, follows, gapReason, gate));
        return t;
    }

    @Transactional(readOnly = true)
    public List<WorkflowInstance> activeInstances() {
        return instances.findByStatusOrderByIdDesc("ACTIVE");
    }

    @Transactional(readOnly = true)
    public List<Map<String, Object>> slaBreaches() {
        List<WorkflowStageState> breached = new ArrayList<>(stages
                .findBySlaDueAtBeforeAndStatusIn(Instant.now(), List.of("IN_PROGRESS", "PENDING", "BLOCKED")));
        // Also include closed stages where we already flagged a breach.
        for (WorkflowStageState s : stages.findByStatus("COMPLETE")) {
            if (s.isSlaBreached()) breached.add(s);
        }
        List<Map<String, Object>> out = new ArrayList<>();
        for (WorkflowStageState s : breached) {
            WorkflowInstance wf = instances.findById(s.getInstanceId()).orElse(null);
            if (wf == null) continue;
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("applicationReference", wf.getApplicationReference());
            row.put("jurisdiction", wf.getJurisdiction());
            row.put("segment", wf.getSegment());
            row.put("stageKey", s.getStageKey());
            row.put("label", s.getLabel());
            row.put("status", s.getStatus());
            row.put("slaDueAt", s.getSlaDueAt());
            row.put("slaHours", s.getSlaHours());
            row.put("enteredAt", s.getEnteredAt());
            row.put("humanGate", s.isHumanGate());
            out.add(row);
        }
        return out;
    }

    // =============================================================== SLA sweep

    /** G1: the cross-instance mutex of the two scheduled sweeps below (see {@link com.helix.common.db.ClusterLock}). */
    private com.helix.common.db.ClusterLock clusterLock;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    void setClusterLock(com.helix.common.db.ClusterLock clusterLock) {
        this.clusterLock = clusterLock;
    }

    /** Theme J: the SLA notices (about-to-breach, breach, escalating reminders); absent only in a slice. */
    private SlaNoticeService slaNotices;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    void setSlaNotices(SlaNoticeService slaNotices) {
        this.slaNotices = slaNotices;
    }

    /**
     * Scheduled sweep — flags stages past their slaDueAt and rolls up to the instance, then (Theme J) sends the SLA
     * notices the open clocks owe. Not transactional itself: the flagging runs in its own short transaction and the
     * notice pass outside it (it reads the masters first, then enqueues each notice in its own).
     */
    @Scheduled(cron = "${helix.workflow.sla-sweep-cron:0 */5 * * * *}")
    public void slaSweep() {
        try {
            // G1: one instance sweeps per tick on PostgreSQL (the others skip it); in-JVM try-lock on SQLite.
            if (clusterLock == null) slaSweepWithNotices(null, null);
            else clusterLock.runIfFree("workflow.sla-sweep", () -> slaSweepWithNotices(null, null));
        } catch (Exception e) {
            // Never let the sweep crash the scheduler — but never drop the failure silently either.
            org.slf4j.LoggerFactory.getLogger(WorkflowEngine.class)
                    .warn("scheduled SLA sweep failed ({}) — the next tick retries", e.getMessage());
        }
    }

    /** The flagging pass and its count, as before (callers that read only {@code flagged}). */
    public int slaSweepNow() {
        Object f = slaSweepWithNotices(null, null).get("flagged");
        return f instanceof Number n ? n.intValue() : 0;
    }

    /**
     * The SLA sweep: the flagging pass at the real clock (a short transaction), then the notice pass. {@code asOf}
     * (with {@code subjectRef}) evaluates ONLY the notice pass at another instant for one subject — the test / ops
     * "what does this clock owe at T" — and never flags a stage. Never throws on the notice pass.
     */
    public Map<String, Object> slaSweepWithNotices(Instant asOf, String subjectRef) {
        Map<String, Object> out = new LinkedHashMap<>();
        if (asOf == null) {
            Integer flagged = txTemplate.execute(s -> flagOverdueStages());
            out.put("flagged", flagged == null ? 0 : flagged);
        } else {
            out.put("flagged", 0);
        }
        if (slaNotices != null && !org.springframework.transaction.support.TransactionSynchronizationManager
                .isActualTransactionActive()) {
            try {
                out.put("notices", slaNotices.sweep(asOf == null ? Instant.now() : asOf, subjectRef, asOf != null));
            } catch (RuntimeException e) {
                log.warn("SLA notice pass failed ({}) — the flags stand; the next sweep retries the notices",
                        e.getMessage());
                out.put("notices", Map.of("failed", e.getMessage() == null ? "error" : e.getMessage()));
            }
        }
        return out;
    }

    private int flagOverdueStages() {
        Instant cutoff = Instant.now();
        List<WorkflowStageState> overdue = stages.findBySlaDueAtBeforeAndStatusIn(
                cutoff, List.of("IN_PROGRESS", "PENDING", "BLOCKED"));
        int flagged = 0;
        Map<Long, Boolean> activeById = new java.util.HashMap<>();
        for (WorkflowStageState s : overdue) {
            // An ended lifecycle (WITHDRAWN / DECLINED / COMPLETED) has no live stage clock: never breached.
            boolean active = activeById.computeIfAbsent(s.getInstanceId(), id -> instances.findById(id)
                    .map(w -> "ACTIVE".equals(w.getStatus())).orElse(false));
            if (!active) continue;
            if (!s.isSlaBreached()) {
                s.setSlaBreached(true);
                stages.save(s);
                WorkflowInstance wf = instances.findById(s.getInstanceId()).orElse(null);
                if (wf != null && !wf.isSlaBreached()) {
                    wf.setSlaBreached(true);
                    instances.save(wf);
                    audit.engine("WORKFLOW_SLA_BREACHED", "WorkflowInstance",
                            wf.getApplicationReference(),
                            "Stage " + s.getStageKey() + " breached SLA",
                            Map.of("stageKey", s.getStageKey(), "slaHours", s.getSlaHours()));
                }
                flagged++;
            }
        }
        return flagged;
    }

    // =============================================================== auto-movement sweep

    /**
     * Scheduled generalized case movement — config-driven, condition-based auto-advance /
     * auto-lapse. A strict no-op unless a stage / work-item explicitly declared an auto key,
     * so it never touches a lifecycle that did not opt in. Wrapped so it can never crash the
     * scheduler (mirrors {@link #slaSweep()}).
     */
    @Scheduled(cron = "${helix.workflow.auto-movement.sweep-cron:0 */5 * * * *}")
    public void autoMovementSweep() {
        if (!autoMovementEnabled) return;
        try {
            if (clusterLock == null) autoMovementSweepNow();
            else clusterLock.runIfFree("workflow.auto-movement-sweep", this::autoMovementSweepNow);
        } catch (Exception e) {
            // Never let the sweep crash the scheduler.
        }
    }

    /**
     * Run one auto-movement pass and return the number of cases moved (advanced + lapsed
     * instances + lapsed work-items). Each candidate is handled in its OWN short transaction
     * (see {@link #txTemplate}) inside a try/catch, so a single bad item is skipped rather than
     * aborting the whole sweep — the same resilience posture as {@link #slaSweep()}.
     *
     * <p>Governed guarantees:
     * <ul>
     *   <li>Only stages / items that EXPLICITLY declared an auto key are eligible — everything
     *       else is byte-identical to before this feature existed.</li>
     *   <li>A human-gated ({@code humanGate=true}) or decision-gate ({@code autonomy=D}) stage is
     *       NEVER auto-advanced — a named human still owns that transition — and an ordinary stage
     *       is not auto-advanced either when doing so would satisfy a join that RETIRES such a
     *       stage as a sibling.</li>
     *   <li>Every movement appends a WorkflowTransition / WorkItemEvent and stamps an audit event
     *       with actorType SYSTEM (actor {@code system.auto-movement}).</li>
     * </ul>
     */
    public int autoMovementSweepNow() {
        if (!autoMovementEnabled) return 0;
        Instant now = Instant.now();
        int moved = 0;

        // 1. Stage-driven auto-advance / auto-lapse on ACTIVE instances (one move per instance
        //    per pass — repeated passes progress a lifecycle further, exactly like the SLA sweep).
        //    An auto-advance can ENTER a queue-keyed stage (minting its row through the pool / OOO masters):
        //    for such an instance the masters are read once per pass, OUTSIDE every per-instance transaction,
        //    and that transaction runs pinned to them (no HTTP call while the one connection is held).
        Map<String, List<WorkflowMasterClient.MasterRecordDto>> sweepMasters = null;
        boolean sweepMastersRead = false;
        for (WorkflowInstance snap : instances.findByStatusOrderByIdDesc("ACTIVE")) {
            Long id = snap.getId();
            try {
                boolean mayEnter = masters != null && autoAdvanceMayEnterAQueue(id, now);
                if (mayEnter && !sweepMastersRead) {
                    sweepMasters = masterSnapshot(true);
                    sweepMastersRead = true;
                }
                Integer r = pinnedMasters(mayEnter ? sweepMasters : null,
                        () -> txTemplate.execute(status -> applyStageAutoMovement(id, now)));
                if (r != null) moved += r;
            } catch (Exception e) {
                log.warn("auto-movement sweep skipped instance id {} ({})", id, e.getMessage());
            }
        }

        // 2. Work-item auto-lapse (each in its own short transaction on the WorkItemService bean).
        if (workItems != null) {
            for (WorkItem wiSnap : workItems.autoLapseCandidates()) {
                String ref = wiSnap.getTaskRef();
                try {
                    if (workItems.autoLapse(ref, now)) moved++;
                } catch (Exception e) {
                    log.warn("auto-movement sweep skipped work-item {} ({})", ref, e.getMessage());
                }
            }
        }
        return moved;
    }

    /**
     * Read OUTSIDE the sweep's transaction: whether an auto-advance on this instance is due now and its
     * lifecycle declares any queue-keyed stage (so the advance may enter one and read the masters).
     */
    private boolean autoAdvanceMayEnterAQueue(Long instanceId, Instant now) {
        List<WorkflowStageState> all = stages.findByInstanceIdOrderByOrdinalAsc(instanceId);
        if (!anyQueue(all)) return false;
        return all.stream().anyMatch(s -> "IN_PROGRESS".equals(s.getStatus()) && s.getEnteredAt() != null
                && s.getAutoAdvanceAfterHours() != null
                && now.isAfter(s.getEnteredAt().plusSeconds(s.getAutoAdvanceAfterHours() * 3600L)));
    }

    /**
     * Apply at most one stage-driven auto-movement to a single instance, inside a short
     * transaction. Returns 1 if the instance was moved (advanced or lapsed), else 0.
     */
    private int applyStageAutoMovement(Long instanceId, Instant now) {
        WorkflowInstance wf = instances.findById(instanceId).orElse(null);
        if (wf == null || !"ACTIVE".equals(wf.getStatus())) return 0;
        List<WorkflowStageState> all = stages.findByInstanceIdOrderByOrdinalAsc(wf.getId());
        for (WorkflowStageState s : all) {
            if (!"IN_PROGRESS".equals(s.getStatus()) || s.getEnteredAt() == null) continue;
            // Auto-lapse takes priority — it is a terminal expiry of the whole request.
            if (s.getAutoLapseAfterHours() != null
                    && now.isAfter(s.getEnteredAt().plusSeconds(s.getAutoLapseAfterHours() * 3600L))) {
                autoLapseInstance(wf, s, now);
                return 1;
            }
            // Auto-advance — but NEVER over a human gate / decision gate.
            if (s.getAutoAdvanceAfterHours() != null
                    && now.isAfter(s.getEnteredAt().plusSeconds(s.getAutoAdvanceAfterHours() * 3600L))) {
                if (s.isHumanGate() || "D".equalsIgnoreCase(s.getAutonomy()) || approvalGateOpen(s)) {
                    // THIRD TWIN. A dwell timer must not do what a single human caller cannot: close
                    // a committee that has not reached quorum. (Auto-LAPSE above is deliberately NOT
                    // gated — a request whose committee never convened in time SHOULD expire; that
                    // ends the instance, it does not manufacture an approval.)
                    log.debug("auto-advance declined for {}/{} — human/decision/approval gate owns it",
                            wf.getApplicationReference(), s.getStageKey());
                    continue;   // a human still owns this transition
                }
                // FOURTH TWIN. The stage itself is ordinary, but auto-advancing it can satisfy an
                // ANY/QUORUM join that RETIRES its still-open siblings — and a sibling that is
                // humanGate / autonomy=D must not be closed by the SYSTEM sweep that way either.
                if (!closableOnlyByHuman(joinWouldRetire(all, s), "SYSTEM").isEmpty()) {
                    log.debug("auto-advance declined for {}/{} — its join would retire a human-owned sibling",
                            wf.getApplicationReference(), s.getStageKey());
                    continue;
                }
                // FIFTH TWIN. ...nor when it is the last open step and auto-advancing it would take
                // the lifecycle to COMPLETED with a humanGate / autonomy=D stage still open behind it.
                if (!closableOnlyByHuman(strandedByCompletion(all, s), "SYSTEM").isEmpty()) {
                    log.debug("auto-advance declined for {}/{} — it would complete the lifecycle over an"
                            + " open human-owned stage", wf.getApplicationReference(), s.getStageKey());
                    continue;
                }
                autoAdvanceStage(wf, all, s, now);
                return 1;
            }
        }
        return 0;
    }

    /** Lapse the whole instance to the stage's declared terminal status (default {@code LAPSED}). */
    private void autoLapseInstance(WorkflowInstance wf, WorkflowStageState stage, Instant now) {
        String toStatus = (stage.getAutoLapseToStatus() == null || stage.getAutoLapseToStatus().isBlank())
                ? "LAPSED" : stage.getAutoLapseToStatus().trim().toUpperCase(Locale.ROOT);
        wf.setStatus(toStatus);
        wf.setCompletedAt(now);
        instances.save(wf);
        closeStageRows(wf.getApplicationReference(), null, "WITHDRAWN", "system.auto-movement",
                "WORKFLOW_AUTO_LAPSED", BASIS_SWEEP);
        WorkflowTransition tx = new WorkflowTransition();
        tx.setInstanceId(wf.getId());
        tx.setFromStageKey(stage.getStageKey());
        tx.setToStageKey(null);
        tx.setKind("AUTO_LAPSED");
        tx.setActor("system.auto-movement");
        tx.setActorType("SYSTEM");
        tx.setNote("Auto-lapsed to " + toStatus + " after " + stage.getAutoLapseAfterHours()
                + "h in stage " + stage.getStageKey());
        transitions.save(tx);
        audit.engine("WORKFLOW_AUTO_LAPSED", "WorkflowInstance", wf.getApplicationReference(),
                "Auto-lapsed to " + toStatus + " from stage " + stage.getStageKey(),
                Map.of("stageKey", stage.getStageKey(), "toStatus", toStatus,
                        "autoLapseAfterHours", stage.getAutoLapseAfterHours()));
    }

    /**
     * Complete the current IN_PROGRESS stage as SYSTEM and enter the next, reusing the same
     * parallel-group-aware cursor helper the human {@link #advance} path uses. Appends an
     * AUTO_ADVANCED transition and an engine audit event.
     */
    private void autoAdvanceStage(WorkflowInstance wf, List<WorkflowStageState> all,
                                  WorkflowStageState target, Instant now) {
        target.setStatus("COMPLETE");
        target.setCompletedAt(now);
        target.setCompletedBy("system.auto-movement");
        target.setCompletedByType("SYSTEM");
        target.setNote("Auto-advanced after " + target.getAutoAdvanceAfterHours() + "h dwell");
        target.setCompletionBasis(BASIS_SWEEP);
        if (target.getSlaDueAt() != null && now.isAfter(target.getSlaDueAt())) {
            target.setSlaBreached(true);
        }
        stages.save(target);
        closeStageRows(wf.getApplicationReference(), target.getStageKey(), "COMPLETED", "system.auto-movement",
                "WORKFLOW_AUTO_ADVANCED", BASIS_SWEEP);

        EnterResult entered = advanceCursorAfterComplete(all, target, wf, now,
                wf.getApplicationReference(), "system.auto-movement", "SYSTEM");
        WorkflowStageState next = entered.next();
        if (entered.instanceCompleted()) {
            wf.setStatus("COMPLETED");
            wf.setCompletedAt(now);
        }
        rollupSlaBreach(wf);
        instances.save(wf);

        WorkflowTransition tx = new WorkflowTransition();
        tx.setInstanceId(wf.getId());
        tx.setFromStageKey(target.getStageKey());
        tx.setToStageKey(next == null ? (entered.instanceCompleted() ? null : wf.getCurrentStageKey())
                : next.getStageKey());
        tx.setKind(entered.instanceCompleted() ? "AUTO_COMPLETED" : "AUTO_ADVANCED");
        tx.setActor("system.auto-movement");
        tx.setActorType("SYSTEM");
        tx.setNote("Auto-advanced from " + target.getStageKey());
        transitions.save(tx);

        audit.engine("WORKFLOW_AUTO_ADVANCED", "WorkflowInstance", wf.getApplicationReference(),
                "Stage " + target.getStageKey() + " auto-advanced; entered "
                        + (next == null ? "(end)" : next.getStageKey()),
                Map.of("stageKey", target.getStageKey(),
                        "nextStageKey", next == null ? "" : next.getStageKey(),
                        "autoAdvanceAfterHours", target.getAutoAdvanceAfterHours()));
    }

    // =============================================================== helpers

    /** Outcome of advancing the cursor after a stage completes. */
    private record EnterResult(WorkflowStageState next, boolean instanceCompleted) {
    }

    /**
     * Parallel-group-aware cursor advance. When the completed {@code target} has no
     * {@code parallelGroup} (every existing pack), this is exactly the original
     * behaviour: enter the first PENDING stage after {@code target}, else complete
     * the instance. When {@code target} belongs to a parallel group, the cursor only
     * moves past the group once the group's {@link #joinPolicy} is satisfied;
     * otherwise it points at a still-open sibling and the instance stays ACTIVE.
     */
    private EnterResult advanceCursorAfterComplete(List<WorkflowStageState> all, WorkflowStageState target,
                                                   WorkflowInstance wf, Instant now,
                                                   String applicationReference, String actor,
                                                   String actorType) {
        int fromOrdinal = target.getOrdinal();
        if (target.getParallelGroup() != null) {
            List<WorkflowStageState> group = groupOf(all, target);
            int maxOrdinal = target.getOrdinal();
            for (WorkflowStageState s : group) {
                maxOrdinal = Math.max(maxOrdinal, s.getOrdinal());
            }
            int completed = 0;
            for (WorkflowStageState s : group) {
                if ("COMPLETE".equals(s.getStatus()) || "SKIPPED".equals(s.getStatus())) completed++;
            }
            String policy = joinPolicyOf(target, group);
            if (!JoinPolicy.satisfied(policy, completed, group.size())) {
                // Group not yet satisfied — keep the cursor on a still-open sibling.
                WorkflowStageState openSibling = group.stream()
                        .filter(s -> "IN_PROGRESS".equals(s.getStatus())).findFirst().orElse(null);
                wf.setCurrentStageKey(openSibling != null ? openSibling.getStageKey() : target.getStageKey());
                return new EnterResult(null, false);
            }
            // BACKSTOP for every caller, present and future: each public path already refused this
            // before mutating anything (advance, record, the sweep), so this only fires if a new
            // caller forgets — and then the caller's transaction rolls back rather than a non-HUMAN
            // principal retiring a humanGate / autonomy=D sibling.
            List<WorkflowStageState> retiring = new ArrayList<>();
            for (WorkflowStageState s : group) {
                if (!"COMPLETE".equals(s.getStatus()) && !"SKIPPED".equals(s.getStatus())) retiring.add(s);
            }
            requireNonHumanMayClose(retiring, actorType,
                    "retired by the parallel-group join when " + target.getStageKey() + " completed");
            // Join satisfied (ANY / QUORUM) — retire any still-open siblings so an SLA sweep
            // never flags a passed stage and a later advance() cannot re-complete the group.
            for (WorkflowStageState s : group) {
                if (!"COMPLETE".equals(s.getStatus()) && !"SKIPPED".equals(s.getStatus())) {
                    s.setStatus("SKIPPED");
                    s.setCompletedAt(now);
                    s.setCompletionBasis(BASIS_JOIN);
                    s.setNote("Join " + policy + " satisfied by sibling(s) — stage skipped");
                    stages.save(s);
                    closeStageRows(applicationReference, s.getStageKey(), "WITHDRAWN", actor,
                            "WORKFLOW_JOIN_RETIRED", BASIS_JOIN);
                }
            }
            fromOrdinal = maxOrdinal;
        }
        // AN OPEN APPROVAL GATE IS NOT SKIPPED OVER. Convening a committee moves the cursor onto its
        // stage but leaves earlier stages open; completing one of those later used to look for the
        // first PENDING stage only, step past the IN_PROGRESS gate, enter the stage beyond it (firing
        // its entry hook) and let the lifecycle walk to COMPLETED while the committee was still
        // voting. The cursor now stops on an open gate it would otherwise pass.
        WorkflowStageState next = null;
        for (WorkflowStageState s : all) {
            if (s.getOrdinal() <= fromOrdinal) continue;
            if (isOpenGate(s) && s != target) {
                wf.setCurrentStageKey(s.getStageKey());
                return new EnterResult(s, false);
            }
            if ("PENDING".equals(s.getStatus())) { next = s; break; }
        }
        if (next != null) {
            next.setStatus("IN_PROGRESS");
            next.setEnteredAt(now);
            armSla(next, now);
            stages.save(next);
            wf.setCurrentStageKey(next.getStageKey());
            coEnterParallelSiblings(all, next, now);
            fireStageEntryHook(applicationReference, next, actor);
            return new EnterResult(next, false);
        }
        // ...and an instance does not COMPLETE while any approval gate on it is still open.
        for (WorkflowStageState s : all) {
            if (isOpenGate(s) && s != target) {
                wf.setCurrentStageKey(s.getStageKey());
                return new EnterResult(s, false);
            }
        }
        // BACKSTOP for the lifecycle-completion door, as above for the join: every public path
        // refused this before mutating (strandedByCompletion); a caller that forgets is rolled back
        // here rather than letting a non-HUMAN principal end the lifecycle over an open humanGate /
        // autonomy=D stage. (recordApproval checks it before persisting the quorum-meeting vote; were
        // that check ever lost, this throw rolls the vote back with the rest of the transaction.)
        List<WorkflowStageState> stranded = new ArrayList<>();
        for (WorkflowStageState s : all) {
            if (!isTerminal(s) && !sameStage(s, target)) stranded.add(s);
        }
        requireNonHumanMayClose(stranded, actorType,
                "left open for good by completing the lifecycle at " + target.getStageKey());
        return new EnterResult(null, true);
    }

    /** An armed approval gate whose round is live (entered, not closed). */
    private static boolean isOpenGate(WorkflowStageState s) {
        return s.getApprovalQuorum() != null && s.getEnteredAt() != null
                && ("IN_PROGRESS".equals(s.getStatus()) || "BLOCKED".equals(s.getStatus()));
    }

    // ---- who may CLOSE a stage (the autonomy contract, on every path) ----

    private static boolean isTerminal(WorkflowStageState s) {
        return "COMPLETE".equals(s.getStatus()) || "SKIPPED".equals(s.getStatus());
    }

    private static boolean sameStage(WorkflowStageState a, WorkflowStageState b) {
        return a == b || (a.getId() != null && a.getId().equals(b.getId()));
    }

    /** Every stage of {@code target}'s parallel group (target included); empty when it has none. */
    private static List<WorkflowStageState> groupOf(List<WorkflowStageState> all, WorkflowStageState target) {
        List<WorkflowStageState> group = new ArrayList<>();
        if (target.getParallelGroup() == null) return group;
        for (WorkflowStageState s : all) {
            if (target.getParallelGroup().equals(s.getParallelGroup())) group.add(s);
        }
        return group;
    }

    /** The join policy in force for {@code target}'s group — its own, else the first a sibling declares, else ALL. */
    private static String joinPolicyOf(WorkflowStageState target, List<WorkflowStageState> group) {
        if (target.getJoinPolicy() != null) return target.getJoinPolicy();
        return group.stream().map(WorkflowStageState::getJoinPolicy)
                .filter(p -> p != null).findFirst().orElse("ALL");
    }

    /**
     * The siblings a satisfied join WOULD retire (mark SKIPPED) if {@code target} completed now —
     * computed BEFORE anything is mutated, with the same arithmetic {@link #advanceCursorAfterComplete}
     * applies after the fact. Empty when target has no group, or the join would not yet be satisfied.
     */
    private static List<WorkflowStageState> joinWouldRetire(List<WorkflowStageState> all,
                                                            WorkflowStageState target) {
        List<WorkflowStageState> group = groupOf(all, target);
        if (group.isEmpty()) return List.of();
        int completed = 0;
        for (WorkflowStageState s : group) {
            if (isTerminal(s) || sameStage(s, target)) completed++;   // target counts as completing
        }
        if (!JoinPolicy.satisfied(joinPolicyOf(target, group), completed, group.size())) return List.of();
        List<WorkflowStageState> out = new ArrayList<>();
        for (WorkflowStageState s : group) {
            if (!isTerminal(s) && !sameStage(s, target)) out.add(s);
        }
        return out;
    }

    /**
     * Whether completing {@code target} now would take the instance to COMPLETED — the arithmetic
     * {@link #advanceCursorAfterComplete} applies after the fact, evaluated BEFORE anything is
     * mutated: a parallel group's join must be satisfied, no stage after the group (or after target)
     * may still be PENDING, and no other approval gate may be open anywhere on the instance.
     */
    private static boolean completingEndsLifecycle(List<WorkflowStageState> all, WorkflowStageState target) {
        int fromOrdinal = target.getOrdinal();
        List<WorkflowStageState> group = groupOf(all, target);
        if (!group.isEmpty()) {
            int completed = 0;
            for (WorkflowStageState s : group) {
                fromOrdinal = Math.max(fromOrdinal, s.getOrdinal());
                if (isTerminal(s) || sameStage(s, target)) completed++;
            }
            if (!JoinPolicy.satisfied(joinPolicyOf(target, group), completed, group.size())) return false;
        }
        for (WorkflowStageState s : all) {
            if (sameStage(s, target)) continue;
            if (isOpenGate(s)) return false;
            if (s.getOrdinal() > fromOrdinal && "PENDING".equals(s.getStatus())) return false;
        }
        return true;
    }

    /**
     * The stages that completing {@code target} would leave open FOR GOOD, because it would end the
     * lifecycle: every non-terminal stage other than target. Empty when it would not end it. (On
     * {@link #advance} this also lists the carried / join-retired stages, which are about to be
     * SKIPPED rather than left open — harmless, because for a non-HUMAN principal those were already
     * refused if they were humanGate / autonomy=D, and that is the only filter applied to this list.)
     */
    private static List<WorkflowStageState> strandedByCompletion(List<WorkflowStageState> all,
                                                                 WorkflowStageState target) {
        if (!completingEndsLifecycle(all, target)) return List.of();
        List<WorkflowStageState> out = new ArrayList<>();
        for (WorkflowStageState s : all) {
            if (!isTerminal(s) && !sameStage(s, target)) out.add(s);
        }
        return out;
    }

    /**
     * The stages in {@code closing} that this actorType may NOT close: for a non-HUMAN principal,
     * every {@code humanGate} or {@code autonomy=D} stage; for a HUMAN, none.
     */
    private static List<WorkflowStageState> closableOnlyByHuman(List<WorkflowStageState> closing,
                                                                String actorType) {
        if ("HUMAN".equals(actorType)) return List.of();
        List<WorkflowStageState> out = new ArrayList<>();
        for (WorkflowStageState s : closing) {
            if (s.isHumanGate() || "D".equalsIgnoreCase(s.getAutonomy())) out.add(s);
        }
        return out;
    }

    /**
     * The autonomy contract applied to stages a transition would close AS A SIDE EFFECT — the
     * carry-SKIP in {@link #advance}, the join-retire in {@link #advanceCursorAfterComplete}, and a
     * lifecycle completion that leaves a stage open for good ({@link #strandedByCompletion}).
     * The target-stage guards already refuse a non-HUMAN on a humanGate / autonomy=D target; these
     * side doors closed such a stage with no check at all, so a SYSTEM principal, a recognised
     * AI agent, or a denied human presenting {@code system.*} could retire a decision gate it could
     * never have completed. 403 ({@code forbiddenAutonomy}) naming the stage and why.
     */
    private static void requireNonHumanMayClose(List<WorkflowStageState> closing, String actorType,
                                                String how) {
        List<WorkflowStageState> refused = closableOnlyByHuman(closing, actorType);
        if (refused.isEmpty()) return;
        WorkflowStageState s = refused.get(0);
        throw ApiException.forbiddenAutonomy("Stage " + s.getStageKey() + " is "
                + (s.isHumanGate() ? "human-gated" : "autonomy=D (decision gate)")
                + " and cannot be " + how + " by a " + actorType + " principal — a named HUMAN must"
                + " close it" + (refused.size() > 1
                        ? " (also: " + refused.subList(1, refused.size()).stream()
                                .map(WorkflowStageState::getStageKey).toList() + ")"
                        : ""));
    }

    /** Co-enter the PENDING siblings of a stage that belongs to a parallel group (no-op otherwise). */
    void coEnterParallelSiblings(List<WorkflowStageState> all, WorkflowStageState entered, Instant now) {
        if (entered.getParallelGroup() == null) return;
        for (WorkflowStageState s : all) {
            if (s.getId() != null && s.getId().equals(entered.getId())) continue;
            if (entered.getParallelGroup().equals(s.getParallelGroup()) && "PENDING".equals(s.getStatus())) {
                s.setStatus("IN_PROGRESS");
                s.setEnteredAt(now);
                armSla(s, now);
                stages.save(s);
            }
        }
    }

    /**
     * Best-effort case-management mirror: when a stage declares a {@code queueKey},
     * entering it auto-creates a WorkItem. A mirror failure must NEVER fail the
     * domain transition — every path here is wrapped in try/catch + log. The dedupe key
     * carries an entry discriminator ({@code enteredAt}), so a single entry stays
     * idempotent but a send-back RE-entry reopens a fresh task (rework) rather than
     * silently returning the stale COMPLETED mirror.
     */
    void fireStageEntryHook(String applicationReference, WorkflowStageState stage, String actor) {
        if (workItems == null || stage == null || stage.getQueueKey() == null || stage.getQueueKey().isBlank()) {
            return;
        }
        try {
            Map<String, Object> payload = new LinkedHashMap<>();
            payload.put("stageKey", stage.getStageKey());
            payload.put("stageLabel", stage.getLabel());
            payload.put("source", "WORKFLOW_STAGE_ENTRY");
            long entryStamp = stage.getEnteredAt() != null
                    ? stage.getEnteredAt().toEpochMilli() : System.currentTimeMillis();
            String dedupeKey = applicationReference + ":" + stage.getStageKey() + ":" + entryStamp;
            CreateTaskRequest req = new CreateTaskRequest(
                    "WorkflowInstance", applicationReference, "STAGE_" + stage.getStageKey(),
                    stage.getQueueKey(), null, null, stage.getSlaHours(),
                    dedupeKey, "SYSTEM", null, payload);
            workItems.create(req, actor == null ? "system" : actor);
        } catch (Exception e) {
            log.warn("stage-entry task mirror skipped for {}/{} ({})",
                    applicationReference, stage.getStageKey(), e.getMessage());
        }
    }

    // ---- lifecycle evidence helpers (LIFECYCLE-PLAN §5.5-§5.7) ----

    /** {@code completion_basis} values, one per close path (§5.6). Legacy rows stay NULL (unknown). */
    static final String BASIS_MANUAL = "MANUAL";
    static final String BASIS_GATE = "GATE";
    static final String BASIS_CARRIED = "CARRIED";
    static final String BASIS_JOIN = "JOIN";
    static final String BASIS_SWEEP = "SWEEP";
    static final String BASIS_EVIDENCED = "EVIDENCED";
    static final String BASIS_NOT_RECORDED = "NOT_RECORDED";

    /** {@code sla_basis} values (§5.7). */
    static final String SLA_DECLARED = "DECLARED";
    static final String SLA_NONE = "NO_SLA";
    static final String SLA_GAP = "GAP_BEHIND_ACT";

    /**
     * Arm a stage's SLA from {@code enteredAt}. {@code slaHours <= 0} means NO SLA: {@code slaDueAt} stays
     * null and the basis is NO_SLA, never "due now" (seeded MONITORING / ECL_PROVISIONING / RAROC_TRACKING
     * are 0, so the first MONITORING entry used to breach on arrival). The SLA sweep cannot match a null
     * due date, so a NO_SLA stage never breaches.
     */
    static void armSla(WorkflowStageState s, Instant enteredAt) {
        if (s.getSlaHours() <= 0 || enteredAt == null) {
            s.setSlaDueAt(null);
            s.setSlaBasis(SLA_NONE);
        } else {
            s.setSlaDueAt(enteredAt.plusSeconds(s.getSlaHours() * 3600L));
            s.setSlaBasis(SLA_DECLARED);
        }
    }

    /** A re-armed stage forgets the evidence that closed it, and remembers WHEN it was re-armed (staleness). */
    static void clearEvidence(WorkflowStageState s, Instant rearmedAt) {
        s.setCompletionBasis(null);
        s.setAttributedTo(null);
        s.setAttributedToKind(null);
        s.setEvidenceKind(null);
        s.setEvidenceRef(null);
        s.setEvidencedAt(null);
        s.setRearmedAt(rearmedAt);
    }

    /**
     * Close the stage's own engine-minted {@code STAGE_<key>} rows in the CALLER's transaction (graft 4);
     * {@code stageKey == null} closes every open stage row of the deal (an instance that ended). A failure
     * here rolls the caller back rather than leaving a row open beside a closed stage: it is the same DB
     * and the same transaction, so there is no partial outcome to report.
     */
    void closeStageRows(String applicationReference, String stageKey, String closeAs, String onBehalfOf,
                        String domainAct, String basis) {
        if (workItems == null) return;
        workItems.closeEngineStageRows(applicationReference, stageKey, closeAs, onBehalfOf, domainAct, basis);
    }

    // ---- approval-gate helpers (the committee's arithmetic, in ONE place) ----

    private WorkflowStageState requireStage(WorkflowInstance wf, String stageKey) {
        return stages.findByInstanceIdAndStageKey(wf.getId(), stageKey)
                .orElseThrow(() -> ApiException.badRequest(
                        "Stage '" + stageKey + "' is not part of this workflow"));
    }

    private int cursorOrdinal(WorkflowInstance wf) {
        if (wf.getCurrentStageKey() == null) return -1;
        for (WorkflowStageState s : stages.findByInstanceIdOrderByOrdinalAsc(wf.getId())) {
            if (s.getStageKey().equals(wf.getCurrentStageKey())) return s.getOrdinal();
        }
        return -1;
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s.trim();
    }

    /**
     * The approvals of the CURRENT round only (scoped by the stage's {@code enteredAt}). A stage
     * that was never entered has no round, so this is empty rather than "all approvals ever" — the
     * difference between a send-back starting from zero and a send-back inheriting a met quorum.
     */
    /** Who last convened (opened) the approval gate on this stage, from the append-only transitions. */
    private String lastConvener(WorkflowInstance wf, String stageKey) {
        String who = null;
        for (WorkflowTransition t : transitions.findByInstanceIdOrderByIdAsc(wf.getId())) {
            if ("GATE_OPENED".equals(t.getKind()) && stageKey.equals(t.getFromStageKey())) {
                who = t.getActor();
            }
        }
        return who;
    }

    private List<WorkflowApproval> gateApprovals(WorkflowStageState stage) {
        if (stage.getEnteredAt() == null) return List.of();
        return approvals.findByInstanceIdAndStageKeyAndEntryStampOrderByIdAsc(
                stage.getInstanceId(), stage.getStageKey(), stage.getEnteredAt().toEpochMilli());
    }

    private static long approvingCount(List<WorkflowApproval> round) {
        return round.stream().filter(WorkflowApproval::isApproving).count();
    }

    /**
     * Whether an approving outcome COUNTS toward quorum — derived here from the canonical shared
     * enum, never taken from the request body. A body-declared "this one counts" would be the same
     * forgery vector {@link ActorTypeResolver} closed for actorType: a caller could tally a DECLINE
     * toward a quorum it is not entitled to. An unrecognised outcome is a 400, not a silent dissent:
     * guessing in either direction mis-states a governance act.
     */
    /** The action a vote on this stage is authorised under: the declared {@code approval.action}, else COMMITTEE_VOTE. */
    static ProtectedAction voteAction(WorkflowStageState stage) {
        String declared = stage.getApprovalAction();
        if (declared == null || declared.isBlank()) return ProtectedAction.COMMITTEE_VOTE;
        try {
            ProtectedAction a = ProtectedAction.valueOf(declared);
            if (a == ProtectedAction.COMMITTEE_VOTE || a == ProtectedAction.SHARIA_BOARD_VOTE) return a;
        } catch (IllegalArgumentException ignored) {
            // fall through: an action the engine does not know is refused, never read as COMMITTEE_VOTE
        }
        throw ApiException.conflict("Stage " + stage.getStageKey() + " declares the vote action '" + declared
                + "', which this engine does not know — no vote can be recorded on it");
    }

    private static boolean isApprovingOutcome(String outcome) {
        try {
            Enums.DecisionOutcome o = Enums.DecisionOutcome.valueOf(outcome.trim().toUpperCase(Locale.ROOT));
            return o == Enums.DecisionOutcome.APPROVE || o == Enums.DecisionOutcome.CONDITIONAL_APPROVE;
        } catch (IllegalArgumentException e) {
            throw ApiException.badRequest("Unknown approval outcome: " + outcome
                    + " (expected one of " + HumanText.list(java.util.Arrays.asList(Enums.DecisionOutcome.values())) + ")");
        }
    }

    /** Quorum satisfied for this stage's current round. A stage with no gate is vacuously satisfied. */
    private boolean gateSatisfied(WorkflowStageState stage) {
        Integer q = stage.getApprovalQuorum();
        if (q == null) return true;
        int needed = Math.max(1, q);
        return JoinPolicy.satisfied("QUORUM:" + needed, (int) approvingCount(gateApprovals(stage)), needed);
    }

    /**
     * True when this stage carries an approval gate that is still OPEN — armed, not closed, and not
     * yet at quorum. Every path that would complete or skip a stage consults this; see the four call
     * sites in {@link #advance} (target + carry-skip), {@link #record} and
     * {@link #applyStageAutoMovement}. A gate that HAS reached quorum is already COMPLETE, so this
     * never blocks a legitimate transition.
     */
    boolean approvalGateOpen(WorkflowStageState stage) {
        if (stage.getApprovalQuorum() == null) return false;
        if ("COMPLETE".equals(stage.getStatus()) || "SKIPPED".equals(stage.getStatus())) return false;
        return !gateSatisfied(stage);
    }

    /** Refuse to close an open approval gate by any single-actor path. */
    private void requireApprovalQuorumMet(WorkflowStageState stage, String path) {
        if (!approvalGateOpen(stage)) return;
        throw ApiException.conflict("Stage " + stage.getStageKey()
                + " is a multi-actor approval gate — " + approvingCount(gateApprovals(stage)) + " of "
                + Math.max(1, stage.getApprovalQuorum()) + " approval(s) recorded, so it cannot be "
                + path + "; record approvals on the gate until its quorum is met");
    }

    private GateView gateView(WorkflowInstance wf, WorkflowStageState stage) {
        List<WorkflowApproval> round = gateApprovals(stage);
        boolean armed = stage.getApprovalQuorum() != null;
        int approving = (int) approvingCount(round);
        return new GateView(wf.getApplicationReference(), stage.getStageKey(), stage.getStatus(),
                wf.getStatus(), armed, armed ? Math.max(1, stage.getApprovalQuorum()) : 0,
                approving, round.size() - approving, armed && gateSatisfied(stage),
                stage.getApprovalExcludedActor(),
                stage.getEnteredAt() == null ? null : stage.getEnteredAt().toEpochMilli(),
                stage.getSlaDueAt(), stage.isSlaBreached(), stage.getBlockedReason(), round,
                stage.getApprovalAction(), stage.getApprovalMinQuorum(),
                // Theme T: on a stage that declares its vote action, who convened its gate last — the one principal
                // openApprovalGate lets change an entered, empty round's terms — so a caller can say so before the
                // click. Null on every other stage, whose view is unchanged.
                stage.getApprovalAction() == null ? null : lastConvener(wf, stage.getStageKey()));
    }

    void rollupSlaBreach(WorkflowInstance wf) {
        for (WorkflowStageState s : stages.findByInstanceIdOrderByOrdinalAsc(wf.getId())) {
            if (s.isSlaBreached()) { wf.setSlaBreached(true); return; }
        }
    }

    /**
     * Stamp an audit event under the SERVER-DERIVED actorType, so the audit row agrees with the
     * {@link WorkflowTransition} row and the stage's {@code completedByType} written in the same
     * transaction. Every site that used to choose a stamp independently of the type it persisted
     * is routed through here. {@code audit.engine} replaces the actor with the literal "engine",
     * so the SYSTEM arm carries the real principal on the detail rather than losing it.
     */
    private void stampActed(String actorType, String actor, String eventType,
                            String applicationReference, String summary,
                            Map<String, Object> detail) {
        switch (actorType) {
            case "HUMAN" -> audit.human(actor, eventType, "WorkflowInstance", applicationReference,
                    summary, detail);
            case "AI" -> audit.ai(actor, eventType, "WorkflowInstance", applicationReference,
                    summary, withPrincipal(detail, actor, true));
            default -> audit.engine(eventType, "WorkflowInstance", applicationReference,
                    summary, withPrincipal(detail, actor, false));
        }
    }

    /** Copy of {@code detail} carrying the acting principal (Map.of(..) is immutable + null-hostile). */
    private static Map<String, Object> withPrincipal(Map<String, Object> detail, String actor,
                                                     boolean aiAgent) {
        Map<String, Object> d = new LinkedHashMap<>();
        if (detail != null) d.putAll(detail);
        d.put("principal", actor == null || actor.isBlank() ? "system" : actor);
        if (aiAgent) {
            // workflow-service injects no LlmClient and calls no model on any path, so an AI
            // attribution here NEVER means "a model answered" — it means the ACTOR_ROLE directory
            // recognises this principal as an AI agent. Say so on the event, rather than leave a
            // reader to infer the stronger claim.
            d.put("aiAgentPrincipal", true);
            d.put("observedModelCall", false);
        }
        return d;
    }
}
