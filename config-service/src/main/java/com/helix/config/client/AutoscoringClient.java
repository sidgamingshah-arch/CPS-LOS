package com.helix.config.client;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.net.http.HttpClient;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;

/**
 * Server-to-server, READ-ONLY client for the Auto-scoring module (CPS's rating-model workbench,
 * {@code modules/autoscoring}, port 8093).
 *
 * <p>config-service pulls a PUBLISHED model revision's grade-to-PD calibration package itself, never
 * through the browser, so the PDs a human imports are the PDs the module published: a browser could
 * post any number it liked, and the import would then be a named human vouching for a calibration
 * nobody authored. Every call carries the acting CPS human's {@code X-Actor}; no role header is ever
 * sent, so the module applies its default (analyst) role — CPS never asserts Auto-scoring's approver
 * role, and nothing here can publish there ((h)#19).</p>
 *
 * <p>Failure is loud, never silent: an unreachable module is a 502 whose message says the
 * jurisdiction's active RATING_PD_MAP stays in force and names the hand-authored path as the offline
 * fallback. Nothing here invents a package when the module is down.</p>
 *
 * <p>Never called inside a database transaction: config-service runs SQLite on a one-connection
 * pool, and an HTTP wait while holding it would stall every other request.</p>
 */
@Component
public class AutoscoringClient {

    private static final Logger log = LoggerFactory.getLogger(AutoscoringClient.class);

    /** The offline path every 502 names. */
    public static final String FALLBACK_HINT = "The jurisdiction's active RATING_PD_MAP stays in force. "
            + "The offline path is a RATING_PD_MAP draft authored by hand (Rule Packs > Propose new pack "
            + "version), which passes the same PdCalibrationValidator and dual sign-off.";

    /**
     * Route-capability probe target. Sent WITHOUT an X-Actor: the module matches its route table
     * before it authenticates, so a 401 proves the route exists (and records no principal), while a
     * 404 {@code no_route} proves the module predates it.
     */
    static final String PROBE_PATH = "/api/models/CPS-CAPABILITY-PROBE/config/MCFG-capability-probe/cps-calibration";

    private final RestClient http;
    private final ObjectMapper json;
    private final String baseUrl;

    public AutoscoringClient(@Value("${helix.autoscoring.base-url:http://localhost:8093}") String baseUrl,
                             ObjectMapper json) {
        JdkClientHttpRequestFactory factory = new JdkClientHttpRequestFactory(
                HttpClient.newBuilder()
                        // HTTP/1.1, not the JDK default: the JDK client offers an h2c upgrade on plain
                        // http, which a stdlib Python server does not speak.
                        .version(HttpClient.Version.HTTP_1_1)
                        .connectTimeout(Duration.ofSeconds(3)).build());
        factory.setReadTimeout(Duration.ofSeconds(15));
        this.http = RestClient.builder().requestFactory(factory).baseUrl(baseUrl).build();
        this.json = json;
        this.baseUrl = baseUrl;
    }

    public String baseUrl() {
        return baseUrl;
    }

    /** True when the module answers its public health check with status ok. Never throws. */
    public boolean available() {
        try {
            String raw = http.get().uri("/api/health").retrieve().body(String.class);
            Map<String, Object> body = parse(raw);
            return "ok".equalsIgnoreCase(String.valueOf(body.get("status")));
        } catch (Exception e) {
            return false;
        }
    }

    /**
     * Whether the module serves the CPS calibration route: TRUE / FALSE when it answered, null when it
     * could not be asked. Sends no X-Actor, so it reads nothing and records no principal.
     */
    public Boolean servesCalibration() {
        try {
            http.get().uri(PROBE_PATH).retrieve().toBodilessEntity();
            return true;   // an unexpected 200 still proves the route is there
        } catch (RestClientResponseException e) {
            int code = e.getStatusCode().value();
            if (code == 404) {
                return !"no_route".equals(errorCode(e.getResponseBodyAsString()));
            }
            // 401 not_authenticated / 403 / 409: the route matched and then refused the anonymous probe.
            return code < 500;
        } catch (Exception e) {
            return null;
        }
    }

    /** {@code GET /api/models} → its {@code models} list. */
    public List<Map<String, Object>> models(String actor) {
        Map<String, Object> body = call("list the models", actor,
                () -> http.get().uri("/api/models").header("X-Actor", actor).retrieve().body(String.class));
        return listOf(body.get("models"));
    }

