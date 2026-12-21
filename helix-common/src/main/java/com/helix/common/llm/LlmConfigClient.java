package com.helix.common.llm;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.util.EncryptedStringConverter;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Resolves the EFFECTIVE LLM configuration at runtime: the static {@code helix.llm.*} boot config
 * ({@link LlmProperties}) overlaid by the admin-editable {@code LLM_CONFIG} master (config-service),
 * so a change made in the LLM-configuration admin screen takes effect live (subject to a short TTL /
 * an explicit cache invalidate) without a redeploy. Fail-soft: if config-service is unreachable, or
 * this service has no {@code helix.config-service.base-url} (e.g. config-service itself), the boot
 * config is used unchanged — the byte-identical {@code provider=none} default is always preserved.
 *
 * <p><b>{@code recorded} is boot-only</b> (KNOWN-DEFECTS D5). The master can never select it (a master
 * {@code provider=recorded} is ignored), and when the BOOT config is {@code recorded} the master cannot
 * move the provider away from it — which pins a recorded lane even if a suite saves the LLM_CONFIG
 * screen mid-run (finding F1 of {@code docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md}). The cassette settings
 * are boot-only as well: the overlay always carries the boot {@link LlmProperties.Cassette}.</p>
 */
@Component
public class LlmConfigClient {

    private static final Logger log = LoggerFactory.getLogger(LlmConfigClient.class);
    private static final String RECORD_KEY = "DEFAULT";

    private final LlmProperties boot;
    private final RestClient client;   // null when no config-service base-url is configured
    private final long ttlMs;

    private volatile LlmProperties cached;
    private volatile long cachedAt;
    // Bumped by invalidate(); a fetch that started before the bump refuses to publish its (now
    // stale) result, so a slow in-flight fetch can't silently undo a concurrent invalidate.
    private final java.util.concurrent.atomic.AtomicLong generation = new java.util.concurrent.atomic.AtomicLong();

