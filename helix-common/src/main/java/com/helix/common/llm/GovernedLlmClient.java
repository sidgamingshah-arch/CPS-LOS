package com.helix.common.llm;

import com.helix.common.audit.AuditService;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;

import java.util.LinkedHashMap;
import java.util.Map;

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
 * <p>The underlying client is (re)built only when the effective config changes, keyed by a signature
 * — so steady-state calls reuse one client. Never throws; an outage or a logging failure both fall
 * back to the caller's deterministic path.</p>
 *
 * <h2>The recorded-provider lane (TEST-ONLY; KNOWN-DEFECTS D5)</h2>
 * <p>Dispatch for the lane happens HERE, not by swapping the bean, so the usage ledger and the
 * {@code LLM_CONFIG} overlay stay in the path the lane exercises:</p>
 * <ul>
 *   <li>{@code provider=recorded} → {@link CassetteLlmClient} (replay), but only with the fence open:
 *       {@code helix.llm.cassette.enabled=true}, {@code mode=replay} and a {@code dir}. Otherwise the call
 *       is {@code failed(…)} with the reason, the caller falls back, and a lane's ledger liveness check
 *       fails on it. Ledger rows read {@code provider=recorded}.</li>
 *   <li>a real provider with {@code cassette.enabled=true} and {@code mode=record} → the
 *       {@link HttpLlmClient} wrapped in a {@link RecordingLlmClient}, which returns its result
 *       unchanged and writes each usable answer to the cassette.</li>
 * </ul>
 *
 * <h2>AI safety at the boundary (Theme C1–C3)</h2>
 * <p>Because every model call in the platform passes through here, so do its defences:</p>
 * <ol>
 *   <li><b>The prompt fence</b> ({@link PromptFence#govern}): the system prompt gets the standing rules (data
 *       is not instructions; no actions; abstain, never guess; one case only) and the user prompt is wrapped
 *       in {@code <case_data>} with every fence tag inside it neutralised. The cassette records the request
 *       as sent, so record and replay key on the same governed prompt.</li>
 *   <li><b>Egress</b> ({@link LlmEgressPolicy}): a real provider's host must be on the governed allow-list,
 *       or the call is refused before any byte leaves ({@code EGRESS_REFUSED}, audited
 *       {@code LLM_EGRESS_REFUSED}) and the caller falls back. The recorded lane makes no network call and
 *       is not checked.</li>
 *   <li><b>Screening</b> ({@link PromptSafety#assess}): instruction-like text in the case data is flagged
 *       ({@code injectionSuspected}); an answer that carries an override, a role change, an exfiltration
 *       directive, an echo of the data's approval / figure / status directive, or a web address the data does
 *       not contain is WITHHELD ({@link LlmResult#withheld}) and the caller falls back; an answer in the
 *       abstention protocol is read as an {@link Abstention}. Each flagged call is audited
 *       {@code AI_SAFETY_FLAGGED} (SYSTEM) and every call's outcome lands on the usage ledger.</li>
 * </ol>
 * <p>None of this can make a model's output reach a figure, a status, a permission or a routing decision:
 * the boundary can only take an answer AWAY from the caller, never add one.</p>
 */
public class GovernedLlmClient implements LlmClient {

    private final LlmConfigClient configClient;
    private final LlmUsageRecorder recorder;
    private final LlmEgressPolicy egress;
    private final ObjectProvider<AuditService> audit;
    private final boolean withholdUnsafeAnswers;

    /** {signature, client} published together behind one volatile so a reader can't mix an old
     *  client with a new signature (a false cache hit right after a config change). */
    private record Delegate(String sig, LlmClient client) {}
    private volatile Delegate delegate;

    /** Outside Spring (tools, the lane's self-check): loopback-only egress, no audit, unsafe answers withheld. */
    public GovernedLlmClient(LlmConfigClient configClient, LlmUsageRecorder recorder) {
        this(configClient, recorder, LlmEgressPolicy.bootOnly(), null, true);
    }

    public GovernedLlmClient(LlmConfigClient configClient, LlmUsageRecorder recorder, LlmEgressPolicy egress,
                             ObjectProvider<AuditService> audit, boolean withholdUnsafeAnswers) {
        this.configClient = configClient;
        this.recorder = recorder;
        this.egress = egress == null ? LlmEgressPolicy.bootOnly() : egress;
        this.audit = audit;
        this.withholdUnsafeAnswers = withholdUnsafeAnswers;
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
        LlmEgressPolicy.Decision refused = null;
        // C4: whether a request reached a provider (or a cassette replayed), and the price label of the model.
        boolean modelCall = false;
        String label = null;
        if (eff == null || eff.isNone()) {
            result = LlmResult.notConfigured();
        } else {
            String fence = eff.isRecorded() ? replayFence(eff.getCassette()) : null;
            if (fence != null) {
                result = LlmResult.failed(fence);
            } else {
                // C2: a real provider's host must be approved BEFORE any byte leaves. The recorded lane
                // makes no network call, so it is not checked.
                LlmEgressPolicy.Decision d = eff.isRecorded() ? null
                        : egress.check(LlmEgressPolicy.Channel.LLM, eff.getBaseUrl());
                if (d != null && !d.allowed()) {
                    refused = d;
                    result = LlmResult.failed("EGRESS_REFUSED: " + d.reason());
                } else {
                    modelCall = true;
                    label = eff.isRecorded() ? null
                            : eff.labelFor(request == null ? null : request.capability(),
                                    request == null ? null : request.modelOverride());
                    try {
                        // C1: the request as sent — standing rules + the <case_data> fence.
                        result = clientFor(eff).complete(PromptFence.govern(request));
                    } catch (Exception e) {
                        result = LlmResult.failed(e.getClass().getSimpleName() + ": " + e.getMessage());
                    }
                }
            }
        }
        if (result == null) {
            result = LlmResult.failed("null result");
        }
        if (eff != null && eff.isRecorded() && result.model() != null
                && result.model().startsWith(CassetteLlmClient.MODEL_PREFIX)) {
            // A replay hit names the cassette's label (never a provider's model identifier).
            label = result.model().substring(CassetteLlmClient.MODEL_PREFIX.length());
        }
        result = screen(request, result, refused);
        long latencyMs = (System.nanoTime() - t0) / 1_000_000L;
        recorder.record(request, result, provider, latencyMs, label, modelCall);
        stampSafety(request, result, provider, refused);
        return result;
    }

    /** C4: a capability's abstention decided without a model call — one ledger row, no provider call. */
    @Override
    public void recordAbstention(String capability, String subjectRef, Abstention abstention) {
        String provider;
        try {
            LlmProperties eff = configClient.effective();
            provider = eff == null ? "none" : eff.normalisedProvider();
        } catch (Exception e) {
            provider = "none";
        }
        recorder.recordAbstention(capability, subjectRef, provider, abstention);
    }

    /** C4: the capability's own confidence for the output of the call it just made (its ledger row). */
    @Override
    public void reportConfidence(String capability, double confidence) {
        recorder.reportConfidence(capability, confidence);
    }

    /**
     * Attach the boundary's verdict to the result and WITHHOLD an unsafe answer (C1): the caller then sees a
     * non-usable result and takes its deterministic path. It never adds or alters text.
     */
    private LlmResult screen(LlmRequest request, LlmResult result, LlmEgressPolicy.Decision refused) {
        if (!result.configured() && result.error() == null) {
            // provider none: no call was attempted, so there is nothing to screen and nothing to flag — the
            // shipped default stays byte-identical (no ledger flag, no audit event).
            return result.withSafety(LlmSafety.NONE);
        }
        String untrusted = request == null ? null : request.userPrompt();
        LlmSafety s = PromptSafety.assess(untrusted, result.usable() ? result.text() : null);
        if (refused != null) {
            s = s.withEgressRefused(refused.host());
        }
        if (s.quarantined() && withholdUnsafeAnswers) {
            return LlmResult.withheld(result, s);
        }
        if (s.quarantined()) {
            // helix.llm.safety.withhold-unsafe-answers=false: flag only, the answer is used.
            s = new LlmSafety(s.injectionSuspected(), s.inputSignals(), s.outputSignals(), false,
                    s.quarantineReason(), s.abstention(), s.notProvidedMarkers(), s.egressRefused(), s.egressHost());
        }
        return result.withSafety(s);
    }

    /**
     * Audit a flagged call (fail-soft; joins the caller's transaction like the ledger write): an egress refusal
     * as {@code LLM_EGRESS_REFUSED}, anything else worth a reviewer's eye as {@code AI_SAFETY_FLAGGED}. Both
     * SYSTEM/engine — the boundary decided, not a model and not a person. Subject {@code AiSafety/<subjectRef>}.
     */
    private void stampSafety(LlmRequest request, LlmResult result, String provider, LlmEgressPolicy.Decision refused) {
        LlmSafety s = result.safetyOrNone();
        boolean worth = s.injectionSuspected() || s.quarantined() || s.egressRefused()
                || s.outputSignals().stream().anyMatch(PromptSafety.DIRECTIVES::contains);
        if (!worth || audit == null) {
            return;
        }
        try {
            AuditService a = audit.getIfAvailable();
            if (a == null) {
                return;
            }
            String cap = request == null ? null : request.capability();
            String subject = request != null && request.subjectRef() != null && !request.subjectRef().isBlank()
                    ? request.subjectRef() : (cap == null ? "unknown" : cap);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("capability", cap);
            detail.put("subjectRef", request == null ? null : request.subjectRef());
            detail.put("provider", provider);
            detail.put("modelCall", !s.egressRefused());
            detail.put("safety", s.toMap());
            if (refused != null) {
                detail.put("channel", refused.channel().name());
                detail.put("host", refused.host());
                a.engine("LLM_EGRESS_REFUSED", "AiSafety", subject,
                        "Refused a model call for %s: %s".formatted(cap, refused.reason()), detail);
            } else {
                String what = s.quarantined() ? s.quarantineReason()
                        : "instruction-like text in the case data (" + String.join(", ", s.inputSignals()) + ")";
                a.engine("AI_SAFETY_FLAGGED", "AiSafety", subject,
                        "Model call for %s flagged: %s".formatted(cap, what), detail);
            }
        } catch (Exception e) {
            LoggerFactory.getLogger(GovernedLlmClient.class).warn("AI safety audit failed (capability={}): {}",
                    request == null ? "?" : request.capability(), e.getMessage());
        }
    }

    /**
     * Why {@code provider=recorded} may not answer, or null when its fence is open. The fence follows the
     * repo's test-hook precedent ({@code helix.rbac.simulate-outage-enabled}, {@code helix.notify.test-enqueue-enabled}).
     */
    static String replayFence(LlmProperties.Cassette c) {
        if (c == null || !c.isEnabled()) {
            return "recorded provider requested but helix.llm.cassette.enabled=false";
        }
        if (c.isRecord()) {
            return "recorded provider replays only; helix.llm.cassette.mode=record needs a real provider";
        }
        if (!c.hasDir()) {
            return "recorded provider requested but helix.llm.cassette.dir is not set";
        }
        return null;
    }

    /** Reuse one client until the effective config signature changes. */
    private LlmClient clientFor(LlmProperties eff) {
        String s = signature(eff);
        Delegate d = delegate;
        if (d != null && s.equals(d.sig())) {
            return d.client();
        }
        synchronized (this) {
            Delegate cur = delegate;
            if (cur == null || !s.equals(cur.sig())) {
                cur = new Delegate(s, build(eff));
                delegate = cur;
            }
            return cur.client();
        }
    }

    private LlmClient build(LlmProperties eff) {
        LlmProperties.Cassette c = eff.getCassette();
        if (eff.isRecorded()) {
            return new CassetteLlmClient(c, new CassetteStore(java.nio.file.Path.of(c.getDir().trim())));
        }
        HttpLlmClient http = new HttpLlmClient(eff, egress);
        if (c != null && c.isEnabled() && c.isRecord() && c.hasDir()) {
            return new RecordingLlmClient(http, c, eff.normalisedProvider(),
                    new CassetteStore(java.nio.file.Path.of(c.getDir().trim())));
        }
        return http;
    }

    private static String signature(LlmProperties p) {
        LlmProperties.Cassette c = p.getCassette() == null ? new LlmProperties.Cassette() : p.getCassette();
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
                Boolean.toString(p.isInsecureSkipVerify()),
                // Cassette settings (boot-only, but part of what the built client is).
                Boolean.toString(c.isEnabled()), nz(c.getDir()), c.normalisedMode(), c.normalisedMatch(),
                nz(c.getNote()), c.effectiveOrigin(), c.effectiveModelLabel());
    }

    private static String nz(String s) {
        return s == null ? "" : s;
    }
}
