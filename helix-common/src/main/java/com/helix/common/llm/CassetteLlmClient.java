package com.helix.common.llm;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/**
 * TEST-ONLY replay of recorded model answers ({@code provider=recorded}; KNOWN-DEFECTS D5,
 * {@code docs/SCOPE-D5-RECORDED-PROVIDER-LANE.md} §5.4-§5.6). {@link GovernedLlmClient} dispatches here
 * only when the boot config selects {@code recorded} AND opens the fence
 * ({@code helix.llm.cassette.enabled=true}, {@code mode=replay}, a {@code dir}).
 *
 * <h2>What a replay returns</h2>
 * <ul>
 *   <li><b>Hit</b>: {@link LlmResult#ok} with the recorded text, model {@code "recorded:" + label} and zero
 *       tokens (the ledger describes THIS run; the cassette keeps the recorded usage). Every caller sees
 *       {@code usable()}, takes its model branch and stamps AI / capability with {@code modelCall=true}:
 *       a replayed model answer is a model answer, and the branch that ran is the model branch. The
 *       {@code recorded:} prefix, and {@code provider=recorded} on the ledger row, stop the trail from
 *       claiming a live call.</li>
 *   <li><b>Miss</b>: {@link LlmResult#failed} {@code "cassette-miss:<capability>:<key12>"}. The caller's
 *       deterministic fallback runs and stamps SYSTEM, which is also true of that run. The normalised
 *       prompt is appended to {@code _misses.jsonl}. A lane fails loudly on any miss; the service never
 *       does (the SPI contract is fail-soft).</li>
 *   <li><b>Ambiguous</b>: a key the recorder saw answered two different ways is refused
 *       ({@code "cassette-ambiguous:…"}) rather than replayed with one answer picked arbitrarily.</li>
 * </ul>
 *
 * <p>Match tiers: EXACT always; SHAPE (the user prompt's numbers masked, the system prompt exact) only
 * when {@code helix.llm.cassette.match=shape}, and each SHAPE hit is logged to {@code _shape_hits.jsonl}.
 * There is no capability-only tier: a structured capability's answer changes routing.</p>
 *
 * <p>Never throws, never makes a network call.</p>
 */
public class CassetteLlmClient implements LlmClient {

    private static final Logger log = LoggerFactory.getLogger(CassetteLlmClient.class);
    public static final String MODEL_PREFIX = "recorded:";

    private final LlmProperties.Cassette cfg;
    private final CassetteStore store;

    public CassetteLlmClient(LlmProperties.Cassette cfg, CassetteStore store) {
        this.cfg = cfg;
        this.store = store;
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
        try {
            String cap = req.capability() == null || req.capability().isBlank() ? "unknown" : req.capability();
            PromptNormaliser.Prompt p = PromptNormaliser.prompt(cap, req.systemPrompt(), req.userPrompt());
            CassetteStore.CassetteFile f = store.load(cap);
            if (f != null) {
                List<CassetteStore.Entry> exact = f.entries.stream().filter(e -> p.exactKey().equals(e.key)).toList();
                if (!exact.isEmpty()) {
                    if (ambiguous(exact)) {
                        return LlmResult.failed("cassette-ambiguous:" + cap + ":" + p.exactKey12());
                    }
                    return hit(exact.get(0), f, p);
                }
                if (cfg.isShapeMatch()) {
                    List<CassetteStore.Entry> shape = f.entries.stream()
                            .filter(e -> p.shapeKey().equals(e.shapeKey)).toList();
                    if (!shape.isEmpty()) {
                        if (ambiguous(shape)) {
                            return LlmResult.failed("cassette-ambiguous:" + cap + ":" + p.exactKey12() + ":shape");
                        }
                        Map<String, Object> line = new LinkedHashMap<>();
                        line.put("at", Instant.now().toString());
                        line.put("capability", cap);
                        line.put("key", p.exactKey());
                        line.put("shapeKey", p.shapeKey());
                        line.put("recordedKey", shape.get(0).key);
                        store.appendLine(CassetteStore.SHAPE_HITS, line);
                        return hit(shape.get(0), f, p);
                    }
                }
            }
            Map<String, Object> miss = new LinkedHashMap<>();
            miss.put("at", Instant.now().toString());
            miss.put("capability", cap);
            miss.put("key", p.exactKey());
            miss.put("shapeKey", p.shapeKey());
            miss.put("match", cfg.normalisedMatch());
            miss.put("cassette", f == null ? "absent" : f.entries.size() + " entries");
            miss.put("system", p.system());
            miss.put("user", p.user());
            store.appendLine(CassetteStore.MISSES, miss);
            log.warn("cassette miss: capability={} key={} (cassette {})", cap, p.exactKey12(),
                    f == null ? "absent" : "present");
            return LlmResult.failed("cassette-miss:" + cap + ":" + p.exactKey12());
        } catch (Exception e) {
            return LlmResult.failed("cassette-error:" + e.getClass().getSimpleName());
        }
    }

    /** Ambiguous when any entry is marked so, or when the matching entries do not all agree. */
    private static boolean ambiguous(List<CassetteStore.Entry> matches) {
        if (matches.stream().anyMatch(e -> Boolean.TRUE.equals(e.ambiguous))) {
            return true;
        }
        String first = matches.get(0).text;
        return matches.stream().anyMatch(e -> !Objects.equals(first, e.text));
    }

    private static LlmResult hit(CassetteStore.Entry e, CassetteStore.CassetteFile f, PromptNormaliser.Prompt p) {
        String label = e.model != null && !e.model.isBlank() ? e.model
                : (f.source != null && f.source.model != null && !f.source.model.isBlank() ? f.source.model : "unlabelled");
        return LlmResult.ok(p.tokens().bind(e.text), MODEL_PREFIX + label, LlmResult.TokenUsage.NONE);
    }
}
