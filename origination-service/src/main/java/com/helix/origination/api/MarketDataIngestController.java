package com.helix.origination.api;

import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.origination.dto.IngestDtos.RawMarketDataFeed;
import com.helix.origination.service.MarketDataIngestionService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Inbound MARKET_DATA feed (PRD §8) driving collateral revaluation. Supports PUSH (an external
 * caller POSTs a raw vendor payload in the canonical envelope) and PULL (Helix fetches out —
 * simulated by default so it is demoable with no external system, live via base-url, fail-soft).
 *
 * <p>DETERMINISTIC: no model on this path. A matched observation raises a PENDING
 * {@code CollateralRevaluation} through the same revalue path a human uses; the separate human
 * apply-gate stays the SOLE writer of {@code Collateral.marketValue}.
 */
@RestController
@RequestMapping("/api/market-data")
public class MarketDataIngestController {

    private final MarketDataIngestionService marketData;

    public MarketDataIngestController(MarketDataIngestionService marketData) {
        this.marketData = marketData;
    }

    /** PUSH: ingest a raw market-data vendor payload (idempotent, provenance-stamped). */
    @PostMapping("/ingest")
    public Result ingest(@RequestBody Envelope<RawMarketDataFeed> envelope,
                         @RequestHeader(value = "X-Actor", defaultValue = "market.data") String actor) {
        return marketData.ingest(envelope, actor);
    }

    /** PULL: fetch the latest quote for an instrument via the config-gated source, then ingest. */
    @PostMapping("/pull/{instrument}")
    public Result pull(@PathVariable String instrument,
                       @RequestHeader(value = "X-Actor", defaultValue = "market.data") String actor) {
        return marketData.pull(instrument, actor);
    }

    /** Whether the PULL source is LIVE or running the simulated default (no egress). */
    @GetMapping("/mode")
    public Map<String, Object> mode() {
        return marketData.mode();
    }
}
