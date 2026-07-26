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

    /** Aggregate: per-capability call/token totals + an overall roll-up for this service. */
    @GetMapping("/summary")
    public Map<String, Object> summary() {
        Map<String, long[]> byCap = new LinkedHashMap<>(); // capability -> [calls, prompt, completion, total, configuredCalls]
        long calls = 0, prompt = 0, completion = 0, total = 0, configured = 0;
        for (LlmUsage u : repo.findAll()) {
            String cap = u.getCapability() == null ? "(unknown)" : u.getCapability();
            long[] a = byCap.computeIfAbsent(cap, k -> new long[5]);
            a[0]++; a[1] += u.getPromptTokens(); a[2] += u.getCompletionTokens(); a[3] += u.getTotalTokens();
            if (u.isConfigured()) a[4]++;
            calls++; prompt += u.getPromptTokens(); completion += u.getCompletionTokens();
            total += u.getTotalTokens(); if (u.isConfigured()) configured++;
        }
        List<Map<String, Object>> caps = new ArrayList<>();
        byCap.entrySet().stream()
                .sorted((x, y) -> Long.compare(y.getValue()[3], x.getValue()[3]))
                .forEach(e -> {
                    long[] a = e.getValue();
                    Map<String, Object> m = new LinkedHashMap<>();
                    m.put("capability", e.getKey());
                    m.put("calls", a[0]);
                    m.put("promptTokens", a[1]);
                    m.put("completionTokens", a[2]);
                    m.put("totalTokens", a[3]);
                    m.put("configuredCalls", a[4]);
                    caps.add(m);
                });
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("calls", calls);
        out.put("promptTokens", prompt);
        out.put("completionTokens", completion);
        out.put("totalTokens", total);
        out.put("configuredCalls", configured);
        out.put("byCapability", caps);
        return out;
    }
}
