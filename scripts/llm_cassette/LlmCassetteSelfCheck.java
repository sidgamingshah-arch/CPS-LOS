import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.llm.CassetteStore;
import com.helix.common.llm.GovernedLlmClient;
import com.helix.common.llm.LlmConfigClient;
import com.helix.common.llm.LlmEffectiveController;
import com.helix.common.llm.LlmProperties;
import com.helix.common.llm.LlmRequest;
import com.helix.common.llm.LlmResult;
import com.helix.common.llm.LlmUsage;
import com.helix.common.llm.LlmUsageRecorder;
import com.helix.common.llm.LlmUsageRepository;
import com.helix.common.llm.PromptNormaliser;
import com.sun.net.httpserver.HttpServer;

import java.lang.reflect.Proxy;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.stream.Stream;

/**
 * Stack-free check of the recorded-provider lane's client (KNOWN-DEFECTS D5). Run by
 * scripts/e2e_llm_cassette.py, which builds the classpath from helix-common's classes and a built
 * service jar's libraries; it can also be run by hand:
 *
 *   java -cp 'helix-common/target/classes:<libs>/*' scripts/llm_cassette/LlmCassetteSelfCheck.java
 *
 * It drives the REAL GovernedLlmClient: dispatch, fence, ledger row, record (through a real
 * HttpLlmClient against an in-process provider) and replay, with an in-process stand-in for
 * config-service's LLM_CONFIG master so the overlay pin is exercised on its real path too. The usage
 * ledger is a proxy repository that keeps every saved row in memory.
 *
 * Prints "  PASS  ..." / "  FAIL  ..." lines and a final "N passed, M failed".
 */
public class LlmCassetteSelfCheck {

    static int pass, fail;
    static final ObjectMapper JSON = new ObjectMapper();
    static final String KEY_SENTINEL = "sk-selfcheck-key-never-written";

    // ---- the in-process provider and master
    static final AtomicInteger providerCalls = new AtomicInteger();
    static final AtomicReference<String> nextAnswer = new AtomicReference<>();
    static final AtomicReference<String> masterProvider = new AtomicReference<>("none");
    static final AtomicReference<String> lastAuthHeader = new AtomicReference<>();

    static void check(String name, boolean ok, Object detail) {
        if (ok) {
            pass++;
            System.out.println("  PASS  " + name);
        } else {
            fail++;
            System.out.println("  FAIL  " + name + "  " + detail);
        }
    }

    public static void main(String[] args) throws Exception {
        HttpServer srv = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        srv.createContext("/chat/completions", ex -> {
            providerCalls.incrementAndGet();
            lastAuthHeader.set(ex.getRequestHeaders().getFirst("Authorization"));
            ex.getRequestBody().readAllBytes();
            String content = nextAnswer.get();
            String body = JSON.writeValueAsString(Map.of(
                    "model", "selfcheck-provider-side-name",
                    "choices", List.of(Map.of("index", 0, "message", Map.of("role", "assistant", "content", content))),
                    "usage", Map.of("prompt_tokens", 13, "completion_tokens", 5, "total_tokens", 18)));
            byte[] b = body.getBytes(StandardCharsets.UTF_8);
            ex.getResponseHeaders().add("Content-Type", "application/json");
            ex.sendResponseHeaders(200, b.length);
            ex.getResponseBody().write(b);
            ex.close();
        });
        srv.createContext("/api/masters/LLM_CONFIG", ex -> {
            String body = JSON.writeValueAsString(List.of(Map.of("recordKey", "DEFAULT", "status", "ACTIVE",
                    "payload", Map.of("provider", masterProvider.get()))));
            byte[] b = body.getBytes(StandardCharsets.UTF_8);
            ex.getResponseHeaders().add("Content-Type", "application/json");
            ex.sendResponseHeaders(200, b.length);
            ex.getResponseBody().write(b);
            ex.close();
        });
        srv.start();
        String base = "http://127.0.0.1:" + srv.getAddress().getPort();
        try {
            normaliser();
            Path dir = Files.createTempDirectory("helix-cassette-selfcheck-");
            recordThenReplay(base, dir);
            fence(base, dir);
            overlayPin(base, dir);
            for (String committed : args) {
                verifySet(Path.of(committed));
            }
        } finally {
            srv.stop(0);
        }
        System.out.println("\n== LlmCassetteSelfCheck: " + pass + " passed, " + fail + " failed ==");
        System.exit(fail == 0 ? 0 : 1);
    }

