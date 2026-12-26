package com.helix.counterparty.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.List;
import java.util.Map;

/**
 * Theme P (week 4, P2c): READ-ONLY client of portfolio-service's SERVICE-only connected-exposure door
 * ({@code POST /api/portfolio/exposures/connected}), called as {@code system.counterparty-service}. Strict: an outage
 * or refusal is 502 {@code INDIVIDUAL_EXPOSURE_UNAVAILABLE} naming the upstream's reason — never an empty exposure.
 */
@Component
public class PortfolioClient {

    private static final Logger log = LoggerFactory.getLogger(PortfolioClient.class);
    public static final String ACTOR = "system.counterparty-service";

    private final RestClient client;

    public PortfolioClient(@Value("${PORTFOLIO_SERVICE_URL:http://localhost:8086}") String baseUrl) {
        this.client = HelixRestClients.build("counterparty.portfolio", baseUrl);
    }

    @SuppressWarnings("unchecked")
    public Map<String, Object> connected(List<Map<String, Object>> groups, String reportingCurrency) {
        try {
            Map<String, Object> body = new java.util.LinkedHashMap<>();
            body.put("groups", groups);
            if (reportingCurrency != null && !reportingCurrency.isBlank()) body.put("reportingCurrency", reportingCurrency.strip());
            Map<String, Object> out = client.post().uri("/api/portfolio/exposures/connected").header("X-Actor", ACTOR)
                    .body(body).retrieve().body(Map.class);
            if (out == null) throw new IllegalStateException("portfolio-service answered with no body");
            return out;
        } catch (org.springframework.web.client.RestClientResponseException e) {
            if (e.getStatusCode().value() == 400) {
                throw ApiException.badRequest(UpstreamErrors.reason("portfolio-service", e));
            }
            log.warn("portfolio-service connected exposures unreadable ({})", e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY, "INDIVIDUAL_EXPOSURE_UNAVAILABLE: the exposures of record could "
                    + "not be read (" + UpstreamErrors.reason("portfolio-service", e) + "); the person's exposure is not stated");
        } catch (RuntimeException e) {
            log.warn("portfolio-service connected exposures unreadable ({})", e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY, "INDIVIDUAL_EXPOSURE_UNAVAILABLE: the exposures of record could "
                    + "not be read (" + UpstreamErrors.reason("portfolio-service", e) + "); the person's exposure is not stated");
        }
    }
}
