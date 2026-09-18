package com.helix.limit.client;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** Reads the deal's facility/sub-limit structure and exposure norms to build the limit tree. */
@Component
public class LimitUpstreamClient {

    private static final Logger log = LoggerFactory.getLogger(LimitUpstreamClient.class);

    private final RestClient origination;
    private final RestClient config;

    /**
     * Both clients carry EXPLICIT connect and read timeouts.
     *
     * <p>Without them a peer that accepts the socket and never replies blocks the caller forever —
     * and every caller here runs inside a {@code @Transactional} method holding limit-service's
     * SINGLE Hikari connection (SQLite is single-writer, so the pool size is 1). One hung config or
     * origination read would therefore stall every concurrent {@code /validate},
     * {@code /utilise} and {@code /build} in the service, not just its own request. A bounded read
     * that FAILS is recoverable — each method below degrades to a conservative fallback and says so
     * — while an unbounded one is not. {@code FacilityTypeResolver} carries the same timeouts for
     * the same reason.</p>
     */
    public LimitUpstreamClient(@Value("${helix.origination-service.base-url}") String originationUrl,
                               @Value("${helix.config-service.base-url}") String configUrl,
                               @Value("${helix.limit.upstream.connect-timeout-ms:3000}") int connectTimeoutMs,
                               @Value("${helix.limit.upstream.read-timeout-ms:5000}") int readTimeoutMs) {
        this.origination = RestClient.builder().baseUrl(originationUrl)
                .requestFactory(timeouts(connectTimeoutMs, readTimeoutMs)).build();
        this.config = RestClient.builder().baseUrl(configUrl)
                .requestFactory(timeouts(connectTimeoutMs, readTimeoutMs)).build();
    }

