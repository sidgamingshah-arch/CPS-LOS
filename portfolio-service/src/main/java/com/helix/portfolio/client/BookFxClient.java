package com.helix.portfolio.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;

/**
 * The governed FX table a book aggregate converts with: limit-service {@code GET /api/limits/eod/fx}. It is
 * the same table, with the same cross-rate composition ({@code rate(from) / rate(to)} on the table's base),
 * that decision-service's DoA routing converts a deal's facilities with ({@code LimitClient.fxQuote}), so a
 * book total and a routed deal total can never be stated at two different rates.
 *
 * <p>One read per aggregate. An unreadable table is a {@link FxSnapshot} that says why. It is never an
 * exception that blanks the whole screen, and never an assumed rate of 1.0: the caller states the converted
 * figure as not stated ({@code FX_UNAVAILABLE}) and still returns its per-currency breakdown.</p>
 */
@Component
public class BookFxClient {

    private static final Logger log = LoggerFactory.getLogger(BookFxClient.class);

    /** Where every rate a book aggregate uses comes from; recorded beside the figure. */
    public static final String FX_SOURCE = "limit-service GET /api/limits/eod/fx";

    private final RestClient limit;

    public BookFxClient(@Value("${helix.limit-service.base-url}") String limitUrl) {
        this.limit = HelixRestClients.build("portfolio.limit", limitUrl);
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record FxTable(String base, Map<String, Double> rates, String lastRefreshedAt, Long snapshotVersion) {
    }

    /** One read of limit-service's governed rate table; never throws. */
    public FxSnapshot snapshot() {
        FxTable t;
        try {
            t = limit.get().uri("/api/limits/eod/fx").retrieve().body(FxTable.class);
        } catch (Exception e) {
            log.warn("limit-service FX table unreadable for a book aggregate ({})", e.getMessage());
            return FxSnapshot.unavailable("the FX table could not be read: " + UpstreamErrors.reason("limit-service", e));
        }
        if (t == null || t.rates() == null || t.rates().isEmpty()) {
            return FxSnapshot.unavailable("limit-service returned no FX rates");
        }
        Map<String, Double> rates = new TreeMap<>();
        t.rates().forEach((k, v) -> {
            String c = norm(k);
            if (c != null && v != null && v > 0 && Double.isFinite(v)) rates.put(c, v);
        });
        return new FxSnapshot(true, norm(t.base()), rates, t.lastRefreshedAt(), t.snapshotVersion(), null);
    }

    /** ISO code upper-cased, or null for a blank one. */
    public static String norm(String ccy) {
        return ccy == null || ccy.isBlank() ? null : ccy.trim().toUpperCase(Locale.ROOT);
    }

    /**
     * One read of the governed table: its base, the rate of every currency it governs (units of the base per
     * one unit of that currency), and the as-of and version a reader can pin.
     */
    public record FxSnapshot(boolean available, String base, Map<String, Double> rates, String asOf,
                             Long snapshotVersion, String unavailableReason) {

        public static FxSnapshot unavailable(String why) {
            return new FxSnapshot(false, null, Map.of(), null, null, why);
        }

        /**
         * Units of {@code to} per one unit of {@code from}. 1.0 for the same currency, which needs no table.
         * Null when either leg has no governed rate or the table could not be read. There is no default rate.
         */
        public Double rate(String from, String to) {
            String f = norm(from);
            String t = norm(to);
            if (f == null || t == null) return null;
            if (f.equals(t)) return 1.0;
            if (!available) return null;
            Double rf = rates.get(f);
            Double rt = rates.get(t);
            if (rf == null || rt == null || rt == 0) return null;
            return rf / rt;
        }
    }
}
