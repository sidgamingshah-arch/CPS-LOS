package com.helix.common.http;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.convert.DurationStyle;
import org.springframework.core.env.PropertyResolver;
import org.springframework.http.client.ClientHttpRequestFactory;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestTemplate;

import java.io.IOException;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.function.Consumer;
import java.util.regex.Pattern;

/**
 * The ONE way an outbound HTTP client is built in Helix (review ENG-03): every {@link RestClient}, and every
 * {@code java.net.http.HttpClient} the code uses directly, comes from here, so none is ever built without a
 * connect and a read timeout. {@code scripts/check_http_client_timeouts.py} fails the build on any other
 * construction in {@code src/main}.
 *
 * <p>Each client has a stable NAME ({@code <service>.<target>}, e.g. {@code decision.aicam}). Its connect and
 * read timeouts are resolved independently, each from the first of these that holds a POSITIVE value:</p>
 * <ol>
 *   <li>{@code helix.http.clients.<name>.connect-timeout} / {@code .read-timeout} — the per-client override;</li>
 *   <li>the client's OWN older property, where it has one (e.g. {@code helix.workflow-service.read-timeout-ms},
 *       {@code helix.llm.timeout-ms}) — set, or its declared default — so a deployment that tuned it keeps it;</li>
 *   <li>the client's code default (the bound it carried before ENG-03, or a long-call override with its reason);</li>
 *   <li>{@code helix.http.connect-timeout} / {@code helix.http.read-timeout} — the service-wide default;</li>
 *   <li>the built-in {@value #BUILT_IN_CONNECT_MS} ms connect / {@value #BUILT_IN_READ_MS} ms read.</li>
 * </ol>
 * <p>A value that is zero, negative or unparseable never means "no timeout": it is skipped (the next source
 * applies) and a WARN names the property and the value applied instead. Durations take Spring's forms
 * ({@code 5s}, {@code PT30S}; a bare number is milliseconds).</p>
 *
 * <p><b>Units.</b> {@code helix.http.*} values are Durations: {@code 5s}, {@code PT30S}, or a bare number of
 * MILLISECONDS. An older property keeps its own unit, named by its suffix ({@code -ms} milliseconds,
 * {@code -seconds} seconds). A resolved read timeout under {@value #SUSPICIOUS_READ_MS} ms or connect timeout
 * under {@value #SUSPICIOUS_CONNECT_MS} ms is applied but WARNed as a likely units mistake (e.g. {@code 30}
 * meant as seconds).</p>
 *
 * <p><b>What the read timeout bounds, per transport.</b></p>
 * <ul>
 *   <li>{@link Transport#URL_CONNECTION} ({@code HttpURLConnection}): an IDLE bound on every socket read,
 *       headers and body. A peer that sends its headers and then stalls times out (measured: within about twice
 *       the read timeout, the stalled read and then the connection's close); a large body that keeps arriving is
 *       never cut off. Used for every client that moves a document's bytes or a large body.</li>
 *   <li>{@link Transport#JDK} ({@code JdkClientHttpRequestFactory}): the JDK request timeout bounds only the
 *       wait for the response HEADERS; Spring 6.1+ adds its own deadline that closes the body stream, so the
 *       read timeout is a TOTAL deadline for the whole exchange, body included (measured: a stalled body fails
 *       at the read timeout). Right for small JSON answers; a large transfer would be cut off mid-way however
 *       steadily it arrives, which is why large-body clients use URL_CONNECTION. This rests on Spring's
 *       {@code JdkClientHttpRequest} timeout handler, not on the JDK.</li>
 *   <li>{@link Transport#JDK_HTTP_CLIENT} (a bare JDK client): {@code HttpRequest.timeout} bounds the headers
 *       only, so call {@link #send} rather than {@code HttpClient.send}: it bounds the whole exchange, body
 *       included, by the request's timeout.</li>
 * </ul>
 *
 * <p>Every resolution is recorded in a small in-memory table (name, owning class, transport, each value and
 * its source), served read-only at {@code GET /api/governance/http/clients} on every service.</p>
 */
public final class HelixRestClients {

    private static final Logger log = LoggerFactory.getLogger(HelixRestClients.class);

