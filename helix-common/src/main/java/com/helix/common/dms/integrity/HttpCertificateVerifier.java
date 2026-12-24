package com.helix.common.dms.integrity;

import com.fasterxml.jackson.core.JsonParseException;
import com.fasterxml.jackson.core.StreamReadFeature;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.http.HelixRestClients;
import com.helix.common.llm.LlmEgressPolicy;

import java.io.ByteArrayOutputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.net.http.HttpTimeoutException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CompletionStage;
import java.util.concurrent.Flow;
import java.util.function.Consumer;

/**
 * U2c: a UDIN verification RELAY over HTTP ({@code helix.dms.udin.provider=http}). For each UDIN the certificate check
 * cannot settle locally it POSTs {@code {"udin", "membershipNumber"}} — nothing else: never the document's bytes, text,
 * name or subject, and no credential header — to {@code helix.dms.udin.http-url}, and reads only an HTTP 200
 * {@code {"status":"VERIFIED"|"NOT_FOUND"}} of at most 4 KB.
 *
 * <ul>
 *   <li>The relay's host must be on the governed egress allow-list's SCAN channel ({@link LlmEgressPolicy}: boot
 *       {@code helix.llm.egress.scan-allowed-hosts}, loopback by default, or an approved {@code LLM_EGRESS_ALLOWLIST}
 *       record naming SCAN), checked BEFORE any byte leaves and ONCE per document ({@link #open}, the document's
 *       {@link Gate}); a refusal is NOT_VERIFIED for every UDIN of the document and reported to the caller's
 *       {@code onRefused} once (audited {@code UDIN_EGRESS_REFUSED}).</li>
 *   <li>The JDK transport with no proxy and redirects never followed; each request's deadline (headers AND body,
 *       {@link HelixRestClients#send}) is what is LEFT of the document's budget when the request is built — after the
 *       egress check, whose own time is spent — never more than the resolved read timeout; the body is read through a
 *       capped subscriber that keeps at most 4 KB + 1 byte and then cancels.</li>
 *   <li>Anything else — another status (another 2xx, a 3xx never followed, 4xx, 5xx), a malformed, oversize or
 *       unknown answer, an object naming a key twice (never read last-wins), a timeout — is NOT_VERIFIED with one of
 *       this class's own fixed sentences, never an exception's message (which can carry the URL's path or query).</li>
 * </ul>
 * One instance serves concurrent uploads: it keeps no per-document state.
 */
public class HttpCertificateVerifier implements CertificateVerifier {

    static final int MAX_ANSWER_BYTES = 4096;
    static final String NO_URL = "helix.dms.udin.provider=http but helix.dms.udin.http-url is not set";
    static final String EGRESS_REFUSED = "the UDIN verifier's host is not on the SCAN egress allow-list";
    static final String BUDGET_SPENT = "the per-document verification time was spent";
    static final String TIMED_OUT = "the UDIN verifier did not answer in time";
    static final String UNREACHABLE = "the UDIN verifier could not be reached";
    static final String OVERSIZE = "the UDIN verifier's answer was larger than 4 KB";
    static final String MALFORMED = "the UDIN verifier's answer was not a JSON object";
    static final String DUPLICATE = "the UDIN verifier's answer named a key twice";
    static final String UNKNOWN = "the UDIN verifier's answer named neither VERIFIED nor NOT_FOUND";

    private static final ObjectMapper JSON = new ObjectMapper();

    private final String url;
    private final String host;
    private final LlmEgressPolicy egress;
    private final Consumer<LlmEgressPolicy.Decision> onRefused;
    private final HttpClient client;
    private final Duration readTimeout;

