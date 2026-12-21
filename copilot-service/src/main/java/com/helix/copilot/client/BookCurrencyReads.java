package com.helix.copilot.client;

import com.helix.common.http.HelixRestClients;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.List;
import java.util.Map;

/**
 * The currency of each booked exposure, read from portfolio-service's own exposure list. portfolio-service now
 * states its book aggregates ({@code /api/portfolio/summary}, the MIS composition, the concentration views) in ONE
 * named currency under a basis (SINGLE_CURRENCY / FX_CONVERTED at limit-service's governed FX / FX_UNAVAILABLE),
 * and the copilot quotes those as stated. This list is the fallback for a legacy upstream that names NO basis —
 * whose totals added INR, AED and USD without FX conversion — so a book-level answer can still tell a
 * single-currency sum from a mixed one; and {@link #currencyOf} gives one exposure's own currency (an ECL or peer
 * answer names it). GET only; a failed read is {@code null}, never an empty book.
 */
@Component
public class BookCurrencyReads {

    private static final Logger log = LoggerFactory.getLogger(BookCurrencyReads.class);

    private final RestClient portfolio;

    public BookCurrencyReads(@Value("${helix.portfolio-service.base-url}") String portfolioUrl) {
        this.portfolio = HelixRestClients.build("copilot.portfolio", portfolioUrl);
    }

    /** Every booked exposure (with its {@code currency} and computed {@code stage}), or null when unreadable. */
    @SuppressWarnings("unchecked")
    public List<Map<String, Object>> exposuresOrNull() {
        try {
            List<?> raw = portfolio.get().uri("/api/portfolio/exposures").retrieve().body(List.class);
            return raw == null ? List.of() : (List<Map<String, Object>>) raw;
        } catch (Exception e) {
            log.debug("copilot read failed /api/portfolio/exposures: {}", e.getMessage());
            return null;
        }
    }

    /** One booked exposure's currency, or null when the exposure (or its currency) cannot be read. */
    public String currencyOf(String reference) {
        try {
            Map<?, ?> e = portfolio.get().uri("/api/portfolio/exposures/{r}", reference).retrieve().body(Map.class);
            Object c = e == null ? null : e.get("currency");
            return c == null || String.valueOf(c).isBlank() ? null : String.valueOf(c).trim();
        } catch (Exception e) {
            log.debug("copilot read failed /api/portfolio/exposures/{}: {}", reference, e.getMessage());
            return null;
        }
    }
}
