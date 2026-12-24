package com.helix.common.rbac;

import com.helix.common.http.HelixRestClients;
import com.helix.common.security.AuthContext;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Resolves an actor's roles from the {@code ACTOR_ROLE} master in config-service
 * (recordKey = actor name, payload {@code roles: [..]}), and enforces
 * {@link ProtectedAction} gates: 403 when the actor holds none of the action's
 * allowed roles. This layers ON TOP of name-equality SoD — the two checks answer
 * different questions ("may this person do this at all?" vs "are maker and
 * checker different people?") and both must pass.
 *
 * <p><b>Caching &amp; outage behaviour</b> mirrors
 * {@link com.helix.common.governance.AiGovernanceClient}: one snapshot fetch of
 * the full ACTOR_ROLE list per TTL window (lock-guarded), stale-served on refresh
 * failure. With no snapshot ever fetched (a cold-start outage) the answer is the
 * governed <b>RBAC posture</b> ({@code GOVERNANCE_POSTURE/rbac}, G7): <b>fail-closed by
 * default</b> — {@link #rolesFor} throws {@code forbiddenPosture} (403
 * {@code RBAC_POSTURE_DENY}) so a role-gated write is denied rather than waved through
 * while config-service is unreachable. Fail-open (allow with a WARN; name-equality SoD
 * still applies) is available only as a governed maker-checker change to that master
 * record. Before the posture record itself has ever been read, the cold-start property
 * {@code helix.rbac.fail-closed-default} decides, and it defaults to {@code true} — the
 * same fail-closed answer (REVIEW-ASSESSMENT (i)#6). An actor that is simply absent from
 * a HEALTHY directory is denied — that is the point of a directory — and a healthy
 * directory is unaffected by the posture either way.</p>
 *
 * <p><b>Who decides in a REAL outage</b> (KNOWN-DEFECTS refute minor 5). The posture record used to
 * be read only on the cold-start branch, and {@link #invalidate()} dropped it together with the
 * directory — so when config-service really was down (the posture unreadable too) and anything
 * invalidated the cache (the per-service cache endpoint, or {@code WorkflowEngine.requireRole}
 * re-fetching for an empty-role actor), the deployment property answered and the governed record
 * never did. Now: (1) every successful ACTOR_ROLE fetch also reads the posture record (its own TTL
 * caches it), so whenever a directory snapshot was ever read the governed posture was read with it;
 * (2) {@link #invalidate()} EXPIRES the posture rather than dropping it — the next lookup re-reads
 * it, and if that re-read fails the LAST-KNOWN governed posture still answers (reported as
 * {@code MASTER_LAST_KNOWN}); (3) the property decides only when no posture record was ever read
 * (a genuine cold start) or the record read holds no {@code rbac} entry
 * ({@code PROPERTY_FALLBACK}).</p>
 *
 * <p><b>The directory across an invalidate in a real outage</b> (the minor-5 residue) is an OWNER CALL, opt-in:
 * {@code helix.rbac.invalidate-keeps-stale}. At its default ({@code false}) {@link #invalidate()} DROPS the
 * ACTOR_ROLE / ACTION_ROLE snapshots, so when config-service is down the re-read after it finds nothing and every
 * later actor is decided by the governed posture alone (fail-closed: denied) until config-service returns — a
 * just-revoked role is never served from the copy it replaced. Set {@code true}, {@link #invalidate()} only EXPIRES
 * them: the next lookup is forced to refresh, and a refresh that fails keeps serving the stale snapshot exactly as a
 * lapsed TTL does (an actor the stale directory holds no record for is still refused by every role gate). The
 * setting is reported on the posture view ({@code invalidateKeepsStale}).</p>
 */
@Component
@ConditionalOnProperty(name = "helix.config-service.base-url")
public class ActorDirectory {

    private static final Logger log = LoggerFactory.getLogger(ActorDirectory.class);

    private final RestClient client;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.security.StepUpGuard stepUp;
    private final long ttlSeconds;
    private final long postureTtlSeconds;
    private final boolean failClosedDefault;
    private final boolean invalidateKeepsStale; // opt-in owner call: invalidate() EXPIRES the directory, never drops it
    private final String serviceName;
    private final Object refreshLock = new Object();
    private final Object postureLock = new Object();
    private volatile Snapshot snapshot;         // null until the first successful ACTOR_ROLE fetch
    private volatile Snapshot postureSnapshot;  // null until the first successful GOVERNANCE_POSTURE fetch;
                                                // invalidate() EXPIRES it (last-known kept), never drops it
    private volatile boolean postureServedStale; // the last posture read served the last-known record (re-read failed)
    private volatile Instant postureReadAt;     // when the governed posture record was last read successfully
    private volatile boolean directoryServedStale; // the last ACTOR_ROLE read served the stale snapshot (refresh failed);
                                                // false after a fresh read, and when no snapshot was left to serve
    private volatile boolean simulateOutage;    // test-only: forces the real cold-start (records==null) branch
    private volatile boolean simulateConfigUnreachable; // test-only: every config read FAILS inside its try,
                                                        // so the genuine stale-serving branches run

    public ActorDirectory(@Value("${helix.config-service.base-url}") String baseUrl,
                          @Value("${helix.rbac.cache-ttl-seconds:5}") long ttlSeconds,
                          @Value("${helix.rbac.posture-cache-ttl-seconds:5}") long postureTtlSeconds,
                          @Value("${helix.rbac.fail-closed-default:true}") boolean failClosedDefault,
                          @Value("${spring.application.name:unknown}") String serviceName,
                          @Value("${helix.rbac.connect-timeout-ms:2000}") long connectMs,
                          @Value("${helix.rbac.read-timeout-ms:3000}") long readMs,
                          @Value("${helix.rbac.invalidate-keeps-stale:false}") boolean invalidateKeepsStale) {
        // Bounded: a TTL refresh can happen while a caller's transaction holds the single SQLite connection
        // (workflow engine / task paths), so a hung config-service must become a bounded failure — the
        // fail-closed posture then refuses — never an indefinitely held connection.
        this.client = HelixRestClients.named("common.actor-directory").urlConnection()
                .legacyConnectMs("helix.rbac.connect-timeout-ms", connectMs)
                .legacyReadMs("helix.rbac.read-timeout-ms", readMs)
                .build(baseUrl);
        this.ttlSeconds = ttlSeconds;
        this.postureTtlSeconds = postureTtlSeconds;
        this.failClosedDefault = failClosedDefault;
        this.invalidateKeepsStale = invalidateKeepsStale;
        this.serviceName = serviceName;
    }

    /**
     * The actor's roles per the directory; empty set when unknown. When the directory is
     * UNAVAILABLE the behaviour depends on the governance posture (G7): fail-closed (the
     * default) throws a 403 so the outage denies; fail-open (a governed flip) returns null so
     * callers apply their conservative-but-permissive fallback. A healthy directory is never
     * affected either way.
     */
    public Set<String> rolesFor(String actor) {
        // Real-auth override (helix.security.mode=oidc|ldap): when the request carries a verified
        // credential, that identity's roles ARE the truth and win over the ACTOR_ROLE directory —
        // no config-service round-trip needed. Inert in the default 'none' profile (current()==null),
        // so the existing directory-resolution behaviour is preserved byte-identical.
        AuthContext.Identity authed = AuthContext.current();
        if (authed != null && authed.actor() != null && authed.actor().equals(actor)) {
            return new TreeSet<>(authed.roles());
        }
        List<Map<String, Object>> recs = records();
        if (recs == null) {
            if (failClosed()) {
                throw ApiException.forbiddenPosture(actor);   // FAIL-CLOSED — deny on outage
            }
            return null;                                      // FAIL-OPEN — unchanged behaviour
        }
        Set<String> roles = new TreeSet<>();
        if (actor == null || actor.isBlank()) return roles;
        for (Map<String, Object> r : recs) {
            if (!actor.equals(r.get("recordKey"))) continue;
            Object payload = r.get("payload");
            if (payload instanceof Map<?, ?> p) {
                Object raw = p.get("roles");
                if (raw instanceof List<?> list) {
                    for (Object role : list) roles.add(String.valueOf(role));
                }
            }
        }
        return roles;
    }

    /**
     * Org hierarchy I (week U1): the org unit the actor's ACTOR_ROLE record names in its optional {@code payload.orgUnit}
     * (config-service validates that it names an ACTIVE {@code ORG_UNIT}); {@code null} when the record names none or the
     * directory holds no record for the actor. A directory OUTAGE follows the governed posture as {@link #rolesFor}
     * does: fail-closed throws 403, fail-open returns {@code null}. Nothing reads it in U1.
     */
    public String orgUnit(String actor) {
        List<Map<String, Object>> recs = records();
        if (recs == null) {
            if (failClosed()) throw ApiException.forbiddenPosture(actor);
            return null;
        }
        if (actor == null || actor.isBlank()) return null;
        String unit = null;
        for (Map<String, Object> r : recs) {
            if (!actor.equals(r.get("recordKey"))) continue;
            if (r.get("payload") instanceof Map<?, ?> p && p.get("orgUnit") instanceof String s && !s.isBlank()) {
                unit = s.strip();
            }
        }
        return unit;
    }

    /**
     * The ACTOR_ROLE record keys that name {@code actor} as {@link com.helix.common.actor.ActorIdentity#same} compares
     * names (canonicalised, case-insensitive), in the directory's order, each once — so a caller naming a THIRD party
     * (an attendee typed "CRO" for the record "cro") can read that party's roles under the directory's own key, which
     * {@link #rolesFor} matches exactly. Empty for a blank name or one no record names. An outage follows the governed
     * posture exactly as {@link #rolesFor} does: fail-closed throws 403, fail-open returns {@code null} (unknown).
     */
    public List<String> recordKeysNaming(String actor) {
        List<Map<String, Object>> recs = records();
        if (recs == null) {
            if (failClosed()) {
                throw ApiException.forbiddenPosture(actor);
            }
            return null;
        }
        if (actor == null || actor.isBlank()) return List.of();
        java.util.LinkedHashSet<String> keys = new java.util.LinkedHashSet<>();
        for (Map<String, Object> r : recs) {
            if (r.get("recordKey") instanceof String key && com.helix.common.actor.ActorIdentity.same(key, actor)) {
                keys.add(key);
            }
        }
        return List.copyOf(keys);
    }

    /**
     * WHAT KIND OF PRINCIPAL this actor is (P0-3c) — see {@link com.helix.common.actor.PrincipalKind} for
     * the resolution order: the system-principal NAME rule first (no directory read), then the ACTOR_ROLE
     * record's declared {@code payload.principalKind}, then the {@code AI_AGENT} role (the stricter
     * non-human reading wins over a declared HUMAN), else HUMAN. An actor absent from a healthy directory
     * is a HUMAN with no roles (every role gate still refuses it). A directory OUTAGE follows the governed
     * posture exactly as {@link #rolesFor} does: fail-closed throws 403, fail-open returns {@code null}
     * (unknown — a caller must not read that as HUMAN).
     */
    public com.helix.common.actor.PrincipalKind principalKind(String actor) {
        com.helix.common.actor.PrincipalKind byName = com.helix.common.actor.PrincipalKind.byName(actor);
        if (byName != null) return byName;
        Set<String> roles = rolesFor(actor);   // throws under fail-closed on an outage
        if (roles == null) return null;        // fail-open outage: unknown
        com.helix.common.actor.PrincipalKind declared = null;
        List<Map<String, Object>> recs = records();
        if (recs != null) {
            for (Map<String, Object> r : recs) {
                if (!actor.equals(r.get("recordKey"))) continue;
                if (r.get("payload") instanceof Map<?, ?> p) {
                    com.helix.common.actor.PrincipalKind k = com.helix.common.actor.PrincipalKind.parse(p.get("principalKind"));
                    if (k != null) declared = k;
                }
            }
        }
        if (declared == com.helix.common.actor.PrincipalKind.SERVICE) return declared;
        if (declared == com.helix.common.actor.PrincipalKind.AI_AGENT
                || roles.contains(com.helix.common.actor.PrincipalKind.AI_AGENT_ROLE)) {
            return com.helix.common.actor.PrincipalKind.AI_AGENT;
        }
        return com.helix.common.actor.PrincipalKind.HUMAN;
    }

    /**
     * Hard gate at the head of a role-protected transition. 403 when the actor
     * holds none of the action's allowed roles.
     */
    public void require(String actor, ProtectedAction action) {
        // Theme R: a sensitive act the governed LOGIN_POLICY lists needs a recent re-authentication (OFF as shipped).
        requireStepUp(actor, action);
        Set<String> roles = rolesFor(actor);
        if (roles == null) {
            // Cold-start outage — no directory ever fetched — under the governed FAIL-OPEN posture
            // (fail-closed threw from rolesFor above). Allow, loudly; name-equality SoD still applies.
            log.warn("ACTOR_ROLE directory unavailable and no snapshot cached — allowing '{}' for {} (fail-open)",
                    actor, action.key());
            return;
        }
        Set<String> permitted = allowedRolesFor(action);
        boolean allowed = roles.stream().anyMatch(permitted::contains);
        if (!allowed) {
            throw ApiException.forbiddenAutonomy(
                    "Actor '" + actor + "' does not hold a role permitted to perform " + action.key()
                    + " (needs one of " + HumanText.sorted(permitted) + "; has " + HumanText.sorted(roles)
                    + ") — see the ACTOR_ROLE + ACTION_ROLE masters");
        }
    }

    /**
     * SOFT gate for broad first-line actions (e.g. origination) where the intent is "keep the
     * wrong line of defence OUT" rather than "allow only a whitelist". Denies ONLY when the
     * directory positively recognises the actor as holding roles that are ALL outside the action's
     * allowed set (e.g. a COMPLIANCE-only actor originating). An unroled / unknown actor (empty
     * roles) is allowed, and so is a directory outage under the governed fail-open posture (null);
     * under the default fail-closed posture an outage is denied by {@link #rolesFor} before this
     * gate is reached. The gate narrows only for a role we positively recognise, mirroring the
     * frontend's default-permissive nav philosophy. Money
     * movement and named sign-offs must use the HARD {@link #require} instead.
     */
    public void requireRecognised(String actor, ProtectedAction action) {
        Set<String> roles = rolesFor(actor);
        if (roles != null && !roles.isEmpty()) {
            // Outage (null) or unroled/unknown actor (empty) → permissive; only narrow for a
            // role the directory positively recognises. Name-equality SoD still applies elsewhere.
            Set<String> permitted = allowedRolesFor(action);
            boolean allowed = roles.stream().anyMatch(permitted::contains);
            if (!allowed) {
                throw ApiException.forbiddenAutonomy(
                        "Actor '" + actor + "' holds only roles outside those permitted to " + action.key()
                        + " (needs one of " + HumanText.sorted(permitted) + "; has " + HumanText.sorted(roles)
                        + ") — origination is a first-line act; see the ACTOR_ROLE + ACTION_ROLE masters");
            }
        }
        // Theme R: a soft gate admits — and a listed action still needs the person's recent re-authentication.
        requireStepUp(actor, action);
    }

    /**
     * Theme R step-up for ONE act, for every gate of a {@link ProtectedAction} — {@link #require} and
     * {@link #requireRecognised} run it, and a gate that resolves the action's roles another way (its own
     * {@code rolesFor} + {@link #allowedRolesFor} comparison, a scope resolver, a pinned directory answer) must call it
     * too, or the action belongs in {@code LoginPolicy.NOT_STEP_UP_ENFORCED}. 403 {@code STEP_UP_REQUIRED}
     * ({@link com.helix.common.security.StepUpGuard.StepUpRequired}) when the governed LOGIN_POLICY lists the action
     * and the request shows no re-authentication within its {@code maxAgeSeconds}.
     *
     * <p>A PERSON's act only: a principal the name rule makes a service ({@code system.*}, {@code engine.*}, an API
     * client), or one the directory declares SERVICE or AI_AGENT (the Power BI reader {@code powerbi.reader}, say), is
     * never asked — it has no session to re-authenticate, and its own person-only rule, where the act has one, is the
     * gate's to apply. A principal whose kind cannot be read (an outage) is asked, never waved through. With step-up
     * OFF (shipped) or the action not listed, nothing is read beyond the cached policy and nothing changes.</p>
     */
    public void requireStepUp(String actor, ProtectedAction action) {
        if (stepUp == null || action == null) return;
        if (com.helix.common.actor.PrincipalKind.byName(actor) != null) return;
        com.helix.common.security.LoginPolicy pol = stepUp.policy();
        if (!pol.stepUp().requires(action)) return;
        com.helix.common.actor.PrincipalKind kind;
        try {
            kind = principalKind(actor);
        } catch (RuntimeException unreadable) {
            kind = null;   // the directory could not say: ask, as for a person (the gate's own read refuses an outage)
        }
        if (kind == com.helix.common.actor.PrincipalKind.SERVICE || kind == com.helix.common.actor.PrincipalKind.AI_AGENT) {
            return;
        }
        com.helix.common.security.StepUpGuard.enforce(pol, action);
    }

    /**
     * {@link #requireStepUp} as a question, for a read that SHOWS less rather than refusing (the scheduled-send log's
     * bank-wide row count): true when the action needs no step-up for this principal or the request shows one.
     */
    public boolean stepUpSatisfied(String actor, ProtectedAction action) {
        try {
            requireStepUp(actor, action);
            return true;
        } catch (com.helix.common.security.StepUpGuard.StepUpRequired refused) {
            return false;
        }
    }

    // ---- action->role catalogue (admin-configurable ProtectedAction overrides) ---------------

    private volatile Snapshot actionRoleSnapshot;   // null until the first ACTION_ROLE fetch

    /**
     * Roles permitted to perform an action: the {@code ACTION_ROLE} master override (recordKey ==
     * {@link ProtectedAction#key()}, payload {@code roles:[..]}) when present and non-empty, else the
     * compile-time enum fallback ({@link ProtectedAction#allowedRoles()}). This makes "who may do
     * what" admin-editable as DATA (maker-checker) while the enum stays the safe default — behaviour
     * is byte-identical when the master mirrors the enum (as seeded) or is unavailable.
     */
    public Set<String> allowedRolesFor(ProtectedAction action) {
        List<Map<String, Object>> recs = actionRoleRecords();
        if (recs != null) {
            for (Map<String, Object> r : recs) {
                if (!action.key().equals(r.get("recordKey"))) continue;
                if (r.get("payload") instanceof Map<?, ?> p && p.get("roles") instanceof List<?> list
                        && !list.isEmpty()) {
                    Set<String> out = new TreeSet<>();
                    for (Object o : list) out.add(String.valueOf(o));
                    return out;
                }
            }
        }
        return action.allowedRoles();
    }

    /** Effective action → allowed-roles catalogue (master override where present, else enum), for the admin/governance view. */
    public Map<String, Object> catalogue() {
        List<Map<String, Object>> recs = actionRoleRecords();
        Map<String, Object> out = new LinkedHashMap<>();
        for (ProtectedAction a : ProtectedAction.values()) {
            boolean overridden = false;
            if (recs != null) {
                for (Map<String, Object> r : recs) {
                    if (a.key().equals(r.get("recordKey")) && r.get("payload") instanceof Map<?, ?> p
                            && p.get("roles") instanceof List<?> l && !l.isEmpty()) {
                        overridden = true;
                        break;
                    }
                }
            }
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("action", a.key());
            row.put("roles", new java.util.ArrayList<>(allowedRolesFor(a)));
            row.put("source", overridden ? "ACTION_ROLE_MASTER" : "ENUM_FALLBACK");
            out.put(a.name(), row);
        }
        return out;
    }

    private List<Map<String, Object>> actionRoleRecords() {
        Snapshot s = actionRoleSnapshot;
        if (s != null && s.until.isAfter(Instant.now())) {
            return s.records;
        }
        synchronized (refreshLock) {
            s = actionRoleSnapshot;
            if (s != null && s.until.isAfter(Instant.now())) {
                return s.records;
            }
            try {
                failIfSimulatedUnreachable();
                @SuppressWarnings("unchecked")
                List<Map<String, Object>> recs = client.get()
                        .uri("/api/masters/ACTION_ROLE")
                        .retrieve()
                        .body(List.class);
                Snapshot fresh = new Snapshot(recs == null ? List.of() : recs,
                        Instant.now().plusSeconds(ttlSeconds));
                actionRoleSnapshot = fresh;
                return fresh.records;
            } catch (Exception e) {
                if (s != null) {
                    log.warn("ACTION_ROLE refresh failed ({}); serving stale snapshot", e.getMessage());
                    return s.records;
                }
                log.warn("ACTION_ROLE fetch failed and no snapshot cached ({}) — using enum fallback", e.getMessage());
                return null;   // fall back to the compile-time enum
            }
        }
    }

    /**
     * Make the next lookup re-fetch, so an approved ACTOR_ROLE / ACTION_ROLE / GOVERNANCE_POSTURE change
     * takes effect now instead of after the TTL. Exposed per-service via the cache endpoint. (The engine's one
     * re-read for an empty-role actor uses {@link #refreshForUnknownActor()}, which never drops the directory.)
     *
     * <p>The directory and action-role snapshots are dropped (a role change, a revocation above all, must
     * not be answered from the copy it replaced) — unless the owner opted into
     * {@code helix.rbac.invalidate-keeps-stale}: then they are EXPIRED, so the next lookup still re-reads them,
     * but a re-read that fails serves the stale copy (as a lapsed TTL does) instead of handing every later actor
     * to the posture alone. The posture snapshot is EXPIRED, not dropped, either way: the next
     * {@link #failClosed()} re-reads the governed record, and if config-service is unreachable then, the
     * last-known governed posture still decides — not the deployment property, which answers only when no
     * posture record was ever read (KNOWN-DEFECTS refute minor 5).</p>
     */
    /**
     * Re-read the ACTOR_ROLE directory once for an actor the snapshot holds no record for (a role granted since the
     * snapshot was read). It EXPIRES the directory snapshot — never drops it, whatever
     * {@code helix.rbac.invalidate-keeps-stale} says — so the next lookup re-reads it and a re-read that fails keeps
     * serving the snapshot. {@link #invalidate()} used to be called here: at its default it DROPPED the snapshot,
     * so during a config-service outage one request naming an unknown actor (a typo, an unknown caller) left the
     * service with no directory and refused every later actor, legitimate ones included, until config-service
     * returned. The action-role and posture snapshots are not touched: an unknown actor says nothing about them.
     */
    public void refreshForUnknownActor() {
        Snapshot d = snapshot;
        if (d != null) snapshot = new Snapshot(d.records, Instant.EPOCH);
    }

    /**
     * EXPIRE the directory, action-role and posture snapshots, keeping each, whatever
     * {@code helix.rbac.invalidate-keeps-stale} says: the next lookup re-reads them, and a re-read that fails serves the
     * last copy exactly as a lapsed TTL does. The cache bus's resync after a (re)LISTEN uses this — a reconnect is an
     * infrastructure event, not a governed change, so it must never hand every actor to the posture alone the way a
     * dropping {@link #invalidate()} does during an outage. A notice echoing an operator's invalidate still runs
     * {@link #invalidate()}.
     */
    public void expire() {
        Snapshot d = snapshot;
        if (d != null) snapshot = new Snapshot(d.records, Instant.EPOCH);
        Snapshot a = actionRoleSnapshot;
        if (a != null) actionRoleSnapshot = new Snapshot(a.records, Instant.EPOCH);
        Snapshot p = postureSnapshot;
        if (p != null) postureSnapshot = new Snapshot(p.records, Instant.EPOCH);
    }

    public void invalidate() {
        if (invalidateKeepsStale) {
            Snapshot d = snapshot;
            if (d != null) snapshot = new Snapshot(d.records, Instant.EPOCH);
            Snapshot a = actionRoleSnapshot;
            if (a != null) actionRoleSnapshot = new Snapshot(a.records, Instant.EPOCH);
        } else {
            snapshot = null;
            actionRoleSnapshot = null;
            directoryServedStale = false;   // nothing is served now: until a read succeeds the posture alone decides
        }
        Snapshot p = postureSnapshot;
        if (p != null) {
            postureSnapshot = new Snapshot(p.records, Instant.EPOCH);
        }
    }

    /**
     * Test-only: return this directory to its BOOT state — nothing ever read (no directory, action-role
     * or posture snapshot, no last-known posture) — so an e2e can observe a genuine cold start on a
     * running service. Reachable only through {@link RbacOutageSimulationController}, which does not exist
     * unless {@code helix.rbac.simulate-outage-enabled=true}.
     */
    public void forgetEverything() {
        synchronized (refreshLock) {
            snapshot = null;
            actionRoleSnapshot = null;
            directoryServedStale = false;
        }
        synchronized (postureLock) {
            postureSnapshot = null;
            postureServedStale = false;
            postureReadAt = null;
        }
    }

    // ---- governance posture (G7) --------------------------------------------------------------

    /**
     * True when the current posture is FAIL-CLOSED (deny on directory outage). The
     * {@code GOVERNANCE_POSTURE/rbac} record decides — as read now, or, when config-service cannot be
     * read, as LAST read (an {@link #invalidate()} keeps it). Only when no posture record was ever read,
     * or the record read holds no {@code rbac} entry, does the cold-start property
     * {@code helix.rbac.fail-closed-default} decide — default {@code true}.
     */
    public boolean failClosed() {
        return postureDecision().failClosed();
    }

    /** The posture in force and what decided it: {@code MASTER}, {@code MASTER_LAST_KNOWN} or {@code PROPERTY_FALLBACK}. */
    private PostureDecision postureDecision() {
        List<Map<String, Object>> recs = postureRecords();
        if (recs == null) {
            return new PostureDecision(failClosedDefault, "PROPERTY_FALLBACK");   // never read: a genuine cold start
        }
        String source = postureServedStale ? "MASTER_LAST_KNOWN" : "MASTER";
        for (Map<String, Object> r : recs) {
            if (!"rbac".equals(r.get("recordKey"))) continue;
            if (r.get("payload") instanceof Map<?, ?> p) {
                Object v = p.get("failClosed");
                if (v instanceof Boolean b) return new PostureDecision(b, source);
                if (v instanceof String s) return new PostureDecision(Boolean.parseBoolean(s), source);
            }
        }
        return new PostureDecision(failClosedDefault, "PROPERTY_FALLBACK");       // read, but no governed rbac record
    }

    private record PostureDecision(boolean failClosed, String source) { }

    /**
     * Examiner/health view of the effective posture on this service: {@code failClosed}, and the
     * {@code source} that decided it — {@code MASTER} (the governed record, read fresh),
     * {@code MASTER_LAST_KNOWN} (the governed record as last read; config-service could not be read
     * now) or {@code PROPERTY_FALLBACK} (no governed rbac record was ever read: the deployment property
     * {@code helix.rbac.fail-closed-default} decides). {@code postureReadAt} is the last successful read.
     */
    public Map<String, Object> postureStatus() {
        PostureDecision d = postureDecision();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", serviceName);
        out.put("failClosed", d.failClosed());
        out.put("source", d.source());
        Instant readAt = postureReadAt;
        out.put("postureReadAt", readAt == null ? null : readAt.toString());
        out.put("propertyDefault", failClosedDefault);
        // The owner's call on the directory across an invalidate during an outage (helix.rbac.invalidate-keeps-stale):
        // false = dropped (the posture alone decides until config-service returns), true = expired (stale served).
        out.put("invalidateKeepsStale", invalidateKeepsStale);
        out.put("directoryServedStale", directoryServedStale);
        out.put("simulateOutage", simulateOutage);
        out.put("simulateConfigUnreachable", simulateConfigUnreachable);
        return out;
    }

    /** Test-only: forces the genuine cold-start outage branch without a real network failure. */
    public void setSimulateOutage(boolean on) {
        this.simulateOutage = on;
    }

    public boolean isSimulateOutage() {
        return simulateOutage;
    }

    /**
     * Test-only: every config-service read this directory makes (ACTOR_ROLE, ACTION_ROLE,
     * GOVERNANCE_POSTURE) FAILS inside its try block, as a real network failure would, so the genuine
     * stale-serving / last-known / cold-start branches run. Unlike {@link #setSimulateOutage} it hides
     * the posture record too — that is what a real config-service outage does.
     */
    public void setSimulateConfigUnreachable(boolean on) {
        this.simulateConfigUnreachable = on;
    }

    public boolean isSimulateConfigUnreachable() {
        return simulateConfigUnreachable;
    }

    private void failIfSimulatedUnreachable() {
        if (simulateConfigUnreachable) {
            throw new IllegalStateException("simulated: config-service unreachable (test-only switch)");
        }
    }

    private List<Map<String, Object>> postureRecords() {
        // NB: deliberately NOT gated by simulateOutage — an ACTOR_ROLE outage must not hide the
        // posture, or fail-closed could never be observed during the (simulated) directory outage.
        Snapshot s = postureSnapshot;
        if (s != null && s.until.isAfter(Instant.now())) {
            return s.records;
        }
        synchronized (postureLock) {
            s = postureSnapshot;
            if (s != null && s.until.isAfter(Instant.now())) {
                return s.records;
            }
            try {
                failIfSimulatedUnreachable();
                @SuppressWarnings("unchecked")
                List<Map<String, Object>> recs = client.get()
                        .uri("/api/masters/GOVERNANCE_POSTURE")
                        .retrieve()
                        .body(List.class);
                Snapshot fresh = new Snapshot(recs == null ? List.of() : recs,
                        Instant.now().plusSeconds(postureTtlSeconds));
                postureSnapshot = fresh;
                postureServedStale = false;
                postureReadAt = Instant.now();
                return fresh.records;
            } catch (Exception e) {
                if (s != null) {
                    // The LAST-KNOWN governed posture (kept across invalidate()) still decides.
                    log.warn("GOVERNANCE_POSTURE refresh failed ({}); serving the last-known governed posture",
                            e.getMessage());
                    postureServedStale = true;
                    return s.records;
                }
                log.warn("GOVERNANCE_POSTURE fetch failed and no posture was ever read ({}) — the deployment"
                        + " property helix.rbac.fail-closed-default decides", e.getMessage());
                return null;
            }
        }
    }

    private List<Map<String, Object>> records() {
        if (simulateOutage) return null;   // test-only cold-start simulation (real branch below)
        Snapshot s = snapshot;
        if (s != null && s.until.isAfter(Instant.now())) {
            return s.records;
        }
        List<Map<String, Object>> out;
        synchronized (refreshLock) {
            s = snapshot;
            if (s != null && s.until.isAfter(Instant.now())) {
                return s.records;
            }
            try {
                failIfSimulatedUnreachable();
                @SuppressWarnings("unchecked")
                List<Map<String, Object>> recs = client.get()
                        .uri("/api/masters/ACTOR_ROLE")
                        .retrieve()
                        .body(List.class);
                Snapshot fresh = new Snapshot(recs == null ? List.of() : recs,
                        Instant.now().plusSeconds(ttlSeconds));
                snapshot = fresh;
                directoryServedStale = false;
                out = fresh.records;
            } catch (Exception e) {
                if (s != null) {
                    log.warn("ACTOR_ROLE refresh failed ({}); serving stale snapshot", e.getMessage());
                    directoryServedStale = true;
                    return s.records;
                }
                log.warn("ACTOR_ROLE fetch failed and no snapshot cached ({})", e.getMessage());
                directoryServedStale = false;   // nothing is served: the posture alone decides
                return null;
            }
        }
        // A fresh directory read reads the governed posture WITH it (the posture's own TTL caches it;
        // outside the directory lock, so no directory reader waits on the second round-trip). Whenever a
        // directory snapshot was ever read, a later outage is decided by the governed record, never by
        // the deployment property, which is for a genuine cold start alone (KNOWN-DEFECTS refute minor 5).
        postureRecords();
        return out;
    }

    private record Snapshot(List<Map<String, Object>> records, Instant until) { }
}
