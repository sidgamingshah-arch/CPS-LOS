package com.helix.risk.client;

import com.helix.common.web.UpstreamErrors;
import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.net.ConnectException;
import java.net.http.HttpClient;
import java.net.http.HttpConnectTimeoutException;
import java.net.http.HttpTimeoutException;
import java.time.Duration;
import java.util.Map;

/**
 * Server-to-server client for the Auto-scoring module (CPS's rating-answers module, port 8093).
 *
 * <p>risk-service calls the module directly with the deal's own documents, never through the browser
 * (the CPS gateway refuses {@code /autoscoring/api/cps/**}): an answer a human adopts must be an answer
 * the module gave on the deal's documents, not on a package a browser assembled.</p>
 *
 * <p>The module's X-Actor is CPS's SERVICE principal, {@value #SERVICE_PRINCIPAL}. The named human who
 * asked travels inside the package as {@code requested_by} and is recorded on the module's trail;
 * CPS's own trail keeps the named human as always. No role header is sent, so the module applies its
 * default (analyst) role.</p>
 *
 * <p>Failure is loud, never silent, and never invented: a transport failure, a timeout and a refusal
 * are three different exceptions, and each message names the built-in heuristic as the labelled
 * offline fallback. The CALLER decides what the fallback does with it (it is recorded on the run and
 * on an AUTOSCORING_UNAVAILABLE event; {@code /model/suggest} still answers).</p>
 */
@Component
public class AutoscoringClient {

    private static final Logger log = LoggerFactory.getLogger(AutoscoringClient.class);

    /** The principal the module records for every CPS call; it passes the module's actor rule. */
    public static final String SERVICE_PRINCIPAL = "cps-risk-service";
    public static final String FALLBACK_HINT = "The built-in heuristic recommender is the labelled offline "
            + "fallback: its recommendations are marked BUILT_IN and stamped SYSTEM / modelCall=false.";

    private final RestClient http;
    private final RestClient healthHttp;
    private final ObjectMapper json;
    private final String baseUrl;
    private final int readTimeoutSeconds;

    public AutoscoringClient(@Value("${helix.autoscoring.base-url:http://localhost:8093}") String baseUrl,
                             @Value("${helix.autoscoring.read-timeout-seconds:180}") int readTimeoutSeconds,
                             ObjectMapper json) {
        // HTTP/1.1 pinned: the JDK client otherwise offers an h2c upgrade on a plain http POST, which a
        // small stdlib server can answer as an invalid request. Connect is short so a stopped module
        // fails fast; read is long because with a live model the module makes one call per question.
        this.http = RestClient.builder().requestFactory(factory(readTimeoutSeconds)).baseUrl(baseUrl).build();
        this.healthHttp = RestClient.builder().requestFactory(factory(3)).baseUrl(baseUrl).build();
        this.json = json;
        this.baseUrl = baseUrl;
        this.readTimeoutSeconds = readTimeoutSeconds;
    }

    private static JdkClientHttpRequestFactory factory(int readSeconds) {
        JdkClientHttpRequestFactory f = new JdkClientHttpRequestFactory(HttpClient.newBuilder()
                .version(HttpClient.Version.HTTP_1_1)
                .connectTimeout(Duration.ofSeconds(3)).build());
        f.setReadTimeout(Duration.ofSeconds(readSeconds));
        return f;
    }

    /**
     * What the module says about itself. Never throws.
     *
     * @param up                whether it answered its health check at all
     * @param embedded          whether it runs in CPS embedded mode (only then does it trust X-Actor)
     * @param answersEndpoint   the CPS answers route it advertises, or null (an older module)
     * @param assessmentClient  the assessment client it has wired, or null (no provider: it would 501)
     * @param clientCallsAModel whether that client reaches a model at all, or null when not reported
     */
    public record Health(boolean up, boolean embedded, String answersEndpoint, String assessmentClient,
                         Boolean clientCallsAModel) { }

    public Health health() {
        try {
            String raw = healthHttp.get().uri("/api/health").retrieve().body(String.class);
            Map<String, Object> body = raw == null || raw.isBlank() ? Map.of()
                    : json.readValue(raw, new TypeReference<Map<String, Object>>() { });
            if (!(body.get("cps_embedded") instanceof Map<?, ?> cps)) {
                return new Health(true, false, null, null, null);
            }
            Object client = cps.get("assessment_client");
            Object calls = cps.get("assessment_calls_a_model");
            Object endpoint = cps.get("answers_endpoint");
            return new Health(true, true, endpoint == null ? null : String.valueOf(endpoint),
                    client == null ? null : String.valueOf(client),
                    calls instanceof Boolean b ? b : null);
        } catch (Exception e) {
            return new Health(false, false, null, null, null);
        }
    }

