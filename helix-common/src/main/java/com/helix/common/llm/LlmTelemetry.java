package com.helix.common.llm;

import com.helix.common.audit.AuditEvent;
import com.helix.common.audit.AuditEventRepository;
import com.helix.common.web.ApiException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.domain.PageRequest;
import org.springframework.stereotype.Service;

import java.time.Duration;
import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;

/**
 * Theme C4 — the AI telemetry of ONE service over ONE period, computed from its own usage ledger
 * ({@link LlmUsage}) and its own audit trail (the human gates, {@link AiHumanGates}). Descriptive and read-only:
 * every count is a ledger row or a gate event; a percentile is over the rows it names; a rate with no denominator
 * is {@code null}. Cost is NOT computed here: each capability carries its token groups per (provider, model label),
 * and the cross-service aggregator (decision-service {@code /api/ai/telemetry}) prices them against the governed
 * {@code LLM_PRICE} master once, in one currency with a basis.
 *
 * <h2>What counts as a model call</h2>
 * <p>{@link LlmUsage#getModelCall()} when the row states it. A row written before the column existed counts as a
 * model call when the provider answered ({@code configured}) or the answer was withheld — the only outcomes that
 * prove a request left. Latency percentiles and token / cost groups are over model calls only: provider
 * {@code none}, an egress refusal and a no-call abstention took no model time.</p>
 */
@Service
public class LlmTelemetry {

    private static final Logger log = LoggerFactory.getLogger(LlmTelemetry.class);

    /** Rows read for one period at most; beyond it the answer says it is truncated (never silently partial). */
    static final int MAX_ROWS = 100_000;
    static final int MAX_BUCKETS = 400;
    static final List<String> OUTCOMES = List.of("ANSWERED", "ABSTAINED", "QUARANTINED", "EGRESS_REFUSED", "FAILED",
            "NOT_CONFIGURED", "NOT_STATED");
    /** Fixed confidence buckets [from, to) — the last one closed at 1.0. */
    static final double[] CONF_EDGES = {0.0, 0.5, 0.7, 0.85, 0.95, 1.0000001};

    private final LlmUsageRepository repo;
    private final ObjectProvider<AuditEventRepository> audit;
    private final String service;

    public LlmTelemetry(LlmUsageRepository repo, ObjectProvider<AuditEventRepository> audit,
                        @Value("${spring.application.name:unknown}") String service) {
        this.repo = repo;
        this.audit = audit;
        this.service = service;
    }

    /** A period [from, to) and its trend bucket. Default: the last 30 days, by DAY. */
    public record Period(Instant from, Instant to, String bucket) {
        public static Period of(String from, String to, String bucket) {
            Instant t;
            Instant f;
            try {
                t = to == null || to.isBlank() ? Instant.now() : Instant.parse(to.trim());
                f = from == null || from.isBlank() ? t.minus(30, ChronoUnit.DAYS) : Instant.parse(from.trim());
            } catch (DateTimeParseException e) {
                throw ApiException.badRequest("from / to must be ISO-8601 instants (e.g. 2026-11-01T00:00:00Z): "
                        + e.getParsedString());
            }
            if (!f.isBefore(t)) {
                throw ApiException.badRequest("from must be before to");
            }
            String b = bucket == null || bucket.isBlank() ? "DAY" : bucket.trim().toUpperCase(Locale.ROOT);
            if (!List.of("HOUR", "DAY", "WEEK").contains(b)) {
                throw ApiException.badRequest("bucket must be HOUR, DAY or WEEK");
            }
            return new Period(f, t, b);
        }

        public Duration step() {
            return switch (bucket) {
                case "HOUR" -> Duration.ofHours(1);
                case "WEEK" -> Duration.ofDays(7);
                default -> Duration.ofDays(1);
            };
        }