    // ------------------------------------------------------------------ normaliser (§5.4)

    static void normaliser() {
        System.out.println("\n-- PromptNormaliser: references, dates, keys --");
        String sys = "You are an ADVISORY drafter for HLX-2026-ABC234. capability=translation";
        String usr = "Deal HLX-2026-ABC234 for CP-ZXCVBNM2 (group GRP-CP-QWERTYU3), facility FAC-PLMOKN7. "
                + "As of 2026-12-03 at 2026-12-03T10:15:30.123Z, run 3f2504e0-4f89-41d3-9a0c-0305e82c3301. "
                + "DSCR 1.40x on revenue INR 5,000,000 for FY2025.";
        PromptNormaliser.Prompt a = PromptNormaliser.prompt("translation", sys, usr);
        check("a reference in both prompts gets ONE token, numbered by first appearance",
                a.system().contains("<HLX#1>") && a.user().startsWith("Deal <HLX#1> for <CP#2>"), a.user());
        check("a composite reference (GRP-CP-…) is one token, not a GRP and a CP",
                a.user().contains("(group <GRP#3>)") && !a.user().contains("QWERTYU3"), a.user());
        check("instants, dates and UUIDs are replaced",
                a.user().contains("As of <DATE> at <INSTANT>, run <UUID#5>"), a.user());
        check("numbers are left intact in the EXACT form (FY2025, 1.40, 5,000,000)",
                a.user().contains("DSCR 1.40x on revenue INR 5,000,000 for FY2025."), a.user());
        PromptNormaliser.Prompt b = PromptNormaliser.prompt("translation",
                sys.replace("ABC234", "XYZ987"),
                usr.replace("ABC234", "XYZ987").replace("ZXCVBNM2", "MNBVCXZ9").replace("QWERTYU3", "ASDFGHJ4")
                        .replace("PLMOKN7", "QAZWSX8").replace("2026-12-03", "2027-01-15")
                        .replace("3f2504e0-4f89-41d3-9a0c-0305e82c3301", "00000000-1111-2222-3333-444444444444"));
        check("two runs differing only in generated references, dates and UUIDs share the EXACT key",
                a.exactKey().equals(b.exactKey()), a.exactKey12() + " vs " + b.exactKey12());
        PromptNormaliser.Prompt c = PromptNormaliser.prompt("translation", sys, usr.replace("1.40x", "1.55x"));
        check("a changed figure changes the EXACT key", !a.exactKey().equals(c.exactKey()), "");
        check("...but not the SHAPE key (numbers masked)", a.shapeKey().equals(c.shapeKey()), "");
        PromptNormaliser.Prompt d = PromptNormaliser.prompt("translation", sys + " Be brief.", usr);
        check("a changed system prompt changes the SHAPE key too (governance text is never masked)",
                !a.shapeKey().equals(d.shapeKey()), "");
        PromptNormaliser.Prompt e = PromptNormaliser.prompt("doc-checks", sys, usr);
        check("the capability is part of the key", !a.exactKey().equals(e.exactKey()), "");
        check("the SHAPE form keeps FY2025 and token indexes, masks free-standing numbers",
                PromptNormaliser.maskNumbers(a.user()).contains("DSCR <N>x on revenue INR <N> for FY2025")
                        && PromptNormaliser.maskNumbers(a.user()).contains("<HLX#1>"),
                PromptNormaliser.maskNumbers(a.user()));
        String stored = a.tokens().unbind("Le prêt HLX-2026-ABC234 de CP-ZXCVBNM2; also CP-NOTINPROMPT.");
        check("an answer's echoed references are stored as tokens; one not in the prompt stays verbatim",
                stored.equals("Le prêt <HLX#1> de <CP#2>; also CP-NOTINPROMPT."), stored);
        check("...and bind to the CURRENT run's references on replay",
                b.tokens().bind(stored).equals("Le prêt HLX-2026-XYZ987 de CP-MNBVCXZ9; also CP-NOTINPROMPT."),
                b.tokens().bind(stored));
    }

    // ------------------------------------------------------------------ record → replay (§5.1, §5.5, §5.6)

