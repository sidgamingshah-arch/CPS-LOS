package com.helix.decision.esign;

import com.helix.common.dms.esign.EsignContract;
import com.helix.common.dms.esign.EsignPolicy;
import com.helix.common.dms.esign.EsignProviderPolicy;
import com.helix.common.http.HelixRestClients;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;

/**
 * U4 lane b: the governed {@code ESIGN_POLICY/DEFAULT} and {@code ESIGN_PROVIDER} records, read STRICTLY from
 * config-service (ACTIVE records only; an outage is 502 {@code ESIGN_REGISTRY_UNAVAILABLE}, nothing sent), through its
 * own named client because the request row pins each record's version. Every read re-runs the helix-common validator.
 *
 * <p>Lines: the master engine keys a record by (type, key, jurisdiction). One ACTIVE line carrying a jurisdiction is
 * {@code ESIGN_RECORD_NOT_GLOBAL}; two or more ACTIVE lines of one key are {@code RECORD_AMBIGUOUS}, whatever their
 * jurisdictions. For a provider the refusal holds every request naming that key; for the policy any line other than the
 * one global {@code DEFAULT} holds every request.</p>
 */
@Component
public class EsignRegistry {

    private final RestClient config;

    public EsignRegistry(@Value("${helix.config-service.base-url}") String configUrl) {
        this.config = HelixRestClients.named("decision.esign.config")
                .defaults(Duration.ofSeconds(3), Duration.ofSeconds(8))
                .jdk(b -> b.version(java.net.http.HttpClient.Version.HTTP_1_1)).build(configUrl);
    }

    /** The policy as read: valid, global and alone, or {@code refusal} names why it holds every request. */
    public record Policy(Map<String, Object> payload, Integer version, String refusal) {
        public boolean enabled() {
            return refusal == null && Boolean.TRUE.equals(payload.get("enabled"));
        }

        public boolean illustrative() {
            return payload != null && Boolean.TRUE.equals(payload.get("illustrative"));
        }

        @SuppressWarnings("unchecked")
        public List<String> list(String key) {
            Object v = payload == null ? null : payload.get(key);
            List<String> out = new ArrayList<>();
            if (v instanceof Collection<?> c) for (Object x : c) out.add(String.valueOf(x));
            return out;
        }

        public long number(String key) {
            return EsignPolicy.number(payload, key);
        }
    }

    /** One provider as read. {@code refusal} is the code + sentence that makes it not approved, or null. */
    public record Provider(String code, Map<String, Object> payload, Integer version, String refusal,
                           String refusalCode) {
        public boolean approved() {
            return refusal == null;
        }

        public String baseUrl() {
            Object v = payload == null ? null : payload.get("baseUrl");
            return v == null ? null : String.valueOf(v).strip();
        }

        public String licenceReference() {
            Object v = payload == null ? null : payload.get("licenceReference");
            return v == null ? null : String.valueOf(v).strip();
        }

        public List<String> list(String key) {
            Object v = payload == null ? null : payload.get(key);
            List<String> out = new ArrayList<>();
            if (v instanceof Collection<?> c) for (Object x : c) out.add(String.valueOf(x));
            return out;
        }

        public boolean illustrative() {
            return payload != null && Boolean.TRUE.equals(payload.get("illustrative"));
        }

        public String label() {
            Object v = payload == null ? null : payload.get("label");
            return v == null ? null : String.valueOf(v);
        }
    }

    /** The policy, strictly. 502 when unreadable; a missing / invalid / non-global policy is a refusal. */
    public Policy policy() {
        List<Map<String, Object>> lines = lines(EsignPolicy.TYPE);
        List<Map<String, Object>> any = new ArrayList<>(lines);
        if (any.isEmpty()) {
            return new Policy(Map.of(), null, "ESIGN_DISABLED: no ESIGN_POLICY/DEFAULT record is in force, so e-sign "
                    + "is off");
        }
        if (any.size() > 1 || !EsignPolicy.KEY.equals(key(any.get(0)))) {
            return new Policy(Map.of(), null, "RECORD_AMBIGUOUS: ESIGN_POLICY holds " + any.size() + " ACTIVE lines "
                    + "where only the one global DEFAULT may be; every e-sign request is held until a person resolves "
                    + "them, and nothing was sent");
        }
        Map<String, Object> row = any.get(0);
        if (jurisdiction(row) != null) {
            return new Policy(Map.of(), null, "ESIGN_RECORD_NOT_GLOBAL: ESIGN_POLICY/DEFAULT carries jurisdiction "
                    + jurisdiction(row) + "; the e-sign policy is one global record, so every request is held and "
                    + "nothing was sent");
        }
        Map<String, Object> p = payload(row);
        List<String> problems = EsignPolicy.problems(EsignPolicy.KEY, p);
        if (!problems.isEmpty()) {
            return new Policy(p, version(row), "ESIGN_POLICY_INVALID: the stored ESIGN_POLICY/DEFAULT does not pass "
                    + "its schema (" + String.join("; ", problems) + "); nothing was sent");
        }
        return new Policy(p, version(row), null);
    }

