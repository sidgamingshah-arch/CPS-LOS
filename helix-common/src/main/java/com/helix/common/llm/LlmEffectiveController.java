package com.helix.common.llm;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Read-only view of THIS service's effective LLM configuration: the boot {@code helix.llm.*} config as
 * overlaid by the {@code LLM_CONFIG} master, exactly what {@link GovernedLlmClient} resolves on its next
 * call. Auto-present in every service (helix-common scan).
 *
 * <p>It exists so the recorded-provider lane can PROBE before it runs (KNOWN-DEFECTS D5; scope §5.6 and
 * §11): a lane that only sets an env var and trusts it goes green while proving nothing if any service
 * is in fact on {@code none}. It also answers, for an operator, the question the LLM-configuration
 * screen cannot (finding F1): which provider is live in this service right now.</p>
 *
 * <p>No secrets: it reports whether a base-url and an API key are set, never their values, and the
 * provider's model name only as "configured or not".</p>
 */
@RestController
@RequestMapping("/api/governance/llm")
public class LlmEffectiveController {

    private final LlmConfigClient configClient;
    private final String service;
    private final LlmEgressPolicy egress;

    /** Outside Spring (the lane's self-check): loopback-only egress. */
    public LlmEffectiveController(LlmConfigClient configClient, String service) {
        this(configClient, service, LlmEgressPolicy.bootOnly());
    }

    @org.springframework.beans.factory.annotation.Autowired
    public LlmEffectiveController(LlmConfigClient configClient,
                                  @Value("${spring.application.name:unknown}") String service,
                                  LlmEgressPolicy egress) {
        this.configClient = configClient;
        this.service = service;
        this.egress = egress == null ? LlmEgressPolicy.bootOnly() : egress;
    }

    @GetMapping("/effective")
    public Map<String, Object> effective() {
        LlmProperties eff = configClient.effective();
        LlmProperties boot = configClient.boot();
        LlmProperties.Cassette c = eff.getCassette() == null ? new LlmProperties.Cassette() : eff.getCassette();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", service);
        out.put("provider", eff.normalisedProvider());
        out.put("bootProvider", boot.normalisedProvider());
        out.put("masterConsulted", configClient.consultsMaster());
        out.put("none", eff.isNone());
        out.put("recorded", eff.isRecorded());
        out.put("baseUrlConfigured", eff.getBaseUrl() != null && !eff.getBaseUrl().isBlank());
        out.put("apiKeySet", eff.hasApiKey());
        out.put("modelConfigured", eff.getModel() != null && !eff.getModel().isBlank());
        Map<String, Object> cas = new LinkedHashMap<>();
        cas.put("enabled", c.isEnabled());
        cas.put("mode", c.normalisedMode());
        cas.put("match", c.normalisedMatch());
        cas.put("dir", c.hasDir() ? c.getDir().trim() : null);
        cas.put("origin", c.effectiveOrigin());
        cas.put("modelLabel", c.effectiveModelLabel());
        cas.put("note", c.getNote());
        out.put("cassette", cas);
        // What the next call will do, in one word, from the same rules GovernedLlmClient applies.
        String fence = eff.isRecorded() ? GovernedLlmClient.replayFence(c) : null;
        String lane;
        if (eff.isNone()) {
            lane = "NONE";
        } else if (eff.isRecorded()) {
            lane = fence == null ? "REPLAY" : "REPLAY_FENCED";
        } else if (c.isEnabled() && c.isRecord() && c.hasDir()) {
            lane = "LIVE_RECORDING";
        } else {
            lane = "LIVE";
        }
        out.put("lane", lane);
        out.put("fence", fence);
        // Theme C2: would the next model call be allowed to leave? The host is named (it is governed
        // configuration, visible on the master anyway); the full base-url, its path and any credential are not.
        Map<String, Object> eg = new LinkedHashMap<>();
        if (!eff.isNone() && !eff.isRecorded()) {
            LlmEgressPolicy.Decision d = egress.check(LlmEgressPolicy.Channel.LLM, eff.getBaseUrl());
            eg.put("baseUrlHost", d.host());
            eg.put("baseUrlAllowed", d.allowed());
            eg.put("source", d.source());
            eg.put("reason", d.reason());
        } else {
            eg.put("baseUrlHost", null);
            eg.put("baseUrlAllowed", null);
            eg.put("source", "NONE");
            eg.put("reason", eff.isRecorded() ? "the recorded lane makes no network call" : "no provider configured");
        }
        eg.put("allowList", egress.snapshot());
        out.put("egress", eg);
        out.put("safety", Map.of("fence", PromptFence.CASE_DATA, "standingRules", true));
        return out;
    }
}
