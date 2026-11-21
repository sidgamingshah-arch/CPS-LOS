package com.helix.risk.client;

import com.helix.common.web.UpstreamErrors;
import com.helix.common.web.ApiException;
import com.helix.risk.dto.CalibrationDtos.RulePackView;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;
import org.springframework.web.client.RestClientResponseException;

import java.net.http.HttpClient;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.function.Supplier;

/**
 * STRICT reads of config-service rule packs, for the calibration pins and the impact preview.
 *
 * <p>Unlike {@link ConfigClient} — which feeds the live figure path and therefore degrades to the
 * conservative built-in packs on any error — this client NEVER falls back. A pinned-pack read that
 * silently returned the built-in table would remap a rating through a calibration it was not rated
 * under, and a preview built on a fallback would compare a candidate against nothing real. So:
 * an unknown pack is a 404 ({@link ApiException#notFound}), anything else that goes wrong is a 502
 * naming what could not be read.</p>
 *
 * <p>Never called while a database transaction is open (SQLite, one-connection pool): callers read
 * here first, then open a short transaction.</p>
 */
@Component
public class RulePackReadClient {

    private static final Logger log = LoggerFactory.getLogger(RulePackReadClient.class);

    private final RestClient http;

    public RulePackReadClient(@Value("${helix.config-service.base-url}") String baseUrl) {
        JdkClientHttpRequestFactory factory = new JdkClientHttpRequestFactory(
                HttpClient.newBuilder()
                        // HTTP/1.1 pinned, as on every server-to-server client in CPS: the JDK default
                        // offers an h2c upgrade on plain http, which not every peer answers sanely.
                        .version(HttpClient.Version.HTTP_1_1)
                        .connectTimeout(Duration.ofSeconds(3)).build());
        factory.setReadTimeout(Duration.ofSeconds(10));
        this.http = RestClient.builder().requestFactory(factory).baseUrl(baseUrl).build();
    }

    /** {@code GET /api/rulepacks/{id}} — any version, active or not. */
    public RulePackView byId(long id) {
        return read("rule pack #" + id, () -> http.get().uri("/api/rulepacks/{id}", id)
                .retrieve().body(RulePackView.class));
    }

    /** {@code GET /api/rulepacks/history} — every version of a line (drafts included), newest first. */
    public List<RulePackView> history(String jurisdiction, String type) {
        List<RulePackView> out = read(type + " history for " + jurisdiction, () -> http.get()
                .uri(u -> u.path("/api/rulepacks/history")
                        .queryParam("jurisdiction", jurisdiction).queryParam("type", type).build())
                .retrieve().body(new ParameterizedTypeReference<List<RulePackView>>() { }));
        return out == null ? List.of() : out;
    }

    /** {@code GET /api/rulepacks?jurisdiction&type} — the EFFECTIVE pack; 404 when none is active. */
    public RulePackView active(String jurisdiction, String type) {
        return read("active " + type + " for " + jurisdiction, () -> http.get()
                .uri(u -> u.path("/api/rulepacks")
                        .queryParam("jurisdiction", jurisdiction).queryParam("type", type).build())
                .retrieve().body(RulePackView.class));
    }

    /**
     * {@code GET /api/rulepacks/lookup?code&version} where config-service serves it (additive route
     * of the config half). Empty when the route is absent or knows no such pack — the caller then
     * falls back to walking the jurisdictions' histories, which every config-service version serves.
     * A 409 (two rows carry the same code+version) is passed through.
     */
    public Optional<RulePackView> lookup(String code, int version) {
        try {
            return Optional.ofNullable(http.get()
                    .uri(u -> u.path("/api/rulepacks/lookup")
                            .queryParam("code", code).queryParam("version", version).build())
                    .retrieve().body(RulePackView.class));
        } catch (HttpClientErrorException.Conflict e) {
            UpstreamErrors.Refusal r = UpstreamErrors.refusal("config-service", e);
            throw ApiException.conflict("config-service: " + (r.message() != null ? r.message() : r.text()));
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().is4xxClientError()) {
                return Optional.empty();
            }
            throw unreachable("rule pack " + code + " v" + version, e);
        } catch (RestClientException e) {
            throw unreachable("rule pack " + code + " v" + version, e);
        }
    }

    /** The codes of the ACTIVE jurisdiction profiles. */
    public List<String> jurisdictions() {
        List<Map<String, Object>> rows = read("jurisdictions", () -> http.get().uri("/api/jurisdictions")
                .retrieve().body(new ParameterizedTypeReference<List<Map<String, Object>>>() { }));
        List<String> out = new ArrayList<>();
        if (rows != null) {
            for (Map<String, Object> r : rows) {
                Object code = r.get("code");
                if (code != null && !Boolean.FALSE.equals(r.get("active"))) {
                    out.add(String.valueOf(code));
                }
            }
        }
        return out;
    }

    private <T> T read(String what, Supplier<T> call) {
        try {
            return call.get();
        } catch (HttpClientErrorException.NotFound e) {
            throw ApiException.notFound("config-service has no " + what);
        } catch (RestClientException e) {
            throw unreachable(what, e);
        }
    }

    private static ApiException unreachable(String what, Exception e) {
        log.warn("config-service read failed for {}: {}", what, e.toString());
        return new ApiException(HttpStatus.BAD_GATEWAY,
                "config-service unreachable: could not read " + what + " (" + UpstreamErrors.reason(e) + ")");
    }
}
