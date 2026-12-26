package com.helix.common.deployment;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * U2 lane b (M7): this service's effective deployment defaults, read-only. {@code GET /api/platform/deployment-defaults}
 * answers {@code {service, values: [{key, value, shipped, source}]}}, {@code source} {@code SHIPPED_DEFAULT} or
 * {@code SET}. It holds nothing personal and states no origin text (an origin can name a file path). Every service of
 * one deployment must answer the same values ({@code docs/DEPLOYMENT-DEFAULTS.md}); this read lets an operator check.
 */
@RestController
@RequestMapping("/api/platform/deployment-defaults")
public class DeploymentDefaultsController {

    private final String service;

    public DeploymentDefaultsController(@Value("${spring.application.name:service}") String service) {
        this.service = service;
    }

    @GetMapping
    public Map<String, Object> read() {
        List<Map<String, Object>> values = new ArrayList<>();
        for (DeploymentDefaults.Entry e : DeploymentDefaults.statement()) {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("key", e.key());
            m.put("value", e.value());
            m.put("shipped", e.shipped());
            m.put("source", e.source().name());
            values.add(m);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", service);
        out.put("values", values);
        return out;
    }
}
