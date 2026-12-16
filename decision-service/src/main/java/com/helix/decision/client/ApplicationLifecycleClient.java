package com.helix.decision.client;

import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.net.http.HttpClient;
import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Tells origination-service THAT a credit-decision act happened (LIFECYCLE-PLAN §4.1): {@code POST
 * /api/applications/{ref}/lifecycle {event, decisionId}} as {@code system.decision-service}. The body names
 * the event and the decision only — never a status: origination re-reads this service's
 * {@code /api/decisions/{ref}/history} and DERIVES the status of record itself (§3.1).
 *
 * <p>FAIL-LOUD, never throws: every answer — success, refusal or outage — comes back as a
 * {@link LifecycleOutcome} for the caller (after its own commit, outside any transaction) to state in its
 * {@code X-Helix-Lifecycle} header and, on failure, to stamp {@code LIFECYCLE_SYNC_FAILED}.</p>
 *
 * <p><b>BOUNDED</b> (connect 3 s, read 10 s by default — {@code helix.decision.lifecycle-sync.origination-*}):
 * the post runs after the act has committed, while the request thread still owes the caller its committed body
 * (it waits for this post, which runs beside the workflow evidence post — {@code LifecycleNotifier}). With no
 * read timeout a hung origination held that response forever, and the caller saw a timeout on an
 * act that had already been recorded. The read bound sits above origination's own worst case (it re-reads this
 * service's history before it answers). A timeout is an ordinary failure: {@code FAILED(502 ...)}.</p>
 */
@Component
public class ApplicationLifecycleClient {

    private static final Logger log = LoggerFactory.getLogger(ApplicationLifecycleClient.class);

    /** The principal this service posts lifecycle events as (origination's {@code lifecycle.callers}). */
    public static final String SERVICE_PRINCIPAL = "system.decision-service";

    private final RestClient origination;
    private final int connectTimeoutMs;
    private final int readTimeoutMs;

    public ApplicationLifecycleClient(
            @Value("${helix.origination-service.base-url}") String originationUrl,
            @Value("${helix.decision.lifecycle-sync.origination-connect-timeout-ms:3000}") int connectTimeoutMs,
            @Value("${helix.decision.lifecycle-sync.origination-read-timeout-ms:10000}") int readTimeoutMs) {
        this.origination = RestClient.builder().baseUrl(originationUrl)
                .requestFactory(bounded(connectTimeoutMs, readTimeoutMs)).build();
        this.connectTimeoutMs = connectTimeoutMs;
        this.readTimeoutMs = readTimeoutMs;
    }

    /**
     * A JDK HTTP client (the transport an unconfigured {@code RestClient} already used) with a connect and a read
     * bound. Shared by this service's lifecycle clients.
     */
    public static JdkClientHttpRequestFactory bounded(int connectTimeoutMs, int readTimeoutMs) {
        HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofMillis(Math.max(1, connectTimeoutMs)))
                .build();
        JdkClientHttpRequestFactory rf = new JdkClientHttpRequestFactory(http);
        rf.setReadTimeout(Duration.ofMillis(Math.max(1, readTimeoutMs)));
        return rf;
    }

    /**
     * What origination answered. {@code delivered} only on a 2xx; {@code outcome} is origination's
     * {@code MOVED} / {@code REBASED} / {@code NO_CHANGE}, {@code to} the derived status; {@code httpStatus}
     * is 0 when nothing answered; {@code message} is the refusal / failure in human words (the upstream's own
     * message, never its body).
     */
    public record LifecycleOutcome(boolean delivered, int httpStatus, String outcome, String from, String to,
                                   String message) {
        public boolean refused() {
            return !delivered && httpStatus >= 400 && httpStatus < 500;
        }

        /** The {@code application=} fragment of {@code X-Helix-Lifecycle} (no ';' or line breaks). */
        public String headerValue() {
            if (delivered) {
                return (outcome == null ? "OK" : outcome) + (to == null ? "" : ":" + to);
            }
            int code = httpStatus == 0 ? 502 : httpStatus;
            String m = message == null ? "" : message.replaceAll("[\\r\\n;]+", " ").strip();
            // UpstreamErrors.reason already leads with the status ("403 Forbidden — …"): do not say it twice.
            if (m.startsWith(code + " ")) m = m.substring(String.valueOf(code).length()).strip();
            if (m.length() > 160) m = m.substring(0, 160) + "...";
            return (refused() ? "REFUSED(" : "FAILED(") + code + (m.isEmpty() ? "" : " " + m) + ")";
        }
    }

    /** Post {@code event} (ROUTED / DECIDED) for {@code decisionId} on {@code reference}. Never throws. */
    @SuppressWarnings("unchecked")
    public LifecycleOutcome post(String reference, String event, Long decisionId) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("event", event);
        body.put("decisionId", decisionId);
        try {
            var resp = origination.post().uri("/api/applications/{ref}/lifecycle", reference)
                    .header("X-Actor", SERVICE_PRINCIPAL)
                    .body(body)
                    .retrieve().toEntity(Map.class);
            Map<String, Object> answer = resp.getBody() == null ? Map.of() : (Map<String, Object>) resp.getBody();
            return new LifecycleOutcome(true, resp.getStatusCode().value(), str(answer.get("outcome")),
                    str(answer.get("from")), str(answer.get("to")), null);
        } catch (RestClientResponseException e) {
            String why = UpstreamErrors.reason("origination-service", e);
            log.warn("origination lifecycle {} decision #{} for {} refused: {}", event, decisionId, reference, why);
            return new LifecycleOutcome(false, e.getStatusCode().value(), null, null, null, why);
        } catch (Exception e) {
            String timedOut = timeoutReason(e, connectTimeoutMs, readTimeoutMs);
            String why = timedOut != null ? timedOut : UpstreamErrors.reason("origination-service", e);
            log.warn("origination lifecycle {} decision #{} for {} failed: {}", event, decisionId, reference, why);
            return new LifecycleOutcome(false, 0, null, null, null, "origination-service " + why);
        }
    }


    /**
     * A bounded call that ran out of time, in human words ({@code "did not answer within 10000 ms"}), or null
     * when {@code e} is not a timeout. {@code UpstreamErrors.reason} words every transport failure as
     * "not reachable", which misstates an upstream that accepted the connection and then never answered.
     */
    public static String timeoutReason(Throwable e, long connectMs, long readMs) {
        for (Throwable t = e; t != null; t = t.getCause() == t ? null : t.getCause()) {
            if (t instanceof java.net.http.HttpConnectTimeoutException) {
                return "did not accept a connection within " + connectMs + " ms";
            }
            String m = String.valueOf(t.getMessage()).toLowerCase(java.util.Locale.ROOT);
            if (t instanceof java.net.http.HttpTimeoutException || t instanceof java.net.SocketTimeoutException
                    || t instanceof java.util.concurrent.CancellationException
                    || t instanceof java.util.concurrent.TimeoutException
                    || m.contains("request cancelled") || m.contains("timed out")) {
                return "did not answer within " + readMs + " ms";
            }
        }
        return null;
    }

    private static String str(Object o) {
        return o == null ? null : String.valueOf(o);
    }
}
