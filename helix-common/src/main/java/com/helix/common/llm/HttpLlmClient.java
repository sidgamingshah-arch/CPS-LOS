package com.helix.common.llm;

import com.helix.common.http.HelixRestClients;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.MediaType;
import org.springframework.http.client.JdkClientHttpRequestFactory;
import org.springframework.web.client.RestClient;

import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManager;
import javax.net.ssl.TrustManagerFactory;
import javax.net.ssl.X509TrustManager;
import java.io.ByteArrayInputStream;
import java.io.InputStream;
import java.net.http.HttpClient;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyStore;
import java.security.SecureRandom;
import java.security.cert.Certificate;
import java.security.cert.CertificateException;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Real chat-completion client (active when {@code helix.llm.provider} is {@code openai},
 * {@code anthropic} or {@code azure-openai}). Uses Spring {@link RestClient} + Jackson —
 * no extra dependencies. Timeout-bounded (connect + read) and <b>fail-soft</b>: any error,
 * non-2xx status, timeout, empty or unparseable body returns a non-usable {@link LlmResult}
 * so the caller falls back to its deterministic path. An LLM outage never breaks a request.
 *
 * <p>Wire formats:
 * <ul>
 *   <li><b>openai</b> — {@code POST {base-url}/chat/completions}, {@code messages[]} body,
 *       {@code Authorization: Bearer} header.</li>
 *   <li><b>azure-openai</b> — {@code POST {base-url}/openai/deployments/{model}/chat/completions?api-version=…},
 *       {@code api-key} header, deployment taken from the resolved model.</li>
 *   <li><b>anthropic</b> — {@code POST {base-url}/v1/messages}, {@code system} + {@code messages[]} body,
 *       {@code x-api-key} + {@code anthropic-version} headers.</li>
 * </ul>
 * The API key is read from configuration and attached as a header; it is never logged.</p>
 */
public class HttpLlmClient implements LlmClient {

    private static final Logger log = LoggerFactory.getLogger(HttpLlmClient.class);

    private final LlmProperties props;
    private final RestClient http;
    private final String provider;
    /** The governed egress allow-list (Theme C2), checked again here before every call; never null. */
    private final LlmEgressPolicy egress;

    /** A client outside the governed boundary: loopback-only egress (see {@link LlmEgressPolicy#bootOnly()}). */
    public HttpLlmClient(LlmProperties props) {
        this(props, null);
    }

