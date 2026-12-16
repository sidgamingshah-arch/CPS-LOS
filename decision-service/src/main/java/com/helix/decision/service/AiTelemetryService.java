package com.helix.decision.service;

import com.helix.common.llm.LlmTelemetry;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.client.AiCamClient;
import com.helix.decision.client.UpstreamClient;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.ParameterizedTypeReference;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.stereotype.Service;
import org.springframework.web.client.RestClient;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.net.http.HttpClient;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;

/**
 * Theme C4 — the AI telemetry dashboard's ONE read: every service's usage-ledger telemetry for a period
 * ({@code /api/llm/usage/telemetry}, helix-common {@link LlmTelemetry}), merged per capability and service, priced
 * once against the governed {@code LLM_PRICE} master, and joined to AI CAM's own run analytics (untraceable figures)
 * through {@link AiCamClient}. Read-only and fail-soft per source: a service that cannot be read is listed in
 * {@code sources} as NOT_STATED with the reason, never as zero calls.
 *
 * <h2>Cost (one currency with a basis)</h2>
 * <ul>
 *   <li>{@code NO_MODEL_CALL}: no model call in the group — amount null ("No model call", not 0).</li>
 *   <li>{@code NOT_STATED}: a model call whose provider + model label has no governed price (or no label), or the
 *       price master could not be read — amount null; the priced part is kept per currency beside it.</li>
 *   <li>{@code SINGLE_CURRENCY}: every model call priced, in one currency — the amount.</li>
 *   <li>{@code FX_UNAVAILABLE}: every call priced but in more than one currency — amount null with a warning; two
 *       currencies are never added as one unit (per-currency totals are kept).</li>
 * </ul>
 * Cost = promptTokens / 1000 x inputPer1k + completionTokens / 1000 x outputPer1k, per (provider, label) group, from
 * the ledger's own token counts. A replay records zero tokens (the ledger describes this run).
 */
@Service
public class AiTelemetryService {

    private static final Logger log = LoggerFactory.getLogger(AiTelemetryService.class);
    public static final String PRICE_MASTER = "LLM_PRICE";

    /** Service key -> gateway prefix (the screen drills down through the gateway). */
    static final Map<String, String> PREFIX = Map.of("config", "config", "counterparty", "counterparty",
            "origination", "origination", "risk", "risk", "decision", "decision", "portfolio", "portfolio",
            "copilot", "copilot", "limit", "limits", "workflow", "workflow");

    private final LlmTelemetry self;
    private final UpstreamClient upstream;
    private final AiCamClient aiCam;
    private final Map<String, RestClient> remotes = new LinkedHashMap<>();

    public AiTelemetryService(LlmTelemetry self, UpstreamClient upstream, AiCamClient aiCam,
                              @Value("${helix.config-service.base-url:http://localhost:8081}") String config,
                              @Value("${helix.counterparty-service.base-url:http://localhost:8082}") String counterparty,
                              @Value("${helix.origination-service.base-url:http://localhost:8083}") String origination,
                              @Value("${helix.risk-service.base-url:http://localhost:8084}") String risk,
                              @Value("${helix.portfolio-service.base-url:http://localhost:8086}") String portfolio,
                              @Value("${helix.copilot-service.base-url:http://localhost:8087}") String copilot,
                              @Value("${helix.limit-service.base-url:http://localhost:8088}") String limit,
                              @Value("${helix.workflow-service.base-url:http://localhost:8089}") String workflow) {
        this.self = self;
        this.upstream = upstream;
        this.aiCam = aiCam;
        JdkClientHttpRequestFactory f = new JdkClientHttpRequestFactory(HttpClient.newBuilder()
                .version(HttpClient.Version.HTTP_1_1).connectTimeout(Duration.ofSeconds(3)).build());
        f.setReadTimeout(Duration.ofSeconds(20));
        Map<String, String> urls = new LinkedHashMap<>();
        urls.put("config", config);
        urls.put("counterparty", counterparty);
        urls.put("origination", origination);
        urls.put("risk", risk);
        urls.put("portfolio", portfolio);
        urls.put("copilot", copilot);
        urls.put("limit", limit);
        urls.put("workflow", workflow);
        urls.forEach((k, u) -> remotes.put(k, RestClient.builder().requestFactory(f).baseUrl(u).build()));
    }

