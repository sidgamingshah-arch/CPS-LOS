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

import java.net.http.HttpClient;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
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
 * <p>Every resolution is recorded in a small in-memory table (name, owning class, transport, each value and
 * its source), served read-only at {@code GET /api/governance/http/clients} on every service.</p>
 */
public final class HelixRestClients {

    private static final Logger log = LoggerFactory.getLogger(HelixRestClients.class);

    public static final String PREFIX = "helix.http";
    public static final long BUILT_IN_CONNECT_MS = 5_000L;
    public static final long BUILT_IN_READ_MS = 30_000L;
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

    /** The service-wide default as resolved now (levels 4 and 5). */
    public static Resolved serviceDefault(String kind) {
        long builtIn = "connect-timeout".equals(kind) ? BUILT_IN_CONNECT_MS : BUILT_IN_READ_MS;
        List<String> skipped = new ArrayList<>();
        Resolved out = serviceDefault(kind, skipped);
        warn(skipped, out, "the service default");
        return out;
    }

    private static Resolved serviceDefault(String kind, List<String> skipped) {
        long builtIn = "connect-timeout".equals(kind) ? BUILT_IN_CONNECT_MS : BUILT_IN_READ_MS;
        Long global = fromProperty(PREFIX + "." + kind, skipped);
        return global != null ? new Resolved(global, PREFIX + "." + kind)
                : new Resolved(builtIn, "built-in default");
    }

    static void clearForTest() {
        REGISTRY.clear();
        WARNED.clear();
    }

    public enum Transport {
        /** {@link JdkClientHttpRequestFactory} over a {@code java.net.http.HttpClient} (Spring's own default). */
        JDK,
        /** {@link SimpleClientHttpRequestFactory} ({@code HttpURLConnection}). */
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
                SimpleClientHttpRequestFactory f = new SimpleClientHttpRequestFactory();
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
                return new Resolved(v, clientKey);
            }
            if (legacyProp != null && legacyValue != null) {
                if (legacyValue > 0) {
                    PropertyResolver env = environment;
                    boolean set = env != null && env.containsProperty(legacyProp);
                    return new Resolved(legacyValue, set ? legacyProp : legacyProp + " (its default)");
                }
                skipped.add(legacyProp + "=" + legacyValue + "ms");
            }
            if (codeValue != null) {
                if (codeValue > 0) {
                    return new Resolved(codeValue, "client default");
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
