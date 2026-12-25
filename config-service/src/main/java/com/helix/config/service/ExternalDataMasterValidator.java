package com.helix.config.service;

import com.helix.common.ingest.ExternalData;
import com.helix.common.ingest.ExternalDataDomains;
import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import org.springframework.stereotype.Component;

import java.net.URI;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeParseException;
import java.util.Collection;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * The payload gate for the external data connector hub's masters (roadmap D3) and third-party report intelligence's
 * thresholds (E2). Refused 400, naming the record, at maker submit and again at approval:
 *
 * <ul>
 *   <li>{@code EXTERNAL_DATA_DOMAIN} (Theme U; record key = domain code): the shared gate
 *       {@link ExternalDataDomains#validate} — label, source system, owner, landing connector (a D3 domain's own, FACTS
 *       or SCREENING), identifiers and declared identifier types, the evidence rule (never weakened), freshness, the
 *       FACTS mapping and the jurisdictions it serves.</li>
 *   <li>{@code EXTERNAL_DATA_PROVIDER} (record key = provider code): a domain that is not an ACTIVE
 *       {@code EXTERNAL_DATA_DOMAIN} record; no provider
 *       name; {@code approved} not stated as true / false; no quota (calls per DAY or MONTH), unit cost with its
 *       currency, or refresh policy in days; a base URL with a scheme other than http / https, a credential, a query
 *       or a fragment; a {@code host} that is not ONE exact lower-case name, or that differs from the base URL's host
 *       (the host is what the {@code DATA} egress allow-list must ALSO approve — two keys); and an APPROVED provider
 *       with no endpoint, no licence reference, no coverage, or a licence that has already expired.</li>
 *   <li>U3 lane e: an optional {@code EXTERNAL_DATA_PROVIDER} {@code wireMapping} must be a code of the closed
 *       wire-mapping catalogue ({@code ExternalDataWires}) for the provider's own domain: a non-text, blank or padded
 *       value, an unknown code or a mapping of another domain is refused.</li>
 *   <li>{@code EXTERNAL_DATA_ROUTING} (record key = domain): the governed order a domain's providers are tried in
 *       when one is unavailable — a list of codes, no repeats, each an ACTIVE provider of that same domain.</li>
 *   <li>{@code REPORT_INTEL_POLICY} (record key DEFAULT): every variance threshold a percentage in (0, 100].</li>
 * </ul>
 * A no-op for every other master type.
 */
@Component
public class ExternalDataMasterValidator {

    public static final String PROVIDER = ExternalData.PROVIDER_MASTER;
    public static final String ROUTING = ExternalData.ROUTING_MASTER;
    public static final String DOMAIN = ExternalData.DOMAIN_MASTER;
    /** Theme U: a BUREAU scorecard factor's mapping onto a bureau fact of record (risk-service reads it). */
    public static final String BUREAU_INPUT = "SCORECARD_BUREAU_INPUT";
    public static final String REPORT_POLICY = "REPORT_INTEL_POLICY";

    private static final Pattern CODE = Pattern.compile("^[A-Z0-9_]{2,40}$");
    private static final Pattern DNS = Pattern.compile("^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?<!-)(?:\\.(?!-)[a-z0-9-]{1,63}(?<!-))*$");
    private static final Pattern IPV6 = Pattern.compile("^[0-9a-f:]{2,39}$");
    private static final List<String> POLICY_KEYS = List.of("valuationVariancePct", "collateralVariancePct",
            "stockVariancePct", "revenueVariancePct", "projectCostVariancePct");

    private final MasterDataService masters;

