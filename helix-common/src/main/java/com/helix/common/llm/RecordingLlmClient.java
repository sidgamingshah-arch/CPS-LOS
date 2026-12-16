package com.helix.common.llm;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.time.Instant;
import java.util.Objects;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

/**
 * TEST-ONLY recorder for the recorded-provider lane (KNOWN-DEFECTS D5,
 * {@code docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md} §5.1-§5.4). {@link GovernedLlmClient} wraps a REAL
 * provider's {@link HttpLlmClient} in this when {@code helix.llm.cassette.enabled=true} and
 * {@code mode=record}. It returns the delegate's result UNCHANGED, and on a usable answer also writes it
 * to {@code <dir>/<capability>.json}.
 *
 * <ul>
 *   <li><b>What is written:</b> the normalised prompt pair, the answer (with the prompt's references
 *       tokenised), the recorded token usage, and on a NEW file a header naming the provider TYPE, the
 *       operator's model label, origin and note. Never the API key, a header, the base-url, or the
 *       provider's own model identifier: the recorder is handed none of the first three, and replaces
 *       the fourth with {@code helix.llm.cassette.model-label}.</li>
 *   <li><b>Same prompt twice in one session</b> (identical raw prompts): the first answer is kept. A live
 *       model re-sampled on the same prompt is not a normaliser collision.</li>
 *   <li><b>Same key, different answer</b> (different raw prompts that normalise alike, answered
 *       differently): the entry is marked {@code ambiguous} and a replay refuses it (§5.4). Record at
 *       temperature 0 to keep this rare.</li>
 *   <li><b>A cassette recorded from a different source</b> (provider type, origin or label differ from
 *       its header) is not appended to: mixed provenance under one header would be a provenance lie. The
 *       refusal is logged; record into an empty directory instead.</li>
 * </ul>
 *
 * <p>Never throws: a recording failure is logged and the delegate's result still returned.</p>
 */
public class RecordingLlmClient implements LlmClient {

    private static final Logger log = LoggerFactory.getLogger(RecordingLlmClient.class);

    private final LlmClient delegate;
    private final LlmProperties.Cassette cfg;
    private final String providerType;
    private final CassetteStore store;
    private final Set<String> seenRaw = ConcurrentHashMap.newKeySet();

    public RecordingLlmClient(LlmClient delegate, LlmProperties.Cassette cfg, String providerType, CassetteStore store) {
        this.delegate = delegate;
        this.cfg = cfg;
        this.providerType = providerType;
        this.store = store;
    }

    @Override
    public boolean enabled() {
        return delegate.enabled();
    }

    @Override
    public LlmResult complete(LlmRequest req) {
        LlmResult r = delegate.complete(req);
        if (req != null && r != null && r.usable()) {
            try {
                record(req, r);
            } catch (Exception e) {
                log.warn("cassette recording failed (capability={}): {}", req.capability(), e.toString());
            }
        }
        return r;
    }

    private void record(LlmRequest req, LlmResult r) throws Exception {
        String cap = req.capability() == null || req.capability().isBlank() ? "unknown" : req.capability();
        String raw = PromptNormaliser.sha256(cap + "\u0000" + nz(req.systemPrompt()) + "\u0000" + nz(req.userPrompt()));
        if (!seenRaw.add(raw)) {
            return;
        }
        PromptNormaliser.Prompt p = PromptNormaliser.prompt(cap, req.systemPrompt(), req.userPrompt());
        String stored = p.tokens().unbind(r.text());
        String label = cfg.effectiveModelLabel();
        String origin = cfg.effectiveOrigin();
        String now = Instant.now().toString();
        store.update(cap, current -> {
            CassetteStore.CassetteFile f = current;
            if (f == null) {
                f = new CassetteStore.CassetteFile();
                f.capability = cap;
                CassetteStore.Source s = new CassetteStore.Source();
                s.origin = origin;
                s.provider = providerType;
                s.model = label;
                s.recordedAt = now;
                s.note = cfg.getNote();
                s.normaliser = PromptNormaliser.VERSION;
                f.source = s;
            } else if (f.source == null || !Objects.equals(f.source.provider, providerType)
                    || !Objects.equals(f.source.origin, origin) || !Objects.equals(f.source.model, label)) {
                log.warn("cassette {} was recorded from another source ({}); not appending to it",
                        store.fileFor(cap), f.source == null ? "no header" : f.source.origin + "/" + f.source.provider);
                return null;
            }
            CassetteStore.Entry existing = null;
            for (CassetteStore.Entry e : f.entries) {
                if (p.exactKey().equals(e.key)) {
                    existing = e;
                    break;
                }
            }
            if (existing == null) {
                CassetteStore.Entry e = new CassetteStore.Entry();
                e.key = p.exactKey();
                e.shapeKey = p.shapeKey();
                e.system = p.system();
                e.user = p.user();
                e.text = stored;
                e.model = label;
                CassetteStore.Usage u = new CassetteStore.Usage();
                if (r.usage() != null) {
                    u.promptTokens = r.usage().promptTokens();
                    u.completionTokens = r.usage().completionTokens();
                    u.totalTokens = r.usage().totalTokens();
                }
                e.usage = u;
                e.recordedAt = now;
                f.entries.add(e);
                return f;
            }
            if (Objects.equals(existing.text, stored)) {
                return null;
            }
            existing.ambiguous = Boolean.TRUE;
            existing.variants = (existing.variants == null ? 1 : existing.variants) + 1;
            return f;
        });
    }

    private static String nz(String s) {
        return s == null ? "" : s;
    }
}