    public static final String PREFIX = "helix.http";
    public static final long BUILT_IN_CONNECT_MS = 5_000L;
    public static final long BUILT_IN_READ_MS = 30_000L;
    public static final long SUSPICIOUS_READ_MS = 1_000L;
    public static final long SUSPICIOUS_CONNECT_MS = 100L;
    /** The unit statement served with the table. */
    public static final String UNITS = "helix.http.* and helix.http.clients.<name>.*: a Duration (5s, PT30S) or a "
            + "bare number of milliseconds; an older property: the unit its suffix names (-ms milliseconds, "
            + "-seconds seconds); the table states every value in milliseconds";
    private static final Pattern NAME = Pattern.compile("[a-z0-9][a-z0-9.\\-]*");

    private static volatile PropertyResolver environment;
    private static final Map<String, Entry> REGISTRY = new ConcurrentHashMap<>();
    private static final Set<String> WARNED = ConcurrentHashMap.newKeySet();

    private HelixRestClients() {
    }

    /** Bound by {@link HttpClientEnvironmentPostProcessor} before any bean is created. */
    public static void bind(PropertyResolver env) {
        environment = env;
    }

    /** Starts the spec of the named client. */
    public static Spec named(String name) {
        return new Spec(name);
    }

    /** {@code named(name).build(baseUrl)}: a JDK-transport client with the resolved timeouts. */
    public static RestClient build(String name, String baseUrl) {
        return named(name).build(baseUrl);
    }

    /** {@code named(name).builder()}. */
    public static RestClient.Builder builder(String name) {
        return named(name).builder();
    }

    /** The effective table, sorted by name then owner. */
    public static List<Entry> registry() {
        List<Entry> out = new ArrayList<>(REGISTRY.values());
        out.sort(Comparator.comparing(Entry::name).thenComparing(Entry::owner).thenComparing(Entry::transport));
        return out;
    }

    /**
     * {@code client.send(request, handler)} bounded END TO END by the request's own timeout: the JDK applies
     * {@code HttpRequest.timeout} only until the response headers arrive, so a body that stalls after them would
     * otherwise block forever. A request with no timeout is sent as is. Exceptions are those of {@code send}
     * (an overrun is an {@link HttpTimeoutException}).
     */
    public static <T> HttpResponse<T> send(HttpClient client, HttpRequest request, HttpResponse.BodyHandler<T> handler)
            throws IOException, InterruptedException {
        Duration t = request.timeout().orElse(null);
        if (t == null) {
            return client.send(request, handler);
        }
        CompletableFuture<HttpResponse<T>> f = client.sendAsync(request, handler);
        try {
            return f.get(t.toMillis(), TimeUnit.MILLISECONDS);
        } catch (TimeoutException e) {
            f.cancel(true);
            throw new HttpTimeoutException("no complete response (headers and body) within " + t.toMillis() + " ms");
        } catch (InterruptedException e) {
            f.cancel(true);
            throw e;
        } catch (ExecutionException e) {
            Throwable c = e.getCause();
            if (c instanceof IOException io) {
                throw io;
            }
            if (c instanceof RuntimeException re) {
                throw re;
            }
            throw new IOException(c);
        }
    }

    /** The service-wide default as resolved now (levels 4 and 5). */
    public static Resolved serviceDefault(String kind) {
        List<String> skipped = new ArrayList<>();
        Resolved out = serviceDefault(kind, skipped);
        warn(skipped, out, "the service default");
        return out;
    }

    private static Resolved serviceDefault(String kind, List<String> skipped) {
        long builtIn = "connect-timeout".equals(kind) ? BUILT_IN_CONNECT_MS : BUILT_IN_READ_MS;
        Long global = fromProperty(PREFIX + "." + kind, skipped);
        return global != null ? new Resolved(global, PREFIX + "." + kind + " [Duration; bare number = ms]")
                : new Resolved(builtIn, "built-in default");
    }

    static void clearForTest() {
        REGISTRY.clear();
        WARNED.clear();
    }

