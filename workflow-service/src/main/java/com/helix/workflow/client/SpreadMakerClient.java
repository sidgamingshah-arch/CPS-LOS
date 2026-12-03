package com.helix.workflow.client;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.Optional;
import java.util.Set;

/**
 * Who MADE an application's spread, read from origination-service — the facts the workflow engine
 * needs before it lets a stage's routed owner close {@code SPREAD_CONFIRM} ("a second human
 * confirmed the spread"). The makers are the SAME principals origination's own spread confirm
 * refuses as checker: the author of the LATEST spread version (for a FinExtract version, the human
 * who adopted the batch) and every author of a cell override on the spread.
 *
 * <p><b>Read-only, raw JSON.</b> Two GETs ({@code /spread/versions}, {@code /analysis}) decoded as
 * {@link JsonNode} rather than bound to typed bodies, so an additive field on the producer cannot
 * break the read.</p>
 *
 * <p><b>Failure direction.</b> A 404 is an answer — origination holds no application for this
 * reference, so there is no spread — and comes back as {@link Optional#empty()}, exactly like an
 * application with no spread version. Anything else (unreachable, timeout, 5xx, unreadable body)
 * is NOT an answer and throws {@link Unverifiable}: the caller must refuse rather than assume the
 * principal is not the maker. Bounded timeouts, because the caller holds the service's single
 * SQLite connection inside its transaction while it waits.</p>
 */
@Component
public class SpreadMakerClient {

    private static final Logger log = LoggerFactory.getLogger(SpreadMakerClient.class);

    private final RestClient origination;

    public SpreadMakerClient(@Value("${helix.origination-service.base-url:http://localhost:8083}") String originationUrl,
                             @Value("${helix.workflow.maker-check.connect-timeout-ms:2000}") long connectMs,
                             @Value("${helix.workflow.maker-check.read-timeout-ms:5000}") long readMs) {
        SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
        factory.setConnectTimeout(Duration.ofMillis(connectMs));
        factory.setReadTimeout(Duration.ofMillis(readMs));
        this.origination = RestClient.builder().baseUrl(originationUrl).requestFactory(factory).build();
    }

    /**
     * The makers of one application's spread.
     *
     * @param latestVersionNo  the latest spread version's number
     * @param latestMaker      who entered (or, for a FinExtract version, adopted) the latest version;
     *                         {@code null} when the version records nobody
     * @param latestSource     the latest version's source (e.g. {@code FINEXTRACT}), may be null
     * @param overrideAuthors  every principal that overrode a cell of the spread
     */
    public record SpreadMakers(int latestVersionNo, String latestMaker, String latestSource,
                               Set<String> overrideAuthors) {
        public SpreadMakers {
            overrideAuthors = overrideAuthors == null ? Set.of() : Collections.unmodifiableSet(overrideAuthors);
        }

        /** Whether {@code actor} made the latest version or overrode a figure on it (case-insensitive). */
        public boolean isMaker(String actor) {
            if (actor == null || actor.isBlank()) return false;
            if (latestMaker != null && latestMaker.equalsIgnoreCase(actor.trim())) return true;
            return overrideAuthors.stream().anyMatch(a -> a.equalsIgnoreCase(actor.trim()));
        }

        /** Whether {@code actor} is a maker ONLY through a cell override (for the refusal message). */
        public boolean isOverrideAuthorOnly(String actor) {
            return isMaker(actor) && !(latestMaker != null && latestMaker.equalsIgnoreCase(actor.trim()));
        }
    }

    /** Origination could not answer, so whether the principal made the spread is unknown. */
    public static final class Unverifiable extends RuntimeException {
        public Unverifiable(String message) {
            super(message);
        }
    }

