package com.helix.config.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.net.http.HttpClient;
import java.time.Duration;

/**
 * Reads decision-service's automated-decision impact preview for an AUTO_DECISION_POLICY version
 * ({@code GET /api/auto-decision/preview?packCode=&version=}, H.6). The preview runs the candidate
 * pack over the decision memory and writes nothing; config-service stores only the sha256 of what the
 * acknowledger saw, so the body is returned RAW.
 *
 * <p>NEVER called inside a config-service transaction: the preview reads the draft back from
 * config-service ({@code GET /api/rulepacks/lookup}).</p>
 */
@Component
public class DecisionPreviewClient {

    private static final Logger log = LoggerFactory.getLogger(DecisionPreviewClient.class);

    private final RestClient http;
    private final String baseUrl;

    public DecisionPreviewClient(@Value("${helix.decision-preview.base-url:${DECISION_SERVICE_URL:http://localhost:8085}}") String baseUrl) {
        this.http = HelixRestClients.named("config.decision-preview")
                .jdk(b -> b.version(HttpClient.Version.HTTP_1_1))
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(30))
                .why("the automated-decision impact preview re-evaluates the decision memory and reads later performance")
                .build(baseUrl);
        this.baseUrl = baseUrl;
    }

    public String baseUrl() {
        return baseUrl;
    }

    /** The preview body, verbatim. 409 when decision-service refuses, 502 when it is down. */
    public String preview(String packCode, int version, String actor) {
        try {
            String body = http.get()
                    .uri(u -> u.path("/api/auto-decision/preview")
                            .queryParam("packCode", packCode).queryParam("version", version).build())
                    .header("X-Actor", actor)
                    .retrieve().body(String.class);
            return body == null ? "" : body;
        } catch (RestClientResponseException e) {
            int code = e.getStatusCode().value();
            if (code < 500) {
                throw ApiException.conflict("decision-service refused the automated-decision impact preview for "
                        + packCode + " v" + version + UpstreamErrors.refusal("decision-service", e).suffix());
            }
            throw unreachable(packCode, version, e);
        } catch (Exception e) {
            throw unreachable(packCode, version, e);
        }
    }

    private ApiException unreachable(String packCode, int version, Exception e) {
        log.warn("decision-service preview unavailable at {} for {} v{}: {}", baseUrl, packCode, version, e.toString());
        return new ApiException(HttpStatus.BAD_GATEWAY, "decision-service is not reachable, so the automated-decision "
                + "impact preview could not be recorded. A model-risk sign-off of an AUTO_DECISION_POLICY that decides "
                + "anything needs it, so that sign-off stays blocked; nothing else is affected.");
    }
}
