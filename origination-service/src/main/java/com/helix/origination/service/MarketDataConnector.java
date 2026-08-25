package com.helix.origination.service;

import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.SourceSystem;
import com.helix.origination.dto.IngestDtos.RawMarketDataFeed;
import org.springframework.stereotype.Component;

import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * Maps a raw market-data feed onto the canonical {@link Canonical.MarketDataPoint} (PRD §8).
 * DETERMINISTIC — no model sits anywhere on this path; the connector only normalises vendor
 * field names, uppercases the instrument key and surfaces every data-quality concern as a
 * warning rather than dropping it.
 */
@Component
public class MarketDataConnector implements Connector<RawMarketDataFeed, Canonical.MarketDataPoint> {

    @Override
    public SourceSystem source() {
        return SourceSystem.MARKET_DATA;
    }

    @Override
    public List<String> validate(RawMarketDataFeed raw) {
        List<String> warnings = new ArrayList<>();
        if (raw.symbol() == null || raw.symbol().isBlank()) {
            warnings.add("blank symbol — the observation cannot be matched to a holding");
        }
        if (raw.price() <= 0) {
            warnings.add("non-positive quoted price %.4f".formatted(raw.price()));
        }
        if (raw.unit() == null || raw.unit().isBlank()) {
            warnings.add("missing quote unit — provenance will record it as UNSPECIFIED");
        }
        LocalDate asOf = parseDate(raw.quoteDate());
        if (asOf == null && raw.quoteDate() != null && !raw.quoteDate().isBlank()) {
            warnings.add("unparseable quoteDate '" + raw.quoteDate() + "' — defaulted to today");
        } else if (asOf != null && asOf.isAfter(LocalDate.now())) {
            warnings.add("quoteDate " + asOf + " is in the future");
        }
        return warnings;
    }

    @Override
    public Canonical.MarketDataPoint map(RawMarketDataFeed raw, Provenance provenance) {
        LocalDate asOf = parseDate(raw.quoteDate());
        String unit = raw.unit() == null || raw.unit().isBlank() ? "UNSPECIFIED" : raw.unit().trim();
        return new Canonical.MarketDataPoint(normaliseInstrument(raw.symbol()),
                asOf == null ? LocalDate.now() : asOf, raw.price(), unit, provenance);
    }

    /** Instrument keys are matched case-insensitively; normalise once, here. */
    public static String normaliseInstrument(String symbol) {
        return symbol == null ? null : symbol.trim().toUpperCase(Locale.ROOT);
    }

    private static LocalDate parseDate(String v) {
        if (v == null || v.isBlank()) {
            return null;
        }
        try {
            return LocalDate.parse(v.trim());
        } catch (DateTimeParseException e) {
            return null;
        }
    }
}
