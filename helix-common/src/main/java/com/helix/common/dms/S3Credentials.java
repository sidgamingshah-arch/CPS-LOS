package com.helix.common.dms;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.web.client.RestClient;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.locks.ReentrantLock;

/**
 * Where {@link S3DocumentStore} gets the credentials it signs a request with (Theme S, F1). Two sources, never mixed:
 * <ul>
 *   <li>{@code static} (the default; byte-identical to before): {@code helix.dms.s3.access-key} /
 *       {@code secret-key}, no session token;</li>
 *   <li>{@code task-role}: the ECS container credentials endpoint, a temporary key with a session token.</li>
 * </ul>
 * The mode is {@code helix.dms.s3.credentials}; anything else refuses to boot ({@code S3_CREDENTIALS_UNKNOWN}).
 */
public interface S3Credentials {

    /** The fixed ECS container credentials host a {@code _RELATIVE_URI} is read against. */
    String ECS_CREDENTIALS_HOST = "169.254.170.2";

    /** The credentials to sign the next request with. A failure is an {@link ApiException} 502 for people. */
    Key current();

    /** {@code static} or {@code task-role}. */
    String mode();

    /** A signing key. {@code sessionToken} is null for a static key. Never logged: {@link #toString()} hides it. */
    record Key(String accessKeyId, String secretAccessKey, String sessionToken, Instant expiration) {
        @Override
        public String toString() {
            return "Key[accessKeyId=" + accessKeyId + ", secret=<hidden>, sessionToken="
                    + (sessionToken == null ? "none" : "<hidden>") + ", expiration=" + expiration + "]";
        }
    }

    /**
     * Builds the configured source, or refuses to boot with a stable code: {@code S3_CREDENTIALS_UNKNOWN},
     * {@code S3_CREDENTIALS_AMBIGUOUS}, {@code S3_TASK_ROLE_UNAVAILABLE}, {@code S3_CREDENTIALS_ENDPOINT_REFUSED}.
     */
    static S3Credentials configure(String mode, String accessKey, String secretKey, String relativeUri, String fullUri,
                                   String authToken, String authTokenFile) {
        String m = mode == null ? "" : mode.strip().toLowerCase(Locale.ROOT);
        if (m.isEmpty() || m.equals("static")) {
            return new Static(accessKey == null ? "" : accessKey, secretKey == null ? "" : secretKey);
        }
        if (!m.equals("task-role")) {
            throw new IllegalStateException("S3_CREDENTIALS_UNKNOWN: helix.dms.s3.credentials is '" + mode
                    + "'; it must be 'static' or 'task-role'.");
        }
        if (!blank(accessKey) || !blank(secretKey)) {
            throw new IllegalStateException("S3_CREDENTIALS_AMBIGUOUS: helix.dms.s3.credentials is 'task-role' while "
                    + "a static access key or secret key is also set; two credential sources are never mixed. "
                    + "Unset helix.dms.s3.access-key and helix.dms.s3.secret-key.");
        }
        URI endpoint;
        boolean full;
        if (!blank(relativeUri)) {
            String rel = relativeUri.strip();
            if (!rel.startsWith("/") || rel.startsWith("//") || rel.contains("@") || rel.contains("\\")) {
                throw new IllegalStateException("S3_CREDENTIALS_ENDPOINT_REFUSED: AWS_CONTAINER_CREDENTIALS_RELATIVE_URI "
                        + "must be a path on " + ECS_CREDENTIALS_HOST + ".");
            }
            endpoint = URI.create("http://" + ECS_CREDENTIALS_HOST + rel);
            if (!ECS_CREDENTIALS_HOST.equals(endpoint.getHost())) {
                throw new IllegalStateException("S3_CREDENTIALS_ENDPOINT_REFUSED: AWS_CONTAINER_CREDENTIALS_RELATIVE_URI "
                        + "must be a path on " + ECS_CREDENTIALS_HOST + ".");
            }
            full = false;
        } else if (!blank(fullUri)) {
            try {
                endpoint = URI.create(fullUri.strip());
            } catch (IllegalArgumentException e) {
                throw new IllegalStateException("S3_CREDENTIALS_ENDPOINT_REFUSED: AWS_CONTAINER_CREDENTIALS_FULL_URI is "
                        + "not a URL.");
            }
            String scheme = endpoint.getScheme() == null ? "" : endpoint.getScheme().toLowerCase(Locale.ROOT);
            if (!(scheme.equals("http") || scheme.equals("https")) || endpoint.getRawUserInfo() != null
                    || !allowedFullUriHost(endpoint.getHost())) {
                throw new IllegalStateException("S3_CREDENTIALS_ENDPOINT_REFUSED: AWS_CONTAINER_CREDENTIALS_FULL_URI's "
                        + "host '" + endpoint.getHost() + "' is neither a loopback address nor " + ECS_CREDENTIALS_HOST
                        + "; the task role's credentials are read only from the container credentials endpoint.");
            }
            full = true;
        } else {
            throw new IllegalStateException("S3_TASK_ROLE_UNAVAILABLE: helix.dms.s3.credentials is 'task-role' but "
                    + "neither AWS_CONTAINER_CREDENTIALS_RELATIVE_URI nor AWS_CONTAINER_CREDENTIALS_FULL_URI is set "
                    + "(the task has no task role).");
        }
        return new TaskRole(endpoint, full ? authToken : null, full ? authTokenFile : null, Clock.systemUTC());
    }

