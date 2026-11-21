package com.helix.decision.client;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.net.http.HttpClient;
import java.time.Duration;
import java.util.Map;
import java.util.function.Supplier;

/**
 * Server-to-server client for the AI CAM module (CPS's credit-memo narrative drafter, gateway :8092).
 *
 * <p>decision-service calls the module directly, never through the browser, so the figures package
 * AI CAM drafts around is the package CPS assembled from its figures of record. Every call carries the
 * acting human's {@code X-Actor}; no role header is sent, so the module applies its default (analyst)
 * role. The module own-scopes analysts, so reads of a run or memo carry the requester's name.</p>
 *
 * <p>Failure is loud, never silent: an unreachable module is a 502 whose message names the built-in
 * drafter as the labelled offline fallback. Nothing here invents narrative when the module is down.</p>
 */
@Component
public class AiCamClient {

    private static final Logger log = LoggerFactory.getLogger(AiCamClient.class);
    public static final String FALLBACK_HINT = "Use the built-in drafter, the offline fallback: POST "
            + "/api/aicam/applications/{ref}/fallback-drafts composes each narrative slot deterministically "
            + "from CPS's figures (no model is called), labelled as the fallback.";

    private final RestClient http;
    private final RestClient probe;
    private final ObjectMapper json;
    private final String baseUrl;

    public AiCamClient(@Value("${helix.aicam.base-url:http://localhost:8092}") String baseUrl,
                       @Value("${helix.aicam.read-timeout-seconds:60}") int readTimeoutSeconds,
                       ObjectMapper json) {
        this.http = RestClient.builder().requestFactory(factory(readTimeoutSeconds)).baseUrl(baseUrl).build();
        this.probe = RestClient.builder().requestFactory(factory(5)).baseUrl(baseUrl).build();
        this.json = json;
        this.baseUrl = baseUrl;
    }

    private static JdkClientHttpRequestFactory factory(int readSeconds) {
        JdkClientHttpRequestFactory f = new JdkClientHttpRequestFactory(
                HttpClient.newBuilder()
                        // HTTP/1.1, not the JDK default: the JDK client offers an h2c upgrade on a plain
                        // http POST, which the module's server (uvicorn) answers "Invalid HTTP request".
                        .version(HttpClient.Version.HTTP_1_1)
                        .connectTimeout(Duration.ofSeconds(3)).build());
        f.setReadTimeout(Duration.ofSeconds(readSeconds));
        return f;
    }

    public String baseUrl() {
        return baseUrl;
    }

    /** True when the module's gateway answers its health check with status ok. Never throws. */
    public boolean available() {
        try {
            String raw = probe.get().uri("/health").retrieve().body(String.class);
            Map<String, Object> body = raw == null ? Map.of()
                    : json.readValue(raw, new TypeReference<Map<String, Object>>() { });
            return "ok".equals(String.valueOf(body.get("status")));
        } catch (Exception e) {
            return false;
        }
    }

    public Map<String, Object> resolveTemplate(String key, String actor) {
        return call("resolve template " + key, () -> http.get()
                .uri("/api/masters/resolve/template/{k}", key)
                .header("X-Actor", actor).retrieve().body(String.class));
    }

    public Map<String, Object> createCase(Map<String, Object> body, String actor) {
        return call("create the memo case", () -> http.post().uri("/api/cases")
                .header("X-Actor", actor).contentType(MediaType.APPLICATION_JSON)
                .body(body).retrieve().body(String.class));
    }

    public Map<String, Object> startRun(Map<String, Object> body, String actor) {
        return call("start the memo run", () -> http.post().uri("/api/runs")
                .header("X-Actor", actor).contentType(MediaType.APPLICATION_JSON)
                .body(body).retrieve().body(String.class));
    }

    public Map<String, Object> run(String id, String actor) {
        return call("read run " + id, () -> http.get().uri("/api/runs/{id}", id)
                .header("X-Actor", actor).retrieve().body(String.class));
    }

    public Map<String, Object> cam(String id, String actor) {
        return call("read memo " + id, () -> http.get().uri("/api/cams/{id}", id)
                .header("X-Actor", actor).retrieve().body(String.class));
    }

    /** Best-effort cancel; returns whether the module accepted it. Never throws. */
    public boolean cancelRun(String id, String actor) {
        try {
            http.post().uri("/api/runs/{id}/cancel", id).header("X-Actor", actor)
                    .retrieve().toBodilessEntity();
            return true;
        } catch (Exception e) {
            log.warn("AI CAM cancel of run {} as {} not accepted: {}", id, actor, e.toString());
            return false;
        }
    }

    private Map<String, Object> call(String what, Supplier<String> request) {
        String raw;
        try {
            raw = request.get();
        } catch (RestClientResponseException e) {
            int code = e.getStatusCode().value();
            // A 401/403 from the module is a refusal of CPS's identity, not a CPS gate: mapped to 502 so
            // it can never be mistaken for CPS's own SoD / governance 403s.
            HttpStatus status = code >= 500 || code == 401 || code == 403
                    ? HttpStatus.BAD_GATEWAY : HttpStatus.valueOf(code);
            String prefix = code == 401 || code == 403 ? "AI CAM refused CPS's identity to " : "AI CAM refused to ";
            // The module's own message and code, never its raw body (logged at WARN by UpstreamErrors).
            throw new ApiException(status, prefix + what + " " + UpstreamErrors.refusal("AI CAM", e).suffix());
        } catch (Exception e) {
            throw unreachable(what, e);
        }
        try {
            return raw == null || raw.isBlank() ? Map.of()
                    : json.readValue(raw, new TypeReference<Map<String, Object>>() { });
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "AI CAM returned an unreadable answer to '"
                    + what + "': " + UpstreamErrors.reason("AI CAM", e));
        }
    }

    private ApiException unreachable(String what, Exception e) {
        log.warn("AI CAM module unreachable at {} (could not {}): {}", baseUrl, what, e.toString());
        return new ApiException(HttpStatus.BAD_GATEWAY,
                "AI CAM is not reachable (could not " + what + "). " + FALLBACK_HINT);
    }
}
