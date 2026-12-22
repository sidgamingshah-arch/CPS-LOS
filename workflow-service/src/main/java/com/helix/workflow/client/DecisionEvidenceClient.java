package com.helix.workflow.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

import java.util.ArrayList;
import java.util.List;

/**
 * decision-service, read-only: the OWNER's records the evidence path re-fetches (LIFECYCLE-PLAN §5.2-§5.4).
 * The engine never takes an act on the caller's word; it reads the credit decision history, the deal's CAD
 * cases and decision-service's own audit lines for the CAD acts (a CAD case records no completer).
 *
 * <p><b>Failure direction.</b> A 404 is an answer (the owner holds nothing for this deal) and comes back as an
 * empty list. Anything else is not an answer and throws a 502 {@link ApiException}, so the caller changes
 * nothing. These are called OUTSIDE any transaction (the single SQLite connection is never held across them).</p>
 */
@Component
public class DecisionEvidenceClient {

    private static final Logger log = LoggerFactory.getLogger(DecisionEvidenceClient.class);
    static final String UPSTREAM = "decision-service";

    private final RestClient decision;

    public DecisionEvidenceClient(@Value("${helix.decision-service.base-url:http://localhost:8085}") String url,
                                  @Value("${helix.workflow.evidence.connect-timeout-ms:3000}") long connectMs,
                                  @Value("${helix.workflow.evidence.read-timeout-ms:5000}") long readMs) {
        this.decision = evidence("workflow.evidence.decision", connectMs, readMs).build(url);
    }

    /** The evidence readers' shared shape: HttpURLConnection, bounded by helix.workflow.evidence.*. */
    static HelixRestClients.Spec evidence(String name, long connectMs, long readMs) {
        return HelixRestClients.named(name).urlConnection()
                .legacyConnectMs("helix.workflow.evidence.connect-timeout-ms", connectMs)
                .legacyReadMs("helix.workflow.evidence.read-timeout-ms", readMs);
    }

    /** The deal's credit-decision history as decision-service records it (newest first, as it answers). */
    public List<JsonNode> history(String ref) {
        return list(UPSTREAM, "the credit decision history of " + ref,
                () -> decision.get().uri("/api/decisions/{ref}/history", ref).retrieve().body(JsonNode.class));
    }

    /** The deal's CAD cases (oldest first). */
    public List<JsonNode> cadCases(String ref) {
        return list(UPSTREAM, "the CAD cases of " + ref,
                () -> decision.get().uri(b -> b.path("/api/cad/cases").queryParam("applicationRef", ref).build())
                        .retrieve().body(JsonNode.class));
    }

    /**
     * The deal's credit proposal of record — its LATEST version, with {@code signedOff / signedOffBy / signedOffAt}
     * and {@code generatedBy} (D-L2 (d)): the sign-off that closes CREDIT_PROPOSAL by catch-up. Null when
     * decision-service holds no proposal for the deal (404); any other failure is a 502 and nothing changes.
     */
    public JsonNode creditProposal(String ref) {
        return one(UPSTREAM, "the credit proposal of " + ref,
                () -> decision.get().uri("/api/decisions/{ref}/credit-proposal", ref).retrieve().body(JsonNode.class));
    }

    /**
     * BDB H.4: an override / appeal of an AUTOMATED decline (decision-service {@code GET /api/auto-decision/reversals/{id}}).
     * Null when decision-service holds no such reversal (404); any other failure is a 502 and nothing changes.
     */
    public JsonNode reversal(long id) {
        return one(UPSTREAM, "automated-decision reversal #" + id,
                () -> decision.get().uri("/api/auto-decision/reversals/{id}", id).retrieve().body(JsonNode.class));
    }

    /** decision-service's audit lines for subject Application/{ref}. */
    public List<JsonNode> applicationAudit(String ref) {
        return list(UPSTREAM, "the audit trail of " + ref,
                () -> decision.get().uri(b -> b.path("/api/audit/subject").queryParam("type", "Application")
                        .queryParam("id", ref).build()).retrieve().body(JsonNode.class));
    }

    interface Call {
        JsonNode get();
    }

    static List<JsonNode> list(String upstream, String what, Call call) {
        JsonNode body;
        try {
            body = call.get();
        } catch (HttpClientErrorException.NotFound nf) {
            return List.of();
        } catch (Exception e) {
            log.warn("{} could not answer {} ({})", upstream, what, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY, upstream + " could not answer " + what + ": "
                    + UpstreamErrors.reason(upstream, e) + " — no stage was changed");
        }
        if (body == null || !body.isArray()) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, upstream + " returned no list for " + what
                    + " — no stage was changed");
        }
        List<JsonNode> out = new ArrayList<>();
        body.forEach(out::add);
        return out;
    }

    static JsonNode one(String upstream, String what, Call call) {
        return one(upstream, what, " — no stage was changed", call);
    }

    /**
     * {@link #one(String, String, Call)} with the caller's own refusal: a 404 is null; any other failure is a 502
     * reading {@code "<upstream> could not answer <what>: <reason>"} followed by {@code consequence}.
     */
    static JsonNode one(String upstream, String what, String consequence, Call call) {
        try {
            return call.get();
        } catch (HttpClientErrorException.NotFound nf) {
            return null;
        } catch (Exception e) {
            log.warn("{} could not answer {} ({})", upstream, what, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY, upstream + " could not answer " + what + ": "
                    + UpstreamErrors.reason(upstream, e) + consequence);
        }
    }
}
