package com.helix.origination.service;

import com.helix.common.http.HelixRestClients;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.model.Enums.ApplicationStatus;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.common.web.UpstreamErrors;
import com.helix.common.workflow.WorkflowClient;
import com.helix.origination.config.StatusPatchModeGuard;
import com.helix.origination.dto.LifecycleDtos.LifecycleResult;
import com.helix.origination.dto.LifecycleDtos.LifecycleVerdict;
import com.helix.origination.dto.LifecycleDtos.ReconcileReport;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.LoanApplicationRepository;
import com.helix.origination.service.StatusOfRecord.Derivation;
import com.helix.origination.service.StatusOfRecord.Kind;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeSet;

/**
 * The application lifecycle (LIFECYCLE-PLAN §2, §3): the status is DERIVED from the decision of record, never
 * typed. An ORCHESTRATOR with no transaction of its own — every decision-service read is an HTTP round trip made
 * with no transaction open (the pool holds one SQLite connection), and every write is one short
 * {@link TransactionTemplate} that re-reads the row and refuses 409 {@code STATUS_MOVED} if it moved meanwhile.
 *
 * <ul>
 *   <li>{@link #postEvent}: {@code POST /api/applications/{ref}/lifecycle}. SERVICE-only; the body names an event
 *       and a decision id, never the status. Origination re-reads decision-service's whole history (502 when it
 *       cannot), derives the status ({@link StatusOfRecord#derive}), refuses an event that does not fit the
 *       decision of record (409 {@code LIFECYCLE_EVENT_MISMATCH}), runs the legal-move check and writes.</li>
 *   <li>{@link #verdict}: the read twin of {@code /locks}.</li>
 *   <li>{@link #reconcile}: the same derivation over every (or one) application; drift is reported, never
 *       invented; a steering parameter is 400.</li>
 *   <li>{@link #patchStatus}: the narrowed PATCH (WITHDRAW_ONLY / the fenced ADMIN fixture) and the WITHDRAWN
 *       emitters after commit.</li>
 * </ul>
 */
@Service
public class ApplicationLifecycleService {

    /** Theme J: the lifecycle notice outbox (helix-common); absent only in a slice without it. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.notify.LifecycleNoticeService lifecycleNotices;

    /** Records the WITHDRAWN notice in the withdrawal's own transaction (no HTTP call; delivered after commit). */
    private void recordWithdrawnNotice(LoanApplication app, String actor) {
        if (lifecycleNotices == null || app == null) return;
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("reference", app.getReference());
        v.put("counterpartyName", app.getCounterpartyName() == null ? "Not stated" : app.getCounterpartyName());
        v.put("withdrawnBy", actor == null ? "Not stated" : actor);
        v.put("reason", "Not stated");
        lifecycleNotices.record(new com.helix.common.notify.LifecycleNoticeService.Notice("LIFECYCLE_WITHDRAWN",
                "Application", app.getReference(), "withdrawn:" + app.getReference(), app.getJurisdiction(),
                app.getCounterpartyRef(), actor == null ? java.util.List.of() : java.util.List.of(actor), v,
                "system.origination-service"));
    }

    private static final Logger log = LoggerFactory.getLogger(ApplicationLifecycleService.class);

    /** This service's own principal, for the post-commit WITHDRAWN calls. */
    public static final String SELF = "system.origination-service";
    public static final String HEADER = "X-Helix-Lifecycle";

    /** Body / query keys a reconcile refuses: the status is derived, never steered. */
    private static final Set<String> STEERING_KEYS = Set.of("status", "outcome", "decisionId", "evidenceRef");

    private final LoanApplicationRepository applications;
    private final OriginationService origination;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final StatusPatchModeGuard patchMode;
    private final WorkflowClient workflow;
    private final LifecycleOutbox outbox;
    private final Set<String> callers;
    private final boolean withdrawOwnerOnly;
    /** {@code helix.origination.withdraw.override-roles} (default empty): roles that may withdraw a deal they do not
     *  own. Empty is the owner decision of 2026-12-02 — only the deal's own RM withdraws; when that RM is unavailable
     *  or has left, an RM head REASSIGNS the counterparty (counterparty-service) and the new owner withdraws. */
    private final Set<String> withdrawOverrideRoles;
    private final Set<String> reconcileRoles;
    private final RestClient counterpartyService;

