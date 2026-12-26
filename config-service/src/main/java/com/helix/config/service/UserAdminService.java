package com.helix.config.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.auth.PasswordHasher;
import com.helix.common.db.KeyedLock;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.common.web.UpstreamErrors;
import com.helix.config.client.RbacCachePushClient;
import com.helix.config.client.UserAdminReadClient;
import com.helix.config.entity.ApiClientCredential;
import com.helix.config.entity.AppUser;
import com.helix.config.entity.AuthSession;
import com.helix.config.entity.LanguageDefaultSwitch;
import com.helix.config.entity.LoginLockout;
import com.helix.config.entity.MasterRecord;
import com.helix.config.entity.RulePack;
import com.helix.config.entity.UserChange;
import com.helix.config.repo.ApiClientCredentialRepository;
import com.helix.config.repo.AppUserRepository;
import com.helix.config.repo.LanguageDefaultSwitchRepository;
import com.helix.config.repo.LoginLockoutRepository;
import com.helix.config.repo.MasterRecordRepository;
import com.helix.config.repo.RulePackRepository;
import com.helix.config.repo.UserChangeRepository;
import com.helix.config.security.AccessAdminAuthority;
import com.helix.config.security.LoginSecurityService;
import com.helix.config.security.SessionRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.security.SecureRandom;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;
import java.util.TreeSet;
import java.util.regex.Pattern;

/**
 * U4 lane d: user administration — joiner, mover and leaver as ONE governed act over a person's ACTOR_ROLE record,
 * USER_HIERARCHY record and built-in login row.
 *
 * <ul>
 *   <li><b>Propose.</b> A person holding {@link ProtectedAction#USER_ADMIN_PROPOSE} (ACCESS_ADMIN, by the enum), never
 *       the person the change is about, with a reason. One PENDING change per person ({@code KeyedLock("user-admin",
 *       key)} first, and the partial unique index). The change pins the person's ACTOR_ROLE and USER_HIERARCHY
 *       versions.</li>
 *   <li><b>Approve.</b> A DIFFERENT person holding {@link ProtectedAction#USER_ADMIN_APPROVE}, never the subject. A
 *       leaver's (or an RM-removing mover's) blockers are read from their owners BEFORE the transaction (an outage of a
 *       blocking section is 502, a blocker 409); then ONE transaction whose first statement is
 *       {@code lockAll(master-records/all, user-admin/<key>, login/<username>)} re-checks the change, the proposer, the
 *       pins, the validation, the local blockers and the ACCESS_ADMIN minimum, and writes every record through
 *       {@link MasterDataService#applyUserChange}, the login row, and (a leaver) the end of every registered session.
 *       A joiner's initial credential is generated here and answered ONCE to the approver; only its hash is kept.</li>
 *   <li><b>Reject / withdraw.</b> The checker rejects with a comment; the proposer withdraws with a reason. Nothing
 *       but the change moves.</li>
 * </ul>
 *
 * <p>The act writes nothing outside config-service: it never moves an RM of record, a task, a pool or an API client;
 * it names the existing act that does. It never holds or logs a credential.</p>
 */
@Service
public class UserAdminService {

    public static final String JOINER = "JOINER";
    public static final String MOVER = "MOVER";
    public static final String LEAVER = "LEAVER";
    public static final Set<String> KINDS = Set.of(JOINER, MOVER, LEAVER);

    public static final String PENDING = "PENDING";
    public static final String APPLIED = "APPLIED";
    public static final String REJECTED = "REJECTED";
    public static final String WITHDRAWN = "WITHDRAWN";

    public static final int MIN_REASON = 10;
    public static final int MAX_REASON = 500;
    /** Roles a person may never hold through this act: the AI marker and the read-only service grant. */
    public static final Set<String> NOT_FOR_PERSONS = Set.of(PrincipalKind.AI_AGENT_ROLE, "REPORT_READER_SERVICE");
    static final String ACCESS_ADMIN = GovernanceControlAuthority.ACCESS_ADMIN_ROLE;
    static final String RM = "RM";
    static final int MAX_CHAIN = 20;
    /** An unambiguous alphabet for the one-time initial credential (no 0/O, 1/l/I). */
    private static final String ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789";
    private static final int CREDENTIAL_LENGTH = 20;
    private static final Pattern KEY = Pattern.compile("[a-z0-9._-]{3,80}");
    private static final Set<String> JOINER_FIELDS = Set.of("kind", "actorKey", "username", "displayName", "roles",
            "orgUnit", "hierarchy", "login", "reason");
    private static final Set<String> MOVER_FIELDS = Set.of("kind", "actorKey", "displayName", "roles", "orgUnit",
            "hierarchy", "reason");
    private static final Set<String> LEAVER_FIELDS = Set.of("kind", "actorKey", "reason");
    private static final Set<String> HIERARCHY_FIELDS = Set.of("supervisor", "department", "role");
    private static final String ACTOR_ROLE = "ACTOR_ROLE";
    private static final String USER_HIERARCHY = "USER_HIERARCHY";
    private static final String ACTIVE = "ACTIVE";
    private static final String RECORD_PENDING = "PENDING_APPROVAL";

    static {
        // lockAll refuses an unregistered namespace (even on SQLite); lock() registers only when first called.
        KeyedLock.register("user-admin");
        KeyedLock.register("master-records");
        KeyedLock.register("login");
        KeyedLock.register("auth-revocation");
    }

    private static final Logger log = LoggerFactory.getLogger(UserAdminService.class);
    private static final SecureRandom RANDOM = new SecureRandom();

    private final UserChangeRepository changes;
    private final MasterDataService masters;
    private final MasterRecordRepository records;
    private final AppUserRepository users;
    private final LoginLockoutRepository lockouts;
    private final RulePackRepository rulePacks;
    private final LanguageDefaultSwitchRepository languageSwitches;
    private final ApiClientCredentialRepository clientCredentials;
    private final GovernanceControlAuthority governance;
    private final AccessAdminAuthority people;
    private final OrgStructureValidator org;
    private final SessionRegistry sessions;
    private final UserAdminReadClient reads;
    private final RbacCachePushClient rbacPush;
    private final KeyedLock keyedLock;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final int minAccessAdmins;
    private final int credentialHours;
    private final String securityMode;

    public UserAdminService(UserChangeRepository changes, MasterDataService masters, MasterRecordRepository records,
                            AppUserRepository users, LoginLockoutRepository lockouts, RulePackRepository rulePacks,
                            LanguageDefaultSwitchRepository languageSwitches,
                            ApiClientCredentialRepository clientCredentials, GovernanceControlAuthority governance,
                            AccessAdminAuthority people, OrgStructureValidator org, SessionRegistry sessions,
                            UserAdminReadClient reads, RbacCachePushClient rbacPush, KeyedLock keyedLock,
                            AuditService audit,
                            PlatformTransactionManager txManager,
                            @Value("${helix.user-admin.min-access-admins:2}") int minAccessAdmins,
                            @Value("${helix.user-admin.initial-credential-hours:72}") int credentialHours,
                            @Value("${helix.security.mode:none}") String securityMode) {
        this.changes = changes;
        this.masters = masters;
        this.records = records;
        this.users = users;
        this.lockouts = lockouts;
        this.rulePacks = rulePacks;
        this.languageSwitches = languageSwitches;
        this.clientCredentials = clientCredentials;
        this.governance = governance;
        this.people = people;
        this.org = org;
        this.sessions = sessions;
        this.reads = reads;
        this.rbacPush = rbacPush;
        this.keyedLock = keyedLock;
        this.audit = audit;
        this.tx = new TransactionTemplate(txManager);
        // May only be raised: clamped to 2..10.
        this.minAccessAdmins = Math.max(2, Math.min(10, minAccessAdmins));
        this.credentialHours = Math.max(1, Math.min(168, credentialHours));
        this.securityMode = securityMode == null ? "none" : securityMode.strip().toLowerCase(Locale.ROOT);
        log.info("User administration: ACCESS_ADMIN minimum {} (helix.user-admin.min-access-admins), an initial "
                + "credential expires {} h after approval if unused, built-in logins {}", this.minAccessAdmins,
                this.credentialHours, builtInLogins() ? "managed by the act" : "not managed (the identity provider owns credentials)");
    }

    /** False under oidc / ldap: the identity provider owns credentials, so the act writes no login row. */
    boolean builtInLogins() {
        return !"oidc".equals(securityMode) && !"ldap".equals(securityMode);
    }

    public int minAccessAdmins() {
        return minAccessAdmins;
    }

    // ================================================================== reads

