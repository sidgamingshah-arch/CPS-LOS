package com.helix.counterparty.client;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;

/**
 * Config reads for the external-rating register (R10-I). Three things come from config-service and
 * NONE of them is a code constant:
 *
 * <ul>
 *   <li>{@code EXTERNAL_RATING_EQUIVALENCE} master — one record per agency, mapping that agency's
 *       OWN scale values onto the platform's internal master ladder (the notch equivalence).</li>
 *   <li>{@code EXTERNAL_RATING_POLICY} master — which live rating is selected when several agencies
 *       rate the same obligor, and whether a human acceptance is required before a rating may feed
 *       the deterministic ECRA capital path.</li>
 *   <li>{@code ECRA_MAPPING} rule pack — the EXISTING capital pack. It is read, never written: this
 *       client only asks it what bucket/weight it states for a grade.</li>
 * </ul>
 *
 * <p><b>Fail-safe, deliberately asymmetric fallbacks.</b> There is NO built-in equivalence table.
 * If config-service is unreachable or authors no equivalence for an agency, every value from that
 * agency resolves UNMAPPED, so NOTHING feeds the ECRA path and the authoritative capital figure
 * stays exactly where the internal grade puts it. A hardcoded fallback ladder would be the one
 * fallback that could silently move a risk weight during a config outage, which is precisely what
 * the governance invariant forbids. The POLICY fallback, by contrast, is the CONSERVATIVE choice
 * (gate ON, worst live rating wins), because it can only ever narrow what feeds capital.
 */
@Component
public class ExternalRatingConfigClient {

    private static final Logger log = LoggerFactory.getLogger(ExternalRatingConfigClient.class);

    /** Master type holding the per-agency notch equivalence (recordKey = agency code). */
    public static final String EQUIVALENCE_MASTER = "EXTERNAL_RATING_EQUIVALENCE";

    /** Master type holding the selection + acceptance-gate policy (recordKey = DEFAULT / jurisdiction). */
    public static final String POLICY_MASTER = "EXTERNAL_RATING_POLICY";

    /**
     * The platform's internal master rating ladder, best→worst — a MIRROR of risk-service's
     * {@code MasterScale.GRADES}. This is the platform's own scale (jurisdiction-agnostic), not a
     * regime parameter, so a built-in is correct; a deployment may still override it via the policy
     * master's {@code internalLadder}. A mapped value that is not on the ladder is rejected as
     * UNMAPPED rather than snapped onto a nearby grade.
     */
    public static final List<String> DEFAULT_INTERNAL_LADDER =
            List.of("AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D");

    private final RestClient client;

