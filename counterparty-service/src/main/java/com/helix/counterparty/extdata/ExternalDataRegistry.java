package com.helix.counterparty.extdata;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.ingest.ExternalData;
import com.helix.common.ingest.ExternalDataDomains;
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

    private static final org.slf4j.Logger log = org.slf4j.LoggerFactory.getLogger(ExternalDataRegistry.class);

    private final RestClient config;

    public ExternalDataRegistry(@Value("${helix.config-service.base-url}") String configUrl) {
        this.config = HelixRestClients.named("counterparty.external-data-registry").urlConnection()
                .defaults(Duration.ofSeconds(2), Duration.ofSeconds(5))
                .build(configUrl);
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(Long id, String masterType, String recordKey, Map<String, Object> payload,
                                  String status, int version, String maker, String checker, String jurisdiction) {
    }

    /** One governed provider, as its ACTIVE record states it. */
    public record Provider(String code, String name, String domain, String domainLabel, String baseUrl, String host,
                           String path, String licenceReference, LocalDate licenceValidUntil, String coverage,
                           Integer quotaCalls, String quotaPeriod, Double unitCost, String currency,
                           Integer refreshDays, boolean approved, int timeoutMs, String contractVersion,
                           boolean illustrative, int version, String maker, String checker, String wireMapping) {

        public boolean connected() {
            return baseUrl != null && !baseUrl.isBlank();
        }

        /** The endpoint, the domain's governed default path when the provider states none. */
        public String endpoint(ExternalDataDomains.Spec spec) {
            String fallback = spec != null ? spec.defaultPath() : "/v1/" + (domain == null ? "" : domain.toLowerCase(Locale.ROOT));
            String p = path == null || path.isBlank() ? fallback : path;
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
            m.put("domain", domain);
            m.put("domainLabel", domainLabel);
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
            // U3 lane e: stated only when the record names a wire mapping, so a canonical provider's view is unchanged
            if (wireMapping != null) m.put("wireMapping", wireMapping);
            return m;
        }
    }

    /**
     * Every governed domain (Theme U: the {@code EXTERNAL_DATA_DOMAIN} master), in record-key order of the eight D3
     * domains first, then the rest by code. Read strictly (a 502 naming config-service); a record that no longer
     * passes the shared payload gate is skipped with a warning, never served half-read.
     */
    public List<ExternalDataDomains.Spec> domains() {
        List<ExternalDataDomains.Spec> builtIn = new ArrayList<>();
        java.util.TreeMap<String, ExternalDataDomains.Spec> rest = new java.util.TreeMap<>();
        for (MasterRecordDto r : read(ExternalData.DOMAIN_MASTER)) {
            // A domain is scoped by its payload's `jurisdictions`, never by a jurisdiction override of the record: an
            // override would silently replace the definition every jurisdiction uses (one code, one definition).
            if (r.jurisdiction() != null && !r.jurisdiction().isBlank()) {
                log.warn("{} record {} carries jurisdiction {} and is not served: scope a domain with payload.jurisdictions",
                        ExternalData.DOMAIN_MASTER, r.recordKey(), r.jurisdiction());
                continue;
            }
            ExternalDataDomains.Spec spec;
            try {
                spec = ExternalDataDomains.parse(r.recordKey(), r.payload(), r.version(), r.maker(), r.checker());
            } catch (IllegalArgumentException e) {
                log.warn("{} record {} v{} no longer passes the payload gate and is not served: {}",
                        ExternalData.DOMAIN_MASTER, r.recordKey(), r.version(), e.getMessage());
                continue;
            }
            if (ExternalData.Domain.parse(spec.code()) != null && spec.builtIn() != null) builtIn.add(spec);
            else rest.put(spec.code(), spec);
        }
        builtIn.sort(java.util.Comparator.comparingInt(s -> ExternalData.Domain.valueOf(s.code()).ordinal()));
        List<ExternalDataDomains.Spec> out = new ArrayList<>(builtIn);
        out.addAll(rest.values());
        return out;
    }

    /** The governed domains by code. */
    public Map<String, ExternalDataDomains.Spec> domainsByCode() {
        Map<String, ExternalDataDomains.Spec> out = new LinkedHashMap<>();
        for (ExternalDataDomains.Spec s : domains()) out.put(s.code(), s);
        return out;
    }

    /** Every ACTIVE provider record (a 502 naming config-service when it cannot be read). */
    public List<Provider> providers() {
        Map<String, ExternalDataDomains.Spec> specs = domainsByCode();
        List<Provider> out = new ArrayList<>();
        for (MasterRecordDto r : read(ExternalData.PROVIDER_MASTER)) {
            Provider p = toProvider(r, specs);
            if (p != null) out.add(p);
        }
        return out;
    }

    /** The governed order per domain code (absent domains have no entry). */
    public Map<String, List<String>> routing() {
        Map<String, List<String>> out = new LinkedHashMap<>();
        for (MasterRecordDto r : read(ExternalData.ROUTING_MASTER)) {
            String d = r.recordKey() == null ? null : r.recordKey().trim().toUpperCase(Locale.ROOT);
            if (d == null || d.isEmpty() || r.payload() == null) continue;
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

    static Provider toProvider(MasterRecordDto r, Map<String, ExternalDataDomains.Spec> specs) {
        Map<String, Object> p = r.payload() == null ? Map.of() : r.payload();
        String domain = str(p.get("domain")) == null ? null : str(p.get("domain")).toUpperCase(Locale.ROOT);
        // A provider of a domain that is not (or no longer) governed is not a provider the hub serves.
        if (domain == null || !specs.containsKey(domain)) return null;
        String domainLabel = specs.get(domain).label();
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
        return new Provider(r.recordKey(), str(p.get("providerName")), domain, domainLabel, str(p.get("baseUrl")),
                str(p.get("host")) == null ? null : str(p.get("host")).toLowerCase(Locale.ROOT), str(p.get("path")),
                str(p.get("licenceReference")), until, str(p.get("coverage")), whole(quota.get("calls")),
                str(quota.get("period")) == null ? null : str(quota.get("period")).toUpperCase(Locale.ROOT),
                number(p.get("unitCost")), str(p.get("currency")), whole(p.get("refreshDays")),
                Boolean.TRUE.equals(p.get("approved")), timeout == null ? 5000 : timeout, str(p.get("contractVersion")),
                Boolean.TRUE.equals(p.get("illustrative")), r.version(), r.maker(), r.checker(),
                // U3 lane e: the named wire mapping, kept as stated (a blank or non-text value is not canonical: it is
                // a mapping this release does not ship, and the hub refuses it before any byte leaves)
                p.get("wireMapping") == null ? null : String.valueOf(p.get("wireMapping")).trim());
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