    public String baseUrl() {
        return baseUrl;
    }

    /** The module could not be reached (connection refused, connect timeout, DNS, ...). */
    public static class ModuleUnreachable extends ApiException {
        public ModuleUnreachable(String message) {
            super(HttpStatus.BAD_GATEWAY, message);
        }
    }

    /** The module was reached but did not answer within the read timeout. */
    public static class ModuleTimeout extends ApiException {
        public ModuleTimeout(String message) {
            super(HttpStatus.GATEWAY_TIMEOUT, message);
        }
    }

    /** The module answered with a refusal, or with a body CPS cannot read. */
    public static class ModuleRefused extends ApiException {
        private final int moduleStatus;
        private final String moduleCode;

        public ModuleRefused(int moduleStatus, String moduleCode, String message) {
            super(moduleStatus >= 400 && moduleStatus < 500 ? HttpStatus.valueOf(moduleStatus)
                    : HttpStatus.BAD_GATEWAY, message);
            this.moduleStatus = moduleStatus;
            this.moduleCode = moduleCode;
        }

        public int moduleStatus() { return moduleStatus; }

        public String moduleCode() { return moduleCode; }
    }

    /** POST /api/cps/answers with the package. Returns the module's answer body. */
    public Map<String, Object> answers(Map<String, Object> pkg) {
        String body;
        try {
            body = json.writeValueAsString(pkg);
        } catch (Exception e) {
            throw new ModuleRefused(0, "unserialisable", "CPS could not serialise the package: " + e.getMessage());
        }
        String raw;
        try {
            raw = http.post().uri("/api/cps/answers")
                    .header("X-Actor", SERVICE_PRINCIPAL)
                    .contentType(MediaType.APPLICATION_JSON)
                    .body(body)
                    .retrieve().body(String.class);
        } catch (RestClientResponseException e) {
            int code = e.getStatusCode().value();
            String moduleCode = null;
            String message = e.getResponseBodyAsString();
            try {
                Map<String, Object> err = json.readValue(message, new TypeReference<Map<String, Object>>() { });
                if (err.get("error") instanceof Map<?, ?> m) {
                    moduleCode = m.get("code") == null ? null : String.valueOf(m.get("code"));
                    message = m.get("message") == null ? message : String.valueOf(m.get("message"));
                }
            } catch (Exception ignored) {
                // a non-JSON refusal is reported verbatim
            }
            throw new ModuleRefused(code, moduleCode, "Auto-scoring refused the answers request (" + code
                    + (moduleCode == null ? "" : " " + moduleCode) + "): " + clip(message) + " " + FALLBACK_HINT);
        } catch (Exception e) {
            if (isTimeout(e)) {
                log.warn("Auto-scoring at {} did not answer within {}s: {}", baseUrl, readTimeoutSeconds, e.toString());
                throw new ModuleTimeout("Auto-scoring did not answer within " + readTimeoutSeconds
                        + "s; a later suggest replays its result once the module has finished. " + FALLBACK_HINT);
            }
            log.warn("Auto-scoring unreachable at {}: {}", baseUrl, e.toString());
            throw new ModuleUnreachable("Auto-scoring is not reachable (could not answer the case). " + FALLBACK_HINT);
        }
        try {
            return raw == null || raw.isBlank() ? Map.of()
                    : json.readValue(raw, new TypeReference<Map<String, Object>>() { });
        } catch (Exception e) {
            throw new ModuleRefused(502, "unreadable", "Auto-scoring returned an unreadable answer: "
                    + clip(UpstreamErrors.reason(e)) + " " + FALLBACK_HINT);
        }
    }

    /** A read timeout, as opposed to a connect failure (HttpConnectTimeoutException is a subclass). */
    private static boolean isTimeout(Throwable e) {
        for (Throwable t = e; t != null; t = t.getCause()) {
            if (t instanceof HttpConnectTimeoutException || t instanceof ConnectException) return false;
            if (t instanceof HttpTimeoutException) return true;
            if (t instanceof java.net.SocketTimeoutException) return true;
        }
        return false;
    }

    private static String clip(String s) {
        if (s == null) return "";
        return s.length() <= 240 ? s : s.substring(0, 239) + "…";
    }
}
