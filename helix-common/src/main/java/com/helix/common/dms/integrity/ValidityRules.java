package com.helix.common.dms.integrity;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The governed validity rules for the document gap report (E1): the {@code DOCUMENT_VALIDITY_RULE} master in
 * config-service (maker-checker like every master), one record per document kind —
 * {@code VALUATION_REPORT} (max age from the report date), {@code INSURANCE_POLICY} (expiry date),
 * {@code SANCTION_LETTER} (valid-until date, else issue date + validity days). Payload:
 * {@code {label, basis: REPORT_DATE|EXPIRY_DATE|VALID_UNTIL, maxAgeDays?, validityDays?, warnWithinDays?,
 * filenameKeywords[], textKeywords[], dateLabels[], issueDateLabels[]?, active?}}.
 *
 * <p>Read with a short TTL. When the master cannot be read (or holds no record for a kind) the shipped defaults
 * below answer — the same values the master is seeded with — and every result says {@code BUILT_IN_DEFAULT}, so a
 * reader can tell which rule decided.</p>
 */
@Component
public class ValidityRules {

    private static final Logger log = LoggerFactory.getLogger(ValidityRules.class);

    public static final String MASTER_TYPE = "DOCUMENT_VALIDITY_RULE";

    /** One rule as applied, with where it came from (MASTER v{n} or BUILT_IN_DEFAULT). */
    public record Rule(String kind, Map<String, Object> payload, String source) {
        public String label() {
            Object l = payload.get("label");
            return l == null ? kind : String.valueOf(l);
        }

        public String basis() {
            Object b = payload.get("basis");
            return b == null ? "REPORT_DATE" : String.valueOf(b);
        }

        public Integer intOf(String key) {
            Object v = payload.get(key);
            if (v instanceof Number n) return n.intValue();
            try {
                return v == null ? null : Integer.parseInt(String.valueOf(v).trim());
            } catch (NumberFormatException e) {
                return null;
            }
        }

        @SuppressWarnings("unchecked")
        public List<String> list(String key) {
            Object v = payload.get(key);
            List<String> out = new ArrayList<>();
            if (v instanceof List<?> l) for (Object x : l) if (x != null && !String.valueOf(x).isBlank()) out.add(String.valueOf(x));
            return out;
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(String recordKey, Map<String, Object> payload, String status, Integer version) {
    }

    private final RestClient client;
    private final long ttlMs;
    private volatile List<Rule> cached;
    private volatile long cachedAt;

    public ValidityRules(@Value("${helix.config-service.base-url:}") String configBaseUrl,
                         @Value("${helix.dms.validity.cache-ttl-ms:15000}") long ttlMs) {
        SimpleClientHttpRequestFactory f = new SimpleClientHttpRequestFactory();
        f.setConnectTimeout(Duration.ofMillis(2000));
        f.setReadTimeout(Duration.ofMillis(3000));
        this.client = configBaseUrl == null || configBaseUrl.isBlank() ? null
                : RestClient.builder().baseUrl(configBaseUrl.trim()).requestFactory(f).build();
        this.ttlMs = ttlMs;
    }

    /** The shipped defaults: what the master is seeded with, and what answers when it cannot be read. */
    public static Map<String, Map<String, Object>> defaults() {
        Map<String, Map<String, Object>> d = new LinkedHashMap<>();
        d.put("VALUATION_REPORT", map("label", "Valuation report", "basis", "REPORT_DATE", "maxAgeDays", 365,
                "warnWithinDays", 30,
                "filenameKeywords", List.of("valuation"),
                "textKeywords", List.of("valuation report", "report of valuation", "valuer", "fair market value",
                        "realisable value", "realizable value"),
                "dateLabels", List.of("date of valuation", "valuation date", "date of inspection", "report date",
                        "valued as on", "valuation as on", "as on"),
                "description", "A valuation report older than the maximum age is stale for security cover"));
        d.put("INSURANCE_POLICY", map("label", "Insurance policy", "basis", "EXPIRY_DATE", "warnWithinDays", 30,
                "filenameKeywords", List.of("insurance", "policy schedule"),
                "textKeywords", List.of("insurance policy", "policy schedule", "sum insured", "the insured", "insurer",
                        "period of insurance"),
                "dateLabels", List.of("expiry date", "date of expiry", "valid until", "valid till", "valid upto",
                        "expires on", "policy end date", "period of insurance", "policy period", "to midnight of"),
                "description", "An expired insurance policy leaves the charged asset uninsured"));
        d.put("SANCTION_LETTER", map("label", "Sanction letter", "basis", "VALID_UNTIL", "validityDays", 90,
                "warnWithinDays", 15,
                "filenameKeywords", List.of("sanction"),
                "textKeywords", List.of("sanction letter", "pleased to sanction", "sanctioned the following",
                        "letter of sanction", "terms of sanction"),
                "dateLabels", List.of("valid until", "valid till", "valid upto", "valid up to", "validity up to",
                        "offer valid till", "sanction is valid till"),
                "issueDateLabels", List.of("date of sanction", "sanction date", "dated", "date"),
                "description", "A sanction not accepted within its validity lapses"));
        return d;
    }

    /** The rules in force (active master records, else the defaults), one per kind. Never throws. */
    public List<Rule> rules() {
        long now = System.currentTimeMillis();
        List<Rule> c = cached;
        if (c != null && now - cachedAt < ttlMs) return c;
        Map<String, Rule> byKind = new LinkedHashMap<>();
        for (Map.Entry<String, Map<String, Object>> e : defaults().entrySet()) {
            byKind.put(e.getKey(), new Rule(e.getKey(), e.getValue(), "BUILT_IN_DEFAULT"));
        }
        if (client != null) {
            try {
                MasterRecordDto[] arr = client.get().uri("/api/masters/" + MASTER_TYPE).retrieve().body(MasterRecordDto[].class);
                if (arr != null) {
                    for (MasterRecordDto r : arr) {
                        if (r == null || r.recordKey() == null || r.payload() == null) continue;
                        if (r.status() != null && !"ACTIVE".equalsIgnoreCase(r.status())) continue;
                        if (Boolean.FALSE.equals(r.payload().get("active"))) {
                            byKind.remove(r.recordKey());
                            continue;
                        }
                        byKind.put(r.recordKey(), new Rule(r.recordKey(), r.payload(),
                                "MASTER " + MASTER_TYPE + "/" + r.recordKey() + (r.version() == null ? "" : " v" + r.version())));
                    }
                }
            } catch (Exception e) {
                log.debug("{} unreadable ({}); the shipped defaults apply", MASTER_TYPE, e.getMessage());
            }
        }
        List<Rule> out = List.copyOf(byKind.values());
        cached = out;
        cachedAt = now;
        return out;
    }

    public Rule rule(String kind) {
        for (Rule r : rules()) if (r.kind().equals(kind)) return r;
        return null;
    }

    private static Map<String, Object> map(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i + 1 < kv.length; i += 2) m.put(String.valueOf(kv[i]), kv[i + 1]);
        return m;
    }
}