    public Map<String, Object> telemetry(String from, String to, String bucket) {
        LlmTelemetry.Period p = LlmTelemetry.Period.of(from, to, bucket);
        String f = p.from().toString(), t = p.to().toString(), b = p.bucket();
        List<Map<String, Object>> sources = new ArrayList<>();
        List<Map<String, Object>> rows = new ArrayList<>();
        List<String> buckets = null;
        // decision-service itself, in process.
        Map<String, Object> mine = self.forPeriod(f, t, b);
        buckets = strings(mine.get("buckets"));
        absorb("decision", mine, rows, sources);
        for (Map.Entry<String, RestClient> en : remotes.entrySet()) {
            try {
                Map<String, Object> r = en.getValue().get()
                        .uri(u -> u.path("/api/llm/usage/telemetry").queryParam("from", f).queryParam("to", t)
                                .queryParam("bucket", b).build())
                        .retrieve().body(new ParameterizedTypeReference<Map<String, Object>>() { });
                absorb(en.getKey(), r == null ? Map.of() : r, rows, sources);
            } catch (Exception e) {
                log.warn("AI telemetry: {} usage ledger unreadable: {}", en.getKey(), e.toString());
                sources.add(source(en.getKey(), "NOT_STATED",
                        en.getKey() + "-service's usage ledger could not be read: " + UpstreamErrors.reason(e), null));
            }
        }
        Prices prices = prices();
        long calls = 0, modelCalls = 0, noCall = 0, prompt = 0, completion = 0, withheld = 0, answers = 0, inj = 0;
        Map<String, Long> outcomes = new LinkedHashMap<>();
        List<Map<String, Object>> allGroups = new ArrayList<>();
        for (Map<String, Object> r : rows) {
            List<Map<String, Object>> groups = maps(r.get("priceGroups"));
            r.put("cost", cost(groups, num(r.get("modelCalls")), prices));
            allGroups.addAll(groups);
            calls += num(r.get("calls"));
            modelCalls += num(r.get("modelCalls"));
            noCall += num(r.get("noCallAbstentions"));
            inj += num(r.get("injectionFlagged"));
            answers += num(r.get("modelAnswers"));
            Map<String, Object> tok = map(r.get("tokens"));
            prompt += num(tok.get("prompt"));
            completion += num(tok.get("completion"));
            for (Map.Entry<String, Object> o : map(r.get("outcomes")).entrySet()) {
                outcomes.merge(o.getKey(), num(o.getValue()), Long::sum);
            }
            withheld += num(map(r.get("outcomes")).get("QUARANTINED"));
        }
        rows.sort((x, y) -> {
            int c = Long.compare(num(y.get("calls")) + num(y.get("noCallAbstentions")),
                    num(x.get("calls")) + num(x.get("noCallAbstentions")));
            return c != 0 ? c : String.valueOf(x.get("capability")).compareTo(String.valueOf(y.get("capability")));
        });
        Map<String, Object> totals = new LinkedHashMap<>();
        totals.put("calls", calls);
        totals.put("modelCalls", modelCalls);
        totals.put("noCallAbstentions", noCall);
        totals.put("outcomes", outcomes);
        totals.put("injectionFlagged", inj);
        totals.put("tokens", Map.of("prompt", prompt, "completion", completion, "total", prompt + completion));
        totals.put("cost", cost(allGroups, modelCalls, prices));
        Map<String, Object> halluc = new LinkedHashMap<>();
        halluc.put("withheld", withheld);
        halluc.put("modelAnswers", answers);
        halluc.put("withheldRate", rate(withheld, answers));
        halluc.put("basis", "answers the answer screen withheld (QUARANTINED) / calls a model answered, from the usage "
                + "ledger; AI CAM's untraceable figures are reported beside it, from AI CAM's own analytics");
        halluc.put("aicam", aicam(p));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("from", f);
        out.put("to", t);
        out.put("bucket", b);
        out.put("buckets", buckets == null ? List.of() : buckets);
        out.put("generatedAt", Instant.now().toString());
        out.put("sources", sources);
        out.put("prices", prices.describe());
        out.put("totals", totals);
        out.put("hallucinationProxy", halluc);
        out.put("rows", rows);
        return out;
    }

    private static void absorb(String key, Map<String, Object> r, List<Map<String, Object>> rows,
                               List<Map<String, Object>> sources) {
        String gates = String.valueOf(r.getOrDefault("humanGates", "OK"));
        sources.add(source(key, "OK", Boolean.TRUE.equals(r.get("truncated"))
                ? "more rows than one read holds; the period's figures cover the oldest " + r.get("rowsRead") + " rows"
                : null, "OK".equals(gates) ? null : String.valueOf(r.get("humanGatesReason"))));
        for (Map<String, Object> c : maps(r.get("byCapability"))) {
            Map<String, Object> row = new LinkedHashMap<>(c);
            row.put("serviceKey", key);
            row.put("gatewayPrefix", PREFIX.getOrDefault(key, key));
            rows.add(row);
        }
    }