    static LlmProperties props(String provider, String base, Path dir, boolean enabled, String mode, String match) {
        LlmProperties p = new LlmProperties();
        p.setProvider(provider);
        p.setBaseUrl(base);
        p.setApiKey(KEY_SENTINEL);
        p.setTimeoutMs(5000);
        LlmProperties.Cassette c = new LlmProperties.Cassette();
        c.setEnabled(enabled);
        c.setDir(dir == null ? null : dir.toString());
        c.setMode(mode);
        c.setMatch(match);
        c.setNote("selfcheck");
        c.setOrigin("MOCK");
        c.setModelLabel("selfcheck-label");
        p.setCassette(c);
        return p;
    }

    static final List<LlmUsage> LEDGER = new ArrayList<>();

    static GovernedLlmClient governed(LlmProperties boot, String masterBase) {
        LlmUsageRepository repo = (LlmUsageRepository) Proxy.newProxyInstance(
                LlmCassetteSelfCheck.class.getClassLoader(), new Class<?>[]{LlmUsageRepository.class},
                (proxy, m, a) -> {
                    if (m.getName().equals("save")) {
                        LEDGER.add((LlmUsage) a[0]);
                        return a[0];
                    }
                    if (m.getName().equals("toString")) return "ledger";
                    throw new UnsupportedOperationException(m.getName());
                });
        return new GovernedLlmClient(new LlmConfigClient(boot, masterBase == null ? "" : masterBase, 0L),
                new LlmUsageRecorder(repo, "selfcheck-service"));
    }

    static LlmUsage lastRow() {
        return LEDGER.get(LEDGER.size() - 1);
    }

    static final String SYS = "You are an ADVISORY translation assistant. capability=translation";

    static String user(String ref, String figure) {
        return "Source language: en\nTarget language: fr\nText:\nDeal " + ref + " shall repay INR " + figure
                + " on 2026-12-31.";
    }