    public ExternalRatingConfigClient(@Value("${helix.config-service.base-url}") String baseUrl) {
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
     * The authored notch equivalence for one agency, resolved jurisdiction-aware
     * (override → default). Empty when config-service is unreachable or nothing is authored —
     * the caller must then treat every value from that agency as UNMAPPED.
     */
    public Optional<MasterRecordDto> equivalence(String agencyCode, String jurisdiction) {
        if (agencyCode == null || agencyCode.isBlank()) {
            return Optional.empty();
        }
        try {
            MasterRecordDto rec = client.get()
                    .uri(uri -> uri.path("/api/masters/{t}/{k}")
                            .queryParam("jurisdiction", jurisdiction == null ? "" : jurisdiction)
                            .build(EQUIVALENCE_MASTER, agencyCode.toUpperCase()))
                    .retrieve().body(MasterRecordDto.class);
            if (rec == null || rec.payload() == null || rec.payload().isEmpty()) {
                return Optional.empty();
            }
            return Optional.of(rec);
        } catch (HttpClientErrorException.NotFound e) {
            // NOT an outage: config-service answered, and the answer is "nobody has authored an
            // equivalence for this agency". Logged at DEBUG so a genuine outage (below, at WARN)
            // stays distinguishable — that distinction is the whole point of this class.
            log.debug("no {} authored for agency {} — its ratings stay UNMAPPED",
                    EQUIVALENCE_MASTER, agencyCode);
            return Optional.empty();
        } catch (Exception e) {
            // Fail-safe: no equivalence => UNMAPPED => nothing feeds capital. Never guessed.
            log.warn("config-service {} UNREACHABLE for agency {} ({}); ratings stay UNMAPPED",
                    EQUIVALENCE_MASTER, agencyCode, e.getMessage());
            return Optional.empty();
        }
    }

    /**
     * The selection + acceptance policy, jurisdiction-aware. Degrades to the CONSERVATIVE built-in
     * (human acceptance required, the worst live rating wins, issuer ratings preferred) — a
     * fallback that can only narrow what reaches the capital path.
     */
    public Map<String, Object> policy(String jurisdiction) {
        try {
            MasterRecordDto rec = client.get()
                    .uri(uri -> uri.path("/api/masters/{t}/{k}")
                            .queryParam("jurisdiction", jurisdiction == null ? "" : jurisdiction)
                            .build(POLICY_MASTER, "DEFAULT"))
                    .retrieve().body(MasterRecordDto.class);
            if (rec != null && rec.payload() != null && !rec.payload().isEmpty()) {
                return rec.payload();
            }
        } catch (HttpClientErrorException.NotFound e) {
            log.debug("no {} authored — using the conservative built-in policy", POLICY_MASTER);
        } catch (Exception e) {
            log.warn("config-service {} UNREACHABLE ({}); using the conservative built-in policy",
                    POLICY_MASTER, e.getMessage());
        }
        return POLICY_FALLBACK;
    }

    /** Conservative built-in policy — gate ON, worst live rating wins, issuer ratings preferred. */
    public static final Map<String, Object> POLICY_FALLBACK = Map.of(
            "requireHumanAcceptance", true,
            "selection", "MOST_CONSERVATIVE",
            "ratingTypePreference", "ISSUER",
            "internalLadder", DEFAULT_INTERNAL_LADDER);

    /**
     * The EXISTING {@code ECRA_MAPPING} rule pack for a jurisdiction, read-only. Empty when
     * config-service is unreachable — the caller then reports NO ECRA resolution rather than
     * inventing a risk weight (the authoritative capital figure is risk-service's, computed from
     * this same pack; this client never writes it).
     */
    public Optional<RulePackDto> ecraPack(String jurisdiction) {
        try {
            RulePackDto pack = client.get()
                    .uri(uri -> uri.path("/api/rulepacks")
                            .queryParam("jurisdiction", jurisdiction == null ? "" : jurisdiction)
                            .queryParam("type", "ECRA_MAPPING").build())
                    .retrieve().body(RulePackDto.class);
            if (pack == null || pack.payload() == null || pack.payload().isEmpty()) {
                return Optional.empty();
            }
            return Optional.of(pack);
        } catch (HttpClientErrorException.NotFound e) {
            log.debug("no ECRA_MAPPING pack authored for {} — no ECRA resolution reported", jurisdiction);
            return Optional.empty();
        } catch (Exception e) {
            log.warn("config-service ECRA_MAPPING UNREACHABLE for {} ({}); no ECRA resolution reported",
                    jurisdiction, e.getMessage());
            return Optional.empty();
        }
    }

    /** A nested string→object map from a payload, never null. */
    @SuppressWarnings("unchecked")
    public static Map<String, Object> nestedMap(Map<String, Object> payload, String key) {
        if (payload == null) {
            return Map.of();
        }
        Object v = payload.get(key);
        return v instanceof Map<?, ?> m ? new LinkedHashMap<>((Map<String, Object>) m) : Map.of();
    }

    /** A nested string list from a payload, never null. */
    public static List<String> nestedList(Map<String, Object> payload, String key) {
        if (payload == null) {
            return List.of();
        }
        Object v = payload.get(key);
        if (v instanceof List<?> l) {
            return l.stream().filter(java.util.Objects::nonNull).map(String::valueOf).toList();
        }
        return List.of();
    }

    /** A string from a payload, or the fallback when absent/blank. */
    public static String text(Map<String, Object> payload, String key, String fallback) {
        if (payload == null) {
            return fallback;
        }
        Object v = payload.get(key);
        String s = v == null ? "" : String.valueOf(v).trim();
        return s.isEmpty() ? fallback : s;
    }

    /** A boolean from a payload, or the fallback when absent/unparseable. */
    public static boolean flag(Map<String, Object> payload, String key, boolean fallback) {
        if (payload == null) {
            return fallback;
        }
        Object v = payload.get(key);
        if (v instanceof Boolean b) {
            return b;
        }
        if (v instanceof String s && !s.isBlank()) {
            return Boolean.parseBoolean(s.trim());
        }
        return fallback;
    }
}