    public HttpCertificateVerifier(String url, long timeoutMs, LlmEgressPolicy egress,
                                   Consumer<LlmEgressPolicy.Decision> onRefused) {
        this.url = url == null ? "" : url.trim();
        String h;
        try {
            h = this.url.isEmpty() ? null : URI.create(this.url).getHost();
        } catch (Exception e) {
            h = null;
        }
        this.host = h;
        this.egress = egress;
        this.onRefused = onRefused;
        long ms = timeoutMs <= 0 ? 5_000L : timeoutMs;
        HelixRestClients.Spec spec = HelixRestClients.named("common.udin-verifier")
                .jdk(b -> b.followRedirects(HttpClient.Redirect.NEVER).proxy(HttpClient.Builder.NO_PROXY))
                .connectDefault(Duration.ofMillis(Math.min(ms, 2_000L)))
                .legacyReadMs("helix.dms.udin.timeout-ms", ms)
                .why("one UDIN lookup at an internal verification relay, bounded per document");
        this.client = spec.httpClient();
        this.readTimeout = spec.readTimeout();
    }

    @Override
    public String provider() {
        return "HTTP";
    }

    @Override
    public String label() {
        return url.isEmpty() ? "the UDIN verification relay (no endpoint configured)"
                : "the UDIN verification relay at " + (host == null ? "?" : host);
    }

    /** The relay's host only — never its path, query or credentials. */
    public String host() {
        return host;
    }

    /** The per-document budget: the resolved read timeout. */
    public Duration budget() {
        return readTimeout;
    }

    /**
     * A document's gate: the endpoint is configured and its host is on the SCAN egress channel. Only {@link #open} makes
     * one, and a lookup needs one, so no request can be built without the check.
     */
    public static final class Gate {
        private final HttpCertificateVerifier owner;
        private final String refusal;

        private Gate(HttpCertificateVerifier owner, String refusal) {
            this.owner = owner;
            this.refusal = refusal;
        }

        /** True when lookups may be sent; otherwise {@link #refusal} says why none is. */
        public boolean isOpen() {
            return refusal == null;
        }

        public String refusal() {
            return refusal;
        }
    }

    /**
     * Opens one document's gate (U2c review fixes U2C-3 / U2C-9): the SCAN egress check, ONCE per document, before its
     * first lookup. A refusal is reported to {@code onRefused} once (one {@code UDIN_EGRESS_REFUSED} per document), and
     * every lookup through the refused gate is NOT_VERIFIED with no call. Never throws.
     */
    public Gate open() {
        if (url.isEmpty()) return new Gate(this, NO_URL);
        LlmEgressPolicy.Decision d;
        try {
            d = egress == null ? null : egress.check(LlmEgressPolicy.Channel.SCAN, url);
        } catch (Exception e) {
            d = null; // a check that could not be made refuses
        }
        if (d == null || !d.allowed()) {
            if (d != null && onRefused != null) {
                try {
                    onRefused.accept(d);
                } catch (Exception ignored) {
                    // the refusal stands whether or not it could be audited
                }
            }
            return new Gate(this, EGRESS_REFUSED);
        }
        return new Gate(this, null);
    }

    /** One lookup on its own: its own gate and a full budget, the budget taken BEFORE the egress check. */
    @Override
    public Verification verify(String udin, String membershipNumber) {
        long deadlineNanos = System.nanoTime() + readTimeout.toNanos();
        return verify(udin, membershipNumber, open(), deadlineNanos);
    }

