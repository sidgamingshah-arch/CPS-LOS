package com.helix.counterparty.extdata;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.ingest.ExternalData;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.Duration;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * The governed provider registry and fallback order, read from config-service (D3): {@code EXTERNAL_DATA_PROVIDER}
 * (one record per provider, maker-checker) and {@code EXTERNAL_DATA_ROUTING} (one record per domain: the order its
 * providers are tried in). Read STRICTLY and fresh on every fetch: the registry is what decides that a provider may be
 * called at all, so config-service unreachable is a 502 and nothing is sent — never a fall back to a list it did not
 * vouch for.
 */
@Component
public class ExternalDataRegistry {

    private final RestClient config;

    public ExternalDataRegistry(@Value("${helix.config-service.base-url}") String configUrl) {
        org.springframework.http.client.SimpleClientHttpRequestFactory f =
                new org.springframework.http.client.SimpleClientHttpRequestFactory();
        f.setConnectTimeout(Duration.ofSeconds(2));
        f.setReadTimeout(Duration.ofSeconds(5));
        this.config = RestClient.builder().baseUrl(configUrl).requestFactory(f).build();
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(Long id, String masterType, String recordKey, Map<String, Object> payload,
                                  String status, int version, String maker, String checker) {
    }

    /** One governed provider, as its ACTIVE record states it. */
    public record Provider(String code, String name, ExternalData.Domain domain, String baseUrl, String host,
                           String path, String licenceReference, LocalDate licenceValidUntil, String coverage,
                           Integer quotaCalls, String quotaPeriod, Double unitCost, String currency,
                           Integer refreshDays, boolean approved, int timeoutMs, String contractVersion,
                           boolean illustrative, int version, String maker, String checker) {

        public boolean connected() {
            return baseUrl != null && !baseUrl.isBlank();
        }

        public String endpoint() {
            String p = path == null || path.isBlank() ? domain.defaultPath() : path;
            String b = baseUrl == null ? "" : baseUrl.replaceAll("/+$", "");
            return b + p;
        }

        public boolean licenceExpired(LocalDate today) {
            return licenceValidUntil != null && licenceValidUntil.isBefore(today);
        }

        /** The registry row a screen shows (no derived state). */
        public Map<String, Object> view() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("providerCode", code);
            m.put("providerName", name);
            m.put("domain", domain == null ? null : domain.name());
            m.put("domainLabel", domain == null ? null : domain.label());
            m.put("baseUrl", baseUrl);
            m.put("host", host);
            m.put("path", path);
            m.put("connected", connected());
            m.put("licenceReference", licenceReference);
            m.put("licenceValidUntil", licenceValidUntil == null ? null : licenceValidUntil.toString());
            m.put("coverage", coverage);
            m.put("quotaCalls", quotaCalls);
            m.put("quotaPeriod", quotaPeriod);
            m.put("unitCost", unitCost);
            m.put("currency", currency);
            m.put("refreshDays", refreshDays);
            m.put("approved", approved);
            m.put("timeoutMs", timeoutMs);
            m.put("contractVersion", contractVersion);
            m.put("illustrative", illustrative);
            m.put("version", version);
            m.put("maker", maker);
            m.put("checker", checker);
            return m;
        }
    }

    /** Every ACTIVE provider record (a 502 naming config-service when it cannot be read). */
    public List<Provider> providers() {
        List<Provider> out = new ArrayList<>();
        for (MasterRecordDto r : read(ExternalData.PROVIDER_MASTER)) {
            Provider p = toProvider(r);
            if (p != null) out.add(p);
        }
        return out;
    }

    /** The governed order per domain (absent domains have no entry). */
    public Map<ExternalData.Domain, List<String>> routing() {
        Map<ExternalData.Domain, List<String>> out = new LinkedHashMap<>();
        for (MasterRecordDto r : read(ExternalData.ROUTING_MASTER)) {
            ExternalData.Domain d = ExternalData.Domain.parse(r.recordKey());
            if (d == null || r.payload() == null) continue;
            List<String> order = new ArrayList<>();
            if (r.payload().get("order") instanceof List<?> l) {
                for (Object o : l) if (o != null && !String.valueOf(o).isBlank()) order.add(String.valueOf(o).trim());
            }
            out.put(d, order);
        }
        return out;
    }

    private List<MasterRecordDto> read(String type) {
        MasterRecordDto[] arr;
        try {
            arr = config.get().uri("/api/masters/{t}", type).retrieve().body(MasterRecordDto[].class);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "EXTERNAL_DATA_REGISTRY_UNAVAILABLE: config-service could not serve"
                    + " the " + type + " master, so no provider can be vouched for and nothing was sent: "
                    + UpstreamErrors.reason("config-service", e));
        }
        List<MasterRecordDto> out = new ArrayList<>();
        if (arr != null) {
            for (MasterRecordDto r : arr) {
                if (r != null && (r.status() == null || "ACTIVE".equalsIgnoreCase(r.status()))) out.add(r);
            }
        }
        return out;
    }

    static Provider toProvider(MasterRecordDto r) {
        Map<String, Object> p = r.payload() == null ? Map.of() : r.payload();
        ExternalData.Domain domain = ExternalData.Domain.parse(p.get("domain"));
        if (domain == null) return null;
        Map<?, ?> quota = p.get("quota") instanceof Map<?, ?> q ? q : Map.of();
        LocalDate until = null;
        try {
            if (p.get("licenceValidUntil") != null && !String.valueOf(p.get("licenceValidUntil")).isBlank()) {
                until = LocalDate.parse(String.valueOf(p.get("licenceValidUntil")).trim());
            }
        } catch (Exception ignored) {
            // the validator refuses an unreadable date at submit; a legacy record reads as "not stated"
        }
        Integer timeout = whole(p.get("timeoutMs"));
        return new Provider(r.recordKey(), str(p.get("providerName")), domain, str(p.get("baseUrl")),
                str(p.get("host")) == null ? null : str(p.get("host")).toLowerCase(Locale.ROOT), str(p.get("path")),
                str(p.get("licenceReference")), until, str(p.get("coverage")), whole(quota.get("calls")),
                str(quota.get("period")) == null ? null : str(quota.get("period")).toUpperCase(Locale.ROOT),
                number(p.get("unitCost")), str(p.get("currency")), whole(p.get("refreshDays")),
                Boolean.TRUE.equals(p.get("approved")), timeout == null ? 5000 : timeout, str(p.get("contractVersion")),
                Boolean.TRUE.equals(p.get("illustrative")), r.version(), r.maker(), r.checker());
    }

    private static String str(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }

    private static Double number(Object o) {
        if (o == null) return null;
        if (o instanceof Number n) return n.doubleValue();
        try {
            return Double.parseDouble(String.valueOf(o).trim());
        } catch (NumberFormatException e) {
            return null;
        }
    }

    private static Integer whole(Object o) {
        Double d = number(o);
        return d == null ? null : d.intValue();
    }
}
