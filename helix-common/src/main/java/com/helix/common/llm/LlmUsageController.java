package com.helix.common.llm;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Read-only LLM token-usage ledger for this service — auto-present in every service via the
 * helix-common component scan (like {@code AuditController}). The frontend fans out across services
 * (or reads one) to show tokens per capability ("agent") and per task (subject reference).
 */
@RestController
@RequestMapping("/api/llm/usage")
public class LlmUsageController {

    private final LlmUsageRepository repo;

    public LlmUsageController(LlmUsageRepository repo) {
        this.repo = repo;
    }

    /** Recent rows, optionally filtered by capability or subject reference. */
    @GetMapping
    public List<LlmUsage> list(@RequestParam(required = false) String capability,
                               @RequestParam(required = false) String subjectRef) {
        if (subjectRef != null && !subjectRef.isBlank()) {
            return repo.findBySubjectRefOrderByOccurredAtDesc(subjectRef);
        }
        if (capability != null && !capability.isBlank()) {
            return repo.findByCapabilityOrderByOccurredAtDesc(capability);
        }
        return repo.findTop500ByOrderByOccurredAtDesc();
    }

    /**
     * Aggregate: per-capability call/token totals + an overall roll-up for this service. The
     * aggregation runs in the DB (GROUP BY capability), so the cost scales with the number of
     * distinct capabilities, not the row count of this ever-growing append-only ledger.
     */
    @GetMapping("/summary")
    public Map<String, Object> summary() {
        List<Map<String, Object>> caps = new ArrayList<>();
        long calls = 0, prompt = 0, completion = 0, total = 0, configured = 0;
        long abstained = 0, quarantined = 0, egressRefused = 0, injection = 0;
        List<Object[]> rows = repo.aggregateByCapability();
        rows.sort((x, y) -> Long.compare(num(y[4]), num(x[4]))); // by totalTokens desc
        for (Object[] r : rows) {
            String cap = r[0] == null ? "(unknown)" : String.valueOf(r[0]);
            long c = num(r[1]), p = num(r[2]), cm = num(r[3]), t = num(r[4]), cfg = num(r[5]);
            long ab = num(at(r, 6)), q = num(at(r, 7)), eg = num(at(r, 8)), inj = num(at(r, 9));
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("capability", cap);
            m.put("calls", c);
            m.put("promptTokens", p);
            m.put("completionTokens", cm);
            m.put("totalTokens", t);
            m.put("configuredCalls", cfg);
            // Theme C safety outcomes, counted apart from answers (an abstention is a safe outcome).
            m.put("abstainedCalls", ab);
            m.put("quarantinedCalls", q);
            m.put("egressRefusedCalls", eg);
            m.put("injectionFlaggedCalls", inj);
            caps.add(m);
            calls += c; prompt += p; completion += cm; total += t; configured += cfg;
            abstained += ab; quarantined += q; egressRefused += eg; injection += inj;
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("calls", calls);
        out.put("promptTokens", prompt);
        out.put("completionTokens", completion);
        out.put("totalTokens", total);
        out.put("configuredCalls", configured);
        out.put("abstainedCalls", abstained);
        out.put("quarantinedCalls", quarantined);
        out.put("egressRefusedCalls", egressRefused);
        out.put("injectionFlaggedCalls", injection);
        out.put("byCapability", caps);
        return out;
    }

    private static Object at(Object[] r, int i) {
        return r.length > i ? r[i] : null;
    }

    private static long num(Object o) {
        return o instanceof Number n ? n.longValue() : 0L;
    }
}