    public HttpLlmClient(LlmProperties props, LlmEgressPolicy egress) {
        this.props = props;
        this.egress = egress == null ? LlmEgressPolicy.bootOnly() : egress;
        this.provider = props.normalisedProvider();

        Duration timeout = Duration.ofMillis(props.getTimeoutMs() <= 0 ? 20_000L : props.getTimeoutMs());

        // DEV-ONLY insecure toggle relaxes the JDK HttpClient's hostname check, which is a JVM-global
        // property. Set it SYMMETRICALLY from the current flag so turning insecure OFF (which rebuilds
        // this client via the config signature) intends to restore verification, rather than leaving it
        // disabled from an earlier insecure run. (The JDK caches this property after first TLS use, so a
        // full flip may need a restart.) Certificate trust itself stays per-client via the SSLContext.
        System.setProperty("jdk.internal.httpclient.disableHostnameVerification",
                props.isInsecureSkipVerify() ? "true" : "false");

        // HelixRestClients builds the underlying java.net.http.HttpClient (its connect timeout) with — when the
        // bank configured runtime CA trust — a custom SSLContext, so a corporate/root CA that is NOT in the
        // JVM truststore can be trusted WITHOUT truststore surgery or a restart. The read timeout is applied by
        // Spring's JdkClientHttpRequestFactory as a total deadline for the call, response body included (the JDK's
        // own request timeout would cover the headers only) — see HelixRestClients' class note.
        String trustMode = "default-jvm";
        // Honour the JVM's default proxy selector (https.proxyHost / http.nonProxyHosts, …) so a
        // corporate proxy is used exactly as it was under the previous HttpURLConnection factory —
        // the JDK HttpClient does NOT pick up system proxies unless a selector is set explicitly.
        SSLContext sslContext = null;
        try {
            sslContext = buildSslContext(props);   // null → keep the JVM default trust (unchanged)
            if (sslContext != null) {
                trustMode = props.isInsecureSkipVerify() ? "INSECURE-skip-verify" : "custom-ca(+system)";
            }
        } catch (Exception e) {
            // Never throw from TLS setup: fall back to default JVM trust so the client still constructs.
            log.warn("LLM TLS trust setup failed ({}) — falling back to default JVM trust", e.toString());
        }
        final SSLContext ssl = sslContext;
        RestClient.Builder builder = HelixRestClients.named("llm.provider")
                .jdk(hcb -> {
                    // Never follow a redirect: an approved host must not be able to bounce a call (and the
                    // prompt it carries) to a host the egress allow-list never approved (Theme C2).
                    hcb.followRedirects(HttpClient.Redirect.NEVER)
                            .proxy(java.net.ProxySelector.getDefault());
                    if (ssl != null) {
                        hcb.sslContext(ssl);
                    }
                })
                // The effective timeoutMs (the LLM_CONFIG master's, else helix.llm.timeout-ms) bounds both the
                // connect and the read; the table cannot tell which of the two supplied it, so it names both.
                .legacyConnect("helix.llm.timeout-ms", timeout)
                .legacyRead("helix.llm.timeout-ms", timeout)
                .legacyLabel("LLM_CONFIG timeoutMs / helix.llm.timeout-ms")
                .why("a model call: the provider generates the whole answer before it responds")
                .builder();
        if (props.getBaseUrl() != null && !props.getBaseUrl().isBlank()) {
            builder.baseUrl(props.getBaseUrl().trim());
        }
        this.http = builder.build();

        // Deliberately never logs the api-key or key material — only whether one is present + the trust mode.
        log.info("HttpLlmClient active: provider={} baseUrlConfigured={} apiKeyPresent={} defaultModelConfigured={} timeoutMs={} tlsTrust={}",
                provider, props.getBaseUrl() != null && !props.getBaseUrl().isBlank(),
                props.hasApiKey(), props.getModel() != null && !props.getModel().isBlank(), props.getTimeoutMs(), trustMode);
    }

    // ---------------------------------------------------------------- TLS trust

    /**
     * Builds the {@link SSLContext} for the LLM endpoint from the runtime trust settings, or returns
     * {@code null} to signal "use the JVM default trust" (the unchanged, byte-identical behaviour).
     *
     * <p>Priority:
     * <ol>
     *   <li>{@code insecureSkipVerify} → a trust-all TrustManager + disabled hostname verification.
     *       <b>DEV-ONLY</b>; logged at WARN.</li>
     *   <li>{@code caBundle} / {@code trustStore} → the system default CAs PLUS the supplied CA(s)
     *       (additive, never a replacement).</li>
     *   <li>otherwise → {@code null} (default JVM trust, unchanged).</li>
     * </ol>
     * Any error propagates to the caller, which logs a WARN and falls back to default trust.
     */
    private static SSLContext buildSslContext(LlmProperties props) throws Exception {
        if (props.isInsecureSkipVerify()) {
            log.warn("helix.llm.insecure-skip-verify=TRUE — LLM endpoint TLS certificate + hostname "
                    + "verification are DISABLED (trust-all). DEV-ONLY; never use in production.");
            // Hostname verification is relaxed via the JVM-global property set symmetrically in the
            // constructor (the JDK HttpClient checks it independently of the TrustManager below).
            SSLContext ctx = SSLContext.getInstance("TLS");
            ctx.init(null, new TrustManager[]{TRUST_ALL}, new SecureRandom());
            return ctx;
        }
        if (!props.hasCustomTrust()) {
            return null;   // default JVM trust — unchanged behaviour
        }
        KeyStore extra = KeyStore.getInstance(KeyStore.getDefaultType());
        extra.load(null, null);
        int added = 0;
        added += loadCaBundle(extra, props.getCaBundle());
        added += loadTrustStore(extra, props.getTrustStore(), props.getTrustStorePassword());
        if (added == 0) {
            log.warn("helix.llm CA-trust configured but no certificate could be loaded — using default JVM trust");
            return null;
        }
        X509TrustManager custom = x509From(extra);
        X509TrustManager system = x509From(null);   // system default CAs
        SSLContext ctx = SSLContext.getInstance("TLS");
        ctx.init(null, new TrustManager[]{new CompositeTrustManager(system, custom)}, new SecureRandom());
        log.info("LLM endpoint TLS trust extended with {} custom CA certificate(s) on top of the system default CAs", added);
        return ctx;
    }

