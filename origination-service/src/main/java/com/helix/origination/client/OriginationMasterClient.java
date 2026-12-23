package com.helix.origination.client;

import com.helix.common.http.HelixRestClients;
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

    /** Theme T (review e-governance-4): classifies a FACILITY_TYPE value strictly; absent only without config-service. */
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    private com.helix.common.facility.FacilityTypeResolver facilityTypes;

    public OriginationMasterClient(@Value("${helix.config-service.base-url}") String baseUrl) {
        this.client = HelixRestClients.build("origination.config", baseUrl);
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
     * {@link #listActive} that FAILS CLOSED: an outage is 502 naming config-service, never an empty list
     * (BDB H.1 — an unreadable eligibility policy must not read as "no policy applies").
     */
    public List<MasterRecordDto> listActiveStrict(String type) {
        try {
            MasterRecordDto[] arr = client.get().uri("/api/masters/{t}", type).retrieve().body(MasterRecordDto[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            throw new com.helix.common.web.ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    com.helix.common.web.UpstreamErrors.reason("config-service", e) + " — the " + type
                            + " master cannot be read, so nothing is evaluated");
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
     * Drops the TTL-cached master listings so the very next read re-fetches from config-service.
     *
     * <p>Exposed because the collateral monitoring thresholds are config, not code: an admin who
     * re-authors the COLLATERAL_MASTER (or a CODE_VALUE band set) must see the trigger move now,
     * not up to {@value #CACHE_TTL_MS}ms later. Same reason the AI-governance and RBAC clients
     * expose a cache-invalidate hook. Reads only — invalidating writes nothing and can never
     * change a figure.
     */
    public void invalidate() {
        cache.clear();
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
        Double authored = authoredLtvThreshold(collateralType, jurisdiction);
        return authored != null ? authored : DEFAULT_LTV_THRESHOLD;
    }

    /**
     * The AUTHORED LTV threshold, or {@code null} when no record in the chain carries a usable one
     * (including when config-service is unreachable). Split out from {@link #ltvThreshold} so a
     * caller that must report WHERE its threshold came from can tell a real COLLATERAL_MASTER value
     * from the conservative built-in — stamping "COLLATERAL_MASTER.ltvThreshold" onto an examiner-
     * facing record when the master carries nothing would be a false provenance claim.
     */
    public Double authoredLtvThreshold(String collateralType, String jurisdiction) {
        for (MasterRecordDto candidate : collateralMasterChain(collateralType, jurisdiction)) {
            Double v = positiveFraction(candidate.payload());
            if (v != null) {
                return v;
            }
        }
        return null;
    }

    /**
     * The COLLATERAL_MASTER records that may carry a value for this collateral type, in resolution
     * order: the jurisdiction-scoped record for the type, the jurisdiction-less record for the
     * type, a jurisdiction-scoped {@code DEFAULT} record, then a jurisdiction-less {@code DEFAULT}.
     * A candidate that does not carry the key being looked up falls through to the next, so a
     * type record need only state what it overrides. Never null; empty on a config outage.
     */
    private List<MasterRecordDto> collateralMasterChain(String collateralType, String jurisdiction) {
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
        List<MasterRecordDto> chain = new java.util.ArrayList<>(4);
        for (MasterRecordDto m : new MasterRecordDto[]{typeOverride, typeDefault, globalOverride, globalDefault}) {
            if (m != null) {
                chain.add(m);
            }
        }
        return chain;
    }

    /**
     * A POSITIVE numeric monitoring threshold from the COLLATERAL_MASTER — e.g.
     * {@code valuationMaxAgeDays}, {@code insuranceExpiryWarnDays}, {@code perfectionMaxDays} —
     * resolved through the same chain as {@link #ltvThreshold}.
     *
     * <p>Returns {@code null} when no record in the chain carries the key, and the caller's
     * contract for that is deliberate: <b>the corresponding monitoring check does not run</b>. A
     * collateral trigger exists because a bank configured it, so there is no built-in age or
     * overdue constant to fall back to — an unconfigured check is reported as SKIPPED (with the
     * key that would enable it) rather than silently firing on an invented default.
     */
    public Double collateralThresholdDays(String key, String collateralType, String jurisdiction) {
        for (MasterRecordDto candidate : collateralMasterChain(collateralType, jurisdiction)) {
            Double v = positiveNumber(candidate.payload(), key);
            if (v != null) {
                return v;
            }
        }
        return null;
    }

    /**
     * Codes of a governed CODE_VALUE band set (e.g. {@code CLIMATE_PHYSICAL_RISK_BAND}), in the
     * order the master declares them. Empty when the domain is not authored — the caller then
     * accepts a free-text value and records that it was NOT validated against a governed set,
     * rather than inventing a band list in code.
     */
    public List<String> codeValueCodes(String domain) {
        if (domain == null || domain.isBlank()) {
            return List.of();
        }
        for (MasterRecordDto m : listActiveCached("CODE_VALUE")) {
            if (m.recordKey() == null || !m.recordKey().equalsIgnoreCase(domain) || m.payload() == null) {
                continue;
            }
            Object raw = m.payload().get("values");
            if (!(raw instanceof List<?> list)) {
                continue;
            }
            List<String> codes = new java.util.ArrayList<>();
            for (Object o : list) {
                if (o instanceof Map<?, ?> v && v.get("code") != null) {
                    String code = String.valueOf(v.get("code")).trim();
                    if (!code.isEmpty()) {
                        codes.add(code);
                    }
                }
            }
            return List.copyOf(codes);
        }
        return List.of();
    }

    /**
     * Theme I: the codes of a CODE_VALUE domain, read FRESH and STRICTLY (an outage is 502, never an empty list) — for a
     * check that refuses a value (a source channel). Empty when the domain is not authored, and also when every value
     * authored was withheld from an unscoped reader: a check that must tell the two apart reads
     * {@link #codeValueUnscopedStrict}.
     */
    public List<String> codeValueCodesStrict(String domain) {
        return codeValueUnscopedStrict(domain).codes();
    }

    /**
     * Review e-r2-3: what an UNSCOPED reader (a channel's intake) may take from a CODE_VALUE domain (its codes), and
     * how many active values the bank authored that this read withheld from it (scoped to jurisdictions, or an Islamic
     * contract). An authored list withheld to nothing ({@code codes} empty, {@code withheld} above 0) is not "no list
     * authored", which is {@code codes} empty with nothing withheld.
     */
    public record UnscopedCodes(List<String> codes, int withheld) { }

    /** {@link #codeValueCodesStrict}'s read, with the count of authored values it withheld (review e-r2-3). */
    public UnscopedCodes codeValueUnscopedStrict(String domain) {
        for (MasterRecordDto m : listActiveStrict("CODE_VALUE")) {
            if (m.recordKey() == null || !m.recordKey().equalsIgnoreCase(domain) || m.payload() == null) continue;
            if (!(m.payload().get("values") instanceof List<?> list)) continue;
            List<String> codes = new java.util.ArrayList<>();
            int withheld = 0;
            for (Object o : list) {
                if (o instanceof Map<?, ?> v && v.get("code") != null && !Boolean.FALSE.equals(v.get("active"))) {
                    // Theme T (T1c): a value scoped to jurisdictions is offered only through the jurisdiction-aware
                    // read, never to an unscoped reader (a channel's intake): skipped here.
                    if (v.get("jurisdictions") instanceof List<?> js && !js.isEmpty()) {
                        withheld++;
                        continue;
                    }
                    String code = String.valueOf(v.get("code")).trim();
                    if (!code.isEmpty()) codes.add(code);
                }
            }
            if ("FACILITY_TYPE".equalsIgnoreCase(domain) && !codes.isEmpty()) {
                // Review e-governance-4 (defence in depth): an unscoped value that is an Islamic contract under the live
                // vocabulary (read strictly: an outage is 502) is not offered to an unscoped reader either.
                Map<String, com.helix.common.facility.IslamicContract> islamic =
                        com.helix.common.facility.IslamicContract.classifyStrict(facilityTypes, codes);
                int before = codes.size();
                codes.removeIf(c -> islamic.get(c) != null);
                withheld += before - codes.size();
            }
            return new UnscopedCodes(List.copyOf(codes), withheld);
        }
        return new UnscopedCodes(List.of(), 0);
    }

    /**
     * Review e-r2-3: the Islamic contract a facility type is under the live vocabulary, or null for a conventional
     * one, read STRICTLY (an unreadable vocabulary is 502, never conventional).
     */
    public com.helix.common.facility.IslamicContract islamicContractStrict(String facilityType) {
        return com.helix.common.facility.IslamicContract.ofStrict(facilityTypes, facilityType);
    }

    /**
     * A BOOLEAN flag from the COLLATERAL_MASTER — e.g. {@code chargeRegistrable} — resolved through
     * the same chain as {@link #ltvThreshold}.
     *
     * <p>Returns {@code null} when no record in the chain carries the key, and the caller's contract
     * for that is deliberate: it must report that the value was ASSUMED rather than authored. The
     * charge-posture report relies on this — excusing an unsearched holding on the strength of an
     * unconfigured default would be exactly the over-claim that report exists to prevent, so a
     * missing flag is surfaced as an assumption, not silently resolved.
     */
    public Boolean collateralFlag(String key, String collateralType, String jurisdiction) {
        for (MasterRecordDto candidate : collateralMasterChain(collateralType, jurisdiction)) {
            Boolean v = booleanValue(candidate.payload(), key);
            if (v != null) {
                return v;
            }
        }
        return null;
    }

    /**
     * Reads {@code key} from a master payload as a boolean. Accepts a real boolean and the string
     * forms {@code true}/{@code false}/{@code yes}/{@code no}/{@code Y}/{@code N}; anything else is
     * {@code null} (with a warning) so the chain falls through rather than coercing an unintended
     * value into {@code false}.
     */
    private static Boolean booleanValue(Map<String, Object> payload, String key) {
        Object raw = payload == null ? null : payload.get(key);
        if (raw instanceof Boolean b) {
            return b;
        }
        if (raw instanceof String s && !s.isBlank()) {
            String v = s.trim().toLowerCase(Locale.ROOT);
            if (v.equals("true") || v.equals("yes") || v.equals("y")) {
                return Boolean.TRUE;
            }
            if (v.equals("false") || v.equals("no") || v.equals("n")) {
                return Boolean.FALSE;
            }
            log.warn("COLLATERAL_MASTER {} '{}' is not a boolean; ignoring", key, s);
        }
        return null;
    }

    /**
     * Reads {@code key} from a master payload as a strictly positive number. Anything else —
     * absent, unparseable or non-positive — is {@code null} so the chain falls through. Unlike
     * {@link #positiveFraction} there is no (0,1] ceiling: these values are day counts.
     */
    private static Double positiveNumber(Map<String, Object> payload, String key) {
        Object raw = payload == null ? null : payload.get(key);
        Double v = null;
        if (raw instanceof Number n) {
            v = n.doubleValue();
        } else if (raw instanceof String s && !s.isBlank()) {
            try {
                v = Double.parseDouble(s.trim());
            } catch (NumberFormatException e) {
                log.warn("COLLATERAL_MASTER {} '{}' is not a number; ignoring", key, s);
                return null;
            }
        }
        if (v == null) {
            return null;
        }
        if (v <= 0) {
            log.warn("COLLATERAL_MASTER {} {} is not positive; ignoring", key, v);
            return null;
        }
        return v;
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