    /** Every person (ACTIVE ACTOR_ROLE record of a person) and every login row with no record. */
    public Map<String, Object> people(String actor) {
        people.require(actor, ProtectedAction.ACCESS_REPORT_READ, "read the people and their access");
        Map<String, List<MasterRecord>> byKey = activeRoleRecordsByKey();
        Map<String, MasterRecord> hierarchy = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
        for (MasterRecord r : masters.listActive(USER_HIERARCHY)) {
            if (r.getJurisdiction() == null || !hierarchy.containsKey(r.getRecordKey())) hierarchy.put(r.getRecordKey(), r);
        }
        Map<String, List<AppUser>> logins = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
        for (AppUser u : users.findAll()) logins.computeIfAbsent(u.getActorKey(), k -> new ArrayList<>()).add(u);
        Map<String, UserChange> pending = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
        for (UserChange c : changes.findByStatusOrderByIdDesc(PENDING)) pending.putIfAbsent(c.getActorKey(), c);
        Instant now = Instant.now();
        List<Map<String, Object>> rows = new ArrayList<>();
        Set<String> seen = new TreeSet<>(String.CASE_INSENSITIVE_ORDER);
        for (Map.Entry<String, List<MasterRecord>> e : byKey.entrySet()) {
            String key = e.getKey();
            if (!isPerson(key)) continue;
            seen.add(key);
            rows.add(personRow(key, e.getValue(), hierarchy.get(key), logins.getOrDefault(key, List.of()),
                    pending.get(key), now, null));
        }
        for (Map.Entry<String, List<AppUser>> e : logins.entrySet()) {
            if (seen.contains(e.getKey())) continue;
            rows.add(personRow(e.getKey(), List.of(), hierarchy.get(e.getKey()), e.getValue(), pending.get(e.getKey()),
                    now, "LOGIN_WITHOUT_ROLE_RECORD"));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("people", rows);
        out.put("count", rows.size());
        out.put("accessAdmins", accessAdminHolders().size());
        out.put("minAccessAdmins", minAccessAdmins);
        out.put("builtInLogins", builtInLogins());
        out.put("note", "The people are the ACTIVE ACTOR_ROLE records of persons (service and AI principals stay in "
                + "Master Data). A generic Master Data edit of a person's ACTOR_ROLE bypasses this act's leaver blockers "
                + "and the ACCESS_ADMIN minimum.");
        return out;
    }

    private Map<String, Object> personRow(String key, List<MasterRecord> roleRecords, MasterRecord hier,
                                          List<AppUser> logins, UserChange pending, Instant now, String flag) {
        Map<String, Object> m = new LinkedHashMap<>();
        MasterRecord def = roleRecords.stream().filter(r -> r.getJurisdiction() == null).findFirst()
                .orElse(roleRecords.isEmpty() ? null : roleRecords.get(0));
        Map<String, Object> p = def == null || def.getPayload() == null ? Map.of() : def.getPayload();
        Set<String> roles = new TreeSet<>();
        for (MasterRecord r : roleRecords) roles.addAll(strings(r.getPayload() == null ? null : r.getPayload().get("roles")));
        m.put("actorKey", def == null ? key : def.getRecordKey());
        m.put("displayName", p.get("displayName") != null ? p.get("displayName")
                : logins.isEmpty() ? null : logins.get(0).getDisplayName());
        m.put("roles", new ArrayList<>(roles));
        m.put("orgUnit", p.get("orgUnit"));
        m.put("roleVersion", def == null ? null : def.getVersion());
        m.put("jurisdictionLines", roleRecords.stream().filter(r -> r.getJurisdiction() != null)
                .map(MasterRecord::getJurisdiction).toList());
        Map<String, Object> h = hier == null || hier.getPayload() == null ? null : new LinkedHashMap<>(hier.getPayload());
        m.put("hierarchy", h);
        m.put("supervisor", h == null ? null : h.get("supervisor"));
        Map<String, Object> login = null;
        String loginState;
        if (logins.isEmpty()) {
            loginState = "NONE";
        } else {
            AppUser u = logins.get(0);
            login = new LinkedHashMap<>();
            login.put("username", u.getUsername());
            login.put("active", u.isActive());
            LoginLockout lk = lockouts.findByUsername(u.getUsername()).orElse(null);
            boolean locked = lk != null && lk.lockedAt(now);
            login.put("locked", locked);
            login.put("passwordChangeRequired", u.isPasswordChangeRequired());
            login.put("credentialExpiresAt", u.getCredentialExpiresAt() == null ? null : u.getCredentialExpiresAt().toString());
            login.put("disabledAt", u.getDisabledAt() == null ? null : u.getDisabledAt().toString());
            login.put("disabledBy", u.getDisabledBy());
            if (logins.size() > 1) login.put("ambiguous", "LOGIN_ROWS_AMBIGUOUS: " + logins.size() + " login rows");
            loginState = !u.isActive() ? "DISABLED" : locked ? "LOCKED" : u.isPasswordChangeRequired() ? "CHANGE_REQUIRED" : "ACTIVE";
        }
        m.put("login", login);
        m.put("loginState", loginState);
        boolean hasLogin = login != null && Boolean.TRUE.equals(login.get("active"));
        String status = roles.isEmpty() && !hasLogin ? "LEFT" : hasLogin ? "ACTIVE" : "NO_LOGIN";
        m.put("status", status);
        m.put("pendingChange", pending == null ? null : Map.of("changeRef", pending.getChangeRef(), "kind", pending.getKind(),
                "proposedBy", pending.getProposedBy()));
        if (flag != null) m.put("flag", flag);
        return m;
    }

    /** The roles a person may be given, the ACTIVE org units and the eligible supervisors. */
    public Map<String, Object> vocabulary(String actor) {
        people.require(actor, ProtectedAction.ACCESS_REPORT_READ, "read the user administration vocabulary");
        Map<String, Object> out = new LinkedHashMap<>();
        Set<String> roles = new TreeSet<>(roleVocabulary());
        roles.removeAll(NOT_FOR_PERSONS);
        out.put("roles", new ArrayList<>(roles));
        List<Map<String, Object>> units = new ArrayList<>();
        for (Map.Entry<String, Map<String, Object>> u : org.activeUnits().entrySet()) {
            if (!com.helix.common.org.OrgStructurePolicy.unitActive(u.getValue())) continue;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("code", u.getKey());
            m.put("name", u.getValue().get("name"));
            m.put("level", u.getValue().get("level"));
            units.add(m);
        }
        out.put("orgUnits", units);
        List<Map<String, Object>> sups = new ArrayList<>();
        for (Map.Entry<String, List<MasterRecord>> e : activeRoleRecordsByKey().entrySet()) {
            if (!isPerson(e.getKey()) || unionRoles(e.getValue()).isEmpty()) continue;
            MasterRecord r = e.getValue().get(0);
            sups.add(Map.of("actorKey", r.getRecordKey(), "displayName",
                    r.getPayload() == null || r.getPayload().get("displayName") == null ? r.getRecordKey()
                            : String.valueOf(r.getPayload().get("displayName"))));
        }
        out.put("supervisors", sups);
        out.put("kinds", List.of(JOINER, MOVER, LEAVER));
        out.put("minReason", MIN_REASON);
        out.put("builtInLogins", builtInLogins());
        out.put("initialCredentialHours", credentialHours);
        out.put("minAccessAdmins", minAccessAdmins);
        return out;
    }

    /** Every change, newest first, optionally of one status. Never a credential. */
    public List<Map<String, Object>> changes(String actor, String status) {
        people.require(actor, ProtectedAction.ACCESS_REPORT_READ, "read the user changes");
        List<UserChange> list = status == null || status.isBlank() ? changes.findAllByOrderByIdDesc()
                : changes.findByStatusOrderByIdDesc(status.strip().toUpperCase(Locale.ROOT));
        return list.stream().map(this::view).toList();
    }

    /** One change with its before / after and, for a PENDING leaver (or RM-removing mover), the live readiness. */
    public Map<String, Object> change(String actor, String ref) {
        people.require(actor, ProtectedAction.ACCESS_REPORT_READ, "read a user change");
        UserChange c = find(ref);
        Map<String, Object> out = view(c);
        out.put("before", before(c.getActorKey()));
        if (PENDING.equals(c.getStatus()) && needsReadiness(c)) {
            out.put("readiness", readiness(storedKey(c), c.getKind(), removesRm(c)));
        }
        out.put("limits", limitsNote(c));
        return out;
    }

    /** The leaver readiness of a person: each section with its source, READ or NOT_STATED, and its items. */
    public Map<String, Object> leaverReadiness(String actor, String actorKey) {
        people.require(actor, ProtectedAction.ACCESS_REPORT_READ, "read a leaver's readiness");
        if (ActorIdentity.isAbsent(actorKey)) throw ApiException.badRequest("actorKey is required");
        return readiness(ActorIdentity.canonicalise(actorKey), LEAVER, true);
    }

    // ================================================================== propose

    /** Proposes a joiner / mover / leaver change. 400 no actor or an invalid body; 403 the gates; 409 the refusals. */
    public Map<String, Object> propose(String actor, Map<String, Object> body) {
        Map<String, Object> b = body == null ? Map.of() : body;
        String rawKey = b.get("actorKey") == null ? "" : ActorIdentity.canonicalise(String.valueOf(b.get("actorKey")));
        String lockKey = rawKey == null ? "" : rawKey.toLowerCase(Locale.ROOT);
        return tx.execute(st -> {
            keyedLock.lockAll(List.of(new KeyedLock.Key("master-records", "all"), new KeyedLock.Key("user-admin", lockKey)));
            String a = people.require(actor, ProtectedAction.USER_ADMIN_PROPOSE, "propose a change to a person's access");
            String kind = str(b.get("kind")).toUpperCase(Locale.ROOT);
            if (!KINDS.contains(kind)) throw ApiException.badRequest("kind must be one of JOINER, MOVER, LEAVER");
            if (rawKey == null || rawKey.isEmpty()) throw ApiException.badRequest("actorKey is required: the person the change is about");
            Set<String> allowed = JOINER.equals(kind) ? JOINER_FIELDS : MOVER.equals(kind) ? MOVER_FIELDS : LEAVER_FIELDS;
            if (b.containsKey("principalKind")) {
                throw ApiException.badRequest("principalKind is not part of a person's change: a service or AI principal is "
                        + "maintained in Master Data, where its declaration lives");
            }
            for (String k : b.keySet()) {
                if (!allowed.contains(k)) throw ApiException.badRequest("'" + k + "' is not a field of a " + kind + " change");
            }
            String reason = reason(b.get("reason"), "reason", "why the person's access changes");
            Subject s = subject(kind, rawKey);
            governance.requireMaker(ACTOR_ROLE, s.key(), a);
            EndState end = endState(kind, s, b);
            validate(kind, s, end);
            List<UserChange> open = changes.findByActorKeyAndStatus(s.lowerKey(), PENDING);
            if (!open.isEmpty()) {
                UserChange p = open.get(0);
                throw ApiException.conflict("USER_CHANGE_PENDING: change " + p.getChangeRef() + " (" + p.getKind()
                        + ", proposed by " + p.getProposedBy() + ") is still pending for '" + s.key() + "' — approve, "
                        + "reject or withdraw it first");
            }
            requireMinimum(s, end, "proposed");
            UserChange c = new UserChange();
            c.setKind(kind);
            c.setActorKey(s.lowerKey());
            c.setUsername(end.username());
            c.setProposed(end.toMap());
            c.setPinnedRoleVersion(s.role() == null ? null : s.role().getVersion());
            c.setPinnedHierarchyVersion(s.hierarchy() == null ? null : s.hierarchy().getVersion());
            c.setReason(reason);
            c.setStatus(PENDING);
            c.setProposedBy(a);
            c.setProposedAt(Instant.now());
            c = changes.save(c);
            c.setChangeRef(String.valueOf(c.getId()));
            c = changes.save(c);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("changeRef", c.getChangeRef());
            d.put("kind", kind);
            d.put("actorKey", s.key());
            d.put("before", before(s.lowerKey()));
            d.put("after", end.toMap());
            d.put("reason", reason);
            audit.human(a, "USER_CHANGE_PROPOSED", "UserChange", c.getChangeRef(),
                    a + " proposed a " + kind.toLowerCase(Locale.ROOT) + " change for " + s.key() + " — " + reason, d);
            return view(c);
        });
    }

    // ================================================================== approve

    /** The answer of an approval: the change and, for a joiner with a built-in login, the one-time credential. */
    public record Approval(Map<String, Object> change, Map<String, Object> credential) {
    }

    /**
     * What the approval's transaction committed, the roles it removed and, for a MOVER whose org unit changed, the unit
     * before and after (null when it did not change). Together they decide the cache push.
     */
    private record Applied(Approval approval, String actorKey, List<String> removedRoles,
                           Map<String, Object> orgUnitMove) {
    }

    /**
     * Approves change {@code ref}: every record of the person moves in one transaction. Once it has committed, a
     * change that removed a role (every LEAVER; a MOVER whose roles lose one) or moved the org unit (a MOVER whose
     * orgUnit changed in any way, a narrowing included) is pushed to each service's actor-directory cache (owner Q-c;
     * U4 lane d ND3: a unit-scoped read takes the reader's unit from that cache). Each service's outcome is stated on
     * the answer as {@code rbacCachePush}.
     */
    public Approval approve(String ref, String actor, Map<String, Object> body) {
        Applied applied = approveInTransaction(ref, actor, body);
        boolean push = LEAVER.equals(String.valueOf(applied.approval().change().get("kind")))
                || !applied.removedRoles().isEmpty()
                || applied.orgUnitMove() != null;
        if (!push) return applied.approval();
        Map<String, Object> change = new LinkedHashMap<>(applied.approval().change());
        change.put("rbacCachePush", pushRbacCaches(applied.approval().change(), applied.actorKey(), applied.removedRoles(),
                applied.orgUnitMove()));
        return new Approval(change, applied.approval().credential());
    }

    /**
     * After the commit, never inside it: a service that cannot be told is logged and stamped on config's trail with its
     * reason ({@code USER_CHANGE_RBAC_PUSH_FAILED}); it never blocks or rolls back the approval, and that service's
     * cache keeps the old roles and org unit until its own cache life ends.
     */
    private Map<String, Object> pushRbacCaches(Map<String, Object> change, String key, List<String> removedRoles,
                                               Map<String, Object> orgUnitMove) {
        String ref = String.valueOf(change.get("changeRef"));
        List<Map<String, Object>> services = new ArrayList<>();
        List<String> failed = new ArrayList<>();
        for (RbacCachePushClient.Outcome o : rbacPush.pushAll()) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("service", o.service());
            m.put("status", o.status());
            if (o.reason() != null) m.put("reason", o.reason());
            services.add(m);
            if (!"PUSHED".equals(o.status())) {
                failed.add(o.service());
                log.warn("user administration: change {} for {} applied, but {} was not told to drop its role cache: {}",
                        ref, key, o.service(), o.reason());
                Map<String, Object> d = new LinkedHashMap<>();
                d.put("changeRef", ref);
                d.put("actorKey", key);
                d.put("service", o.service());
                d.put("reason", o.reason());
                d.put("removedRoles", removedRoles);
                if (orgUnitMove != null) d.put("orgUnit", orgUnitMove);
                try {
                    audit.system(UserAdminReadClient.PRINCIPAL, "USER_CHANGE_RBAC_PUSH_FAILED",
                            "UserChange", ref, "Change " + ref + " for " + key + " applied, but " + o.service()
                                    + " was not told to drop its role cache (" + o.reason() + "); it keeps the old roles "
                                    + "and org unit until its cache life ends", d);
                } catch (Exception e) {
                    log.error("user administration: could not stamp the failed role-cache push of {} to {}: {}", ref,
                            o.service(), e.toString());
                }
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("removedRoles", removedRoles);
        if (orgUnitMove != null) out.put("orgUnit", orgUnitMove);
        out.put("services", services);
        out.put("failed", failed);
        out.put("note", failed.isEmpty()
                ? "Every service was told to drop its role cache: the change is in force at once."
                : "Not told: " + HumanText.list(failed) + ". Those services keep the old roles and org unit until their "
                        + "cache life ends (helix.rbac.cache-ttl-seconds); the approval stands.");
        return out;
    }

    private Applied approveInTransaction(String ref, String actor, Map<String, Object> body) {
        String a = people.require(actor, ProtectedAction.USER_ADMIN_APPROVE, "approve a change to a person's access");
        UserChange pre = find(ref);
        requireChecker(pre, a, "approve");
        if (!PENDING.equals(pre.getStatus())) throw notPending(pre);
        String comment = str(body == null ? null : body.get("comment"));
        if (comment.length() > MAX_REASON) throw ApiException.badRequest("comment is at most " + MAX_REASON + " characters");
        String lowerKey = pre.getActorKey();
        String storedKey = storedKey(pre);
        // The owners' reads, outside any transaction: a blocking section that cannot be read refuses (502).
        Map<String, Object> remote = null;
        if (needsReadiness(pre)) {
            remote = remoteSections(storedKey, pre.getKind(), removesRm(pre));
            List<String> unreadable = new ArrayList<>();
            for (Object o : (List<?>) remote.get("sections")) {
                Map<?, ?> sec = (Map<?, ?>) o;
                if ("NOT_STATED".equals(sec.get("status")) && Boolean.TRUE.equals(sec.get("blocking"))) {
                    unreadable.add(sec.get("key") + " (" + sec.get("source") + ": " + sec.get("reason") + ")");
                }
            }
            if (!unreadable.isEmpty()) {
                // Round 2 (u4d-backend-5): a mover is refused under its own code, naming the role it removes.
                throw new ApiException(HttpStatus.BAD_GATEWAY, (LEAVER.equals(pre.getKind())
                        ? "LEAVER_READINESS_UNREADABLE: " + HumanText.list(unreadable)
                                + " could not be read, so whether " + storedKey + " still holds work is not known"
                        : "ROLE_STILL_EXERCISED_UNREADABLE: " + HumanText.list(unreadable)
                                + " could not be read, so whether " + storedKey + " still exercises a role this change "
                                + "removes is not known") + "; nothing changed");
            }
        }
        String loginKey = pre.getUsername() == null ? null : SessionRegistry.loginKey(pre.getUsername());
        final Map<String, Object> remoteSections = remote;
        return tx.execute(st -> {
            List<KeyedLock.Key> keys = new ArrayList<>();
            keys.add(new KeyedLock.Key("master-records", "all"));
            keys.add(new KeyedLock.Key("user-admin", lowerKey));
            if (loginKey != null && !loginKey.isEmpty()) keys.add(new KeyedLock.Key("login", loginKey));
            keyedLock.lockAll(keys);
            UserChange c = find(ref);
            if (!PENDING.equals(c.getStatus())) throw notPending(c);
            requireGovernedProposer(c);
            Subject s = subject(c.getKind(), storedKey);
            requirePins(c, s);
            EndState end = EndState.fromMap(c.getKind(), c.getProposed());
            validate(c.getKind(), s, end);
            Map<String, Object> decidedOn = null;
            if (remoteSections != null) {
                decidedOn = withLocal(remoteSections, s.key(), c.getKind(), removesRm(c), c.getId());
                List<String> blocked = blockingSummary(decidedOn);
                if (!blocked.isEmpty()) {
                    throw ApiException.conflict((LEAVER.equals(c.getKind())
                            ? "LEAVER_BLOCKED: " + s.key() + " still holds work — "
                            : "ROLE_STILL_EXERCISED: " + s.key() + " still exercises a role this change removes — ")
                            + HumanText.list(blocked) + ". Move it with the act each item names, then approve again; nothing changed");
                }
            }
            requireMinimum(s, end, "approved");
            Instant now = Instant.now();
            // The records, through the master engine: one version each, maker = proposer, checker = approver.
            Map<String, Object> rolePayload = nextRolePayload(c.getKind(), s, end, a, now, c.getChangeRef());
            Map<String, Object> hierarchyPayload = nextHierarchyPayload(c.getKind(), s, end);
            List<MasterRecord> written = masters.applyUserChange(s.key(), rolePayload, hierarchyPayload, c.getProposedBy(),
                    a, c.getChangeRef(), comment);
            // The login row and the credential.
            Map<String, Object> credential = null;
            Map<String, Object> loginOutcome = new LinkedHashMap<>();
            List<String> ended = List.of();
            if (!builtInLogins()) {
                loginOutcome.put("login", "NOT_APPLICABLE (the identity provider owns credentials)");
            } else if (JOINER.equals(c.getKind()) && end.login()) {
                String initial = newCredential();
                AppUser u = s.login() != null ? s.login() : new AppUser();
                boolean created = u.getId() == null;
                if (created) {
                    u.setUsername(end.username());
                    u.setActorKey(s.key());
                }
                u.setDisplayName(end.displayName());
                u.setPasswordHash(PasswordHasher.hash(initial));
                u.setActive(true);
                u.setPasswordChangeRequired(true);
                Instant expires = now.plus(Duration.ofHours(credentialHours));
                u.setCredentialExpiresAt(expires);
                u.setDisabledAt(null);
                u.setDisabledBy(null);
                users.save(u);
                credential = new LinkedHashMap<>();
                credential.put("username", u.getUsername());
                credential.put("initialPassword", initial);
                credential.put("expiresAt", expires.toString());
                credential.put("shownOnce", true);
                credential.put("note", "Shown once, to you, the approver: hand it to " + s.key() + " in person. It expires "
                        + credentialHours + " hours from now if unused, its first session lasts at most "
                        + com.helix.config.service.AuthService.FIRST_SESSION_SECONDS / 60 + " minutes, and the person must "
                        + "set their own password. It is never shown again; a lost one needs a new change.");
                loginOutcome.put("login", created ? "CREATED" : "REACTIVATED");
                LoginLockout lk = lockouts.findByUsername(u.getUsername()).orElse(null);
                if (lk != null && lk.lockedAt(now)) {
                    loginOutcome.put("lockout", "the sign-in " + u.getUsername() + " is still locked: an access "
                            + "administrator unlocks it (its own act)");
                }
            } else if (LEAVER.equals(c.getKind())) {
                if (s.login() != null) {
                    AppUser u = s.login();
                    u.setActive(false);
                    u.setDisabledAt(now);
                    u.setDisabledBy(a);
                    users.save(u);
                    loginOutcome.put("login", "DISABLED");
                } else {
                    loginOutcome.put("login", "NONE");
                }
                ended = sessions.endAllInCaller(s.key(), a, "LEAVER change " + c.getChangeRef());
                loginOutcome.put("sessionsEnded", ended.size());
            } else if (MOVER.equals(c.getKind()) && s.login() != null && end.displayName() != null
                    && !end.displayName().equals(s.login().getDisplayName())) {
                s.login().setDisplayName(end.displayName());
                users.save(s.login());
                loginOutcome.put("login", "DISPLAY_NAME_UPDATED");
            } else {
                loginOutcome.put("login", s.login() == null ? "NONE" : "UNCHANGED");
            }
            Map<String, Object> blockers = new LinkedHashMap<>();
            if (decidedOn != null) blockers.putAll(decidedOn);
            blockers.put("outcome", loginOutcome);
            c.setBlockers(blockers);
            c.setStatus(APPLIED);
            c.setDecidedBy(a);
            c.setDecidedAt(now);
            c.setDecisionComment(comment.isEmpty() ? null : comment);
            changes.save(c);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("changeRef", c.getChangeRef());
            d.put("kind", c.getKind());
            d.put("actorKey", s.key());
            d.put("proposedBy", c.getProposedBy());
            d.put("records", written.stream().map(r -> r.getMasterType() + "/" + r.getRecordKey() + " v" + r.getVersion()).toList());
            d.put("before", beforeOf(s));
            d.put("after", c.getProposed());
            d.put("login", loginOutcome);
            audit.human(a, "USER_CHANGE_APPLIED", "UserChange", c.getChangeRef(),
                    a + " approved the " + c.getKind().toLowerCase(Locale.ROOT) + " change " + c.getChangeRef() + " for "
                            + s.key() + " (proposed by " + c.getProposedBy() + ")", d);
            Map<String, Object> out = view(c);
            out.put("outcome", loginOutcome);
            List<String> removed = new ArrayList<>();
            if (!JOINER.equals(c.getKind()) && end.roles() != null) {
                for (String r : new TreeSet<>(s.roles())) if (!end.roles().contains(r)) removed.add(r);
            }
            // ND3: a MOVER whose org unit changed is pushed too, whatever the direction. Both sides are read the way
            // endState reads a proposed unit (trimmed, blank = no unit), so a stored " R1 " or "" is not a move.
            Map<String, Object> orgUnitMove = null;
            if (MOVER.equals(c.getKind())) {
                Object prior = s.role() == null || s.role().getPayload() == null ? null : s.role().getPayload().get("orgUnit");
                String before = unitOrNull(prior);
                String after = unitOrNull(end.orgUnit());
                if (!Objects.equals(before, after)) {
                    orgUnitMove = new LinkedHashMap<>();
                    orgUnitMove.put("before", before);
                    orgUnitMove.put("after", after);
                }
            }
            return new Applied(new Approval(out, credential), s.key(), removed, orgUnitMove);
        });
    }

    /** Rejects change {@code ref}: a comment of at least {@value #MIN_REASON} characters; nothing but the change moves. */
    public Map<String, Object> reject(String ref, String actor, Map<String, Object> body) {
        String a = people.require(actor, ProtectedAction.USER_ADMIN_APPROVE, "reject a change to a person's access");
        String comment = reason(body == null ? null : body.get("comment"), "comment", "why the change is rejected");
        UserChange pre = find(ref);
        requireChecker(pre, a, "reject");
        String loginKey = pre.getUsername() == null ? null : SessionRegistry.loginKey(pre.getUsername());
        return tx.execute(st -> {
            List<KeyedLock.Key> keys = new ArrayList<>();
            keys.add(new KeyedLock.Key("master-records", "all"));
            keys.add(new KeyedLock.Key("user-admin", pre.getActorKey()));
            if (loginKey != null && !loginKey.isEmpty()) keys.add(new KeyedLock.Key("login", loginKey));
            keyedLock.lockAll(keys);
            UserChange c = find(ref);
            if (!PENDING.equals(c.getStatus())) throw notPending(c);
            c.setStatus(REJECTED);
            c.setDecidedBy(a);
            c.setDecidedAt(Instant.now());
            c.setDecisionComment(comment);
            changes.save(c);
            audit.human(a, "USER_CHANGE_REJECTED", "UserChange", c.getChangeRef(),
                    a + " rejected the " + c.getKind().toLowerCase(Locale.ROOT) + " change " + c.getChangeRef() + " for "
                            + storedKey(c) + " — " + comment,
                    Map.of("changeRef", c.getChangeRef(), "kind", c.getKind(), "actorKey", c.getActorKey(),
                            "proposedBy", c.getProposedBy(), "comment", comment));
            return view(c);
        });
    }

    /** The proposer withdraws a PENDING change with a reason. */
    public Map<String, Object> withdraw(String ref, String actor, Map<String, Object> body) {
        String a = people.requirePerson(actor, "withdraw a change to a person's access");
        String reason = reason(body == null ? null : body.get("reason"), "reason", "why the change is withdrawn");
        UserChange pre = find(ref);
        if (!ActorIdentity.same(a, pre.getProposedBy())) {
            throw ApiException.forbiddenAutonomy("'" + a + "' did not propose change " + pre.getChangeRef() + ": only its "
                    + "proposer (" + pre.getProposedBy() + ") may withdraw it; an access administrator may reject it");
        }
        return tx.execute(st -> {
            keyedLock.lockAll(List.of(new KeyedLock.Key("master-records", "all"), new KeyedLock.Key("user-admin", pre.getActorKey())));
            UserChange c = find(ref);
            if (!PENDING.equals(c.getStatus())) throw notPending(c);
            c.setStatus(WITHDRAWN);
            c.setDecidedBy(a);
            c.setDecidedAt(Instant.now());
            c.setDecisionComment(reason);
            changes.save(c);
            audit.human(a, "USER_CHANGE_WITHDRAWN", "UserChange", c.getChangeRef(),
                    a + " withdrew the " + c.getKind().toLowerCase(Locale.ROOT) + " change " + c.getChangeRef() + " for "
                            + storedKey(c) + " — " + reason,
                    Map.of("changeRef", c.getChangeRef(), "kind", c.getKind(), "actorKey", c.getActorKey(), "reason", reason));
            return view(c);
        });
    }

    // ================================================================== the subject and its end state

    /** The person a change is about, as the directory reads them now. */
    record Subject(String key, String lowerKey, MasterRecord role, MasterRecord hierarchy, AppUser login,
                   List<MasterRecord> jurisdictionLines, boolean left) {
        Set<String> roles() {
            return role == null ? Set.of() : new TreeSet<>(strings(role.getPayload() == null ? null : role.getPayload().get("roles")));
        }
    }

    /** The proposed end state, stored on the change. */
    record EndState(String username, String displayName, List<String> roles, boolean setsOrgUnit, String orgUnit,
                    Map<String, Object> hierarchy, boolean login, Set<String> sets) {
        Map<String, Object> toMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("username", username);
            m.put("displayName", displayName);
            m.put("roles", roles);
            m.put("orgUnit", orgUnit);
            m.put("hierarchy", hierarchy);
            m.put("login", login);
            m.put("sets", new ArrayList<>(new TreeSet<>(sets)));
            return m;
        }

        static EndState fromMap(String kind, Map<String, Object> m) {
            Map<String, Object> p = m == null ? Map.of() : m;
            Set<String> sets = new TreeSet<>(strings(p.get("sets")));
            @SuppressWarnings("unchecked")
            Map<String, Object> h = p.get("hierarchy") instanceof Map<?, ?> hm ? new LinkedHashMap<>((Map<String, Object>) hm) : null;
            return new EndState(p.get("username") == null ? null : String.valueOf(p.get("username")),
                    p.get("displayName") == null ? null : String.valueOf(p.get("displayName")),
                    new ArrayList<>(strings(p.get("roles"))), sets.contains("orgUnit"),
                    p.get("orgUnit") == null ? null : String.valueOf(p.get("orgUnit")), h,
                    Boolean.TRUE.equals(p.get("login")), sets);
        }
    }

    /** Reads the subject: refuses a non-person (400), a missing person (404), jurisdiction lines and ambiguous logins (409). */
    Subject subject(String kind, String rawKey) {
        String key = rawKey;
        if (JOINER.equals(kind)) {
            if (!KEY.matcher(key).matches()) {
                throw ApiException.badRequest("actorKey must be 3 to 80 lower-case letters, digits, '.', '_' or '-'");
            }
        }
        if (PrincipalKind.byName(key) != null) {
            throw ApiException.badRequest("NOT_A_PERSON_KEY: '" + key + "' is a service principal by its name (system / "
                    + "engine / system.* / engine.* / apiclient.*); this act is for persons — a service principal is "
                    + "maintained in Master Data");
        }
        List<MasterRecord> exact = new ArrayList<>();
        List<String> otherSpelling = new ArrayList<>();
        for (MasterRecord r : masters.listActive(ACTOR_ROLE)) {
            if (r.getRecordKey().equals(key)) exact.add(r);
            else if (r.getRecordKey().equalsIgnoreCase(key)) otherSpelling.add(r.getRecordKey());
        }
        if (!JOINER.equals(kind) && exact.isEmpty()) {
            throw ApiException.notFound("PERSON_NOT_FOUND: no ACTIVE ACTOR_ROLE record is keyed exactly '" + key + "'"
                    + (otherSpelling.isEmpty() ? "" : " (held as " + HumanText.list(otherSpelling) + ": name the key exactly as stored)"));
        }
        if (JOINER.equals(kind) && !otherSpelling.isEmpty()) {
            throw ApiException.conflict("PERSON_EXISTS: an ACTIVE ACTOR_ROLE record is keyed " + HumanText.list(otherSpelling)
                    + ", the same person as '" + key + "' ignoring case — use a MOVER of that key");
        }
        // Every kind is about a person: the name rule (above), then a declared kind, then a held AI_AGENT role.
        Set<String> heldRoles = unionRoles(exact);
        PrincipalKind declared = null;
        for (MasterRecord r : exact) {
            PrincipalKind k = PrincipalKind.parse(r.getPayload() == null ? null : r.getPayload().get("principalKind"));
            if (k != null) declared = k;
        }
        if (declared != null && !declared.isHuman()) {
            throw ApiException.badRequest("NOT_A_PERSON_KEY: '" + key + "' is declared principalKind " + declared.name()
                    + " in the ACTOR_ROLE master — not a person; it is maintained in Master Data, where its declaration lives");
        }
        if (declared != null || exact.stream().anyMatch(r -> r.getPayload() != null && r.getPayload().containsKey("principalKind"))) {
            if (JOINER.equals(kind)) {
                throw ApiException.badRequest("NOT_A_PERSON_KEY: '" + key + "' carries a principalKind declaration in the "
                        + "ACTOR_ROLE master; it is maintained in Master Data");
            }
        }
        if (heldRoles.contains(PrincipalKind.AI_AGENT_ROLE)) {
            throw ApiException.badRequest("NOT_A_PERSON_KEY: '" + key + "' holds the " + PrincipalKind.AI_AGENT_ROLE
                    + " role — an AI agent, not a person; it is maintained in Master Data");
        }
        MasterRecord role = exact.stream().filter(r -> r.getJurisdiction() == null).findFirst().orElse(null);
        List<MasterRecord> lines = new ArrayList<>(exact.stream().filter(r -> r.getJurisdiction() != null).toList());
        MasterRecord hier = null;
        for (MasterRecord r : masters.listActive(USER_HIERARCHY)) {
            if (!r.getRecordKey().equals(key)) continue;
            if (r.getJurisdiction() == null) hier = r;
            else lines.add(r);
        }
        if (!lines.isEmpty()) {
            throw ApiException.conflict("USER_RECORD_LINES: '" + key + "' holds ACTIVE jurisdiction lines "
                    + HumanText.list(lines.stream().map(r -> r.getMasterType() + "/" + r.getRecordKey() + " for "
                    + r.getJurisdiction() + " v" + r.getVersion()).toList()) + "; this act writes the default line only, "
                    + "so retire those lines in Master Data first; nothing changed");
        }
        List<AppUser> logins = users.findByActorKeyIgnoreCase(key);
        if (logins.size() > 1) {
            throw ApiException.conflict("LOGIN_ROWS_AMBIGUOUS: '" + key + "' has " + logins.size() + " built-in login rows ("
                    + HumanText.list(logins.stream().map(AppUser::getUsername).toList()) + "); nothing changed");
        }
        AppUser login = logins.isEmpty() ? null : logins.get(0);
        boolean left = role != null && unionRoles(exact).isEmpty() && (login == null || !login.isActive());
        return new Subject(role != null ? role.getRecordKey() : key, key.toLowerCase(Locale.ROOT), role, hier, login,
                lines, left);
    }

    /** The end state the request asks for, from the subject as it is now. 400 for a malformed field. */
    EndState endState(String kind, Subject s, Map<String, Object> b) {
        Set<String> sets = new LinkedHashSet<>();
        Map<String, Object> prior = s.role() == null || s.role().getPayload() == null ? Map.of() : s.role().getPayload();
        Map<String, Object> priorH = s.hierarchy() == null || s.hierarchy().getPayload() == null ? null
                : new LinkedHashMap<>(s.hierarchy().getPayload());
        if (LEAVER.equals(kind)) {
            if (s.left()) throw ApiException.conflict("PERSON_LEFT: '" + s.key() + "' has already left (no roles, no active login)");
            return new EndState(s.login() == null ? null : s.login().getUsername(), str(prior.get("displayName")),
                    List.of(), true, null, priorH, false, Set.of("roles", "orgUnit", "login"));
        }
        if (JOINER.equals(kind)) {
            String displayName = displayName(b.get("displayName"), true);
            List<String> roles = roles(b.get("roles"), true);
            String orgUnit = b.get("orgUnit") == null ? null : str(b.get("orgUnit"));
            Map<String, Object> h = b.containsKey("hierarchy") && b.get("hierarchy") != null ? hierarchy(b.get("hierarchy")) : null;
            if (!(b.get("login") instanceof Boolean)) throw ApiException.badRequest("login is required: true or false");
            boolean login = (Boolean) b.get("login");
            String username;
            if (s.login() != null) {
                username = s.login().getUsername();
                if (b.get("username") != null && !str(b.get("username")).equals(username)) {
                    throw ApiException.badRequest("'" + s.key() + "' returns on their existing sign-in " + username
                            + "; a different username cannot be given");
                }
            } else {
                username = b.get("username") == null ? s.key() : str(b.get("username"));
                if (!KEY.matcher(username).matches()) {
                    throw ApiException.badRequest("username must be 3 to 80 lower-case letters, digits, '.', '_' or '-'");
                }
            }
            sets.addAll(List.of("displayName", "roles", "orgUnit", "login"));
            if (h != null) sets.add("hierarchy");
            return new EndState(username, displayName, roles, true, orgUnit == null || orgUnit.isEmpty() ? null : orgUnit, h,
                    login, sets);
        }
        // MOVER
        if (s.left()) {
            throw ApiException.conflict("PERSON_LEFT: '" + s.key() + "' has left; their return is a JOINER of the same key");
        }
        String displayName = str(prior.get("displayName"));
        if (b.containsKey("displayName")) {
            displayName = displayName(b.get("displayName"), true);
            sets.add("displayName");
        }
        List<String> roles = new ArrayList<>(s.roles());
        if (b.containsKey("roles")) {
            roles = roles(b.get("roles"), true);
            sets.add("roles");
        }
        String orgUnit = prior.get("orgUnit") == null ? null : String.valueOf(prior.get("orgUnit"));
        boolean setsOrg = false;
        if (b.containsKey("orgUnit")) {
            orgUnit = b.get("orgUnit") == null ? null : str(b.get("orgUnit"));
            if (orgUnit != null && orgUnit.isEmpty()) orgUnit = null;
            setsOrg = true;
            sets.add("orgUnit");
        }
        Map<String, Object> h = priorH;
        if (b.containsKey("hierarchy")) {
            if (b.get("hierarchy") == null) {
                // Round 2 (u4d-backend-3): the approval writes no USER_HIERARCHY version for a null, so a clear would
                // read APPLIED while the old supervisor stands. Refused at proposal: nothing is stored.
                throw ApiException.badRequest("a mover cannot clear a supervisor: name a new supervisor, or leave "
                        + "hierarchy out to keep the current one");
            }
            h = hierarchy(b.get("hierarchy"));
            sets.add("hierarchy");
        }
        boolean changes = !Objects.equals(displayName, str(prior.get("displayName")))
                || !new TreeSet<>(roles).equals(new TreeSet<>(s.roles()))
                || !Objects.equals(orgUnit, prior.get("orgUnit") == null ? null : String.valueOf(prior.get("orgUnit")))
                || !sameHierarchy(h, priorH);
        if (!changes) {
            throw ApiException.conflict("USER_CHANGE_EMPTY: the change leaves '" + s.key() + "' exactly as they are; nothing to propose");
        }
        return new EndState(s.login() == null ? null : s.login().getUsername(), displayName, roles, setsOrg, orgUnit, h,
                s.login() != null && s.login().isActive(), sets);
    }

    /** The checks run at proposal and again at approval (the records re-read). */
    void validate(String kind, Subject s, EndState end) {
        if (JOINER.equals(kind)) {
            boolean activeLogin = s.login() != null && s.login().isActive();
            if ((s.role() != null && !s.roles().isEmpty()) || activeLogin) {
                throw ApiException.conflict("PERSON_EXISTS: '" + s.key() + "' already holds "
                        + (activeLogin ? "an active sign-in" : "roles " + HumanText.sorted(s.roles())) + " — use a MOVER");
            }
            if (s.login() == null && end.username() != null) {
                AppUser holder = users.findByUsername(end.username()).orElse(null);
                if (holder != null && !holder.getActorKey().equalsIgnoreCase(s.key())) {
                    throw ApiException.conflict("USERNAME_TAKEN: the sign-in '" + end.username() + "' belongs to "
                            + holder.getActorKey() + "; choose another username");
                }
            }
        }
        if (!LEAVER.equals(kind)) {
            Set<String> vocab = roleVocabulary();
            for (String r : end.roles()) {
                if (NOT_FOR_PERSONS.contains(r)) {
                    throw ApiException.badRequest("ROLE_NOT_FOR_PERSONS: " + r + " is never a person's role (it marks an AI "
                            + "agent or a read-only service principal)");
                }
                if (!vocab.contains(r)) {
                    throw ApiException.badRequest("ROLE_UNKNOWN: " + r + " is not a role any protected action or ACTIVE "
                            + "ACTOR_ROLE record names");
                }
            }
            if (end.orgUnit() != null) {
                Map<String, Object> probe = new LinkedHashMap<>();
                probe.put("orgUnit", end.orgUnit());
                org.validate(ACTOR_ROLE, s.key(), probe);
            }
            if (end.hierarchy() != null) requireSupervisor(s.key(), str(end.hierarchy().get("supervisor")));
        }
    }

    private void requireSupervisor(String key, String supervisor) {
        if (supervisor.isEmpty()) throw ApiException.badRequest("hierarchy.supervisor is required when a hierarchy is given");
        if (supervisor.equalsIgnoreCase(key)) {
            throw ApiException.badRequest("SUPERVISOR_CYCLE: a person cannot be their own supervisor");
        }
        List<MasterRecord> sup = activeRoleRecordsByKey().getOrDefault(supervisor, List.of()).stream()
                .filter(r -> r.getRecordKey().equals(supervisor)).toList();
        if (sup.isEmpty() || !isPerson(supervisor) || unionRoles(sup).isEmpty()) {
            throw ApiException.badRequest("SUPERVISOR_UNKNOWN: '" + supervisor + "' is not a person with an ACTIVE "
                    + "ACTOR_ROLE record holding a role (a leaver cannot supervise)");
        }
        Map<String, String> up = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
        for (MasterRecord r : masters.listActive(USER_HIERARCHY)) {
            if (r.getJurisdiction() != null && up.containsKey(r.getRecordKey())) continue;
            Object s = r.getPayload() == null ? null : r.getPayload().get("supervisor");
            if (s != null) up.put(r.getRecordKey(), String.valueOf(s));
        }
        String at = supervisor;
        for (int i = 0; i <= MAX_CHAIN; i++) {
            String next = up.get(at);
            if (next == null) return;
            if (next.equalsIgnoreCase(key)) {
                throw ApiException.badRequest("SUPERVISOR_CYCLE: " + supervisor + " reports (through " + at + ") to "
                        + key + ", so " + key + " cannot report to them");
            }
            at = next;
        }
        throw ApiException.badRequest("SUPERVISOR_CYCLE: the supervisor chain above " + supervisor + " is longer than "
                + MAX_CHAIN + " levels (or loops)");
    }

    /** At least {@link #minAccessAdmins} persons hold ACCESS_ADMIN after a change that removes it from its holder. */
    private void requireMinimum(Subject s, EndState end, String when) {
        if (!s.roles().contains(ACCESS_ADMIN) || end.roles().contains(ACCESS_ADMIN)) return;
        Set<String> holders = accessAdminHolders();
        holders.remove(s.lowerKey());
        if (holders.size() < minAccessAdmins) {
            throw ApiException.conflict("ACCESS_ADMIN_MINIMUM: removing " + ACCESS_ADMIN + " from " + s.key() + " would leave "
                    + holders.size() + " person" + (holders.size() == 1 ? "" : "s") + " holding it (" + HumanText.sorted(holders)
                    + "), fewer than the minimum of " + minAccessAdmins + "; grant it to another person first. Nothing was "
                    + when + ".");
        }
    }

    /** Lower-case keys of the persons holding ACCESS_ADMIN on an ACTIVE ACTOR_ROLE record. */
    Set<String> accessAdminHolders() {
        Set<String> out = new TreeSet<>();
        for (Map.Entry<String, List<MasterRecord>> e : activeRoleRecordsByKey().entrySet()) {
            if (!isPerson(e.getKey())) continue;
            if (unionRoles(e.getValue()).contains(ACCESS_ADMIN)) out.add(e.getKey().toLowerCase(Locale.ROOT));
        }
        return out;
    }

    private Map<String, Object> nextRolePayload(String kind, Subject s, EndState end, String approver, Instant now,
                                                String ref) {
        Map<String, Object> p = new LinkedHashMap<>(s.role() == null || s.role().getPayload() == null ? Map.of() : s.role().getPayload());
        if (LEAVER.equals(kind)) {
            p.put("roles", List.of());
            p.remove("orgUnit");
            p.put("leftAt", now.toString());
            p.put("leftBy", approver);
            p.put("leftByChange", ref);
            return p;
        }
        p.remove("leftAt");
        p.remove("leftBy");
        p.remove("leftByChange");
        p.put("displayName", end.displayName());
        p.put("roles", end.roles());
        if (end.orgUnit() == null) p.remove("orgUnit");
        else p.put("orgUnit", end.orgUnit());
        return p;
    }

    private Map<String, Object> nextHierarchyPayload(String kind, Subject s, EndState end) {
        if (LEAVER.equals(kind) || end.hierarchy() == null) return null;   // D3: a leaver's own record stays as it is
        Map<String, Object> prior = s.hierarchy() == null || s.hierarchy().getPayload() == null ? null : s.hierarchy().getPayload();
        if (prior != null && sameHierarchy(end.hierarchy(), prior)) return null;
        Map<String, Object> p = new LinkedHashMap<>(prior == null ? Map.of() : prior);
        p.putAll(end.hierarchy());
        return p;
    }

    // ================================================================== approval checks

    private void requireChecker(UserChange c, String a, String decision) {
        if (ActorIdentity.same(a, c.getProposedBy())) {
            throw ApiException.forbiddenAutonomy("'" + a + "' proposed change " + c.getChangeRef() + ": a different access "
                    + "administrator must " + decision + " it (segregation of duties)");
        }
        requireNoCredentialCustody(c, a, decision);
        // A transient ACTOR_ROLE record keyed by the subject (never saved): the governance gate's own subject rule.
        MasterRecord probe = new MasterRecord();
        probe.setMasterType(ACTOR_ROLE);
        probe.setRecordKey(storedKey(c));
        governance.requireChecker(probe, a, decision);
    }

    /**
     * Credential custody (round 2, widened in round 3): the access administrator who approved a JOINER that was
     * answered an initial credential held that joiner's password, so the two are one person for this act. Neither
     * checks a change the other proposed, and neither checks a change ABOUT the other, in either direction. The link is
     * permanent: a later password change does not clear it, since the holder could have made it. It is not transitive
     * (a holder of a holder is not linked). Under oidc / ldap no credential is answered, so no link exists.
     */
    private void requireNoCredentialCustody(UserChange c, String checker, String decision) {
        String proposer = c.getProposedBy();
        String subject = c.getActorKey();
        if (checker == null) return;
        java.util.Set<String> keys = new java.util.LinkedHashSet<>();
        keys.add(checker.trim().toLowerCase(java.util.Locale.ROOT));
        if (proposer != null) keys.add(proposer.trim().toLowerCase(java.util.Locale.ROOT));
        if (subject != null) keys.add(subject.trim().toLowerCase(java.util.Locale.ROOT));
        for (UserChange j : changes.findByKindAndStatusAndActorKeyIn(JOINER, APPLIED, keys)) {
            if (!credentialAnswered(j) || j.getChangeRef().equals(c.getChangeRef())) continue;
            String holder = j.getDecidedBy(), joiner = j.getActorKey();
            String link = "'" + joiner + "' and '" + holder + "' are linked by credential custody: " + holder
                    + " approved " + joiner + "'s joiner change " + j.getChangeRef() + " and was answered " + joiner
                    + "'s initial credential, so ";
            if (proposer != null && ((ActorIdentity.same(holder, proposer) && ActorIdentity.same(joiner, checker))
                    || (ActorIdentity.same(holder, checker) && ActorIdentity.same(joiner, proposer)))) {
                throw ApiException.forbiddenAutonomy(link + "neither may " + decision + " a change the other proposed "
                        + "(segregation of duties)");
            }
            if (subject != null && ((ActorIdentity.same(holder, checker) && ActorIdentity.same(joiner, subject))
                    || (ActorIdentity.same(joiner, checker) && ActorIdentity.same(holder, subject)))) {
                throw ApiException.forbiddenAutonomy(link + "'" + checker + "' may not " + decision + " change "
                        + c.getChangeRef() + " about '" + subject + "' (segregation of duties)");
            }
        }
    }

    private static boolean credentialAnswered(UserChange j) {
        Map<String, Object> b = j.getBlockers();
        Object o = b == null ? null : b.get("outcome");
        Object login = o instanceof Map<?, ?> m ? m.get("login") : null;
        return "CREATED".equals(login) || "REACTIVATED".equals(login);
    }

    private void requireGovernedProposer(UserChange c) {
        String p = c.getProposedBy();
        String why = null;
        if (PrincipalKind.byName(p) != null) why = "'" + p + "' is a service principal";
        else {
            Set<String> roles = governance.rolesFor(p);
            PrincipalKind declared = governance.declaredKind(p);
            if (roles.contains(PrincipalKind.AI_AGENT_ROLE)) why = "'" + p + "' holds the AI_AGENT role";
            else if (declared != null && !declared.isHuman()) why = "'" + p + "' is declared " + declared.name();
            else if (roles.stream().noneMatch(ProtectedAction.USER_ADMIN_PROPOSE.allowedRoles()::contains)) {
                why = "'" + p + "' no longer holds " + HumanText.sorted(ProtectedAction.USER_ADMIN_PROPOSE.allowedRoles());
            }
        }
        if (why != null) {
            throw ApiException.conflict("USER_CHANGE_MAKER_NOT_GOVERNED: change " + c.getChangeRef() + " cannot be approved: "
                    + why + ". Reject it and propose it again under a governed maker; nothing changed");
        }
    }

    private void requirePins(UserChange c, Subject s) {
        List<String> moved = new ArrayList<>();
        Integer roleNow = s.role() == null ? null : s.role().getVersion();
        Integer hierNow = s.hierarchy() == null ? null : s.hierarchy().getVersion();
        if (!Objects.equals(roleNow, c.getPinnedRoleVersion())) {
            moved.add("ACTOR_ROLE/" + s.key() + " (pinned " + pin(c.getPinnedRoleVersion()) + ", now " + pin(roleNow) + ")");
        }
        if (!Objects.equals(hierNow, c.getPinnedHierarchyVersion())) {
            moved.add("USER_HIERARCHY/" + s.key() + " (pinned " + pin(c.getPinnedHierarchyVersion()) + ", now " + pin(hierNow) + ")");
        }
        if (!moved.isEmpty()) {
            throw ApiException.conflict("USER_CHANGE_STALE: " + HumanText.list(moved) + " moved since change " + c.getChangeRef()
                    + " was proposed; nothing changed — reject or withdraw it and propose again");
        }
        List<String> held = new ArrayList<>();
        for (String type : List.of(ACTOR_ROLE, USER_HIERARCHY)) {
            for (MasterRecord r : records.findByMasterTypeAndRecordKeyOrderByVersionDesc(type, s.key())) {
                if (RECORD_PENDING.equals(r.getStatus())) held.add(type + "/" + s.key() + " v" + r.getVersion() + " (record " + r.getId() + ")");
            }
        }
        if (!held.isEmpty()) {
            throw ApiException.conflict("USER_CHANGE_PENDING_RECORDS: " + HumanText.list(held) + " awaits approval in Master "
                    + "Data — approve or reject it first, so the change moves the records of record; nothing changed");
        }
    }

    private static String pin(Integer v) {
        return v == null ? "none" : "v" + v;
    }

    private static ApiException notPending(UserChange c) {
        return ApiException.conflict("USER_CHANGE_NOT_PENDING: change " + c.getChangeRef() + " is " + c.getStatus()
                + (c.getDecidedBy() == null ? "" : " (decided by " + c.getDecidedBy() + ")"));
    }

    // ================================================================== leaver readiness

    private boolean needsReadiness(UserChange c) {
        return LEAVER.equals(c.getKind()) || removesRm(c);
    }

    /** A mover (or revocation) that takes RM away from a person who holds it. */
    private boolean removesRm(UserChange c) {
        if (LEAVER.equals(c.getKind())) return true;
        if (JOINER.equals(c.getKind())) return false;
        Set<String> after = new TreeSet<>(strings(c.getProposed() == null ? null : c.getProposed().get("roles")));
        Set<String> now = new TreeSet<>(governance.rolesFor(storedKey(c)));
        return now.contains(RM) && !after.contains(RM);
    }

    Map<String, Object> readiness(String key, String kind, boolean removesRm) {
        Map<String, Object> remote = remoteSections(key, kind, removesRm);
        return withLocal(remote, key, kind, removesRm, null);
    }

    /** The owners' sections (outside any transaction): tasks, RM of record, ownership transfers. */
    private Map<String, Object> remoteSections(String key, String kind, boolean removesRm) {
        boolean leaver = LEAVER.equals(kind);
        List<Map<String, Object>> sections = new ArrayList<>();
        // tasks
        Map<String, Object> tasks = section("tasks", reads.workflowSource(), leaver,
                "the person's open tasks are completed, or reassigned in the Workflow Tracker");
        try {
            List<Map<String, Object>> items = new ArrayList<>();
            for (Map<String, Object> t : reads.tasks()) {
                String st = str(t.get("status"));
                if (!("OPEN".equals(st) || "ASSIGNED".equals(st))) continue;
                if (!key.equalsIgnoreCase(str(t.get("assignee")))) continue;
                items.add(item(str(t.get("taskRef")), str(t.get("taskType")) + " on " + str(t.get("subjectType")) + " "
                        + str(t.get("subjectRef")) + " (" + st + ", queue " + str(t.get("queueKey")) + ")", leaver));
            }
            read(tasks, items);
        } catch (Exception e) {
            notStated(tasks, "workflow-service", e);
        }
        sections.add(tasks);
        // RM of record
        Map<String, Object> rm = section("rmOfRecord", reads.counterpartySource(), leaver || removesRm,
                "an RM head reassigns the book (POST /counterparty/api/initiation/ownership/reassign-book) and the "
                        + "receiving RM accepts; this act never writes rmId");
        try {
            List<Map<String, Object>> items = new ArrayList<>();
            for (Map<String, Object> cp : reads.counterparties()) {
                if (!key.equalsIgnoreCase(str(cp.get("rmId")))) continue;
                items.add(item(str(cp.get("reference")), str(cp.get("legalName")), leaver || removesRm));
            }
            read(rm, items);
        } catch (Exception e) {
            notStated(rm, "counterparty-service", e);
        }
        sections.add(rm);
        // ownership transfers
        Map<String, Object> tr = section("ownershipTransfers", reads.transfersSource(), leaver || removesRm,
                "the receiving RM (or, for a claim, the owner or an RM head) decides the transfer, or it is withdrawn");
        try {
            List<Map<String, Object>> items = new ArrayList<>();
            for (Map<String, Object> t : reads.pendingTransfers()) {
                String from = str(t.get("fromRm")), to = str(t.get("toRm")), by = str(t.get("requestedBy"));
                if (!(key.equalsIgnoreCase(from) || key.equalsIgnoreCase(to) || key.equalsIgnoreCase(by))) continue;
                items.add(item(str(t.get("transferId")) .isEmpty() ? str(t.get("id")) : str(t.get("transferId")),
                        str(t.get("mode")) + " of " + str(t.get("counterpartyReference")) + " from " + from + " to " + to
                                + " (requested by " + by + ")", leaver || removesRm));
            }
            read(tr, items);
        } catch (Exception e) {
            notStated(tr, "counterparty-service", e);
        }
        sections.add(tr);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("actorKey", key);
        out.put("kind", kind);
        out.put("sections", sections);
        return out;
    }

    /** Adds the config-local sections (re-read under the approval's lock when called there) and the verdict. */
    private Map<String, Object> withLocal(Map<String, Object> remote, String key, String kind, boolean removesRm, Long changeId) {
        boolean leaver = LEAVER.equals(kind);
        @SuppressWarnings("unchecked")
        List<Map<String, Object>> sections = new ArrayList<>((List<Map<String, Object>>) remote.get("sections"));
        // reports
        Map<String, Object> rep = section("reports", "config-service USER_HIERARCHY (ACTIVE records naming the person as supervisor)",
                leaver, "a MOVER of each report names a new supervisor");
        List<Map<String, Object>> repItems = new ArrayList<>();
        Map<String, List<MasterRecord>> roleByKey = activeRoleRecordsByKey();
        for (MasterRecord r : masters.listActive(USER_HIERARCHY)) {
            if (!key.equalsIgnoreCase(str(r.getPayload() == null ? null : r.getPayload().get("supervisor")))) continue;
            List<MasterRecord> rr = roleByKey.getOrDefault(r.getRecordKey(), List.of());
            boolean reportLeft = !rr.isEmpty() && unionRoles(rr).isEmpty();
            Map<String, Object> it = item(r.getRecordKey(), "reports to " + key + (reportLeft ? " (has left: not blocking)" : ""),
                    leaver && !reportLeft);
            repItems.add(it);
        }
        read(rep, repItems);
        sections.add(rep);
        // pools
        Map<String, Object> pools = section("pools", "config-service ASSIGNMENT_POOL (ACTIVE records naming the person)",
                leaver, "remove the person from the pool's members / supervisors in Master Data");
        List<Map<String, Object>> poolItems = new ArrayList<>();
        for (MasterRecord r : masters.listActive("ASSIGNMENT_POOL")) {
            Map<String, Object> p = r.getPayload() == null ? Map.of() : r.getPayload();
            List<String> as = new ArrayList<>();
            if (strings(p.get("members")).stream().anyMatch(key::equalsIgnoreCase)) as.add("member");
            if (strings(p.get("supervisors")).stream().anyMatch(key::equalsIgnoreCase)) as.add("supervisor");
            if (!as.isEmpty()) poolItems.add(item(r.getRecordKey(), String.join(" and ", as) + " of the pool", leaver));
        }
        read(pools, poolItems);
        sections.add(pools);
        // API clients
        Map<String, Object> clients = section("apiClients", "config-service API_CLIENT (ACTIVE records owned by the person)",
                leaver, "move the client's owner in Master Data (the old secret is retired) or revoke the client");
        List<Map<String, Object>> clientItems = new ArrayList<>();
        for (MasterRecord r : masters.listActive("API_CLIENT")) {
            if (!key.equalsIgnoreCase(str(r.getPayload() == null ? null : r.getPayload().get("owner")))) continue;
            ApiClientCredential cred = clientCredentials.findByClientId(r.getRecordKey()).orElse(null);
            boolean revoked = cred != null && cred.getRevokedAt() != null;
            clientItems.add(item(r.getRecordKey(), "owns the API client" + (revoked ? " (revoked: not blocking)" : ""),
                    leaver && !revoked));
        }
        read(clients, clientItems);
        sections.add(clients);
        // pending approvals they made
        Map<String, Object> pend = section("pendingApprovals", "config-service (master records, rule-pack drafts, "
                + "default-language switches and user changes awaiting a second person)", leaver,
                "a checker approves or rejects each pending master record; a language switch or a user change is rejected "
                        + "or withdrawn");
        List<Map<String, Object>> pendItems = new ArrayList<>();
        for (MasterRecord r : masters.pendingQueue()) {
            if (!key.equalsIgnoreCase(r.getMaker())) continue;
            pendItems.add(item("master " + r.getId(), r.getMasterType() + "/" + r.getRecordKey() + " v" + r.getVersion()
                    + " awaits approval", leaver));
        }
        for (RulePack rp : rulePacks.findByActiveFalseOrderByJurisdictionAscTypeAscVersionDesc()) {
            if (!key.equalsIgnoreCase(rp.getCreatedBy())) continue;
            if (rp.getPolicySignedOffBy() != null && rp.getModelRiskSignedOffBy() != null) continue;
            pendItems.add(item("rule pack " + rp.getId(), rp.getJurisdiction() + " " + rp.getType() + " " + rp.getCode() + " v"
                    + rp.getVersion() + " is an unsigned draft they authored (not blocking: no act withdraws a draft, and "
                    + "signer ≠ author still holds)", false));
        }
        for (LanguageDefaultSwitch ls : languageSwitches.findByStatus(LanguageDefaultSwitchService.PENDING)) {
            if (!key.equalsIgnoreCase(ls.getRequestedBy())) continue;
            pendItems.add(item("language switch " + ls.getId(), "default language " + ls.getFromLanguage() + " to "
                    + ls.getToLanguage() + " awaits approval", leaver));
        }
        for (UserChange uc : changes.findByProposedByIgnoreCaseAndStatus(key, PENDING)) {
            if (changeId != null && changeId.equals(uc.getId())) continue;
            pendItems.add(item("user change " + uc.getChangeRef(), uc.getKind() + " of " + uc.getActorKey() + " awaits approval", leaver));
        }
        read(pend, pendItems);
        sections.add(pend);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("actorKey", key);
        out.put("kind", kind);
        out.put("readAt", Instant.now().toString());
        out.put("sections", sections);
        boolean ready = true;
        for (Map<String, Object> s : sections) {
            if (!Boolean.TRUE.equals(s.get("blocking"))) continue;
            if ("NOT_STATED".equals(s.get("status"))) ready = false;
            for (Object o : (List<?>) s.get("items")) if (Boolean.TRUE.equals(((Map<?, ?>) o).get("blocking"))) ready = false;
        }
        out.put("ready", ready);
        out.put("window", "The owners' sections are read before the approval's lock: a task assigned in that window lands "
                + "on a person who holds no role by the time it is worked.");
        return out;
    }

    private static List<String> blockingSummary(Map<String, Object> readiness) {
        List<String> out = new ArrayList<>();
        for (Object o : (List<?>) readiness.get("sections")) {
            Map<?, ?> s = (Map<?, ?>) o;
            if (!Boolean.TRUE.equals(s.get("blocking"))) continue;
            List<String> refs = new ArrayList<>();
            for (Object i : (List<?>) s.get("items")) {
                Map<?, ?> it = (Map<?, ?>) i;
                if (Boolean.TRUE.equals(it.get("blocking"))) refs.add(String.valueOf(it.get("ref")));
            }
            if (!refs.isEmpty()) {
                out.add(s.get("key") + ": " + refs.size() + " (" + HumanText.list(refs) + "; " + s.get("remedy") + ")");
            }
        }
        return out;
    }

    private static Map<String, Object> section(String key, String source, boolean blocking, String remedy) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("key", key);
        m.put("source", source);
        m.put("status", "READ");
        m.put("blocking", blocking);
        m.put("remedy", remedy);
        m.put("items", List.of());
        return m;
    }

