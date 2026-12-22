package com.helix.config.security;

import com.helix.auth.ApiClientScopes;
import com.helix.auth.SessionToken;
import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.auth.PasswordHasher;
import com.helix.common.db.KeyedLock;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.security.LoginPolicy;
import com.helix.common.security.StepUpGuard;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.config.entity.ApiClientCredential;
import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.ApiClientCredentialRepository;
import com.helix.config.service.MasterDataService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;

import java.security.SecureRandom;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * Registered API clients and the OAuth2 client-credentials grant (Theme L / R, 2026-12-22).
 *
 * <ul>
 *   <li><b>Registration</b> is the {@code API_CLIENT} master (record key = the client id): name, owner, scopes
 *       ({@link ApiClientScopes} grammar), rate tier, expiry and purpose — maker-checker by two access
 *       administrators (a governance-control type). The payload never holds a secret.</li>
 *   <li><b>The secret</b> is issued by the client's named OWNER, a person, once the registration is ACTIVE:
 *       {@code POST /api/api-clients/{id}/secret} answers it ONCE; only its PBKDF2 hash is stored, and it is
 *       never logged or audited. A re-issue replaces it, and every token minted under the old one is refused.</li>
 *   <li><b>The token</b> ({@code POST /auth/token} at the gateway, which calls {@link #token} here as its own
 *       SERVICE principal) is the platform's ONE codec ({@link SessionToken}) with {@code knd=SERVICE}, the
 *       client's scopes and tier, subject {@value PrincipalKind#API_CLIENT_PREFIX}{@code <clientId>}, and a life
 *       capped by {@code LOGIN_POLICY.clientTokenSeconds} and the client's expiry.</li>
 *   <li><b>Revocation</b> by an access administrator / CRO or the owner takes effect at once and for good: the
 *       gateway refuses the client's tokens from its next refresh of {@link #barred}.</li>
 * </ul>
 */
@Service
public class ApiClientService {

    public static final String TYPE = "API_CLIENT";
    public static final Set<String> TIERS = Set.of("RESTRICTED", "STANDARD", "ELEVATED");
    static final Pattern CLIENT_ID = Pattern.compile("[a-z0-9][a-z0-9-]{2,47}");
    private static final Set<String> FIELDS = Set.of("name", "owner", "scopes", "rateTier", "expiresAt", "purpose");
    private static final long MAX_LIFE_DAYS = 366;
    private static final SecureRandom RANDOM = new SecureRandom();

    private final MasterDataService masters;
    private final ApiClientCredentialRepository credentials;
    private final LoginSecurityService login;
    private final AccessAdminAuthority authority;
    private final KeyedLock keyedLock;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final String secret;
    private final String issuer;
    private final String audience;
    /** A PBKDF2 hash of nothing anyone holds, computed once: what a secret is checked against when no secret exists. */
    private volatile String dummyHash;

    public ApiClientService(MasterDataService masters, ApiClientCredentialRepository credentials,
                            LoginSecurityService login, AccessAdminAuthority authority, KeyedLock keyedLock,
                            AuditService audit, PlatformTransactionManager txManager,
                            @Value("${helix.auth.secret:helix-dev-secret-change-me}") String secret,
                            @Value("${helix.auth.issuer:" + SessionToken.DEFAULT_ISSUER + "}") String issuer,
                            @Value("${helix.auth.audience:" + SessionToken.DEFAULT_AUDIENCE + "}") String audience) {
        this.masters = masters;
        this.credentials = credentials;
        this.login = login;
        this.authority = authority;
        this.keyedLock = keyedLock;
        this.audit = audit;
        this.tx = new TransactionTemplate(txManager);
        this.secret = secret;
        this.issuer = issuer;
        this.audience = audience;
    }

    // ---- the master's payload gate --------------------------------------------------------------------------

    /** Every problem with an API_CLIENT record, in plain words. {@code atApproval} re-checks the expiry too. */
    public static List<String> problems(String recordKey, Map<String, Object> p) {
        List<String> out = new ArrayList<>();
        if (recordKey == null || !CLIENT_ID.matcher(recordKey).matches()) {
            out.add("the record key is the client id: 3 to 48 lower-case letters, digits and '-', starting with a letter or digit");
        }
        if (p == null) {
            out.add("the payload is empty");
            return out;
        }
        for (String k : p.keySet()) if (!FIELDS.contains(k)) out.add("'" + k + "' is not an API_CLIENT field (a secret is never part of the record)");
        text(p, "name", 120, out);
        text(p, "purpose", 500, out);
        Object owner = p.get("owner");
        if (!(owner instanceof String o) || o.isBlank()) {
            out.add("'owner' is required: the person who receives the client's secret");
        } else if (ActorIdentity.isSystemPrincipal(o) || PrincipalKind.isApiClient(o)) {
            out.add("'owner' must be a named person, not a system or API-client principal");
        }
        if (!(p.get("rateTier") instanceof String t) || !TIERS.contains(t)) {
            out.add("'rateTier' must be one of " + HumanText.sorted(TIERS));
        }
        Object sc = p.get("scopes");
        if (!(sc instanceof List<?> list) || list.isEmpty()) {
            out.add("'scopes' must list at least one scope, '<METHODS> <PATH>' (e.g. 'GET /portfolio/api/exports/**')");
        } else if (list.size() > 50) {
            out.add("'scopes' may list at most 50 scopes");
        } else {
            for (Object o : list) {
                String s = o == null ? "" : String.valueOf(o);
                try {
                    ApiClientScopes.Scope parsed = ApiClientScopes.parse(s);
                    String internal = ApiClientScopes.internalOverlap(parsed);
                    if (internal != null) {
                        out.add("scope '" + s + "' could reach '" + internal + "', which no API client may reach");
                    }
                } catch (IllegalArgumentException e) {
                    out.add("scope '" + s + "': " + e.getMessage());
                }
            }
        }
        Object ex = p.get("expiresAt");
        if (!(ex instanceof String e)) {
            out.add("'expiresAt' is required: an ISO-8601 instant (e.g. 2027-06-30T23:59:59Z), at most " + MAX_LIFE_DAYS + " days ahead");
        } else {
            try {
                Instant at = Instant.parse(e);
                Instant now = Instant.now();
                if (!at.isAfter(now)) out.add("'expiresAt' is in the past");
                if (at.isAfter(now.plusSeconds(MAX_LIFE_DAYS * 86_400))) out.add("'expiresAt' is more than " + MAX_LIFE_DAYS + " days ahead");
            } catch (DateTimeParseException x) {
                out.add("'expiresAt' is not an ISO-8601 instant (e.g. 2027-06-30T23:59:59Z)");
            }
        }
        return out;
    }

    private static void text(Map<String, Object> p, String k, int max, List<String> out) {
        Object v = p.get(k);
        if (!(v instanceof String s) || s.isBlank()) out.add("'" + k + "' is required");
        else if (s.length() > max) out.add("'" + k + "' is longer than " + max + " characters");
        else if (s.contains("<") || s.contains(">")) out.add("'" + k + "' may not contain markup");
    }

    // ---- secret issue ---------------------------------------------------------------------------------------

    /** The ACTIVE registration, or null (the master engine answers 404 by throwing; here absence is a state). */
    private MasterRecord activeOrNull(String clientId) {
        if (clientId == null || !CLIENT_ID.matcher(clientId).matches()) return null;
        return masters.findActive(TYPE, clientId).orElse(null);
    }

    /** The ACTIVE registration, or 404 / 409. */
    private MasterRecord registration(String clientId) {
        MasterRecord r = activeOrNull(clientId);
        if (r == null) {
            throw ApiException.notFound("No ACTIVE API client '" + clientId + "': register it in the API_CLIENT master "
                    + "(two access administrators) first");
        }
        return r;
    }

    /**
     * Issues (or re-issues) the client's secret to its named owner. Answered ONCE; only the hash is kept. 403 for
     * anyone but the owner, a non-person, or a revoked client (409).
     */
    @Transactional
    public Map<String, Object> issueSecret(String clientId, String actor, ClientOrigin origin) {
        String a = authority.requirePerson(actor, "issue an API client's secret");
        keyedLock.lock("api-client", clientId);
        MasterRecord reg = registration(clientId);
        String owner = String.valueOf(reg.getPayload().get("owner"));
        if (!ActorIdentity.same(owner, a)) {
            throw ApiException.forbiddenAutonomy("Only the client's named owner ('" + owner + "') receives its secret; '"
                    + a + "' is not the owner");
        }
        Instant expires = expiry(reg);
        if (expires == null || !expires.isAfter(Instant.now())) {
            throw ApiException.conflict("API_CLIENT_EXPIRED: '" + clientId + "' expired at " + expires
                    + "; register a new expiry through the API_CLIENT master");
        }
        ApiClientCredential c = credentials.findByClientId(clientId).orElseGet(() -> {
            ApiClientCredential n = new ApiClientCredential();
            n.setClientId(clientId);
            return n;
        });
        if (c.getRevokedAt() != null) {
            throw ApiException.conflict("API_CLIENT_REVOKED: '" + clientId + "' was revoked on " + c.getRevokedAt()
                    + " by " + c.getRevokedBy() + " and is revoked for good; register a new client id");
        }
        byte[] raw = new byte[32];
        RANDOM.nextBytes(raw);
        String clientSecret = "hcs_" + Base64.getUrlEncoder().withoutPadding().encodeToString(raw);
        boolean rotation = c.getSecretHash() != null;
        Instant now = Instant.now();
        c.setSecretHash(PasswordHasher.hash(clientSecret));
        c.setSecretIssuedAt(now);
        c.setSecretIssuedBy(a);
        credentials.save(c);
        login.record("CLIENT_SECRET_ISSUED", null, a, clientId, rotation ? "ROTATED" : "FIRST_ISSUE", origin);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("clientId", clientId);
        detail.put("rotation", rotation);
        detail.put("registrationVersion", reg.getVersion());
        audit.human(a, "API_CLIENT_SECRET_ISSUED", "ApiClient", clientId,
                a + (rotation ? " rotated" : " issued") + " the secret of API client " + clientId
                        + (rotation ? "; tokens minted under the previous secret are refused" : ""), detail);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("clientId", clientId);
        out.put("clientSecret", clientSecret);
        out.put("issuedAt", now.toString());
        out.put("rotation", rotation);
        out.put("shownOnce", true);
        out.put("note", "This secret is shown once and is not stored: keep it in the client's own secret store. "
                + "Issuing it again replaces it.");
        return out;
    }

    // ---- revocation -----------------------------------------------------------------------------------------

    @Transactional
    public Map<String, Object> revoke(String clientId, String actor, String reason, ClientOrigin origin) {
        String a = authority.requirePerson(actor, "revoke an API client");
        if (reason == null || reason.isBlank()) throw ApiException.badRequest("A reason is required to revoke an API client");
        keyedLock.lock("api-client", clientId);
        MasterRecord reg = activeOrNull(clientId);
        String owner = reg == null || reg.getPayload() == null ? null : String.valueOf(reg.getPayload().get("owner"));
        if (!authority.holds(a, ProtectedAction.API_CLIENT_REVOKE) && !ActorIdentity.same(owner, a)) {
            throw ApiException.forbiddenAutonomy("'" + a + "' may not revoke API client '" + clientId + "': it needs "
                    + HumanText.sorted(ProtectedAction.API_CLIENT_REVOKE.allowedRoles()) + " or the client's owner");
        }
        // Theme R step-up: a LOGIN_POLICY listing api-client-revoke is enforced on BOTH paths, the role holder's and
        // the owner's (authority.holds resolves the role only, so it never asks for a step-up itself). 403
        // STEP_UP_REQUIRED unless a recent re-authentication is shown; nothing is written (review e-security #1).
        StepUpGuard.enforce(authority.stepUpPolicy(), ProtectedAction.API_CLIENT_REVOKE);
        ApiClientCredential c = credentials.findByClientId(clientId).orElse(null);
        if (c == null && reg == null) throw ApiException.notFound("No API client '" + clientId + "'");
        if (c == null) {
            c = new ApiClientCredential();
            c.setClientId(clientId);
        }
        if (c.getRevokedAt() != null) {
            throw ApiException.conflict("API_CLIENT_REVOKED: '" + clientId + "' was already revoked on " + c.getRevokedAt());
        }
        c.setRevokedAt(Instant.now());
        c.setRevokedBy(a);
        c.setRevokeReason(ClientOrigin.clean(reason, 500));
        credentials.save(c);
        login.record("CLIENT_REVOKED", null, a, clientId, "REVOKED", origin);
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("clientId", clientId);
        detail.put("reason", c.getRevokeReason());
        audit.human(a, "API_CLIENT_REVOKED", "ApiClient", clientId,
                a + " revoked API client " + clientId + ": " + c.getRevokeReason(), detail);
        return view(clientId, reg, c);
    }

    // ---- the client-credentials grant -----------------------------------------------------------------------

    /** The grant's answer: a token, or an OAuth2 error code with a plain description. */
    public record Grant(String accessToken, long expiresIn, List<String> scopes, String error, String description) {
        public boolean ok() {
            return accessToken != null;
        }
    }

    /**
     * Verifies the client id and secret and mints a token. Every refusal is {@code invalid_client} (the reason is
     * recorded, never answered) except a scope the client was not granted ({@code invalid_scope}).
     */
    public Grant token(String clientId, String clientSecret, List<String> requested, ClientOrigin origin) {
        String id = clientId == null ? "" : clientId.strip();
        Grant g = tx.execute(st -> {
            if (!CLIENT_ID.matcher(id).matches()) {
                login.record("CLIENT_TOKEN_REFUSED", null, null, ClientOrigin.clean(id, 64), "UNKNOWN_CLIENT", origin);
                return refuse();
            }
            keyedLock.lock("api-client", id);
            MasterRecord reg = activeOrNull(id);
            ApiClientCredential c = credentials.findByClientId(id).orElse(null);
            // Exactly ONE PBKDF2 verify on every path: with no credential (or no secret) the secret is checked against
            // a dummy hash computed once, so the time taken never tells a caller whether the client id exists or has a
            // secret (review e-security #3; LoginSecurityService does the same for an unknown username).
            boolean secretOk = PasswordHasher.verify(clientSecret == null ? "" : clientSecret,
                    c == null || c.getSecretHash() == null ? dummyHash() : c.getSecretHash());
            String why = null;
            if (reg == null && c != null && c.getSecretHash() != null && c.getRevokedAt() == null) {
                // retired (or never re-approved): the secret dies with the registration, so a later re-registration
                // under the same id never revives it — the owner must be issued a new one
                c.setSecretHash(null);
                credentials.save(c);
            }
            if (reg == null) why = "UNKNOWN_CLIENT";
            else if (c == null || c.getSecretHash() == null) why = "NO_SECRET_ISSUED";
            else if (c.getRevokedAt() != null) why = "REVOKED";
            else if (!secretOk) why = "BAD_SECRET";
            // Only the named owner holds the secret: once an approved registration version names another owner, the
            // secret the previous owner received mints nothing more (and barred() refuses every token minted under
            // it). The new owner issues a fresh one (review e-security #2; conservative owner default).
            else if (ownerChanged(reg, c)) why = "OWNER_CHANGED";
            Instant expires = reg == null ? null : expiry(reg);
            Instant now = Instant.now();
            if (why == null && (expires == null || !expires.isAfter(now))) why = "EXPIRED";
            if (why == null && !problems(id, reg.getPayload()).stream().allMatch(s -> s.startsWith("'expiresAt'"))) {
                why = "REGISTRATION_UNUSABLE";
            }
            if (why != null) {
                login.record("CLIENT_TOKEN_REFUSED", null, null, id, why, origin);
                return refuse();
            }
            List<String> granted = scopes(reg);
            List<String> scopes = granted;
            if (requested != null && !requested.isEmpty()) {
                for (String r : requested) {
                    if (!granted.contains(r)) {
                        login.record("CLIENT_TOKEN_REFUSED", null, null, id, "SCOPE_NOT_GRANTED", origin);
                        return new Grant(null, 0, List.of(), "invalid_scope", "scope '" + r
                                + "' is not one this client was granted");
                    }
                }
                scopes = List.copyOf(requested);
            }
            LoginPolicy pol = login.policy();
            long ttl = Math.min(pol.clientTokenSeconds(), Math.max(1, (expires.toEpochMilli() - now.toEpochMilli()) / 1000));
            String tier = String.valueOf(reg.getPayload().get("rateTier"));
            String token = SessionToken.mint(secret, PrincipalKind.API_CLIENT_PREFIX + id, ttl, issuer, audience,
                    SessionToken.Extra.client(scopes, tier));
            c.setLastTokenAt(now);
            credentials.save(c);
            login.record("CLIENT_TOKEN_ISSUED", null, PrincipalKind.API_CLIENT_PREFIX + id, id, "OK", origin);
            return new Grant(token, ttl, scopes, null, null);
        });
        return g == null ? refuse() : g;
    }

    private static Grant refuse() {
        return new Grant(null, 0, List.of(), "invalid_client",
                "Client authentication failed: unknown client, wrong secret, or a client that is revoked or expired");
    }

    // ---- the gateway's list and the registry view -----------------------------------------------------------

    /**
     * Every client whose tokens the gateway must refuse when minted BEFORE {@code notBeforeMillis}: a revoked, expired
     * or retired client ({@code Long.MAX_VALUE}, every token), a client whose secret was issued to someone who is no
     * longer its named owner ({@code Long.MAX_VALUE} until the new owner issues a fresh secret), and a rotated secret
     * (the issue time of the current one).
     */
    @Transactional(readOnly = true)
    public List<Map<String, Object>> barred() {
        List<Map<String, Object>> out = new ArrayList<>();
        Instant now = Instant.now();
        for (ApiClientCredential c : credentials.findAll()) {
            MasterRecord reg = activeOrNull(c.getClientId());
            Instant exp = reg == null ? null : expiry(reg);
            long notBefore;
            if (c.getRevokedAt() != null || reg == null || exp == null || !exp.isAfter(now)) notBefore = Long.MAX_VALUE;
            else if (ownerChanged(reg, c)) notBefore = Long.MAX_VALUE;   // the previous owner's secret and its tokens
            else if (c.getSecretIssuedAt() != null) {
                // a token minted before the current secret, OR before the registration version now in force was
                // approved (narrowed scopes / tier, a moved expiry), carries terms that no longer hold: refuse it
                long approved = reg.getCheckerAt() != null ? reg.getCheckerAt().toEpochMilli()
                        : reg.getUpdatedAt() != null ? reg.getUpdatedAt().toEpochMilli() : 0L;
                notBefore = Math.max(c.getSecretIssuedAt().toEpochMilli(), approved);
            }
            else notBefore = Long.MAX_VALUE;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("subject", PrincipalKind.API_CLIENT_PREFIX + c.getClientId());
            m.put("notBeforeMillis", notBefore);
            out.add(m);
        }
        return out;
    }

    @Transactional(readOnly = true)
    public Map<String, Object> list(String actor) {
        authority.require(actor, ProtectedAction.ACCESS_REPORT_READ, "read the API client registry");
        List<Map<String, Object>> rows = new ArrayList<>();
        for (MasterRecord r : masters.listActive(TYPE)) {
            rows.add(view(r.getRecordKey(), r, credentials.findByClientId(r.getRecordKey()).orElse(null)));
        }
        for (ApiClientCredential c : credentials.findAll()) {
            if (rows.stream().noneMatch(m -> c.getClientId().equals(m.get("clientId")))) rows.add(view(c.getClientId(), null, c));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("asOf", Instant.now().toString());
        out.put("clientTokenSeconds", login.policy().clientTokenSeconds());
        out.put("clients", rows);
        return out;
    }

    private Map<String, Object> view(String clientId, MasterRecord reg, ApiClientCredential c) {
        Map<String, Object> m = new LinkedHashMap<>();
        Map<String, Object> p = reg == null || reg.getPayload() == null ? Map.of() : reg.getPayload();
        Instant exp = reg == null ? null : expiry(reg);
        String state;
        if (c != null && c.getRevokedAt() != null) state = "REVOKED";
        else if (reg == null) state = "NOT_REGISTERED";
        else if (exp == null || !exp.isAfter(Instant.now())) state = "EXPIRED";
        else if (c == null || c.getSecretHash() == null || ownerChanged(reg, c)) state = "AWAITING_SECRET";
        else state = "ACTIVE";
        m.put("clientId", clientId);
        m.put("principal", PrincipalKind.API_CLIENT_PREFIX + clientId);
        m.put("state", state);
        m.put("name", p.get("name"));
        m.put("owner", p.get("owner"));
        m.put("purpose", p.get("purpose"));
        m.put("rateTier", p.get("rateTier"));
        m.put("scopes", p.get("scopes"));
        m.put("expiresAt", p.get("expiresAt"));
        m.put("registrationVersion", reg == null ? null : reg.getVersion());
        m.put("secretIssuedAt", c == null || c.getSecretIssuedAt() == null ? null : c.getSecretIssuedAt().toString());
        m.put("secretIssuedBy", c == null ? null : c.getSecretIssuedBy());
        m.put("lastTokenAt", c == null || c.getLastTokenAt() == null ? null : c.getLastTokenAt().toString());
        m.put("revokedAt", c == null || c.getRevokedAt() == null ? null : c.getRevokedAt().toString());
        m.put("revokedBy", c == null ? null : c.getRevokedBy());
        m.put("revokeReason", c == null ? null : c.getRevokeReason());
        return m;
    }

    /** The registration's named owner, or null. */
    private static String ownerOf(MasterRecord reg) {
        Object o = reg == null || reg.getPayload() == null ? null : reg.getPayload().get("owner");
        return o == null ? null : String.valueOf(o);
    }

    /**
     * True when the client's current secret is held by someone who is not, or has not been at every point since it was
     * issued, the client's named owner: the ACTIVE registration names another owner, or any registration version
     * approved after the secret's issue did (so an owner change and back never revives the first owner's secret).
     * False with no secret. Only the named owner holds the secret (Theme R custody rule; review e-security #2).
     */
    private boolean ownerChanged(MasterRecord reg, ApiClientCredential c) {
        if (reg == null || c == null || c.getSecretHash() == null) return false;
        String issuer = c.getSecretIssuedBy();
        if (!ActorIdentity.same(ownerOf(reg), issuer)) return true;
        Instant issued = c.getSecretIssuedAt();
        if (issued == null) return true;   // a secret with no recorded issue cannot be shown to be the owner's
        for (MasterRecord v : masters.history(TYPE, reg.getRecordKey())) {
            boolean approved = "ACTIVE".equals(v.getStatus()) || "INACTIVE".equals(v.getStatus());
            if (!approved || v.getCheckerAt() == null || !v.getCheckerAt().isAfter(issued)) continue;
            if (!java.util.Objects.equals(v.getJurisdiction(), reg.getJurisdiction())) continue;
            if (!ActorIdentity.same(ownerOf(v), issuer)) return true;
        }
        return false;
    }

    private String dummyHash() {
        String h = dummyHash;
        if (h == null) {
            byte[] raw = new byte[32];
            RANDOM.nextBytes(raw);
            h = PasswordHasher.hash("hcs_" + Base64.getUrlEncoder().withoutPadding().encodeToString(raw));
            dummyHash = h;
        }
        return h;
    }

    private static Instant expiry(MasterRecord reg) {
        Object v = reg.getPayload() == null ? null : reg.getPayload().get("expiresAt");
        if (!(v instanceof String s)) return null;
        try {
            return Instant.parse(s);
        } catch (DateTimeParseException e) {
            return null;
        }
    }

    @SuppressWarnings("unchecked")
    private static List<String> scopes(MasterRecord reg) {
        Object v = reg.getPayload().get("scopes");
        List<String> out = new ArrayList<>();
        if (v instanceof List<?> l) for (Object o : l) if (o != null) out.add(String.valueOf(o).strip());
        return out;
    }
}
