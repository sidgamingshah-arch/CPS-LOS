package com.helix.config.security;

import com.helix.auth.SessionToken;
import com.helix.common.db.KeyedLock;
import com.helix.common.web.ApiException;
import com.helix.config.entity.AppUser;
import com.helix.config.entity.AuthSession;
import com.helix.config.repo.AppUserRepository;
import com.helix.config.repo.AuthSessionRepository;
import com.helix.config.service.TokenRevocationService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.util.Locale;

/**
 * U4 lane d: every built-in session this service mints is registered by its {@code jti} BEFORE the token is handed out,
 * so an approved leaver change can end every live session of the person ({@code UserAdminService}).
 *
 * <p>The registration is one transaction whose first statement is {@code KeyedLock("login", <username>)} — the key form
 * {@link LoginSecurityService#attempt} locks and the leaver approval locks — and, under it, the login row's
 * {@code active} is re-read: a sign-in that raced a leaver approval either registered first (and is swept by it) or sees
 * the disabled row, in which case the token is revoked at once and the sign-in refused with the uniform words.</p>
 *
 * <p><b>Fail closed.</b> If the registration cannot be written, the caller is refused with the uniform words and the
 * token is never returned: an unregistered token is one a leaver approval could not end.</p>
 *
 * <p><b>Lock order.</b> {@code login} is taken before {@code auth-revocation} on every path that holds both (this one,
 * the leaver approval, the password change). No path takes {@code auth-revocation} and then {@code login}.</p>
 */
@Service
public class SessionRegistry {

    public static final String LOGIN = "LOGIN";
    public static final String STEP_UP = "STEP_UP";
    public static final String PASSWORD_CHANGE = "PASSWORD_CHANGE";

    static {
        KeyedLock.register("login");
        KeyedLock.register("auth-revocation");
    }

    private static final Logger log = LoggerFactory.getLogger(SessionRegistry.class);

    private final AuthSessionRepository sessions;
    private final AppUserRepository users;
    private final TokenRevocationService revocations;
    private final KeyedLock keyedLock;
    private final TransactionTemplate tx;
    private final String secret;
    private final String issuer;
    private final String audience;

    public SessionRegistry(AuthSessionRepository sessions, AppUserRepository users, TokenRevocationService revocations,
                           KeyedLock keyedLock, PlatformTransactionManager txManager,
                           @Value("${helix.auth.secret:helix-dev-secret-change-me}") String secret,
                           @Value("${helix.auth.issuer:" + SessionToken.DEFAULT_ISSUER + "}") String issuer,
                           @Value("${helix.auth.audience:" + SessionToken.DEFAULT_AUDIENCE + "}") String audience) {
        this.sessions = sessions;
        this.users = users;
        this.revocations = revocations;
        this.keyedLock = keyedLock;
        this.tx = new TransactionTemplate(txManager);
        this.secret = secret;
        this.issuer = issuer;
        this.audience = audience;
    }

    /** The {@code login} lock key of a username: exactly the form {@link LoginSecurityService#attempt} locks. */
    public static String loginKey(String username) {
        return LoginSecurityService.cleanUsername(username).toLowerCase(Locale.ROOT);
    }

    /**
     * Ends one registered session of the person in its own transaction ({@code login} first, then the revocation's
     * {@code auth-revocation}): the row is stamped ended and its jti revoked. The password change ends the person's other
     * sessions this way; the leaver approval ends them inside its own transaction ({@link #endAllInCaller}).
     */
    public void end(String jti, String username, String subject, String reason) {
        tx.executeWithoutResult(st -> {
            keyedLock.lock("login", loginKey(username));
            endOne(jti, subject, LoginSecurityService.SYSTEM_ACTOR, reason);
        });
    }

    /**
     * U4 lane d: ends every live registered session of {@code subject} except {@code keepJti}, in ONE transaction under
     * {@code login}/{@link #loginKey} (the password change): either every other session is ended or none is.
     */
    public java.util.List<String> endAllExcept(String username, String subject, String keepJti, String reason) {
        return tx.execute(st -> {
            keyedLock.lock("login", loginKey(username));
            java.util.List<String> ended = new java.util.ArrayList<>();
            for (AuthSession s : sessions.findBySubjectIgnoreCaseAndEndedAtIsNullAndExpiresAtAfterOrderByIdAsc(subject, Instant.now())) {
                if (s.getJti().equals(keepJti)) continue;
                endOne(s.getJti(), s.getSubject(), LoginSecurityService.SYSTEM_ACTOR, reason);
                ended.add(s.getJti());
            }
            return ended;
        });
    }

