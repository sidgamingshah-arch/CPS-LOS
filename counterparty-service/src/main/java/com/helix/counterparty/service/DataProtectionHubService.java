package com.helix.counterparty.service;

import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.privacy.ConfigMasters;
import com.helix.common.privacy.DataProtection;
import com.helix.common.privacy.DataProtectionService;
import com.helix.common.privacy.PiiMaskingPolicy;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.util.References;
import com.helix.common.web.ApiException;
import com.helix.counterparty.client.DataProtectionPeers;
import com.helix.counterparty.entity.DataSubjectRequest;
import com.helix.counterparty.entity.RetentionSweep;
import com.helix.counterparty.repo.DataSubjectRequestRepository;
import com.helix.counterparty.repo.RetentionSweepRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The data-protection hub (G3, DPDP Act 2023), in counterparty-service because it owns the borrower-side personal data
 * and the counterparty reference every other service's personal data hangs off. It orchestrates; each service acts on
 * its own declared categories through helix-common's {@code /api/data-protection} ({@link DataProtectionService}).
 *
 * <ul>
 *   <li><b>Overview</b> — the governed masters (PROCESSING_PURPOSE, CONSENT_RECORD, RETENTION_RULE, LEGAL_HOLD,
 *       PII_MASKING_POLICY) and every service's personal-data inventory (a service that cannot be read is
 *       NOT_STATED, never zero).</li>
 *   <li><b>Retention sweep</b> — a DRY RUN by default (PREVIEWED: what each service would archive / anonymise, what a
 *       legal hold blocks); executed only when a named person holding {@code data-protection-approve} approves it, never
 *       the requester; each service re-checks every row against the rules and holds it reads again itself.</li>
 *   <li><b>Data-subject requests</b> — the register (ACCESS / CORRECTION / ERASURE, received and due dates, a named
 *       handler, status); an access export fanned out read-only across the services with the consents on record; an
 *       erasure assessed per row (refused with the reason under a legal or regulatory retention obligation, a legal
 *       hold, or a purpose still served), proposed by the handler and executed on a second person's approval.</li>
 *   <li><b>Masking</b> — the effective PII_MASKING_POLICY for a reader (master, else BUILT_IN_DEFAULT).</li>
 * </ul>
 * <p>Nothing here changes a figure of record, and no audit trail is ever in scope.</p>
 */
@Service
public class DataProtectionHubService {

    public static final Set<String> REQUEST_TYPES = Set.of("ACCESS", "CORRECTION", "ERASURE");
    public static final Set<String> OUTCOMES = Set.of("FULFILLED", "PARTIALLY_FULFILLED", "REFUSED");
    public static final List<String> IDENTIFIER_KINDS = List.of("COUNTERPARTY_REF", "PAN", "NAME", "EMAIL", "APPLICATION_REF", "INDIVIDUAL_REF");
    /**
     * The identifiers an ERASURE acts on, each a subject reference the services' rows hang off: the counterparty, and
     * (Theme P) the person in the individuals register. An erasure is assessed, planned, executed and completed over
     * EVERY one the request names, so a person's own rows are refused or erased with their reasons, never left out.
     */
    public static final List<String> ERASURE_SUBJECT_KINDS = List.of("COUNTERPARTY_REF", "INDIVIDUAL_REF");

    private final DataProtectionService local;
    private final DataProtectionPeers peers;
    private final RetentionSweepRepository sweeps;
    private final DataSubjectRequestRepository requests;
    private final ActorDirectory roles;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final ConfigMasters config;
    private final ObjectProvider<KeyedLock> keyedLock;
    private final int dsrDueDays;

    public DataProtectionHubService(DataProtectionService local, DataProtectionPeers peers, RetentionSweepRepository sweeps,
                                    DataSubjectRequestRepository requests, ActorDirectory roles, AuditService audit,
                                    PlatformTransactionManager txm,
                                    @Value("${helix.config-service.base-url:}") String configUrl,
                                    ObjectProvider<KeyedLock> keyedLock,
                                    @Value("${helix.data-protection.dsr-due-days:30}") int dsrDueDays) {
        this.local = local;
        this.peers = peers;
        this.sweeps = sweeps;
        this.requests = requests;
        this.roles = roles;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.config = new ConfigMasters(configUrl);
        this.keyedLock = keyedLock;
        this.dsrDueDays = Math.max(1, dsrDueDays);
    }

    // ------------------------------------------------------------------ overview / masking / consents

    public Map<String, Object> overview() {
        Map<String, Object> out = new LinkedHashMap<>();
        Map<String, Object> masters = new LinkedHashMap<>();
        for (String type : List.of(DataProtection.PURPOSE, DataProtection.CONSENT, DataProtection.RETENTION,
                DataProtection.LEGAL_HOLD, PiiMaskingPolicy.MASTER_TYPE)) {
            ConfigMasters.Read r = config.listActive(type);
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("state", r.ok() ? "READ" : "NOT_STATED");
            m.put("count", r.ok() ? r.records().size() : null);
            m.put("reason", r.reason());
            masters.put(type, m);
        }
        out.put("masters", masters);
        List<Map<String, Object>> services = new ArrayList<>();
        Map<String, Object> self = new LinkedHashMap<>();
        self.put("service", local.service());
        self.put("state", "READ");
        self.put("inventory", local.inventory());
        services.add(self);
        for (String svc : peers.names()) {
            DataProtectionPeers.Call c = peers.get(svc, "/api/data-protection/inventory");
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("service", svc);
            m.put("state", c.ok() ? "READ" : "NOT_STATED");
            m.put("inventory", c.body());
            m.put("reason", c.reason());
            services.add(m);
        }
        out.put("services", services);
        out.put("dsrDueDays", dsrDueDays);
        out.put("statement", "Data protection (DPDP Act 2023): purposes, consents, retention rules and legal holds are "
                + "governed masters (maker-checker). A sweep is a dry run until a second person approves it; nothing here "
                + "changes a figure of record or touches an audit trail.");
        return out;
    }