    public enum Transport {
        /**
         * {@link JdkClientHttpRequestFactory} over a {@code java.net.http.HttpClient} (Spring's own default). Its
         * read timeout is a total deadline for the exchange, body included, through Spring's own timeout handler
         * (the JDK's request timeout alone covers the headers only) — see the class note.
         */
        JDK,
        /** {@link SimpleClientHttpRequestFactory} ({@code HttpURLConnection}); an idle bound on every read, body too. */
        URL_CONNECTION,
        /** A bare {@code java.net.http.HttpClient}: connect on the client, read applied per request. */
        JDK_HTTP_CLIENT
    }

    /** One value and where it came from. */
    public record Resolved(long millis, String source) {
        public Duration duration() {
            return Duration.ofMillis(millis);
        }
    }

    /** The resolved pair. */
    public record Timeouts(Resolved connect, Resolved read) {
    }

    /** One row of the effective table. */
    public record Entry(String name, String owner, String transport, long connectTimeoutMs, String connectSource,
                        Long readTimeoutMs, String readSource, String reason) {
    }

    /** A client being described; each terminal call resolves and records it. */
    public static final class Spec {
        private final String name;
        private Long codeConnect;
        private Long codeRead;
        private String legacyConnectProp;
        private Long legacyConnect;
        private String legacyReadProp;
        private Long legacyRead;
        private String reason;
        private Transport transport = Transport.JDK;
        private Consumer<HttpClient.Builder> customizer;
        private String perRequestRead;
        private String legacyLabel;
        private boolean followRedirects = true;
        private boolean noProxy;

        private Spec(String name) {
            if (name == null || !NAME.matcher(name).matches()) {
                throw new IllegalArgumentException("HTTP client name must match " + NAME.pattern() + ": " + name);
            }
            this.name = name;
        }

        /** This client's code default for both values (level 3). */
        public Spec defaults(Duration connect, Duration read) {
            return connectDefault(connect).readDefault(read);
        }

        public Spec connectDefault(Duration connect) {
            this.codeConnect = connect == null ? null : connect.toMillis();
            return this;
        }

        public Spec readDefault(Duration read) {
            this.codeRead = read == null ? null : read.toMillis();
            return this;
        }

        /** The client's own older connect-timeout property and the value it resolved to (level 2). */
        public Spec legacyConnect(String property, Duration value) {
            this.legacyConnectProp = property;
            this.legacyConnect = value == null ? null : value.toMillis();
            return this;
        }

        public Spec legacyConnectMs(String property, long millis) {
            return legacyConnect(property, Duration.ofMillis(millis));
        }

        /** The client's own older read-timeout property and the value it resolved to (level 2). */
        public Spec legacyRead(String property, Duration value) {
            this.legacyReadProp = property;
            this.legacyRead = value == null ? null : value.toMillis();
            return this;
        }

        public Spec legacyReadMs(String property, long millis) {
            return legacyRead(property, Duration.ofMillis(millis));
        }

        /**
         * The label shown for the older property when its value can also come from elsewhere (e.g. the
         * {@code LLM_CONFIG} master overlaying {@code helix.llm.timeout-ms}); no "(its default)" claim is made.
         */
        public Spec legacyLabel(String label) {
            this.legacyLabel = label;
            return this;
        }

        /**
         * URL_CONNECTION only: never follow a redirect (Spring's factory follows one on GET) — what a client moved
         * here from the JDK transport, which never follows one, must keep.
         */
        public Spec noRedirects() {
            this.followRedirects = false;
            return this;
        }

        /**
         * URL_CONNECTION only: connect directly, ignoring the JVM's proxy properties. It does nothing on the JDK
         * transport, whose HttpClient uses the JVM's default ProxySelector (so a JVM-wide {@code http.proxyHost} sends
         * every host outside {@code http.nonProxyHosts} to that proxy): a hop that must never meet a proxy (link-local,
         * loopback, a credential endpoint) takes {@code urlConnection().noProxy()}.
         */
        public Spec noProxy() {
            this.noProxy = true;
            return this;
        }

        /** Why this client carries a long bound (shown in the table and the inventory). */
        public Spec why(String reason) {
            this.reason = reason;
            return this;
        }

