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
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Reads decision-service's automated-decision impact preview for an AUTO_DECISION_POLICY version
 * ({@code GET /api/auto-decision/preview?packCode=&version=}, H.6). The preview runs the candidate
 * pack over the decision memory and writes nothing; config-service stores only the sha256 of what the
 * acknowledger saw, so the body is returned RAW.
 *
 * <p>The read waits up to 100 s: decision-service bounds its run by a time budget (45 s by default,
 * {@code helix.decision.auto-preview.time-budget-seconds}) plus one case's bounded reads (about 33 s), so a run lasts
 * about 78 s at most. <b>Three timeouts move together</b>: that budget, this client's read timeout
 * ({@code helix.http.clients.config.decision-preview.read-timeout}) and the gateway's bound on the plain
 * {@code /config/**} route that serves {@code POST /config/api/rulepacks/{id}/preview-ack} (the global
 * {@code HELIX_GATEWAY_RESPONSE_TIMEOUT}, 120 s). A budget above about 67 s needs this read timeout raised, and a read
 * timeout above 120 s needs the gateway's bound raised (or the ack put on a long config route); decision-service warns
 * at boot when its budget outgrows the 100 s shipped here.</p>
 *
 * <p>A preview the budget cut short ({@code truncated: true}, or any {@code casesNotEvaluated}), or one during which
 * a service stating facts the candidate's rules or scope test did not answer (an {@code upstreamOutages} entry not
 * marked {@code affectsRuleFacts: false}), is not complete evidence: it is refused 409 here, so no acknowledgement of
 * it can be recorded. decision-service marks a portfolio-service outage {@code affectsRuleFacts: false} (it leaves
 * only the later performance not stated, which no rule reads), and a risk-service outage the same when no rule of the
 * candidate tests {@code rating.pd} (the one fact risk-service states there); such a preview is not refused, and the
 * outage stays on the body the signer hashes.</p>
 *
 * <p>NEVER called inside a config-service transaction: the preview reads the draft back from
 * config-service ({@code GET /api/rulepacks/lookup}).</p>
 */
@Component
public class DecisionPreviewClient {

    private static final Logger log = LoggerFactory.getLogger(DecisionPreviewClient.class);

    private final RestClient http;
    private final String baseUrl;
    private final ObjectMapper json = new ObjectMapper();

    public DecisionPreviewClient(@Value("${helix.decision-preview.base-url:${DECISION_SERVICE_URL:http://localhost:8085}}") String baseUrl) {
        this.http = HelixRestClients.named("config.decision-preview")
                .jdk(b -> b.version(HttpClient.Version.HTTP_1_1))
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(100))
                .why("the automated-decision impact preview re-evaluates up to 500 past decisions in a 45 s time budget plus one case's bounded reads")
                .build(baseUrl);
        this.baseUrl = baseUrl;
    }

    public String baseUrl() {
        return baseUrl;
    }

    /**
     * The preview body, verbatim. 409 when decision-service refuses, or when the preview is incomplete (cut short by
     * its time budget, or a service that states rule facts did not answer), so nothing may be recorded; 502 when
     * decision-service is down.
     */
    public String preview(String packCode, int version, String actor) {
        String body;
        try {
            body = http.get()
                    .uri(u -> u.path("/api/auto-decision/preview")
                            .queryParam("packCode", packCode).queryParam("version", version).build())
                    .header("X-Actor", actor)
                    .retrieve().body(String.class);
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
        body = body == null ? "" : body;
        refuseIncomplete(body, packCode, version);
        return body;
    }

    /**
     * A preview whose time budget stopped the run before every selected case was evaluated, or during which a service
     * that states rule facts did not answer, is refused (409): the signer would otherwise acknowledge a matrix that leaves cases or
     * facts out. A body that is not a JSON object is left to the caller, which refuses it (502).
     */
    private void refuseIncomplete(String body, String packCode, int version) {
        Map<String, Object> parsed;
        try {
            parsed = json.readValue(body, new TypeReference<Map<String, Object>>() { });
        } catch (Exception e) {
            return;
        }
        if (parsed == null) return;
        Object notEvaluated = parsed.get("casesNotEvaluated");
        boolean truncated = Boolean.TRUE.equals(parsed.get("truncated"))
                || (notEvaluated instanceof Number n && n.longValue() > 0);
        if (truncated) {
            Object evaluated = parsed.get("casesEvaluated");
            Object selected = parsed.get("casesSelected");
            throw ApiException.conflict("PREVIEW_TRUNCATED: the automated-decision impact preview of " + packCode + " v"
                    + version + " stopped at its time budget after " + (evaluated == null ? "some" : evaluated) + " of "
                    + (selected == null ? "the selected" : selected) + " cases, so it is incomplete and nothing was"
                    + " recorded; run it again when decision-service and the services it reads answer faster.");
        }
        // A service that states rule facts and did not answer during the run left those facts unstated for the later
        // cases (they REFER), so the matrix understates what the candidate would decide: the same incomplete evidence,
        // refused the same way. An outage the preview marks affectsRuleFacts: false (portfolio-service, read only for
        // the later performance no rule reads; risk-service when no rule of the candidate tests rating.pd) leaves the
        // matrix as it is: it stays on the body the signer hashes and is not refused. An entry that does not say is
        // treated as affecting rule facts.
        if (parsed.get("upstreamOutages") instanceof List<?> outages && !outages.isEmpty()) {
            List<String> services = new ArrayList<>();
            boolean affectsRuleFacts = false;
            for (Object o : outages) {
                if (!(o instanceof Map<?, ?> m)) {
                    affectsRuleFacts = true;
                    continue;
                }
                if (Boolean.FALSE.equals(m.get("affectsRuleFacts"))) continue;
                affectsRuleFacts = true;
                if (m.get("service") != null) services.add(String.valueOf(m.get("service")));
            }
            if (!affectsRuleFacts) return;
            throw ApiException.conflict("PREVIEW_INCOMPLETE: the automated-decision impact preview of " + packCode + " v"
                    + version + " could not read " + (services.isEmpty() ? "a service it needs" : String.join(" and ", services))
                    + " during the run, so some of its cases state the rule facts it gives as not stated and nothing was"
                    + " recorded; run it again when the service answers.");
        }
    }

    private ApiException unreachable(String packCode, int version, Exception e) {
        log.warn("decision-service preview unavailable at {} for {} v{}: {}", baseUrl, packCode, version, e.toString());
        return new ApiException(HttpStatus.BAD_GATEWAY, "decision-service is not reachable, so the automated-decision "
                + "impact preview could not be recorded. A model-risk sign-off of an AUTO_DECISION_POLICY that decides "
                + "anything needs it, so that sign-off stays blocked; nothing else is affected.");
    }
}
