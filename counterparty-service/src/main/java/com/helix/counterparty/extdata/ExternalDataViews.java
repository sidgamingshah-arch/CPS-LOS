package com.helix.counterparty.extdata;

import com.helix.common.ingest.ExternalData;
import com.helix.common.ingest.ExternalDataDomains;
import com.helix.common.llm.LlmEgressPolicy;
import com.helix.common.web.ApiException;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.repo.CounterpartyRepository;
import org.springframework.stereotype.Service;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * The hub's read-only views (D3): the registry with what would block each provider, the governed fallback order,
 * quota and cost per provider and period, the freshness monitor, the call log and the per-counterparty External data
 * panel. Nothing here calls a provider or writes anything.
 */
@Service
public class ExternalDataViews {

    private final ExternalDataRegistry registry;
    private final ExternalDataCallRepository calls;
    private final ExternalDataRecordRepository records;
    private final ExternalDataQuotaOverrideRepository overrides;
    private final CounterpartyRepository counterparties;
    private final LlmEgressPolicy egress;
    private final ExternalDataHub hub;
    private final OriginationExternalDataClient origination;

    public ExternalDataViews(ExternalDataRegistry registry, ExternalDataCallRepository calls,
                             ExternalDataRecordRepository records, ExternalDataQuotaOverrideRepository overrides,
                             CounterpartyRepository counterparties, LlmEgressPolicy egress, ExternalDataHub hub,
                             OriginationExternalDataClient origination) {
        this.registry = registry;
        this.calls = calls;
        this.records = records;
        this.overrides = overrides;
        this.counterparties = counterparties;
        this.egress = egress;
        this.hub = hub;
        this.origination = origination;
    }

    /** Every governed domain (Theme U: the EXTERNAL_DATA_DOMAIN master, read strictly — 502 on an outage). */
    public List<Map<String, Object>> domains() {
        List<Map<String, Object>> out = new ArrayList<>();
        for (ExternalDataDomains.Spec d : registry.domains()) out.add(d.view());
        return out;
    }

    /** Every governed provider, with its egress decision, what blocks a call, and this period's usage. */
    public List<Map<String, Object>> providers() {
        Map<String, List<String>> routing = registry.routing();
        Map<String, ExternalDataDomains.Spec> specs = registry.domainsByCode();
        LocalDate today = LocalDate.now(ZoneOffset.UTC);
        List<Map<String, Object>> out = new ArrayList<>();
        for (ExternalDataRegistry.Provider p : registry.providers()) {
            ExternalDataDomains.Spec spec = specs.get(p.domain());
            Map<String, Object> m = p.view();
            List<String> blockers = new ArrayList<>();
            if (!p.approved()) blockers.add("not approved");
            if (!p.connected()) blockers.add("not connected (no endpoint)");
            if (p.licenceExpired(today)) blockers.add("licence expired on " + p.licenceValidUntil());
            if (p.wireMapping() != null && com.helix.common.ingest.wire.ExternalDataWires.problem(p.wireMapping(), p.domain()) != null) blockers.add("wire mapping " + p.wireMapping() + " is not one this release ships");
            else if (p.wireMapping() != null && spec != null && com.helix.common.ingest.wire.ExternalDataWires.problem(p.wireMapping(), spec) != null) blockers.add(com.helix.common.ingest.wire.ExternalDataWires.problem(p.wireMapping(), spec));
            Map<String, Object> eg = new LinkedHashMap<>();
            if (p.connected()) {
                String urlHost = ExternalDataHub.hostOf(p.endpoint(spec));
                if (urlHost == null || !urlHost.equals(p.host())) blockers.add("endpoint host differs from the approved host");
                LlmEgressPolicy.Decision d = egress.check(LlmEgressPolicy.Channel.DATA, p.endpoint(spec));
                eg.put("allowed", d.allowed());
                eg.put("source", d.source());
                eg.put("host", d.host());
                if (d.reason() != null && !d.allowed()) eg.put("reason", d.reason());
                if (!d.allowed()) blockers.add("host not on the DATA egress allow-list");
            } else {
                eg.put("allowed", null);
                eg.put("source", "NOT_CONNECTED");
            }
            m.put("egress", eg);
            m.put("callable", blockers.isEmpty());
            m.put("blockers", blockers);
            List<Integer> positions = new ArrayList<>();
            List<String> order = routing.get(p.domain());
            if (order != null) {
                for (int i = 0; i < order.size(); i++) if (order.get(i).equals(p.code())) positions.add(i + 1);
            }
            m.put("routingPosition", positions.isEmpty() ? null : positions.get(0));
            m.put("usage", usageOf(p));
            out.add(m);
        }
        return out;
    }

