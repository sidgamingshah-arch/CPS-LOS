package com.helix.common.llm;

import org.springframework.boot.context.properties.ConfigurationProperties;

import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;

/**
 * Centralised, separately-maintained configuration for an <b>optional</b> external LLM
 * endpoint, all under {@code helix.llm.*}. This is the single place a bank points Helix
 * at its own model; every AI capability service resolves its {@link LlmClient} from it.
 *
 * <p><b>The single most important property is {@link #provider}.</b> Default {@code none}
 * reproduces the platform's original behaviour <em>exactly</em>: {@link GovernedLlmClient} returns
 * {@link LlmResult#notConfigured()} for every {@code complete(...)}, and each capability falls back
 * to its existing deterministic / grounded path. Only when {@code provider} is {@code openai},
 * {@code anthropic} or {@code azure-openai} does {@link HttpLlmClient} make a real, timeout-bounded,
 * fail-soft chat call.</p>
 *
 * <p><b>{@code recorded} is TEST-ONLY</b> (KNOWN-DEFECTS D5, {@code docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md}).
 * It replays model answers from cassette files ({@link CassetteLlmClient}) so a regression lane can run
 * the MODEL branch of every advisory path offline. It is fenced: it answers only when
 * {@code helix.llm.cassette.enabled=true}, which nothing ships set. It is boot-only: the
 * {@code LLM_CONFIG} master can neither select it nor move the provider away from it
 * ({@link LlmConfigClient}). The {@link Cassette} block is boot-only too.</p>
 *
 * <p>Scalar keys bind from environment variables via Spring relaxed binding
 * ({@code HELIX_LLM_PROVIDER}, {@code HELIX_LLM_BASE_URL}, {@code HELIX_LLM_API_KEY},
 * {@code HELIX_LLM_MODEL}, {@code HELIX_LLM_TIMEOUT_MS}, {@code HELIX_LLM_MAX_TOKENS},
 * {@code HELIX_LLM_TEMPERATURE}, and the runtime TLS-trust keys {@code HELIX_LLM_CA_BUNDLE},
 * {@code HELIX_LLM_TRUST_STORE}, {@code HELIX_LLM_TRUST_STORE_PASSWORD},
 * {@code HELIX_LLM_INSECURE_SKIP_VERIFY}). Per-capability overrides ({@link #capabilityModels})
 * are best set in {@code application.yml} / properties, e.g.
 * {@code helix.llm.capability-models.copilot}.</p>
 *
 * <p><b>Governance note.</b> A configured LLM only ever drafts <em>advisory,
 * human-gated</em> text/extractions at the platform boundary. It never writes an
 * authoritative figure, grade, price or decision — the deterministic figure path and the
 * human-confirm gates are unchanged whether the provider is {@code none} or a live model.</p>
 */
@ConfigurationProperties(prefix = "helix.llm")
public class LlmProperties {

    /** {@code none} (default, no external call) | {@code openai} | {@code anthropic} | {@code azure-openai}
     *  | {@code recorded} (TEST-ONLY cassette replay, fenced by {@link Cassette#isEnabled()}). */
    private String provider = "none";

    /** Base URL of the chat endpoint. OpenAI-compatible callers POST {@code {base-url}/chat/completions}. */
    private String baseUrl;

    /** API key. Sent as {@code Authorization: Bearer} (openai), {@code api-key} (azure) or {@code x-api-key} (anthropic). Never logged. */
    private String apiKey;

    /** Default model / deployment name used when a capability has no per-capability override. */
    private String model;

    /**
     * Theme C4: the operator's LABEL for {@link #model} — what the usage ledger records and the governed price master
     * ({@code LLM_PRICE}) is keyed by, with the provider. It stands in for the provider's model identifier, which is
     * never a price key. Blank (default): no label, so a call's cost reads "Not stated". A capability with its own
     * {@link #capabilityModels} override is unlabelled (its model is not the one this label names).
     * Bound from {@code config/llm.yml} ({@code ${HELIX_LLM_MODEL_LABEL:}}) and overlaid by the {@code LLM_CONFIG}
     * master's {@code modelLabel}.
     */
    private String modelLabel;

    /** Connect + read timeout in milliseconds. An outage or slow model NEVER blocks a request beyond this. */
    private long timeoutMs = 20_000L;

    /** Upper bound on generated tokens per call. */
    private int maxTokens = 1024;

    /** Sampling temperature. Kept low by default — these are grounded, factual drafts. */
    private double temperature = 0.2;

    /** {@code anthropic-version} header value for the Anthropic Messages API (an API version, not a model). */
    private String anthropicVersion = "2023-06-01";

    /** {@code api-version} query parameter for the Azure OpenAI REST API (an API version, not a model). */
    private String azureApiVersion = "2024-02-15-preview";