        /** Bucket starts, aligned to the bucket from {@code from} (truncated to the hour / day). */
        public List<Instant> starts() {
            Instant s = "HOUR".equals(bucket) ? from.truncatedTo(ChronoUnit.HOURS) : from.truncatedTo(ChronoUnit.DAYS);
            List<Instant> out = new ArrayList<>();
            Duration st = step();
            for (Instant i = s; i.isBefore(to); i = i.plus(st)) {
                out.add(i);
                if (out.size() > MAX_BUCKETS) {
                    throw ApiException.badRequest("the period holds more than " + MAX_BUCKETS + " " + bucket
                            + " buckets; choose a wider bucket or a shorter period");
                }
            }
            return out;
        }
    }

    /** Whether a request was sent to a provider (or a cassette replayed) on this row. */
    static boolean modelCalled(LlmUsage u) {
        if (u.getModelCall() != null) {
            return u.getModelCall();
        }
        return u.isConfigured() || "QUARANTINED".equals(u.getOutcome());
    }

    static boolean noCallAbstention(LlmUsage u) {
        return Boolean.FALSE.equals(u.getModelCall()) && "ABSTAINED".equals(u.getOutcome());
    }

    public Map<String, Object> forPeriod(String from, String to, String bucket) {
        Period p = Period.of(from, to, bucket);
        List<Instant> starts = p.starts();
        List<LlmUsage> rows = repo.inPeriod(p.from(), p.to(), PageRequest.of(0, MAX_ROWS + 1));
        boolean truncated = rows.size() > MAX_ROWS;
        if (truncated) {
            rows = rows.subList(0, MAX_ROWS);
        }
        Map<String, List<LlmUsage>> byCap = new TreeMap<>();
        for (LlmUsage u : rows) {
            byCap.computeIfAbsent(u.getCapability() == null ? "(unknown)" : u.getCapability(), k -> new ArrayList<>()).add(u);
        }
        gateError.remove();
        Map<String, Map<String, Object>> gates = gates(p);
        String gatesUnreadable = gateError.get();
        gateError.remove();
        List<Map<String, Object>> caps = new ArrayList<>();
        Set<String> seen = new LinkedHashSet<>();
        for (Map.Entry<String, List<LlmUsage>> en : byCap.entrySet()) {
            seen.add(en.getKey());
            caps.add(capability(en.getKey(), en.getValue(), starts, p, gates.get(en.getKey())));
        }
        // A gate decided in the period for a capability with no ledger row in it (the output was drafted earlier).
        for (Map.Entry<String, Map<String, Object>> g : gates.entrySet()) {
            if (!seen.contains(g.getKey())) {
                caps.add(capability(g.getKey(), List.of(), starts, p, g.getValue()));
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", service);
        out.put("from", p.from().toString());
        out.put("to", p.to().toString());
        out.put("bucket", p.bucket());
        out.put("buckets", starts.stream().map(Instant::toString).toList());
        out.put("rowsRead", rows.size());
        out.put("truncated", truncated);
        // The human gates: OK, or NOT_STATED with the reason (each capability's humanGate is then null).
        out.put("humanGates", gatesUnreadable == null ? "OK" : "NOT_STATED");
        out.put("humanGatesReason", gatesUnreadable);
        out.put("byCapability", caps);
        return out;
    }

    private Map<String, Object> capability(String cap, List<LlmUsage> rows, List<Instant> starts, Period p,
                                           Map<String, Object> gate) {
        Map<String, Long> outcomes = new LinkedHashMap<>();
        OUTCOMES.forEach(o -> outcomes.put(o, 0L));
        Map<String, Long> abstentionKinds = new TreeMap<>();
        long calls = 0, modelCalls = 0, noCall = 0, injection = 0, prompt = 0, completion = 0, unlabelled = 0;
        List<Long> latency = new ArrayList<>();
        List<Double> conf = new ArrayList<>();
        Map<String, Map<String, Object>> priceGroups = new LinkedHashMap<>();
        int n = starts.size();
        long[] tCalls = new long[n], tModel = new long[n], tFailed = new long[n], tWithheld = new long[n],
                tAbstained = new long[n], tTokens = new long[n];
        List<List<Long>> tLatency = new ArrayList<>();
        for (int i = 0; i < n; i++) tLatency.add(new ArrayList<>());
        long stepMs = p.step().toMillis();
        Instant base = starts.isEmpty() ? p.from() : starts.get(0);
        for (LlmUsage u : rows) {
            boolean nc = noCallAbstention(u);
            String outcome = u.getOutcome() == null ? "NOT_STATED" : u.getOutcome();
            outcomes.merge(outcomes.containsKey(outcome) ? outcome : "NOT_STATED", 1L, Long::sum);
            if ("ABSTAINED".equals(outcome)) {
                abstentionKinds.merge(u.getAbstentionKind() == null ? "NOT_STATED" : u.getAbstentionKind(), 1L, Long::sum);
            }
            if (u.getSafetyFlags() != null && u.getSafetyFlags().contains("INJECTION_SUSPECTED")) injection++;
            int b = u.getOccurredAt() == null ? -1
                    : (int) Math.floorDiv(u.getOccurredAt().toEpochMilli() - base.toEpochMilli(), stepMs);
            boolean inB = b >= 0 && b < n;
            if (nc) {
                noCall++;
            } else {
                calls++;
                if (inB) tCalls[b]++;
            }
            if (inB && "ABSTAINED".equals(outcome)) tAbstained[b]++;
            if (inB && "QUARANTINED".equals(outcome)) tWithheld[b]++;
            if (inB && "FAILED".equals(outcome)) tFailed[b]++;
            if (u.getConfidence() != null) conf.add(u.getConfidence());
            if (!modelCalled(u)) {
                continue;
            }
            modelCalls++;
            latency.add(u.getLatencyMs());
            prompt += u.getPromptTokens();
            completion += u.getCompletionTokens();
            if (inB) {
                tModel[b]++;
                tTokens[b] += u.getTotalTokens();
                tLatency.get(b).add(u.getLatencyMs());
            }
            String provider = u.getProvider() == null ? "(not stated)" : u.getProvider();
            String label = u.getModelLabel();
            if (label == null) unlabelled++;
            String key = provider + "|" + (label == null ? "" : label);
            Map<String, Object> g = priceGroups.computeIfAbsent(key, k -> {
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("provider", provider);
                m.put("modelLabel", label);
                m.put("modelCalls", 0L);
                m.put("promptTokens", 0L);
                m.put("completionTokens", 0L);
                return m;
            });
            g.merge("modelCalls", 1L, (a, c) -> (Long) a + (Long) c);
            g.merge("promptTokens", (long) u.getPromptTokens(), (a, c) -> (Long) a + (Long) c);
            g.merge("completionTokens", (long) u.getCompletionTokens(), (a, c) -> (Long) a + (Long) c);
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("capability", cap);
        m.put("service", service);
        m.put("calls", calls);
        m.put("modelCalls", modelCalls);
        m.put("outcomes", outcomes);
        m.put("noCallAbstentions", noCall);
        m.put("abstentionsByKind", abstentionKinds);
        m.put("injectionFlagged", injection);
        // C3/C4 hallucination proxy (ledger half): answers the answer screen WITHHELD, over the calls a model answered.
        long answeredByModel = outcomes.get("ANSWERED") + outcomes.get("QUARANTINED")
                + Math.max(0, outcomes.get("ABSTAINED") - noCall);
        m.put("modelAnswers", answeredByModel);
        m.put("withheldRate", AiHumanGates.rate(outcomes.get("QUARANTINED"), answeredByModel));
        Map<String, Object> lat = new LinkedHashMap<>();
        lat.put("basis", "MODEL_CALLS");
        lat.put("n", latency.size());
        lat.put("p50Ms", percentile(latency, 50));
        lat.put("p95Ms", percentile(latency, 95));
        m.put("latency", lat);
        Map<String, Object> tok = new LinkedHashMap<>();
        tok.put("prompt", prompt);
        tok.put("completion", completion);
        tok.put("total", prompt + completion);
        m.put("tokens", tok);
        m.put("priceGroups", new ArrayList<>(priceGroups.values()));
        m.put("unlabelledModelCalls", unlabelled);
        m.put("confidence", confidence(conf));
        Map<String, Object> trend = new LinkedHashMap<>();
        trend.put("calls", toList(tCalls));
        trend.put("modelCalls", toList(tModel));
        trend.put("failed", toList(tFailed));
        trend.put("withheld", toList(tWithheld));
        trend.put("abstained", toList(tAbstained));
        trend.put("tokens", toList(tTokens));
        List<Long> p50 = new ArrayList<>();
        for (List<Long> l : tLatency) p50.add(percentile(l, 50));
        trend.put("p50Ms", p50);
        m.put("trend", trend);
        m.put("humanGate", gate);
        return m;
    }

    /** Nearest-rank percentile; null over no values. */
    static Long percentile(List<Long> values, int pct) {
        if (values == null || values.isEmpty()) {
            return null;
        }
        List<Long> s = new ArrayList<>(values);
        Collections.sort(s);
        int rank = (int) Math.ceil(pct / 100.0 * s.size());
        return s.get(Math.max(0, Math.min(s.size() - 1, rank - 1)));
    }

    static Map<String, Object> confidence(List<Double> conf) {
        Map<String, Object> c = new LinkedHashMap<>();
        c.put("n", conf.size());
        if (conf.isEmpty()) {
            c.put("note", "This capability reported no confidence for any call in the period");
            return c;
        }
        List<Double> s = new ArrayList<>(conf);
        Collections.sort(s);
        c.put("min", s.get(0));
        c.put("median", s.get((s.size() - 1) / 2));
        c.put("max", s.get(s.size() - 1));
        List<Map<String, Object>> buckets = new ArrayList<>();
        for (int i = 0; i + 1 < CONF_EDGES.length; i++) {
            double lo = CONF_EDGES[i], hi = CONF_EDGES[i + 1];
            long count = s.stream().filter(v -> v >= lo && v < hi).count();
            Map<String, Object> b = new LinkedHashMap<>();
            b.put("from", lo);
            b.put("to", Math.min(1.0, hi));
            b.put("count", count);
            buckets.add(b);
        }
        c.put("buckets", buckets);
        return c;
    }

    private Map<String, Map<String, Object>> gates(Period p) {
        Map<String, Map<String, Object>> out = new LinkedHashMap<>();
        AuditEventRepository a = audit.getIfAvailable();
        if (a == null) {
            return out;
        }
        try {
            List<AuditEvent> decisions = a.findByEventTypeInAndOccurredAtGreaterThanEqualAndOccurredAtLessThanOrderByOccurredAtAsc(
                    AiHumanGates.decisionEventTypes(), p.from(), p.to());
            if (decisions.isEmpty()) {
                return out;
            }
            for (AiHumanGates.Gate g : AiHumanGates.GATES) {
                List<AuditEvent> mine = decisions.stream()
                        .filter(e -> g.decisionEvents().contains(e.getEventType())).toList();
                if (mine.isEmpty()) continue;
                List<AuditEvent> edits = List.of();
                if (!g.editEvents().isEmpty()) {
                    Set<String> ids = new LinkedHashSet<>();
                    for (AuditEvent e : mine) {
                        String id = AiHumanGates.outputId(g, e);
                        if (id != null) ids.add(id);
                    }
                    if (!ids.isEmpty() && g.idKey() == null) {
                        edits = a.findByEventTypeInAndSubjectTypeAndSubjectIdIn(g.editEvents(), g.subjectType(), ids);
                    }
                }
                out.put(g.capability(), AiHumanGates.evaluate(g, mine, edits));
            }
        } catch (Exception e) {
            log.warn("AI telemetry: the human-gate read of {} failed: {}", service, e.getMessage());
            gateError.set("the audit trail of " + service + " could not be read (" + e.getClass().getSimpleName() + ")");
        }
        return out;
    }

    /** Why the human-gate read failed on this request (stated on the answer, never a silent empty), else null. */
    private final ThreadLocal<String> gateError = new ThreadLocal<>();

    private static List<Long> toList(long[] a) {
        List<Long> l = new ArrayList<>(a.length);
        for (long v : a) l.add(v);
        return l;
    }
}
