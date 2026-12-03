package com.helix.portfolio.service;

import com.helix.common.audit.AuditService;
import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.portfolio.client.PortfolioUpstreamClient;
import com.helix.portfolio.dto.IngestDtos.RawAccountConductFeed;
import com.helix.portfolio.entity.AccountConductValue;
import com.helix.portfolio.repo.AccountConductValueRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The core-banking ACCOUNT-CONDUCT feed (roadmap D2), the extension of the core-banking adapter
 * ({@link CoreBankingIngestionService}) from the facility position to the account's conduct: limit utilisation,
 * overdrawals, cheque / ECS returns, LC / BG devolvement, SMA / NPA status, interest-servicing delays and credit
 * summations, each a governed {@code ACCOUNT_CONDUCT_METRIC}.
 *
 * <p>INGEST: canonical Envelope → {@link AccountConductConnector} (validated against the governed definitions, read
 * strictly: config-service unreachable is a 502 and nothing is stored) → {@link IngestionGuard} on
 * {@code (CORE_BANKING, "ACCOUNT_CONDUCT/" + idempotencyKey)} — namespaced so a conduct delivery and a position
 * delivery from the same core-banking system can never claim each other's key — → one row per metric, a re-delivered
 * value for the same account, period and metric RESTATING the earlier row (both kept) → {@link Result} with warnings.</p>
 *
 * <p>READ: per obligor, every account and period CURRENT values verbatim with their unit and source delivery; an
 * obligor with no delivery is {@code stated: false} with the reason — never zeros. The read derives nothing.</p>
 */
@Service
public class AccountConductService {

    public static final String METRIC_TYPE = "ACCOUNT_CONDUCT_METRIC";
    public static final String KEY_PREFIX = "ACCOUNT_CONDUCT/";

    private final AccountConductConnector connector;
    private final AccountConductValueRepository values;
    private final PortfolioUpstreamClient upstream;
    private final IngestionGuard guard;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final TransactionTemplate readTx;

    public AccountConductService(AccountConductConnector connector, AccountConductValueRepository values,
                                 PortfolioUpstreamClient upstream, IngestionGuard guard, AuditService audit,
                                 PlatformTransactionManager txm) {
        this.connector = connector;
        this.values = values;
        this.upstream = upstream;
        this.guard = guard;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.readTx = new TransactionTemplate(txm);
        this.readTx.setReadOnly(true);
    }

    // ------------------------------------------------------------------------------------------- definitions