    private static SimpleClientHttpRequestFactory timeouts(int connectMs, int readMs) {
        SimpleClientHttpRequestFactory rf = new SimpleClientHttpRequestFactory();
        rf.setConnectTimeout(Duration.ofMillis(connectMs));
        rf.setReadTimeout(Duration.ofMillis(readMs));
        return rf;
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record SublimitDto(Long id, int ordinal, String code, String productType, double amount,
                              String currency, Integer tenorMonths, String purpose,
                              String interchangeableGroup, boolean fungible) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record FacilityDto(Long id, String reference, int ordinal, boolean primary, String facilityType,
                              double amount, String currency, int tenorMonths, String purpose, Double indicativeRate,
                              List<SublimitDto> sublimits) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CreditInputsDto(String applicationReference, String counterpartyRef, String counterpartyName,
                                  String jurisdiction, String segment, String currency) {
    }

    public List<FacilityDto> facilities(String reference) {
        try {
            FacilityDto[] arr = origination.get().uri("/api/applications/{r}/facilities/view", reference)
                    .retrieve().body(FacilityDto[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "origination-service unavailable: " + e.getMessage());
        }
    }

    public CreditInputsDto creditInputs(String reference) {
        try {
            return origination.get().uri("/api/applications/{r}/credit-inputs", reference)
                    .retrieve().body(CreditInputsDto.class);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "origination-service unavailable: " + e.getMessage());
        }
    }

    /**
     * The governed {@code FACILITY_MASTER} rows a limit-tree build needs, keyed by facility type:
     * {@code classification} (FUND_BASED / NON_FUND_BASED) and {@code type}
     * (REVOLVING / NON_REVOLVING).
     *
     * @param classification fund/non-fund by record key; empty when config could not be read
     * @param revolvingType  REVOLVING / NON_REVOLVING by record key; empty when config could not be read
     * @param read           whether config ANSWERED. False is an outage; true with an empty map is
     *                       a reachable config with nothing authored. The two look identical in the
     *                       maps and must not be conflated — an outage is why a determination is
     *                       missing, an authoring gap is a different thing to fix.
     */
    public record FacilityMaster(Map<String, String> classification, Map<String, String> revolvingType,
                                 boolean read) {

        /** Config could not be read at all — no rows, and say so. */
        public static FacilityMaster unavailable() {
            return new FacilityMaster(Map.of(), Map.of(), false);
        }
    }

    /**
     * Reads {@code FACILITY_MASTER} ONCE per tree build and returns both fields it carries.
     *
     * <p>Read from config rather than a local table on purpose: limit-service also carries a
     * hard-coded REVOLVING set as a last resort, and adding a SECOND local copy of facility
     * knowledge is how the two drift apart. The config master is the single source of truth that
     * risk-service and origination-service already resolve against, and it is the only one a bank
     * can extend for a brand-new product without a code change.</p>
     *
     * <p>Both fields come from ONE call deliberately: fetching {@code type} separately would double
     * the round trips and — worse — let the two answers about one product come from two different
     * reads, so an outage between them could classify a node from config while deciding its
     * revolving-ness from the built-in set.</p>
     *
     * <h3>Jurisdiction</h3>
     * {@code /api/masters/FACILITY_MASTER} returns the active records for EVERY jurisdiction, and a
     * record key is only unique WITHIN one. Keying the maps by {@code recordKey} alone therefore let
     * a jurisdiction-scoped override and the shared default collide, with the last row in the
     * response silently winning — so one regime's {@code NON_REVOLVING} override could decide
     * {@code revolving} for every regime's deals while the node claimed governed provenance. Rows
     * are consequently filtered to the deal's own jurisdiction plus the unscoped default, and a
     * scoped row WINS over the default for a deal in that jurisdiction. A row scoped to a different
     * jurisdiction is ignored outright. Every shipped {@code FACILITY_MASTER} row is unscoped, so
     * this is byte-identical today and merely deterministic instead of order-dependent.
     *
     * @param jurisdiction the deal's jurisdiction; null or blank considers only unscoped rows
     *
     * <p>{@link FacilityMaster#unavailable()} on any failure, so a node's classification is left
     * null (unknown) exactly as it was before this call existed — a config outage must not block
     * building a limit tree — while {@code read = false} records that the silence was an outage.</p>
     */
    @SuppressWarnings("unchecked")
    public FacilityMaster facilityMaster(String jurisdiction) {
        String want = jurisdiction == null ? null : jurisdiction.trim();
        Map<String, String> classification = new java.util.LinkedHashMap<>();
        Map<String, String> revolvingType = new java.util.LinkedHashMap<>();
        // PER FIELD, not per record: a jurisdiction row that carries only `type` must not suppress
        // the shared default's `classification`. Suppressing per record would leave a node
        // unclassified while portfolio-service's PortfolioUpstreamClient — which overrides per
        // field — classified the SAME deal, so the two services would disagree about one product.
        Set<String> scopedClassification = new java.util.HashSet<>();
        Set<String> scopedType = new java.util.HashSet<>();
        try {
            List<Map<String, Object>> rows = config.get().uri("/api/masters/{t}", "FACILITY_MASTER")
                    .retrieve().body(List.class);
            if (rows == null) {
                // No parseable body is NOT "reachable, nothing authored" — that state answers with
                // an EMPTY LIST, which falls through below as read = true with zero rows. A null
                // body means we did not actually read the master, and reporting it as read would let
                // re-resolution audit a decision it never made.
                log.warn("config FACILITY_MASTER returned no parseable body; treating the master as "
                        + "UNREAD rather than as authored-empty");
                return FacilityMaster.unavailable();
            }
            // Two passes so the winner never depends on response order: the deal's own jurisdiction
            // first, then the unscoped default for keys it did not answer.
            for (boolean scopedPass : new boolean[] {true, false}) {
                for (Map<String, Object> r : rows) {
                    Object key = r.get("recordKey");
                    if (key == null || !(r.get("payload") instanceof Map<?, ?> pl)) continue;
                    String jur = r.get("jurisdiction") == null ? null
                            : String.valueOf(r.get("jurisdiction")).trim();
                    boolean scoped = jur != null && !jur.isEmpty();
                    if (scopedPass) {
                        if (!scoped || want == null || want.isEmpty() || !jur.equalsIgnoreCase(want)) continue;
                    } else if (scoped) {
                        continue;                                  // a foreign scope: never applies
                    }
                    String k = String.valueOf(key);
                    Object cls = pl.get("classification");
                    if (cls != null && (scopedPass || !scopedClassification.contains(k))) {
                        classification.put(k, String.valueOf(cls));
                        if (scopedPass) scopedClassification.add(k);
                    }
                    Object type = pl.get("type");
                    if (type != null && (scopedPass || !scopedType.contains(k))) {
                        revolvingType.put(k, String.valueOf(type));
                        if (scopedPass) scopedType.add(k);
                    }
                }
            }
        } catch (Exception e) {
            log.warn("config FACILITY_MASTER unavailable ({}); limit nodes keep an unknown "
                    + "fund/non-fund classification and an UNDETERMINED revolving provenance",
                    e.getMessage());
            return FacilityMaster.unavailable();
        }
        return new FacilityMaster(classification, revolvingType, true);
    }

    /** Exposure-norm percentages + capital base from the active rule pack (with fallback). */
    @SuppressWarnings("unchecked")
    public Map<String, Object> exposureNorms(String jurisdiction) {
        try {
            Map<String, Object> pack = config.get().uri(uri -> uri.path("/api/rulepacks")
                            .queryParam("jurisdiction", jurisdiction).queryParam("type", "EXPOSURE_LIMITS").build())
                    .retrieve().body(Map.class);
            if (pack != null && pack.get("payload") instanceof Map<?, ?> p) {
                return (Map<String, Object>) p;
            }
        } catch (Exception e) {
            log.warn("config EXPOSURE_LIMITS/{} unavailable ({}); using fallback", jurisdiction, e.getMessage());
        }
        return Map.of("single_name_pct_capital", 0.15, "connected_group_pct_capital", 0.25,
                "sector_cap_pct_portfolio", 0.20, "geography_cap_pct_portfolio", 0.30,
                "capital_base", 50_000_000_000d);
    }
}
