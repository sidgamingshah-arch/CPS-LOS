package com.helix.decision.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

/**
 * The upstream reads the Theme A memo needs beyond the figures package: origination's documents and their stored
 * bytes (A2: the deal's documents go to the AI CAM case), the deal structure (A1: a renewal is a deal copied from
 * a prior proposal), the counterparty (relationship and industry), and portfolio-service's projected-vs-actual
 * RAROC tracking (A5). Each read is the owning service's own answer, verbatim; a 404 is "this service holds no
 * such record" (returned as null), anything else that is not an answer is a 502 naming the service.
 */
@Component
public class MemoSourcesClient {

    private final RestClient origination;
    private final RestClient counterparty;
    private final RestClient portfolio;

    public MemoSourcesClient(@Value("${helix.origination-service.base-url}") String originationUrl,
                             @Value("${helix.counterparty-service.base-url}") String counterpartyUrl,
                             @Value("${helix.portfolio-service.base-url:http://localhost:8086}") String portfolioUrl,
                             @Value("${helix.aicam.sources.connect-timeout-ms:3000}") int connectMs,
                             @Value("${helix.aicam.sources.read-timeout-ms:20000}") int readMs) {
        // BOUNDED: the figures package reads these on every assembly, so a hung upstream is a stated
        // "could not be read" (fail-soft) or a 502, never a hang.
        this.origination = sources("decision.memo-sources.origination", connectMs, readMs).build(originationUrl);
        this.counterparty = sources("decision.memo-sources.counterparty", connectMs, readMs).build(counterpartyUrl);
        this.portfolio = sources("decision.memo-sources.portfolio", connectMs, readMs).build(portfolioUrl);
    }

    private static HelixRestClients.Spec sources(String name, int connectMs, int readMs) {
        return HelixRestClients.named(name).urlConnection()
                .legacyConnectMs("helix.aicam.sources.connect-timeout-ms", connectMs)
                .legacyReadMs("helix.aicam.sources.read-timeout-ms", readMs);
    }

    /** The application row (status, counterpartyRef, requestedAmount, ...). */
    public JsonNode application(String ref) {
        return json(origination, "origination-service", "application " + ref, "/api/applications/{r}", ref);
    }

    /** The application's documents (each with storedDocId when its bytes are in the DMS). */
    public JsonNode documents(String ref) {
        return json(origination, "origination-service", "the documents of " + ref,
                "/api/applications/{r}/documents", ref);
    }

    /** The deal structure, or null when the deal has none (a plain single-obligor deal). */
    public JsonNode structure(String ref) {
        return json(origination, "origination-service", "the structure of " + ref,
                "/api/applications/{r}/structure", ref);
    }

    /** Another deal's envelope (a renewal's source proposal), or null when origination holds none. */
    public JsonNode envelope(String ref) {
        return json(origination, "origination-service", "the envelope of " + ref,
                "/api/applications/{r}/envelope", ref);
    }

    /** Applications of a counterparty (id, reference, status, ...). */
    public JsonNode applicationsForCounterparty(String counterpartyRef) {
        return json(origination, "origination-service", "the applications of " + counterpartyRef,
                "/api/applications/by-counterparty/{r}", counterpartyRef);
    }

    public JsonNode counterparty(String counterpartyRef) {
        return json(counterparty, "counterparty-service", "counterparty " + counterpartyRef,
                "/api/counterparties/by-reference/{r}", counterpartyRef);
    }

    /** portfolio-service's projected-vs-actual RAROC tracking rows for the deal (empty array when none). */
    public JsonNode rarocTracking(String ref) {
        // portfolio-service serves it under /api/portfolio (PortfolioController); the earlier /api/exposures path
        // answered 404 for every deal, so the memo always read "no tracking" whatever portfolio held.
        return json(portfolio, "portfolio-service", "the RAROC tracking of " + ref,
                RAROC_PATH, ref);
    }

    public static final String RAROC_PATH = "/api/portfolio/exposures/{r}/raroc";
    public static final String CONDUCT_PATH = "/api/portfolio/conduct/obligors/{r}";

    /**
     * portfolio-service's core-banking account-conduct read for the obligor (roadmap D2): every account and period
     * verbatim, {@code stated:false} with the reason when the core-banking system has delivered nothing.
     */
    public JsonNode accountConduct(String counterpartyRef) {
        return json(portfolio, "portfolio-service", "the account conduct of " + counterpartyRef, CONDUCT_PATH,
                counterpartyRef);
    }

    /** A stored document's bytes from origination's DMS, byte-identical to what was uploaded. */
    public byte[] storedBytes(long storedDocId, String actor) {
        try {
            ResponseEntity<byte[]> r = origination.get().uri("/api/documents/{id}", storedDocId)
                    .header("X-Actor", actor).retrieve().toEntity(byte[].class);
            return r.getBody() == null ? new byte[0] : r.getBody();
        } catch (HttpClientErrorException.NotFound nf) {
            throw ApiException.notFound("origination's document store holds no document " + storedDocId);
        } catch (HttpClientErrorException.Conflict refused) {
            // E1: a quarantined or rejected document is refused by origination's serve gate — a refusal, not an outage.
            throw ApiException.conflict("origination-service did not serve stored document " + storedDocId + ": "
                    + UpstreamErrors.reason("origination-service", refused));
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "origination-service could not serve stored document "
                    + storedDocId + ": " + UpstreamErrors.reason("origination-service", e));
        }
    }

    private static JsonNode json(RestClient client, String service, String what, String uri, Object... vars) {
        try {
            return client.get().uri(uri, vars).retrieve().body(JsonNode.class);
        } catch (HttpClientErrorException.NotFound nf) {
            return null;
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    service + " could not answer for " + what + ": " + UpstreamErrors.reason(service, e));
        }
    }
}