    /**
     * A FULL_URI host is accepted only as an address LITERAL: a loopback address (127.0.0.0/8, ::1) or the ECS
     * credentials host. A name is never resolved (a lookup could answer anything), and the EC2 instance metadata
     * address 169.254.169.254 is never one of them.
     */
    static boolean allowedFullUriHost(String host) {
        if (host == null || host.isBlank()) return false;
        String h = host.startsWith("[") && host.endsWith("]") ? host.substring(1, host.length() - 1) : host;
        if (h.equals(ECS_CREDENTIALS_HOST)) return true;
        if (h.matches("127\\.(25[0-5]|2[0-4]\\d|1?\\d?\\d)(\\.(25[0-5]|2[0-4]\\d|1?\\d?\\d)){2}")) return true;
        return h.equals("::1") || h.equalsIgnoreCase("0:0:0:0:0:0:0:1");   // literals only: never a DNS lookup
    }

    private static boolean blank(String s) {
        return s == null || s.isBlank();
    }

    /** Today's static key (the default). */
    final class Static implements S3Credentials {
        private final Key key;

        Static(String accessKey, String secretKey) {
            this.key = new Key(accessKey, secretKey, null, null);
        }

        @Override
        public Key current() {
            return key;
        }

        @Override
        public String mode() {
            return "static";
        }
    }

    /**
     * The ECS task role's temporary key, read from the container credentials endpoint and cached until five minutes
     * before its {@code Expiration}. One refresh at a time under an in-JVM lock: this is a per-JVM credential cache,
     * not a shared check-then-act, so {@code ClusterLock} does not apply (every instance reads its own task role).
     * A failed refresh keeps using a key that has not expired (WARN); an expired key with the endpoint down is a 502
     * for people, and for {@link #FAILURE_BACKOFF} after it every caller gets the same 502 at once, without a fetch and
     * without waiting on the lock (callers sit inside open transactions, each holding a pooled connection). A fresh key
     * that is already inside the refresh margin (the endpoint has not rotated yet) is reused while it is valid and the
     * endpoint re-polled at most every {@link #RETRY_BACKOFF}, never on every call. It never falls back to a static
     * key, never reads the EC2 instance metadata address, and never logs the token, the secret or a signature.
     */
    final class TaskRole implements S3Credentials {
        private static final Logger log = LoggerFactory.getLogger(TaskRole.class);
        static final Duration REFRESH_MARGIN = Duration.ofMinutes(5);
        /** After a failed refresh while the key is still valid, the next attempt waits this long (no per-call retry). */
        static final Duration RETRY_BACKOFF = Duration.ofSeconds(10);
        /** After a failed fetch with no valid key, the same 502 is answered for this long without another fetch. */
        static final Duration FAILURE_BACKOFF = Duration.ofSeconds(2);
        static final String UNREADABLE = "The document store could not be reached: the task role's credentials could "
                + "not be read";

        // ENG-03: the credentials endpoint is a link-local / loopback hop; a short bound, no proxy, no redirect. On
        // HttpURLConnection, where noProxy() / noRedirects() take effect: the JDK transport uses the JVM's default
        // ProxySelector, which under a JVM-wide http.proxyHost sends 169.254.170.2 (and its key) to the proxy.
        private final RestClient http = HelixRestClients.named("common.s3-task-role-credentials").urlConnection()
                .noProxy().noRedirects()
                .defaults(Duration.ofSeconds(1), Duration.ofSeconds(2))
                .why("reads the ECS task role's temporary S3 credentials from the container credentials endpoint")
                .build(null);
        private final URI endpoint;
        private final String authToken;
        private final String authTokenFile;
        private final Clock clock;
        private final ReentrantLock refresh = new ReentrantLock();
        private volatile Key cached;
        private volatile Instant retryAfter;
        private volatile Failure failure;
        private volatile long fetches;

        /** A failed fetch with no valid key: its 502 is answered again until {@code until}. */
        private record Failure(Instant until, String message) { }

        TaskRole(URI endpoint, String authToken, String authTokenFile, Clock clock) {
            this.endpoint = endpoint;
            this.authToken = authToken;
            this.authTokenFile = authTokenFile;
            this.clock = clock;
        }

        @Override
        public String mode() {
            return "task-role";
        }