    /**
     * Runtime CA-trust for the LLM endpoint's TLS chain — so a corporate/root CA that is NOT in the
     * JVM truststore can be trusted WITHOUT truststore surgery or a restart. Either a path to a PEM
     * file OR the inline PEM text itself (one or more {@code -----BEGIN CERTIFICATE-----} blocks).
     * When set, {@link HttpLlmClient} trusts the system default CAs PLUS this CA (additive, never a
     * replacement). Blank (default) → default JVM trust, unchanged behaviour. Env: {@code HELIX_LLM_CA_BUNDLE}.
     */
    private String caBundle;

    /**
     * Alternative to {@link #caBundle}: path to a JKS or PKCS12 truststore whose trusted certs are
     * added ON TOP of the system default CAs. Env: {@code HELIX_LLM_TRUST_STORE}.
     */
    private String trustStore;

    /** Password for {@link #trustStore} (blank for a password-less store). Never logged. Env: {@code HELIX_LLM_TRUST_STORE_PASSWORD}. */
    private String trustStorePassword;

    /**
     * <b>DEV-ONLY escape hatch — defaults to {@code false}.</b> When {@code true}, TLS certificate and
     * hostname verification for the LLM endpoint are DISABLED (trust-all). This is insecure and must
     * never be used in production; prefer {@link #caBundle} / {@link #trustStore}. Its use is logged
     * (WARN) by {@link HttpLlmClient}. Env: {@code HELIX_LLM_INSECURE_SKIP_VERIFY}.
     */
    private boolean insecureSkipVerify = false;

    /**
     * Per-capability model overrides. Keys are capability names used by the callers, e.g.
     * {@code copilot}, {@code doc-extract}, {@code commentary}, {@code screening-rationale},
     * {@code translation}. A missing key falls back to {@link #model}.
     */
    private Map<String, String> capabilityModels = new LinkedHashMap<>();

    /** Cassette record / replay settings (TEST-ONLY, boot-only; env {@code HELIX_LLM_CASSETTE_*}). */
    private Cassette cassette = new Cassette();

    /** The provider value that selects cassette replay. */
    public static final String RECORDED = "recorded";

    /** True when no external provider is configured (the default) — callers stay fully deterministic. */
    public boolean isNone() {
        return provider == null || provider.isBlank() || "none".equalsIgnoreCase(provider.trim());
    }

    /** True when the provider is the TEST-ONLY cassette replay. Never true together with {@link #isNone()}. */
    public boolean isRecorded() {
        return RECORDED.equals(normalisedProvider());
    }

    /** Resolve the model for a capability: explicit override → per-capability map → default model. */
    public String modelFor(String capability, String override) {
        if (override != null && !override.isBlank()) {
            return override.trim();
        }
        if (capability != null && capabilityModels != null) {
            String m = capabilityModels.get(capability);
            if (m != null && !m.isBlank()) {
                return m.trim();
            }
        }
        return model;
    }

    /**
     * Theme C4: the price label of a live call for {@code capability} — {@link #modelLabel}, or null when none is set
     * or the capability runs on its own per-capability model override (that model is not the one the label names).
     */
    public String labelFor(String capability, String override) {
        if (modelLabel == null || modelLabel.isBlank()) {
            return null;
        }
        if (override != null && !override.isBlank()) {
            return null;
        }
        if (capability != null && capabilityModels != null) {
            String m = capabilityModels.get(capability);
            if (m != null && !m.isBlank()) {
                return null;
            }
        }
        return modelLabel.trim();
    }

    public String normalisedProvider() {
        return provider == null ? "none" : provider.trim().toLowerCase(Locale.ROOT);
    }

    public boolean hasApiKey() {
        return apiKey != null && !apiKey.isBlank();
    }

    /** True when a custom CA bundle or truststore is configured (additive to the system default CAs). */
    public boolean hasCustomTrust() {
        return (caBundle != null && !caBundle.isBlank()) || (trustStore != null && !trustStore.isBlank());
    }