    /** The governed fallback order per domain; a domain without one reads NOT_GOVERNED. */
    public List<Map<String, Object>> routing() {
        Map<String, List<String>> routing = registry.routing();
        Map<String, ExternalDataRegistry.Provider> byCode = new LinkedHashMap<>();
        for (ExternalDataRegistry.Provider p : registry.providers()) byCode.put(p.code(), p);
        LocalDate today = LocalDate.now(ZoneOffset.UTC);
        List<Map<String, Object>> out = new ArrayList<>();
        for (ExternalDataDomains.Spec d : registry.domains()) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("domain", d.code());
            m.put("label", d.label());
            m.put("owner", d.owner().name());
            List<String> order = routing.get(d.code());
            if (order == null || order.isEmpty()) {
                m.put("state", "NOT_GOVERNED");
                m.put("order", List.of());
            } else {
                m.put("state", "GOVERNED");
                List<Map<String, Object>> steps = new ArrayList<>();
                int i = 0;
                for (String code : order) {
                    i++;
                    ExternalDataRegistry.Provider p = byCode.get(code);
                    boolean callable = p != null && p.approved() && p.connected() && !p.licenceExpired(today)
                            && egress.check(LlmEgressPolicy.Channel.DATA, p.endpoint(d)).allowed();
                    steps.add(ExternalData.Fields.compact("position", i, "providerCode", code,
                            "providerName", p == null ? null : p.name(), "listed", p != null,
                            "approved", p != null && p.approved(), "callable", callable));
                }
                m.put("order", steps);
            }
            out.add(m);
        }
        return out;
    }

    /** One provider's quota and cost for its current period (cost from each metered call's own unit cost). */
    private Map<String, Object> usageOf(ExternalDataRegistry.Provider p) {
        String period = ExternalData.periodKey(p.quotaPeriod(), Instant.now());
        long used = calls.meteredCalls(p.code(), period);
        int extra = overrides.findByProviderCodeAndPeriodKey(p.code(), period).stream()
                .mapToInt(ExternalDataQuotaOverride::getExtraCalls).sum();
        int base = p.quotaCalls() == null ? 0 : p.quotaCalls();
        Map<String, Double> cost = new TreeMap<>();
        for (ExternalDataCall c : calls.findByPeriodKeyIn(List.of(period))) {
            if (c.isMetered() && p.code().equals(c.getProviderCode()) && c.getUnitCost() != null) {
                cost.merge(c.getCurrency() == null ? "NOT_STATED" : c.getCurrency(), c.getUnitCost(), Double::sum);
            }
        }
        return ExternalData.Fields.compact("periodKey", period, "period", p.quotaPeriod(), "meteredCalls", used,
                "baseQuota", base, "overrideCalls", extra, "limit", base + extra,
                "remaining", Math.max(0, base + extra - used), "exhausted", used >= base + extra,
                "costByCurrency", cost);
    }

    /** Quota and cost per provider for its current period, and the book's cost stated in ONE currency with a basis. */
    public Map<String, Object> usage() {
        List<Map<String, Object>> rows = new ArrayList<>();
        Map<String, Double> total = new TreeMap<>();
        for (ExternalDataRegistry.Provider p : registry.providers()) {
            Map<String, Object> u = new LinkedHashMap<>(usageOf(p));
            u.put("providerCode", p.code());
            u.put("providerName", p.name());
            u.put("domain", p.domain());
            u.put("unitCost", p.unitCost());
            u.put("currency", p.currency());
            rows.add(u);
            @SuppressWarnings("unchecked")
            Map<String, Double> c = (Map<String, Double>) u.get("costByCurrency");
            if (c != null) c.forEach((k, v) -> total.merge(k, v, Double::sum));
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("providers", rows);
        out.put("costByCurrency", total);
        Map<String, Object> stated = new LinkedHashMap<>();
        if (total.isEmpty()) {
            stated.put("basis", "SINGLE_CURRENCY");
            stated.put("amount", 0.0);
            stated.put("currency", null);
            stated.put("note", "no metered call in the current periods");
        } else if (total.size() == 1) {
            Map.Entry<String, Double> e = total.entrySet().iterator().next();
            stated.put("basis", "SINGLE_CURRENCY");
            stated.put("amount", e.getValue());
            stated.put("currency", e.getKey());
        } else {
            stated.put("basis", "FX_UNAVAILABLE");
            stated.put("amount", null);
            stated.put("currency", null);
            stated.put("warning", "provider costs are in " + String.join(" and ", total.keySet())
                    + "; the hub does not convert them, so no single total is stated");
        }
        out.put("totalCost", stated);
        out.put("overrides", hub.overrideViews());
        return out;
    }

    public List<Map<String, Object>> calls(String providerCode, String counterpartyRef) {
        List<ExternalDataCall> rows = providerCode != null && !providerCode.isBlank()
                ? calls.findTop200ByProviderCodeOrderByIdDesc(providerCode.trim())
                : counterpartyRef != null && !counterpartyRef.isBlank()
                ? calls.findTop200ByCounterpartyRefOrderByIdDesc(counterpartyRef.trim())
                : calls.findTop200ByOrderByIdDesc();
        return rows.stream().map(ExternalDataHub::callView).toList();
    }

    public Map<String, Object> record(Long id) {
        ExternalDataRecord r = records.findById(id).orElseThrow(() -> ApiException.notFound("No external data record " + id));
        return hub.recordView(r, capped(domainSpecs(), r.getDomain(), refreshOf(r.getProviderCode(), r.getRefreshDays())), null);
    }

    /** Refresh monitoring: every CURRENT record (both services) with its freshness against the refresh policy. */
    public Map<String, Object> freshness(LocalDate asOf) {
        Map<String, Integer> refresh;
        String registryNote = null;
        try {
            refresh = refreshPolicies();
        } catch (ApiException e) {
            refresh = Map.of();
            registryNote = "the registry could not be read, so each record is judged by the refresh policy it landed under: "
                    + e.getMessage();
        }
        Map<String, ExternalDataDomains.Spec> specs = domainSpecs();
        List<Map<String, Object>> rows = new ArrayList<>();
        int stale = 0;
        for (ExternalDataRecord r : records.findByRecordStateOrderByIdDesc(ExternalDataHub.CURRENT)) {
            if ("INDIVIDUAL".equals(r.getSubjectKind())) continue; // U4 lane e: a person's report is not a counterparty's
            Integer days = capped(specs, r.getDomain(), refresh.getOrDefault(r.getProviderCode(), r.getRefreshDays()));
            ExternalData.Freshness f = ExternalData.freshness(r.getFetchedAt(), days, asOf);
            if ("STALE".equals(f.status())) stale++;
            rows.add(ExternalData.Fields.compact("service", "counterparty-service", "recordId", r.getId(),
                    "counterpartyRef", r.getCounterpartyRef(), "domain", r.getDomain(), "providerCode", r.getProviderCode(),
                    "fetchedAt", r.getFetchedAt() == null ? null : r.getFetchedAt().toString(), "freshness", f.status(),
                    "refreshDays", f.refreshDays(), "ageDays", f.ageDays(), "dueBy", f.dueBy()));
        }
        Map<String, Object> orig = origination.freshness(asOf == null ? null : asOf.toString());
        Map<String, Object> out = new LinkedHashMap<>();
        Map<String, Object> origSection = new LinkedHashMap<>();
        if (Boolean.TRUE.equals(orig.get("read")) && orig.get("body") instanceof Map<?, ?> b && b.get("records") instanceof List<?> l) {
            for (Object o : l) {
                if (o instanceof Map<?, ?> m) {
                    @SuppressWarnings("unchecked")
                    Map<String, Object> row = new LinkedHashMap<>((Map<String, Object>) m);
                    row.put("service", "origination-service");
                    if ("STALE".equals(row.get("freshness"))) stale++;
                    rows.add(row);
                }
            }
            origSection.put("state", "READ");
        } else {
            origSection.put("state", "NOT_STATED");
            origSection.put("reason", orig.get("reason"));
        }
        out.put("asOf", (asOf == null ? LocalDate.now(ZoneOffset.UTC) : asOf).toString());
        out.put("records", rows);
        out.put("stale", stale);
        out.put("origination", origSection);
        if (registryNote != null) out.put("registryNote", registryNote);
        return out;
    }

    /** The per-counterparty External data panel: every domain, what came from where, when, under which licence. */
    public Map<String, Object> counterparty(Long id, LocalDate asOf) {
        Counterparty cp = counterparties.findById(id).orElseThrow(() -> ApiException.notFound("No counterparty " + id));
        Map<String, Integer> refresh;
        String registryNote = null;
        try {
            refresh = refreshPolicies();
        } catch (ApiException e) {
            refresh = Map.of();
            registryNote = e.getMessage();
        }
        Map<String, Object> orig = origination.forCounterparty(cp.getReference(), asOf == null ? null : asOf.toString());
        Map<String, Map<String, Object>> origDomains = new LinkedHashMap<>();
        if (Boolean.TRUE.equals(orig.get("read")) && orig.get("body") instanceof Map<?, ?> b && b.get("domains") instanceof List<?> l) {
            for (Object o : l) {
                if (o instanceof Map<?, ?> m && m.get("domain") != null) {
                    @SuppressWarnings("unchecked")
                    Map<String, Object> mm = (Map<String, Object>) m;
                    origDomains.put(String.valueOf(m.get("domain")), mm);
                }
            }
        }
        List<ExternalDataDomains.Spec> governed;
        try {
            governed = registry.domains();
        } catch (ApiException e) {
            // A read-only panel stays readable through a config-service outage (as it did in D3): the eight D3 domains
            // as shipped, with the reason stated. Fetching stays strict.
            governed = new ArrayList<>();
            for (ExternalData.Domain bd : ExternalData.Domain.values()) {
                governed.add(ExternalDataDomains.parse(bd.name(), ExternalDataDomains.builtInPayload(bd), 0, null, null));
            }
            registryNote = registryNote == null ? e.getMessage() : registryNote;
        }
        List<Map<String, Object>> domains = new ArrayList<>();
        for (ExternalDataDomains.Spec d : governed) {
            // Theme U: a jurisdiction-scoped domain (a country's registry, bureau, eKYC) is shown only for its own
            // jurisdiction's counterparties; an unscoped domain for every counterparty, as before.
            if (!d.serves(cp.getJurisdiction())) continue;
            // Theme P (review d-privacy-2): a person-screening domain is asked only through the individuals screening
            // door, so the counterparty's panel never offers it
            if (d.personScreening()) continue;
            if (d.personFacts()) continue; // U4 lane e: a person's bureau report is asked only through the individuals door
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("domain", d.code());
            m.put("label", d.label());
            m.put("owner", d.owner().name());
            // F5: the identifiers a person ENTERS with the request (e.g. a Bahrain CPR), so the panel can ask for them —
            // key and label only, never the pattern. Absent for a domain that takes none (the eight D3 domains).
            List<Map<String, Object>> entered = new ArrayList<>();
            for (ExternalDataDomains.IdentifierType t : d.identifierTypes()) {
                if ("REQUEST".equals(t.source())) entered.add(ExternalData.Fields.compact("key", t.key(), "label", t.label()));
            }
            if (!entered.isEmpty()) {
                m.put("requestIdentifiers", entered);
                // true when the domain's every identifier is request-entered: without one nothing can be asked
                m.put("requestIdentifierRequired", d.identifiers().stream().allMatch(k -> d.identifierType(k) != null
                        && "REQUEST".equals(d.identifierType(k).source())));
            }
            if (d.owner() == ExternalData.Owner.ORIGINATION) {
                Map<String, Object> od = origDomains.get(d.code());
                if (od != null) {
                    m.putAll(od);
                    m.put("owner", d.owner().name());
                } else {
                    m.put("state", "NOT_STATED");
                    m.put("reason", Boolean.TRUE.equals(orig.get("read"))
                            ? "origination-service holds no " + d.label() + " for this counterparty"
                            : String.valueOf(orig.get("reason")));
                }
                domains.add(m);
                continue;
            }
            ExternalDataRecord cur = records.findByCounterpartyRefAndDomainAndRecordStateOrderByIdDesc(cp.getReference(),
                    d.code(), ExternalDataHub.CURRENT).stream().findFirst().orElse(null);
            calls.findFirstByCounterpartyRefAndDomainOrderByIdDesc(cp.getReference(), d.code()).ifPresent(c ->
                    m.put("lastAttempt", ExternalData.Fields.compact("outcome", c.getOutcome(), "providerCode", c.getProviderCode(),
                            "at", c.getStartedAt() == null ? null : c.getStartedAt().toString(), "message", c.getMessage())));
            if (cur == null) {
                m.put("state", "NOT_STATED");
                m.put("reason", m.containsKey("lastAttempt")
                        ? "no usable answer has been received from a provider"
                        : "not fetched from any provider");
            } else {
                m.put("state", "STATED");
                m.put("record", hub.recordView(cur, d.effectiveRefreshDays(refresh.getOrDefault(cur.getProviderCode(),
                        cur.getRefreshDays())), asOf));
            }
            domains.add(m);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("counterpartyId", cp.getId());
        out.put("counterpartyRef", cp.getReference());
        out.put("legalName", cp.getLegalName());
        out.put("asOf", (asOf == null ? LocalDate.now(ZoneOffset.UTC) : asOf).toString());
        out.put("domains", domains);
        if (registryNote != null) out.put("registryNote", registryNote);
        if (!Boolean.TRUE.equals(orig.get("read"))) out.put("originationNote", orig.get("reason"));
        out.put("advisory", true);
        return out;
    }

    public List<Map<String, Object>> history(Long id, String domain) {
        Counterparty cp = counterparties.findById(id).orElseThrow(() -> ApiException.notFound("No counterparty " + id));
        String d = domain == null || domain.isBlank() ? null : domain.trim().toUpperCase(java.util.Locale.ROOT);
        Map<String, ExternalDataDomains.Spec> specs = domainSpecs();
        List<Map<String, Object>> out = new ArrayList<>();
        for (ExternalDataRecord r : records.findByCounterpartyRefOrderByIdDesc(cp.getReference())) {
            if (d != null && !d.equals(r.getDomain())) continue;
            out.add(hub.recordView(r, capped(specs, r.getDomain(), r.getRefreshDays()), null));
        }
        return out;
    }

    /**
     * F3: the governed domains, read FAIL-SOFT for a read-only view (as the panel reads them): an outage leaves every
     * record judged by its provider's refresh policy alone.
     */
    private Map<String, ExternalDataDomains.Spec> domainSpecs() {
        try {
            return registry.domainsByCode();
        } catch (ApiException e) {
            return Map.of();
        }
    }

    /**
     * F3: a provider's refresh policy capped by its domain's {@code freshness.maxRefreshDays}, as the served-from-record
     * and facts-of-record reads cap it. A domain no longer governed (or unreadable) keeps the provider's value.
     */
    private static Integer capped(Map<String, ExternalDataDomains.Spec> specs, String domain, Integer providerDays) {
        ExternalDataDomains.Spec spec = domain == null ? null : specs.get(domain);
        return spec == null ? providerDays : spec.effectiveRefreshDays(providerDays);
    }

    private Map<String, Integer> refreshPolicies() {
        Map<String, Integer> m = new LinkedHashMap<>();
        for (ExternalDataRegistry.Provider p : registry.providers()) {
            if (p.refreshDays() != null) m.put(p.code(), p.refreshDays());
        }
        return m;
    }

    private Integer refreshOf(String code, Integer fallback) {
        try {
            return refreshPolicies().getOrDefault(code, fallback);
        } catch (ApiException e) {
            return fallback;
        }
    }
}
