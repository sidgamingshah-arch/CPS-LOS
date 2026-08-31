package com.helix.origination.client;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.LocalDate;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Read-only view of the platform FX rate table that limit-service's
 * {@code FxService} owns (base = INR). This is the SINGLE source of truth for
 * both currency levels:
 *
 * <ul>
 *   <li><b>Level 2 — system currency</b>: limit-service converts every limit /
 *       exposure amount into the INR base for aggregation (already in place).</li>
 *   <li><b>Level 1 — financial-analysis currency</b>: origination calls this to
 *       restate a borrower's multi-currency financials into one presentation
 *       currency so cross-period trends and cross-facility figures are
 *       comparable.</li>
 * </ul>
 *
 * <p>Rates are stored as base-per-unit-foreign on an INR base, so a cross-rate
 * {@code from -> to} is {@code rate(from) / rate(to)}. Degrades gracefully:
 * returns {@code null} when the table is unreachable or a currency is unknown,
 * and the caller turns that into a 400 currency-consistency error rather than
 * silently assuming 1.0.</p>
 */
@Component
public class FxRatesClient {

    private static final Logger log = LoggerFactory.getLogger(FxRatesClient.class);

    private final RestClient limit;
    private final RestClient config;

    public FxRatesClient(@Value("${helix.limit-service.base-url:http://localhost:8088}") String limitUrl,
                         @Value("${helix.config-service.base-url:http://localhost:8081}") String configUrl) {
        this.limit = RestClient.builder().baseUrl(limitUrl).build();
        this.config = RestClient.builder().baseUrl(configUrl).build();
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record FxView(String base, Map<String, Double> rates) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRow(String recordKey, Map<String, Object> payload, String status) {
    }

    /** Where a resolved rate came from — surfaced for transparency / audit. */
    public enum Source { SUPPLIED, DATED_MASTER, CURRENT_SPOT, SAME_CURRENCY, NONE }

    /** Current rate table (base + per-currency rate). Null when unreachable. */
    public FxView fxView() {
        try {
            return limit.get().uri("/api/limits/eod/fx").retrieve().body(FxView.class);
        } catch (Exception e) {
            log.warn("limit-service /eod/fx unavailable ({})", e.getMessage());
            return null;
        }
    }

    /**
     * Cross-rate to convert an amount in {@code from} into {@code to}:
     * {@code amount * crossRate(from, to)}. Returns 1.0 when the currencies
     * match, and {@code null} when either currency is unknown or the table is
     * unreachable (the caller must treat null as "no rate available").
     */
    public Double crossRate(String from, String to) {
        if (from == null || to == null) return null;
        String f = from.toUpperCase(Locale.ROOT);
        String t = to.toUpperCase(Locale.ROOT);
        if (f.equals(t)) return 1.0;
        FxView view = fxView();
        if (view == null || view.rates() == null) return null;
        Double rFrom = view.rates().get(f);
        Double rTo = view.rates().get(t);
        if (rFrom == null || rTo == null || rTo == 0.0) return null;
        return rFrom / rTo;
    }

    /**
     * Cross-rate to convert {@code from -> to} AS AT a period-end date, read from
     * the dated {@code FX_RATE} master (the historical authority for Level-1
     * analysis). Picks, for each leg, the rate with the greatest {@code asOf}
     * that is on or before the requested date — i.e. the rate prevailing at the
     * period-end. Returns {@code null} when either leg has no dated point on/before
     * the date, so the caller can fall back to the current spot rate.
     */
    public Double crossRateAsOf(String from, String to, LocalDate asOf) {
        return datedRates(from, to, asOf).closing();
    }

    /**
     * Cross-rate for the P&amp;L {@code from -> to} for the period ending {@code asOf}, read from the
     * {@code averageRateToInr} the dated {@code FX_RATE} master expresses. A statement translation
     * puts P&amp;L lines at the PERIOD AVERAGE rate and closing balances at the closing rate; this
     * reads the average leg only where the master actually states one.
     *
     * <p>Returns {@code null} whenever either leg has no stated average — the master expressing
     * only a closing rate is the common case, and the caller then applies the CLOSING rate to the
     * P&amp;L too and RECORDS that it did ({@code CLOSING_FALLBACK}). What it must never do is
     * invent an average, or quietly present a closing translation as an average one.
     */
    public Double averageCrossRateAsOf(String from, String to, LocalDate asOf) {
        return datedRates(from, to, asOf).average();
    }

    /** The dated closing and period-average cross-rates; either may be null (no stated point). */
    public record DatedRates(Double closing, Double average) {
        static final DatedRates NONE = new DatedRates(null, null);
    }

    /**
     * BOTH dated cross-rates from a SINGLE read of the {@code FX_RATE} master. The spread needs the
     * closing rate for balance-sheet stocks and the average rate for the P&amp;L, and it resolves
     * them for the same period in the same breath — from inside a write transaction holding the one
     * SQLite connection this service has. Fetching the master once per period rather than once per
     * rate halves the round-trips.
     */
    public DatedRates datedRates(String from, String to, LocalDate asOf) {
        if (from == null || to == null || asOf == null) return DatedRates.NONE;
        String f = from.toUpperCase(Locale.ROOT);
        String t = to.toUpperCase(Locale.ROOT);
        if (f.equals(t)) return new DatedRates(1.0, 1.0);
        List<MasterRow> rows = fxRateMasters();
        if (rows == null) return DatedRates.NONE;
        return new DatedRates(cross(rows, f, t, asOf, "rateToInr"),
                cross(rows, f, t, asOf, "averageRateToInr"));
    }

    /** One cross-rate from the named payload field; null when either leg has no such dated point. */
    private Double cross(List<MasterRow> rows, String from, String to, LocalDate asOf, String field) {
        Double rFrom = rateToInrAsOf(rows, from, asOf, field);
        Double rTo = rateToInrAsOf(rows, to, asOf, field);
        if (rFrom == null || rTo == null || rTo == 0.0) return null;
        return rFrom / rTo;
    }

    /**
     * INR-base rate for a currency at a date (latest dated point on/before asOf), read from the
     * named payload field. INR itself is the base, so it is 1.0 for every field.
     */
    private Double rateToInrAsOf(List<MasterRow> rows, String currency, LocalDate asOf, String field) {
        if ("INR".equals(currency)) return 1.0;
        Double best = null;
        LocalDate bestDate = null;
        for (MasterRow r : rows) {
            if (r.payload() == null) continue;
            Object ccy = r.payload().get("currency");
            if (ccy == null || !currency.equalsIgnoreCase(String.valueOf(ccy))) continue;
            LocalDate d = parseDate(r.payload().get("asOf"));
            if (d == null || d.isAfter(asOf)) continue;          // only points up to the period-end
            Object rate = r.payload().get(field);
            if (!(rate instanceof Number n)) continue;           // this point does not state the field
            if (bestDate == null || d.isAfter(bestDate)) {        // the most recent such point
                best = n.doubleValue(); bestDate = d;
            }
        }
        return best;
    }

    private List<MasterRow> fxRateMasters() {
        try {
            MasterRow[] arr = config.get().uri("/api/masters/FX_RATE").retrieve().body(MasterRow[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            log.warn("config-service FX_RATE master unavailable ({})", e.getMessage());
            return null;
        }
    }

    private static LocalDate parseDate(Object v) {
        if (v == null) return null;
        try { return LocalDate.parse(String.valueOf(v)); } catch (Exception e) { return null; }
    }
}
