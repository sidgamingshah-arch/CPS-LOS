package com.helix.gateway;

import jakarta.annotation.PreDestroy;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.stereotype.Component;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.Disposable;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicReference;

/**
 * The gateway's copy of config-service's signed-out sessions (review SEC-07, 2026-12-13).
 *
 * <p>Refreshed every {@code helix.auth.revocation.refresh-seconds} (default 10) from config-service's
 * SERVICE-only {@code GET /api/auth/revocations}, read as {@code helix.auth.revocation.service-actor}
 * (default {@code system.gateway}); a successful read is MERGED in: every listed jti is added, and an entry is
 * dropped only once its token has expired (so a logout racing a refresh is never lost, and a row removed from
 * config-service's table stays refused here until its token expires anyway). A logout through this gateway adds
 * its jti at once, so the signing-out tab is refused immediately; another gateway instance learns it on its
 * next refresh.</p>
 *
 * <p>The list is STALE when the last successful refresh is older than
 * {@code helix.auth.revocation.max-staleness-seconds} (default 60) or never happened. Under {@code ENFORCED}
 * a stale list fails closed: {@link AuthGlobalFilter} refuses a bearer request (503) after one immediate
 * refresh attempt, because it can no longer tell a signed-out token from a live one. Under {@code PERMISSIVE}
 * the last list it has is still applied and nothing else changes.</p>
 */
@Component
public class RevocationCache {

    private static final Logger log = LoggerFactory.getLogger(RevocationCache.class);
    static final String LIST_PATH = "/api/auth/revocations";

    private final WebClient client;
    private final String serviceActor;
    private final Duration refreshEvery;
    private final Duration maxStaleness;
    private final Duration callTimeout;
    private final Map<String, Long> revoked = new ConcurrentHashMap<>();
    /** Theme R: subject → the earliest iat (epoch ms) still accepted; Long.MAX_VALUE = every token refused. */
    private volatile Map<String, Long> barredSubjects = Map.of();
    private volatile Instant lastSuccess;
    private volatile String lastError = "not refreshed yet";
    private final AtomicReference<Mono<Boolean>> inFlight = new AtomicReference<>();
    private Disposable schedule;

    public RevocationCache(@Value("${CONFIG_SERVICE_URL:http://localhost:8081}") String configServiceUrl,
                           @Value("${helix.auth.revocation.service-actor:system.gateway}") String serviceActor,
                           @Value("${helix.auth.revocation.refresh-seconds:10}") long refreshSeconds,
                           @Value("${helix.auth.revocation.max-staleness-seconds:60}") long maxStalenessSeconds,
                           @Value("${helix.auth.revocation.timeout-ms:3000}") long timeoutMs) {
        this.serviceActor = serviceActor;
        this.refreshEvery = Duration.ofSeconds(Math.max(1, refreshSeconds));
        this.maxStaleness = Duration.ofSeconds(Math.max(1, maxStalenessSeconds));
        this.callTimeout = Duration.ofMillis(Math.max(100, timeoutMs));
        // ENG-03: connect and response bounded on the client too (helix.auth.revocation.timeout-ms).
        this.client = BoundedWebClients.build(configServiceUrl, callTimeout, callTimeout);
    }

    @EventListener(ApplicationReadyEvent.class)
    public void start() {
        schedule = Flux.interval(Duration.ZERO, refreshEvery)
                .onBackpressureDrop()
                .concatMap(t -> refreshNow(), 1)
                .subscribe();
    }

    @PreDestroy
    public void stop() {
        if (schedule != null) schedule.dispose();
    }

    /**
     * One refresh (shared by concurrent callers). Emits true on success; never errors. Lazy: the shared
     * in-flight slot is taken only when the returned Mono is subscribed, and released when it terminates.
     */
    public Mono<Boolean> refreshNow() {
        return Mono.defer(this::sharedRefresh);
    }

    private Mono<Boolean> sharedRefresh() {
        Mono<Boolean> existing = inFlight.get();
        if (existing != null) return existing;
        Mono<Boolean> m = Mono.defer(() -> client.get().uri(LIST_PATH)
                .header("X-Actor", serviceActor)
                .retrieve()
                .bodyToMono(new ParameterizedTypeReference<Map<String, Object>>() { })
                .timeout(callTimeout)
                .map(body -> {
                    apply(body);
                    return true;
                })
                .onErrorResume(e -> {
                    lastError = e.getClass().getSimpleName() + ": " + e.getMessage();
                    log.warn("revocation list refresh failed ({}); last success {}", lastError, lastSuccess);
                    return Mono.just(false);
                }))
                .doFinally(s -> inFlight.set(null))
                .cache();
        if (!inFlight.compareAndSet(null, m)) {
            Mono<Boolean> other = inFlight.get();
            return other != null ? other : m;
        }
        return m;
    }

