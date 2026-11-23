package com.helix.workflow.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.actor.PrincipalKind;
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
 *   <li>Kind gate: the caller is a SERVICE principal AND the act's owner, else 403 (stamped).</li>
 *   <li>Re-fetch the act OUTSIDE any transaction: an upstream outage is 502 with nothing changed; a ref that
 *       does not resolve to that act on this application is 409 {@code EVIDENCE_NOT_FOUND} (stamped).</li>
 *   <li>Materialise a missing instance (its own short transaction, as {@code ensureInstance} does).</li>
 *   <li>Fetch the catch-up evidence for the open stages before the act's stage, still outside any transaction.</li>
 *   <li>Apply in ONE short {@link TransactionTemplate} that re-reads the instance.</li>
 * </ol>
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
        APPLICATION_WITHDRAWN(ORIGINATION_SERVICE, null);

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

    /** One piece of re-fetched evidence: the owner's record for one stage (or for the act itself). */
    record Ev(String evidenceKind, String evidenceRef, Instant occurredAt, String attributedTo,
              String attributedToKind, String maker) {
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

    private static final Set<LifecycleRole> FETCHABLE = EnumSet.of(LifecycleRole.INTAKE, LifecycleRole.KYC_CDD,
            LifecycleRole.SPREADING, LifecycleRole.SPREAD_CONFIRM, LifecycleRole.RATING,
            LifecycleRole.CAPITAL_PROJECTION, LifecycleRole.APPROVAL, LifecycleRole.DOCUMENTATION,
            LifecycleRole.LIMIT_SETUP_BOOKING);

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

    public EvidenceService(WorkflowEngine engine, WorkflowInstanceRepository instances,
                           WorkflowStageStateRepository stages, WorkflowTransitionRepository transitions,
                           WorkItemService workItems, AuditService audit, ActorTypeResolver actorTypes,
                           @Autowired(required = false) ActorDirectory directory,
                           DecisionEvidenceClient decisions, RiskEvidenceClient risk,
                           CounterpartyEvidenceClient counterparties, SpreadMakerClient origination,
                           com.helix.workflow.client.DefinitionClient definitions,
                           PlatformTransactionManager txManager,
                           @Value("${helix.workflow.evidence.enabled:true}") boolean enabled,
                           @Value("${helix.workflow.evidence.catch-up:OFF}") String catchUp) {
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
    }

    public CatchUpMode mode() {
        return mode;
    }

    // =============================================================== POST /instances/{ref}/evidence

    /**
     * Record one domain act as evidence. Never {@code @Transactional}: every upstream read happens before the
     * one short write transaction, so the single SQLite connection is never held across an HTTP call.
     */
    public Map<String, Object> evidence(String ref, Map<String, Object> body, String actor) {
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
        // 1. KIND GATE — a SERVICE principal AND the act's owner. A human or an AI agent never records an act.
        PrincipalKind kind = kindOf(actor);
        if (kind != PrincipalKind.SERVICE || actor == null || !act.owner.equalsIgnoreCase(actor.trim())) {
            throw refuse(ref, actor, act, evidenceRef, HttpStatus.FORBIDDEN, "FORBIDDEN",
                    "Only " + act.owner + " (a SERVICE principal) records " + act + "; '" + actor + "' is "
                            + (kind == null ? "an unresolved principal" : "a " + kind + " principal")
                            + (kind == PrincipalKind.SERVICE ? " but not that act's owner" : "")
                            + ". The engine re-fetches every act from its owner; nobody types one in");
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
            done = apply(ref, ae, actor, app);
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
            return apply(ref, ae, RECONCILER, app);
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
                String kind = "COMMITTEE".equalsIgnoreCase(by) && (row.path("committeeMode").asBoolean(false)
                        || "COMMITTEE".equalsIgnoreCase(mode)) ? "HUMAN" : kindName(by);
                String kindOfEvidence = "DECLINE".equals(outcome) ? "CREDIT_DECISION_DECLINED" : act.name();
                return new ActEvidence(act, evidenceRef, new Ev(kindOfEvidence, evidenceRef,
                        instant(row, "decidedAt"), by, kind, null), outcome, mode);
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
                        instant(cas, "createdAt"), act.name(), evidenceRef);
                if (ev == null) {
                    throw new EvidenceNotFound("decision-service records no "
                            + (act == Act.CAD_COMPLETED ? "CAD_COMPLETED" : "CAD_LIMIT_RELEASE")
                            + " act for CAD case #" + id + " of " + ref);
                }
                return new ActEvidence(act, evidenceRef, ev, null, null);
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

    /** decision-service's own audit line for a CAD act (the case records no completer). */
    private Ev cadLine(String ref, String eventType, Instant notBefore, String evidenceKind, String evidenceRef) {
        JsonNode best = null;
        for (JsonNode e : decisions.applicationAudit(ref)) {
            if (!eventType.equals(e.path("eventType").asText())) continue;
            Instant at = instant(e, "occurredAt");
            if (notBefore != null && at != null && at.isBefore(notBefore)) continue;
            if (best == null || (at != null && at.isAfter(instant(best, "occurredAt")))) best = e;
        }
        if (best == null) return null;
        String by = text(best, "actor");
        return new Ev(evidenceKind, evidenceRef, instant(best, "occurredAt"), by, kindName(by), null);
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
        if (roles.contains(LifecycleRole.RATING) || roles.contains(LifecycleRole.CAPITAL_PROJECTION)) {
            JsonNode sum = risk.summary(ref);
            if (sum != null) {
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
                String kind = "COMMITTEE".equalsIgnoreCase(by) ? "HUMAN" : kindName(by);
                out.put(LifecycleRole.APPROVAL, new Ev(Act.CREDIT_DECISION_DECIDED.name(),
                        "decision:" + best.path("id").asLong(), instant(best, "decidedAt"), by, kind, null));
            }
        }
        if (roles.contains(LifecycleRole.DOCUMENTATION) || roles.contains(LifecycleRole.LIMIT_SETUP_BOOKING)) {
            List<JsonNode> cases = decisions.cadCases(ref);
            JsonNode latest = cases.isEmpty() ? null : cases.get(cases.size() - 1);
            if (latest != null) {
                String st = latest.path("status").asText("");
                String cref = "cad:" + latest.path("id").asLong();
                if (roles.contains(LifecycleRole.DOCUMENTATION)
                        && ("COMPLETED".equals(st) || "LIMIT_RELEASED".equals(st))) {
                    Ev ev = cadLine(ref, "CAD_COMPLETED", instant(latest, "createdAt"), Act.CAD_COMPLETED.name(), cref);
                    if (ev != null) out.put(LifecycleRole.DOCUMENTATION, ev);
                }
                if (roles.contains(LifecycleRole.LIMIT_SETUP_BOOKING) && "LIMIT_RELEASED".equals(st)) {
                    Ev ev = cadLine(ref, "CAD_LIMIT_RELEASE", instant(latest, "createdAt"),
                            Act.CAD_LIMIT_RELEASED.name(), cref);
                    if (ev != null) out.put(LifecycleRole.LIMIT_SETUP_BOOKING, ev);
                }
            }
        }
        return out;
    }

    // =============================================================== apply

    private Applied apply(String ref, ActEvidence ae, String recordedBy, JsonNode app) {
        // 3. Missing instance: materialise as SYSTEM in its own short transaction (as ensureInstance does).
        if (instances.findByApplicationReference(ref).isEmpty()) {
            if (app == null) {
                throw ApiException.conflict("EVIDENCE_NOT_FOUND: origination holds no application " + ref
                        + ", so there is no lifecycle to record " + ae.act() + " on");
            }
            // Nothing is written for an act the deal's pack has no stage for (or a withdrawal of a lifecycle
            // that never started): the pack is resolved first, outside any transaction.
            com.helix.workflow.dto.WorkflowDefinitionDto def =
                    definitions.resolve(text(app, "jurisdiction"), text(app, "segment"));
            boolean hasRole = ae.act().role != null && def.stages().stream().anyMatch(st ->
                    LifecycleRole.resolve(st.get("lifecycleRole"), String.valueOf(st.get("key"))) == ae.act().role);
            if (!hasRole) {
                Applied none = new Applied();
                none.outcome = ae.act().role == null ? "NO_INSTANCE" : "NO_STAGE_FOR_ROLE";
                return none;
            }
            engine.materialise(ref, text(app, "jurisdiction"), text(app, "segment"), RECONCILER);
        }
        // 4. Catch-up evidence for the open stages before the act's stage, still outside any transaction.
        WorkflowInstance snap = instances.findByApplicationReference(ref).orElseThrow();
        List<WorkflowStageState> snapStages = stages.findByInstanceIdOrderByOrdinalAsc(snap.getId());
        WorkflowStageState target = ae.act().role == null ? null : byRole(snapStages, ae.act().role);
        Set<LifecycleRole> roles = EnumSet.noneOf(LifecycleRole.class);
        if (target != null && ae.act() != Act.APPLICATION_WITHDRAWN
                && !(ae.act() == Act.CREDIT_DECISION_DECIDED && "REFER".equals(ae.outcome()))) {
            for (WorkflowStageState s : snapStages) {
                if (s.getOrdinal() >= target.getOrdinal()) break;
                LifecycleRole r = LifecycleRole.parse(s.getLifecycleRole());
                if (r != null && FETCHABLE.contains(r) && isOpen(s)) roles.add(r);
            }
        }
        Map<LifecycleRole, Ev> fetched = fetchCatchUp(ref, roles, app);
        // 5. Apply in ONE short transaction that re-reads the instance.
        return tx.execute(status -> applyInTx(ref, ae, recordedBy, fetched));
    }

    private Applied applyInTx(String ref, ActEvidence ae, String recordedBy, Map<LifecycleRole, Ev> fetched) {
        Applied out = new Applied();
        WorkflowInstance wf = instances.findByApplicationReference(ref).orElseThrow();
        List<WorkflowStageState> all = stages.findByInstanceIdOrderByOrdinalAsc(wf.getId());
        Act act = ae.act();
        Ev ev = ae.ev();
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
        // Staleness of the act itself against its stage's current arming.
        if (stale(target, ev.occurredAt())) {
            out.stale.add(target.getStageKey());
            audit.engine("WORKFLOW_EVIDENCE_STALE", "WorkflowInstance", ref,
                    act + " " + ae.evidenceRef() + " predates the re-arming of " + target.getStageKey(),
                    evidenceDetail(target.getStageKey(), ev, recordedBy));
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
                throw ApiException.conflict("STAGE_BLOCKED: stage " + s.getStageKey() + " of " + ref
                        + " is BLOCKED (" + (s.getBlockedReason() == null ? "a human hold" : s.getBlockedReason())
                        + "); " + act + " does not override a human hold");
            }
        }
        // Catch-up (§5.4): close the closable set in ordinal order; everything else is a gap.
        List<WorkflowStageState> gaps = new ArrayList<>();
        for (WorkflowStageState s : all) {
            if (s.getOrdinal() >= target.getOrdinal()) break;
            if (!isOpen(s)) continue;
            LifecycleRole role = LifecycleRole.parse(s.getLifecycleRole());
            Ev se = role == null ? null : fetched.get(role);
            String why;
            if (role == null || !role.evidenceClosable()) why = "NOT_EVIDENCE_DRIVEN";
            else if (se == null) why = "NO_RECORDED_ACT";
            else if (stale(s, se.occurredAt())) {
                why = "STALE_EVIDENCE";
                out.stale.add(s.getStageKey());
            } else if (engine.approvalGateOpen(s)) why = "GATE_OPEN";
            else if (!closable(s, se)) why = "EVIDENCE_NOT_ATTRIBUTABLE";
            else why = null;
            if (why == null) {
                // The stage row closes on behalf of the act's human (the router, at ROUTE), as the queue reads it.
                closeEvidenced(wf, s, se, recordedBy, out, ev.attributedTo());
            } else {
                Map<String, Object> g = new LinkedHashMap<>();
                g.put("stageKey", s.getStageKey());
                g.put("reason", why);
                out.gaps.add(g);
                gaps.add(s);
            }
        }
        // Gaps follow the catch-up mode. NOT_RECORDED retires them only behind a re-fetched HUMAN act.
        if (mode == CatchUpMode.NOT_RECORDED && "HUMAN".equals(ev.attributedToKind())) {
            for (WorkflowStageState g : gaps) {
                if (engine.approvalGateOpen(g)) continue;
                retireNotRecorded(wf, g, ae, recordedBy, out);
            }
            out.gaps.removeIf(m -> out.notRecorded.contains(String.valueOf(m.get("stageKey"))));
        }
        // The act's own stage.
        boolean closingAct = act != Act.CREDIT_DECISION_ROUTED;
        if (closingAct) {
            if (isClosed(target)) {
                // Already closed: by the committee gate's HUMAN votes, or by this very evidence before. Untouched.
            } else if (!act.role.evidenceClosable() || engine.approvalGateOpen(target)) {
                Map<String, Object> g = new LinkedHashMap<>();
                g.put("stageKey", target.getStageKey());
                g.put("reason", "GATE_OPEN");
                out.gaps.add(g);
            } else if (!closable(target, ev)) {
                Map<String, Object> g = new LinkedHashMap<>();
                g.put("stageKey", target.getStageKey());
                g.put("reason", "EVIDENCE_NOT_ATTRIBUTABLE");
                out.gaps.add(g);
            } else {
                closeEvidenced(wf, target, ev, recordedBy, out, ev.attributedTo());
            }
            if ("DECLINE".equals(ae.outcome())) {
                return declined(wf, ae, recordedBy, out);
            }
        }
        // Cursor: only the resulting cursor stage is entered (fireStageEntryHook runs once).
        placeCursor(wf, all, target, closingAct, ev, recordedBy, out);
        if (out.changes == 0) {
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
                                   Applied out) {
        Ev ev = ae.ev();
        Instant at = ev.occurredAt() == null ? Instant.now() : ev.occurredAt();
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
        s.setNote("Passed without a recorded act (NOT_RECORDED), behind " + ae.act() + " " + ae.evidenceRef()
                + " by " + ev.attributedTo() + ". No completion was recorded; this claims no check happened or was waived");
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
        for (WorkflowStageState s : all) {
            if (s.getOrdinal() < from.getOrdinal()) continue;
            if ("PENDING".equals(s.getStatus()) && s.getRearmedAt() != null && !when.isAfter(s.getRearmedAt())) continue;
            boolean wasOpen = "IN_PROGRESS".equals(s.getStatus()) || "BLOCKED".equals(s.getStatus());
            s.setStatus("PENDING");
            s.setEnteredAt(null);
            s.setCompletedAt(null);
            s.setCompletedBy(null);
            s.setCompletedByType(null);
            s.setSlaDueAt(null);
            s.setSlaBasis(null);
            s.setSlaBreached(false);
            s.setBlockedReason(null);
            WorkflowEngine.clearEvidence(s, when);
            stages.save(s);
            if (wasOpen || true) {
                out.rowsClosed += workItems.closeEngineStageRows(wf.getApplicationReference(), s.getStageKey(),
                        "WITHDRAWN", onBehalfOf == null ? recordedBy : onBehalfOf, "WORKFLOW_REARMED",
                        "REARMED").size();
            }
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
     * the confirmer is not the maker. (Re-fetch is structural: {@link Ev} only ever comes from an owner read.)
     */
    static boolean closable(WorkflowStageState s, Ev ev) {
        boolean gated = s.isHumanGate() || "D".equalsIgnoreCase(s.getAutonomy());
        if (gated && !"HUMAN".equals(ev.attributedToKind())) return false;
        if (LifecycleRole.SPREAD_CONFIRM.name().equals(s.getLifecycleRole())) {
            if (ev.attributedTo() == null) return false;
            if (ev.maker() != null && ev.maker().equalsIgnoreCase(ev.attributedTo())) return false;
        }
        return true;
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