    /** Adds every X.509 cert from a PEM file path OR inline PEM text to {@code ks}. Returns the count added. */
    private static int loadCaBundle(KeyStore ks, String caBundle) throws Exception {
        if (caBundle == null || caBundle.isBlank()) {
            return 0;
        }
        byte[] pem;
        String trimmed = caBundle.strip();
        if (trimmed.contains("-----BEGIN CERTIFICATE-----")) {
            pem = trimmed.getBytes(StandardCharsets.UTF_8);   // inline PEM text
        } else {
            pem = Files.readAllBytes(Path.of(trimmed));       // path to a PEM file
        }
        CertificateFactory cf = CertificateFactory.getInstance("X.509");
        int added = 0;
        try (InputStream in = new ByteArrayInputStream(pem)) {
            Collection<? extends Certificate> certs = cf.generateCertificates(in);
            for (Certificate c : certs) {
                ks.setCertificateEntry("helix-llm-ca-" + added, c);
                added++;
            }
        }
        return added;
    }

    /** Adds every trusted cert from a JKS/PKCS12 truststore file to {@code ks}. Returns the count added. */
    private static int loadTrustStore(KeyStore ks, String path, String password) throws Exception {
        if (path == null || path.isBlank()) {
            return 0;
        }
        char[] pw = (password == null || password.isEmpty()) ? null : password.toCharArray();
        KeyStore src = null;
        // Try PKCS12 first for .p12/.pfx, otherwise the platform default (JKS); fall back across both.
        String lower = path.toLowerCase(Locale.ROOT);
        String[] types = (lower.endsWith(".p12") || lower.endsWith(".pfx"))
                ? new String[]{"PKCS12", KeyStore.getDefaultType()}
                : new String[]{KeyStore.getDefaultType(), "PKCS12"};
        Exception last = null;
        for (String type : types) {
            try (InputStream in = Files.newInputStream(Path.of(path))) {
                KeyStore candidate = KeyStore.getInstance(type);
                candidate.load(in, pw);
                src = candidate;
                break;
            } catch (Exception e) {
                last = e;
            }
        }
        if (src == null) {
            throw last != null ? last : new CertificateException("could not load truststore " + path);
        }
        int added = 0;
        for (String alias : java.util.Collections.list(src.aliases())) {
            Certificate c = src.getCertificate(alias);
            if (c != null) {
                ks.setCertificateEntry("helix-llm-ts-" + alias, c);
                added++;
            }
        }
        return added;
    }

    /** The single X509TrustManager from a TrustManagerFactory over {@code ks} (null = system default CAs). */
    private static X509TrustManager x509From(KeyStore ks) throws Exception {
        TrustManagerFactory tmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
        tmf.init(ks);
        for (TrustManager tm : tmf.getTrustManagers()) {
            if (tm instanceof X509TrustManager x) {
                return x;
            }
        }
        throw new CertificateException("no X509TrustManager available");
    }

    /** Trust-all manager for the DEV-ONLY {@code insecureSkipVerify} path. */
    private static final X509TrustManager TRUST_ALL = new X509TrustManager() {
        @Override public void checkClientTrusted(X509Certificate[] chain, String authType) { }
        @Override public void checkServerTrusted(X509Certificate[] chain, String authType) { }
        @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
    };

    /**
     * Accepts a server chain when EITHER the system default CAs OR the supplied custom CA(s) trust it —
     * so a corporate/root CA is added ON TOP of the JVM default trust, never replacing it.
     */
    private static final class CompositeTrustManager implements X509TrustManager {
        private final X509TrustManager system;
        private final X509TrustManager custom;

        CompositeTrustManager(X509TrustManager system, X509TrustManager custom) {
            this.system = system;
            this.custom = custom;
        }

        @Override
        public void checkServerTrusted(X509Certificate[] chain, String authType) throws CertificateException {
            try {
                system.checkServerTrusted(chain, authType);
            } catch (CertificateException systemFail) {
                custom.checkServerTrusted(chain, authType);   // throws if the custom CA also rejects it
            }
        }