    public ExternalDataMasterValidator(MasterDataService masters) {
        this.masters = masters;
        // U3e: build the closed wire catalogue at boot, whatever the store holds, as ExternalDataHub's constructor does
        com.helix.common.ingest.wire.ExternalDataWires.describe();
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null) return;
        Map<String, Object> p = payload == null ? Map.of() : payload;
        if (DOMAIN.equalsIgnoreCase(masterType)) domainRecord(recordKey, p);
        else if (BUREAU_INPUT.equalsIgnoreCase(masterType)) bureauInput(recordKey, p);
        else if (PROVIDER.equalsIgnoreCase(masterType)) provider(recordKey, p);
        else if (ROUTING.equalsIgnoreCase(masterType)) routing(recordKey, p);
        else if (REPORT_POLICY.equalsIgnoreCase(masterType)) reportPolicy(recordKey, p);
    }

    // ---------------------------------------------------------------- EXTERNAL_DATA_PROVIDER

    private void provider(String key, Map<String, Object> p) {
        if (key == null || !CODE.matcher(key).matches()) {
            throw bad(PROVIDER, key, "the record key is the provider code: 2-40 upper-case letters, digits or _");
        }
        String domain = p.get("domain") == null ? "" : String.valueOf(p.get("domain")).trim();
        if (!governedDomains().contains(domain)) {
            throw bad(PROVIDER, key, "payload.domain must be one of " + governedDomains()
                    + " (an ACTIVE " + DOMAIN + " record)");
        }
        if (blank(p.get("providerName"))) throw bad(PROVIDER, key, "payload.providerName is required");
        if (!(p.get("approved") instanceof Boolean approved)) {
            throw bad(PROVIDER, key, "payload.approved must be stated as true or false — only an approved provider is ever called");
        }
        Map<?, ?> quota = p.get("quota") instanceof Map<?, ?> q ? q : null;
        if (quota == null) throw bad(PROVIDER, key, "payload.quota {calls, period} is required");
        Integer calls = whole(quota.get("calls"));
        if (calls == null || calls < 1 || calls > 1_000_000) {
            throw bad(PROVIDER, key, "payload.quota.calls must be a whole number between 1 and 1000000");
        }
        String period = quota.get("period") == null ? "" : String.valueOf(quota.get("period")).trim().toUpperCase(Locale.ROOT);
        if (!List.of("DAY", "MONTH").contains(period)) {
            throw bad(PROVIDER, key, "payload.quota.period must be DAY or MONTH");
        }
        Double cost = number(p.get("unitCost"));
        if (cost == null || cost < 0) throw bad(PROVIDER, key, "payload.unitCost is required and must not be negative");
        String currency = p.get("currency") == null ? "" : String.valueOf(p.get("currency")).trim();
        if (!currency.matches("[A-Z]{3}")) throw bad(PROVIDER, key, "payload.currency must be a 3-letter currency code");
        Integer refresh = whole(p.get("refreshDays"));
        if (refresh == null || refresh < 1 || refresh > 3660) {
            throw bad(PROVIDER, key, "payload.refreshDays (the refresh policy) must be between 1 and 3660 days");
        }
        if (p.get("timeoutMs") != null) {
            Integer t = whole(p.get("timeoutMs"));
            if (t == null || t < 500 || t > 60_000) throw bad(PROVIDER, key, "payload.timeoutMs must be between 500 and 60000");
        }
        if (p.get("path") != null && !blank(p.get("path"))) {
            String path = String.valueOf(p.get("path"));
            if (!path.startsWith("/") || path.contains("..") || path.contains("://") || path.contains("?") || path.contains("#")) {
                throw bad(PROVIDER, key, "payload.path must be a plain path starting with / (no query, fragment or ..)");
            }
        }
        // U3 lane e: the wire mapping a provider speaks, by code from the closed catalogue (helix-common
        // ingest/wire/ExternalDataWires); absent = the canonical contract. The record selects a mapping, never defines one.
        if (p.containsKey("wireMapping")) {
            List<String> codes = com.helix.common.ingest.wire.ExternalDataWires.codesFor(domain);
            String offered = codes.isEmpty() ? "this release ships no wire mapping for " + domain
                    : "the " + domain + " wire mappings this release ships: " + String.join(", ", codes);
            Object wm = p.get("wireMapping");
            if (!(wm instanceof String w) || w.isBlank() || !w.equals(w.trim())) {
                throw bad(PROVIDER, key, "payload.wireMapping, when stated, must be the code of a wire mapping (leave it out for "
                        + "the canonical contract); " + offered);
            }
            String why = com.helix.common.ingest.wire.ExternalDataWires.problem(w, governedSpec(domain));
            if (why != null) throw bad(PROVIDER, key, "payload.wireMapping: " + why + "; " + offered);
        }
        String baseUrl = blank(p.get("baseUrl")) ? null : String.valueOf(p.get("baseUrl")).trim();
        String host = blank(p.get("host")) ? null : String.valueOf(p.get("host"));
        if (baseUrl != null) {
            URI u;
            try {
                u = URI.create(baseUrl);
            } catch (IllegalArgumentException e) {
                throw bad(PROVIDER, key, "payload.baseUrl is not a valid web address");
            }
            String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase(Locale.ROOT);
            if (!scheme.equals("http") && !scheme.equals("https")) {
                throw bad(PROVIDER, key, "payload.baseUrl must use http or https");
            }
            if (u.getUserInfo() != null || u.getQuery() != null || u.getFragment() != null) {
                throw bad(PROVIDER, key, "payload.baseUrl must carry no credential, query or fragment");
            }
            if (host == null) throw bad(PROVIDER, key, "payload.host is required with a baseUrl — the exact host the egress allow-list approves");
            checkHost(key, host);
            String urlHost = u.getHost() == null ? null : u.getHost().toLowerCase(Locale.ROOT).replaceAll("^\\[|\\]$", "");
            if (urlHost == null || !urlHost.equals(host)) {
                throw bad(PROVIDER, key, "payload.host '" + host + "' differs from the baseUrl's host '" + urlHost + "'");
            }
        } else if (host != null) {
            checkHost(key, host);
        }
        LocalDate validUntil = null;
        if (!blank(p.get("licenceValidUntil"))) {
            try {
                validUntil = LocalDate.parse(String.valueOf(p.get("licenceValidUntil")).trim());
            } catch (DateTimeParseException e) {
                throw bad(PROVIDER, key, "payload.licenceValidUntil must be an ISO date (yyyy-MM-dd)");
            }
        }
        if (approved) {
            if (baseUrl == null) throw bad(PROVIDER, key, "an approved provider needs its baseUrl (blank = not connected, so not approvable)");
            if (blank(p.get("licenceReference"))) {
                throw bad(PROVIDER, key, "an approved provider needs payload.licenceReference — the licence the bank holds for this data");
            }
            if (blank(p.get("coverage"))) throw bad(PROVIDER, key, "an approved provider needs payload.coverage — what the licence covers");
            if (validUntil != null && validUntil.isBefore(LocalDate.now(ZoneOffset.UTC))) {
                throw bad(PROVIDER, key, "the licence expired on " + validUntil + "; an expired licence cannot be approved");
            }
        }
    }

    private static void checkHost(String key, String host) {
        if (!host.equals(host.trim()) || !host.equals(host.toLowerCase(Locale.ROOT))) {
            throw bad(PROVIDER, key, "host '" + host + "' must be lower case with no surrounding spaces");
        }
        if (host.contains("://") || host.contains("/") || host.contains("@") || host.contains("*")
                || (host.contains(":") && !IPV6.matcher(host).matches())) {
            throw bad(PROVIDER, key, "host '" + host + "' must be one bare host name — no scheme, port, path or wildcard");
        }
        if (!DNS.matcher(host).matches() && !IPV6.matcher(host).matches()) {
            throw bad(PROVIDER, key, "host '" + host + "' is not a valid host name");
        }
    }

    // ---------------------------------------------------------------- EXTERNAL_DATA_ROUTING

    private void routing(String key, Map<String, Object> p) {
        String domain = key == null ? "" : key;
        if (!governedDomains().contains(domain)) {
            throw bad(ROUTING, key, "the record key is the domain: one of " + governedDomains());
        }
        if (!(p.get("order") instanceof Collection<?> order) || order.isEmpty()) {
            throw bad(ROUTING, key, "payload.order is required — the provider codes in the order they are tried");
        }
        Set<String> seen = new HashSet<>();
        for (Object o : order) {
            String code = o == null ? "" : String.valueOf(o).trim();
            if (!seen.add(code)) throw bad(ROUTING, key, "provider '" + code + "' is listed twice");
            MasterRecord rec;
            try {
                rec = masters.active(PROVIDER, code);
            } catch (ApiException e) {
                throw bad(ROUTING, key, "provider '" + code + "' is not an active " + PROVIDER + " record");
            }
            Object d = rec.getPayload() == null ? null : rec.getPayload().get("domain");
            if (d == null || !domain.equals(String.valueOf(d).trim())) {
                throw bad(ROUTING, key, "provider '" + code + "' serves " + d + ", not " + domain);
            }
        }
    }

    // ---------------------------------------------------------------- EXTERNAL_DATA_DOMAIN (Theme U)

    private static void domainRecord(String key, Map<String, Object> p) {
        String why = ExternalDataDomains.validate(key, p);
        if (why != null) throw bad(DOMAIN, key, why);
    }

    /**
     * {@code SCORECARD_BUREAU_INPUT} (record key = the SCORECARD factor key, optionally jurisdiction-scoped on the record):
     * {@code {domain, fact, label?, illustrative?}} — the domain an ACTIVE, counterparty-owned {@code CREDIT_BUREAU}
     * domain; the fact a summary key of its landed record (for a FACTS domain, a declared NUMBER fact).
     */
    private void bureauInput(String key, Map<String, Object> p) {
        if (key == null || !Pattern.compile("^[A-Z][A-Z0-9_]{1,39}$").matcher(key).matches()) {
            throw bad(BUREAU_INPUT, key, "the record key is the scorecard factor key (upper case, digits, _)");
        }
        String domain = blank(p.get("domain")) ? null : String.valueOf(p.get("domain")).trim();
        if (domain == null) throw bad(BUREAU_INPUT, key, "payload.domain is required (a CREDIT_BUREAU " + DOMAIN + " record)");
        MasterRecord rec;
        try {
            rec = masters.active(DOMAIN, domain);
        } catch (ApiException e) {
            throw bad(BUREAU_INPUT, key, "payload.domain '" + domain + "' is not an active " + DOMAIN + " record");
        }
        ExternalDataDomains.Spec spec;
        try {
            spec = ExternalDataDomains.parse(domain, rec.getPayload(), 0, null, null);
        } catch (IllegalArgumentException e) {
            throw bad(BUREAU_INPUT, key, "payload.domain '" + domain + "' fails its own payload gate: " + e.getMessage());
        }
        if (spec.source() != com.helix.common.ingest.SourceSystem.CREDIT_BUREAU
                || spec.owner() != ExternalData.Owner.COUNTERPARTY) {
            throw bad(BUREAU_INPUT, key, "payload.domain '" + domain + "' is " + spec.source() + " data: a BUREAU scorecard"
                    + " input reads a CREDIT_BUREAU domain the counterparty hub lands");
        }
        if (spec.personFacts()) {
            // U4 lane e: a consumer bureau reports on a person, never on the counterparty a scorecard rates
            throw bad(BUREAU_INPUT, key, "payload.domain '" + domain + "' is a person bureau (personFacts): its reports are"
                    + " a registered person's, read only through the individuals bureau door, never a scorecard input");
        }
        String fact = blank(p.get("fact")) ? null : String.valueOf(p.get("fact")).trim();
        if (fact == null || !Pattern.compile("^[A-Za-z][A-Za-z0-9_]{0,39}$").matcher(fact).matches()) {
            throw bad(BUREAU_INPUT, key, "payload.fact is required: the landed record's summary key to read (e.g. score)");
        }
        if (ExternalDataDomains.FACTS.equals(spec.connector())) {
            ExternalDataDomains.Fact f = spec.facts().stream().filter(x -> x.key().equals(fact)).findFirst().orElse(null);
            if (f == null) throw bad(BUREAU_INPUT, key, "payload.fact '" + fact + "' is not a fact the " + domain + " domain declares");
            if (!"NUMBER".equals(f.type())) {
                throw bad(BUREAU_INPUT, key, "payload.fact '" + fact + "' is " + f.type() + ": a scorecard factor reads a NUMBER");
            }
        }
    }

    /**
     * U4 lane e: the ACTIVE EXTERNAL_DATA_DOMAIN record of a code, parsed (the record {@link #governedDomains()} already
     * found valid), so a wire mapping is checked against what the domain's record states now.
     */
    private ExternalDataDomains.Spec governedSpec(String domain) {
        MasterRecord rec = masters.active(DOMAIN, domain);
        return ExternalDataDomains.parse(domain, rec.getPayload(), rec.getVersion(), null, null);
    }

    /** The ACTIVE EXTERNAL_DATA_DOMAIN record keys, in key order (a domain the hub serves). */
    private List<String> governedDomains() {
        List<String> out = new java.util.ArrayList<>();
        for (MasterRecord r : masters.listActive(DOMAIN)) {
            if (r.getRecordKey() != null && ExternalDataDomains.validate(r.getRecordKey(), r.getPayload()) == null) {
                out.add(r.getRecordKey());
            }
        }
        java.util.Collections.sort(out);
        return out;
    }

    // ---------------------------------------------------------------- REPORT_INTEL_POLICY

    private static void reportPolicy(String key, Map<String, Object> p) {
        for (String k : POLICY_KEYS) {
            Object v = p.get(k);
            if (v == null) continue;
            Double d = number(v);
            if (d == null || d <= 0 || d > 100) throw bad(REPORT_POLICY, key, k + " must be a percentage in (0, 100]");
        }
    }

    // ---------------------------------------------------------------- helpers

    private static boolean blank(Object o) {
        return o == null || String.valueOf(o).isBlank();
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
        if (d == null || d != Math.floor(d)) return null;
        return d.intValue();
    }

    private static ApiException bad(String type, String key, String why) {
        return ApiException.badRequest(type + " '" + key + "': " + why);
    }
}