    /**
     * The spread's makers, or empty when origination holds no application for {@code reference} or
     * the application has no spread version yet.
     *
     * @throws Unverifiable when origination cannot answer (see the class javadoc)
     */
    public Optional<SpreadMakers> makersOf(String reference) {
        JsonNode versions;
        try {
            versions = origination.get()
                    .uri("/api/applications/{ref}/spread/versions", reference)
                    .retrieve().body(JsonNode.class);
        } catch (HttpClientErrorException.NotFound nf) {
            return Optional.empty();   // no application, so no spread to confirm
        } catch (Exception e) {
            log.warn("origination-service could not list the spread versions of {} ({})", reference, e.getMessage());
            throw new Unverifiable("origination-service could not list the spread versions of " + reference
                    + " (" + UpstreamErrors.reason("origination-service", e) + ")");
        }
        if (versions == null || !versions.isArray()) {
            throw new Unverifiable("origination-service returned no spread-version list for " + reference);
        }
        if (versions.isEmpty()) {
            return Optional.empty();
        }
        // The timeline is oldest first; the confirm SoD is against the LATEST version, as origination's is.
        JsonNode latest = versions.get(versions.size() - 1);
        int versionNo = latest.path("versionNo").asInt(versions.size());
        String maker = text(latest.path("createdBy"));
        String source = text(latest.path("source"));

        JsonNode analysis;
        try {
            analysis = origination.get()
                    .uri("/api/applications/{ref}/analysis", reference)
                    .retrieve().body(JsonNode.class);
        } catch (Exception e) {
            log.warn("origination-service could not read the spread analysis of {} ({})", reference, e.getMessage());
            throw new Unverifiable("origination-service could not read the spread of " + reference
                    + " to find its override authors (" + UpstreamErrors.reason("origination-service", e) + ")");
        }
        if (analysis == null || !analysis.path("periods").isArray()) {
            throw new Unverifiable("origination-service returned no spread periods for " + reference);
        }
        Set<String> overrideAuthors = new LinkedHashSet<>();
        for (JsonNode period : analysis.path("periods")) {
            for (JsonNode cell : period.path("lines")) {
                String by = text(cell.path("overriddenBy"));
                if (cell.path("overridden").asBoolean(false) && by != null) {
                    overrideAuthors.add(by);
                }
            }
        }
        return Optional.of(new SpreadMakers(versionNo, maker, source, overrideAuthors));
    }

    // ------------------------------------------------------------------ lifecycle evidence reads (§5.4)

    /**
     * The application's spread-version timeline (oldest first), as origination records it: each version's
     * {@code versionNo / createdBy / createdAt / confirmedBy / confirmedAt}. Empty on a 404 (no such
     * application) or when no version exists; a 502 {@link com.helix.common.web.ApiException} otherwise. The
     * evidence path calls this OUTSIDE any transaction.
     */
    public java.util.List<JsonNode> spreadVersions(String reference) {
        return DecisionEvidenceClient.list("origination-service", "the spread versions of " + reference,
                () -> origination.get().uri("/api/applications/{ref}/spread/versions", reference)
                        .retrieve().body(JsonNode.class));
    }

    /**
     * The application as origination records it (status, jurisdiction, segment, counterpartyId, and the
     * lifecycle columns when origination carries them). Null on a 404; a 502 otherwise.
     */
    public JsonNode application(String reference) {
        return DecisionEvidenceClient.one("origination-service", "application " + reference,
                () -> origination.get().uri("/api/applications/{ref}", reference).retrieve().body(JsonNode.class));
    }

    /**
     * {@link #application(String)} for a caller that refuses something other than a stage change when the read
     * fails: the 502's message ends with {@code consequence} (the owner-only withdrawal's refusal).
     */
    public JsonNode application(String reference, String consequence) {
        return DecisionEvidenceClient.one("origination-service", "application " + reference, consequence,
                () -> origination.get().uri("/api/applications/{ref}", reference).retrieve().body(JsonNode.class));
    }

    private static String text(JsonNode n) {
        if (n == null || n.isMissingNode() || n.isNull()) return null;
        String s = n.asText();
        return s == null || s.isBlank() ? null : s.trim();
    }
}