        @Override
        public void checkClientTrusted(X509Certificate[] chain, String authType) throws CertificateException {
            system.checkClientTrusted(chain, authType);
        }

        @Override
        public X509Certificate[] getAcceptedIssuers() {
            List<X509Certificate> all = new ArrayList<>(Arrays.asList(system.getAcceptedIssuers()));
            all.addAll(Arrays.asList(custom.getAcceptedIssuers()));
            return all.toArray(new X509Certificate[0]);
        }
    }

    @Override
    public boolean enabled() {
        return true;
    }

    @Override
    public LlmResult complete(LlmRequest req) {
        if (req == null) {
            return LlmResult.failed("null request");
        }
        if (props.getBaseUrl() == null || props.getBaseUrl().isBlank()) {
            log.warn("LLM provider={} but no helix.llm.base-url configured — deterministic fallback", provider);
            return LlmResult.failed("no base-url configured");
        }
        // Second guard (GovernedLlmClient checks first): no byte leaves for a host the allow-list never approved.
        LlmEgressPolicy.Decision egressDecision = egress.check(LlmEgressPolicy.Channel.LLM, props.getBaseUrl());
        if (!egressDecision.allowed()) {
            log.warn("LLM call refused (provider={}, capability={}): {}", provider, req.capability(), egressDecision.reason());
            return LlmResult.failed("EGRESS_REFUSED: " + egressDecision.reason());
        }
        String model = props.modelFor(req.capability(), req.modelOverride());
        int maxTokens = req.maxTokens() != null ? req.maxTokens() : props.getMaxTokens();
        double temperature = req.temperature() != null ? req.temperature() : props.getTemperature();
        try {
            return switch (provider) {
                case "anthropic" -> anthropic(req, model, maxTokens, temperature);
                case "azure-openai", "azure" -> azureOpenAi(req, model, maxTokens, temperature);
                case "openai" -> openAi(req, model, maxTokens, temperature);
                default -> {
                    log.warn("Unknown helix.llm.provider='{}' — deterministic fallback", provider);
                    yield LlmResult.failed("unknown provider " + provider);
                }
            };
        } catch (Exception e) {
            // Fail-soft: transport error, timeout, non-2xx or parse failure. The caller falls
            // back to its deterministic output; the request is never broken by the model.
            log.warn("LLM call failed (provider={}, capability={}): {} — deterministic fallback",
                    provider, req.capability(), e.getMessage());
            return LlmResult.failed(e.getClass().getSimpleName() + ": " + e.getMessage());
        }
    }

    // ---------------------------------------------------------------- providers

    private LlmResult openAi(LlmRequest req, String model, int maxTokens, double temperature) {
        Map<String, Object> body = new LinkedHashMap<>();
        if (model != null && !model.isBlank()) {
            body.put("model", model);
        }
        body.put("messages", chatMessages(req));
        body.put("max_tokens", maxTokens);
        body.put("temperature", temperature);

        Map<?, ?> resp = http.post()
                .uri("/chat/completions")
                .headers(h -> {
                    h.setContentType(MediaType.APPLICATION_JSON);
                    if (props.hasApiKey()) {
                        h.setBearerAuth(props.getApiKey());
                    }
                })
                .body(body)
                .retrieve()
                .body(Map.class);
        return parseOpenAi(resp, model);
    }

    private LlmResult azureOpenAi(LlmRequest req, String model, int maxTokens, double temperature) {
        // Azure OpenAI: deployment is in the path (the resolved model), api-key header, api-version query.
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("messages", chatMessages(req));
        body.put("max_tokens", maxTokens);
        body.put("temperature", temperature);

        String path = "/openai/deployments/" + (model == null ? "" : model)
                + "/chat/completions?api-version=" + props.getAzureApiVersion();
        Map<?, ?> resp = http.post()
                .uri(path)
                .headers(h -> {
                    h.setContentType(MediaType.APPLICATION_JSON);
                    if (props.hasApiKey()) {
                        h.set("api-key", props.getApiKey());
                    }
                })
                .body(body)
                .retrieve()
                .body(Map.class);
        return parseOpenAi(resp, model);
    }

