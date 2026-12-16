package com.helix.decision.client;

import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.time.Duration;
import java.util.List;
import java.util.Map;

/**
 * limit-service's exposure-norm evaluation (B4, {@code POST /api/limits/norms/evaluate}) — read-only, deterministic.
 *
 * <p><b>STRICT, like the DOA_MATRIX read it sits beside.</b> Routing sets the authority a deal is decided at, and a
 * norm breach lifts that authority, so the evaluation is never replaced by a fallback: limit-service's own refusal
 * (409 — no governed EXPOSURE_LIMITS pack, a malformed pack, a currency its FX table cannot quote) is a 409 quoting
 * it, and anything that is not an answer (unreachable, a timeout, a 5xx, a 404 from a limit-service that has no
 * evaluation, an unreadable body) is a 502 naming limit-service. The caller has written nothing yet, so nothing is
 * routed. BOUNDED (connect 3 s / read 10 s by default): routing holds the route lock while it waits.</p>
 */
@Component
public class ExposureNormClient {

    private static final Logger log = LoggerFactory.getLogger(ExposureNormClient.class);

    public static final String SOURCE = "limit-service POST /api/limits/norms/evaluate";

    private final RestClient client;

    public ExposureNormClient(@Value("${helix.limit-service.base-url}") String baseUrl,
                              @Value("${helix.decision.exposure-norms.connect-timeout-ms:3000}") int connectMs,
                              @Value("${helix.decision.exposure-norms.read-timeout-ms:10000}") int readMs) {
        SimpleClientHttpRequestFactory rf = new SimpleClientHttpRequestFactory();
        rf.setConnectTimeout(Duration.ofMillis(connectMs));
        rf.setReadTimeout(Duration.ofMillis(readMs));
        this.client = RestClient.builder().baseUrl(baseUrl).requestFactory(rf).build();
    }

    /**
     * @param what what is being refused when the evaluation cannot be had, e.g. "cannot route HLX-1" — the refusal
     *             text reads "{what}: ... nothing was recorded"
     */
    @SuppressWarnings("unchecked")
    public Map<String, Object> evaluate(Map<String, Object> body, String what) {
        Map<String, Object> out;
        try {
            out = client.post().uri("/api/limits/norms/evaluate").body(body).retrieve().body(Map.class);
        } catch (RestClientResponseException r) {
            int code = r.getStatusCode().value();
            UpstreamErrors.Refusal refusal = UpstreamErrors.refusal("limit-service", r);
            if (code == 409) {
                throw ApiException.conflict("EXPOSURE_NORMS_REFUSED: " + what + " — limit-service refused to evaluate"
                        + " the exposure norms: " + refusal.text() + "; nothing was recorded");
            }
            log.warn("limit-service answered {} to the exposure-norm evaluation ({})", code, what);
            throw new ApiException(HttpStatus.BAD_GATEWAY, "EXPOSURE_NORMS_UNAVAILABLE: " + what + " — limit-service"
                    + " could not evaluate the exposure norms (" + refusal.text() + "); nothing was recorded");
        } catch (Exception e) {
            log.warn("limit-service exposure-norm evaluation unavailable ({}): {}", what, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY, "EXPOSURE_NORMS_UNAVAILABLE: " + what + " — limit-service"
                    + " could not be read for the exposure norms (" + UpstreamErrors.reason("limit-service", e)
                    + "); nothing was recorded");
        }
        if (out == null || !(out.get("norms") instanceof List<?>)) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "EXPOSURE_NORMS_UNAVAILABLE: " + what + " — limit-service"
                    + " answered the exposure-norm evaluation with no norms; nothing was recorded");
        }
        return out;
    }
}
