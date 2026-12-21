package com.helix.origination.service;

import com.helix.common.http.HelixRestClients;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.origination.dto.IngestDtos.RawMarketDataFeed;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.util.zip.CRC32;

/**
 * Inbound MARKET_DATA PULL source (PRD §8), config-gated exactly like the credit-bureau /
 * CRM fetch sources:
 *
 * <ul>
 *   <li><b>Simulated (DEFAULT)</b> — {@code helix.market-data.base-url} is BLANK. Returns a
 *       deterministic quote for the instrument; the vendor is marked {@code simulated} and NO
 *       network call is ever made, so the feed is demoable with no external system.</li>
 *   <li><b>Live</b> — {@code helix.market-data.base-url} set. Performs a real {@code RestClient}
 *       GET and maps the response to the raw payload. Any failure is surfaced fail-soft as a
 *       clear {@code BAD_GATEWAY} {@link ApiException}, never a raw 500 stack.</li>
 * </ul>
 *
 * This produces the {@link Envelope} only; idempotency, matching and persistence live in
 * {@link MarketDataIngestionService}. Nothing here writes a figure.
 */
@Component
public class MarketDataFetchSource {

    private static final Logger log = LoggerFactory.getLogger(MarketDataFetchSource.class);

    private final String baseUrl;
    private final String path;
    private final String liveVendor;
    private final String payloadVersion;
    private final String unit;
    private final RestClient http;

    public MarketDataFetchSource(@Value("${helix.market-data.base-url:}") String baseUrl,
                                 @Value("${helix.market-data.path:/market-data/quote}") String path,
                                 @Value("${helix.market-data.vendor:MARKET_DATA}") String liveVendor,
                                 @Value("${helix.market-data.payload-version:1.0}") String payloadVersion,
                                 @Value("${helix.market-data.unit:INR}") String unit) {
        this.baseUrl = baseUrl == null ? "" : baseUrl.trim();
        this.path = path;
        this.liveVendor = liveVendor;
        this.payloadVersion = payloadVersion;
        this.unit = unit;
        this.http = this.baseUrl.isBlank() ? null : HelixRestClients.build("origination.market-data-fetch-source", this.baseUrl);
        if (this.baseUrl.isBlank()) {
            log.info("Market-data fetch source in SIMULATED mode (helix.market-data.base-url unset) — no egress");
        } else {
            log.info("Market-data fetch source LIVE -> {}{}", this.baseUrl, path);
        }
    }

    public boolean live() {
        return !baseUrl.isBlank();
    }

    /**
     * Fetch the latest quote for an instrument, wrapped in a canonical {@link Envelope}.
     * Simulated mode is deterministic and never calls out; live mode is fail-soft.
     *
     * <p>The PULL idempotency key identifies the OBSERVATION — instrument + the vendor's own
     * quote date — so a vendor publishing a new as-of yields a new key while a re-pull of the
     * same published quote is correctly recognised as a replay. This connector models a dated
     * (close-of-day) quote feed; an INTRADAY source must PUSH with its own per-tick
     * idempotency key rather than rely on this derived one.
     */
    public Envelope<RawMarketDataFeed> fetch(String instrument) {
        String symbol = MarketDataConnector.normaliseInstrument(instrument);
        if (symbol == null || symbol.isBlank()) {
            throw ApiException.badRequest("instrument is required");
        }
        if (!live()) {
            return simulated(symbol);
        }
        try {
            RawMarketDataFeed raw = http.get()
                    .uri(uri -> uri.path(path).queryParam("symbol", symbol).build())
                    .retrieve()
                    .body(RawMarketDataFeed.class);
            if (raw == null) {
                throw new ApiException(HttpStatus.BAD_GATEWAY,
                        "Market-data live fetch returned an empty payload for " + symbol);
            }
            // Key on the VENDOR's quote date, not on ours: a stale as-of must not masquerade as a
            // fresh observation, and a new as-of must not be discarded as a replay.
            String quoteDate = raw.quoteDate() == null || raw.quoteDate().isBlank()
                    ? LocalDate.now().toString() : raw.quoteDate().trim();
            String key = "MKT-LIVE-" + symbol + "-" + quoteDate;
            return new Envelope<>(SourceSystem.MARKET_DATA, liveVendor, key, payloadVersion, raw);
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            log.warn("Market-data live fetch failed for {} ({})", symbol, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "Market-data live fetch failed for " + symbol + ": " + UpstreamErrors.reason("market-data vendor", e));
        }
    }

    /** Deterministic simulated quote — the same instrument on the same day always yields the same price. */
    private Envelope<RawMarketDataFeed> simulated(String symbol) {
        LocalDate asOf = LocalDate.now();
        long token = stableToken(symbol, asOf);
        // 60.00 .. 139.99 per unit, deterministic in the instrument + as-of day.
        double price = 60.0 + (token % 8000) / 100.0;
        RawMarketDataFeed raw = new RawMarketDataFeed(symbol, asOf.toString(), price, unit, "simulated-market-data");
        String key = "MKT-SIM-" + symbol + "-" + asOf;
        return new Envelope<>(SourceSystem.MARKET_DATA, "simulated-market-data", key, "sim-1.0", raw);
    }

    private long stableToken(String symbol, LocalDate asOf) {
        CRC32 crc = new CRC32();
        crc.update((symbol + "|" + asOf).getBytes(StandardCharsets.UTF_8));
        return crc.getValue();
    }
}
