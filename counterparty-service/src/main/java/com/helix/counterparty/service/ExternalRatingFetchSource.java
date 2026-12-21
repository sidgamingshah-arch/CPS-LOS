package com.helix.counterparty.service;

import com.helix.common.http.HelixRestClients;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.counterparty.dto.ExternalRatingDtos.RawExternalRatingPayload;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.Map;
import java.util.zip.CRC32;

/**
 * Inbound rating-agency PULL source (PRD §8), config-gated exactly like {@link BureauFetchSource}
 * and {@link SourceFeedFetcher}:
 *
 * <ul>
 *   <li><b>Simulated (DEFAULT)</b> — {@code helix.rating-agency.base-url} is BLANK. Returns a
 *       deterministic sample payload for the subject, the vendor is marked
 *       {@code simulated-rating-agency} and NO network call is ever made, so the provider fetch is
 *       demoable with no external system. This is the SAME shape every other external source in the
 *       platform uses, which is why swapping in a real agency endpoint is configuration, not code.</li>
 *   <li><b>Live</b> — {@code helix.rating-agency.base-url} set. Performs a real {@code RestClient}
 *       GET and maps the response to the raw payload. Any failure is surfaced fail-soft as a clear
 *       {@code BAD_GATEWAY} {@link ApiException}, never a raw 500 stack.</li>
 * </ul>
 *
 * <p>This produces the {@link Envelope} only; idempotency, equivalence resolution and persistence
 * live in {@link ExternalRatingIngestionService}. The simulated payload deliberately emits the
 * AGENCY'S OWN scale value (e.g. {@code BBB+} / {@code Baa2}) — never an internal grade — so the
 * notch-equivalence master is exercised on the real code path.
 */
@Component
public class ExternalRatingFetchSource {

    private static final Logger log = LoggerFactory.getLogger(ExternalRatingFetchSource.class);

    /** Simulated agency scales, in the agency's OWN notation. Index chosen deterministically. */
    private static final Map<String, List<String>> SIM_SCALES = Map.of(
            "SP", List.of("AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-",
                    "BB+", "BB", "BB-", "B+", "B", "B-", "CCC+", "CCC", "CCC-"),
            "FITCH", List.of("AAA", "AA+", "AA", "AA-", "A+", "A", "A-", "BBB+", "BBB", "BBB-",
                    "BB+", "BB", "BB-", "B+", "B", "B-", "CCC+", "CCC", "CCC-"),
            "MOODYS", List.of("Aaa", "Aa1", "Aa2", "Aa3", "A1", "A2", "A3", "Baa1", "Baa2", "Baa3",
                    "Ba1", "Ba2", "Ba3", "B1", "B2", "B3", "Caa1", "Caa2", "Caa3"));

    private static final Map<String, String> SIM_AGENCY_NAMES = Map.of(
            "SP", "S&P Global", "FITCH", "Fitch Ratings", "MOODYS", "Moody's");

    private static final List<String> SIM_OUTLOOKS = List.of("STABLE", "POSITIVE", "NEGATIVE");

    private final String baseUrl;
    private final String path;
    private final String liveVendor;
    private final String simVendor;
    private final String payloadVersion;
    private final String defaultAgency;
    private final RestClient http;

    public ExternalRatingFetchSource(@Value("${helix.rating-agency.base-url:}") String baseUrl,
                                     @Value("${helix.rating-agency.path:/ratings/issuer}") String path,
                                     @Value("${helix.rating-agency.vendor:RATING_AGENCY}") String liveVendor,
                                     @Value("${helix.rating-agency.payload-version:1.0}") String payloadVersion,
                                     @Value("${helix.rating-agency.default-agency:SP}") String defaultAgency) {
        this.baseUrl = baseUrl == null ? "" : baseUrl.trim();
        this.path = path;
        this.liveVendor = liveVendor;
        this.simVendor = SourceFeedFetcher.SIMULATED_PREFIX + "rating-agency";
        this.payloadVersion = payloadVersion;
        this.defaultAgency = SourceValues.blank(defaultAgency) ? "SP" : SourceValues.upper(defaultAgency);
        this.http = this.baseUrl.isBlank() ? null : HelixRestClients.build("counterparty.external-rating-fetch-source", this.baseUrl);
        if (this.baseUrl.isBlank()) {
            log.info("Rating-agency feed in SIMULATED mode (helix.rating-agency.base-url unset) — no egress");
        } else {
            log.info("Rating-agency feed LIVE -> {}{}", this.baseUrl, path);
        }
    }

    public boolean live() {
        return !baseUrl.isBlank();
    }

