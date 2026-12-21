package com.helix.origination.service;

import com.helix.common.http.HelixRestClients;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.origination.dto.IngestDtos.RawRegistryCharge;
import com.helix.origination.dto.IngestDtos.RawRegistrySearch;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.zip.CRC32;

/**
 * COLLATERAL_REGISTRY charge-search PULL source (PRD §8), config-gated exactly like the market-data
 * / bureau / CRM fetch sources:
 *
 * <ul>
 *   <li><b>Simulated (DEFAULT)</b> — {@code helix.collateral-registry.base-url} is BLANK. Returns a
 *       deterministic answer for the asset identifier; the vendor is marked
 *       {@code simulated-charge-registry} and NO network call is ever made, so the seam is demoable
 *       with no registry integration. Swapping a real registry in is CONFIG, not code.</li>
 *   <li><b>Live</b> — {@code helix.collateral-registry.base-url} set. Performs a real
 *       {@code RestClient} GET and maps the response. Any failure is surfaced fail-soft as a clear
 *       {@code BAD_GATEWAY} {@link ApiException}, never a raw 500 stack — and crucially never as an
 *       empty "clean" result, which would turn an outage into a false all-clear.</li>
 * </ul>
 *
 * <p>This produces the {@link Envelope} only; idempotency, the prior-charge finding and the human
 * gate live in {@link CollateralRegistryService}. Nothing here writes a figure.
 */
@Component
public class CollateralRegistryFetchSource {

    private static final Logger log = LoggerFactory.getLogger(CollateralRegistryFetchSource.class);

    private final String baseUrl;
    private final String path;
    private final String liveVendor;
    private final String payloadVersion;
    private final String registryName;
    private final RestClient http;

    public CollateralRegistryFetchSource(
            @Value("${helix.collateral-registry.base-url:}") String baseUrl,
            @Value("${helix.collateral-registry.path:/charge-registry/search}") String path,
            @Value("${helix.collateral-registry.vendor:COLLATERAL_REGISTRY}") String liveVendor,
            @Value("${helix.collateral-registry.payload-version:1.0}") String payloadVersion,
            @Value("${helix.collateral-registry.registry-name:Central Registry of Securitisation}") String registryName) {
        this.baseUrl = baseUrl == null ? "" : baseUrl.trim();
        this.path = path;
        this.liveVendor = liveVendor;
        this.payloadVersion = payloadVersion;
        this.registryName = registryName;
        this.http = this.baseUrl.isBlank() ? null : HelixRestClients.build("origination.collateral-registry-fetch-source", this.baseUrl);
        if (this.baseUrl.isBlank()) {
            log.info("Collateral-registry source in SIMULATED mode "
                    + "(helix.collateral-registry.base-url unset) — no egress");
        } else {
            log.info("Collateral-registry source LIVE -> {}{}", this.baseUrl, path);
        }
    }

    public boolean live() {
        return !baseUrl.isBlank();
    }

    public String registryName() {
        return registryName;
    }

    /**
     * Search the registry for one asset, wrapped in a canonical {@link Envelope}.
     *
     * <p>The PULL idempotency key identifies the SEARCH — asset identifier plus the registry's as-of
     * day — so re-searching the same asset on the same day is a recognised replay, while tomorrow's
     * search is a new observation. A registry answer is a dated snapshot, exactly like a
     * close-of-day quote.
     *
     * <p>The key identifies the DAY, not whether the registry looked — so an ATTEMPT answer (a 200
     * body declaring REGISTRY_UNAVAILABLE, or a status nobody recognises) must not consume it.
     * {@code CollateralRegistryService#ingest} records an attempt under a key derived from this one,
     * leaving this key free for the completed search a same-day retry brings back.
     */
    public Envelope<RawRegistrySearch> search(String assetId, String assetClass, String jurisdiction) {
        String asset = CollateralRegistryConnector.normaliseAssetId(assetId);
        if (asset == null || asset.isBlank()) {
            throw ApiException.badRequest("a registry asset identifier is required");
        }
        if (!live()) {
            return simulated(asset, assetClass, jurisdiction);
        }
        try {
            RawRegistrySearch raw = http.get()
                    .uri(uri -> uri.path(path).queryParam("assetId", asset)
                            .queryParam("assetClass", assetClass == null ? "" : assetClass)
                            .queryParam("jurisdiction", jurisdiction == null ? "" : jurisdiction).build())
                    .retrieve()
                    .body(RawRegistrySearch.class);
            if (raw == null) {
                throw new ApiException(HttpStatus.BAD_GATEWAY,
                        "Collateral-registry live search returned an empty payload for " + asset);
            }
            String searchDate = raw.searchDate() == null || raw.searchDate().isBlank()
                    ? LocalDate.now().toString() : raw.searchDate().trim();
            return new Envelope<>(SourceSystem.COLLATERAL_REGISTRY, liveVendor,
                    "CHG-LIVE-" + asset + "-" + searchDate, payloadVersion, raw);
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            // Fail-soft as a BAD_GATEWAY, NEVER as an empty clean result: a registry outage reported
            // as "no charges found" would be a false all-clear on the bank's security ranking.
            log.warn("Collateral-registry live search failed for {} ({})", asset, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "Collateral-registry live search failed for " + asset + ": " + UpstreamErrors.reason("collateral registry", e)
                            + " — this asset is NOT searched; it must not be read as searched clean");
        }
    }

    /**
     * Deterministic simulated search — the same asset on the same day always yields the same answer.
     *
     * <p>Roughly one asset identifier in three is simulated as carrying a THIRD-PARTY prior charge,
     * so both branches of the finding are reachable without any external system. The split is a
     * stable hash of the identifier: an asset that reports a prior charge keeps reporting it.
     */
    private Envelope<RawRegistrySearch> simulated(String assetId, String assetClass, String jurisdiction) {
        LocalDate asOf = LocalDate.now();
        long token = stableToken(assetId, asOf);
        List<RawRegistryCharge> charges = new ArrayList<>();
        boolean priorCharge = token % 3 == 0;
        if (priorCharge) {
            charges.add(new RawRegistryCharge("CHG-" + (token % 100000), "Simulated Finance Co Ltd",
                    "MORTGAGE", 25_000_000d, "INR", asOf.minusDays(400).toString(), 1, "ACTIVE"));
        }
        // The bank's own charge, second in rank when somebody got there first.
        charges.add(new RawRegistryCharge("CHG-OURS-" + (token % 100000), "Helix Bank Ltd",
                "HYPOTHECATION", 40_000_000d, "INR", asOf.minusDays(30).toString(),
                priorCharge ? 2 : 1, "ACTIVE"));
        RawRegistrySearch raw = new RawRegistrySearch(registryName, jurisdiction,
                assetClass == null ? "PROPERTY" : assetClass, assetId,
                "Simulated Registered Owner", "SEARCHED", asOf.toString(), charges);
        return new Envelope<>(SourceSystem.COLLATERAL_REGISTRY, "simulated-charge-registry",
                "CHG-SIM-" + assetId + "-" + asOf, "sim-1.0", raw);
    }

    private long stableToken(String assetId, LocalDate asOf) {
        CRC32 crc = new CRC32();
        crc.update((assetId + "|" + asOf).getBytes(StandardCharsets.UTF_8));
        return crc.getValue();
    }
}