    /**
     * One lookup through the document's {@code gate}, by the document's deadline ({@link System#nanoTime} units). The
     * time left is read here, after the gate's egress check, so whatever that check took is spent; under one whole
     * millisecond left is spent (the send waits in whole milliseconds, so a sub-millisecond remainder would dispatch a
     * call that can only time out). Never throws.
     */
    public Verification verify(String udin, String membershipNumber, Gate gate, long deadlineNanos) {
        if (gate == null || gate.owner != this) return notVerified(EGRESS_REFUSED);
        if (!gate.isOpen()) return notVerified(gate.refusal());
        long leftMs = (deadlineNanos - System.nanoTime()) / 1_000_000L;
        if (leftMs < 1) return notVerified(BUDGET_SPENT);
        try {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("udin", udin);
            body.put("membershipNumber", membershipNumber);
            Duration t = Duration.ofMillis(Math.min(leftMs, readTimeout.toMillis()));
            HttpRequest req = HttpRequest.newBuilder(URI.create(url)).timeout(t)
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofByteArray(JSON.writeValueAsBytes(body))).build();
            HttpResponse<byte[]> res = HelixRestClients.send(client, req, info -> new CappedBody(MAX_ANSWER_BYTES));
            if (res.statusCode() != 200) return notVerified("the UDIN verifier answered HTTP " + res.statusCode());
            byte[] answer = res.body() == null ? new byte[0] : res.body();
            if (answer.length > MAX_ANSWER_BYTES) return notVerified(OVERSIZE);
            JsonNode n;
            try {
                // One JSON value and nothing after it (an object followed by more text is malformed), and no key named
                // twice at any depth: {"status":"NOT_FOUND","status":"VERIFIED"} is unusable, never read last-wins.
                n = JSON.readerFor(JsonNode.class)
                        .with(DeserializationFeature.FAIL_ON_TRAILING_TOKENS, DeserializationFeature.FAIL_ON_READING_DUP_TREE_KEY)
                        .with(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
                        .readValue(new String(answer, StandardCharsets.UTF_8));
            } catch (JsonParseException e) {
                String m = e.getOriginalMessage();
                return notVerified(m != null && m.startsWith("Duplicate field") ? DUPLICATE : MALFORMED);
            } catch (Exception e) {
                String m = e.getMessage();
                return notVerified(m != null && m.startsWith("Duplicate field") ? DUPLICATE : MALFORMED);
            }
            if (n == null || !n.isObject()) return notVerified(MALFORMED);
            String status = n.path("status").isTextual() ? n.path("status").asText() : "";
            if ("VERIFIED".equals(status)) return new Verification(Outcome.VERIFIED, provider(), label(), null);
            if ("NOT_FOUND".equals(status)) return new Verification(Outcome.NOT_FOUND, provider(), label(), null);
            return notVerified(UNKNOWN);
        } catch (HttpTimeoutException e) {
            return notVerified(TIMED_OUT);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return notVerified(UNREACHABLE);
        } catch (Exception e) {
            return notVerified(UNREACHABLE);
        }
    }

    private Verification notVerified(String why) {
        return new Verification(Outcome.NOT_VERIFIED, provider(), label(), why);
    }

    /** Keeps at most {@code cap} + 1 bytes of a body, then cancels the subscription and completes. */
    static final class CappedBody implements HttpResponse.BodySubscriber<byte[]> {
        private final int cap;
        private final CompletableFuture<byte[]> result = new CompletableFuture<>();
        private final ByteArrayOutputStream buf = new ByteArrayOutputStream();
        private volatile Flow.Subscription subscription;

        CappedBody(int cap) {
            this.cap = cap;
        }

        @Override
        public CompletionStage<byte[]> getBody() {
            return result;
        }

        @Override
        public void onSubscribe(Flow.Subscription s) {
            this.subscription = s;
            s.request(Long.MAX_VALUE);
        }

        @Override
        public synchronized void onNext(List<ByteBuffer> items) {
            if (result.isDone()) return;
            for (ByteBuffer b : items) {
                int n = Math.min(b.remaining(), cap + 1 - buf.size());
                byte[] a = new byte[n];
                b.get(a);
                buf.write(a, 0, n);
                if (buf.size() > cap) {
                    result.complete(buf.toByteArray());
                    Flow.Subscription s = subscription;
                    if (s != null) s.cancel();
                    return;
                }
            }
        }

        @Override
        public void onError(Throwable t) {
            result.completeExceptionally(t);
        }

        @Override
        public synchronized void onComplete() {
            result.complete(buf.toByteArray());
        }
    }
}
