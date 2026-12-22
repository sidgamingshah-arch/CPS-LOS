package com.helix.counterparty.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.List;
import java.util.Map;

/**
 * Reads master data from config-service (dedup rules, negative list, thresholds).
 * Degrades gracefully to conservative built-ins if config-service is unavailable.
 */
@Component
public class ConfigMasterClient {

    private static final Logger log = LoggerFactory.getLogger(ConfigMasterClient.class);

    private final RestClient client;

    public ConfigMasterClient(@Value("${helix.config-service.base-url}") String baseUrl) {
        this.client = HelixRestClients.build("counterparty.config", baseUrl);
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(Long id, String masterType, String recordKey, String jurisdiction,
                                  Map<String, Object> payload, String status, int version) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record RulePackDto(String code, int version, Map<String, Object> payload) {
    }

    /**
     * Re-KYC interval (months) for a jurisdiction + CDD tier, read from the CDD_TIERS rule pack
     * ({@code payload.rekyc_months.<TIER>} — E3). Degrades to the conservative RBI/CBUAE default
     * (ENHANCED 12 / STANDARD 24 / SIMPLIFIED 36) if config-service is unreachable or the key is
     * absent, so the sweep is deterministic regardless of config reachability.
     */
    /**
     * The CDD_TIERS rule-pack payload for a jurisdiction (E3): {@code enhanced_triggers},
     * {@code simplified_eligible}, {@code default_tier}, {@code rekyc_months}, … Degrades to the
     * built-in RBI/CBUAE tiering (triggers matching the historical hardcoded logic) if
     * config-service is unreachable, so tiering is deterministic regardless of reachability.
     */
    public Map<String, Object> cddTiers(String jurisdiction) {
        Map<String, Object> live = cddTiersFromConfig(jurisdiction, "using built-in tiering");
        if (live != null) return live;
        return Map.of(
                "enhanced_triggers", List.of("PEP", "HIGH_RISK_JURISDICTION", "ADVERSE_MEDIA", "COMPLEX_OWNERSHIP"),
                "simplified_eligible", List.of("LISTED_ENTITY", "REGULATED_FI"),
                "default_tier", "STANDARD");
    }

    /**
     * The ACTIVE CDD_TIERS pack payload as config-service returned it, or {@code null} when it is
     * unreachable or carries no payload (logged, with {@code fallbackNote} saying what the caller
     * does instead). Kept separate from {@link #cddTiers} so a caller that must LABEL its source —
     * {@link #uboThreshold} — can tell a value config stated from the built-in fallback map, which
     * {@code cddTiers} returns indistinguishably.
     */
    private Map<String, Object> cddTiersFromConfig(String jurisdiction, String fallbackNote) {
        try {
            RulePackDto pack = client.get().uri(uri -> uri.path("/api/rulepacks")
                            .queryParam("jurisdiction", jurisdiction)
                            .queryParam("type", "CDD_TIERS").build())
                    .retrieve().body(RulePackDto.class);
            if (pack != null && pack.payload() != null && !pack.payload().isEmpty()) {
                return pack.payload();
            }
            log.warn("config-service returned no CDD_TIERS payload for {}; {}", jurisdiction, fallbackNote);
        } catch (Exception e) {
            log.warn("config-service CDD_TIERS unavailable for {} ({}); {}",
                    jurisdiction, e.getMessage(), fallbackNote);
        }
        return null;
    }

    /** {@link UboThreshold#source()}: the value is the active CDD_TIERS pack's {@code ubo_threshold_pct}. */
    public static final String UBO_SOURCE_CDD_TIERS = "CDD_TIERS";
    /** {@link UboThreshold#source()}: config was unreachable or stated no usable value; 10% is used. */
    public static final String UBO_SOURCE_BUILT_IN = "BUILT_IN";
    /** The built-in UBO threshold in percent, used only when the CDD pack cannot supply one. */
    public static final double UBO_THRESHOLD_PCT_BUILT_IN = 10.0;

    /**
     * The beneficial-ownership threshold in force for a jurisdiction, and where it came from.
     *
     * @param fraction     the threshold as a FRACTION of ownership (0.10 = 10%), the unit the
     *                     effective-ownership maths and the UBO classification use
     * @param pct          the same threshold as the pack states it, in percent (10.0)
     * @param source       {@link #UBO_SOURCE_CDD_TIERS} or {@link #UBO_SOURCE_BUILT_IN}
     * @param jurisdiction the jurisdiction whose CDD pack was asked
     */
    public record UboThreshold(double fraction, double pct, String source, String jurisdiction) {
    }

    /**
     * The UBO threshold from the active CDD_TIERS pack ({@code payload.ubo_threshold_pct}, in
     * percent, divided by 100). Falls back to {@link #UBO_THRESHOLD_PCT_BUILT_IN} (10%), labelled
     * {@link #UBO_SOURCE_BUILT_IN} and logged, when config-service is unreachable, the pack states
     * no such key, or the value is not a percentage in (0, 100] — a 0% threshold would flag every
     * person, and a value above 100% none, so neither is applied silently. Both seeded packs
     * (IN-RBI, AE-CBUAE) state 10.0, so the classification is byte-identical to the former constant.
     */
    public UboThreshold uboThreshold(String jurisdiction) {
        Map<String, Object> live = cddTiersFromConfig(jurisdiction,
                "UBO threshold falls back to the built-in 10% (BUILT_IN)");
        if (live != null) {
            Object v = live.get("ubo_threshold_pct");
            if (v instanceof Number n && n.doubleValue() > 0.0 && n.doubleValue() <= 100.0) {
                return new UboThreshold(n.doubleValue() / 100.0, n.doubleValue(), UBO_SOURCE_CDD_TIERS,
                        jurisdiction);
            }
            log.warn("CDD_TIERS pack for {} states no usable ubo_threshold_pct ({}); UBO threshold falls "
                    + "back to the built-in 10% (BUILT_IN)", jurisdiction, v);
        }
        return new UboThreshold(UBO_THRESHOLD_PCT_BUILT_IN / 100.0, UBO_THRESHOLD_PCT_BUILT_IN,
                UBO_SOURCE_BUILT_IN, jurisdiction);
    }

    @SuppressWarnings("unchecked")
    public int reKycMonths(String jurisdiction, String tier) {
        int fallback = switch (tier == null ? "" : tier.toUpperCase()) {
            case "ENHANCED" -> 12;
            case "SIMPLIFIED" -> 36;
            default -> 24;   // STANDARD
        };
        try {
            RulePackDto pack = client.get().uri(uri -> uri.path("/api/rulepacks")
                            .queryParam("jurisdiction", jurisdiction)
                            .queryParam("type", "CDD_TIERS").build())
                    .retrieve().body(RulePackDto.class);
            if (pack == null || pack.payload() == null) return fallback;
            Object rk = pack.payload().get("rekyc_months");
            if (rk instanceof Map<?, ?> m) {
                Object v = ((Map<String, Object>) m).get(tier == null ? "" : tier.toUpperCase());
                if (v instanceof Number n) return n.intValue();
            }
            return fallback;
        } catch (Exception e) {
            log.warn("config-service CDD_TIERS unavailable for {} ({}); using fallback {}mo",
                    jurisdiction, e.getMessage(), fallback);
            return fallback;
        }
    }

    @SuppressWarnings("unchecked")
    public List<MasterRecordDto> listActive(String type) {
        try {
            MasterRecordDto[] arr = client.get().uri("/api/masters/{t}", type).retrieve().body(MasterRecordDto[].class);
            return arr == null ? List.of() : List.of(arr);
        } catch (Exception e) {
            log.warn("config-service master {} unavailable ({})", type, e.getMessage());
            return List.of();
        }
    }

    /**
     * Theme P: the ACTIVE record of a master type and key, read STRICTLY — null when config-service holds none (404),
     * a 502 naming config-service on any other failure (never a guessed default).
     */
    public MasterRecordDto activeStrict(String type, String key) {
        try {
            return client.get().uri("/api/masters/{t}/{k}", type, key).retrieve().body(MasterRecordDto.class);
        } catch (org.springframework.web.client.RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) return null;
            throw new com.helix.common.web.ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    com.helix.common.web.UpstreamErrors.reason("config-service", e) + " — " + type + " could not be read,"
                            + " so nothing was written");
        } catch (RuntimeException e) {
            throw new com.helix.common.web.ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    com.helix.common.web.UpstreamErrors.reason("config-service", e) + " — " + type + " could not be read,"
                            + " so nothing was written");
        }
    }

    /** One value of a CODE_VALUE domain as config-service's resolver serves it. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CodeValue(String code, String label, Integer sortOrder) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record CodeValueSet(String domain, String label, List<CodeValue> values) {
    }

    /**
     * Theme P: the ACTIVE codes of a CODE_VALUE domain ({@code GET /api/code-values/{domain}}), read STRICTLY — a 404
     * naming the record when config-service holds no active one (a stated absence, not an outage), a 502 on an outage
     * or an empty answer, never an invented list.
     */
    public List<CodeValue> codeValuesStrict(String domain) {
        CodeValueSet set;
        try {
            set = client.get().uri("/api/code-values/{d}", domain).retrieve().body(CodeValueSet.class);
        } catch (org.springframework.web.client.RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) {
                throw com.helix.common.web.ApiException.notFound("config-service holds no active CODE_VALUE/" + domain
                        + " record, so no " + domain + " code is governed; nothing was written");
            }
            throw new com.helix.common.web.ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    com.helix.common.web.UpstreamErrors.reason("config-service", e) + " — the " + domain
                            + " code list could not be read, so nothing was written");
        } catch (RuntimeException e) {
            throw new com.helix.common.web.ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    com.helix.common.web.UpstreamErrors.reason("config-service", e) + " — the " + domain
                            + " code list could not be read, so nothing was written");
        }
        if (set == null || set.values() == null) {
            throw new com.helix.common.web.ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "config-service answered the " + domain + " code list with no values, so nothing was written");
        }
        return set.values();
    }

    public Map<String, Object> dedupRules() {
        return listActive("DEDUP_RULES").stream().findFirst()
                .map(MasterRecordDto::payload)
                .orElse(Map.of("strategy", "NAME_AND_IDENTIFIER",
                        "identifierFields", List.of("registrationNo"), "nameMatchThreshold", 0.82));
    }

    public List<MasterRecordDto> negativeList() {
        return listActive("NEGATIVE_LIST");
    }

    /**
     * Theme I (review fix a-correctness-3): the ACTIVE NEGATIVE_LIST read STRICTLY — a 502 naming config-service on any
     * failure, never an empty list standing in for one that could not be read (an unread list is not a clean check).
     */
    public List<MasterRecordDto> negativeListStrict() {
        MasterRecordDto[] arr;
        try {
            arr = client.get().uri("/api/masters/{t}", "NEGATIVE_LIST").retrieve().body(MasterRecordDto[].class);
        } catch (RuntimeException e) {
            throw new com.helix.common.web.ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    com.helix.common.web.UpstreamErrors.reason("config-service", e) + " — NEGATIVE_LIST could not be read,"
                            + " so nothing was written");
        }
        if (arr == null) {
            throw new com.helix.common.web.ApiException(org.springframework.http.HttpStatus.BAD_GATEWAY,
                    "config-service answered NEGATIVE_LIST with no body, so nothing was written");
        }
        return List.of(arr);
    }

    /**
     * The counterparty RISK_FLAG catalogue (config-service master). Degrades to a built-in list
     * byte-identical to the seeded 6 flags so advisory screening stays deterministic when
     * config-service is unreachable. The WIRED (behaviour-driving) fields are the screening
     * parameters read by {@code ScreeningService}: {@code screeningListSource}/{@code defaultSeverity}/
     * {@code defaultScore}/{@code matchedAttributes}/{@code order}/{@code active}. {@code label},
     * {@code cddImpact} and {@code blocksKyc} are DESCRIPTIVE metadata — authoritative CDD tiering
     * is the CDD_TIERS rule pack and the KYC gate is severity-driven; they are not read from here.
     */
    public List<MasterRecordDto> riskFlags() {
        List<MasterRecordDto> live = listActive("RISK_FLAG");
        return live.isEmpty() ? RISK_FLAG_FALLBACK : live;
    }

    private static final List<MasterRecordDto> RISK_FLAG_FALLBACK = List.of(
            new MasterRecordDto(null, "RISK_FLAG", "PEP", null, Map.of(
                    "label", "Politically Exposed Person", "order", 10, "cddImpact", "ENHANCED",
                    "screeningListSource", "PEP", "defaultSeverity", "HIGH", "defaultScore", 0.92,
                    "matchedAttributes", List.of("name", "role:director", "jurisdiction:{country}"),
                    "blocksKyc", true, "active", true), "ACTIVE", 1),
            new MasterRecordDto(null, "RISK_FLAG", "ADVERSE_MEDIA", null, Map.of(
                    "label", "Adverse Media", "order", 20, "cddImpact", "ENHANCED",
                    "screeningListSource", "ADVERSE_MEDIA", "defaultSeverity", "MEDIUM", "defaultScore", 0.74,
                    "matchedAttributes", List.of("name", "topic:regulatory-investigation"),
                    "blocksKyc", true, "active", true), "ACTIVE", 1),
            new MasterRecordDto(null, "RISK_FLAG", "HIGH_RISK_JURISDICTION", null, Map.of(
                    "label", "High-Risk Jurisdiction", "order", 30, "cddImpact", "ENHANCED",
                    "screeningListSource", "OFAC", "defaultSeverity", "HIGH", "defaultScore", 0.68,
                    "matchedAttributes", List.of("name", "country:{country}"),
                    "blocksKyc", true, "active", true), "ACTIVE", 1),
            new MasterRecordDto(null, "RISK_FLAG", "COMPLEX_OWNERSHIP", null, Map.of(
                    "label", "Complex Ownership", "order", 40, "cddImpact", "ENHANCED",
                    "blocksKyc", false, "active", true), "ACTIVE", 1),
            new MasterRecordDto(null, "RISK_FLAG", "LISTED_ENTITY", null, Map.of(
                    "label", "Listed Entity", "order", 50, "cddImpact", "SIMPLIFIED",
                    "blocksKyc", false, "active", true), "ACTIVE", 1),
            new MasterRecordDto(null, "RISK_FLAG", "REGULATED_FI", null, Map.of(
                    "label", "Regulated Financial Institution", "order", 60, "cddImpact", "SIMPLIFIED",
                    "blocksKyc", false, "active", true), "ACTIVE", 1));

    /**
     * The BORROWER_PROFILE_POLICY for a jurisdiction+segment (R4-D): which of the seven profile
     * tabs are MANDATORY and which fields count toward each tab's completeness. Resolution
     * precedence over the master's recordKeys: {@code "<JUR>:<SEGMENT>"} → {@code "<JUR>"} →
     * {@code "DEFAULT"}; degrades to a built-in universal policy if config-service is unreachable or
     * seeds nothing, so the completeness gate is deterministic regardless of reachability.
     * Returns the resolved payload: {@code {label, jurisdiction, segment, tabs:[{key,label,fields:[{key,mandatory,hidden}]}]}}
     * (FIELD-LEVEL — R4-E). A pre-R4-E record with only tab-level {@code requiredFields} resolves to
     * zero mandatory fields under the field-level consumer, i.e. reverts to advisory; a fresh deploy
     * re-seeds the field-level shape, so this only matters for an in-place upgrade of an old DB.
     */
    public Map<String, Object> borrowerProfilePolicy(String jurisdiction, String segment) {
        List<MasterRecordDto> all = listActive("BORROWER_PROFILE_POLICY");
        if (!all.isEmpty()) {
            String jur = jurisdiction == null ? "" : jurisdiction;
            String seg = segment == null ? "" : segment;
            for (String key : List.of(jur + ":" + seg, jur, "DEFAULT")) {
                if (key.isBlank() || key.equals(":")) continue;
                for (MasterRecordDto r : all) {
                    if (key.equalsIgnoreCase(r.recordKey()) && r.payload() != null && !r.payload().isEmpty()) {
                        return r.payload();
                    }
                }
            }
        }
        return BORROWER_PROFILE_POLICY_FALLBACK;
    }

    /**
     * Built-in profile policy used only when config-service seeds no BORROWER_PROFILE_POLICY.
     * FIELD-LEVEL + fully ADVISORY (every tab has empty {@code fields}, so nothing is mandatory/
     * hidden) — a config-service outage can never gate CDD sign-off; enforcement only ever comes
     * from an explicit seeded/authored policy.
     */
    private static final Map<String, Object> BORROWER_PROFILE_POLICY_FALLBACK = Map.of(
            "label", "Built-in default profile policy (advisory)", "jurisdiction", "DEFAULT", "segment", "",
            "tabs", List.of(
                    tab("constitution", "Constitution & Registration"),
                    tab("addresses", "Addresses & Contact"),
                    tab("business", "Business Profile"),
                    tab("management", "Management & Governance"),
                    tab("ownership", "Ownership & Group"),
                    tab("banking", "Banking & Credit"),
                    tab("compliance", "Compliance & Regulatory")));

    private static Map<String, Object> tab(String key, String label) {
        return Map.of("key", key, "label", label, "fields", List.of());
    }

    public int draftCleanupMonths() {
        return listActive("DRAFT_CLEANUP").stream().findFirst()
                .map(r -> ((Number) r.payload().getOrDefault("months", 6)).intValue())
                .orElse(6);
    }

    public int inactivityDays() {
        return listActive("INACTIVITY_THRESHOLD").stream().findFirst()
                .map(r -> ((Number) r.payload().getOrDefault("days", 90)).intValue())
                .orElse(90);
    }
}