    /**
     * Fetch one agency's issuer rating for the given subject, wrapped in a canonical
     * {@link Envelope}. Simulated mode is deterministic; live mode is fail-soft.
     */
    public Envelope<RawExternalRatingPayload> fetch(String agencyCode, String subjectName, String subjectId) {
        String agency = SourceValues.blank(agencyCode) ? defaultAgency : SourceValues.upper(agencyCode);
        String key = pullKey(agency, subjectId);
        if (!live()) {
            return new Envelope<>(SourceSystem.RATING_AGENCY, simVendor, key, "sim-1.0",
                    simulated(agency, subjectName, subjectId));
        }
        try {
            RawExternalRatingPayload raw = http.get()
                    .uri(uri -> uri.path(path)
                            .queryParam("agency", agency)
                            .queryParam("subjectName", subjectName == null ? "" : subjectName)
                            .queryParam("subjectId", subjectId == null ? "" : subjectId)
                            .build())
                    .retrieve()
                    .body(RawExternalRatingPayload.class);
            if (raw == null) {
                throw new ApiException(HttpStatus.BAD_GATEWAY,
                        "Rating-agency live fetch returned an empty payload for " + subjectId);
            }
            return new Envelope<>(SourceSystem.RATING_AGENCY, liveVendor, key, payloadVersion, raw);
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            log.warn("Rating-agency live fetch failed for {}/{} ({})", agency, subjectId, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "Rating-agency live fetch failed for " + subjectId + ": " + UpstreamErrors.reason("rating agency", e));
        }
    }

    /**
     * Idempotency key for a PULL: feed prefix · mode · agency · the SUBJECT'S OWN reference · the
     * as-of day — the same rule {@link SourceFeedFetcher} uses, and for the same two reasons.
     *
     * <p>The subject reference is used VERBATIM (sanitised), never a hash of it: a 32-bit hash
     * silently collides across a book of tens of thousands of obligors, and a collision here is
     * invisible and destructive — the second obligor's pull would return {@code duplicate=true}
     * carrying the FIRST obligor's canonical ref, store nothing, and still report success.
     *
     * <p>The as-of DAY is part of the key so a same-day re-pull is an idempotent replay while the
     * NEXT day's pull legitimately refreshes. That is what makes the live path correct: an agency
     * downgrade published a month later is a new key and is ingested (superseding the previous
     * rating), rather than being swallowed forever as a replay of the first pull.
     */
    private String pullKey(String agency, String subjectId) {
        return "EXTRATING-%s-%s-%s-%s".formatted(live() ? "LIVE" : "SIM", subjectKey(agency),
                subjectKey(subjectId), LocalDate.now(ZoneOffset.UTC).format(DateTimeFormatter.BASIC_ISO_DATE));
    }

    private static String subjectKey(String value) {
        String raw = SourceValues.blank(value) ? "UNKNOWN" : value.trim();
        String cleaned = raw.replaceAll("[^A-Za-z0-9_]", "-");
        return cleaned.length() <= 60 ? cleaned : cleaned.substring(0, 60);
    }

    /** Deterministic simulated payload — same (agency, subject) always yields the same rating. */
    private RawExternalRatingPayload simulated(String agency, String subjectName, String subjectId) {
        long token = stableToken(agency, subjectName, subjectId);
        // An agency the simulator has no scale for still produces a payload — it just carries a
        // value this deployment may not have authored an equivalence for, which is exactly the
        // UNMAPPED case the register must report rather than guess.
        List<String> scale = SIM_SCALES.getOrDefault(agency, List.of("NR"));
        String value = scale.get((int) (token % scale.size()));
        String outlook = SIM_OUTLOOKS.get((int) ((token / 7) % SIM_OUTLOOKS.size()));
        return new RawExternalRatingPayload(
                agency,
                SIM_AGENCY_NAMES.getOrDefault(agency, agency),
                SourceValues.blank(subjectName) ? "SUBJECT-" + subjectId : subjectName,
                subjectId,
                value,
                "ISSUER",
                null,
                outlook,
                "AFFIRMED",
                "NONE",
                LocalDate.now(ZoneOffset.UTC).minusDays(token % 90).toString(),
                Boolean.TRUE,
                null,
                Map.of("simulated", true, "scaleSize", scale.size()));
    }

    /**
     * A stable 32-bit token used ONLY to make the SIMULATED sample figures deterministic per
     * subject. It is deliberately NOT part of any idempotency key — see {@link #pullKey}.
     */
    private static long stableToken(String agency, String subjectName, String subjectId) {
        CRC32 crc = new CRC32();
        crc.update(((agency == null ? "" : agency) + "|" + (subjectName == null ? "" : subjectName)
                + "|" + (subjectId == null ? "" : subjectId)).getBytes(StandardCharsets.UTF_8));
        return crc.getValue();
    }

    /** Whether a provenance vendor marks a SIMULATED run (delegates to the shared marker). */
    public static boolean isSimulated(String vendor) {
        return SourceFeedFetcher.isSimulated(vendor);
    }
}