    static void recordThenReplay(String base, Path dir) throws Exception {
        System.out.println("\n-- record against a provider, then replay with no provider --");
        GovernedLlmClient rec = governed(props("openai", base, dir, true, "record", "exact"), null);
        nextAnswer.set("Le contrat HLX-2026-RECAAA remboursera INR 5,000,000.");
        int c0 = providerCalls.get();
        LlmResult r = rec.complete(LlmRequest.of("translation", SYS, user("HLX-2026-RECAAA", "5,000,000"), "HLX-2026-RECAAA"));
        check("record mode: the real provider is called and its result is returned unchanged",
                providerCalls.get() == c0 + 1 && r.usable() && r.text().equals("Le contrat HLX-2026-RECAAA remboursera INR 5,000,000.")
                        && "selfcheck-provider-side-name".equals(r.model()), r);
        check("record mode: the API key reached the provider as a header (so a leak would be visible)",
                ("Bearer " + KEY_SENTINEL).equals(lastAuthHeader.get()), lastAuthHeader.get());
        check("record mode: the ledger row reads the real provider type, configured and successful",
                "openai".equals(lastRow().getProvider()) && lastRow().isConfigured() && lastRow().isSuccess(), lastRow().getProvider());
        Path file = dir.resolve("translation.json");
        check("record mode: one cassette file per capability", Files.isRegularFile(file), file);
        JsonNode cas = JSON.readTree(file.toFile());
        JsonNode src = cas.path("source");
        check("cassette header: schema 1, provider TYPE, operator label (not the provider's model name), origin, note, normaliser",
                cas.path("schema").asInt() == 1 && "openai".equals(src.path("provider").asText())
                        && "selfcheck-label".equals(src.path("model").asText()) && "MOCK".equals(src.path("origin").asText())
                        && "selfcheck".equals(src.path("note").asText()) && PromptNormaliser.VERSION.equals(src.path("normaliser").asText()),
                src);
        JsonNode e0 = cas.path("entries").path(0);
        check("cassette entry: normalised prompts, tokenised answer, recorded usage kept",
                e0.path("user").asText().contains("Deal <HLX#1> shall repay INR 5,000,000 on <DATE>.")
                        && e0.path("text").asText().equals("Le contrat <HLX#1> remboursera INR 5,000,000.")
                        && e0.path("usage").path("totalTokens").asInt() == 18, e0);
        String all = readAll(dir);
        check("the cassette directory never holds the API key, the base-url or the provider's model name",
                !all.contains(KEY_SENTINEL) && !all.contains(base) && !all.contains("selfcheck-provider-side-name"), "leak");

        // same RAW prompt answered differently (a live model re-sampled): the first answer is kept
        nextAnswer.set("A DIFFERENT sample for the same prompt.");
        rec.complete(LlmRequest.of("translation", SYS, user("HLX-2026-RECAAA", "5,000,000")));
        JsonNode cas2 = JSON.readTree(file.toFile());
        check("the same raw prompt re-sampled in one session keeps the first answer (not ambiguous)",
                cas2.path("entries").size() == 1 && !cas2.path("entries").path(0).has("ambiguous"), cas2.path("entries"));
        // a DIFFERENT raw prompt that normalises to the same key, answered differently → ambiguous
        nextAnswer.set("Une autre réponse pour HLX-2026-RECBBB.");
        rec.complete(LlmRequest.of("translation", SYS + " ", user("HLX-2026-RECBBB", "7,000,000")));   // distinct key (system differs)
        nextAnswer.set("Answer one for HLX-2026-AMBAAA.");
        rec.complete(LlmRequest.of("doc-checks", SYS, user("HLX-2026-AMBAAA", "1")));
        nextAnswer.set("Answer two, unrelated, for HLX-2026-AMBBBB.");
        rec.complete(LlmRequest.of("doc-checks", SYS, user("HLX-2026-AMBBBB", "1")));
        JsonNode amb = JSON.readTree(dir.resolve("doc-checks.json").toFile());
        check("two raw prompts that normalise alike but were answered differently mark the key AMBIGUOUS",
                amb.path("entries").size() == 1 && amb.path("entries").path(0).path("ambiguous").asBoolean()
                        && amb.path("entries").path(0).path("variants").asInt() == 2, amb.path("entries"));
        // a recorder from a different source does not append to this cassette
        LlmProperties other = props("openai", base, dir, true, "record", "exact");
        other.getCassette().setOrigin("REAL_PROVIDER");
        nextAnswer.set("From another source.");
        governed(other, null).complete(LlmRequest.of("translation", SYS, user("HLX-2026-OTHERS", "9")));
        check("a recorder whose origin differs from the header is refused (no mixed provenance)",
                JSON.readTree(file.toFile()).path("entries").size() == 2, JSON.readTree(file.toFile()).path("entries").size());

        System.out.println("\n-- replay (provider=recorded, no base-url, no key) --");
        LlmProperties replayProps = props("recorded", null, dir, true, "replay", "exact");
        replayProps.setApiKey(null);
        GovernedLlmClient rep = governed(replayProps, null);
        int calls = providerCalls.get();
        LlmResult h = rep.complete(LlmRequest.of("translation", SYS, user("HLX-2026-NEWRUN", "5,000,000"), "HLX-2026-NEWRUN"));
        check("replay hit: usable, model 'recorded:<label>', zero tokens",
                h.usable() && "recorded:selfcheck-label".equals(h.model()) && h.usage().totalTokens() == 0, h);
        check("replay hit: the recorded answer is bound to THIS run's reference",
                "Le contrat HLX-2026-NEWRUN remboursera INR 5,000,000.".equals(h.text()), h.text());
        check("replay hit: the ledger row reads provider=recorded, configured, successful, model recorded:",
                "recorded".equals(lastRow().getProvider()) && lastRow().isConfigured() && lastRow().isSuccess()
                        && "recorded:selfcheck-label".equals(lastRow().getModel()) && "HLX-2026-NEWRUN".equals(lastRow().getSubjectRef()),
                lastRow().getProvider() + "/" + lastRow().getModel());
        LlmResult m = rep.complete(LlmRequest.of("translation", SYS, user("HLX-2026-NEWRUN", "6,000,000")));
        check("replay MISS (a figure changed, match=exact): failed 'cassette-miss:<cap>:<key12>', fallback runs",
                !m.usable() && !m.configured() && m.error() != null && m.error().startsWith("cassette-miss:translation:")
                        && m.error().length() == "cassette-miss:translation:".length() + 12, m.error());
        check("replay MISS: the ledger row reads configured=false with the miss as its error",
                "recorded".equals(lastRow().getProvider()) && !lastRow().isConfigured()
                        && lastRow().getError().startsWith("cassette-miss:"), lastRow().getError());
        List<String> misses = Files.readAllLines(dir.resolve(CassetteStore.MISSES));
        JsonNode miss = JSON.readTree(misses.get(misses.size() - 1));
        check("replay MISS: _misses.jsonl names the capability and carries the normalised prompt for diagnosis",
                "translation".equals(miss.path("capability").asText()) && miss.path("user").asText().contains("INR 6,000,000")
                        && miss.path("user").asText().contains("<HLX#1>"), miss);
        LlmResult amb2 = rep.complete(LlmRequest.of("doc-checks", SYS, user("HLX-2026-WHATEV", "1")));
        check("replay refuses an AMBIGUOUS key rather than pick an answer",
                !amb2.usable() && amb2.error() != null && amb2.error().startsWith("cassette-ambiguous:doc-checks:"), amb2.error());
        LlmResult none = rep.complete(LlmRequest.of("never-recorded", SYS, "anything"));
        check("replay of a capability with no cassette is a miss, not an error",
                none.error() != null && none.error().startsWith("cassette-miss:never-recorded:"), none.error());
        check("replay made NO provider call at all", providerCalls.get() == calls, providerCalls.get() - calls);

        System.out.println("\n-- SHAPE tier (match=shape) --");
        GovernedLlmClient shape = governed(props("recorded", null, dir, true, "replay", "shape"), null);
        LlmResult s = shape.complete(LlmRequest.of("translation", SYS, user("HLX-2026-SHAPED", "6,000,000")));
        check("match=shape: a figure drift is answered by the SHAPE tier", s.usable()
                && s.text().equals("Le contrat HLX-2026-SHAPED remboursera INR 5,000,000."), s);
        check("match=shape: the SHAPE hit is logged to _shape_hits.jsonl for the lane report",
                Files.isRegularFile(dir.resolve(CassetteStore.SHAPE_HITS))
                        && Files.readAllLines(dir.resolve(CassetteStore.SHAPE_HITS)).size() == 1, "");
        LlmResult s2 = shape.complete(LlmRequest.of("translation", SYS + " Changed.", user("HLX-2026-SHAPED", "5,000,000")));
        check("match=shape: a changed SYSTEM prompt still misses", !s2.usable() && s2.error().startsWith("cassette-miss:"), s2.error());

        LlmEffectiveController ctl = new LlmEffectiveController(new LlmConfigClient(replayProps, "", 0L), "selfcheck-service");
        Map<String, Object> eff = ctl.effective();
        check("GET /api/governance/llm/effective reports lane REPLAY, provider recorded, and no secret",
                "REPLAY".equals(eff.get("lane")) && "recorded".equals(eff.get("provider"))
                        && Boolean.FALSE.equals(eff.get("apiKeySet")) && !eff.toString().contains(KEY_SENTINEL), eff);
    }