    /** {@code GET /api/models/{code}/config/history} → its {@code revisions} list (drafts included). */
    public List<Map<String, Object>> history(String modelCode, String actor) {
        Map<String, Object> body = call("read the revision history of " + modelCode, actor,
                () -> http.get().uri("/api/models/{code}/config/history", modelCode)
                        .header("X-Actor", actor).retrieve().body(String.class));
        return listOf(body.get("revisions"));
    }

    /** {@code GET /api/models/{code}/config/{id}/cps-calibration} → the raw calibration package. */
    public Map<String, Object> calibration(String modelCode, String revisionId, String actor) {
        return call("read the calibration package of " + modelCode + " " + revisionId, actor,
                () -> http.get().uri("/api/models/{code}/config/{id}/cps-calibration", modelCode, revisionId)
                        .header("X-Actor", actor).retrieve().body(String.class));
    }

    // ------------------------------------------------------------------ plumbing

    private Map<String, Object> call(String what, String actor, Supplier<String> request) {
        String raw;
        try {
            raw = request.get();
        } catch (RestClientResponseException e) {
            throw refused(what, e);
        } catch (Exception e) {
            throw unreachable(what, e);
        }
        try {
            return parse(raw);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "Auto-scoring returned an unreadable answer when CPS "
                    + "tried to " + what + " (" + UpstreamErrors.reason("Auto-scoring", e) + "); nothing was imported. " + FALLBACK_HINT);
        }
    }

    /** Maps the module's own refusal onto CPS's status vocabulary (see the class comment). */
    private ApiException refused(String what, RestClientResponseException e) {
        int code = e.getStatusCode().value();
        String body = e.getResponseBodyAsString();
        String errCode = errorCode(body);
        String message = errorMessage(body);
        if (code == 404 && "no_route".equals(errCode)) {
            return new ApiException(HttpStatus.BAD_GATEWAY, "Auto-scoring at " + baseUrl + " does not serve the "
                    + "CPS calibration route — the module is older than this CPS build. " + FALLBACK_HINT);
        }
        if (code == 404) {
            return ApiException.notFound("No such Auto-scoring model or revision: " + message);
        }
        if (code == 409 && "not_published".equals(errCode)) {
            return ApiException.conflict("The Auto-scoring revision is not published: " + message
                    + " Only a published Auto-scoring revision can be imported.");
        }
        if (code == 409) {
            return ApiException.conflict("Auto-scoring refused to " + what + " (409 " + errCode + "): " + message);
        }
        if (code == 400 || code == 401 || code == 403) {
            return new ApiException(HttpStatus.BAD_GATEWAY, "Auto-scoring refused CPS's server-side read ("
                    + code + " " + errCode + "): " + message);
        }
        if (code >= 500) {
            return new ApiException(HttpStatus.BAD_GATEWAY, "Auto-scoring failed to " + what + " (" + code
                    + "). " + FALLBACK_HINT);
        }
        return new ApiException(HttpStatus.BAD_GATEWAY, "Auto-scoring answered " + code + " " + errCode
                + " when CPS tried to " + what + ": " + message);
    }

    private ApiException unreachable(String what, Exception e) {
        log.warn("Auto-scoring module unreachable at {} (could not {}): {}", baseUrl, what, e.toString());
        return new ApiException(HttpStatus.BAD_GATEWAY, "Auto-scoring (module at " + baseUrl + ") is not "
                + "reachable, so CPS could not " + what + " and nothing was imported. " + FALLBACK_HINT);
    }

    private Map<String, Object> parse(String raw) throws Exception {
        if (raw == null || raw.isBlank()) return Map.of();
        return json.readValue(raw, new TypeReference<Map<String, Object>>() { });
    }

    /** The module's error shape is {@code {"error":{"code","message","detail"}}}. */
    @SuppressWarnings("unchecked")
    private String errorField(String body, String field) {
        try {
            Map<String, Object> m = parse(body);
            if (m.get("error") instanceof Map<?, ?> err && err.get(field) != null) {
                return String.valueOf(((Map<String, Object>) err).get(field));
            }
        } catch (Exception ignored) {
            // not the module's error shape: the caller falls back to the raw body
        }
        return null;
    }

    private String errorCode(String body) {
        String c = errorField(body, "code");
        return c == null ? "unknown" : c;
    }

    private String errorMessage(String body) {
        // The module's message when it states one; otherwise whatever readable message the body carries
        // (UpstreamErrors), never the raw body itself.
        String m = errorField(body, "message");
        if (m != null) return m;
        String any = UpstreamErrors.messageOf(body);
        return any == null ? "(the module gave no message)" : any;
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> listOf(Object o) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (o instanceof List<?> l) {
            for (Object e : l) {
                if (e instanceof Map<?, ?> m) out.add((Map<String, Object>) m);
            }
        }
        return out;
    }
}