    public LlmConfigClient(LlmProperties boot,
                           @Value("${helix.config-service.base-url:}") String baseUrl,
                           @Value("${helix.llm.config-cache-ttl-ms:10000}") long ttlMs) {
        this.boot = boot;
        this.ttlMs = ttlMs;
        this.client = (baseUrl == null || baseUrl.isBlank())
                ? null : HelixRestClients.build("common.llm-config-client", baseUrl.trim());
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(String recordKey, String jurisdiction, Map<String, Object> payload, String status) {
    }

    /** The effective LLM config (a fresh {@link LlmProperties}) — never mutates the shared boot bean. */
    public LlmProperties effective() {
        if (client == null) {
            return boot;   // no config-service to consult (e.g. config-service itself): boot config wins
        }
        long now = System.nanoTime() / 1_000_000L;
        LlmProperties c = cached;
        if (c != null && (now - cachedAt) < ttlMs) {
            return c;
        }
        long gen = generation.get();
        LlmProperties resolved = fetchAndOverlay();
        // Publish only if no invalidate() landed while we were fetching (a whole HTTP round-trip);
        // otherwise this result is already stale — discard it and let the next call refetch.
        if (generation.get() == gen) {
            cached = resolved;
            cachedAt = now;
        }
        return resolved;
    }

    /** The boot {@code helix.llm.*} config, before any master overlay. */
    public LlmProperties boot() {
        return boot;
    }

    /** True when this service consults the LLM_CONFIG master at all (it has a config-service base-url). */
    public boolean consultsMaster() {
        return client != null;
    }

    public void invalidate() {
        generation.incrementAndGet();
        cached = null;
        cachedAt = 0L;
    }

    private LlmProperties fetchAndOverlay() {
        try {
            MasterRecordDto[] arr = client.get().uri("/api/masters/LLM_CONFIG")
                    .retrieve().body(MasterRecordDto[].class);
            if (arr != null) {
                MasterRecordDto rec = null;
                for (MasterRecordDto r : arr) {
                    if (RECORD_KEY.equalsIgnoreCase(r.recordKey())) { rec = r; break; }
                    if (rec == null) rec = r;
                }
                if (rec != null && rec.payload() != null && !rec.payload().isEmpty()) {
                    return overlay(boot, rec.payload());
                }
            }
        } catch (Exception e) {
            log.debug("LLM_CONFIG master unavailable ({}); using boot helix.llm.* config", e.getMessage());
        }
        return boot;
    }

    @SuppressWarnings("unchecked")
    private static LlmProperties overlay(LlmProperties boot, Map<String, Object> p) {
        LlmProperties e = new LlmProperties();
        String masterProvider = str(p.get("provider"), boot.getProvider());
        if (boot.isRecorded()) {
            e.setProvider(boot.getProvider());           // the lane is pinned: the master cannot move it
        } else if (LlmProperties.RECORDED.equalsIgnoreCase(masterProvider == null ? "" : masterProvider.trim())) {
            log.warn("LLM_CONFIG master names provider 'recorded', which is boot-only; keeping the boot provider");
            e.setProvider(boot.getProvider());
        } else {
            e.setProvider(masterProvider);
        }
        e.setCassette(boot.getCassette());              // boot-only
        e.setBaseUrl(str(p.get("baseUrl"), boot.getBaseUrl()));
        // The master stores the api-key ENCRYPTED at rest (see LlmConfigController); decrypt it on
        // consumption. Legacy-tolerant: decrypt() returns a plaintext value verbatim, so a boot key
        // or a hand-set plaintext master value still works. Falls back to the boot key when unset.
        Object masterKey = p.get("apiKey");
        if (masterKey != null && !String.valueOf(masterKey).isBlank()) {
            e.setApiKey(EncryptedStringConverter.decrypt(String.valueOf(masterKey)));
        } else {
            e.setApiKey(boot.getApiKey());
        }
        e.setModel(str(p.get("model"), boot.getModel()));
        // Theme C4: the label travels with the model — a master that changes the model states its label too (a
        // master without one keeps the boot label, as every other key does).
        e.setModelLabel(str(p.get("modelLabel"), boot.getModelLabel()));
        e.setTimeoutMs(lng(p.get("timeoutMs"), boot.getTimeoutMs()));
        e.setMaxTokens((int) lng(p.get("maxTokens"), boot.getMaxTokens()));
        e.setTemperature(dbl(p.get("temperature"), boot.getTemperature()));
        e.setAnthropicVersion(str(p.get("anthropicVersion"), boot.getAnthropicVersion()));
        e.setAzureApiVersion(str(p.get("azureApiVersion"), boot.getAzureApiVersion()));
        // Runtime TLS-trust keys — a corporate/root CA can be pointed at from the LLM_CONFIG master
        // (no truststore surgery, no restart). caBundle = PEM path or inline PEM; trustStore = a JKS/
        // PKCS12 path; insecureSkipVerify is the DEV-ONLY trust-all toggle (defaults false / boot value).
        e.setCaBundle(str(p.get("caBundle"), boot.getCaBundle()));
        e.setTrustStore(str(p.get("trustStore"), boot.getTrustStore()));
        // trustStorePassword may be stored ENCRYPTED at rest (like apiKey); decrypt() is legacy-tolerant
        // (returns a plaintext value verbatim), so a boot value or a hand-set plaintext master value works.
        Object masterTsp = p.get("trustStorePassword");
        if (masterTsp != null && !String.valueOf(masterTsp).isBlank()) {
            e.setTrustStorePassword(EncryptedStringConverter.decrypt(String.valueOf(masterTsp)));
        } else {
            e.setTrustStorePassword(boot.getTrustStorePassword());
        }
        e.setInsecureSkipVerify(bool(p.get("insecureSkipVerify"), boot.isInsecureSkipVerify()));
        Object cm = p.get("capabilityModels");
        if (cm instanceof Map<?, ?> m) {
            Map<String, String> models = new LinkedHashMap<>();
            for (Map.Entry<?, ?> en : m.entrySet()) {
                if (en.getKey() != null && en.getValue() != null) {
                    models.put(String.valueOf(en.getKey()), String.valueOf(en.getValue()));
                }
            }
            e.setCapabilityModels(models);
        } else {
            e.setCapabilityModels(boot.getCapabilityModels());
        }
        return e;
    }

    private static String str(Object o, String def) {
        if (o == null) return def;
        String s = String.valueOf(o);
        return s.isBlank() ? def : s;
    }

    private static long lng(Object o, long def) {
        return o instanceof Number n ? n.longValue() : def;
    }

    private static double dbl(Object o, double def) {
        return o instanceof Number n ? n.doubleValue() : def;
    }

    private static boolean bool(Object o, boolean def) {
        if (o instanceof Boolean b) return b;
        if (o instanceof String s && !s.isBlank()) return Boolean.parseBoolean(s.trim());
        return def;
    }
}
