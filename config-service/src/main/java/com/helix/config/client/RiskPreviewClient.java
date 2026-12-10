package com.helix.config.client;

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

/**
 * Reads risk-service's Calibration Impact Preview for a RATING_PD_MAP version
 * ({@code GET /api/risk/calibration/preview?packCode=&version=}, built by the risk half of step 3b).
 *
 * <p>The preview is read-only on risk-service's side, and config-service only needs to know two
 * things about it: that risk answered 200 with a JSON object, and what exactly the acknowledger saw
 * (its sha256 is stored with the acknowledgement). The body is therefore returned RAW.</p>
 *
 * <p>NEVER called inside a config-service transaction. The preview reads the draft back from
 * config-service ({@code GET /api/rulepacks/lookup}); holding the single SQLite connection across
 * that call would deadlock until the read timeout.</p>
 */
@Component
public class RiskPreviewClient {

    private static final Logger log = LoggerFactory.getLogger(RiskPreviewClient.class);

    private final RestClient http;
    private final String baseUrl;

    public RiskPreviewClient(@Value("${helix.risk-service.base-url:http://localhost:8084}") String baseUrl) {
        JdkClientHttpRequestFactory factory = new JdkClientHttpRequestFactory(
                HttpClient.newBuilder()
                        .version(HttpClient.Version.HTTP_1_1)
                        .connectTimeout(Duration.ofSeconds(3)).build());
        // The preview walks the jurisdiction's book; generous, but bounded.
        factory.setReadTimeout(Duration.ofSeconds(20));
        this.http = RestClient.builder().requestFactory(factory).baseUrl(baseUrl).build();
        this.baseUrl = baseUrl;
    }

    public String baseUrl() {
        return baseUrl;
    }

    /** The preview body, verbatim. 409 when risk has none / refuses, 502 when risk is down. */
    public String preview(String packCode, int version, String actor) {
        try {
            String body = http.get()
                    .uri(u -> u.path("/api/risk/calibration/preview")
                            .queryParam("packCode", packCode).queryParam("version", version).build())
                    .header("X-Actor", actor)
                    .retrieve().body(String.class);
            return body == null ? "" : body;
        } catch (RestClientResponseException e) {
            int code = e.getStatusCode().value();
            if (code == 404) {
                UpstreamErrors.Refusal r = UpstreamErrors.refusal("risk-service", e);
                throw ApiException.conflict("risk-service has no Calibration Impact Preview for " + packCode
                        + " v" + version + (r.message() == null ? "" : ": " + r.message()));
            }
            if (code < 500) {
                // risk-service's own message and code, never its raw body (logged at WARN by UpstreamErrors).
                throw ApiException.conflict("risk-service refused the preview "
                        + UpstreamErrors.refusal("risk-service", e).suffix());
            }
            throw unreachable(packCode, version, e);
        } catch (Exception e) {
            throw unreachable(packCode, version, e);
        }
    }

    private ApiException unreachable(String packCode, int version, Exception e) {
        log.warn("risk-service preview unavailable at {} for {} v{}: {}", baseUrl, packCode, version, e.toString());
        return new ApiException(HttpStatus.BAD_GATEWAY, "risk-service is not reachable, so the Calibration "
                + "Impact Preview could not be recorded. A model-risk sign-off of a RATING_PD_MAP needs it, so "
                + "that sign-off stays blocked; nothing else is affected.");
    }
}
