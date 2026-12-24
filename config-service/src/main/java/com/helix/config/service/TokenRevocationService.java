package com.helix.config.service;

import com.helix.auth.SessionToken;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.web.ApiException;
import com.helix.config.entity.TokenRevocation;
import com.helix.config.repo.TokenRevocationRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * Signed-out sessions (review SEC-07, 2026-12-13). The gateway's {@code POST /auth/logout} records the
 * caller's token here and refreshes its own cache from {@link #active}; config-service's {@code /me} refuses
 * a revoked token too.
 *
 * <p>Both endpoints are SERVICE-only and limited to {@code helix.auth.revocation.writers} (default
 * {@code system.gateway}); the gateway also refuses the path to any client. Recording takes the TOKEN, not
 * a jti: config-service verifies it with the same codec, so a caller can revoke only a session whose token
 * it holds — never someone else's by guessing an id.</p>
 */
@Service
public class TokenRevocationService {

    private final TokenRevocationRepository repo;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final String secret;
    private final String issuer;
    private final String audience;
    private final Set<String> writers;
    private final com.helix.common.db.ClusterLock clusterLock;
    private final org.springframework.transaction.support.TransactionTemplate tx;
    /** U4 lane d: the session registry, purged with the revocations (set by its setter; absent in no configuration). */
    private com.helix.config.repo.AuthSessionRepository sessions;

    @org.springframework.beans.factory.annotation.Autowired
    void setSessions(com.helix.config.repo.AuthSessionRepository sessions) {
        this.sessions = sessions;
    }

    public TokenRevocationService(TokenRevocationRepository repo, AuditService audit, KeyedLock keyedLock,
                                  @Value("${helix.auth.secret:helix-dev-secret-change-me}") String secret,
                                  @Value("${helix.auth.issuer:" + SessionToken.DEFAULT_ISSUER + "}") String issuer,
                                  @Value("${helix.auth.audience:" + SessionToken.DEFAULT_AUDIENCE + "}") String audience,
                                  @Value("${helix.auth.revocation.writers:system.gateway}") String writers,
                                  com.helix.common.db.ClusterLock clusterLock,
                                  org.springframework.transaction.PlatformTransactionManager txManager) {
        this.clusterLock = clusterLock;
        this.tx = new org.springframework.transaction.support.TransactionTemplate(txManager);
        this.repo = repo;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.secret = secret;
        this.issuer = issuer;
        this.audience = audience;
        this.writers = Arrays.stream(writers.split(",")).map(String::strip).filter(s -> !s.isEmpty())
                .map(s -> s.toLowerCase(Locale.ROOT)).collect(Collectors.toUnmodifiableSet());
    }

    /** 400 with no X-Actor; 403 unless the actor is a SERVICE principal on the writers list. */
    public String requireWriter(String actor) {
        if (actor == null || actor.isBlank()) throw ApiException.badRequest("X-Actor is required");
        String a = actor.strip();
        if (PrincipalKind.byName(a) != PrincipalKind.SERVICE || !writers.contains(a.toLowerCase(Locale.ROOT))) {
            throw ApiException.forbiddenAutonomy("The revocation list is read and written only by the gateway ("
                    + String.join(", ", writers.stream().sorted().toList()) + "); '" + a + "' may not");
        }
        return a;
    }

    /** Records the token's jti as revoked. Idempotent: a second logout of the same token returns the first row. */
    @Transactional
    public Map<String, Object> revoke(String token, String actor) {
        SessionToken.Result r = SessionToken.check(secret, token, issuer, audience);
        if (!r.ok()) {
            // An expired token needs no revocation; anything else is not a session of this platform.
            throw ApiException.unauthorized("Token not revocable: " + r.failure());
        }
        SessionToken.Claims c = r.claims();
        keyedLock.lock("auth-revocation", c.tokenId());
        TokenRevocation row = repo.findByJti(c.tokenId()).orElse(null);
        boolean created = row == null;
        if (created) {
            row = new TokenRevocation();
            row.setJti(c.tokenId());
            row.setSubject(c.subject());
            row.setExpiresAt(Instant.ofEpochMilli(c.expiresAtMillis()));
            row.setRevokedAt(Instant.now());
            row.setRecordedBy(actor);
            row = repo.save(row);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("jti", c.tokenId());
            detail.put("expiresAt", row.getExpiresAt().toString());
            detail.put("recordedBy", actor);
            audit.human(c.subject(), "SESSION_SIGNED_OUT", "Session", c.tokenId(),
                    c.subject() + " signed out; the session token is revoked until it expires", detail);
        }
        Map<String, Object> out = view(row);
        out.put("created", created);
        return out;
    }