    public String getProvider() { return provider; }
    public void setProvider(String provider) { this.provider = provider; }
    public String getBaseUrl() { return baseUrl; }
    public void setBaseUrl(String baseUrl) { this.baseUrl = baseUrl; }
    public String getApiKey() { return apiKey; }
    public void setApiKey(String apiKey) { this.apiKey = apiKey; }
    public String getModel() { return model; }
    public void setModel(String model) { this.model = model; }
    public String getModelLabel() { return modelLabel; }
    public void setModelLabel(String modelLabel) { this.modelLabel = modelLabel; }
    public long getTimeoutMs() { return timeoutMs; }
    public void setTimeoutMs(long timeoutMs) { this.timeoutMs = timeoutMs; }
    public int getMaxTokens() { return maxTokens; }
    public void setMaxTokens(int maxTokens) { this.maxTokens = maxTokens; }
    public double getTemperature() { return temperature; }
    public void setTemperature(double temperature) { this.temperature = temperature; }
    public String getAnthropicVersion() { return anthropicVersion; }
    public void setAnthropicVersion(String anthropicVersion) { this.anthropicVersion = anthropicVersion; }
    public String getAzureApiVersion() { return azureApiVersion; }
    public void setAzureApiVersion(String azureApiVersion) { this.azureApiVersion = azureApiVersion; }
    public String getCaBundle() { return caBundle; }
    public void setCaBundle(String caBundle) { this.caBundle = caBundle; }
    public String getTrustStore() { return trustStore; }
    public void setTrustStore(String trustStore) { this.trustStore = trustStore; }
    public String getTrustStorePassword() { return trustStorePassword; }
    public void setTrustStorePassword(String trustStorePassword) { this.trustStorePassword = trustStorePassword; }
    public boolean isInsecureSkipVerify() { return insecureSkipVerify; }
    public void setInsecureSkipVerify(boolean insecureSkipVerify) { this.insecureSkipVerify = insecureSkipVerify; }
    public Map<String, String> getCapabilityModels() { return capabilityModels; }
    public void setCapabilityModels(Map<String, String> capabilityModels) {
        this.capabilityModels = capabilityModels == null ? new LinkedHashMap<>() : capabilityModels;
    }
    public Cassette getCassette() { return cassette; }
    public void setCassette(Cassette cassette) { this.cassette = cassette == null ? new Cassette() : cassette; }

    /**
     * Cassette settings for the recorded-provider lane (KNOWN-DEFECTS D5). TEST-ONLY and boot-only: they
     * bind from {@code helix.llm.cassette.*} / {@code HELIX_LLM_CASSETTE_*}, and the {@code LLM_CONFIG}
     * master never overlays them. Nothing ships {@code enabled=true}, and {@code scripts/run-all.sh} does
     * not default it either: only a lane, or a suite's private boot, sets it.
     *
     * <ul>
     *   <li>{@code mode=replay} with {@code provider=recorded}: answer from {@code <dir>/<capability>.json}
     *       ({@link CassetteLlmClient}). A miss is a non-usable result, never a live call.</li>
     *   <li>{@code mode=record} with a REAL provider: every usable answer is also written to the cassette
     *       ({@link RecordingLlmClient}), and the result is returned unchanged.</li>
     * </ul>
     */
    public static class Cassette {
        /** The fence. {@code provider=recorded} without it answers nothing ({@code failed}). */
        private boolean enabled = false;
        /** Directory holding one {@code <capability>.json} file per capability. */
        private String dir;
        /** {@code replay} | {@code record}. */
        private String mode = "replay";
        /** {@code exact} (default) | {@code shape} (also match with the user prompt's numbers masked). */
        private String match = "exact";
        /** Free-text provenance written into a NEW cassette's header, e.g. {@code mock:e2e_llm}. */
        private String note;
        /**
         * What the recording came from, written into a NEW cassette's header: {@code REAL_PROVIDER},
         * {@code SYNTHETIC_REAL_SHAPED} or {@code MOCK}. Defaults to {@code UNDECLARED}: the recorder
         * cannot know whether the endpoint it called is a real model, so it never claims one by itself.
         */
        private String origin = "UNDECLARED";
        /**
         * The label a recording stores as its model, and a replay reports as {@code recorded:<label>}.
         * The provider's own model identifier is deliberately never written to a cassette. A recorder
         * given no label writes {@code unlabelled}.
         */
        private String modelLabel;

        public boolean isRecord() { return "record".equals(normalisedMode()); }
        public boolean isShapeMatch() { return "shape".equals(match == null ? "" : match.trim().toLowerCase(Locale.ROOT)); }
        public boolean hasDir() { return dir != null && !dir.isBlank(); }
        public String normalisedMode() { return mode == null || mode.isBlank() ? "replay" : mode.trim().toLowerCase(Locale.ROOT); }
        public String normalisedMatch() { return isShapeMatch() ? "shape" : "exact"; }
        public String effectiveModelLabel() {
            return modelLabel == null || modelLabel.isBlank() ? "unlabelled" : modelLabel.trim();
        }
        public String effectiveOrigin() {
            return origin == null || origin.isBlank() ? "UNDECLARED" : origin.trim().toUpperCase(Locale.ROOT);
        }

        public boolean isEnabled() { return enabled; }
        public void setEnabled(boolean enabled) { this.enabled = enabled; }
        public String getDir() { return dir; }
        public void setDir(String dir) { this.dir = dir; }
        public String getMode() { return mode; }
        public void setMode(String mode) { this.mode = mode; }
        public String getMatch() { return match; }
        public void setMatch(String match) { this.match = match; }
        public String getNote() { return note; }
        public void setNote(String note) { this.note = note; }
        public String getOrigin() { return origin; }
        public void setOrigin(String origin) { this.origin = origin; }
        public String getModelLabel() { return modelLabel; }
        public void setModelLabel(String modelLabel) { this.modelLabel = modelLabel; }
    }
}
