package com.helix.config.client;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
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
import java.util.Map;

/**
 * Theme Q (Q5): reads portfolio-service's Staging Impact Preview of a candidate NPA_STAGING version
 * ({@code GET /api/provisioning/staging/preview}) so the model-risk signer's acknowledgement stores the sha256 of the
 * preview config itself read. A preview capped short of the book ({@code truncated: true}) is not complete evidence:
 * 409 {@code PREVIEW_TRUNCATED}, nothing recorded. A refusal is 409; portfolio-service down is 502.
 *
 * <p>The base-url has a default ({@code PORTFOLIO_SERVICE_URL}, else localhost:8086): config's {@code application.yml}
 * holds no portfolio URL and run-all.sh sets none, so a placeholder without one would stop config-service booting.
 * NEVER called inside a config-service transaction: the preview reads the candidate back from config's lookup.</p>
 */
@Component
public class StagingPreviewClient {

    private static final Logger log = LoggerFactory.getLogger(StagingPreviewClient.class);

    private final RestClient http;
    private final String baseUrl;
    private final ObjectMapper json = new ObjectMapper();

    public StagingPreviewClient(@Value("${helix.staging-preview.base-url:${PORTFOLIO_SERVICE_URL:http://localhost:8086}}") String baseUrl) {
        this.http = HelixRestClients.named("config.staging-preview")
                .jdk(b -> b.version(HttpClient.Version.HTTP_1_1))
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(60))
                .why("the staging impact preview computes up to 500 booked exposures twice, each with one bounded restructure read")
                .build(baseUrl);
        this.baseUrl = baseUrl;
    }

    public String preview(String packCode, int version, String actor) {
        String body;
        try {
            body = http.get()
                    .uri(u -> u.path("/api/provisioning/staging/preview")
                            .queryParam("packCode", packCode).queryParam("version", version).build())
                    .header("X-Actor", actor)
                    .retrieve().body(String.class);
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() < 500) {
                throw ApiException.conflict("portfolio-service refused the staging impact preview for " + packCode
                        + " v" + version + UpstreamErrors.refusal("portfolio-service", e).suffix());
            }
            throw unreachable(packCode, version, e);
        } catch (Exception e) {
            throw unreachable(packCode, version, e);
        }
        body = body == null ? "" : body;
        Map<String, Object> parsed = null;
        try {
            parsed = json.readValue(body, new TypeReference<Map<String, Object>>() { });
        } catch (Exception ignored) {
            // left to the caller, which refuses a body that is not a JSON object (502)
        }
        if (parsed != null && Boolean.TRUE.equals(parsed.get("truncated"))) {
            throw ApiException.conflict("PREVIEW_TRUNCATED: the staging impact preview of " + packCode + " v" + version
                    + " evaluated " + parsed.get("exposuresEvaluated") + " of " + parsed.get("exposuresInScope")
                    + " booked exposures (its cap), so it is incomplete and nothing was recorded.");
        }
        if (parsed != null && !Boolean.FALSE.equals(parsed.get("incomplete"))) {
            // an outage during the preview (or a preview that does not state its completeness) is not evidence of
            // a complete comparison, so it is never recorded as the signer's ack
            throw ApiException.conflict("PREVIEW_INCOMPLETE: the staging impact preview of " + packCode + " v"
                    + version + " could not read every input it compares (" + outageText(parsed.get("upstreamOutages"))
                    + "), so it is incomplete and nothing was recorded. Retry once the source is reachable.");
        }
        return body;
    }

    private static String outageText(Object outages) {
        if (!(outages instanceof java.util.List<?> l) || l.isEmpty()) return "its completeness was not stated";
        Object first = l.get(0);
        String reason = first instanceof Map<?, ?> m ? String.valueOf(m.get("reason")) : String.valueOf(first);
        return l.size() + (l.size() == 1 ? " read failed" : " reads failed") + "; the first: " + reason;
    }

    private ApiException unreachable(String packCode, int version, Exception e) {
        log.warn("portfolio-service staging preview unavailable at {} for {} v{}: {}", baseUrl, packCode, version,
                e.toString());
        return new ApiException(HttpStatus.BAD_GATEWAY, "portfolio-service is not reachable, so the staging impact "
                + "preview could not be recorded. A model-risk sign-off of an NPA_STAGING pack needs it, so that "
                + "sign-off stays blocked; nothing else is affected.");
    }
}