    /**
     * U4 lane d: records a REGISTERED session's jti as revoked without the token itself — the leaver approval's sweep of
     * the person's live sessions, and the refusal of a sign-in that raced a disabled login ({@code SessionRegistry}).
     * {@code KeyedLock("auth-revocation", jti)}; idempotent on the jti (a second call returns the first row). Joins the
     * caller's transaction, which holds {@code login} first (the lock order). Audited: a person's act by the approver, a
     * system act otherwise.
     */
    @Transactional
    public Map<String, Object> revokeRegistered(String jti, String subject, Instant expiresAt, String actor, String reason) {
        keyedLock.lock("auth-revocation", jti);
        TokenRevocation row = repo.findByJti(jti).orElse(null);
        boolean created = row == null;
        if (created) {
            row = new TokenRevocation();
            row.setJti(jti);
            row.setSubject(subject);
            row.setExpiresAt(expiresAt);
            row.setRevokedAt(Instant.now());
            row.setRecordedBy(actor);
            row = repo.save(row);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("jti", jti);
            detail.put("subject", subject);
            detail.put("expiresAt", expiresAt.toString());
            detail.put("reason", reason);
            String text = subject + "'s session was ended (" + reason + "); the token is revoked until it expires";
            if (PrincipalKind.byName(actor) != null) {
                audit.system(actor, "SESSION_ENDED", "Session", jti, text, detail);
            } else {
                audit.human(actor, "SESSION_ENDED", "Session", jti, text, detail);
            }
        }
        Map<String, Object> out = view(row);
        out.put("created", created);
        return out;
    }

    /** True when this jti has been revoked (and the row has not yet expired). */
    @Transactional(readOnly = true)
    public boolean isRevoked(String jti) {
        return jti != null && repo.findByJti(jti).map(x -> x.getExpiresAt().isAfter(Instant.now())).orElse(false);
    }

    /** Every revocation that still protects something: the gateway's cache is replaced by this list. */
    @Transactional(readOnly = true)
    public Map<String, Object> active() {
        Instant now = Instant.now();
        List<Map<String, Object>> rows = repo.findByExpiresAtAfterOrderByIdAsc(now).stream()
                .map(x -> {
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("jti", x.getJti());
                    m.put("expiresAtMillis", x.getExpiresAt().toEpochMilli());
                    return m;
                }).toList();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("asOf", now.toString());
        out.put("count", rows.size());
        out.put("revocations", rows);
        return out;
    }

    /**
     * Deletes rows whose token expired over an hour ago: past its {@code exp} a token is refused as expired
     * anyway, so the row protects nothing (and {@link #active} has not served it since). One instance per tick
     * ({@code ClusterLock.runIfFree}). Every {@code helix.auth.revocation.purge-ms} (default hourly).
     */
    @org.springframework.scheduling.annotation.Scheduled(
            initialDelayString = "${helix.auth.revocation.purge-initial-ms:60000}",
            fixedDelayString = "${helix.auth.revocation.purge-ms:3600000}")
    public void purgeExpired() {
        clusterLock.runIfFree("auth-revocation-purge", () -> {
            Long n = tx.execute(st -> repo.deleteByExpiresAtBefore(Instant.now().minusSeconds(3600)));
            if (n != null && n > 0) {
                org.slf4j.LoggerFactory.getLogger(TokenRevocationService.class)
                        .info("purged {} expired session revocation(s)", n);
            }
            // U4 lane d: the session registry's rows of tokens that expired over an hour ago protect nothing either.
            if (sessions != null) {
                Long m = tx.execute(st -> sessions.deleteByExpiresAtBefore(Instant.now().minusSeconds(3600)));
                if (m != null && m > 0) {
                    org.slf4j.LoggerFactory.getLogger(TokenRevocationService.class)
                            .info("purged {} expired registered session(s)", m);
                }
            }
        });
    }

    /** Scheduling for {@link #purgeExpired} (duplicate enablement elsewhere is harmless). */
    @org.springframework.context.annotation.Configuration(proxyBeanMethods = false)
    @org.springframework.scheduling.annotation.EnableScheduling
    static class PurgeScheduling {
    }

    private static Map<String, Object> view(TokenRevocation x) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("jti", x.getJti());
        m.put("subject", x.getSubject());
        m.put("expiresAt", x.getExpiresAt().toString());
        m.put("revokedAt", x.getRevokedAt().toString());
        return m;
    }
}