        /**
         * A bare HttpClient whose read bound is set by the caller on each request from a governed record (e.g. a
         * provider's own {@code timeoutMs}); {@code where} names it in the table instead of a resolved value.
         */
        public Spec readPerRequest(String where) {
            this.perRequestRead = where;
            return this;
        }

        /** Use {@code HttpURLConnection} (keeps the JVM's proxy and redirect handling of that transport). */
        public Spec urlConnection() {
            this.transport = Transport.URL_CONNECTION;
            return this;
        }

        /** Customise the JDK HttpClient (version, redirects, proxy, TLS); the connect timeout is applied after. */
        public Spec jdk(Consumer<HttpClient.Builder> customizer) {
            this.transport = Transport.JDK;
            this.customizer = customizer;
            return this;
        }

        /** Resolves and records the pair under this spec's transport. */
        public Timeouts timeouts() {
            return resolveAndRecord(transport);
        }

        /** A request factory carrying both timeouts. */
        public ClientHttpRequestFactory requestFactory() {
            Timeouts t = resolveAndRecord(transport);
            if (transport == Transport.URL_CONNECTION) {
                final boolean follow = followRedirects;
                SimpleClientHttpRequestFactory f = new SimpleClientHttpRequestFactory() {
                    @Override
                    protected void prepareConnection(java.net.HttpURLConnection connection, String httpMethod)
                            throws IOException {
                        super.prepareConnection(connection, httpMethod);
                        if (!follow) {
                            connection.setInstanceFollowRedirects(false);
                        }
                    }
                };
                if (noProxy) {
                    f.setProxy(java.net.Proxy.NO_PROXY);
                }
                f.setConnectTimeout(t.connect().duration());
                f.setReadTimeout(t.read().duration());
                return f;
            }
            JdkClientHttpRequestFactory f = new JdkClientHttpRequestFactory(jdkClient(t));
            f.setReadTimeout(t.read().duration());
            return f;
        }

        /** A {@link RestClient.Builder} on {@link #requestFactory()}. */
        public RestClient.Builder builder() {
            return RestClient.builder().requestFactory(requestFactory());
        }

        /** A {@link RestTemplate} on {@link #requestFactory()}, for a library that takes {@code RestOperations}. */
        public RestTemplate restTemplate() {
            return new RestTemplate(requestFactory());
        }

        /** {@code builder().baseUrl(baseUrl).build()}; a null base URL builds a client with none. */
        public RestClient build(String baseUrl) {
            RestClient.Builder b = builder();
            if (baseUrl != null) {
                b.baseUrl(baseUrl);
            }
            return b.build();
        }

        /**
         * A bare JDK HttpClient with the connect timeout. The caller applies {@link #readTimeout()} (or its own
         * per-request bound, stated in {@link #why}) on each {@code HttpRequest}.
         */
        public HttpClient httpClient() {
            return jdkClient(resolveAndRecord(Transport.JDK_HTTP_CLIENT));
        }

        /** The resolved read timeout, for a bare HttpClient's requests (records under JDK_HTTP_CLIENT). */
        public Duration readTimeout() {
            return resolveAndRecord(Transport.JDK_HTTP_CLIENT).read().duration();
        }

        private HttpClient jdkClient(Timeouts t) {
            HttpClient.Builder b = HttpClient.newBuilder();
            if (customizer != null) {
                customizer.accept(b);
            }
            b.connectTimeout(t.connect().duration());
            return b.build();
        }

        private Timeouts resolveAndRecord(Transport as) {
            Resolved c = resolve("connect-timeout", legacyConnectProp, legacyConnect, codeConnect);
            Resolved r = resolve("read-timeout", legacyReadProp, legacyRead, codeRead);
            String owner = owner();
            if (r.millis() < SUSPICIOUS_READ_MS && WARNED.add("low-read|" + name + "|" + r.millis())) {
                log.warn("HTTP client {}: read timeout {} ms (from {}) is under {} ms — applied, but likely a units "
                        + "mistake (a bare number in helix.http.* is milliseconds)", name, r.millis(), r.source(),
                        SUSPICIOUS_READ_MS);
            }
            if (c.millis() < SUSPICIOUS_CONNECT_MS && WARNED.add("low-connect|" + name + "|" + c.millis())) {
                log.warn("HTTP client {}: connect timeout {} ms (from {}) is under {} ms — applied, but likely a "
                        + "units mistake (a bare number in helix.http.* is milliseconds)", name, c.millis(),
                        c.source(), SUSPICIOUS_CONNECT_MS);
            }
            Entry e = perRequestRead != null && as == Transport.JDK_HTTP_CLIENT
                    ? new Entry(name, owner, as.name(), c.millis(), c.source(), null, "per request: " + perRequestRead,
                            reason)
                    : new Entry(name, owner, as.name(), c.millis(), c.source(), r.millis(), r.source(), reason);
            REGISTRY.put(name + "|" + owner + "|" + as.name(), e);
            return new Timeouts(c, r);
        }