    /** The ACTIVE governed definitions keyed by metric code, read STRICTLY (502 naming config-service). */
    @SuppressWarnings("unchecked")
    public Map<String, Map<String, Object>> definitionsStrict() {
        List<Map<String, Object>> rows;
        try {
            rows = upstream.getListOrThrow("config", "/api/masters/{t}", METRIC_TYPE);
        } catch (PortfolioUpstreamClient.UpstreamUnavailable e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "the governed ACCOUNT_CONDUCT_METRIC definitions could"
                    + " not be read from config-service (" + e.getMessage() + "); nothing was stored");
        }
        return toDefs(rows);
    }

    /** The same, fail-soft (empty on an outage): labels for a read, never a gate. */
    public Map<String, Map<String, Object>> definitionsSoft() {
        try {
            return toDefs(upstream.getListOrThrow("config", "/api/masters/{t}", METRIC_TYPE));
        } catch (RuntimeException e) {
            return Map.of();
        }
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Map<String, Object>> toDefs(List<Map<String, Object>> rows) {
        Map<String, Map<String, Object>> out = new LinkedHashMap<>();
        for (Map<String, Object> r : rows) {
            Object key = r.get("recordKey");
            if (key == null || !(r.get("payload") instanceof Map<?, ?> p)) continue;
            if (Boolean.FALSE.equals(p.get("active"))) continue;
            out.put(String.valueOf(key), (Map<String, Object>) p);
        }
        return out;
    }

    public List<Map<String, Object>> definitions() {
        List<Map<String, Object>> out = new ArrayList<>();
        definitionsStrict().forEach((code, p) -> out.add(definitionView(code, p)));
        return out;
    }

    private static Map<String, Object> definitionView(String code, Map<String, Object> p) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("code", code);
        m.put("label", p.get("label"));
        m.put("unit", p.get("unit"));
        m.put("periodBasis", p.get("periodBasis"));
        m.put("aggregation", p.get("aggregation"));
        m.put("description", p.get("description"));
        if (p.get("allowedValues") != null) m.put("allowedValues", p.get("allowedValues"));
        return m;
    }

    // ------------------------------------------------------------------------------------------------ ingest

    public Result ingest(Envelope<RawAccountConductFeed> envelope, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor (the delivering system's principal) is required");
        }
        if (envelope == null || envelope.payload() == null) throw ApiException.badRequest("envelope payload is required");
        if (envelope.source() != null && envelope.source() != SourceSystem.CORE_BANKING) {
            throw ApiException.badRequest("the account-conduct feed is source CORE_BANKING, not " + envelope.source());
        }
        String key = envelope.idempotencyKey();
        if (key == null || key.isBlank()) throw ApiException.badRequest("idempotencyKey is required");
        String guardKey = KEY_PREFIX + key.trim();
        var prior = guard.priorIngestion(SourceSystem.CORE_BANKING, guardKey);
        if (prior.isPresent()) {
            return Result.duplicate(SourceSystem.CORE_BANKING, guardKey, prior.get().getCanonicalRef());
        }
        Map<String, Map<String, Object>> defs = definitionsStrict();
        Connector<RawAccountConductFeed, Canonical.AccountConduct> conn = connector.forMetrics(defs);
        List<String> warnings = new ArrayList<>(conn.validate(envelope.payload()));
        Provenance prov = Provenance.of(SourceSystem.CORE_BANKING, envelope.vendor(), guardKey,
                envelope.payloadVersion());
        Canonical.AccountConduct c = conn.map(envelope.payload(), prov);
        String who = actor.strip();
        String canonicalRef = "AccountConduct:" + c.counterpartyRef() + "/" + c.accountRef() + "/" + c.periodEnd();
        int restated = tx.execute(st -> {
            int n = 0;
            Instant now = Instant.now();
            for (Canonical.AccountConduct.Metric m : c.metrics()) {
                for (AccountConductValue prev : values.findByAccountRefAndPeriodStartAndPeriodEndAndMetricCodeAndStatus(
                        c.accountRef(), c.periodStart(), c.periodEnd(), m.code(), "CURRENT")) {
                    prev.setStatus("RESTATED");
                    prev.setRestatedAt(now);
                    prev.setRestatedByKey(guardKey);
                    values.save(prev);
                    n++;
                }
                AccountConductValue v = new AccountConductValue();
                v.setCounterpartyRef(c.counterpartyRef());
                v.setAccountRef(c.accountRef());
                v.setFacilityRef(c.facilityRef());
                v.setCurrency(c.currency());
                v.setPeriodStart(c.periodStart());
                v.setPeriodEnd(c.periodEnd());
                v.setPeriodLabel(c.periodLabel());
                v.setMetricCode(m.code());
                v.setUnit(m.unit());
                v.setNumericValue(m.value());
                v.setCodeValue(m.codeValue());
                v.setIngestionKey(guardKey);
                v.setVendor(envelope.vendor());
                v.setPayloadVersion(envelope.payloadVersion());
                v.setReceivedBy(who);
                v.setReceivedAt(now);
                v.setStatus("CURRENT");
                values.save(v);
            }
            guard.record(SourceSystem.CORE_BANKING, guardKey, canonicalRef,
                    "account conduct: %d metric(s) for %s account %s, %s..%s".formatted(c.metrics().size(),
                            c.counterpartyRef(), c.accountRef(), c.periodStart(), c.periodEnd()));
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("accountRef", c.accountRef());
            d.put("periodStart", c.periodStart().toString());
            d.put("periodEnd", c.periodEnd().toString());
            d.put("metrics", c.metrics().stream().map(Canonical.AccountConduct.Metric::code).toList());
            d.put("restated", n);
            d.put("idempotencyKey", guardKey);
            d.put("deliveredBy", who);
            d.put("warnings", warnings);
            audit.engine("ACCOUNT_CONDUCT_INGESTED", "Counterparty", c.counterpartyRef(),
                    "Core-banking conduct for account %s (%s..%s): %d metric(s)%s%s".formatted(c.accountRef(),
                            c.periodStart(), c.periodEnd(), c.metrics().size(),
                            n == 0 ? "" : ", " + n + " restated", warnings.isEmpty() ? "" : " (warnings surfaced)"), d);
            return n;
        });
        return Result.accepted(SourceSystem.CORE_BANKING, guardKey, canonicalRef,
                "%d conduct metric(s) recorded for account %s%s".formatted(c.metrics().size(), c.accountRef(),
                        restated == 0 ? "" : " (" + restated + " earlier value(s) restated)"), warnings);
    }

    // -------------------------------------------------------------------------------------------------- read

    /** Every CURRENT value of the obligor, verbatim, by account and period; {@code stated:false} when none. */
    public Map<String, Object> obligor(String counterpartyRef) {
        List<AccountConductValue> rows = readTx.execute(st ->
                values.findByCounterpartyRefOrderByAccountRefAscPeriodEndAscIdAsc(counterpartyRef));
        Map<String, Map<String, Object>> defs = definitionsSoft();
        long restated = rows.stream().filter(r -> "RESTATED".equals(r.getStatus())).count();
        List<AccountConductValue> current = rows.stream().filter(r -> "CURRENT".equals(r.getStatus())).toList();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("counterpartyRef", counterpartyRef);
        out.put("source", "core-banking account-conduct feed (CORE_BANKING), POST /portfolio/api/portfolio/conduct"
                + "/ingest/core-banking");
        out.put("stated", !current.isEmpty());
        out.put("notStated", current.isEmpty()
                ? "no account-conduct data has been delivered by the core-banking system for " + counterpartyRef : null);
        out.put("restatedValueCount", restated);
        Map<String, Map<String, Object>> accounts = new LinkedHashMap<>();
        for (AccountConductValue v : current) {
            Map<String, Object> acc = accounts.computeIfAbsent(v.getAccountRef(), k -> {
                Map<String, Object> a = new LinkedHashMap<>();
                a.put("accountRef", v.getAccountRef());
                a.put("facilityRef", v.getFacilityRef());
                a.put("currency", v.getCurrency());
                a.put("periods", new LinkedHashMap<String, Map<String, Object>>());
                return a;
            });
            @SuppressWarnings("unchecked")
            Map<String, Map<String, Object>> periods = (Map<String, Map<String, Object>>) acc.get("periods");
            Map<String, Object> per = periods.computeIfAbsent(v.getPeriodStart() + ".." + v.getPeriodEnd(), k -> {
                Map<String, Object> p = new LinkedHashMap<>();
                p.put("periodStart", v.getPeriodStart().toString());
                p.put("periodEnd", v.getPeriodEnd().toString());
                p.put("periodLabel", v.getPeriodLabel());
                p.put("metrics", new ArrayList<Map<String, Object>>());
                return p;
            });
            @SuppressWarnings("unchecked")
            List<Map<String, Object>> ms = (List<Map<String, Object>>) per.get("metrics");
            ms.add(valueView(v, defs));
        }
        List<Map<String, Object>> accList = new ArrayList<>();
        for (Map<String, Object> a : accounts.values()) {
            @SuppressWarnings("unchecked")
            Map<String, Map<String, Object>> periods = (Map<String, Map<String, Object>>) a.get("periods");
            Map<String, Object> copy = new LinkedHashMap<>(a);
            copy.put("periods", new ArrayList<>(periods.values()));
            accList.add(copy);
        }
        out.put("accounts", accList);
        List<Map<String, Object>> latest = new ArrayList<>();
        for (Map.Entry<String, Map<String, AccountConductValue>> e : latestByAccount(current).entrySet()) {
            for (AccountConductValue v : e.getValue().values()) latest.add(valueView(v, defs));
        }
        out.put("latest", latest);
        out.put("asOf", current.stream().map(AccountConductValue::getPeriodEnd).max(Comparator.naturalOrder())
                .map(LocalDate::toString).orElse(null));
        List<Map<String, Object>> used = new ArrayList<>();
        current.stream().map(AccountConductValue::getMetricCode).distinct().sorted().forEach(code ->
                used.add(definitionView(code, defs.getOrDefault(code, Map.of()))));
        out.put("definitions", used);
        return out;
    }

    /** For each account, each metric's value in that account's LATEST period (CURRENT rows only). */
    public Map<String, Map<String, AccountConductValue>> latestFor(String counterpartyRef) {
        List<AccountConductValue> rows = readTx.execute(st ->
                values.findByCounterpartyRefOrderByAccountRefAscPeriodEndAscIdAsc(counterpartyRef));
        return latestByAccount(rows.stream().filter(r -> "CURRENT".equals(r.getStatus())).toList());
    }

    private static Map<String, Map<String, AccountConductValue>> latestByAccount(List<AccountConductValue> current) {
        Map<String, LocalDate> lastEnd = new LinkedHashMap<>();
        for (AccountConductValue v : current) {
            lastEnd.merge(v.getAccountRef(), v.getPeriodEnd(), (a, b) -> a.isAfter(b) ? a : b);
        }
        Map<String, Map<String, AccountConductValue>> out = new LinkedHashMap<>();
        for (AccountConductValue v : current) {
            if (!v.getPeriodEnd().equals(lastEnd.get(v.getAccountRef()))) continue;
            out.computeIfAbsent(v.getAccountRef(), k -> new LinkedHashMap<>()).put(v.getMetricCode(), v);
        }
        return out;
    }

    private static Map<String, Object> valueView(AccountConductValue v, Map<String, Map<String, Object>> defs) {
        Map<String, Object> m = new LinkedHashMap<>();
        Map<String, Object> def = defs.getOrDefault(v.getMetricCode(), Map.of());
        m.put("code", v.getMetricCode());
        m.put("label", def.get("label") == null ? v.getMetricCode() : def.get("label"));
        m.put("unit", v.getUnit());
        m.put("value", v.getNumericValue());
        m.put("codeValue", v.getCodeValue());
        m.put("currency", "AMOUNT".equals(v.getUnit()) ? v.getCurrency() : null);
        m.put("accountRef", v.getAccountRef());
        m.put("periodStart", v.getPeriodStart().toString());
        m.put("periodEnd", v.getPeriodEnd().toString());
        m.put("periodLabel", v.getPeriodLabel());
        m.put("ingestionKey", v.getIngestionKey());
        m.put("receivedAt", v.getReceivedAt());
        return m;
    }
}