    @SuppressWarnings("unchecked")
    void apply(Map<String, Object> body) {
        Object rows = body == null ? null : body.get("revocations");
        if (!(rows instanceof List<?> list)) throw new IllegalStateException("revocation list has no 'revocations' array");
        Map<String, Long> next = new LinkedHashMap<>();
        for (Object o : list) {
            if (!(o instanceof Map<?, ?> r)) continue;
            Object jti = r.get("jti"), exp = r.get("expiresAtMillis");
            if (jti instanceof String j && exp instanceof Number n) next.put(j, n.longValue());
        }
        // Keep what this instance revoked itself and config-service has not listed yet (a logout racing a refresh).
        long now = System.currentTimeMillis();
        revoked.entrySet().removeIf(e -> !next.containsKey(e.getKey()) && e.getValue() <= now);
        revoked.putAll(next);
        // Theme R: API clients whose tokens are refused (revoked / expired / retired) or minted before a rotation.
        Map<String, Long> barred = new LinkedHashMap<>();
        if (body.get("barredSubjects") instanceof List<?> bl) {
            for (Object o : bl) {
                if (o instanceof Map<?, ?> r && r.get("subject") instanceof String sub && r.get("notBeforeMillis") instanceof Number n) {
                    barred.put(sub.toLowerCase(java.util.Locale.ROOT), n.longValue());
                }
            }
        }
        barredSubjects = java.util.Collections.unmodifiableMap(barred);
        lastSuccess = Instant.now();
        lastError = null;
    }

    /** The outcome of recording a logout at config-service: its HTTP status, or null when it did not answer. */
    public record Recorded(Integer status, String error) {
        boolean ok() {
            return status != null && status >= 200 && status < 300;
        }
    }

    /** Asks config-service to record this token as signed out (it verifies the token itself). Never errors. */
    public Mono<Recorded> record(String token) {
        return record(token, null, null);
    }

    /** As {@link #record(String)}, passing the caller's address and user agent for the sign-in event (Theme R). */
    public Mono<Recorded> record(String token, String callerAddress, String userAgent) {
        return client.post().uri(LIST_PATH)
                .header("X-Actor", serviceActor)
                .header("X-Helix-Client-Address", callerAddress == null ? "" : callerAddress)
                .header("X-Helix-Client-Agent", userAgent == null ? "" : userAgent)
                .bodyValue(Map.of("token", token))
                .exchangeToMono(resp -> resp.releaseBody().thenReturn(new Recorded(resp.statusCode().value(), null)))
                .timeout(callTimeout)
                .onErrorResume(e -> Mono.just(new Recorded(null, e.getClass().getSimpleName() + ": " + e.getMessage())));
    }

    /** A logout through this gateway: refused at once, before the next refresh. */
    public void add(String jti, long expiresAtMillis) {
        revoked.put(jti, expiresAtMillis);
    }

    public boolean isRevoked(String jti) {
        Long exp = jti == null ? null : revoked.get(jti);
        return exp != null && exp > System.currentTimeMillis();
    }

    /**
     * Theme R: why a token of this subject issued at {@code issuedAtMillis} is refused, or null. A subject listed
     * with {@code Long.MAX_VALUE} is refused outright (revoked, expired or retired client); otherwise a token minted
     * before the listed time is (a rotated secret).
     */
    public String barredReason(String subject, long issuedAtMillis) {
        Long nb = subject == null ? null : barredSubjects.get(subject.toLowerCase(java.util.Locale.ROOT));
        if (nb == null) return null;
        if (nb == Long.MAX_VALUE) return "the API client is revoked, expired or no longer registered";
        return issuedAtMillis < nb ? "the token was issued under a secret that has since been replaced" : null;
    }

    /** Theme R: an API client subject the list knows about (any registered client with a credential row). */
    public boolean knowsSubject(String subject) {
        return subject != null && barredSubjects.containsKey(subject.toLowerCase(java.util.Locale.ROOT));
    }

    public boolean isStale() {
        Instant s = lastSuccess;
        return s == null || s.plus(maxStaleness).isBefore(Instant.now());
    }

    /** What {@code /auth/mode} reports: the state of the list and the dependency on config-service. */
    public Map<String, Object> view() {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("source", "config-service " + LIST_PATH + " (SERVICE-only, as " + serviceActor + ")");
        v.put("state", lastSuccess == null ? "NEVER_LOADED" : isStale() ? "STALE" : "FRESH");
        v.put("lastRefreshAt", lastSuccess == null ? null : lastSuccess.toString());
        v.put("lastError", lastError);
        v.put("count", revoked.size());
        v.put("barredClients", barredSubjects.values().stream().filter(x -> x == Long.MAX_VALUE).count());
        v.put("refreshSeconds", refreshEvery.toSeconds());
        v.put("maxStalenessSeconds", maxStaleness.toSeconds());
        return v;
    }
}
