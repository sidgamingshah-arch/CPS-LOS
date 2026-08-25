package com.helix.origination.client;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Reads master data from config-service for origination engines (today: the
 * syndication fee schedule). Degrades gracefully — callers supply conservative
 * built-in defaults when the master is absent.
 */
@Component
public class OriginationMasterClient {

    private static final Logger log = LoggerFactory.getLogger(OriginationMasterClient.class);

    /** How long a master listing is reused before re-fetching (per master type). */
    private static final long CACHE_TTL_MS = 60_000L;

    private final RestClient client;
    private final Map<String, CachedList> cache = new ConcurrentHashMap<>();

    public OriginationMasterClient(@Value("${helix.config-service.base-url}") String baseUrl) {
        this.client = RestClient.builder().baseUrl(baseUrl).build();
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(Long id, String masterType, String recordKey, String jurisdiction,
                                  Map<String, Object> payload, String status, int version) {
    }

    private record CachedList(long fetchedAtMs, List<MasterRecordDto> records) {
    }

    public List<MasterRecordDto> listActive(String type) {
        try {
            MasterRecordDto[] arr = client.get().uri("/api/masters/{t}", type).retrieve().body(MasterRecordDto[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            log.warn("config-service master {} unavailable ({}); using built-in defaults", type, e.getMessage());
            return List.of();
        }
    }

    /**
     * TTL-cached {@link #listActive}. Used by hot paths that resolve the same master per row —
     * a feed-driven revaluation fan-out would otherwise make one config-service round trip per
     * matched holding while holding origination's single SQLite connection. Reads only; a miss
     * still degrades gracefully to the empty list.
     */
    public List<MasterRecordDto> listActiveCached(String type) {
        CachedList hit = cache.get(type);
        long now = System.currentTimeMillis();
        if (hit != null && now - hit.fetchedAtMs() < CACHE_TTL_MS) {
            return hit.records();
        }
        List<MasterRecordDto> fresh = listActive(type);
        cache.put(type, new CachedList(now, fresh));
        return fresh;
    }

    /**
     * Conservative built-in LTV alert threshold, used only when config-service is unreachable or
     * the COLLATERAL_MASTER carries no {@code ltvThreshold} for the type. Kept at 0.80 so the
     * effective default is byte-identical to the constant it replaced.
     */
    public static final double DEFAULT_LTV_THRESHOLD = 0.80;

    /**
     * LTV alert threshold for a collateral type — a regime-specific value, so it lives in the
     * COLLATERAL_MASTER payload ({@code ltvThreshold}), never in a code constant. Resolution
     * order: the jurisdiction-scoped record for the type, the default (jurisdiction-less) record
     * for the type, a {@code DEFAULT}-keyed record, then the conservative built-in 0.80. Degrades
     * gracefully: a config-service outage returns the built-in rather than failing the revaluation.
     * The listing is TTL-cached because a feed fan-out resolves this once per matched holding.
     */
    public double ltvThreshold(String collateralType, String jurisdiction) {
        List<MasterRecordDto> all = listActiveCached("COLLATERAL_MASTER");
        String type = collateralType == null ? "" : collateralType.trim().toUpperCase(Locale.ROOT);
        MasterRecordDto typeOverride = null, typeDefault = null, globalOverride = null, globalDefault = null;
        for (MasterRecordDto m : all) {
            String recordKey = m.recordKey() == null ? "" : m.recordKey().trim().toUpperCase(Locale.ROOT);
            boolean jurisdictionMatch = jurisdiction != null && jurisdiction.equals(m.jurisdiction());
            boolean jurisdictionless = m.jurisdiction() == null || m.jurisdiction().isBlank();
            if (recordKey.equals(type) && !type.isEmpty()) {
                if (jurisdictionMatch) typeOverride = m;
                else if (jurisdictionless) typeDefault = m;
            } else if (recordKey.equals("DEFAULT")) {
                if (jurisdictionMatch) globalOverride = m;
                else if (jurisdictionless) globalDefault = m;
            }
        }
        for (MasterRecordDto candidate : new MasterRecordDto[]{typeOverride, typeDefault,
                globalOverride, globalDefault}) {
            Double v = candidate == null ? null : positiveFraction(candidate.payload());
            if (v != null) {
                return v;
            }
        }
        return DEFAULT_LTV_THRESHOLD;
    }

    /**
     * Reads {@code ltvThreshold} from a master payload as a FRACTION in (0, 1]. Anything else —
     * absent, unparseable, non-positive, or a percentage such as {@code 80} — is ignored with a
     * warning so the caller falls back to the conservative built-in. Silently accepting {@code 80}
     * would make {@code ltvAfter > threshold} unreachable and disable every LTV breach alert.
     */
    private static Double positiveFraction(Map<String, Object> payload) {
        Object raw = payload == null ? null : payload.get("ltvThreshold");
        Double v = null;
        if (raw instanceof Number n) {
            v = n.doubleValue();
        } else if (raw instanceof String s && !s.isBlank()) {
            try {
                v = Double.parseDouble(s.trim());
            } catch (NumberFormatException e) {
                log.warn("COLLATERAL_MASTER ltvThreshold '{}' is not a number; ignoring", s);
                return null;
            }
        }
        if (v == null) {
            return null;
        }
        if (v <= 0 || v > 1) {
            log.warn("COLLATERAL_MASTER ltvThreshold {} is not a fraction in (0,1] "
                    + "(percentages are not accepted); falling back to the built-in {}",
                    v, DEFAULT_LTV_THRESHOLD);
            return null;
        }
        return v;
    }

    /** Fee schedule for a jurisdiction, falling back to the default record, then built-ins. */
    public Map<String, Object> syndicationFees(String jurisdiction) {
        List<MasterRecordDto> all = listActive("SYNDICATION_FEE_MASTER");
        MasterRecordDto def = null, override = null;
        for (MasterRecordDto m : all) {
            String j = m.jurisdiction();
            if (jurisdiction != null && jurisdiction.equals(j)) override = m;
            else if (j == null || j.isBlank()) def = m;
        }
        MasterRecordDto pick = override != null ? override : def;
        if (pick != null && pick.payload() != null) return pick.payload();
        return Map.of("arrangementFeeBps", 75.0, "underwritingFeeBps", 25.0,
                "agencyFeeBps", 10.0, "participationFeeBps", 30.0);
    }
}