        private Resolved resolve(String kind, String legacyProp, Long legacyValue, Long codeValue) {
            List<String> skipped = new ArrayList<>();
            Resolved out = resolve(kind, legacyProp, legacyValue, codeValue, skipped);
            warn(skipped, out, "client " + name + " " + kind);
            return out;
        }

        private Resolved resolve(String kind, String legacyProp, Long legacyValue, Long codeValue,
                                 List<String> skipped) {
            String clientKey = PREFIX + ".clients." + name + "." + kind;
            Long v = fromProperty(clientKey, skipped);
            if (v != null) {
                return new Resolved(v, clientKey + " [Duration; bare number = ms]");
            }
            if (legacyProp != null && legacyValue != null) {
                if (legacyValue > 0) {
                    if (legacyLabel != null) {
                        return new Resolved(legacyValue, legacyLabel + " [" + unitOf(legacyProp) + "]");
                    }
                    PropertyResolver env = environment;
                    boolean set = env != null && env.containsProperty(legacyProp);
                    return new Resolved(legacyValue, (set ? legacyProp : legacyProp + " (its default)")
                            + " [" + unitOf(legacyProp) + "]");
                }
                skipped.add(legacyProp + "=" + legacyValue + "ms");
            }
            if (codeValue != null) {
                if (codeValue > 0) {
                    return new Resolved(codeValue, "client default [code]");
                }
                skipped.add("client default=" + codeValue + "ms");
            }
            return serviceDefault(kind, skipped);
        }

        private String owner() {
            return StackWalker.getInstance().walk(frames -> frames
                    .map(StackWalker.StackFrame::getClassName)
                    .filter(cn -> !cn.startsWith(HelixRestClients.class.getName()))
                    .findFirst().orElse("unknown"));
        }
    }

    static String unitOf(String property) {
        if (property.endsWith("-ms") || property.endsWith("Ms")) {
            return "milliseconds";
        }
        if (property.endsWith("-seconds") || property.endsWith("Seconds")) {
            return "seconds";
        }
        return "as the property declares";
    }

    /** A positive millisecond value from the environment, or null (absent, or WARNed and skipped). */
    private static Long fromProperty(String key, List<String> skipped) {
        PropertyResolver env = environment;
        if (env == null) {
            return null;
        }
        String raw;
        try {
            raw = env.getProperty(key);
        } catch (RuntimeException e) {
            skipped.add(key + " (unresolvable: " + e.getMessage() + ")");
            return null;
        }
        if (raw == null || raw.isBlank()) {
            return null;
        }
        long ms;
        try {
            ms = DurationStyle.detectAndParse(raw.trim()).toMillis();
        } catch (RuntimeException e) {
            skipped.add(key + "=" + raw + " (unparseable)");
            return null;
        }
        if (ms <= 0) {
            skipped.add(key + "=" + raw);
            return null;
        }
        return ms;
    }

    private static void warn(List<String> skipped, Resolved applied, String forWhom) {
        for (String what : skipped) {
            // Once per offending value: the first client that resolves it names what it got instead; every
            // other client's applied value is in GET /api/governance/http/clients.
            if (WARNED.add(what)) {
                log.warn("HTTP timeout {} is not a positive duration and never means 'no timeout': it is ignored; "
                        + "{} applied {} ms from {} (every client's value: GET /api/governance/http/clients)",
                        what, forWhom, applied.millis(), applied.source());
            }
        }
    }
}