        /** How many times the endpoint was read (diagnostic). */
        public long fetches() {
            return fetches;
        }

        @Override
        public Key current() {
            Key k = cached;
            Instant now = clock.instant();
            if (usable(k, now)) return k;
            refuseInsideFailureWindow(now);   // never waits on the lock behind a fetch that is known to fail
            refresh.lock();
            try {
                k = cached;
                now = clock.instant();
                if (usable(k, now)) return k;
                refuseInsideFailureWindow(now);
                try {
                    Key fresh = fetch();
                    cached = fresh;
                    failure = null;
                    // A key that is already inside the margin (the endpoint has not rotated yet) is reused while it is
                    // valid: re-poll at most every RETRY_BACKOFF, never a fetch on every call until the endpoint rotates.
                    Instant at = clock.instant();
                    Instant next = at.plus(RETRY_BACKOFF);
                    retryAfter = at.isBefore(fresh.expiration().minus(REFRESH_MARGIN)) ? null
                            : (next.isBefore(fresh.expiration()) ? next : fresh.expiration());
                    return fresh;
                } catch (RuntimeException e) {
                    String why = e instanceof ApiException ae ? ae.getMessage() : UpstreamErrors.reason("the credentials endpoint", e);
                    if (k != null && now.isBefore(k.expiration())) {
                        retryAfter = now.plus(RETRY_BACKOFF);
                        log.warn("DMS S3 task-role credentials refresh failed; the current key is still valid until {} "
                                + "and stays in use ({})", k.expiration(), why);
                        return k;
                    }
                    String message = UNREADABLE + " (" + why + ").";
                    failure = new Failure(clock.instant().plus(FAILURE_BACKOFF), message);   // from when it FAILED
                    throw new ApiException(HttpStatus.BAD_GATEWAY, message);
                }
            } finally {
                refresh.unlock();
            }
        }

        /** Inside the window after a failed fetch with no valid key: the same 502 again, with no fetch. */
        private void refuseInsideFailureWindow(Instant now) {
            Failure f = failure;
            if (f != null && now.isBefore(f.until())) {
                throw new ApiException(HttpStatus.BAD_GATEWAY, f.message());
            }
        }

        /**
         * The cached key needs no fetch: outside the refresh margin, or (still valid) inside the back-off after a failed
         * refresh or after a fetch that answered a key already inside the margin, so callers never queue one fetch each
         * behind the lock while a valid key is held.
         */
        private boolean usable(Key k, Instant now) {
            if (k == null) return false;
            if (now.isBefore(k.expiration().minus(REFRESH_MARGIN))) return true;
            Instant r = retryAfter;
            return r != null && now.isBefore(r) && now.isBefore(k.expiration());
        }

        @SuppressWarnings("unchecked")
        private Key fetch() {
            fetches++;
            String token = token();
            Map<String, Object> body;
            try {
                body = http.get().uri(endpoint)
                        .headers(h -> { if (token != null) h.set("Authorization", token); })
                        .retrieve().body(Map.class);
            } catch (RuntimeException e) {
                throw new ApiException(HttpStatus.BAD_GATEWAY, UpstreamErrors.reason("the credentials endpoint", e));
            }
            if (body == null) throw new ApiException(HttpStatus.BAD_GATEWAY, "the credentials endpoint answered nothing");
            String id = str(body.get("AccessKeyId"));
            String secret = str(body.get("SecretAccessKey"));
            String session = str(body.get("Token"));
            String exp = str(body.get("Expiration"));
            if (id == null || secret == null || session == null || exp == null) {
                throw new ApiException(HttpStatus.BAD_GATEWAY,
                        "the credentials endpoint's answer lacks AccessKeyId, SecretAccessKey, Token or Expiration");
            }
            Instant expiration;
            try {
                expiration = Instant.parse(exp);
            } catch (Exception e) {
                throw new ApiException(HttpStatus.BAD_GATEWAY, "the credentials endpoint's Expiration is not a time");
            }
            log.info("DMS S3 task-role credentials read (key id {}, expires {})", id, expiration);
            return new Key(id, secret, session, expiration);
        }

        private String token() {
            String t = null;
            if (!blank(authTokenFile)) {
                try {
                    t = Files.readString(Path.of(authTokenFile.strip()), StandardCharsets.UTF_8).strip();
                } catch (Exception e) {
                    throw new ApiException(HttpStatus.BAD_GATEWAY,
                            "AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE could not be read");
                }
            } else if (!blank(authToken)) {
                t = authToken.strip();
            }
            if (t != null && (t.indexOf('\r') >= 0 || t.indexOf('\n') >= 0)) {
                throw new ApiException(HttpStatus.BAD_GATEWAY, "the container authorization token holds a line break");
            }
            return t;
        }

        private static String str(Object o) {
            return o == null || String.valueOf(o).isBlank() ? null : String.valueOf(o);
        }
    }
}
