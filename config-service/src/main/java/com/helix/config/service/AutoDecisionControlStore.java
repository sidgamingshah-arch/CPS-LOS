package com.helix.config.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.autodecision.AutoDecisionPolicyValidator;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.MasterRecordRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * BDB H.5 — the store behind the automated-decision kill switch, {@code AUTO_DECISION_CONTROL} (one master record per
 * scope: {@code ALL}, {@code PACK:<code>}, {@code SCHEME:<scheme>[@<pack>]}). The ONE source of truth for "is this
 * automated lane suspended" (it absorbed {@code AUTO_DECISION_SUSPENSION}, V2.160).
 *
 * <p>Written ONLY by decision-service ({@code helix.auto-decision-control.writers}, a SERVICE principal), which holds the
 * credit-route lock while it writes a suspension so the very next route reads it. The person on whose behalf it acts is
 * re-checked here, in-process, against the enum's roles (an ACTION_ROLE override cannot widen it): a named HUMAN — never
 * a system / engine name, a declared SERVICE or AI_AGENT principal — holding CRO or CREDIT_HEAD.</p>
 * <ul>
 *   <li><b>suspend</b> — one person, at once: a new ACTIVE version of the scope's line (maker = checker = that person:
 *       owner decision 5 makes suspension a single-person act); any PENDING resumption of the scope is rejected, since
 *       it was requested against a state that no longer holds.</li>
 *   <li><b>resume</b> — maker-checker on the ordinary master engine: a PENDING version {@code suspended: false}
 *       pinned to the ACTIVE version it would lift ({@code basedOnVersion}); approved or rejected by a DIFFERENT person
 *       (the engine's maker ≠ checker, 403). An approval of a request whose base moved is 409.</li>
 * </ul>
 * <p>The generic master submit / approve paths refuse this type (DecisioningMasterValidator), so the roles cannot be
 * bypassed there.</p>
 */
@Service
public class AutoDecisionControlStore {

    static final String TYPE = AutoDecisionPolicyValidator.CONTROL_TYPE;
    private static final String ACTIVE = "ACTIVE";
    private static final String PENDING = "PENDING_APPROVAL";
    private static final String INACTIVE = "INACTIVE";
    private static final String REJECTED = "REJECTED";

    private final MasterRecordRepository repo;
    private final MasterDataService masters;
    private final GovernanceControlAuthority authority;
    private final AuditService audit;
    private final Set<String> writers;

    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.db.KeyedLock keyedLock;

    public AutoDecisionControlStore(MasterRecordRepository repo, MasterDataService masters,
                                    GovernanceControlAuthority authority, AuditService audit,
                                    @Value("${helix.auto-decision-control.writers:system.decision-service}") String writers) {
        this.repo = repo;
        this.masters = masters;
        this.authority = authority;
        this.audit = audit;
        this.writers = Arrays.stream(writers.split(",")).map(String::strip).filter(s -> !s.isEmpty())
                .map(s -> s.toLowerCase(Locale.ROOT)).collect(Collectors.toUnmodifiableSet());
    }

    /** 400 with no X-Actor; 403 unless the caller is a SERVICE principal on the writers list. */
    public void requireWriter(String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required");
        String a = actor.strip();
        if (PrincipalKind.byName(a) != PrincipalKind.SERVICE || !writers.contains(a.toLowerCase(Locale.ROOT))) {
            throw ApiException.forbiddenAutonomy("The automated-decision kill switch is written only by "
                    + HumanText.sorted(writers) + " (decision-service /api/auto-decision/control, which holds the"
                    + " credit-route lock); '" + a + "' may not");
        }
    }

    /** The person behind the act: named, a HUMAN principal, holding one of the action's roles (in-process). */
    String requirePerson(String person, ProtectedAction action) {
        if (ActorIdentity.isAbsent(person)) {
            throw ApiException.badRequest("onBehalfOf (the named person) is required");
        }
        String p = person.strip();
        PrincipalKind byName = PrincipalKind.byName(p);
        PrincipalKind declared = authority.declaredKind(p);
        Set<String> roles = authority.rolesFor(p);
        PrincipalKind kind = byName != null ? byName
                : declared == PrincipalKind.SERVICE ? PrincipalKind.SERVICE
                : declared == PrincipalKind.AI_AGENT || roles.contains(PrincipalKind.AI_AGENT_ROLE) ? PrincipalKind.AI_AGENT
                : PrincipalKind.HUMAN;
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("'" + p + "' is a " + kind + " principal: the automated-decision kill"
                    + " switch is a person's act (" + action.key() + ")");
        }
        if (roles.stream().noneMatch(action.allowedRoles()::contains)) {
            throw ApiException.forbiddenAutonomy("'" + p + "' does not hold a role permitted to " + action.key()
                    + " (needs one of " + HumanText.sorted(action.allowedRoles()) + "; has " + HumanText.sorted(roles) + ")");
        }
        return p;
    }

    // ================================================================ reads

    @Transactional(readOnly = true)
    public Map<String, Object> state() {
        List<Map<String, Object>> active = new ArrayList<>();
        for (MasterRecord r : repo.findByMasterTypeAndStatusOrderByRecordKeyAsc(TYPE, ACTIVE)) active.add(view(r));
        List<Map<String, Object>> pending = new ArrayList<>();
        for (MasterRecord r : repo.findByMasterTypeOrderByRecordKeyAsc(TYPE)) {
            if (PENDING.equals(r.getStatus())) pending.add(view(r));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("masterType", TYPE);
        out.put("active", active);
        out.put("pendingResumptions", pending);
        out.put("suspendedScopes", active.stream().filter(v -> Boolean.TRUE.equals(v.get("suspended")))
                .map(v -> v.get("recordKey")).toList());
        return out;
    }

    @Transactional(readOnly = true)
    public List<Map<String, Object>> history(String recordKey) {
        return repo.findByMasterTypeAndRecordKeyOrderByVersionDesc(TYPE, recordKey).stream().map(AutoDecisionControlStore::view).toList();
    }

    // ================================================================ writes (SERVICE-only callers)

    /** One person suspends a scope, at once. */
    @Transactional
    public Map<String, Object> suspend(String scope, String packCode, String schemeCode, String reason, String person) {
        lock();
        String who = requirePerson(person, ProtectedAction.AUTO_DECISION_SUSPEND);
        Map<String, Object> payload = new LinkedHashMap<>();
        String sc = scope == null ? "" : scope.trim().toUpperCase(Locale.ROOT);
        payload.put("scope", sc);
        if (packCode != null && !packCode.isBlank()) payload.put("packCode", packCode.trim());
        if (schemeCode != null && !schemeCode.isBlank()) payload.put("schemeCode", schemeCode.trim());
        payload.put("suspended", true);
        payload.put("reason", reason == null ? null : reason.trim());
        List<String> problems = AutoDecisionPolicyValidator.controlProblems(null, payload);
        if (!problems.isEmpty()) throw ApiException.badRequest("Cannot suspend: " + HumanText.list(problems));
        String key = AutoDecisionPolicyValidator.controlKey(sc, (String) payload.get("packCode"), (String) payload.get("schemeCode"));
        payload.put("suspendedBy", who);
        payload.put("suspendedAt", Instant.now().toString());
        // A pending resumption was requested against the state this suspension replaces: it no longer applies.
        List<Long> stale = new ArrayList<>();
        for (MasterRecord r : versions(key)) {
            if (!PENDING.equals(r.getStatus())) continue;
            r.setStatus(REJECTED);
            r.setChecker("system.config-service");
            r.setCheckerAt(Instant.now());
            r.setComment("Superseded: " + who + " suspended " + key + " again before this resumption was decided");
            repo.save(r);
            stale.add(r.getId());
        }
        MasterRecord prev = activeOf(key);
        if (prev != null) {
            prev.setStatus(INACTIVE);
            repo.save(prev);
        }
        MasterRecord m = new MasterRecord();
        m.setMasterType(TYPE);
        m.setRecordKey(key);
        m.setJurisdiction(null);
        m.setPayload(payload);
        m.setStatus(ACTIVE);
        m.setVersion(nextVersion(key));
        m.setMaker(who);
        m.setMakerAt(Instant.now());
        m.setChecker(who);
        m.setCheckerAt(Instant.now());
        m.setComment(clip("Suspended by one person (owner decision 5): " + payload.get("reason")));
        MasterRecord saved = repo.save(m);
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("recordKey", key);
        d.put("version", saved.getVersion());
        d.put("scope", sc);
        d.put("packCode", payload.get("packCode"));
        d.put("schemeCode", payload.get("schemeCode"));
        d.put("reason", payload.get("reason"));
        d.put("supersededPendingResumptions", stale);
        audit.human(who, "AUTO_DECISION_SUSPENDED", "Master:" + TYPE, key,
                "%s suspended the automated decision lane %s: %s".formatted(who, key, payload.get("reason")), d);
        return view(saved);
    }

    /** A person requests the resumption of a suspended scope (the maker). */
    @Transactional
    public Map<String, Object> requestResume(String recordKey, String reason, String person) {
        lock();
        String who = requirePerson(person, ProtectedAction.AUTO_DECISION_RESUME);
        if (reason == null || reason.trim().length() < 10) {
            throw ApiException.badRequest("A resumption needs a reason (at least 10 characters)");
        }
        MasterRecord current = activeOf(recordKey);
        if (current == null) throw ApiException.notFound("No kill-switch record " + recordKey);
        if (!Boolean.TRUE.equals(current.getPayload().get("suspended"))) {
            throw ApiException.conflict("AUTO_DECISION_NOT_SUSPENDED: " + recordKey + " is not suspended; there is nothing to resume");
        }
        for (MasterRecord r : versions(recordKey)) {
            if (PENDING.equals(r.getStatus())) {
                throw ApiException.conflict("AUTO_DECISION_RESUME_PENDING: a resumption of " + recordKey + " requested by "
                        + r.getMaker() + " (record " + r.getId() + ") awaits a second person's decision");
            }
        }
        Map<String, Object> payload = new LinkedHashMap<>(current.getPayload());
        payload.remove("suspendedBy");
        payload.remove("suspendedAt");
        payload.put("suspended", false);
        payload.put("reason", reason.trim());
        payload.put("basedOnVersion", current.getVersion());
        payload.put("requestedBy", who);
        MasterRecord saved = masters.submit(TYPE, recordKey, null, payload, who, clip("Resumption requested: " + reason.trim()));
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("recordKey", recordKey);
        d.put("requestId", saved.getId());
        d.put("basedOnVersion", current.getVersion());
        d.put("reason", reason.trim());
        audit.human(who, "AUTO_DECISION_RESUME_REQUESTED", "Master:" + TYPE, recordKey,
                "%s requested the resumption of %s (a second person must approve): %s".formatted(who, recordKey, reason.trim()), d);
        return view(saved);
    }

    /** A DIFFERENT person approves or rejects a pending resumption (the checker). */
    @Transactional
    public Map<String, Object> decideResume(Long requestId, boolean approve, String comment, String person) {
        lock();
        String who = requirePerson(person, ProtectedAction.AUTO_DECISION_RESUME);
        MasterRecord req = repo.findById(requestId).orElseThrow(() -> ApiException.notFound("No resumption request " + requestId));
        if (!TYPE.equals(req.getMasterType())) throw ApiException.notFound("No resumption request " + requestId);
        if (!PENDING.equals(req.getStatus())) {
            throw ApiException.conflict("Resumption request " + requestId + " is " + req.getStatus() + ", not pending");
        }
        if (ActorIdentity.same(who, req.getMaker())) {
            throw ApiException.forbiddenAutonomy("The person who requested a resumption cannot decide it (" + who
                    + " requested " + req.getRecordKey() + "); a second CRO or Head of Credit must");
        }
        MasterRecord current = activeOf(req.getRecordKey());
        Object based = req.getPayload().get("basedOnVersion");
        if (approve && (current == null || !(based instanceof Number n) || n.intValue() != current.getVersion())) {
            throw ApiException.conflict("AUTO_DECISION_CONTROL_MOVED: " + req.getRecordKey() + " moved since this"
                    + " resumption was requested (requested against v" + based + ", now "
                    + (current == null ? "none" : "v" + current.getVersion()) + "); reject it and request again");
        }
        String note = comment == null || comment.isBlank() ? null : comment.trim();
        MasterRecord out = approve ? masters.approve(requestId, who, note) : masters.reject(requestId, who, note);
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("recordKey", req.getRecordKey());
        d.put("requestId", requestId);
        d.put("requestedBy", req.getMaker());
        d.put("comment", note);
        audit.human(who, approve ? "AUTO_DECISION_RESUMED" : "AUTO_DECISION_RESUME_REJECTED", "Master:" + TYPE,
                req.getRecordKey(), approve
                        ? "%s approved %s's resumption of %s: automated decisions under it may run again".formatted(who, req.getMaker(), req.getRecordKey())
                        : "%s rejected %s's resumption of %s: it stays suspended".formatted(who, req.getMaker(), req.getRecordKey()), d);
        return view(out);
    }

    // ================================================================ internals

    private void lock() {
        if (keyedLock != null) keyedLock.lock("master-records", "all");   // the master engine's own lock
    }

    private List<MasterRecord> versions(String key) {
        return repo.findByMasterTypeAndRecordKeyAndJurisdictionIsNull(TYPE, key);
    }

    private MasterRecord activeOf(String key) {
        return repo.findFirstByMasterTypeAndRecordKeyAndJurisdictionIsNullAndStatusOrderByVersionDesc(TYPE, key, ACTIVE)
                .orElse(null);
    }

    private int nextVersion(String key) {
        return versions(key).stream().mapToInt(MasterRecord::getVersion).max().orElse(0) + 1;
    }

    private static String clip(String s) {
        return s == null ? null : s.length() > 250 ? s.substring(0, 250) : s;
    }

    static Map<String, Object> view(MasterRecord r) {
        Map<String, Object> v = new LinkedHashMap<>();
        Map<String, Object> p = r.getPayload() == null ? Map.of() : r.getPayload();
        v.put("id", r.getId());
        v.put("recordKey", r.getRecordKey());
        v.put("version", r.getVersion());
        v.put("status", r.getStatus());
        v.put("scope", p.get("scope"));
        v.put("packCode", p.get("packCode"));
        v.put("schemeCode", p.get("schemeCode"));
        v.put("suspended", p.get("suspended"));
        v.put("reason", p.get("reason"));
        v.put("basedOnVersion", p.get("basedOnVersion"));
        v.put("maker", r.getMaker());
        v.put("makerAt", r.getMakerAt());
        v.put("checker", r.getChecker());
        v.put("checkerAt", r.getCheckerAt());
        v.put("comment", r.getComment());
        return v;
    }
}