    /**
     * U4 lane d: ends every live registered session of {@code subject} inside the CALLER's transaction, which must
     * already hold {@code login}/{@link #loginKey} (the leaver approval's {@code lockAll}). Returns the jtis ended.
     */
    public java.util.List<String> endAllInCaller(String subject, String actor, String reason) {
        java.util.List<String> ended = new java.util.ArrayList<>();
        for (AuthSession s : sessions.findBySubjectIgnoreCaseAndEndedAtIsNullAndExpiresAtAfterOrderByIdAsc(subject, Instant.now())) {
            endOne(s.getJti(), s.getSubject(), actor, reason);
            ended.add(s.getJti());
        }
        return ended;
    }

    /** The live registered sessions of a subject (a read for the change view: count and kinds, never a token). */
    public java.util.List<AuthSession> live(String subject) {
        return sessions.findBySubjectIgnoreCaseAndEndedAtIsNullAndExpiresAtAfterOrderByIdAsc(subject, Instant.now());
    }

    private void endOne(String jti, String subject, String actor, String reason) {
        AuthSession s = sessions.findByJti(jti).orElse(null);
        if (s != null && s.getEndedAt() == null) {
            s.setEndedAt(Instant.now());
            s.setEndedBy(actor);
            s.setEndedReason(reason == null ? null : (reason.length() > 200 ? reason.substring(0, 200) : reason));
            sessions.save(s);
        }
        revocations.revokeRegistered(jti, s == null ? subject : s.getSubject(),
                s == null ? Instant.now().plusSeconds(43200) : s.getExpiresAt(), actor, reason);
    }

    /**
     * Registers a freshly minted token of {@code username}'s login, or refuses (401, the uniform words) when the row is
     * no longer active or the registration could not be written. Never inside the caller's transaction.
     */
    public void register(String token, String username, String kind) {
        SessionToken.Claims c;
        try {
            c = SessionToken.check(secret, token, issuer, audience).claims();
        } catch (RuntimeException e) {
            c = null;
        }
        if (c == null) {
            log.error("session registration: a token this service just minted does not verify; refusing it");
            throw ApiException.unauthorized(LoginSecurityService.REFUSAL);
        }
        final SessionToken.Claims claims = c;
        Boolean registered;
        try {
            registered = tx.execute(st -> {
                keyedLock.lock("login", loginKey(username));
                AppUser u = users.findByUsername(LoginSecurityService.cleanUsername(username)).orElse(null);
                if (u == null || !u.isActive()) {
                    // Disabled between the credential check and now (a leaver approval won the race): this token is
                    // never handed out, and is revoked so nothing can use it even if it leaked.
                    revocations.revokeRegistered(claims.tokenId(), claims.subject(),
                            Instant.ofEpochMilli(claims.expiresAtMillis()), LoginSecurityService.SYSTEM_ACTOR,
                            "LOGIN_DISABLED_DURING_SIGN_IN");
                    return false;
                }
                AuthSession s = new AuthSession();
                s.setJti(claims.tokenId());
                s.setSubject(claims.subject());
                s.setUsername(u.getUsername());
                s.setKind(kind);
                s.setIssuedAt(Instant.ofEpochMilli(claims.issuedAtMillis()));
                s.setExpiresAt(Instant.ofEpochMilli(claims.expiresAtMillis()));
                sessions.save(s);
                return true;
            });
        } catch (RuntimeException e) {
            log.error("session registration failed for a {} session of '{}' — refusing the sign-in (fail closed): {}",
                    kind, username, e.toString());
            throw ApiException.unauthorized(LoginSecurityService.REFUSAL);
        }
        if (!Boolean.TRUE.equals(registered)) {
            throw ApiException.unauthorized(LoginSecurityService.REFUSAL);
        }
    }
}