    // ------------------------------------------------------------------ fence (§5.2)

    static void fence(String base, Path dir) {
        System.out.println("\n-- the fence --");
        int calls = providerCalls.get();
        LlmResult a = governed(props("recorded", null, dir, false, "replay", "exact"), null)
                .complete(LlmRequest.of("translation", SYS, user("HLX-2026-NEWRUN", "5,000,000")));
        check("provider=recorded WITHOUT cassette.enabled answers nothing: failed with the reason",
                !a.usable() && "recorded provider requested but helix.llm.cassette.enabled=false".equals(a.error()), a.error());
        check("...and its ledger row reads provider=recorded, configured=false (a lane's liveness check catches it)",
                "recorded".equals(lastRow().getProvider()) && !lastRow().isConfigured(), lastRow().getProvider());
        LlmResult b = governed(props("recorded", null, dir, true, "record", "exact"), null)
                .complete(LlmRequest.of("translation", SYS, user("HLX-2026-NEWRUN", "5,000,000")));
        check("provider=recorded with mode=record is refused (record needs a real provider)",
                !b.usable() && b.error() != null && b.error().contains("mode=record needs a real provider"), b.error());
        LlmResult c = governed(props("recorded", null, null, true, "replay", "exact"), null)
                .complete(LlmRequest.of("translation", SYS, user("HLX-2026-NEWRUN", "5,000,000")));
        check("provider=recorded with no cassette dir is refused", !c.usable() && c.error().contains("dir is not set"), c.error());
        LlmEffectiveController ctl = new LlmEffectiveController(
                new LlmConfigClient(props("recorded", null, dir, false, "replay", "exact"), "", 0L), "s");
        check("the effective endpoint names a closed fence REPLAY_FENCED with the reason",
                "REPLAY_FENCED".equals(ctl.effective().get("lane")) && String.valueOf(ctl.effective().get("fence")).contains("enabled=false"),
                ctl.effective());
        LlmResult n = governed(props("none", null, dir, true, "replay", "exact"), null)
                .complete(LlmRequest.of("translation", SYS, "x"));
        check("provider=none is untouched by the cassette settings: notConfigured, no error",
                !n.configured() && n.error() == null && "none".equals(lastRow().getProvider()), n);
        check("none of the fenced calls reached a provider", providerCalls.get() == calls, providerCalls.get() - calls);
    }

