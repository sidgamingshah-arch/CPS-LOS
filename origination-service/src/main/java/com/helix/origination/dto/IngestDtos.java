package com.helix.origination.dto;

/** Vendor-shaped (raw) payloads accepted by origination connectors. */
public final class IngestDtos {

    private IngestDtos() {
    }

    /**
     * Raw market-data observation (pre-canonical vendor field names), mapped onto
     * {@code Canonical.MarketDataPoint} by {@code MarketDataConnector}.
     *
     * @param symbol    vendor instrument identifier (ISIN / ticker / commodity code)
     * @param quoteDate observation as-of date, ISO {@code yyyy-MM-dd} (blank -> today)
     * @param price     quoted value; PER-UNIT when the bound holding carries a quantity,
     *                  otherwise read as the TOTAL market value of the holding
     * @param unit      quote unit / currency label carried through to provenance
     * @param source    vendor-side feed name (informational; provenance vendor wins)
     */
    public record RawMarketDataFeed(String symbol, String quoteDate, double price, String unit, String source) {
    }
}
