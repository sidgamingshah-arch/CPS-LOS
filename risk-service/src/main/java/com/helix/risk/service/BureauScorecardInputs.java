package com.helix.risk.service;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.http.HelixRestClients;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The BUREAU source kind of the scorecard (Theme U). A SCORECARD factor declared {@code source: BUREAU} takes its value
 * from a bureau FACT OF RECORD: the CURRENT record the external data hub landed for the obligor (counterparty-service
 * {@code GET /api/external-data/facts}), read through the governed {@code SCORECARD_BUREAU_INPUT} mapping (config, one
 * maker-checker record per factor key, jurisdiction-resolved: {@code {domain, fact}}).
 *
 * <ul>
 *   <li>Only a scorecard that declares a BUREAU factor reads anything here: every shipped IN-RBI / AE-CBUAE scorecard
 *       declares none, so their ratings are byte-identical.</li>
 *   <li>A fact that is missing is {@code INPUTS_MISSING} (409, nothing saved), never 0: no mapping for the factor, no
 *       record landed, a stated NO_RECORD, a record that is not FRESH under its refresh policy, or a value that is not a
 *       number. The message names each one.</li>
 *   <li>A bureau record the hub landed on an identifier ENTERED WITH THE REQUEST (its {@code subjectIdentifierType} set,
 *       e.g. a CPR a person typed) is not a fact of the counterparty: the rating is refused 409
 *       {@code BUREAU_SUBJECT_NOT_COUNTERPARTY} naming the domain and the masked identifier (never the clear value);
 *       the remedy is to fetch it on the counterparty's registered identifier. A record asked on the master's own
 *       identifiers (no subject type) is read as before.</li>
 *   <li>Both reads are strict: config-service or counterparty-service unreachable is a 502 and nothing is rated.</li>
 *   <li>The values a rating used are PINNED on it ({@code scoreBreakdown.bureauInputs}): record id, provider, licence,
 *       evidence hash, fetched-at, provider reference, the mapping's version and the value. A later bureau record never
 *       moves an existing rating; only a NEW {@code POST /rate} reads the then-current fact.</li>
 * </ul>
 */
@Component
public class BureauScorecardInputs {

    public static final String MAPPING_MASTER = "SCORECARD_BUREAU_INPUT";
    public static final String SOURCE = "BUREAU";

    private final RestClient config;
    private final RestClient counterparty;