    private static void read(Map<String, Object> section, List<Map<String, Object>> items) {
        section.put("status", "READ");
        section.put("items", items);
        section.put("count", items.size());
    }

    private static void notStated(Map<String, Object> section, String upstream, Exception e) {
        log.warn("leaver readiness: {} unreadable: {}", section.get("source"), e.toString());
        section.put("status", "NOT_STATED");
        section.put("reason", UpstreamErrors.reason(upstream, e));
        section.put("items", List.of());
        section.put("count", null);
    }

    private static Map<String, Object> item(String ref, String text, boolean blocking) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("ref", ref);
        m.put("text", text);
        m.put("blocking", blocking);
        return m;
    }

    // ================================================================== views and helpers

    private Map<String, Object> view(UserChange c) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("changeRef", c.getChangeRef());
        m.put("kind", c.getKind());
        m.put("actorKey", storedKey(c));
        m.put("username", c.getUsername());
        m.put("proposed", c.getProposed());
        m.put("pinnedRoleVersion", c.getPinnedRoleVersion());
        m.put("pinnedHierarchyVersion", c.getPinnedHierarchyVersion());
        m.put("reason", c.getReason());
        m.put("status", c.getStatus());
        m.put("proposedBy", c.getProposedBy());
        m.put("proposedAt", c.getProposedAt() == null ? null : c.getProposedAt().toString());
        m.put("decidedBy", c.getDecidedBy());
        m.put("decidedAt", c.getDecidedAt() == null ? null : c.getDecidedAt().toString());
        m.put("decisionComment", c.getDecisionComment());
        m.put("decidedOn", c.getBlockers());
        if (c.getSourceItemId() != null) m.put("sourceItemId", c.getSourceItemId());
        return m;
    }

    /** The key as stored on the person's ACTIVE record (the change holds its lower-case form). */
    private String storedKey(UserChange c) {
        String lower = c.getActorKey();
        for (MasterRecord r : masters.listActive(ACTOR_ROLE)) {
            if (r.getJurisdiction() == null && r.getRecordKey().equalsIgnoreCase(lower)) return r.getRecordKey();
        }
        return lower;
    }

    private Map<String, Object> before(String key) {
        Map<String, Object> m = new LinkedHashMap<>();
        MasterRecord role = null, hier = null;
        for (MasterRecord r : masters.listActive(ACTOR_ROLE)) {
            if (r.getJurisdiction() == null && r.getRecordKey().equalsIgnoreCase(key)) role = r;
        }
        for (MasterRecord r : masters.listActive(USER_HIERARCHY)) {
            if (r.getJurisdiction() == null && r.getRecordKey().equalsIgnoreCase(key)) hier = r;
        }
        Map<String, Object> p = role == null || role.getPayload() == null ? Map.of() : role.getPayload();
        m.put("displayName", p.get("displayName"));
        m.put("roles", strings(p.get("roles")));
        m.put("orgUnit", p.get("orgUnit"));
        m.put("roleVersion", role == null ? null : role.getVersion());
        m.put("hierarchy", hier == null ? null : hier.getPayload());
        m.put("hierarchyVersion", hier == null ? null : hier.getVersion());
        List<AppUser> logins = users.findByActorKeyIgnoreCase(key);
        m.put("login", logins.isEmpty() ? null : Map.of("username", logins.get(0).getUsername(), "active", logins.get(0).isActive(),
                "passwordChangeRequired", logins.get(0).isPasswordChangeRequired()));
        List<AuthSession> live = sessions.live(key);
        m.put("liveRegisteredSessions", live.size());
        return m;
    }

    private Map<String, Object> beforeOf(Subject s) {
        Map<String, Object> m = new LinkedHashMap<>();
        Map<String, Object> p = s.role() == null || s.role().getPayload() == null ? Map.of() : s.role().getPayload();
        m.put("displayName", p.get("displayName"));
        m.put("roles", new ArrayList<>(s.roles()));
        m.put("orgUnit", p.get("orgUnit"));
        m.put("roleVersion", s.role() == null ? null : s.role().getVersion());
        m.put("hierarchy", s.hierarchy() == null ? null : s.hierarchy().getPayload());
        m.put("login", s.login() == null ? null : Map.of("username", s.login().getUsername(), "active", s.login().isActive()));
        return m;
    }

    private Map<String, Object> limitsNote(UserChange c) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("sessions", builtInLogins()
                ? "A leaver's registered sessions are ended on approval (the gateway refuses them from its next refresh). "
                        + "Sessions minted before this release are not registered and end at their own expiry, at most the session cap."
                : "Under " + securityMode + " the identity provider owns sessions: a leaver's identity-provider session "
                        + "is not ended here (end it at the identity provider). The role-cache push is not delivered under "
                        + securityMode + " (each service asks a bearer of it, and the push carries none): a removed role "
                        + "or a moved org unit takes effect at each service's role-cache life (helix.rbac.cache-ttl-seconds, "
                        + "default 5 s), "
                        + "and the approval's answer names each service it could not tell.");
        m.put("login", builtInLogins() ? "built-in" : "NOT_APPLICABLE (the identity provider owns credentials)");
        if (JOINER.equals(c.getKind())) {
            m.put("lockout", "A returning person's sign-in lockout, if any, stays until an access administrator unlocks it.");
        }
        return m;
    }

    private UserChange find(String ref) {
        if (ref == null || ref.isBlank()) throw ApiException.badRequest("a change reference is required");
        return changes.findByChangeRef(ref.strip()).orElseThrow(() -> ApiException.notFound("No user change " + ref));
    }

    /** ACTIVE ACTOR_ROLE records grouped by key (case-insensitive), the default line first. */
    private Map<String, List<MasterRecord>> activeRoleRecordsByKey() {
        Map<String, List<MasterRecord>> out = new TreeMap<>(String.CASE_INSENSITIVE_ORDER);
        for (MasterRecord r : masters.listActive(ACTOR_ROLE)) {
            List<MasterRecord> l = out.computeIfAbsent(r.getRecordKey(), k -> new ArrayList<>());
            if (r.getJurisdiction() == null) l.add(0, r);
            else l.add(r);
        }
        return out;
    }

    /** The person rule: not a service name, not declared SERVICE / AI_AGENT, not an AI_AGENT holder. */
    private boolean isPerson(String key) {
        if (PrincipalKind.byName(key) != null) return false;
        PrincipalKind d = governance.declaredKind(key);
        if (d != null && !d.isHuman()) return false;
        return !governance.rolesFor(key).contains(PrincipalKind.AI_AGENT_ROLE);
    }

    /** Every role a protected action names, plus every role an ACTIVE ACTOR_ROLE record holds. */
    private Set<String> roleVocabulary() {
        Set<String> out = new TreeSet<>();
        for (ProtectedAction a : ProtectedAction.values()) out.addAll(a.allowedRoles());
        for (MasterRecord r : masters.listActive(ACTOR_ROLE)) out.addAll(strings(r.getPayload() == null ? null : r.getPayload().get("roles")));
        return out;
    }

    private static Set<String> unionRoles(List<MasterRecord> recs) {
        Set<String> out = new TreeSet<>();
        for (MasterRecord r : recs) out.addAll(strings(r.getPayload() == null ? null : r.getPayload().get("roles")));
        return out;
    }

    private static boolean sameHierarchy(Map<String, Object> a, Map<String, Object> b) {
        if (a == null || b == null) return a == b;
        for (String k : HIERARCHY_FIELDS) {
            if (a.containsKey(k) && !Objects.equals(str(a.get(k)), str(b.get(k)))) return false;
        }
        return true;
    }

    private static List<String> roles(Object raw, boolean required) {
        if (!(raw instanceof List<?> l)) throw ApiException.badRequest("roles must be a list of role names");
        Set<String> out = new TreeSet<>();
        for (Object o : l) {
            if (!(o instanceof String s) || s.isBlank()) throw ApiException.badRequest("roles must be a list of role names");
            out.add(s.strip());
        }
        if (required && out.isEmpty()) {
            throw ApiException.badRequest("roles must name at least one role (a person with none is a leaver)");
        }
        return new ArrayList<>(out);
    }

    private static Map<String, Object> hierarchy(Object raw) {
        if (!(raw instanceof Map<?, ?> m)) throw ApiException.badRequest("hierarchy must be {supervisor, department?, role?}");
        Map<String, Object> out = new LinkedHashMap<>();
        for (Map.Entry<?, ?> e : m.entrySet()) {
            String k = String.valueOf(e.getKey());
            if (!HIERARCHY_FIELDS.contains(k)) throw ApiException.badRequest("'" + k + "' is not a hierarchy field (supervisor, department, role)");
            if (e.getValue() == null) continue;
            String v = str(e.getValue());
            if (v.length() > 80) throw ApiException.badRequest("hierarchy." + k + " is at most 80 characters");
            if (!v.isEmpty()) out.put(k, v);
        }
        if (!out.containsKey("supervisor")) throw ApiException.badRequest("hierarchy.supervisor is required when a hierarchy is given");
        return out;
    }

    private static String displayName(Object raw, boolean required) {
        String s = str(raw);
        if (required && s.isEmpty()) throw ApiException.badRequest("displayName is required");
        if (s.length() > 120) throw ApiException.badRequest("displayName is at most 120 characters");
        return s;
    }

    private static String reason(Object raw, String field, String what) {
        String s = str(raw);
        if (s.length() < MIN_REASON) {
            throw ApiException.badRequest(field + " is required: at least " + MIN_REASON + " characters saying " + what);
        }
        if (s.length() > MAX_REASON) throw ApiException.badRequest(field + " is at most " + MAX_REASON + " characters");
        return s;
    }

    static String str(Object o) {
        return o == null ? "" : String.valueOf(o).strip();
    }

    /** An org unit as endState reads a proposed one: trimmed, and a blank value is no unit (null). */
    static String unitOrNull(Object o) {
        String u = o == null ? null : str(o);
        return u == null || u.isEmpty() ? null : u;
    }

    static List<String> strings(Object raw) {
        List<String> out = new ArrayList<>();
        if (raw instanceof Iterable<?> it) for (Object o : it) if (o != null) out.add(String.valueOf(o));
        return out;
    }

    private static String newCredential() {
        StringBuilder sb = new StringBuilder(CREDENTIAL_LENGTH);
        for (int i = 0; i < CREDENTIAL_LENGTH; i++) sb.append(ALPHABET.charAt(RANDOM.nextInt(ALPHABET.length())));
        return sb.toString();
    }
}