    private static Map<String, Object> source(String key, String status, String reason, String gatesReason) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("service", key);
        m.put("status", status);
        m.put("reason", reason);
        m.put("humanGates", gatesReason == null ? "OK" : "NOT_STATED");
        m.put("humanGatesReason", gatesReason);
        return m;
    }

    // ------------------------------------------------------------------ price master

    record Price(String provider, String label, double in, double out, String currency, Long recordId) {
    }

    record Prices(Map<String, Price> byKey, String unreadable) {
        Map<String, Object> describe() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("master", PRICE_MASTER);
            m.put("status", unreadable == null ? "OK" : "NOT_STATED");
            m.put("reason", unreadable);
            m.put("records", byKey.size());
            List<Map<String, Object>> list = new ArrayList<>();
            for (Price p : byKey.values()) {
                Map<String, Object> e = new LinkedHashMap<>();
                e.put("provider", p.provider());
                e.put("modelLabel", p.label());
                e.put("inputPer1k", p.in());
                e.put("outputPer1k", p.out());
                e.put("currency", p.currency());
                list.add(e);
            }
            m.put("prices", list);
            return m;
        }
    }

    private Prices prices() {
        try {
            Map<String, Price> by = new TreeMap<>();
            for (UpstreamClient.MasterRecordDto r : upstream.mastersStrict(PRICE_MASTER)) {
                Map<String, Object> p = r.payload() == null ? Map.of() : r.payload();
                String provider = str(p.get("provider")), label = str(p.get("modelLabel")), ccy = str(p.get("currency"));
                if (provider == null || label == null || ccy == null
                        || !(p.get("inputPer1k") instanceof Number in) || !(p.get("outputPer1k") instanceof Number o)) {
                    continue;   // the master's validator refuses these; a stray row prices nothing
                }
                by.put(key(provider, label), new Price(provider, label, in.doubleValue(), o.doubleValue(),
                        ccy.toUpperCase(Locale.ROOT), r.id()));
            }
            return new Prices(by, null);
        } catch (ApiException e) {
            return new Prices(Map.of(), "the LLM_PRICE master could not be read: " + e.getMessage());
        }
    }

    static String key(String provider, String label) {
        return (provider == null ? "" : provider.trim().toLowerCase(Locale.ROOT)) + ":"
                + (label == null ? "" : label.trim().toLowerCase(Locale.ROOT));
    }

    /** The cost of a set of (provider, label) token groups — see the class note for the basis rules. */
    static Map<String, Object> cost(List<Map<String, Object>> groups, long modelCalls, Prices prices) {
        Map<String, Object> c = new LinkedHashMap<>();
        Map<String, BigDecimal> byCcy = new TreeMap<>();
        long priced = 0, unpriced = 0;
        Map<String, Map<String, Object>> missing = new LinkedHashMap<>();
        for (Map<String, Object> g : groups) {
            long n = num(g.get("modelCalls"));
            if (n == 0) continue;
            String provider = str(g.get("provider")), label = str(g.get("modelLabel"));
            Price p = label == null || prices.unreadable() != null ? null : prices.byKey().get(key(provider, label));
            if (p == null) {
                unpriced += n;
                String k = provider + ":" + (label == null ? "" : label);
                Map<String, Object> m = missing.computeIfAbsent(k, x -> {
                    Map<String, Object> e = new LinkedHashMap<>();
                    e.put("provider", provider);
                    e.put("modelLabel", label);
                    e.put("modelCalls", 0L);
                    e.put("reason", prices.unreadable() != null ? prices.unreadable()
                            : label == null ? "no model label is declared for these calls (LLM configuration)"
                            : "no governed LLM_PRICE for " + provider + ":" + label);
                    return e;
                });
                m.put("modelCalls", num(m.get("modelCalls")) + n);
                continue;
            }
            priced += n;
            BigDecimal amt = BigDecimal.valueOf(num(g.get("promptTokens"))).multiply(BigDecimal.valueOf(p.in()))
                    .add(BigDecimal.valueOf(num(g.get("completionTokens"))).multiply(BigDecimal.valueOf(p.out())))
                    .divide(BigDecimal.valueOf(1000), 6, RoundingMode.HALF_UP);
            byCcy.merge(p.currency(), amt, BigDecimal::add);
        }
        Map<String, Object> per = new LinkedHashMap<>();
        byCcy.forEach((k, v) -> per.put(k, v.setScale(6, RoundingMode.HALF_UP).doubleValue()));
        c.put("byCurrency", per);
        c.put("pricedModelCalls", priced);
        c.put("unpricedModelCalls", unpriced);
        c.put("unpriced", new ArrayList<>(missing.values()));
        if (modelCalls == 0 || (priced == 0 && unpriced == 0)) {
            c.put("basis", "NO_MODEL_CALL");
            c.put("amount", null);
            c.put("currency", null);
            c.put("note", "No model call in the period, so nothing was spent on one");
        } else if (unpriced > 0) {
            c.put("basis", "NOT_STATED");
            c.put("amount", null);
            c.put("currency", null);
            c.put("note", unpriced + " model call(s) have no governed price"
                    + (priced > 0 ? "; the priced part is kept per currency" : ""));
        } else if (byCcy.size() == 1) {
            Map.Entry<String, BigDecimal> e = byCcy.entrySet().iterator().next();
            c.put("basis", "SINGLE_CURRENCY");
            c.put("amount", e.getValue().setScale(6, RoundingMode.HALF_UP).doubleValue());
            c.put("currency", e.getKey());
            c.put("note", null);
        } else {
            c.put("basis", "FX_UNAVAILABLE");
            c.put("amount", null);
            c.put("currency", null);
            c.put("note", "Priced in " + String.join(" and ", byCcy.keySet())
                    + "; two currencies are not added as one figure (see the per-currency amounts)");
        }
        return c;
    }

    // ------------------------------------------------------------------ AI CAM

    private Map<String, Object> aicam(LlmTelemetry.Period p) {
        int days = (int) Math.max(1, Math.ceil(Duration.between(p.from(), Instant.now()).toMinutes() / 1440.0));
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("source", "AI CAM GET /api/analytics/runs (aggregates only)");
        m.put("windowDays", days);
        m.put("windowNote", "AI CAM reports the last " + days + " day(s) ending now, the window that covers the period's"
                + " start; its figures are not cut at the period's end");
        try {
            Map<String, Object> r = aiCam.analyticsRuns(days, "system.decision-service");
            Map<String, Object> tot = map(r.get("totals"));
            long untraced = num(tot.get("untraceable_figures"));
            long blocks = num(tot.get("blocks_total"));
            m.put("status", "OK");
            m.put("reason", null);
            m.put("runs", num(tot.get("runs")));
            m.put("blocksDrafted", blocks);
            m.put("blocksFailed", num(tot.get("blocks_failed")));
            m.put("untraceableFigures", untraced);
            m.put("untraceablePerBlock", blocks == 0 ? null
                    : Math.round((double) untraced / blocks * 10_000d) / 10_000d);
            m.put("tokensIn", num(tot.get("tokens_in")));
            m.put("tokensOut", num(tot.get("tokens_out")));
        } catch (Exception e) {
            // The client's refusal names the drafting fallback, which is not this read's business.
            String why = e.getMessage() == null ? e.getClass().getSimpleName()
                    : e.getMessage().replace(" " + AiCamClient.FALLBACK_HINT, "").replace(AiCamClient.FALLBACK_HINT, "").trim();
            m.put("status", "NOT_STATED");
            m.put("reason", why);
        }
        return m;
    }

    // ------------------------------------------------------------------ helpers

    static Double rate(long num, long den) {
        return den <= 0 ? null : Math.round((double) num / den * 10_000d) / 10_000d;
    }

    static long num(Object o) {
        return o instanceof Number n ? n.longValue() : 0L;
    }

    static String str(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }

    @SuppressWarnings("unchecked")
    static Map<String, Object> map(Object o) {
        return o instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
    }

    @SuppressWarnings("unchecked")
    static List<Map<String, Object>> maps(Object o) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (o instanceof List<?> l) {
            for (Object x : l) {
                if (x instanceof Map<?, ?> m) out.add((Map<String, Object>) m);
            }
        }
        return out;
    }

    static List<String> strings(Object o) {
        List<String> out = new ArrayList<>();
        if (o instanceof List<?> l) l.forEach(x -> out.add(String.valueOf(x)));
        return out;
    }
}
