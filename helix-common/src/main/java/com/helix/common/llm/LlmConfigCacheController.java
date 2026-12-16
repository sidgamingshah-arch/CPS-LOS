package com.helix.common.llm;

import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.Map;

/**
 * Drops this service's cached effective LLM config so an admin change to the {@code LLM_CONFIG}
 * master takes effect at once rather than after the TTL. Auto-present in every service (helix-common
 * scan); the frontend fans this out across services after saving the LLM configuration — mirroring
 * the AI-governance cache-invalidate fan-out.
 */
@RestController
@RequestMapping("/api/governance/llm")
public class LlmConfigCacheController {

    private final LlmConfigClient configClient;
    private final LlmEgressPolicy egress;

    public LlmConfigCacheController(LlmConfigClient configClient, LlmEgressPolicy egress) {
        this.configClient = configClient;
        this.egress = egress;
    }

    /** Drops the cached LLM_CONFIG overlay AND the cached LLM_EGRESS_ALLOWLIST approvals (Theme C2). */
    @PostMapping("/cache/invalidate")
    public Map<String, Object> invalidate() {
        configClient.invalidate();
        egress.invalidate();
        return Map.of("invalidated", true);
    }
}