    private LlmResult anthropic(LlmRequest req, String model, int maxTokens, double temperature) {
        Map<String, Object> body = new LinkedHashMap<>();
        if (model != null && !model.isBlank()) {
            body.put("model", model);
        }
        if (req.systemPrompt() != null && !req.systemPrompt().isBlank()) {
            body.put("system", req.systemPrompt());
        }
        body.put("messages", List.of(Map.of("role", "user", "content", nz(req.userPrompt()))));
        body.put("max_tokens", maxTokens);
        body.put("temperature", temperature);

        Map<?, ?> resp = http.post()
                .uri("/v1/messages")
                .headers(h -> {
                    h.setContentType(MediaType.APPLICATION_JSON);
                    if (props.hasApiKey()) {
                        h.set("x-api-key", props.getApiKey());
                    }
                    h.set("anthropic-version", props.getAnthropicVersion());
                })
                .body(body)
                .retrieve()
                .body(Map.class);
        return parseAnthropic(resp, model);
    }

    // ---------------------------------------------------------------- parsing

    private List<Map<String, Object>> chatMessages(LlmRequest req) {
        List<Map<String, Object>> messages = new ArrayList<>();
        if (req.systemPrompt() != null && !req.systemPrompt().isBlank()) {
            messages.add(Map.of("role", "system", "content", req.systemPrompt()));
        }
        messages.add(Map.of("role", "user", "content", nz(req.userPrompt())));
        return messages;
    }

    private LlmResult parseOpenAi(Map<?, ?> resp, String fallbackModel) {
        if (resp == null) {
            return LlmResult.failed("empty response");
        }
        String text = null;
        Object choices = resp.get("choices");
        if (choices instanceof List<?> list && !list.isEmpty() && list.get(0) instanceof Map<?, ?> choice) {
            if (choice.get("message") instanceof Map<?, ?> message) {
                text = str(message.get("content"));
            }
            if (text == null) {
                text = str(choice.get("text"));
            }
        }
        if (text == null || text.isBlank()) {
            return LlmResult.failed("no content in response");
        }
        String usedModel = firstNonBlank(str(resp.get("model")), fallbackModel);
        return LlmResult.ok(text.strip(), usedModel,
                usage(resp, "prompt_tokens", "completion_tokens", "total_tokens"));
    }

    private LlmResult parseAnthropic(Map<?, ?> resp, String fallbackModel) {
        if (resp == null) {
            return LlmResult.failed("empty response");
        }
        StringBuilder sb = new StringBuilder();
        if (resp.get("content") instanceof List<?> blocks) {
            for (Object o : blocks) {
                if (o instanceof Map<?, ?> block && block.get("text") != null) {
                    sb.append(block.get("text"));
                }
            }
        }
        String text = sb.toString();
        if (text.isBlank()) {
            return LlmResult.failed("no content in response");
        }
        String usedModel = firstNonBlank(str(resp.get("model")), fallbackModel);
        LlmResult.TokenUsage usage = LlmResult.TokenUsage.NONE;
        if (resp.get("usage") instanceof Map<?, ?> u) {
            int in = intOf(u.get("input_tokens"));
            int out = intOf(u.get("output_tokens"));
            usage = new LlmResult.TokenUsage(in, out, in + out);
        }
        return LlmResult.ok(text.strip(), usedModel, usage);
    }

    private LlmResult.TokenUsage usage(Map<?, ?> resp, String promptKey, String completionKey, String totalKey) {
        if (resp.get("usage") instanceof Map<?, ?> u) {
            int prompt = intOf(u.get(promptKey));
            int completion = intOf(u.get(completionKey));
            int total = u.get(totalKey) != null ? intOf(u.get(totalKey)) : prompt + completion;
            return new LlmResult.TokenUsage(prompt, completion, total);
        }
        return LlmResult.TokenUsage.NONE;
    }

    private static String str(Object o) {
        return o == null ? null : o.toString();
    }

    private static String nz(String s) {
        return s == null ? "" : s;
    }

    private static String firstNonBlank(String a, String b) {
        return a != null && !a.isBlank() ? a : b;
    }

    private static int intOf(Object o) {
        return o instanceof Number n ? n.intValue() : 0;
    }
}
