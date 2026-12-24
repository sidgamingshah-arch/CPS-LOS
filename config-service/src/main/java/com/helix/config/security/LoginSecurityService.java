package com.helix.config.security;

import com.helix.common.audit.AuditService;
import com.helix.common.auth.PasswordHasher;
import com.helix.common.db.KeyedLock;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.security.LoginPolicy;
import com.helix.common.web.ApiException;
import com.helix.config.entity.AppUser;
import com.helix.config.entity.LoginEvent;
import com.helix.config.entity.LoginLockout;
import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.AppUserRepository;
import com.helix.config.repo.LoginEventRepository;
import com.helix.config.repo.LoginLockoutRepository;
import com.helix.config.service.MasterDataService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.domain.PageRequest;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Duration;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Built-in sign-in hardening (Theme R): the governed {@link LoginPolicy}, the failure count and lock per username,
 * and the persisted sign-in events.
 *
 * <p>A credential check runs in its OWN transaction ({@link #attempt}) that COMMITS whatever the outcome, so a
 * failed attempt is counted and recorded although the caller is answered 401. The check-then-act on the failure
 * count is serialised per username ({@code KeyedLock("login", username)}, the first statement of that
 * transaction): two concurrent wrong passwords cannot both read four failures and both stop short of the lock.</p>
 *
 * <p>The refusal says the same thing whatever the cause (unknown name, wrong password, inactive, locked), so a
 * caller cannot learn which names exist or which are locked; the event row records the real reason for the access
 * administrators. A locked account is refused even with the right password. An unknown username is checked
 * against a dummy hash, so it costs the same.</p>
 */
@Service
public class LoginSecurityService {

    public static final String REFUSAL = "Sign-in refused: the username or password is not right, or the account is "
            + "locked after repeated failed attempts. An access administrator can unlock a locked account.";
    static final String SYSTEM_ACTOR = "system.config-service";
    /** Boot switch for the loopback exemption of the per-address throttle ({@link #throttleExempt}). */
    public static final String EXEMPT_LOOPBACK_PROPERTY = "helix.auth.address-throttle.exempt-loopback";
    private static final Logger log = LoggerFactory.getLogger(LoginSecurityService.class);

    private final AppUserRepository users;
    private final LoginEventRepository events;
    private final LoginLockoutRepository lockouts;
    private final MasterDataService masters;
    private final KeyedLock keyedLock;
    private final AuditService audit;
    private final AccessAdminAuthority authority;
    private final TransactionTemplate tx;
    private final boolean exemptLoopback;
    private final AtomicBoolean exemptionWarned = new AtomicBoolean();
    private volatile String dummyHash;

    public LoginSecurityService(AppUserRepository users, LoginEventRepository events, LoginLockoutRepository lockouts,
                                MasterDataService masters, KeyedLock keyedLock, AuditService audit,
                                AccessAdminAuthority authority, PlatformTransactionManager txManager,
                                @Value("${" + EXEMPT_LOOPBACK_PROPERTY + ":true}") boolean exemptLoopback) {
        this.users = users;
        this.events = events;
        this.lockouts = lockouts;
        this.masters = masters;
        this.keyedLock = keyedLock;
        this.audit = audit;
        this.authority = authority;
        this.tx = new TransactionTemplate(txManager);
        this.exemptLoopback = exemptLoopback;
        if (exemptLoopback) {
            log.info("Sign-in address throttle: a loopback source the gateway reports is exempt ({}=true). A deployment "
                    + "with a proxy, TLS terminator or service-mesh sidecar on the gateway's own host must set it false, "
                    + "or every caller behind that hop is exempt.", EXEMPT_LOOPBACK_PROPERTY);
        } else {
            log.info("Sign-in address throttle: every source address is throttled, loopback included ({}=false).",
                    EXEMPT_LOOPBACK_PROPERTY);
        }
    }

    /** The policy in force: the ACTIVE LOGIN_POLICY/DEFAULT record, else the built-in values. */
    public LoginPolicy policy() {
        // no ACTIVE record (retired / never seeded): the shipped, conservative policy
        MasterRecord r = masters.findActive(LoginPolicy.TYPE, LoginPolicy.KEY).orElse(null);
        if (r == null || r.getPayload() == null) return LoginPolicy.builtIn();
        if (!LoginPolicy.problems(LoginPolicy.KEY, r.getPayload()).isEmpty()) return LoginPolicy.builtIn();
        return LoginPolicy.from(LoginPolicy.KEY, r.getPayload(), "MASTER " + LoginPolicy.TYPE + "/" + LoginPolicy.KEY
                + " v" + r.getVersion());
    }

    /** The outcome of one credential check. {@code user} is set only when it succeeded. */
    public record Attempt(AppUser user, String reason) {
        public boolean ok() {
            return user != null;
        }
    }

    /**
     * A loopback source is this host itself (the stack's own harness, a probe, a developer's browser beside the
     * gateway); it is not address-throttled — the per-account lockout still applies to it. Only a source the GATEWAY
     * reports counts ({@link ClientOrigin#gatewayReported()}): it reads the address from the socket it accepted and
     * drops any caller's copy, so a loopback report means the connection really started on the gateway's own host.
     * A socket peer or an {@code X-Forwarded-For} value config-service read itself may be only a hop (the gateway's,
     * or another proxy's), which would exempt every caller behind it (review e-security #0, 2026-12-22).
     *
     * <p>That holds only while nothing else forwards to the gateway from its own host. A TLS terminator or proxy on
     * the gateway host, or a service-mesh sidecar (Istio's inbound passthrough presents 127.0.0.6), makes every
     * caller a loopback peer, so the exemption is a boot switch ({@value #EXEMPT_LOOPBACK_PROPERTY}, default true for
     * a stack whose own harness signs in from loopback): such a deployment sets it false. The posture is logged at
     * boot, stated on the policy read ({@link #policyView}), and warned once the first time it spares a source that
     * would otherwise have been throttled.</p>
     */
    static boolean throttleExempt(ClientOrigin origin, boolean exemptLoopback) {
        return exemptLoopback && origin != null && origin.gatewayReported() && origin.sourceAddress() != null
                && isLoopback(origin.sourceAddress());
    }

    /** The policy in force as the policy read states it, plus how the per-address throttle treats loopback. */
    public Map<String, Object> policyView() {
        Map<String, Object> m = new LinkedHashMap<>(policy().view());
        Map<String, Object> t = new LinkedHashMap<>();
        t.put("loopbackExempt", exemptLoopback);
        t.put("setting", EXEMPT_LOOPBACK_PROPERTY);
        t.put("note", exemptLoopback
                ? "A loopback source the gateway reports is not address-throttled; a deployment with a proxy or "
                        + "service-mesh sidecar on the gateway's own host sets " + EXEMPT_LOOPBACK_PROPERTY + " to false."
                : "Every source address is throttled, loopback included.");
        m.put("addressThrottle", t);
        return m;
    }

    static boolean isLoopback(String address) {
        String a = address.strip().toLowerCase(Locale.ROOT);
        if (a.startsWith("[") && a.endsWith("]")) a = a.substring(1, a.length() - 1);
        return a.startsWith("127.") || a.equals("::1") || a.equals("0:0:0:0:0:0:0:1") || a.equals("localhost")
                || a.startsWith("::ffff:127.");
    }

    /** Normalised username: trimmed, control characters removed, at most 80 characters. */
    public static String cleanUsername(String username) {
        String u = ClientOrigin.clean(username, 80);
        return u == null ? "" : u;
    }

    /**
     * Checks a username and password, counting a failure and locking at the policy's threshold. Commits in every
     * case; never throws for a refused credential (the caller decides the answer). {@code event} names the success
     * and failure event types ({@code LOGIN} or {@code STEP_UP}).
     */
    public Attempt attempt(String rawUsername, String password, ClientOrigin origin, String event) {
        String username = cleanUsername(rawUsername);
        LoginPolicy pol = policy();
        Attempt a = tx.execute(st -> {
            keyedLock.lock("login", username.toLowerCase(Locale.ROOT));
            Instant now = Instant.now();
            String src = origin == null ? null : origin.sourceAddress();
            Instant windowFrom = now.minus(Duration.ofMinutes(pol.windowMinutes()));
            if (src != null && throttleExempt(origin, exemptLoopback)) {
                // Exempt. Until the first warning, count anyway: the moment the exemption spares a source that WOULD
                // have been throttled is the moment a same-host proxy or sidecar would show itself.
                if (!exemptionWarned.get()) {
                    long failures = events.failuresFromAddressSince(src, windowFrom);
                    if (failures >= pol.maxFailuresPerAddress() && exemptionWarned.compareAndSet(false, true)) {
                        log.warn("Sign-in address throttle: loopback source {} has {} failed sign-ins within {} minutes "
                                        + "(throttle {}) and is not throttled because {}=true. If a proxy, TLS terminator "
                                        + "or service-mesh sidecar on the gateway's host forwards callers to it, every "
                                        + "caller is exempt: set {}=false. (Logged once.)", src, failures,
                                pol.windowMinutes(), pol.maxFailuresPerAddress(), EXEMPT_LOOPBACK_PROPERTY,
                                EXEMPT_LOOPBACK_PROPERTY);
                    }
                }
            } else if (src != null && events.failuresFromAddressSince(src, windowFrom) >= pol.maxFailuresPerAddress()) {
                // too many failures from this address across accounts: refused without checking the password or
                // counting against the account, so one source cannot lock everyone out (the throttle ages out with
                // the window; throttled attempts do not extend it)
                record(event + "_FAILED", username, null, null, "ADDRESS_THROTTLED", origin);
                return new Attempt(null, "ADDRESS_THROTTLED");
            }
            AppUser u = username.isEmpty() ? null : users.findByUsername(username).orElse(null);
            // The same work whether or not the name exists.
            boolean passwordOk = PasswordHasher.verify(password == null ? "" : password,
                    u == null ? dummyHash() : u.getPasswordHash());
            if (u == null) {
                record(event + "_FAILED", username, null, null, "UNKNOWN_USER", origin);
                return new Attempt(null, "UNKNOWN_USER");
            }
            LoginLockout lk = lockouts.findByUsername(u.getUsername()).orElse(null);
            if (lk != null && lk.getLockedAt() != null && !lk.lockedAt(now)
                    && (lk.getUnlockedAt() == null || lk.getUnlockedAt().isBefore(lk.getLockedAt()))) {
                // The lock's own time has run out (autoUnlockMinutes > 0): lifted by the system, recorded.
                lk.setUnlockedAt(now);
                lk.setUnlockedBy(SYSTEM_ACTOR);
                lk.setUnlockReason("The lock's automatic release time passed");
                lk.setFailureCount(0);
                lk.setWindowStartedAt(null);
                lk.setUpdatedAt(now);
                lockouts.save(lk);
                record("ACCOUNT_UNLOCKED", u.getUsername(), u.getActorKey(), null, "AUTO_UNLOCK", origin);
            }
            if (lk != null && lk.lockedAt(now)) {
                record(event + "_FAILED", u.getUsername(), u.getActorKey(), null, "LOCKED", origin);
                return new Attempt(null, "LOCKED");
            }
            if (!u.isActive()) {
                record(event + "_FAILED", u.getUsername(), u.getActorKey(), null, "INACTIVE", origin);
                return new Attempt(null, "INACTIVE");
            }
            // U4 lane d: an initial credential that was never changed stops working at its expiry (the same words).
            if (u.getCredentialExpiresAt() != null && !u.getCredentialExpiresAt().isAfter(now)) {
                record(event + "_FAILED", u.getUsername(), u.getActorKey(), null, "INITIAL_CREDENTIAL_EXPIRED", origin);
                return new Attempt(null, "INITIAL_CREDENTIAL_EXPIRED");
            }
            if (!passwordOk) {
                if (lk == null) {
                    lk = new LoginLockout();
                    lk.setUsername(u.getUsername());
                }
                Instant windowStart = lk.getWindowStartedAt();
                if (windowStart == null || windowStart.plus(Duration.ofMinutes(pol.windowMinutes())).isBefore(now)) {
                    lk.setWindowStartedAt(now);
                    lk.setFailureCount(1);
                } else {
                    lk.setFailureCount(lk.getFailureCount() + 1);
                }
                lk.setUpdatedAt(now);
                record(event + "_FAILED", u.getUsername(), u.getActorKey(), null, "BAD_PASSWORD", origin);
                if (lk.getFailureCount() >= pol.maxFailures()) {
                    lk.setLockedAt(now);
                    lk.setLockedUntil(pol.autoUnlockMinutes() > 0 ? now.plus(Duration.ofMinutes(pol.autoUnlockMinutes())) : null);
                    lk.setUnlockedAt(null);
                    lk.setUnlockedBy(null);
                    lk.setUnlockReason(null);
                    record("ACCOUNT_LOCKED", u.getUsername(), u.getActorKey(), null, "TOO_MANY_FAILURES", origin);
                    Map<String, Object> detail = new LinkedHashMap<>();
                    detail.put("username", u.getUsername());
                    detail.put("failures", lk.getFailureCount());
                    detail.put("windowMinutes", pol.windowMinutes());
                    detail.put("lockedUntil", lk.getLockedUntil() == null ? "until an access administrator unlocks it"
                            : lk.getLockedUntil().toString());
                    detail.put("policy", pol.source());
                    audit.system(SYSTEM_ACTOR, "ACCOUNT_LOCKED", "Login", u.getUsername(),
                            u.getUsername() + " was locked after " + lk.getFailureCount() + " failed sign-ins within "
                                    + pol.windowMinutes() + " minutes", detail);
                }
                lockouts.save(lk);
                return new Attempt(null, "BAD_PASSWORD");
            }
            if (lk != null && (lk.getFailureCount() != 0 || lk.getWindowStartedAt() != null)) {
                lk.setFailureCount(0);
                lk.setWindowStartedAt(null);
                lk.setUpdatedAt(now);
                lockouts.save(lk);
            }
            record(event + "_SUCCEEDED", u.getUsername(), u.getActorKey(), null, "OK", origin);
            return new Attempt(u, "OK");
        });
        return a == null ? new Attempt(null, "UNKNOWN") : a;
    }

    /**
     * U4 lane d: replaces a login's password hash after the person proved the current one, clearing the change-required
     * flag and the initial credential's expiry; records {@code PASSWORD_CHANGED} and audits it HUMAN (no password, no
     * hash). {@code KeyedLock("login", username)} first, as {@link #attempt}. Returns the row as saved.
     */
    public AppUser replacePassword(String rawUsername, String newHash, ClientOrigin origin) {
        String username = cleanUsername(rawUsername);
        return tx.execute(st -> {
            keyedLock.lock("login", username.toLowerCase(Locale.ROOT));
            AppUser u = users.findByUsername(username).orElseThrow(() -> ApiException.unauthorized(REFUSAL));
            if (!u.isActive()) throw ApiException.unauthorized(REFUSAL);
            boolean wasInitial = u.isPasswordChangeRequired();
            u.setPasswordHash(newHash);
            u.setPasswordChangeRequired(false);
            u.setCredentialExpiresAt(null);
            AppUser saved = users.save(u);
            record("PASSWORD_CHANGED", u.getUsername(), u.getActorKey(), null, wasInitial ? "INITIAL_REPLACED" : "OK", origin);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("username", u.getUsername());
            detail.put("initialCredentialReplaced", wasInitial);
            audit.human(u.getActorKey(), "PASSWORD_CHANGED", "Login", u.getUsername(),
                    u.getActorKey() + " set a new password for their sign-in " + u.getUsername(), detail);
            return saved;
        });
    }

    /** The session life granted: the request (when shorter), capped by the configured default and the policy. */
    public long sessionSeconds(Long requested, long configuredDefault) {
        LoginPolicy pol = policy();
        long cap = Math.min(Math.min(configuredDefault, pol.maxSessionSeconds()), LoginPolicy.HARD_MAX_SESSION_SECONDS);
        if (cap <= 0) cap = LoginPolicy.builtIn().maxSessionSeconds();
        return requested != null && requested > 0 ? Math.min(requested, cap) : cap;
    }

    /** Appends one event row (joins the caller's transaction, or runs in its own). */
    public void record(String type, String username, String actorKey, String clientId, String reason, ClientOrigin origin) {
        ClientOrigin o = origin == null ? ClientOrigin.UNKNOWN : origin;
        LoginEvent e = new LoginEvent();
        e.setEventType(type);
        e.setUsername(username == null || username.isEmpty() ? null : ClientOrigin.clean(username, 80));
        e.setActorKey(ClientOrigin.clean(actorKey, 120));
        e.setClientId(ClientOrigin.clean(clientId, 64));
        e.setReason(reason);
        e.setSourceAddress(o.sourceAddress());
        e.setPeerAddress(o.peerAddress());
        e.setUserAgent(o.userAgent());
        e.setOccurredAt(Instant.now());
        events.save(e);
    }

    /**
     * Lifts a lock: a named person holding {@code login-unlock}, never on their own account, with a reason. 404 for
     * an unknown username, 409 when the account is not locked.
     */
    @Transactional
    public Map<String, Object> unlock(String rawUsername, String actor, String reason, ClientOrigin origin) {
        String a = authority.require(actor, ProtectedAction.LOGIN_UNLOCK, "unlock a locked sign-in");
        if (reason == null || reason.isBlank()) throw ApiException.badRequest("A reason is required to unlock an account");
        String username = cleanUsername(rawUsername);
        keyedLock.lock("login", username.toLowerCase(Locale.ROOT));
        AppUser u = users.findByUsername(username)
                .orElseThrow(() -> ApiException.notFound("No sign-in named '" + username + "'"));
        if (com.helix.common.actor.ActorIdentity.same(u.getActorKey(), a) || u.getUsername().equalsIgnoreCase(a)) {
            throw ApiException.forbiddenAutonomy("'" + a + "' may not unlock their own account: another access administrator must");
        }
        Instant now = Instant.now();
        LoginLockout lk = lockouts.findByUsername(u.getUsername()).orElse(null);
        if (lk == null || !lk.lockedAt(now)) {
            throw ApiException.conflict("ACCOUNT_NOT_LOCKED: '" + u.getUsername() + "' is not locked; nothing to unlock");
        }
        lk.setUnlockedAt(now);
        lk.setUnlockedBy(a);
        lk.setUnlockReason(ClientOrigin.clean(reason, 500));
        lk.setFailureCount(0);
        lk.setWindowStartedAt(null);
        lk.setUpdatedAt(now);
        lockouts.save(lk);
        record("ACCOUNT_UNLOCKED", u.getUsername(), u.getActorKey(), null, "ADMIN_UNLOCK", origin);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("username", u.getUsername());
        detail.put("lockedAt", lk.getLockedAt().toString());
        detail.put("reason", lk.getUnlockReason());
        audit.human(a, "ACCOUNT_UNLOCKED", "Login", u.getUsername(),
                a + " unlocked " + u.getUsername() + "'s sign-in: " + lk.getUnlockReason(), detail);
        return view(lk, now);
    }

    @Transactional(readOnly = true)
    public Map<String, Object> lockoutsView(String actor) {
        authority.require(actor, ProtectedAction.ACCESS_REPORT_READ, "read the sign-in lockouts");
        Instant now = Instant.now();
        List<Map<String, Object>> rows = lockouts.findByLockedAtIsNotNullOrderByUsernameAsc().stream()
                .map(l -> view(l, now)).toList();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("asOf", now.toString());
        out.put("policy", policyView());
        out.put("locked", rows.stream().filter(r -> Boolean.TRUE.equals(r.get("locked"))).count());
        out.put("lockouts", rows);
        return out;
    }

    @Transactional(readOnly = true)
    public List<Map<String, Object>> eventsView(String actor, String username, String actorKey, String clientId,
                                                String type, Integer limit) {
        authority.require(actor, ProtectedAction.ACCESS_REPORT_READ, "read the sign-in events");
        PageRequest page = PageRequest.of(0, Math.max(1, Math.min(limit == null ? 100 : limit, 1000)));
        List<LoginEvent> rows;
        if (username != null && !username.isBlank()) rows = events.findByUsernameOrderByIdDesc(cleanUsername(username), page);
        else if (actorKey != null && !actorKey.isBlank()) rows = events.findByActorKeyOrderByIdDesc(actorKey.strip(), page);
        else if (clientId != null && !clientId.isBlank()) rows = events.findByClientIdOrderByIdDesc(clientId.strip(), page);
        else if (type != null && !type.isBlank()) rows = events.findByEventTypeOrderByIdDesc(type.strip().toUpperCase(Locale.ROOT), page);
        else rows = events.findAllByOrderByIdDesc(page);
        return rows.stream().map(LoginSecurityService::view).toList();
    }

    static Map<String, Object> view(LoginEvent e) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", e.getId());
        m.put("eventType", e.getEventType());
        m.put("username", e.getUsername());
        m.put("actorKey", e.getActorKey());
        m.put("clientId", e.getClientId());
        m.put("reason", e.getReason());
        m.put("sourceAddress", e.getSourceAddress());
        m.put("peerAddress", e.getPeerAddress());
        m.put("userAgent", e.getUserAgent());
        m.put("occurredAt", e.getOccurredAt() == null ? null : e.getOccurredAt().toString());
        return m;
    }

    static Map<String, Object> view(LoginLockout l, Instant now) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("username", l.getUsername());
        m.put("locked", l.lockedAt(now));
        m.put("failureCount", l.getFailureCount());
        m.put("lockedAt", l.getLockedAt() == null ? null : l.getLockedAt().toString());
        m.put("lockedUntil", l.getLockedUntil() == null ? null : l.getLockedUntil().toString());
        m.put("unlockedAt", l.getUnlockedAt() == null ? null : l.getUnlockedAt().toString());
        m.put("unlockedBy", l.getUnlockedBy());
        m.put("unlockReason", l.getUnlockReason());
        return m;
    }

    /** The lock state of one username at {@code now} (null when it never failed). */
    @Transactional(readOnly = true)
    public LoginLockout lockout(String username) {
        return lockouts.findByUsername(username).orElse(null);
    }

    private String dummyHash() {
        String h = dummyHash;
        if (h == null) {
            h = PasswordHasher.hash("not-a-password-" + System.nanoTime());
            dummyHash = h;
        }
        return h;
    }
}
