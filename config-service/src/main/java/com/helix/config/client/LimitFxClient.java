package com.helix.config.client;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.net.http.HttpClient;
import java.time.Duration;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Reads which currencies limit-service's FX table can quote ({@code GET /api/limits/eod/fx}: its base plus
 * every rate key) — the table decision-service converts every facility through when it routes a deal in a
 * DOA_MATRIX's currency. Used only by the DOA_MATRIX gate, at draft and at sign-off.
 *
 * <p>NEVER called inside a config-service transaction (one-connection SQLite pool). Unreachable or empty is
 * a 502: the matrix currency cannot be verified, so the draft / sign-off is refused rather than passed
 * unverified (fail closed) — nothing is written.</p>
 */
@Component
public class LimitFxClient {

    private static final Logger log = LoggerFactory.getLogger(LimitFxClient.class);

    private final RestClient http;
    private final String baseUrl;

    public LimitFxClient(@Value("${helix.limit-service.base-url:http://localhost:8088}") String baseUrl) {
        JdkClientHttpRequestFactory factory = new JdkClientHttpRequestFactory(
                HttpClient.newBuilder()
                        .version(HttpClient.Version.HTTP_1_1)
                        .connectTimeout(Duration.ofSeconds(3)).build());
        factory.setReadTimeout(Duration.ofSeconds(10));
        this.http = RestClient.builder().requestFactory(factory).baseUrl(baseUrl).build();
        this.baseUrl = baseUrl;
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record FxView(String base, Map<String, Double> rates) {
    }

    /** The quotable currencies (upper-cased). 502 when the table cannot be read or names nothing. */
    public Set<String> quotableCurrencies() {
        FxView fx;
        try {
            fx = http.get().uri("/api/limits/eod/fx").retrieve().body(FxView.class);
        } catch (Exception e) {
            log.warn("limit-service FX table unavailable at {}: {}", baseUrl, e.toString());
            throw unavailable("could not be read (" + e.getClass().getSimpleName() + ")");
        }
        Set<String> out = new TreeSet<>();
        if (fx != null) {
            if (fx.base() != null && !fx.base().isBlank()) out.add(fx.base().trim().toUpperCase(Locale.ROOT));
            if (fx.rates() != null) {
                fx.rates().forEach((k, v) -> {
                    if (k != null && v != null && v > 0) out.add(k.trim().toUpperCase(Locale.ROOT));
                });
            }
        }
        if (out.isEmpty()) throw unavailable("answered with no currency");
        return out;
    }

    private ApiException unavailable(String why) {
        return new ApiException(HttpStatus.BAD_GATEWAY, "limit-service's FX table (" + baseUrl
                + "/api/limits/eod/fx) " + why + ", so the DOA_MATRIX currency cannot be verified as quotable — "
                + "the DOA_MATRIX draft / sign-off is refused and nothing was written. The active pack is "
                + "unaffected; retry when limit-service is back.");
    }
}