    public Map<String, Object> masking(String actor) {
        ConfigMasters.Read r = config.listActive(PiiMaskingPolicy.MASTER_TYPE);
        Map<String, Object> policy = null;
        Integer version = null;
        if (r.ok()) {
            for (ConfigMasters.Rec rec : r.records()) {
                if (PiiMaskingPolicy.RECORD_KEY.equals(rec.recordKey())) {
                    policy = rec.payload();
                    version = rec.version();
                }
            }
        }
        String source = policy != null ? "MASTER" : "BUILT_IN_DEFAULT";
        if (policy == null) policy = PiiMaskingPolicy.defaults();
        Set<String> held = actor == null || actor.isBlank() ? Set.of() : safeRoles(actor.strip());
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("policy", policy);
        out.put("source", source);
        out.put("version", version);
        out.put("reason", r.ok() ? null : r.reason());
        out.put("actor", actor);
        out.put("roles", new ArrayList<>(held));
        out.put("unmasked", PiiMaskingPolicy.unmasked(policy, held));
        return out;
    }

    public List<Map<String, Object>> consents(String subjectRef) {
        ConfigMasters.Read r = config.listActive(DataProtection.CONSENT);
        if (!r.ok()) throw new ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                "The consent records could not be read (" + r.reason() + ")");
        List<Map<String, Object>> out = new ArrayList<>();
        for (ConfigMasters.Rec rec : r.records()) {
            Map<String, Object> p = rec.payload();
            if (subjectRef != null && !subjectRef.isBlank()) {
                String s = String.valueOf(p.get("subjectRef"));
                String c = String.valueOf(p.get("counterpartyRef"));
                if (!subjectRef.strip().equalsIgnoreCase(s) && !subjectRef.strip().equalsIgnoreCase(c)) continue;
            }
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("recordKey", rec.recordKey());
            m.put("version", rec.version());
            m.put("status", DataProtection.consentStatus(p));
            m.put("capturedBy", rec.maker());
            m.put("approvedBy", rec.checker());
            m.putAll(p);
            out.add(m);
        }
        return out;
    }

    // ------------------------------------------------------------------ retention sweeps

    @SuppressWarnings("unchecked")
    public Map<String, Object> requestSweep(String asOfText, String note, String actorHeader) {
        return requestSweep(asOfText, note, null, actorHeader);
    }

    /** A sweep, optionally SCOPED to one counterparty reference (only that subject's rows are assessed and acted on). */
    public Map<String, Object> requestSweep(String asOfText, String note, String subjectRef, String actorHeader) {
        String scope = subjectRef == null || subjectRef.isBlank() ? null : subjectRef.strip();
        String actor = person(actorHeader, "a retention sweep is requested by a named person");
        roles.require(actor, ProtectedAction.DATA_PROTECTION_MANAGE);
        LocalDate asOf = date(asOfText);
        List<Map<String, Object>> services = new ArrayList<>();
        int due = 0;
        int held = 0;
        int notAssessed = 0;
        Map<String, Object> mine;
        try {
            mine = local.preview(asOf, scope);
        } catch (ApiException e) {
            throw e;
        }
        services.add(sweepEntry(local.service(), true, mine, null));
        for (String svc : peers.names()) {
            DataProtectionPeers.Call c = scope == null
                    ? peers.get(svc, "/api/data-protection/retention/preview?asOf={d}", asOf.toString())
                    : peers.get(svc, "/api/data-protection/retention/preview?asOf={d}&subjectRef={s}", asOf.toString(), scope);
            services.add(sweepEntry(svc, c.ok(), c.body(), c.reason()));
        }
        for (Map<String, Object> s : services) {
            if (!"READ".equals(s.get("state"))) {
                notAssessed++;
                continue;
            }
            for (Map<String, Object> cat : (List<Map<String, Object>>) s.getOrDefault("categories", List.of())) {
                due += num(cat.get("dueRows"));
                held += num(cat.get("blockedByLegalHold"));
            }
        }
        int dueRows = due;
        int heldRows = held;
        int missing = notAssessed;
        return tx.execute(st -> {
            RetentionSweep sw = new RetentionSweep();
            sw.setReference(References.forRetentionSweep());
            sw.setStatus(RetentionSweep.PREVIEWED);
            sw.setAsOf(asOf);
            sw.setDueRows(dueRows);
            sw.setHeldRows(heldRows);
            sw.setServicesNotAssessed(missing);
            sw.setRequestedBy(actor);
            sw.setRequestedAt(Instant.now());
            sw.setNote(cut(note, 1000));
            Map<String, Object> plan = new LinkedHashMap<>();
            plan.put("services", services);
            plan.put("dryRun", true);
            plan.put("scope", scope);
            sw.setPlan(plan);
            RetentionSweep saved = sweeps.save(sw);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("asOf", asOf.toString());
            detail.put("dueRows", dueRows);
            detail.put("blockedByLegalHold", heldRows);
            detail.put("servicesNotAssessed", missing);
            detail.put("dryRun", true);
            audit.human(actor, "RETENTION_SWEEP_PREVIEWED", "RetentionSweep", saved.getReference(),
                    "Retention sweep %s previewed (dry run): %d rows due, %d blocked by legal hold".formatted(
                            saved.getReference(), dueRows, heldRows), detail);
            return sweepView(saved);
        });
    }

    private static Map<String, Object> sweepEntry(String svc, boolean ok, Map<String, Object> body, String reason) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("service", svc);
        m.put("state", ok ? "READ" : "NOT_STATED");
        m.put("reason", reason);
        m.put("categories", ok && body != null ? body.getOrDefault("categories", List.of()) : List.of());
        if (ok && body != null) m.put("holdsInForce", body.get("holdsInForce"));
        return m;
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> decideSweep(Long id, boolean approve, String note, String actorHeader) {
        String actor = person(actorHeader, "a retention sweep is " + (approve ? "approved" : "rejected") + " by a named person");
        roles.require(actor, ProtectedAction.DATA_PROTECTION_APPROVE);
        if (!approve && (note == null || note.isBlank())) throw ApiException.badRequest("a reason is required to reject a sweep");
        RetentionSweep claimed = tx.execute(st -> {
            KeyedLock lock = keyedLock.getIfAvailable();
            if (lock != null) lock.lock("dp-sweep", id);
            RetentionSweep sw = sweeps.findById(id).orElseThrow(() -> ApiException.notFound("No retention sweep " + id));
            if (approve && sw.getAsOf() != null && sw.getAsOf().isAfter(LocalDate.now(ZoneOffset.UTC))) {
                throw ApiException.conflict("AS_OF_IN_FUTURE: sweep " + sw.getReference() + " was previewed as of " + sw.getAsOf()
                        + ", a forecast; only a sweep as of today or earlier is executed");
            }
            if (!RetentionSweep.PREVIEWED.equals(sw.getStatus())) {
                throw ApiException.conflict("Sweep " + sw.getReference() + " is " + sw.getStatus() + "; only a PREVIEWED sweep is decided");
            }
            if (actor.equalsIgnoreCase(sw.getRequestedBy())) {
                throw ApiException.forbiddenAutonomy("The person who requested sweep " + sw.getReference() + " ("
                        + sw.getRequestedBy() + ") cannot " + (approve ? "approve its execution" : "reject it")
                        + ": a second person decides (maker ≠ checker)");
            }
            sw.setStatus(approve ? RetentionSweep.EXECUTING : RetentionSweep.REJECTED);
            sw.setDecidedBy(actor);
            sw.setDecidedAt(Instant.now());
            sw.setDecisionNote(cut(note, 1000));
            sweeps.save(sw);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("requestedBy", sw.getRequestedBy());
            detail.put("note", sw.getDecisionNote());
            audit.human(actor, approve ? "RETENTION_SWEEP_APPROVED" : "RETENTION_SWEEP_REJECTED", "RetentionSweep",
                    sw.getReference(), "Retention sweep %s %s by %s".formatted(sw.getReference(),
                            approve ? "approved for execution" : "rejected", actor), detail);
            return sw;
        });
        if (!approve) return sweepView(claimed);
        // execute OUTSIDE any transaction: each service acts on its own rows, re-checking every one
        List<Map<String, Object>> results = new ArrayList<>();
        int applied = 0;
        int refused = 0;
        boolean incomplete = false;
        for (Map<String, Object> s : (List<Map<String, Object>>) claimed.getPlan().getOrDefault("services", List.of())) {
            String svc = String.valueOf(s.get("service"));
            if (!"READ".equals(s.get("state"))) {
                results.add(Map.of("service", svc, "state", "NOT_ASSESSED", "reason", "the preview could not read this service"));
                incomplete = true;
                continue;
            }
            List<Map<String, Object>> plan = new ArrayList<>();
            for (Map<String, Object> cat : (List<Map<String, Object>>) s.getOrDefault("categories", List.of())) {
                List<String> ids = (List<String>) cat.getOrDefault("dueIds", List.of());
                if (ids == null || ids.isEmpty()) continue;
                plan.add(Map.of("dataCategory", cat.get("dataCategory"), "ids", ids));
            }
            if (plan.isEmpty()) {
                results.add(Map.of("service", svc, "state", "NOTHING_DUE"));
                continue;
            }
            Map<String, Object> body = executeOn(svc, claimed.getReference(), DataProtectionService.RETENTION, actor, scopeOf(claimed),
                    plan, claimed.getAsOf());
            results.add(body);
            if (!"EXECUTED".equals(body.get("state"))) incomplete = true;
            applied += num(body.get("applied"));
            refused += num(body.get("refused"));
        }
        int a = applied;
        int r = refused;
        boolean partial = incomplete || r > 0;
        return tx.execute(st -> {
            RetentionSweep sw = sweeps.findById(id).orElseThrow();
            sw.setStatus(partial ? RetentionSweep.PARTIAL : RetentionSweep.EXECUTED);
            Map<String, Object> res = new LinkedHashMap<>();
            res.put("services", results);
            res.put("applied", a);
            res.put("refused", r);
            sw.setResult(res);
            sweeps.save(sw);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("applied", a);
            detail.put("refused", r);
            detail.put("approvedBy", actor);
            audit.engine("RETENTION_SWEEP_EXECUTED", "RetentionSweep", sw.getReference(),
                    "Retention sweep %s executed on %s's approval: %d rows acted on, %d refused at execution".formatted(
                            sw.getReference(), actor, a, r), detail);
            return sweepView(sw);
        });
    }

    private Map<String, Object> executeOn(String svc, String runRef, String mode, String onBehalfOf, String subjectRef,
                                          List<Map<String, Object>> plan, LocalDate asOf) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("service", svc);
        if (svc.equals(local.service())) {
            List<DataProtectionService.PlanItem> items = new ArrayList<>();
            for (Map<String, Object> p : plan) {
                @SuppressWarnings("unchecked")
                List<String> ids = (List<String>) p.get("ids");
                items.add(new DataProtectionService.PlanItem(String.valueOf(p.get("dataCategory")), ids));
            }
            try {
                Map<String, Object> out = local.execute(runRef, mode, onBehalfOf, subjectRef, items, DataProtectionPeers.ACTOR,
                        asOf);
                m.put("state", "EXECUTED");
                m.putAll(out);
            } catch (ApiException e) {
                m.put("state", "FAILED");
                m.put("reason", e.getMessage());
            }
            return m;
        }
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("runRef", runRef);
        body.put("mode", mode);
        body.put("onBehalfOf", onBehalfOf);
        body.put("subjectRef", subjectRef);
        body.put("asOf", asOf == null ? null : asOf.toString());
        body.put("plan", plan);
        DataProtectionPeers.Call c = peers.post(svc, "/api/data-protection/execute", body);
        if (c.ok()) {
            m.put("state", "EXECUTED");
            m.putAll(c.body());
        } else {
            m.put("state", "FAILED");
            m.put("reason", c.reason());
        }
        return m;
    }

    private static String scopeOf(RetentionSweep s) {
        Object v = s.getPlan() == null ? null : s.getPlan().get("scope");
        return v == null || String.valueOf(v).isBlank() ? null : String.valueOf(v);
    }

    public List<Map<String, Object>> listSweeps() {
        return sweeps.findTop50ByOrderByIdDesc().stream().map(DataProtectionHubService::sweepView).toList();
    }

    public Map<String, Object> sweep(Long id) {
        return sweepView(sweeps.findById(id).orElseThrow(() -> ApiException.notFound("No retention sweep " + id)));
    }

    static Map<String, Object> sweepView(RetentionSweep s) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", s.getId());
        m.put("reference", s.getReference());
        m.put("status", s.getStatus());
        m.put("dryRun", RetentionSweep.PREVIEWED.equals(s.getStatus()) || RetentionSweep.REJECTED.equals(s.getStatus()));
        m.put("asOf", s.getAsOf() == null ? null : s.getAsOf().toString());
        m.put("scope", scopeOf(s));
        m.put("dueRows", s.getDueRows());
        m.put("heldRows", s.getHeldRows());
        m.put("servicesNotAssessed", s.getServicesNotAssessed());
        m.put("requestedBy", s.getRequestedBy());
        m.put("requestedAt", s.getRequestedAt());
        m.put("note", s.getNote());
        m.put("decidedBy", s.getDecidedBy());
        m.put("decidedAt", s.getDecidedAt());
        m.put("decisionNote", s.getDecisionNote());
        m.put("plan", s.getPlan());
        m.put("result", s.getResult());
        return m;
    }

    // ------------------------------------------------------------------ data-subject requests

    public record RegisterRequest(String requestType, String subjectName, Map<String, Object> identifiers, String channel,
                                  String details, String receivedOn, String handler) {
    }

    public Map<String, Object> register(RegisterRequest req, String actorHeader) {
        String actor = person(actorHeader, "a data-subject request is registered by a named person");
        roles.require(actor, ProtectedAction.DATA_PROTECTION_MANAGE);
        if (req == null) throw ApiException.badRequest("a request body is required");
        String type = req.requestType() == null ? "" : req.requestType().strip().toUpperCase(Locale.ROOT);
        if (!REQUEST_TYPES.contains(type)) throw ApiException.badRequest("requestType must be ACCESS, CORRECTION or ERASURE");
        if (req.subjectName() == null || req.subjectName().isBlank()) throw ApiException.badRequest("subjectName is required");
        Map<String, Object> ids = new LinkedHashMap<>();
        if (req.identifiers() != null) {
            for (Map.Entry<String, Object> e : req.identifiers().entrySet()) {
                String k = e.getKey() == null ? "" : e.getKey().strip().toUpperCase(Locale.ROOT);
                if (!IDENTIFIER_KINDS.contains(k)) {
                    throw ApiException.badRequest("identifier '" + e.getKey() + "' is not one of " + String.join(", ", IDENTIFIER_KINDS));
                }
                if (e.getValue() != null && !String.valueOf(e.getValue()).isBlank()) ids.put(k, String.valueOf(e.getValue()).strip());
            }
        }
        if (ids.isEmpty()) throw ApiException.badRequest("at least one identifier is required (" + String.join(", ", IDENTIFIER_KINDS) + ")");
        if ("ERASURE".equals(type) && erasureSubjects(ids).isEmpty()) {
            throw ApiException.badRequest("an ERASURE names the COUNTERPARTY_REF or the INDIVIDUAL_REF (or both) the "
                    + "person's data is held under");
        }
        LocalDate received = req.receivedOn() == null || req.receivedOn().isBlank() ? LocalDate.now(ZoneOffset.UTC) : date(req.receivedOn());
        String handler = req.handler() == null || req.handler().isBlank() ? actor : req.handler().strip();
        if (!handler.equals(actor)) requireHandler(handler);
        return tx.execute(st -> {
            DataSubjectRequest r = new DataSubjectRequest();
            r.setReference(References.forDataSubjectRequest());
            r.setRequestType(type);
            r.setSubjectName(cut(req.subjectName().strip(), 200));
            r.setIdentifiers(ids);
            r.setChannel(cut(req.channel(), 40));
            r.setDetails(cut(req.details(), 2000));
            r.setReceivedOn(received);
            r.setDueOn(received.plusDays(dsrDueDays));
            r.setStatus(DataSubjectRequest.RECEIVED);
            r.setHandler(handler);
            r.setRegisteredBy(actor);
            r.setRegisteredAt(Instant.now());
            DataSubjectRequest saved = requests.save(r);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("requestType", type);
            detail.put("handler", handler);
            detail.put("dueOn", saved.getDueOn().toString());
            detail.put("identifierKinds", new ArrayList<>(ids.keySet()));
            audit.human(actor, "DSR_REGISTERED", "DataSubjectRequest", saved.getReference(),
                    "%s request %s registered; due %s, handled by %s".formatted(type, saved.getReference(), saved.getDueOn(), handler),
                    detail);
            return dsrView(saved);
        });
    }

    public Map<String, Object> assign(Long id, String handler, String actorHeader) {
        String actor = person(actorHeader, "a data-subject request is assigned by a named person");
        roles.require(actor, ProtectedAction.DATA_PROTECTION_MANAGE);
        if (handler == null || handler.isBlank()) throw ApiException.badRequest("handler is required");
        String h = handler.strip();
        requireHandler(h);
        return tx.execute(st -> {
            KeyedLock lock = keyedLock.getIfAvailable();
            if (lock != null) lock.lock("dp-dsr", id);
            DataSubjectRequest r = dsr(id);
            if (DataSubjectRequest.COMPLETED.equals(r.getStatus())) throw ApiException.conflict(r.getReference() + " is COMPLETED");
            String before = r.getHandler();
            r.setHandler(h);
            requests.save(r);
            audit.human(actor, "DSR_ASSIGNED", "DataSubjectRequest", r.getReference(),
                    "%s handler %s → %s".formatted(r.getReference(), before, h), Map.of("from", before, "to", h));
            return dsrView(r);
        });
    }

    /** The access export: every service's rows for the subject (read-only) and the consents on record. */
    @SuppressWarnings("unchecked")
    public Map<String, Object> export(Long id, String actorHeader) {
        String actor = person(actorHeader, "a data-subject export is generated by a named person");
        roles.require(actor, ProtectedAction.DATA_PROTECTION_MANAGE);
        DataSubjectRequest r = dsr(id);
        Map<String, Object> ids = r.getIdentifiers() == null ? Map.of() : r.getIdentifiers();
        List<Map<String, Object>> services = new ArrayList<>();
        int rows = 0;
        for (String svc : allServices()) {
            Map<String, Object> s = new LinkedHashMap<>();
            s.put("service", svc);
            List<Map<String, Object>> matches = new ArrayList<>();
            List<String> failures = new ArrayList<>();
            for (Map.Entry<String, Object> e : ids.entrySet()) {
                Map<String, Object> body;
                if (svc.equals(local.service())) {
                    body = local.subject(e.getKey(), String.valueOf(e.getValue()));
                } else {
                    DataProtectionPeers.Call c = peers.get(svc, "/api/data-protection/subject?kind={k}&value={v}", e.getKey(), e.getValue());
                    if (!c.ok()) {
                        failures.add(e.getKey() + ": " + c.reason());
                        continue;
                    }
                    body = c.body();
                }
                for (Map<String, Object> cat : (List<Map<String, Object>>) body.getOrDefault("categories", List.of())) {
                    if (num(cat.get("count")) == 0) continue;
                    Map<String, Object> mm = new LinkedHashMap<>(cat);
                    mm.put("matchedOn", e.getKey());
                    matches.add(mm);
                    rows += num(cat.get("count"));
                }
            }
            s.put("state", failures.isEmpty() ? "READ" : matches.isEmpty() ? "NOT_STATED" : "PARTIAL");
            s.put("failures", failures);
            s.put("categories", matches);
            services.add(s);
        }
        List<Map<String, Object>> consents;
        String consentState = "READ";
        try {
            consents = ids.containsKey("COUNTERPARTY_REF") ? consents(String.valueOf(ids.get("COUNTERPARTY_REF"))) : List.of();
        } catch (ApiException e) {
            consents = List.of();
            consentState = "NOT_STATED: " + e.getMessage();
        }
        int total = rows;
        List<Map<String, Object>> cs = consents;
        String cstate = consentState;
        return tx.execute(st -> {
            DataSubjectRequest row = dsr(id);
            row.setExportCount(row.getExportCount() + 1);
            row.setExportedAt(Instant.now());
            if (DataSubjectRequest.RECEIVED.equals(row.getStatus())) row.setStatus(DataSubjectRequest.IN_PROGRESS);
            requests.save(row);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("rows", total);
            detail.put("services", services.stream().map(x -> x.get("service") + ":" + x.get("state")).toList());
            detail.put("consents", cs.size());
            audit.human(actor, "DSR_EXPORT_GENERATED", "DataSubjectRequest", row.getReference(),
                    "Export for %s: %d rows across the services, %d consent records (read-only)".formatted(row.getReference(),
                            total, cs.size()), detail);
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("request", dsrView(row));
            out.put("generatedAt", Instant.now().toString());
            out.put("generatedBy", actor);
            out.put("services", services);
            out.put("consents", cs);
            out.put("consentState", cstate);
            out.put("rowCount", total);
            out.put("statement", "Read-only export of the personal data the platform holds for this person, by service and "
                    + "category, with the consents on record. Audit trails are summarised by the trail itself, not exported.");
            return out;
        });
    }

    /**
     * Per service, subject and row: ERASABLE, or REFUSED with the reason. Read-only. Every subject the request names
     * ({@link #ERASURE_SUBJECT_KINDS}) is assessed in every service; each category carries the {@code subjectRef} it was
     * assessed for. A service that cannot be read for one of them is NOT_STATED and the assessment incomplete.
     */
    @SuppressWarnings("unchecked")
    public Map<String, Object> erasureAssessment(Long id) {
        DataSubjectRequest r = dsr(id);
        if (!"ERASURE".equals(r.getRequestType())) throw ApiException.conflict(r.getReference() + " is not an ERASURE request");
        List<String> subjects = erasureSubjects(r.getIdentifiers());
        if (subjects.isEmpty()) {
            throw ApiException.conflict(r.getReference() + " names no COUNTERPARTY_REF or INDIVIDUAL_REF to assess");
        }
        List<Map<String, Object>> services = new ArrayList<>();
        int erasable = 0;
        int refused = 0;
        boolean incomplete = false;
        for (String svc : allServices()) {
            Map<String, Object> s = new LinkedHashMap<>();
            s.put("service", svc);
            List<Map<String, Object>> cats = new ArrayList<>();
            List<String> failures = new ArrayList<>();
            for (String subjectRef : subjects) {
                Map<String, Object> body = null;
                if (svc.equals(local.service())) {
                    try {
                        body = local.erasureAssessment(subjectRef, null);
                    } catch (ApiException e) {
                        failures.add(subjectRef + ": " + e.getMessage());
                    }
                } else {
                    DataProtectionPeers.Call c = peers.get(svc, "/api/data-protection/erasure/assessment?subjectRef={s}", subjectRef);
                    if (c.ok()) body = c.body();
                    else failures.add(subjectRef + ": " + c.reason());
                }
                if (body == null) continue;
                for (Map<String, Object> c : (List<Map<String, Object>>) body.getOrDefault("categories", List.of())) {
                    Map<String, Object> cat = new LinkedHashMap<>(c);
                    cat.put("subjectRef", subjectRef);
                    cats.add(cat);
                    erasable += num(c.get("erasable"));
                    refused += num(c.get("refused"));
                }
            }
            if (failures.isEmpty()) {
                s.put("state", "READ");
            } else {
                s.put("state", "NOT_STATED");
                s.put("reason", String.join("; ", failures));
                incomplete = true;
            }
            s.put("categories", cats);
            services.add(s);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("request", dsrView(r));
        out.put("subjectRef", subjects.get(0));
        out.put("subjectRefs", subjects);
        out.put("services", services);
        out.put("erasable", erasable);
        out.put("refused", refused);
        out.put("complete", !incomplete);
        out.put("statement", "Erasure is refused, with the reason, where a legal or regulatory retention obligation or a "
                + "legal hold applies, or where the purpose is still being served. An erasable row is anonymised only on a "
                + "second person's approval; the audit trail is never erased.");
        return out;
    }

    /** The subject references an ERASURE names, in {@link #ERASURE_SUBJECT_KINDS} order (blank values left out). */
    static List<String> erasureSubjects(Map<String, Object> ids) {
        List<String> out = new ArrayList<>();
        if (ids == null) return out;
        for (String kind : ERASURE_SUBJECT_KINDS) {
            Object v = ids.get(kind);
            if (v == null || String.valueOf(v).isBlank()) continue;
            String ref = String.valueOf(v).strip();
            if (out.stream().noneMatch(ref::equalsIgnoreCase)) out.add(ref);
        }
        return out;
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> proposeErasure(Long id, String actorHeader) {
        String actor = person(actorHeader, "an erasure is proposed by a named person");
        roles.require(actor, ProtectedAction.DATA_PROTECTION_MANAGE);
        Map<String, Object> assessment = erasureAssessment(id);
        if (!Boolean.TRUE.equals(assessment.get("complete"))) {
            throw ApiException.conflict("Not every service could be assessed; an erasure is proposed only on a complete assessment");
        }
        Map<String, Object> plan = new LinkedHashMap<>();
        List<Map<String, Object>> services = new ArrayList<>();
        for (Map<String, Object> s : (List<Map<String, Object>>) assessment.get("services")) {
            // one plan entry per (service, subject): each service executes an erasure for ONE subject reference
            Map<String, List<Map<String, Object>>> bySubject = new LinkedHashMap<>();
            for (Map<String, Object> c : (List<Map<String, Object>>) s.getOrDefault("categories", List.of())) {
                List<String> ids = new ArrayList<>();
                for (Map<String, Object> row : (List<Map<String, Object>>) c.getOrDefault("rows", List.of())) {
                    if ("ERASABLE".equals(row.get("verdict"))) ids.add(String.valueOf(row.get("id")));
                }
                if (!ids.isEmpty()) {
                    bySubject.computeIfAbsent(String.valueOf(c.get("subjectRef")), k -> new ArrayList<>())
                            .add(Map.of("dataCategory", c.get("dataCategory"), "ids", ids));
                }
            }
            for (Map.Entry<String, List<Map<String, Object>>> e : bySubject.entrySet()) {
                services.add(Map.of("service", s.get("service"), "subjectRef", e.getKey(), "plan", e.getValue()));
            }
        }
        plan.put("services", services);
        Map<String, Object> asmt = new LinkedHashMap<>(assessment);
        asmt.remove("request");   // the request view is not part of the frozen plan (and holds instants)
        plan.put("assessment", asmt);
        return tx.execute(st -> {
            KeyedLock lock = keyedLock.getIfAvailable();
            if (lock != null) lock.lock("dp-dsr", id);
            DataSubjectRequest r = dsr(id);
            if (DataSubjectRequest.COMPLETED.equals(r.getStatus()) || DataSubjectRequest.ERASURE_EXECUTED.equals(r.getStatus())) {
                throw ApiException.conflict(r.getReference() + " is " + r.getStatus());
            }
            if (!actor.equalsIgnoreCase(r.getHandler())) {
                throw ApiException.forbiddenAutonomy("Only the request's handler (" + r.getHandler() + ") proposes its erasure");
            }
            r.setErasurePlan(plan);
            r.setErasureProposedBy(actor);
            r.setStatus(DataSubjectRequest.ERASURE_PROPOSED);
            requests.save(r);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("erasable", assessment.get("erasable"));
            detail.put("refused", assessment.get("refused"));
            audit.human(actor, "DSR_ERASURE_PROPOSED", "DataSubjectRequest", r.getReference(),
                    "Erasure proposed for %s: %s rows erasable, %s refused".formatted(r.getReference(),
                            assessment.get("erasable"), assessment.get("refused")), detail);
            return dsrView(r);
        });
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> approveErasure(Long id, String note, String actorHeader) {
        String actor = person(actorHeader, "an erasure is approved by a named person");
        roles.require(actor, ProtectedAction.DATA_PROTECTION_APPROVE);
        DataSubjectRequest claimed = tx.execute(st -> {
            KeyedLock lock = keyedLock.getIfAvailable();
            if (lock != null) lock.lock("dp-dsr", id);
            DataSubjectRequest r = dsr(id);
            if (!DataSubjectRequest.ERASURE_PROPOSED.equals(r.getStatus())) {
                throw ApiException.conflict(r.getReference() + " has no proposed erasure (" + r.getStatus() + ")");
            }
            if (actor.equalsIgnoreCase(r.getErasureProposedBy())) {
                throw ApiException.forbiddenAutonomy("The person who proposed the erasure (" + r.getErasureProposedBy()
                        + ") cannot approve it: a second person decides (maker ≠ checker)");
            }
            r.setErasureApprovedBy(actor);
            r.setStatus(DataSubjectRequest.ERASURE_EXECUTED);
            requests.save(r);
            audit.human(actor, "DSR_ERASURE_APPROVED", "DataSubjectRequest", r.getReference(),
                    "Erasure for %s approved by %s".formatted(r.getReference(), actor), Map.of("note", note == null ? "" : note));
            return r;
        });
        // a plan proposed before an erasure could name a person carries no subjectRef: it was the COUNTERPARTY_REF's
        String legacySubject = String.valueOf(claimed.getIdentifiers().get("COUNTERPARTY_REF"));
        List<Map<String, Object>> results = new ArrayList<>();
        int applied = 0;
        int refused = 0;
        for (Map<String, Object> s : (List<Map<String, Object>>) claimed.getErasurePlan().getOrDefault("services", List.of())) {
            String subjectRef = s.get("subjectRef") == null ? legacySubject : String.valueOf(s.get("subjectRef"));
            Map<String, Object> res = executeOn(String.valueOf(s.get("service")), claimed.getReference(),
                    DataProtectionService.ERASURE, actor, subjectRef, (List<Map<String, Object>>) s.get("plan"), null);
            res.put("subjectRef", subjectRef);
            results.add(res);
            applied += num(res.get("applied"));
            refused += num(res.get("refused"));
        }
        int a = applied;
        int rf = refused;
        return tx.execute(st -> {
            DataSubjectRequest r = dsr(id);
            Map<String, Object> res = new LinkedHashMap<>();
            res.put("services", results);
            res.put("applied", a);
            res.put("refused", rf);
            r.setErasureResult(res);
            requests.save(r);
            audit.engine("DSR_ERASURE_EXECUTED", "DataSubjectRequest", r.getReference(),
                    "Erasure for %s executed on %s's approval: %d rows anonymised, %d refused at execution".formatted(
                            r.getReference(), actor, a, rf), Map.of("applied", a, "refused", rf));
            return dsrView(r);
        });
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> complete(Long id, String outcome, String note, String actorHeader) {
        String actor = person(actorHeader, "a data-subject request is completed by a named person");
        roles.require(actor, ProtectedAction.DATA_PROTECTION_MANAGE);
        String o = outcome == null ? "" : outcome.strip().toUpperCase(Locale.ROOT);
        if (!OUTCOMES.contains(o)) throw ApiException.badRequest("outcome must be FULFILLED, PARTIALLY_FULFILLED or REFUSED");
        if (note == null || note.isBlank()) throw ApiException.badRequest("a note is required: what was provided, corrected, erased or refused, and why");
        Map<String, Object> assessment = null;
        DataSubjectRequest pre = dsr(id);
        if ("ERASURE".equals(pre.getRequestType()) && "FULFILLED".equals(o)) {
            assessment = erasureAssessment(id);
            int refusedRows = num(assessment.get("refused"));
            if (refusedRows > 0) {
                throw ApiException.conflict("ERASURE_REFUSED_IN_PART: " + refusedRows + " rows are kept under a retention "
                        + "obligation, a legal hold or a purpose still served (see the erasure assessment); record the request "
                        + "PARTIALLY_FULFILLED or REFUSED with those reasons");
            }
        }
        Map<String, Object> asmt = assessment;
        return tx.execute(st -> {
            KeyedLock lock = keyedLock.getIfAvailable();
            if (lock != null) lock.lock("dp-dsr", id);
            DataSubjectRequest r = dsr(id);
            if (DataSubjectRequest.COMPLETED.equals(r.getStatus())) throw ApiException.conflict(r.getReference() + " is already COMPLETED");
            if (DataSubjectRequest.ERASURE_PROPOSED.equals(r.getStatus())) {
                throw ApiException.conflict(r.getReference() + " has an erasure awaiting approval; decide it first");
            }
            if (!actor.equalsIgnoreCase(r.getHandler())) {
                throw ApiException.forbiddenAutonomy("Only the request's handler (" + r.getHandler() + ") completes it");
            }
            r.setOutcome(o);
            r.setOutcomeNote(cut(note.strip(), 2000));
            r.setCompletedBy(actor);
            r.setCompletedAt(Instant.now());
            r.setStatus(DataSubjectRequest.COMPLETED);
            requests.save(r);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("outcome", o);
            detail.put("requestType", r.getRequestType());
            detail.put("onTime", !LocalDate.now(ZoneOffset.UTC).isAfter(r.getDueOn()));
            if (asmt != null) detail.put("refusedRows", asmt.get("refused"));
            audit.human(actor, "DSR_COMPLETED", "DataSubjectRequest", r.getReference(),
                    "%s completed %s".formatted(r.getReference(), o), detail);
            return dsrView(r);
        });
    }

    public List<Map<String, Object>> listRequests() {
        return requests.findTop200ByOrderByIdDesc().stream().map(DataProtectionHubService::dsrView).toList();
    }

    public Map<String, Object> request(Long id) {
        return dsrView(dsr(id));
    }

    static Map<String, Object> dsrView(DataSubjectRequest r) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", r.getId());
        m.put("reference", r.getReference());
        m.put("requestType", r.getRequestType());
        m.put("subjectName", r.getSubjectName());
        m.put("identifiers", r.getIdentifiers());
        m.put("channel", r.getChannel());
        m.put("details", r.getDetails());
        m.put("receivedOn", r.getReceivedOn() == null ? null : r.getReceivedOn().toString());
        m.put("dueOn", r.getDueOn() == null ? null : r.getDueOn().toString());
        boolean open = !DataSubjectRequest.COMPLETED.equals(r.getStatus());
        m.put("overdue", open && r.getDueOn() != null && LocalDate.now(ZoneOffset.UTC).isAfter(r.getDueOn()));
        m.put("status", r.getStatus());
        m.put("handler", r.getHandler());
        m.put("registeredBy", r.getRegisteredBy());
        m.put("registeredAt", r.getRegisteredAt());
        m.put("exportCount", r.getExportCount());
        m.put("exportedAt", r.getExportedAt());
        m.put("erasureProposedBy", r.getErasureProposedBy());
        m.put("erasureApprovedBy", r.getErasureApprovedBy());
        m.put("erasureResult", r.getErasureResult());
        m.put("outcome", r.getOutcome());
        m.put("outcomeNote", r.getOutcomeNote());
        m.put("completedBy", r.getCompletedBy());
        m.put("completedAt", r.getCompletedAt());
        return m;
    }

    // ------------------------------------------------------------------ helpers

    private List<String> allServices() {
        List<String> out = new ArrayList<>();
        out.add(local.service());
        out.addAll(peers.names());
        return out;
    }

    private DataSubjectRequest dsr(Long id) {
        return requests.findById(id).orElseThrow(() -> ApiException.notFound("No data-subject request " + id));
    }

    private void requireHandler(String handler) {
        PrincipalKind k = roles.principalKind(handler);
        if (k != PrincipalKind.HUMAN) throw ApiException.forbiddenAutonomy("The handler '" + handler + "' is a " + k + " principal, not a person");
        roles.require(handler, ProtectedAction.DATA_PROTECTION_MANAGE);
    }

    private String person(String actorHeader, String why) {
        if (actorHeader == null || actorHeader.isBlank()) throw ApiException.badRequest("X-Actor is required: " + why);
        String actor = actorHeader.strip();
        PrincipalKind kind = roles.principalKind(actor);
        if (kind != PrincipalKind.HUMAN) throw ApiException.forbiddenAutonomy("'" + actor + "' is a " + kind + " principal: " + why);
        return actor;
    }

    private Set<String> safeRoles(String actor) {
        try {
            Set<String> r = roles.rolesFor(actor);
            return r == null ? Set.of() : r;
        } catch (Exception e) {
            return Set.of();
        }
    }

    private static LocalDate date(String s) {
        if (s == null || s.isBlank()) return LocalDate.now(ZoneOffset.UTC);
        try {
            return LocalDate.parse(s.strip());
        } catch (Exception e) {
            throw ApiException.badRequest("a date is yyyy-mm-dd");
        }
    }

    private static int num(Object o) {
        return o instanceof Number n ? n.intValue() : 0;
    }

    private static String cut(String s, int n) {
        return s == null ? null : s.length() > n ? s.substring(0, n) : s;
    }
}
