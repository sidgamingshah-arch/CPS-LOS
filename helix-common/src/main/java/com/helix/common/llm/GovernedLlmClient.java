package com.helix.common.llm;

/**
 * The single governed {@link LlmClient} every capability resolves. It is the one chokepoint through
 * which every LLM call passes, and it does two governed things there:
 *
 * <ol>
 *   <li><b>Runtime config</b> — resolves the EFFECTIVE {@link LlmProperties} ({@link LlmConfigClient}:
 *       boot {@code helix.llm.*} overlaid by the admin-editable {@code LLM_CONFIG} master), dispatches
 *       to a real {@link HttpLlmClient} when a provider is configured, or returns
 *       {@link LlmResult#notConfigured()} when the effective provider is {@code none} — the
 *       byte-identical deterministic default.</li>
 *   <li><b>Token accounting</b> — records one {@link LlmUsage} row per call ({@link LlmUsageRecorder}):
 *       capability ("agent"), subject reference ("task"), model, prompt/completion/total tokens and
 *       latency — for EVERY task performed, fail-soft.</li>
 * </ol>
 *
 * <p>The underlying {@link HttpLlmClient} is (re)built only when the effective config changes, keyed
 * by a signature — so steady-state calls reuse one client. Never throws; an outage or a logging
 * failure both fall back to the caller's deterministic path.</p>
 */
public class GovernedLlmClient implements LlmClient {

    private final LlmConfigClient configClient;
    private final LlmUsageRecorder recorder;

    /** {signature, client} published together behind one volatile so a reader can't mix an old
     *  client with a new signature (a false cache hit right after a config change). */
    private record Delegate(String sig, HttpLlmClient client) {}
    private volatile Delegate delegate;

    public GovernedLlmClient(LlmConfigClient configClient, LlmUsageRecorder recorder) {
        this.configClient = configClient;
        this.recorder = recorder;
    }

    @Override
    public boolean enabled() {
        try {
            return !configClient.effective().isNone();
        } catch (Exception e) {
            return false;
        }
    }

    @Override
    public LlmResult complete(LlmRequest request) {
        long t0 = System.nanoTime();
        LlmProperties eff;
        try {
            eff = configClient.effective();
        } catch (Exception e) {
            eff = null;
        }
        LlmResult result;
        String provider = eff == null ? "none" : eff.normalisedProvider();
        if (eff == null || eff.isNone()) {
            result = LlmResult.notConfigured();
        } else {
            try {
                result = clientFor(eff).complete(request);
            } catch (Exception e) {
                result = LlmResult.failed(e.getClass().getSimpleName() + ": " + e.getMessage());
            }
        }
        long latencyMs = (System.nanoTime() - t0) / 1_000_000L;
        recorder.record(request, result, provider, latencyMs);
        return result;
    }

    /** Reuse one HttpLlmClient until the effective config signature changes. */
    private HttpLlmClient clientFor(LlmProperties eff) {
        String s = signature(eff);
        Delegate d = delegate;
        if (d != null && s.equals(d.sig())) {
            return d.client();
        }
        synchronized (this) {
            Delegate cur = delegate;
            if (cur == null || !s.equals(cur.sig())) {
                cur = new Delegate(s, new HttpLlmClient(eff));
                delegate = cur;
            }
            return cur.client();
        }
    }

    private static String signature(LlmProperties p) {
        return String.join("|",
                p.normalisedProvider(),
                nz(p.getBaseUrl()),
                Integer.toHexString(nz(p.getApiKey()).hashCode()),
                nz(p.getModel()),
                Long.toString(p.getTimeoutMs()),
                Integer.toString(p.getMaxTokens()),
                Double.toString(p.getTemperature()),
                nz(p.getAnthropicVersion()),
                nz(p.getAzureApiVersion()),
                String.valueOf(p.getCapabilityModels()),
                // Runtime TLS-trust keys — a change here must rebuild the client so the new trust
                // takes effect live. caBundle (possibly a large inline PEM) and the truststore
                // password are hashed to keep the signature compact and out of any log/secret leak.
                Integer.toHexString(nz(p.getCaBundle()).hashCode()),
                nz(p.getTrustStore()),
                Integer.toHexString(nz(p.getTrustStorePassword()).hashCode()),
                Boolean.toString(p.isInsecureSkipVerify()));
    }

    private static String nz(String s) {
        return s == null ? "" : s;
    }
}