    // ------------------------------------------------------------------ overlay pin (§5.2, F1)

    static void overlayPin(String base, Path dir) {
        System.out.println("\n-- the LLM_CONFIG master cannot select or move away from `recorded` --");
        masterProvider.set("none");
        LlmConfigClient pinned = new LlmConfigClient(props("recorded", null, dir, true, "replay", "exact"), base, 0L);
        LlmProperties e1 = pinned.effective();
        check("boot recorded + master provider none (a Save on the LLM screen) → effective stays recorded",
                e1.isRecorded() && e1.getCassette().isEnabled() && dir.toString().equals(e1.getCassette().getDir()),
                e1.getProvider());
        masterProvider.set("recorded");
        LlmConfigClient none = new LlmConfigClient(props("none", null, dir, false, "replay", "exact"), base, 0L);
        check("boot none + master provider recorded → the master is ignored, effective stays none",
                none.effective().isNone(), none.effective().getProvider());
        masterProvider.set("openai");
        LlmProperties bootLive = props("openai", base, null, false, "replay", "exact");
        LlmConfigClient live = new LlmConfigClient(bootLive, base, 0L);
        check("boot openai + master provider openai → unchanged behaviour for a real provider (master applies)",
                "openai".equals(live.effective().normalisedProvider()), live.effective().getProvider());
        masterProvider.set("none");
        check("boot openai + master none → the master still switches a REAL provider off (pre-existing F1 behaviour, out of lane)",
                new LlmConfigClient(bootLive, base, 0L).effective().isNone(), "");
    }

    // ------------------------------------------------------------------ a committed cassette set (§7)

    /** A committed set is honest when its headers declare a known origin and the current normaliser, and
     *  every entry's keys recompute from its own stored prompts (nothing hand-edited, nothing stale). */
    static void verifySet(Path dir) throws Exception {
        System.out.println("\n-- committed cassette set " + dir + " --");
        List<Path> files = new ArrayList<>();
        try (Stream<Path> s = Files.list(dir)) {
            s.filter(p -> p.getFileName().toString().endsWith(".json")).sorted().forEach(files::add);
        }
        check(dir.getFileName() + ": holds cassette files", !files.isEmpty(), dir);
        int entries = 0;
        List<String> bad = new ArrayList<>();
        for (Path f : files) {
            JsonNode cas = JSON.readTree(f.toFile());
            String cap = cas.path("capability").asText();
            JsonNode src = cas.path("source");
            String origin = src.path("origin").asText();
            if (cas.path("schema").asInt() != 1 || !f.getFileName().toString().equals(cap + ".json")
                    || !List.of("REAL_PROVIDER", "SYNTHETIC_REAL_SHAPED", "MOCK").contains(origin)
                    || !PromptNormaliser.VERSION.equals(src.path("normaliser").asText())
                    || src.path("note").asText().isBlank()) {
                bad.add(f.getFileName() + " header " + src);
            }
            for (JsonNode e : cas.path("entries")) {
                entries++;
                PromptNormaliser.Prompt p = PromptNormaliser.prompt(cap, e.path("system").asText(), e.path("user").asText());
                if (!p.exactKey().equals(e.path("key").asText()) || !p.shapeKey().equals(e.path("shapeKey").asText())
                        || !p.system().equals(e.path("system").asText()) || !p.user().equals(e.path("user").asText())) {
                    bad.add(f.getFileName() + " entry " + e.path("key").asText().substring(0, 12));
                }
            }
        }
        check(dir.getFileName() + ": " + files.size() + " file(s), " + entries + " entries — every header declares a "
                + "known origin, a note and normaliser " + PromptNormaliser.VERSION + ", and every key recomputes "
                + "from its stored, already-normalised prompts", bad.isEmpty() && entries > 0, bad);
    }

    static String readAll(Path dir) throws Exception {
        StringBuilder sb = new StringBuilder();
        try (Stream<Path> s = Files.list(dir)) {
            for (Path p : (Iterable<Path>) s::iterator) {
                if (Files.isRegularFile(p)) {
                    sb.append(Files.readString(p));
                }
            }
        }
        return sb.toString();
    }
}