    public BureauScorecardInputs(@Value("${helix.config-service.base-url}") String configUrl,
                                 @Value("${helix.counterparty-service.base-url:${COUNTERPARTY_SERVICE_URL:http://localhost:8082}}")
                                 String counterpartyUrl) {
        this.config = HelixRestClients.named("risk.bureau-input-mapping").defaults(Duration.ofSeconds(2), Duration.ofSeconds(5))
                .build(configUrl);
        this.counterparty = HelixRestClients.named("risk.bureau-facts").defaults(Duration.ofSeconds(2), Duration.ofSeconds(5))
                .build(counterpartyUrl);
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    record MasterRecordDto(Long id, String recordKey, String jurisdiction, Map<String, Object> payload, String status,
                           int version, String maker, String checker) {
    }

    /** The values the scorecard reads and the pin the rating keeps. */
    public record Resolved(Map<String, Double> values, Map<String, Object> pin) {
    }

    /**
     * Resolves every BUREAU factor of the scorecard for an obligor, or refuses 409 {@code INPUTS_MISSING} naming every
     * factor that could not be read as a fact of record.
     */
    public Resolved resolve(String counterpartyRef, String jurisdiction, List<String> factors) {
        Map<String, Double> values = new LinkedHashMap<>();
        List<Map<String, Object>> pinned = new ArrayList<>();
        List<String> missing = new ArrayList<>();
        List<String> notTheCounterparty = new ArrayList<>();
        Map<String, Map<String, Object>> factsByDomain = new LinkedHashMap<>();
        for (String factor : factors) {
            MasterRecordDto m = mapping(factor, jurisdiction);
            if (m == null) {
                missing.add(factor + ": no " + MAPPING_MASTER + " record maps it to a bureau fact for " + jurisdiction);
                continue;
            }
            Map<String, Object> p = m.payload() == null ? Map.of() : m.payload();
            String domain = p.get("domain") == null ? null : String.valueOf(p.get("domain")).trim();
            String fact = p.get("fact") == null ? null : String.valueOf(p.get("fact")).trim();
            if (domain == null || domain.isEmpty() || fact == null || fact.isEmpty()) {
                missing.add(factor + ": its " + MAPPING_MASTER + " record names no domain and fact");
                continue;
            }
            if (counterpartyRef == null || counterpartyRef.isBlank()) {
                missing.add(factor + ": the deal names no counterparty to read a bureau fact for");
                continue;
            }
            Map<String, Object> facts = factsByDomain.computeIfAbsent(domain, d -> facts(counterpartyRef, d));
            if (!"STATED".equals(facts.get("state"))) {
                missing.add(factor + ": " + (facts.get("reason") == null ? "no " + domain + " record has landed"
                        : String.valueOf(facts.get("reason"))));
                continue;
            }
            Map<?, ?> rec = facts.get("record") instanceof Map<?, ?> r ? r : Map.of();
            Object subjectType = rec.get("subjectIdentifierType");
            if (subjectType != null && !String.valueOf(subjectType).isBlank()) {
                // landed on a request-entered identifier: whoever it names, it is not shown to be the counterparty
                Object label = rec.get("subjectIdentifierLabel") != null ? rec.get("subjectIdentifierLabel") : subjectType;
                notTheCounterparty.add("the bureau record for " + domain + " (factor " + factor + ") was fetched on a "
                        + "request-entered " + label + " (" + (rec.get("subjectMasked") == null ? "masked"
                        : rec.get("subjectMasked")) + "), not on the counterparty's own identifier");
                continue;
            }
            if ("NO_RECORD".equals(rec.get("resultStatus"))) {
                missing.add(factor + ": the provider stated it holds no record for " + counterpartyRef + " (" + domain + ")");
                continue;
            }
            Map<?, ?> fresh = rec.get("freshness") instanceof Map<?, ?> f ? f : Map.of();
            if (!"FRESH".equals(fresh.get("status"))) {
                missing.add(factor + ": the " + domain + " record of " + rec.get("fetchedAt") + " is "
                        + (fresh.get("status") == null ? "NOT_STATED" : fresh.get("status")) + " under its refresh policy"
                        + " — re-fetch it before rating");
                continue;
            }
            Map<?, ?> summary = rec.get("summary") instanceof Map<?, ?> s ? s : Map.of();
            Object v = summary.get(fact);
            if (!(v instanceof Number n) || Double.isNaN(n.doubleValue()) || Double.isInfinite(n.doubleValue())) {
                missing.add(factor + ": the " + domain + " record states no number for '" + fact + "'");
                continue;
            }
            values.put(factor, n.doubleValue());
            Map<String, Object> pin = new LinkedHashMap<>();
            pin.put("factor", factor);
            pin.put("domain", domain);
            pin.put("fact", fact);
            pin.put("value", n.doubleValue());
            pin.put("recordId", rec.get("id"));
            pin.put("providerCode", rec.get("providerCode"));
            pin.put("licenceReference", rec.get("licenceReference"));
            pin.put("providerReference", rec.get("providerReference"));
            pin.put("fetchedAt", rec.get("fetchedAt"));
            pin.put("evidenceSha256", rec.get("evidenceSha256"));
            pin.put("evidenceStoredDocumentId", rec.get("evidenceStoredDocumentId"));
            pin.put("idempotencyKey", rec.get("idempotencyKey"));
            pin.put("mappingKey", m.recordKey());
            pin.put("mappingJurisdiction", m.jurisdiction());
            pin.put("mappingVersion", m.version());
            pinned.add(pin);
        }
        if (!notTheCounterparty.isEmpty()) {
            throw ApiException.conflict("BUREAU_SUBJECT_NOT_COUNTERPARTY: " + String.join("; ", notTheCounterparty)
                    + "; fetch it on the counterparty's registered identifier"
                    + (missing.isEmpty() ? "" : ". Also missing — " + String.join("; ", missing))
                    + ". A bureau record not asked on the counterparty's own identifier is never its scorecard input;"
                    + " nothing was rated");
        }
        if (!missing.isEmpty()) {
            throw ApiException.conflict("INPUTS_MISSING: the scorecard reads " + factors.size() + " bureau fact(s) of record"
                    + " and " + missing.size() + " could not be read — " + String.join("; ", missing)
                    + ". A missing bureau fact is never scored as 0; nothing was rated");
        }
        Map<String, Object> pin = new LinkedHashMap<>();
        pin.put("basis", "BUREAU_FACTS_OF_RECORD");
        pin.put("facts", pinned);
        pin.put("note", "pinned at rating: a later bureau record never moves this rating; a new rate reads the then-current fact");
        return new Resolved(values, pin);
    }

    /** The jurisdiction-resolved mapping of one factor, null when none is ACTIVE (a 502 when config cannot answer). */
    private MasterRecordDto mapping(String factor, String jurisdiction) {
        try {
            MasterRecordDto r = config.get().uri(b -> b.path("/api/masters/{t}/{k}")
                            .queryParamIfPresent("jurisdiction", java.util.Optional.ofNullable(jurisdiction))
                            .build(MAPPING_MASTER, factor))
                    .retrieve().body(MasterRecordDto.class);
            if (r == null || (r.status() != null && !"ACTIVE".equalsIgnoreCase(r.status()))) return null;
            return r;
        } catch (HttpClientErrorException.NotFound e) {
            return null;
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "BUREAU_INPUTS_UNAVAILABLE: config-service could not serve the "
                    + MAPPING_MASTER + " mapping for " + factor + ", so the bureau input cannot be read and nothing was rated: "
                    + UpstreamErrors.reason("config-service", e));
        }
    }

    @SuppressWarnings("unchecked")
    private Map<String, Object> facts(String counterpartyRef, String domain) {
        try {
            Map<String, Object> out = counterparty.get().uri(b -> b.path("/api/external-data/facts")
                            .queryParam("counterpartyRef", counterpartyRef).queryParam("domain", domain).build())
                    .retrieve().body(Map.class);
            return out == null ? Map.of("state", "NOT_STATED", "reason", "counterparty-service answered nothing") : out;
        } catch (HttpClientErrorException e) {
            if (e.getStatusCode().value() == 404 || e.getStatusCode().value() == 400) {
                return Map.of("state", "NOT_STATED", "reason", UpstreamErrors.reason("counterparty-service", e));
            }
            throw new ApiException(HttpStatus.BAD_GATEWAY, "BUREAU_INPUTS_UNAVAILABLE: " + UpstreamErrors.reason("counterparty-service", e));
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "BUREAU_INPUTS_UNAVAILABLE: counterparty-service could not serve the "
                    + domain + " fact of record for " + counterpartyRef + ", so nothing was rated: "
                    + UpstreamErrors.reason("counterparty-service", e));
        }
    }
}