    public ApplicationLifecycleService(LoanApplicationRepository applications, OriginationService origination,
                                       ActorDirectory roles, AuditService audit, PlatformTransactionManager txm,
                                       StatusPatchModeGuard patchMode,
                                       @Value("${helix.origination.lifecycle.callers:system.decision-service}")
                                       String callers,
                                       LifecycleOutbox outbox,
                                       @Value("${helix.origination.withdraw.owner-only:true}")
                                       boolean withdrawOwnerOnly,
                                       @Value("${helix.origination.withdraw.override-roles:}")
                                       String withdrawOverrideRoles,
                                       @Value("${helix.origination.lifecycle.reconcile-roles:}")
                                       String reconcileRoles,
                                       @Value("${helix.counterparty-service.base-url:http://localhost:8082}")
                                       String counterpartyBaseUrl,
                                       @Autowired(required = false) WorkflowClient workflow) {
        this.applications = applications;
        this.origination = origination;
        this.roles = roles;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.patchMode = patchMode;
        this.workflow = workflow;
        Set<String> c = new LinkedHashSet<>();
        for (String s : (callers == null ? "" : callers).split(",")) {
            if (!s.isBlank()) c.add(s.strip());
        }
        this.callers = Set.copyOf(c);
        this.outbox = outbox;
        this.withdrawOwnerOnly = withdrawOwnerOnly;
        Set<String> wo = new TreeSet<>();
        for (String s : (withdrawOverrideRoles == null ? "" : withdrawOverrideRoles).split(",")) {
            if (!s.isBlank()) wo.add(s.strip().toUpperCase(Locale.ROOT));
        }
        this.withdrawOverrideRoles = Set.copyOf(wo);
        Set<String> rr = new TreeSet<>();
        for (String s : (reconcileRoles == null ? "" : reconcileRoles).split(",")) {
            if (!s.isBlank()) rr.add(s.strip().toUpperCase(Locale.ROOT));
        }
        this.reconcileRoles = Set.copyOf(rr);
        this.counterpartyService = HelixRestClients.named("origination.lifecycle-counterparty")
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1))
                .defaults(java.time.Duration.ofSeconds(3), java.time.Duration.ofSeconds(10))
                .build(counterpartyBaseUrl);
    }

    // ================================================================== POST /{ref}/lifecycle

    /** How many times a lifecycle event is re-derived after a 409 STATUS_MOVED before the 409 is answered. */
    static final int STATUS_MOVED_RETRIES = 2;

    public LifecycleResult postEvent(String ref, Map<String, Object> body, String rawCaller) {
        String caller = rawCaller == null ? "" : rawCaller.strip();
        Map<String, Object> b = body == null ? Map.of() : body;
        List<String> ignored = new ArrayList<>(new TreeSet<>(b.keySet()));
        ignored.remove("event");
        ignored.remove("decisionId");
        String event = b.get("event") == null ? null : String.valueOf(b.get("event")).strip().toUpperCase(Locale.ROOT);
        Object rawId = b.get("decisionId");

        // 1. Guard: SERVICE principal AND on the callers allowlist; never resolved through ActorDirectory.require,
        //    so no ACTION_ROLE record can widen it.
        guard(ref, caller, event, rawId);

        // Steps 2-6 are re-run (bounded) when the status moved between the read and the write (409 STATUS_MOVED):
        // the target is always re-derived from the CURRENT history, so a re-run can only converge on the decision of
        // record (an overlapping ROUTED that applied first must not drop the newer DECIDED).
        for (int attempt = 0; ; attempt++) {
            try {
                return postEventOnce(ref, caller, event, rawId, ignored);
            } catch (StatusMoved moved) {
                if (attempt >= STATUS_MOVED_RETRIES) {
                    throw refused(ref, caller, event, rawId, moved.refusal());
                }
                log.info("Lifecycle {} for {}: the status moved meanwhile (attempt {}); re-reading and re-deriving",
                        event, ref, attempt + 1);
            }
        }
    }

    private LifecycleResult postEventOnce(String ref, String caller, String event, Object rawId,
                                          List<String> ignored) {
        // 2. The application.
        LoanApplication before = applications.findByReference(ref)
                .orElseThrow(() -> ApiException.notFound("No application: " + ref));

        // 3. Re-read the decision of record, outside any transaction (fail closed).
        Derivation dv = deriveFor(ref, caller, event, rawId);

        // 4. An empty history moves nothing.
        if (dv.kind() == Kind.NO_DECISION) {
            throw refused(ref, caller, event, rawId, ApiException.conflict(("NO_DECISION_OF_RECORD: decision-service "
                    + "holds no credit decision for %s, so no lifecycle event can move its status").formatted(ref)));
        }

        // 5. The event and decisionId must fit the decision of record.
        if (!"ROUTED".equals(event) && !"DECIDED".equals(event)) {
            throw refused(ref, caller, event, rawId, ApiException.conflict(("LIFECYCLE_EVENT_MISMATCH: '%s' is not a "
                    + "lifecycle event (ROUTED or DECIDED); the decision of record is %s")
                    .formatted(event == null ? "no event" : event, dv.describe())));
        }
        Long id = StatusOfRecord.parseLong(rawId);
        if (id == null) {
            throw refused(ref, caller, event, rawId, ApiException.conflict(("LIFECYCLE_EVENT_MISMATCH: decisionId is "
                    + "required%s; the decision of record is %s")
                    .formatted(rawId == null ? "" : " and must be a number (got '" + rawId + "')", dv.describe())));
        }
        StatusOfRecord.Row named = dv.find(id);
        if (named == null) {
            throw refused(ref, caller, event, rawId, ApiException.conflict(("LIFECYCLE_EVENT_MISMATCH: #%s is not a "
                    + "credit decision of %s; the decision of record is %s").formatted(id, ref, dv.describe())));
        }
        if ("DECIDED".equals(event) && !"DECIDED".equals(named.status())) {
            throw refused(ref, caller, event, rawId, ApiException.conflict(("LIFECYCLE_EVENT_MISMATCH: credit decision "
                    + "#%s is %s, not DECIDED, so a DECIDED event does not fit it; the decision of record is %s")
                    .formatted(id, named.label(), dv.describe())));
        }

        // 6. The legal-move check, then one short transaction.
        String outcome;
        try {
            outcome = moveCheck(before, dv);
        } catch (ApiException e) {
            throw refused(ref, caller, event, rawId, e);
        }
        if ("NO_CHANGE".equals(outcome)) {
            return new LifecycleResult(ref, "NO_CHANGE", before.getStatus(), before.getStatus(),
                    before.getStatusBasis(), before.getStatusDecisionId(), event, List.copyOf(ignored));
        }
        boolean written;
        try {
            written = tryApply(before, dv, outcome, event, caller, null);
        } catch (ApiException e) {
            throw refused(ref, caller, event, rawId, e);
        }
        if (!written) {
            throw new StatusMoved(statusMoved(before));
        }
        return new LifecycleResult(ref, outcome, before.getStatus(), dv.status(), OriginationService.BASIS_LIFECYCLE,
                dv.basis().id(), event, List.copyOf(ignored));
    }

    /** A 409 STATUS_MOVED from the write, for {@link #postEvent}'s bounded re-derivation. */
    private static final class StatusMoved extends RuntimeException {
        private final ApiException refusal;

        StatusMoved(ApiException refusal) {
            super(refusal.getMessage(), null, false, false);
            this.refusal = refusal;
        }

        ApiException refusal() {
            return refusal;
        }
    }

    private void guard(String ref, String caller, String event, Object rawId) {
        String who = caller == null ? "" : caller.strip();
        if (!callers.contains(who)) {
            throw refusedForbidden(ref, who, callerKind(who), event, rawId, ("'%s' may not post lifecycle events: "
                    + "application-lifecycle is a SERVICE act reserved to %s (no person holds it; the status is "
                    + "derived from the decision of record, never typed)").formatted(who.isEmpty() ? "anonymous" : who,
                    HumanText.sorted(callers)));
        }
        PrincipalKind kind;
        try {
            kind = roles.principalKind(who);
        } catch (RuntimeException e) {
            kind = null;
        }
        if (kind != PrincipalKind.SERVICE) {
            throw refusedForbidden(ref, who, kind, event, rawId, ("'%s' resolves as a %s principal, not a SERVICE: "
                    + "application-lifecycle is a SERVICE act").formatted(who, kind == null ? "unresolved" : kind));
        }
    }

    private ApiException refusedForbidden(String ref, String caller, PrincipalKind kind, String event, Object rawId,
                                          String message) {
        stampRefused(ref, caller, kind, event, rawId, "FORBIDDEN", message);
        return ApiException.forbiddenAutonomy(message);
    }

    /** Stamps APPLICATION_LIFECYCLE_REFUSED for every 403 / 409 and returns the refusal to throw. */
    private ApiException refused(String ref, String caller, String event, Object rawId, ApiException e) {
        if (e.getStatus() == HttpStatus.CONFLICT || e.getStatus() == HttpStatus.FORBIDDEN) {
            String m = String.valueOf(e.getMessage());
            int colon = m.indexOf(':');
            String code = colon > 0 && m.substring(0, colon).matches("[A-Z_]+") ? m.substring(0, colon) : "CONFLICT";
            String who = caller == null ? "" : caller.strip();
            stampRefused(ref, who, callerKind(who), event, rawId, code, m);
        }
        return e;
    }

    /**
     * The caller's kind for the REFUSED line: the name rule, then the directory; null (stamped UNRESOLVED) only when
     * the directory cannot answer. It never steers a decision — the guard resolves the kind it gates on itself.
     */
    private PrincipalKind callerKind(String who) {
        PrincipalKind byName = PrincipalKind.byName(who);
        if (byName != null) return byName;
        try {
            return roles.principalKind(who);
        } catch (RuntimeException e) {
            return null;
        }
    }

    private void stampRefused(String ref, String caller, PrincipalKind kind, String event, Object rawId,
                              String refusal, String message) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("refusal", refusal);
        d.put("caller", caller);
        d.put("callerKind", kind == null ? "UNRESOLVED" : kind.name());
        d.put("event", event);
        d.put("decisionId", rawId == null ? null : String.valueOf(rawId));
        d.put("message", message);
        try {
            tx.executeWithoutResult(s -> audit.engine("APPLICATION_LIFECYCLE_REFUSED", "Application", ref,
                    "Lifecycle event refused (" + refusal + ")", d));
        } catch (RuntimeException ex) {
            log.warn("APPLICATION_LIFECYCLE_REFUSED could not be stamped for {} ({})", ref, ex.getMessage());
        }
    }

    /** History read (502) + derivation, stamping a 409 derivation refusal for the POST. */
    private Derivation deriveFor(String ref, String caller, String event, Object rawId) {
        List<?> rows = history(ref);
        try {
            return StatusOfRecord.derive(rows, this::kindOf);
        } catch (ApiException e) {
            throw refused(ref, caller, event, rawId, e);
        }
    }

    private List<?> history(String ref) {
        try {
            return origination.decisionHistory(ref);
        } catch (OriginationService.DecisionHistoryUnreadable e) {
            log.warn("Lifecycle for {}: decision-service history unreadable ({}); nothing is moved", ref, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY, ("LIFECYCLE_UNVERIFIABLE: decision-service is unavailable "
                    + "(%s), so the decision of record for %s cannot be re-read — the status is not moved")
                    .formatted(e.getMessage(), ref));
        }
    }

    private PrincipalKind kindOf(String actor) {
        PrincipalKind byName = PrincipalKind.byName(actor);
        return byName != null ? byName : roles.principalKind(actor);
    }

    // ================================================================== the legal-move check (§2.3)

    /** MOVED / REBASED / NO_CHANGE, or a 409 (APPLICATION_WITHDRAWN / ILLEGAL_TRANSITION). Writes nothing. */
    static String moveCheck(LoanApplication app, Derivation dv) {
        String cur = app.getStatus();
        String target = dv.status();
        Long basisId = dv.basis().id();
        if (ApplicationStatus.WITHDRAWN.name().equals(cur)) {
            throw ApiException.conflict(("APPLICATION_WITHDRAWN: deal %s is WITHDRAWN — a withdrawn application is "
                    + "terminal, so no lifecycle event moves it (the decision of record is %s)")
                    .formatted(app.getReference(), dv.describe()));
        }
        if (ApplicationStatus.DISBURSED.name().equals(cur)) {
            if ("APPROVED".equals(target) || "CONDITIONALLY_APPROVED".equals(target)) {
                return "NO_CHANGE";
            }
            throw illegal(app, target, dv);
        }
        boolean lifecycle = OriginationService.BASIS_LIFECYCLE.equals(app.getStatusBasis());
        if (lifecycle && cur.equals(target) && basisId.equals(app.getStatusDecisionId())) {
            return "NO_CHANGE";
        }
        if (lifecycle && StatusOfRecord.BINDING.contains(cur) && !StatusOfRecord.BINDING.contains(target)
                && !("DECLINED".equals(cur) && dv.isSuperseded(app.getStatusDecisionId()))
                && !(("APPROVED".equals(cur) || "CONDITIONALLY_APPROVED".equals(cur)) && "PENDING_APPROVAL".equals(target)
                        && dv.isSuperseded(app.getStatusDecisionId()))) {
            // BDB H.4: the one exception — the DECLINED status rests on an automated decline a person's override /
            // appeal superseded, so the human route above it (PENDING_APPROVAL) is the status of record. BDB week 3: the
            // same for APPROVED / CONDITIONALLY_APPROVED resting on an automated approval a person's override superseded.
            throw illegal(app, target, dv);
        }
        return cur.equals(target) ? "REBASED" : "MOVED";
    }

    private static ApiException illegal(LoanApplication app, String target, Derivation dv) {
        return ApiException.conflict(("ILLEGAL_TRANSITION: deal %s is %s (basis %s); the decision of record %s "
                + "would make it %s, which is not a legal move — the status is unchanged")
                .formatted(app.getReference(), app.getStatus(),
                        app.getStatusBasis() == null ? "not stated" : app.getStatusBasis(), dv.describe(), target));
    }

    /**
     * One short transaction: re-read the row, 409 STATUS_MOVED if its status / basis / decision moved since
     * {@code before}, else write the derived status and stamp APPLICATION_STATUS_DERIVED (SYSTEM).
     */
    private void apply(LoanApplication before, Derivation dv, String outcome, String event, String recordedBy,
                       String requestedBy) {
        if (!tryApply(before, dv, outcome, event, recordedBy, requestedBy)) {
            throw statusMoved(before);
        }
    }

    private static ApiException statusMoved(LoanApplication before) {
        return ApiException.conflict(("STATUS_MOVED: deal %s's status moved while the decision of record was being "
                + "read (it was %s) — nothing was written; re-send the event").formatted(before.getReference(),
                before.getStatus()));
    }

    /**
     * A status no origination act produces: lifecycle-owned, or DISBURSED (the ADMIN fixture only). Over an empty
     * history (or a NULL basis) such a status was typed — the rule {@link #verdict} applies for {@code inSync}.
     */
    static boolean typedStatus(String status) {
        return StatusOfRecord.LIFECYCLE_OWNED.contains(status) || ApplicationStatus.DISBURSED.name().equals(status);
    }

    /** {@link #apply}'s write; false (nothing written) when the row moved since {@code before}. */
    private boolean tryApply(LoanApplication before, Derivation dv, String outcome, String event, String recordedBy,
                             String requestedBy) {
        String attributedTo = dv.attributedTo();
        String attributedKind = safeKind(attributedTo);
        boolean overrodeAdmin = OriginationService.BASIS_ADMIN_PATCH.equals(before.getStatusBasis())
                || (before.getStatusBasis() == null && typedStatus(before.getStatus()));
        Boolean moved = tx.execute(s -> {
            LoanApplication app = applications.findById(before.getId()).orElseThrow(
                    () -> ApiException.notFound("No application: " + before.getReference()));
            if (!Objects.equals(app.getStatus(), before.getStatus())
                    || !Objects.equals(app.getStatusBasis(), before.getStatusBasis())
                    || !Objects.equals(app.getStatusDecisionId(), before.getStatusDecisionId())) {
                return Boolean.FALSE;
            }
            app.setStatus(dv.status());
            app.setStatusBasis(OriginationService.BASIS_LIFECYCLE);
            app.setStatusDecisionId(dv.basis().id());
            app.setStatusChangedAt(Instant.now());
            app.setStatusAttributedTo(attributedTo);
            applications.save(app);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("from", before.getStatus());
            d.put("to", dv.status());
            d.put("outcome", outcome);
            d.put("event", event);
            d.put("basisDecisionId", dv.basis().id());
            d.put("basisStatus", dv.basis().status());
            d.put("basisOutcome", dv.basis().outcome());
            d.put("attributedTo", attributedTo);
            d.put("attributedToKind", attributedKind);
            d.put("recordedBy", recordedBy);
            if (requestedBy != null) d.put("requestedBy", requestedBy);
            d.put("priorBasis", before.getStatusBasis());
            d.put("overrodeAdminStatus", overrodeAdmin);
            audit.engine("APPLICATION_STATUS_DERIVED", "Application", before.getReference(),
                    "Status %s -> %s, derived from credit decision #%s (%s)".formatted(before.getStatus(),
                            dv.status(), dv.basis().id(), dv.basis().label()), d);
            return Boolean.TRUE;
        });
        return Boolean.TRUE.equals(moved);
    }

    private String safeKind(String actor) {
        if (actor == null) return null;
        if ("COMMITTEE".equals(actor)) return "COMMITTEE";
        try {
            PrincipalKind k = kindOf(actor);
            return k == null ? "UNRESOLVED" : k.name();
        } catch (RuntimeException e) {
            return "UNRESOLVED";
        }
    }

    // ================================================================== GET /{ref}/lifecycle

    public LifecycleVerdict verdict(String ref) {
        LoanApplication app = origination.get(ref);
        List<?> rows = history(ref);
        Derivation dv = null;
        String derivation;
        String reason = null;
        try {
            dv = StatusOfRecord.derive(rows, this::kindOf);
            derivation = dv.kind().name();
        } catch (ApiException e) {
            if (e.getStatus() != HttpStatus.CONFLICT) throw e;
            String m = String.valueOf(e.getMessage());
            int colon = m.indexOf(':');
            derivation = colon > 0 ? m.substring(0, colon) : "CONFLICT";
            reason = m;
        }
        String status = app.getStatus();
        boolean inSync;
        if (ApplicationStatus.WITHDRAWN.name().equals(status)) {
            // Withdrawn is terminal and legal over no decision, a pending route or a send-back; over a BINDING
            // decision of record (or one the derivation cannot establish) it is a contradiction, never "in sync".
            inSync = dv != null && !withdrawnOverBinding(dv);
        } else if (dv == null) {
            inSync = false;
        } else if (dv.kind() == Kind.NO_DECISION) {
            inSync = !StatusOfRecord.LIFECYCLE_OWNED.contains(status)
                    && !ApplicationStatus.DISBURSED.name().equals(status);
        } else if (ApplicationStatus.DISBURSED.name().equals(status)) {
            inSync = "APPROVED".equals(dv.status()) || "CONDITIONALLY_APPROVED".equals(dv.status());
        } else {
            inSync = status.equals(dv.status()) && OriginationService.BASIS_LIFECYCLE.equals(app.getStatusBasis())
                    && dv.basis().id().equals(app.getStatusDecisionId());
        }
        return new LifecycleVerdict(app.getReference(), status, app.getStatusBasis(), app.getStatusDecisionId(),
                app.getStatusChangedAt(), app.getStatusAttributedTo(),
                dv == null ? null : dv.status(), dv == null || dv.basis() == null ? null : dv.basis().id(),
                dv == null ? null : dv.expectedEvent(), derivation, reason, inSync, StatusOfRecord.RULE);
    }

    private static boolean withdrawnOverBinding(Derivation dv) {
        return dv.kind() == Kind.DERIVED && StatusOfRecord.BINDING.contains(dv.status());
    }

    // ================================================================== POST /lifecycle/reconcile

    public ReconcileReport reconcile(String ref, Map<String, String> query, Map<String, Object> body,
                                     String requestedBy) {
        Set<String> steering = new TreeSet<>();
        if (query != null) query.keySet().stream().filter(STEERING_KEYS::contains).forEach(steering::add);
        if (body != null) body.keySet().stream().filter(STEERING_KEYS::contains).forEach(steering::add);
        if (!steering.isEmpty()) {
            throw ApiException.badRequest(("RECONCILE_DERIVES_STATUS: a reconcile derives every status from the "
                    + "decision of record and takes no steering — %s may not be supplied").formatted(
                    HumanText.list(new ArrayList<>(steering))));
        }
        if (requestedBy == null || requestedBy.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: a reconcile is recorded under the name that asked for it");
        }
        requireReconcileRole(requestedBy.strip());
        List<LoanApplication> targets = ref == null || ref.isBlank()
                ? applications.findAll() : List.of(origination.get(ref));
        List<Map<String, Object>> moved = new ArrayList<>();
        List<Map<String, Object>> drift = new ArrayList<>();
        List<Map<String, Object>> failures = new ArrayList<>();
        int unchanged = 0;
        for (LoanApplication app : targets) {
            String r = app.getReference();
            Derivation dv;
            try {
                dv = StatusOfRecord.derive(history(r), this::kindOf);
            } catch (ApiException e) {
                failures.add(row("applicationRef", r, "status", app.getStatus(), "httpStatus", e.getStatus().value(),
                        "reason", e.getMessage()));
                continue;
            }
            if (dv.kind() == Kind.NO_DECISION) {
                if (typedStatus(app.getStatus())) {
                    drift.add(row("applicationRef", r, "code", "DRIFT_NO_DECISION", "status", app.getStatus(),
                            "statusBasis", app.getStatusBasis(), "reason", ("deal %s is %s but decision-service holds "
                                    + "no credit decision for it — reported, not moved (the fix is a re-seed)")
                                    .formatted(r, app.getStatus())));
                } else {
                    unchanged++;
                }
                continue;
            }
            if (ApplicationStatus.WITHDRAWN.name().equals(app.getStatus()) && withdrawnOverBinding(dv)) {
                drift.add(row("applicationRef", r, "code", "WITHDRAWN_OVER_BINDING", "status", app.getStatus(),
                        "statusBasis", app.getStatusBasis(), "derivedStatus", dv.status(),
                        "basisDecisionId", dv.basis().id(), "reason", ("deal %s is WITHDRAWN but its decision of "
                                + "record is %s — a decided application cannot be withdrawn; reported, not moved "
                                + "(withdrawn is terminal)").formatted(r, dv.describe())));
                continue;
            }
            String outcome;
            try {
                outcome = moveCheck(app, dv);
            } catch (ApiException e) {
                if (ApplicationStatus.WITHDRAWN.name().equals(app.getStatus())) {
                    unchanged++;   // withdrawn is terminal; a pending row or a send-back beneath it is expected
                } else {
                    drift.add(row("applicationRef", r, "code", "ILLEGAL_TRANSITION", "status", app.getStatus(),
                            "statusBasis", app.getStatusBasis(), "derivedStatus", dv.status(),
                            "basisDecisionId", dv.basis().id(), "reason", e.getMessage()));
                }
                continue;
            }
            if ("NO_CHANGE".equals(outcome)) {
                unchanged++;
                continue;
            }
            try {
                apply(app, dv, outcome, "RECONCILE", "engine", requestedBy);
                moved.add(row("applicationRef", r, "outcome", outcome, "from", app.getStatus(), "to", dv.status(),
                        "basisDecisionId", dv.basis().id()));
            } catch (ApiException e) {
                failures.add(row("applicationRef", r, "status", app.getStatus(), "httpStatus", e.getStatus().value(),
                        "reason", e.getMessage()));
            }
        }
        int examined = targets.size();
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("requestedBy", requestedBy);
        d.put("scope", ref == null || ref.isBlank() ? "ALL" : ref);
        d.put("examined", examined);
        d.put("moved", moved.size());
        d.put("unchanged", unchanged);
        d.put("drift", drift.size());
        d.put("failures", failures.size());
        try {
            tx.executeWithoutResult(s -> audit.engine("APPLICATION_LIFECYCLE_RECONCILED", "Application",
                    ref == null || ref.isBlank() ? "ALL" : ref,
                    "Lifecycle reconcile: %d examined, %d moved, %d drift, %d failures".formatted(examined,
                            moved.size(), drift.size(), failures.size()), d));
        } catch (RuntimeException e) {
            log.warn("APPLICATION_LIFECYCLE_RECONCILED could not be stamped ({})", e.getMessage());
        }
        return new ReconcileReport(requestedBy, examined, moved, unchanged, drift, failures, StatusOfRecord.RULE);
    }

    private static Map<String, Object> row(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) m.put(String.valueOf(kv[i]), kv[i + 1]);
        return m;
    }

    // ================================================================== PATCH /{ref}/status (§2.4, §3.4)

    /** The PATCH's answer: the application, and the X-Helix-Lifecycle header value (null when no sync ran). */
    public record PatchResult(LoanApplication application, String lifecycleHeader) {
    }

    public PatchResult patchStatus(String ref, String status, String actor) {
        ApplicationStatus target;
        try {
            target = ApplicationStatus.valueOf(String.valueOf(status).strip().toUpperCase(Locale.ROOT));
        } catch (IllegalArgumentException e) {
            throw ApiException.badRequest("Unknown status: " + status + " (one of "
                    + HumanText.list(Arrays.stream(ApplicationStatus.values()).map(Enum::name).toList()) + ")");
        }
        LoanApplication app = origination.get(ref);
        if (target.name().equals(app.getStatus())) {
            return new PatchResult(app, null);   // a same-status PATCH is a no-op in both modes
        }
        if (target == ApplicationStatus.WITHDRAWN) {
            return withdraw(app, actor);
        }
        if (!patchMode.admin()) {
            throw ApiException.conflict(("STATUS_IS_DERIVED: deal %s's status is derived, never typed — %s comes "
                    + "from %s. The status PATCH accepts only WITHDRAWN.").formatted(ref, target, producedBy(target)));
        }
        if (ApplicationStatus.WITHDRAWN.name().equals(app.getStatus())) {
            String m = ("APPLICATION_WITHDRAWN: deal %s is WITHDRAWN — a withdrawn application is terminal, so even "
                    + "the ADMIN fixture cannot move it to %s").formatted(ref, target);
            stampPatchRefused(app, target.name(), actor, "APPLICATION_WITHDRAWN", m);
            throw ApiException.conflict(m);
        }
        if (OriginationService.BASIS_LIFECYCLE.equals(app.getStatusBasis())) {
            throw ApiException.conflict(("STATUS_IS_DERIVED: deal %s is %s, derived from credit decision #%s — even the "
                    + "ADMIN fixture may only re-send it or WITHDRAWN; %s comes from %s.").formatted(ref, app.getStatus(),
                    app.getStatusDecisionId(), target, producedBy(target)));
        }
        // The ADMIN gate is basis-only by design (LIFECYCLE-PLAN §2.4 (2)): the fixture types a lifecycle-owned status
        // even while decision-service is unreadable (§7.1(b)); the drift it can leave is loud (GET /lifecycle
        // inSync=false) and the next event or reconcile overwrites it.
        PrincipalKind kind = adminKind(actor);
        String from = app.getStatus();
        LoanApplication saved = writeTyped(app, target.name(), actor, OriginationService.BASIS_ADMIN_PATCH, kind,
                "ADMIN_STATUS_PATCH", null);
        log.info("ADMIN status PATCH {} {} -> {} by {} ({})", ref, from, target, actor, kind);
        return new PatchResult(saved, null);
    }

    private PatchResult withdraw(LoanApplication app, String actor) {
        String ref = app.getReference();
        PrincipalKind kind;
        if (patchMode.admin()) {
            kind = adminKind(actor);
        } else {
            kind = kindOf(actor);
            if (kind != PrincipalKind.HUMAN) {
                throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: withdrawing an application "
                        + "(application-withdraw) is a named person's act").formatted(actor,
                        kind == null ? "unresolved" : kind));
            }
            roles.require(actor, ProtectedAction.APPLICATION_WITHDRAW);
            if (withdrawOwnerOnly) requireOwner(app, actor);
            if (StatusOfRecord.BINDING.contains(app.getStatus())
                    || ApplicationStatus.DISBURSED.name().equals(app.getStatus())) {
                throw ApiException.conflict(("DECIDED_CANNOT_WITHDRAW: deal %s is %s — a decided application cannot "
                        + "be withdrawn; a post-sanction change goes through the amendment path")
                        .formatted(ref, app.getStatus()));
            }
        }
        // Re-read the decision of record first (502 when unreadable): a binding decision cannot be withdrawn.
        List<?> rows;
        try {
            rows = origination.decisionHistory(ref);
        } catch (OriginationService.DecisionHistoryUnreadable e) {
            log.warn("Withdraw of {} refused: decision-service history unreadable ({})", ref, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY, ("decision-service is unavailable (%s), so whether deal %s "
                    + "carries a binding credit decision cannot be established — the withdrawal is refused")
                    .formatted(e.getMessage(), ref));
        }
        // The SAME derivation the status of record uses: a history it cannot verify (502) or recognise (409)
        // withdraws nothing, and a binding decision of record anywhere in it cannot be withdrawn.
        Derivation dv = StatusOfRecord.derive(rows, this::kindOf);
        if (withdrawnOverBinding(dv)) {
            throw ApiException.conflict(("DECIDED_CANNOT_WITHDRAW: deal %s has a binding credit decision of record %s "
                    + "— a decided application cannot be withdrawn; a post-sanction change goes through the "
                    + "amendment path").formatted(ref, dv.describe()));
        }
        String basis = patchMode.admin() ? OriginationService.BASIS_ADMIN_PATCH : OriginationService.BASIS_ORIGINATION;
        // The downstream posts are written to the outbox IN the withdrawal's transaction (they commit with the
        // status or not at all), then delivered after the commit; what is left is retried by the sweep.
        List<LifecycleOutbox.Queued> outboxIds = new ArrayList<>();
        LoanApplication saved = writeTyped(app, ApplicationStatus.WITHDRAWN.name(), actor, basis, kind,
                patchMode.admin() ? "ADMIN_STATUS_PATCH" : "WITHDRAW", outboxIds);
        return new PatchResult(saved, syncWithdrawn(ref, outboxIds));
    }

    /**
     * {@code helix.origination.withdraw.owner-only} (default TRUE — the owner decision of 2026-12-02: "the deal's own
     * RM can withdraw"): the withdrawer must be the application's owning RM, or hold one of
     * {@code helix.origination.withdraw.override-roles} (default none). The application carries no RM of its own, so
     * the owner is counterparty-service's RM of record for the application's counterparty ({@code rmId}), which moves
     * only on an accepted ownership transfer — when the owner is unavailable or has left, an RM head reassigns the
     * counterparty and the new owner withdraws. Read with no transaction open; an outage is 502 (fail CLOSED), a
     * counterparty it does not hold a 404; a non-owner is 403 forbiddenAutonomy naming the owner and the remedy.
     */
    private void requireOwner(LoanApplication app, String actor) {
        if (!withdrawOverrideRoles.isEmpty()) {
            Set<String> held = roles.rolesFor(actor);   // fail-closed outage: 403
            if (held == null) {
                throw ApiException.forbiddenAutonomy(("the roles of '%s' cannot be read (the actor directory cannot "
                        + "answer), so whether it may withdraw deal %s (owner-only) cannot be established")
                        .formatted(actor, app.getReference()));
            }
            if (held.stream().anyMatch(withdrawOverrideRoles::contains)) return;
        }
        String owner;
        try {
            @SuppressWarnings("unchecked")
            Map<String, Object> cp = counterpartyService.get().uri("/api/counterparties/{id}", app.getCounterpartyId())
                    .retrieve().body(Map.class);
            Object rm = cp == null ? null : cp.get("rmId");
            owner = rm == null ? null : String.valueOf(rm).strip();
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) {
                throw ApiException.notFound(("counterparty-service holds no counterparty #%s (deal %s), so its owning "
                        + "RM cannot be established — the withdrawal is refused (owner-only)")
                        .formatted(app.getCounterpartyId(), app.getReference()));
            }
            throw new ApiException(HttpStatus.BAD_GATEWAY, ("%s, so the owning RM of deal %s cannot be established — "
                    + "the withdrawal is refused (owner-only)").formatted(UpstreamErrors.reason("counterparty-service", e),
                    app.getReference()));
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, ("counterparty-service is unavailable (%s), so the owning "
                    + "RM of deal %s cannot be established — the withdrawal is refused (owner-only)")
                    .formatted(UpstreamErrors.reason("counterparty-service", e), app.getReference()));
        }
        String others = withdrawOverrideRoles.isEmpty() ? ""
                : ", or a holder of " + HumanText.list(new ArrayList<>(withdrawOverrideRoles));
        if (owner == null || owner.isEmpty()) {
            throw ApiException.forbiddenAutonomy(("deal %s's counterparty records no owning RM, so nobody may withdraw "
                    + "it as its owner (owner-only)%s; an RM head assigns the counterparty an owner first "
                    + "(ownership REASSIGN)").formatted(app.getReference(),
                    others.isEmpty() ? "" : " — only" + others.substring(4)));
        }
        if (!owner.equalsIgnoreCase(actor)) {
            throw ApiException.forbiddenAutonomy(("deal %s is owned by RM '%s': only its owning RM%s may withdraw it "
                    + "(owner-only), and '%s' is not; if %s is unavailable or has left, an RM head reassigns the "
                    + "counterparty (ownership REASSIGN) and the new owner withdraws").formatted(app.getReference(),
                    owner, others, actor, owner));
        }
    }

    /**
     * {@code helix.origination.lifecycle.reconcile-roles} (opt-in, default empty = any named X-Actor): when set, the
     * reconcile caller must hold one of the roles. Resolved through the directory, fail CLOSED (an outage is 403).
     */
    private void requireReconcileRole(String actor) {
        if (reconcileRoles.isEmpty()) return;
        Set<String> held = roles.rolesFor(actor);   // fail-closed outage: 403
        if (held == null || held.stream().noneMatch(reconcileRoles::contains)) {
            throw ApiException.forbiddenAutonomy(("'%s' holds none of the roles a lifecycle reconcile requires (%s)")
                    .formatted(actor, HumanText.list(new ArrayList<>(reconcileRoles))));
        }
    }

    /**
     * Sweep-now ({@code POST /api/applications/lifecycle/outbox/sweep}): a SERVICE principal, or an operator holding
     * one of {@code helix.origination.lifecycle-outbox.sweep-roles} (default CREDIT_OPS). Fail CLOSED. The sweep is
     * recorded under the name that asked for it: one {@code LIFECYCLE_OUTBOX_SWEPT} line (subject LifecycleOutbox /
     * sweep) — {@code audit.human} for an operator, {@code audit.engine} with {@code requestedBy} for a SERVICE
     * caller (a SYSTEM act is never stamped HUMAN) — after the sweep, in its own short transaction.
     */
    public Map<String, Object> sweepOutbox(String rawActor, Set<String> sweepRoles) {
        String actor = rawActor == null ? "" : rawActor.strip();
        if (actor.isEmpty()) {
            throw ApiException.badRequest("X-Actor is required: an outbox sweep is recorded under the name that asked for it");
        }
        PrincipalKind kind = kindOf(actor);   // fail-closed outage: 403
        if (kind != PrincipalKind.SERVICE) {
            if (kind != PrincipalKind.HUMAN) {
                throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: an outbox sweep is run by a "
                        + "SERVICE principal or a named operator").formatted(actor, kind == null ? "unresolved" : kind));
            }
            Set<String> held = roles.rolesFor(actor);
            if (held == null || held.stream().noneMatch(sweepRoles::contains)) {
                throw ApiException.forbiddenAutonomy(("'%s' holds none of the roles an outbox sweep requires (%s)")
                        .formatted(actor, HumanText.list(new ArrayList<>(new TreeSet<>(sweepRoles)))));
            }
        }
        Map<String, Object> out = outbox.sweep();
        log.info("lifecycle outbox sweep-now by {} ({}): {}", actor, kind, out);
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("requestedBy", actor);
        d.put("requestedByKind", kind.name());
        d.putAll(out);
        String summary = "Lifecycle outbox sweep-now: %s attempted (%s delivered, %s refused, %s failed, %s pending)"
                .formatted(out.get("attempted"), out.get("DELIVERED"), out.get("REFUSED"), out.get("FAILED"),
                        out.get("PENDING"));
        try {
            tx.executeWithoutResult(s -> {
                if (kind == PrincipalKind.SERVICE) {
                    audit.engine("LIFECYCLE_OUTBOX_SWEPT", "LifecycleOutbox", "sweep", summary, d);
                } else {
                    audit.human(actor, "LIFECYCLE_OUTBOX_SWEPT", "LifecycleOutbox", "sweep", summary, d);
                }
            });
        } catch (RuntimeException e) {
            log.warn("LIFECYCLE_OUTBOX_SWEPT could not be stamped for {} ({})", actor, e.getMessage());
        }
        return out;
    }

    public List<Map<String, Object>> outboxRows(String ref, String status) {
        return outbox.list(ref, status);
    }

    /**
     * The ADMIN path's principal kind, for the audit (an AI agent may not type a status at all). The directory's
     * refusal propagates (fail-closed outage: 403), and a kind it cannot state is refused — never read as HUMAN,
     * which would let an AI agent type a status and stamp a SERVICE write as a person's.
     */
    private PrincipalKind adminKind(String actor) {
        PrincipalKind kind = kindOf(actor);
        if (kind == null) {
            throw ApiException.forbiddenAutonomy(("the principal kind of '%s' cannot be resolved (the actor directory "
                    + "cannot answer) — an application status is typed only under a resolved principal kind")
                    .formatted(actor));
        }
        if (kind == PrincipalKind.AI_AGENT) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' is an AI_AGENT principal: an application status is "
                    + "never typed by an AI agent");
        }
        return kind;
    }

    /** Stamps APPLICATION_LIFECYCLE_REFUSED (SYSTEM, its own short transaction) for a refused status PATCH. */
    private void stampPatchRefused(LoanApplication app, String requested, String actor, String refusal,
                                   String message) {
        String who = actor == null ? "" : actor.strip();
        PrincipalKind kind = callerKind(who);
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("refusal", refusal);
        d.put("path", patchMode.admin() ? "ADMIN_STATUS_PATCH" : "WITHDRAW");
        d.put("caller", who);
        d.put("callerKind", kind == null ? "UNRESOLVED" : kind.name());
        d.put("from", app.getStatus());
        d.put("requested", requested);
        d.put("statusBasis", app.getStatusBasis());
        d.put("message", message);
        try {
            tx.executeWithoutResult(s -> audit.engine("APPLICATION_LIFECYCLE_REFUSED", "Application",
                    app.getReference(), "Status PATCH refused (" + refusal + ")", d));
        } catch (RuntimeException ex) {
            log.warn("APPLICATION_LIFECYCLE_REFUSED could not be stamped for {} ({})", app.getReference(),
                    ex.getMessage());
        }
    }

    /** One short transaction: re-read, 409 STATUS_MOVED if it moved, write, audit by the caller's REAL kind. */
    private LoanApplication writeTyped(LoanApplication before, String target, String actor, String basis,
                                       PrincipalKind kind, String path, List<LifecycleOutbox.Queued> outboxIds) {
        LoanApplication saved = tx.execute(s -> {
            LoanApplication app = applications.findById(before.getId()).orElseThrow(
                    () -> ApiException.notFound("No application: " + before.getReference()));
            if (!Objects.equals(app.getStatus(), before.getStatus())
                    || !Objects.equals(app.getStatusBasis(), before.getStatusBasis())) {
                return null;
            }
            String from = app.getStatus();
            app.setStatus(target);
            app.setStatusBasis(basis);
            app.setStatusDecisionId(null);
            app.setStatusChangedAt(Instant.now());
            app.setStatusAttributedTo(actor);
            LoanApplication out = applications.save(app);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("from", from);
            d.put("to", target);
            d.put("path", path);
            d.put("statusBasis", basis);
            d.put("principalKind", kind.name());
            d.put("priorBasis", before.getStatusBasis());
            String summary = "Status %s -> %s".formatted(from, target);
            if (kind == PrincipalKind.SERVICE) {
                d.put("actor", actor);
                audit.engine("APPLICATION_STATUS_CHANGED", "Application", app.getReference(), summary, d);
            } else {
                audit.human(actor, "APPLICATION_STATUS_CHANGED", "Application", app.getReference(), summary, d);
            }
            if (outboxIds != null) {
                outboxIds.addAll(outbox.enqueueWithdrawn(app.getReference()));
                // Theme J: the WITHDRAWN notice, beside the withdrawal's outbox rows in this transaction.
                recordWithdrawnNotice(out, actor);
            }
            return out;
        });
        if (saved == null) {
            throw ApiException.conflict(("STATUS_MOVED: deal %s's status moved while the PATCH was being checked (it "
                    + "was %s) — nothing was written").formatted(before.getReference(), before.getStatus()));
        }
        return saved;
    }

    /**
     * After a WITHDRAWN commit (LIFECYCLE-PLAN 3.4): the outbox rows the withdrawal wrote (workflow's evidence and
     * decision-service's withdrawn endpoint) are delivered at once, as {@link #SELF}, outside any transaction, both
     * fail-soft but never silent (WARN, LIFECYCLE_SYNC_FAILED on this trail, the returned X-Helix-Lifecycle value);
     * what is not delivered stays in the outbox for the sweep ({@link LifecycleOutbox}).
     */
    String syncWithdrawn(String ref, List<LifecycleOutbox.Queued> outboxIds) {
        if (!outbox.workflowConfigured()) {
            syncFailed(ref, "workflow-service", 0, "the workflow client is not configured");
        }
        return outbox.deliverNow(ref, outboxIds);
    }

    private void syncFailed(String ref, String target, int httpStatus, String message) {
        log.warn("LIFECYCLE_SYNC_FAILED {} -> {} (APPLICATION_WITHDRAWN): {} {}", ref, target, httpStatus, message);
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("target", target);
        d.put("act", "APPLICATION_WITHDRAWN");
        d.put("httpStatus", httpStatus);
        d.put("message", message);
        try {
            tx.executeWithoutResult(s -> audit.engine("LIFECYCLE_SYNC_FAILED", "Application", ref,
                    "WITHDRAWN could not be delivered to " + target, d));
        } catch (RuntimeException e) {
            log.warn("LIFECYCLE_SYNC_FAILED could not be stamped for {} ({})", ref, e.getMessage());
        }
    }

    /** The act that produces a status, for the STATUS_IS_DERIVED text. */
    static String producedBy(ApplicationStatus s) {
        return switch (s) {
            case PENDING_APPROVAL -> "the ROUTED event (decision-service routing a credit decision for approval)";
            case APPROVED, CONDITIONALLY_APPROVED, DECLINED ->
                    "the DECIDED event (a named person's binding credit decision)";
            case RETURNED -> "the DECIDED event of a REFER (a send-back for rework)";
            case DRAFT, INTAKE -> "origination's create";
            case SPREADING -> "a spread of the deal's financials";
            case RATING, CAPITAL, PRICING -> "no product act yet (the ADMIN test-stack fixture only)";
            case DISBURSED -> "the drawdown act (P0-1d/e; the ADMIN test-stack fixture only)";
            case WITHDRAWN -> "the WITHDRAWN PATCH";
        };
    }
}