    /** Every provider code with at least one ACTIVE line, each read as {@link #provider}. */
    public List<Provider> providers() {
        List<Map<String, Object>> rows = lines(EsignProviderPolicy.TYPE);
        java.util.TreeMap<String, List<Map<String, Object>>> byKey = new java.util.TreeMap<>();
        for (Map<String, Object> r : rows) {
            String k = key(r);
            if (k != null) byKey.computeIfAbsent(k, x -> new ArrayList<>()).add(r);
        }
        List<Provider> out = new ArrayList<>();
        for (Map.Entry<String, List<Map<String, Object>>> e : byKey.entrySet()) out.add(of(e.getKey(), e.getValue()));
        return out;
    }

    /** One provider, strictly; null when no ACTIVE line of that code exists. */
    public Provider provider(String code) {
        if (code == null || code.isBlank()) return null;
        List<Map<String, Object>> mine = new ArrayList<>();
        for (Map<String, Object> r : lines(EsignProviderPolicy.TYPE)) {
            if (code.strip().equals(key(r))) mine.add(r);
        }
        return mine.isEmpty() ? null : of(code.strip(), mine);
    }

    static Provider of(String code, List<Map<String, Object>> lines) {
        if (lines.size() > 1) {
            return new Provider(code, Map.of(), null, "provider '" + code + "' has " + lines.size() + " ACTIVE lines "
                    + "(a global line beside a jurisdiction line, or two jurisdiction lines); every request naming it "
                    + "is held until a person resolves them", "RECORD_AMBIGUOUS");
        }
        Map<String, Object> row = lines.get(0);
        Map<String, Object> p = payload(row);
        Integer v = version(row);
        if (jurisdiction(row) != null) {
            return new Provider(code, p, v, "provider '" + code + "' is recorded for jurisdiction " + jurisdiction(row)
                    + " only; an e-sign provider is one global record", "ESIGN_RECORD_NOT_GLOBAL");
        }
        List<String> problems = EsignProviderPolicy.problems(code, p);
        if (!problems.isEmpty()) {
            return new Provider(code, p, v, "provider '" + code + "' does not pass its schema ("
                    + String.join("; ", problems) + ")", "ESIGN_PROVIDER_NOT_APPROVED");
        }
        if (!Boolean.TRUE.equals(p.get("approved")) || Boolean.FALSE.equals(p.get("active"))) {
            return new Provider(code, p, v, "provider '" + code + "' is "
                    + (Boolean.FALSE.equals(p.get("active")) ? "inactive" : "not approved"), "ESIGN_PROVIDER_NOT_APPROVED");
        }
        if (!EsignContract.CONTRACT.equals(p.get("contract"))) {
            return new Provider(code, p, v, "provider '" + code + "' is not on the " + EsignContract.CONTRACT
                    + " contract", "ESIGN_PROVIDER_NOT_APPROVED");
        }
        LocalDate expiry = EsignProviderPolicy.licenceExpiry(p);
        if (expiry == null || expiry.isBefore(LocalDate.now())) {
            return new Provider(code, p, v, "provider '" + code + "''s licence expired on " + expiry
                    + "; an expired licence is not approved", "ESIGN_PROVIDER_LICENCE_EXPIRED");
        }
        return new Provider(code, p, v, null, null);
    }

    /** A type's ACTIVE lines, strictly. */
    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> lines(String type) {
        List<Map<String, Object>> rows;
        try {
            rows = config.get().uri("/api/masters/{t}", type).retrieve().body(List.class);
            if (rows == null) throw new IllegalStateException("config-service answered no list");
        } catch (RuntimeException e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "ESIGN_REGISTRY_UNAVAILABLE: config-service: "
                    + UpstreamErrors.reason("config-service", e) + " — the " + type + " master cannot be read, so "
                    + "nothing was sent");
        }
        List<Map<String, Object>> out = new ArrayList<>();
        for (Map<String, Object> r : rows) {
            if (r != null && (r.get("status") == null || "ACTIVE".equals(String.valueOf(r.get("status"))))) out.add(r);
        }
        return out;
    }

    private static String key(Map<String, Object> r) {
        return r.get("recordKey") == null ? null : String.valueOf(r.get("recordKey"));
    }

    private static String jurisdiction(Map<String, Object> r) {
        Object j = r.get("jurisdiction");
        return j == null || String.valueOf(j).isBlank() ? null : String.valueOf(j).strip();
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> payload(Map<String, Object> row) {
        return row.get("payload") instanceof Map<?, ?> p ? (Map<String, Object>) p : Map.of();
    }

    private static Integer version(Map<String, Object> row) {
        return row.get("version") instanceof Number n ? n.intValue() : null;
    }
}
