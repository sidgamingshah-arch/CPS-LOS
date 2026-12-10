package com.helix.config.api;

import com.helix.common.audit.AuditService;
import com.helix.common.llm.LlmProperties;
import com.helix.common.util.EncryptedStringConverter;
import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;
import com.helix.config.service.MasterDataService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Admin surface for the LLM configuration (the {@code LLM_CONFIG} master). The governed
 * {@code LlmConfigClient} in every service overlays this master onto the boot {@code helix.llm.*}
 * config, so a change here takes effect at runtime (after the short TTL / a cache invalidate).
 *
 * <p>The API key is NEVER returned — the GET reports only whether one is set; the PUT merges (a blank
 * {@code apiKey} keeps the stored one). Writes are audited. Provider {@code none} (the seeded default)
 * keeps every capability on its deterministic path, byte-identical to a platform with no LLM wired.</p>
 */
@RestController
@RequestMapping("/api/governance/llm")
public class LlmConfigController {

    private static final String TYPE = "LLM_CONFIG";
    private static final String KEY = "DEFAULT";
    // Non-secret, editable fields (apiKey handled separately, write-only).
    private static final List<String> FIELDS = List.of(
            "provider", "baseUrl", "model", "modelLabel", "timeoutMs", "maxTokens", "temperature",
            "anthropicVersion", "azureApiVersion", "capabilityModels",
            // Endpoint TLS trust (R6): let admins point the LLM client at a corporate CA at runtime
            // instead of hand-editing the JVM truststore + restarting. trustStorePassword is handled
            // separately (write-only, encrypted at rest like apiKey).
            "caBundle", "trustStore", "insecureSkipVerify");

    private final MasterDataService masters;
    private final AuditService audit;

    public LlmConfigController(MasterDataService masters, AuditService audit) {
        this.masters = masters;
        this.audit = audit;
    }

    private Map<String, Object> currentPayload() {
        for (MasterRecord r : masters.listActive(TYPE)) {
            if (KEY.equalsIgnoreCase(r.getRecordKey()) && r.getPayload() != null) {
                return r.getPayload();
            }
        }
        return Map.of();
    }

    /** Masked config for the admin screen — every field EXCEPT the key, plus apiKeySet. */
    @GetMapping("/config")
    public Map<String, Object> get() {
        Map<String, Object> p = currentPayload();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("provider", p.getOrDefault("provider", "none"));
        out.put("baseUrl", p.getOrDefault("baseUrl", ""));
        out.put("model", p.getOrDefault("model", ""));
        // Theme C4: the price label of the model (LLM_PRICE is keyed by provider + this label).
        out.put("modelLabel", p.getOrDefault("modelLabel", ""));
        out.put("timeoutMs", p.getOrDefault("timeoutMs", 20000));
        out.put("maxTokens", p.getOrDefault("maxTokens", 1024));
        out.put("temperature", p.getOrDefault("temperature", 0.2));
        out.put("anthropicVersion", p.getOrDefault("anthropicVersion", "2023-06-01"));
        out.put("azureApiVersion", p.getOrDefault("azureApiVersion", "2024-02-15-preview"));
        out.put("capabilityModels", p.getOrDefault("capabilityModels", Map.of()));
        // Endpoint TLS trust (R6) — non-secret fields returned as-is; the password is write-only.
        out.put("caBundle", p.getOrDefault("caBundle", ""));
        out.put("trustStore", p.getOrDefault("trustStore", ""));
        out.put("insecureSkipVerify", p.getOrDefault("insecureSkipVerify", false));
        Object tsp = p.get("trustStorePassword");
        out.put("trustStorePasswordSet", tsp != null && !String.valueOf(tsp).isBlank());
        Object key = p.get("apiKey");
        out.put("apiKeySet", key != null && !String.valueOf(key).isBlank());
        return out;
    }

    /** Save the config (audited, active immediately). Blank/absent {@code apiKey} keeps the stored key. */
    @PutMapping("/config")
    public Map<String, Object> put(@RequestBody Map<String, Object> body,
                                   @RequestHeader(value = "X-Actor", defaultValue = "config.admin") String actor) {
        // `recorded` is the TEST-ONLY cassette replay (KNOWN-DEFECTS D5). It is boot-only: selected by
        // HELIX_LLM_PROVIDER with the HELIX_LLM_CASSETTE_ENABLED fence, never through this master — and
        // LlmConfigClient ignores a master that names it, so this refusal is the visible half of that rule.
        Object requested = body.get("provider");
        if (requested != null && LlmProperties.RECORDED.equalsIgnoreCase(String.valueOf(requested).trim())) {
            throw ApiException.badRequest("Provider 'recorded' is a test-only cassette replay and can only be set "
                    + "at boot (HELIX_LLM_PROVIDER=recorded with HELIX_LLM_CASSETTE_ENABLED=true). "
                    + "It cannot be selected in the LLM configuration.");
        }
        Map<String, Object> existing = currentPayload();
        Map<String, Object> next = new LinkedHashMap<>(existing);
        for (String f : FIELDS) {
            if (body.containsKey(f) && body.get(f) != null) {
                next.put(f, body.get(f));
            }
        }
        // api-key: replace only when a non-blank new value is supplied; otherwise keep the stored one.
        // Stored ENCRYPTED at rest (AES-GCM, shared HELIX_FIELD_KEY) so the pre-existing generic
        // Master-Data API (GET /api/masters/LLM_CONFIG + /history) can only ever serve ciphertext —
        // the plaintext key never leaves this method. LlmConfigClient decrypts it on consumption.
        Object newKey = body.get("apiKey");
        boolean apiKeyChanged = newKey != null && !String.valueOf(newKey).isBlank();
        if (apiKeyChanged) {
            next.put("apiKey", EncryptedStringConverter.encrypt(String.valueOf(newKey)));
        }
        // trust-store password: same write-only, encrypted-at-rest treatment as apiKey (a blank keeps
        // the stored one). LlmConfigClient.overlay decrypts it tolerantly on consumption.
        Object newTsp = body.get("trustStorePassword");
        boolean tspChanged = newTsp != null && !String.valueOf(newTsp).isBlank();
        if (tspChanged) {
            next.put("trustStorePassword", EncryptedStringConverter.encrypt(String.valueOf(newTsp)));
        }
        // Intentional maker-checker exemption: LLM_CONFIG is an infrastructure toggle with no
        // credit consequence (it never touches an authoritative figure — provider none keeps every
        // capability deterministic), so it is written active in one step rather than through the
        // dual-control submit/approve flow that governs credit-consequential masters. The change is
        // still fully accountable via the audit.human stamp below (real actor, before/after provider).
        masters.seedActive(TYPE, KEY, null, next);
        String provider = String.valueOf(next.getOrDefault("provider", "none"));
        audit.human(actor, "LLM_CONFIG_UPDATED", "LlmConfig", KEY,
                "Updated LLM configuration (provider %s)".formatted(provider),
                Map.of("provider", provider, "model", String.valueOf(next.getOrDefault("model", "")),
                        "apiKeyChanged", apiKeyChanged,
                        // The dev-only insecure toggle is explicitly recorded whenever config is written.
                        "insecureSkipVerify", next.getOrDefault("insecureSkipVerify", false),
                        "trustStorePasswordChanged", tspChanged));
        return get();
    }
}
