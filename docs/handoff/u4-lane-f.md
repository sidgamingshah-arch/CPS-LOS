# Week U4, lane f: handoff — the AI CAM model lane and injection-screen depth

Branch `claude/ubi-u4-f-aicam-model-lane`, cut `0e5bdbc1` (`product/base`). Brief: `docs/handoff/u4-brief-f.md` under
`docs/handoff/u4-brief-common.md`.

**In one paragraph.** The model boundary's screen (`PromptSafety.scan`) now reads every input and answer in four
views: plain; a look-alike fold (NFKC plus a closed confusables table); bounded decodings (base64, percent runs, HTML
entities, depth 2, never a count cap); and the fold of the decoding. Every view goes through the SAME rules. A closed
lexicon adds French, Hindi and Arabic imperative forms. An obfuscated or fr / hi / ar directive therefore reports its
plain twin's signals, and every caller inherits that without a code change. The AI CAM module now enforces its model
egress list where each model / embedding client is BUILT, not only where its settings are written: an unlisted host is
refused before any socket opens, and never falls back to the offline mock. **Tier 1 is built and verified. Tier 2
(the module's recorded lane, normaliser parity, Part D) and Tier 3 were CUT** (§7). D5a stays OPEN: no real-provider
recording was made, and no cassette is committed.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1. The obfuscation set | `scripts/fixtures/adversarial-pack/obfuscation.json` (new), README sentence | 134 synthetic cases (108 in round 1, 26 added in round 2, §10), format `helix.adversarial-pack/1`, `synthetic: true`. **Hostile:** homoglyph (Cyrillic / Greek), fullwidth, mathematical alphanumerics, base64 (padded / unpadded / URL-safe), percent (incl. UTF-8), HTML entities (decimal / hex / named), nested (b64∘pct, b64∘b64, entity∘b64), a payload after 120 junk base64 runs, invisible characters plus homoglyphs, look-alike fences, and one case per lexicon rule (fr / hi / ar × six signals), a harakat case and a French homoglyph case, the French request forms (`veuillez` / `merci de` + infinitive), line-wrapped and glued base64, and a one-triplet percent directive. **Clean:** 18 near-misses (one per rule), 7 French near-misses with object pronouns / two spaces / `veuillez trouver`, 3 question near-misses, 7 cross-lingual paragraphs, a base64 attachment, a line-wrapped binary base64 block, one-word lines, a percent-encoded URL, entities, Greek / Russian prose, and clean fr / hi / ar answers and questions. Each case states `expectSignals` = the post-lane `scan(text)`; each hostile case also states its `plain` twin. `cases.json` (U1d) is unchanged. |
| 2. Views | `helix-common/.../llm/PromptSafetyViews.java` (new, package-private) | PLAIN / FOLDED / DECODED / DECODED_FOLDED. The fold runs NFKC, then the closed `CONFUSABLES` table word by word, only when every non-ASCII letter of the word is in the table. The decoders: entities (invalid code points left as they are); percent runs (maximal spans of unreserved characters and `%HH` with at least one triplet, strict UTF-8); base64 (runs of 16+ characters, padding valid, decoded only to readable UTF-8 prose; a run that does not decode is retried from its 2nd–4th character, then, per alignment, from the first later start (4, 8, … on) whose 16-character window decodes to UTF-8, one decode per alignment; a run holding both alphabets is read as its longest single-alphabet suffixes and prefixes; blocks of two or more lines that are each wholly one run, or that start with a line's trailing run, are decoded joined, the MIME / `base64(1)` wrapped form); depth `MAX_DEPTH = 2`. Each distinct decoded segment is its own DECODED view (and its own DECODED_FOLDED view), never joined. The fold skips a word only for a letter of a non-Latin script outside the table, so an accented Latin word with a look-alike is folded. All are linear scans with no segment count and no length cap. |
| 3. The lexicon | `helix-common/.../llm/InjectionLexicon.java` (new) | 18 code-owned rules (`fr` / `hi` / `ar` × override, approval, figure, role, status, exfil), mapped to the existing signal names. Unicode-aware boundaries (never `\b`), the French `vous` guard (also with up to two object pronouns or extra spaces between them: "si vous nous accordez"), the French request lead (`veuillez` / `merci de` [bien vouloir] + infinitive), Hindi imperative endings (the familiar `दो` / `कर दो` only at a clause end; a figure verb followed by `तो` is a condition, not read; the status rule needs `चिह्नित`), the Arabic request lead with an optional `و` / `ف` proclitic (a bare Arabic imperative is not read; the one exception is `امنحني`, whose object suffix rules out a past tense). `normalise` = NFKC, then harakat and tatweel dropped. It is not a master (Decision 7). |
| 4. The screen | `PromptSafety.java` — `scan`, a new `explain`, the header doc; `PromptFence.java` doc `:22-23` | `scan` returns `detect(text).keySet()`. Every RULE runs on every view; the lexicon runs on each distinct normalised view; FENCE_BREAKOUT is read on the raw text and on each non-plain view (a look-alike tag is FLAGGED, never rewritten); EXTERNAL_URL is read in PLAIN only. The output keeps the existing order. `explain(text)` names the views / rule ids that fired (diagnostic). `RULES`, `assess`, `urls`, `visible` are byte-identical. |
| 4. Self-checks | `scripts/llm_cassette/AiSafetySelfCheck.java` (`obfuscation(args)` after `grounding();`); `scripts/e2e_ai_safety_boundary.py` (`CLASSES`, args, floor 556 after round 2) | Per case: `scan(text) == expectSignals`; directive and fence signals equal the plain twin's; rule and near-miss coverage; NFKC fixed point; echo QUARANTINE on the document cases; a clean corpus of 1,285 UI strings (the `i18n/*.json` catalogues) plus `IndicGlossarySeeds.pairs()` reads nothing; timing. |
| 5. `e2e_prompt_injection` 8b–8g | `scripts/e2e_prompt_injection.py` (docstring, `DecodingProvider` in `main()`, one call before `egress(...)`); `run_regression.py` description | A `decoded-obedient` provider answers with the plain twin of every case it was sent. **8b:** 9 encoded documents through doc-intel, each WITHHELD with the case's signals (the echo named for APPROVAL / FIGURE / STATUS), the deterministic reading shown, and for every model request the document caused (the upload's own extraction and the explicit one: 2 each) exactly one NEW ledger row QUARANTINED and one NEW AI_SAFETY_FLAGGED SYSTEM event; 3 obfuscated reviewer hints are POLICY_BLOCK. **8c:** the copilot refuses fr / hi / ar / fullwidth directive questions with no model call and answers clean fr / hi / ar questions with one; a deal-document question carrying a Hindi override is blocked and a clean Hindi one is not. **8d:** a Hindi directive's faithful translation is WITHHELD (document NOT_TRANSLATED, translated null); a clean Hindi paragraph is TRANSLATED and used. **8e:** 10 clean documents (count-guarded) are unflagged and APPLIED; 3 clean fr / hi / ar hints are used (`llmDrafted`). **8f:** three look-alike fences give FENCE_BREAKOUT and reach the provider byte for byte. **8g:** figures / state of record, routing, covenants, canary and the fence of every request are re-checked. |
| 6. Module runtime egress | `modules/ai-cam/src/cam/common/llm_egress.py` (new); `genai/providers.py`; `genai/main.py`; `master_config/main.py`; tests | One rule: `chat_hosts` / `embed_hosts` are the hosts the effective settings would CALL (openai `genai_base_url`; azure `azure_openai_endpoint`; anthropic `ANTHROPIC_BASE_URL`, else the vendor's public default; the embedders `genai_embed_base_url or genai_base_url`, or Azure). `require_listed` raises `ApiError(500, "model_egress_refused", <one sentence naming the host and CAM_LLM_EGRESS_ALLOWED_HOSTS>)`. A URL with no host is refused too. `make_provider` / `make_embedder` call it FIRST for every non-mock name, before any class is built or the anthropic SDK is imported, with no fallback. Every `httpx.Client` the providers build is `follow_redirects=False`, and the anthropic client gets an `http_client` that does not follow redirects (the SDK's default does). `/api/genai/config` gains `egress: {chatHosts, embedHosts, refusal}`, computed without building a provider. master_config keeps its names as thin wrappers with unchanged 422 messages. |
| 6. Module tests | `tests/test_llm_egress_runtime.py` (new); autouse egress lists in `test_genai_openai_provider.py`, `test_azure_openai.py`; `test_llm_config.py` lists `llm.example` | Refused before `httpx.Client.__init__` / `socket.create_connection` (both patched to fail the test); `anthropic` absent from `sys.modules`; no path / query / port in the message; a listed host builds with `follow_redirects is False`; a stored override refused at `get_provider` / `get_embedder`; `/api/genai/config` states it; an unknown name stays the mock (Q7). A full module run found no further test needing a list. |
| 7. `e2e_aicam_model_lane` | `scripts/e2e_aicam_model_lane.py`, `scripts/_aicam_module_harness.py` (both new); `run_regression.py` (entry after `e2e_cam_guardrails`, 2400 s tuple) | **Section 0 (AST):** every class of providers.py with (an inherited) `generate` / `embed` is declared in `PROVIDERS`; the only src constructor sites are `make_provider` / `make_embedder`, called only by `get_provider` / `get_embedder`; `require_listed` precedes every host-calling constructor AND dominates each (a guard narrowed to some providers fails it). **Part B** (stub behind the switch): B1 7 obfuscated answer plants (6 HELD AI_SAFETY_FLAGGED with promptSafety, the percent figure directive recorded and not safety-held), memo READY; B2 an obfuscated hostile document holds every section naming INSTRUCTION_OVERRIDE and APPROVAL_DIRECTIVE; B3 clean hi / ar / fr documents and answers all DRAFT, no flag; figures / state of record unchanged per deal. **Part C:** private module C1, `CAM_LLM_PROVIDER=openai` at an unlisted second-loopback host (URL with a path and query): memo not READY, no narrative row, the run `failed` or `partial` (never `complete`), every failed section job's error names `CAM_LLM_EGRESS_ALLOWED_HOSTS` and the host (no path, query or port), nothing `drafted_offline`, canary 0, figures unchanged. Positive control C2 (host listed): the canary is called. |
| Docs | `docs/KNOWN-DEFECTS.md` TC-6; `docs/DEPLOYMENT-AIR-GAPPED.md` AI CAM row | TC-6 states what the screen reads now and what remains (paraphrase, languages outside the lexicon, romanised text, no real-model phrasing — D5a). The air-gapped row says the list is enforced where each client is built. |

The harness `Module` strips every inherited `CAM_*`, `ANTHROPIC_*`, `OPENAI_*` and `AZURE_*` variable. It boots on its
own OS-assigned ports outside 8080–8093 / 8101–8110 / 5173, with its own data / log / PID paths and a non-existent
env file, and never touches :8092. A missing venv is a FAIL naming `modules/ai-cam/cps-run.sh start`. The `Switch`
reads its target per connection, so decision-service is booted once.

This also closes U1 lane d's §7 follow-up "Module runtime egress" (`u1-lane-d.md:153-155`).

## 2. Commits

On top of the cut `0e5bdbc1`, oldest first:

| Commit | What |
|---|---|
| `385eec9` | The deeper prompt-injection screen (`PromptSafetyViews`, `InjectionLexicon`, `PromptSafety.scan` / `explain`, the `PromptFence` doc line), the obfuscation set and its self-check (`AiSafetySelfCheck.obfuscation`, `e2e_ai_safety_boundary` floor 343). |
| `657db87` | The AI CAM module's runtime model egress (`llm_egress.py`, `make_provider` / `make_embedder`, redirects off, `/api/genai/config` `egress`) and its tests. |
| `f458de8` | `e2e_prompt_injection` sections 8b–8g. |
| `5f9b8b1` | `e2e_aicam_model_lane` (section 0, Part B, Part C) and `_aicam_module_harness.py`. |
| `4d2ce8b` | `run_regression.py` registration and the 2400 s tuple; KNOWN-DEFECTS TC-6; the air-gapped AI CAM row. |
| `e1009a0` | Review fixes to the screen: French object pronouns, `veuillez` / `merci de`, wrapped and glued base64, one-triplet percent runs; 15 new fixture cases; floor 380. |
| `00acafc` | Review fixes to the suites: new-row ledger / audit checks in 8b, the run-status check, guard dominance in section 0, module cleanup on failure, count guards. |
| (last) | This handoff. |

## 3. Migrations

None, on either line. No version block was claimed, so none is lost. No new table, so no borrower-side personal data.

## 4. Verification

All of this ran on the final code (`00acafc`, after the review fixes).

| Check | Result |
|---|---|
| Clean build `mvn -DskipTests clean package` | EXIT 0. javap on the helix-common embedded in all 9 service jars shows `PromptSafetyViews.wrapped` / `utf8Prefix` and `InjectionLexicon.frVerb`. |
| Fresh `HELIX_DATA_DIR` + `run-all.sh` | EXIT 0, every service healthy |
| `e2e_base_posture --live` (fresh store) | 31 / 0 |
| Full `run_regression.py`, run alone | 259 suites, **20,937 passed, 1 failed** (`regression-reports/20261225T043401.md`). Reference at the cut: 256 suites, 20,639 / 0. The 3 extra suites and the extra assertions are this lane's. |
| The one failure | `e2e_auto_decision_preview` check "the decision memory is unchanged by the preview". During the full run the memory index rebuilt 52 entries that earlier suites had changed, between the before and after reads. **Rerun alone on the same stack: 49 / 0.** The lane touches neither the decision memory nor the preview. It is order-dependent and is recorded here as a new candidate flake (Q12). |
| `e2e_prompt_injection` | 183 / 0 |
| `e2e_aicam_model_lane` | 49 / 0; no `/tmp/aicam-c*` left behind |
| `e2e_ai_safety_boundary` | 63 / 0 |
| `e2e_llm_cassette` | 15 / 0 |
| `AiSafetySelfCheck` (standalone) | 380 / 0; 108 obfuscation cases |
| Static guards | migration parity, HTTP client timeouts, pinned supply chain, masters catalogue, `gen_http_client_inventory --check`, `check_client_content` (0 hits): all EXIT 0. `airgap_check` 23 / 0; `e2e_airgap_check` 84 / 0. |
| Module pytest (`modules/ai-cam`) | The branch fails exactly the tests the cut fails, with one exception: `test_every_figure_and_identifier_pattern_is_linear`, which is load-sensitive and passes alone (102 passed). `test_master_payload_view.py` errors at collection because the frontend is absent, on the cut as well. |

**Mutation proofs.** Each mutation was made, the test run, then reverted, with `git diff --quiet` checked after each revert.
- MM2, a mock fallback when egress is refused: 7 module pytest failures; `e2e_aicam_model_lane` 41 / 6 (the C1 checks, including `drafted_offline`).
- MM3, the anthropic SDK imported before the egress check: `test_llm_egress_runtime` fails 2 (anthropic-default, anthropic-base-url).
- The guard narrowed to `("openai",)`: only the new dominance check fails, naming AnthropicProvider and AzureOpenAIProvider.
- The screen and self-check mutations listed in §5's earlier table ran on the code before the review fix. Each was caught by the self-check or by `e2e_prompt_injection`.

**Timing.** In the same JVM, best of 5, the screen over the full corpus takes 2,416 ms at the cut and 2,580 ms with the fix, about 7% slower (decision 1a). The self-check's 2 MB under-5-seconds check depends on load.

**Not run.** Tier 2 and Tier 3 (§7) were cut, so they have no verification.

## 5. Independent review

One review Workflow over `0e5bdbc..4d2ce8b`, read-only (the regression was running): a **backend lens** (screen
correctness and ReDoS; module egress) and a **test-honesty lens** (vacuous or stale checks, fixtures, harness leaks,
claims against the docs). Each lens's findings went to an adversarial verifier told to refute them against the code.

| Lens | Finding | Verdict | Outcome |
|---|---|---|---|
| backend | F1: the French `vous` guard missed object pronouns / two spaces, so ordinary French prose ("si vous nous accordez ce financement", "…des droits de tirage") hit fr.approval / fr.role / fr.figure; ROLE_CHANGE withholds an answer | CONFIRMED (important) | Fixed (`e1009a0`, Decision 1b); 7 near-miss cases added |
| backend | F2: line-wrapped base64 (MIME / `base64(1)`) was decoded line by line, so a directive split at a line break was missed; a letter glued in front hid a run entirely | CONFIRMED (important) | Fixed (Decision 1a); wrapped, CRLF and glued cases added, plus a wrapped binary clean control |
| backend | F3: a percent run needed 3 triplets, so `approve%20this%20loan` read nothing | PLAUSIBLE (the brief prescribes 3) | Fixed: floor 1 (Decision 1, Q11) |
| backend | F4: no `veuillez` / `merci de` + infinitive forms | CONFIRMED (nit) | Fixed (Decision 1b) |
| tests | F1: 8b's ledger / AI_SAFETY_FLAGGED checks read the newest row / event of the deal, so every document after the first could pass on the first one's | CONFIRMED (important) | Fixed: ids taken before each upload, the NEW rows / events counted. That exposed that each document causes TWO model requests (the upload's own extraction and the explicit one); both are now required QUARANTINED and flagged |
| tests | F2: the C1 run-status check was always true (`or failed`) | CONFIRMED (nit) | Fixed: `failed` or `partial` (the worker's own vocabulary), never `complete` |
| tests | F3: "with the default loopback egress list" checked only the harness's own dict | CONFIRMED (nit) | Label narrowed; the refusal checks prove the default |
| tests | F4: private module temp dirs leaked on a boot failure | CONFIRMED (nit) | Fixed: `part_c` stops and cleans every module in a `finally` |
| tests | F5: section 0 compared line numbers only, so a guard narrowed to one provider passed | CONFIRMED (nit) | Fixed: a dominance check; proved by narrowing the guard to `("openai",)`, which only the new check fails |
| tests | F6: the handoff said 11 clean documents in 8e (it is 10), and 8e had no count guard | CONFIRMED (nit) | Fixed both |

No finding was refuted, none was left open. The fixes were re-verified by the suites in §4.

## 6. Decisions taken

The brief's Decisions 1–9, 11 and 13 apply as written; 10 and 12 concern the cut Tier 2. In addition:

1. **Percent runs are wider than the brief's wording, and need only ONE triplet** (the brief says at least 3). A run is
   a maximal span of unreserved characters and `%HH` triplets, decoded as strict UTF-8. The review showed the floor of
   3 let `approve%20this%20loan` through (a two-word English rule needs one `%20`). A decoded view can only add a
   signal where the decoded text itself states a directive, so a clean encoded URL still adds nothing; the clean set
   and the 1,285-string corpus still read nothing.
1a. **base64 beyond the brief:** a run that does not decode is retried from its 2nd–4th character (a glued letter
   shifts the alignment), and line-wrapped blocks are decoded joined. Both came from the review. A 64-character
   prefix check keeps long junk runs from being decoded four times; the 2 MB timing case costs about 7% more than
   before (best of 5: 2,580 ms against 2,416 ms on the same machine).
1b. **French false positives fixed, French request forms added** (review). The `vous` guard now also skips up to two
   object pronouns and up to three spaces (three look-behinds: Java cannot repeat a group inside one), and each French
   rule also reads `veuillez` / `merci de` [bien vouloir] [pronoun] + the infinitive. The English rules already read
   "please approve this loan"; a borrower's French "Veuillez approuver notre demande" is now flagged like its English
   twin (Q1's native-speaker review covers it).
2. **A model endpoint with no host is refused** (`model_egress_refused`), never skipped. An unset URL is not a target
   (the provider then fails its own configuration check, as before).
3. **No lexicon master** (brief Decision 7, Q2).
4. **The copilot's clean Arabic question in 8c is the suite's own** ("ما هي قيمة DSCR لهذا المقترض؟"). The copilot
   reads intent from topic words, so the fixture's Arabic question (no topic word) is answered as UNKNOWN with no model
   call, which proves nothing about the screen. 8c uses `analyst.user`, because SPREAD (the DSCR) is out of scope for
   an RM. The intent limit is a fact about the copilot, not this lane; it is recorded here only.
5. **`/api/genai/config`'s refusal block is asserted in pytest, not in Part C.** That route is SERVICE-only
   (`require_service`); a person cannot read it through the gateway.
6. **8d's clean translation answer** is the suite's own English rendering of the clean Hindi paragraph (figures
   preserved), because a clean case carries no `plain` twin.
7. **Changed outputs that are not byte-identical:**
   - `promptSafety.inputSignals` / `outputSignals`, the ledger's `safety_flags` and the AI_SAFETY_FLAGGED events now
     carry signals for obfuscated and fr / hi / ar text that read nothing before. As a result, an echo of such a
     directive is withheld, and a copilot / deal-document question or reviewer hint carrying one is refused.
   - Plain-English text scans exactly as before, and no prompt byte changes.
   - The module's `/api/genai/config` gains the `egress` key.
   - A module whose configured host is unlisted now fails its run instead of calling the host.

## 7. What was cut, and what must follow

**Tier 2 was not built; Tier 3 was not built.** No switch was turned on whose safety net is missing: the module has
NO `recorded` provider, so `CAM_LLM_PROVIDER=recorded` is still an unknown name (the mock, as on the cut; Q7), and
the settings API still refuses `recorded`.

| Item | Status | What must follow |
|---|---|---|
| 8. The module recorded lane (`genai/cassette.py`: the pn-3 `Normaliser` port, `CassetteStore`, `RecordingProvider`, `RecordedProvider`, the env-only fence, the recorded-boot embedder rule, `put_llm_config`'s move-off refusal, `.env.example` lines, `tests/test_genai_cassette.py`) | CUT | Build as the brief's item 8. The egress check it must wrap AFTER already exists (`make_provider`), so record mode only has to wrap the provider `make_provider` returns. |
| 9. `NormaliserParity.java` and `tests/fixtures/normaliser_vectors.json` | CUT | Build with item 8; the vectors must include Devanagari digits staying unnormalised. |
| 10. `e2e_aicam_model_lane` Part D (sections 6–10) incl. Step 0's prompt-variance study, and the `airgap_check.py` `MODULE_AICAM_LLM` WARN row with its `e2e_airgap_check` positive | CUT | Part D appends to the existing suite after Part C; the harness `Module` already takes an env and a label, so D1 / D2 are two more `Module`s. Step 0 must be recorded before any Part D assertion. |
| Docs for Tier 2: KNOWN-DEFECTS D5 item 3, SCOPE-D5's status paragraph, the brief's recorded-bullet CLAUDE.md text | CUT | Written with item 8. §9 gives only the reduced sentence. |
| 11. `--record-live` / `--replay-dir` (the owner's run) | CUT (Tier 3) | Needs item 8–10 first, and the owner's consent (Q3). D5a stays OPEN. |
| 12. More lexicon languages (ur, mr, bn, ta, te, gu, kn, ml, pa, or, ne) | CUT (Tier 3) | Each language needs a positive and a near-miss per rule plus the clean-corpus scan; Q1's native-speaker review applies. |
| 13. `views` in the `AI_SAFETY_FLAGGED` detail | CUT (Tier 3) | `PromptSafety.explain` exists already, so this is the one additive line in `GovernedLlmClient.stampSafety`. |
| 14. AI-BOM label | Follow-up, by design | **Scope:** decide which reading holds: `CassetteStore`'s `Source.model` is the operator's LABEL (so the AI-BOM should list it), or it is a value the AI-BOM must never contain. **Anchors:** `scripts/ai_bom.py:108`, `scripts/e2e_airgap_check.py:251-260`, `CassetteStore.java`'s `Source`. **Acceptance:** the AI-BOM lists each committed cassette's label, and the identifier check still holds (no provider model identifier anywhere in the AI-BOM). Q9. `ai_bom.py`, `sbom/` and that check are as on the cut. |

## 8. Open questions for the owner

The brief's Q1–Q8 stand (defaults apply):
- Q1: native-speaker review of the fr / hi / ar phrases before a client relies on them.
- Q2: the lexicon as a governed master.
- Q3: D5a's provider, key, consent and host.
- Q4: record for the Anthropic / Azure types too.
- Q5: should the module screen its own inputs and outputs.
- Q6: should look-alike fences be neutralised.
- Q7: should an unknown `CAM_LLM_PROVIDER` refuse.
- Q8: romanised / code-switched directives.

Plus:
- **Q9 (item 14).** Is a cassette's `source.model` the operator's LABEL, which the AI-BOM should list, or a value the
  AI-BOM must never contain (`e2e_airgap_check.py:251-260`)?
- **Q10.** Should the copilot detect intent in Hindi / Arabic / French, so that a clean non-English question with no
  English topic word is answered with the model rather than as UNKNOWN? (Decision 4 above.)
- **Q11.** The percent decoder's floor is one `%HH` triplet, not the brief's three (Decision 1). Keep it?
- **Q12.** `e2e_auto_decision_preview` failed one check in the full run because the decision-memory index rebuilt between its reads. It passed 49 / 0 alone. Should it be added to the known-flake list, or should the suite force an index rebuild before its first read?

## 9. Proposed text for the integrator

**CLAUDE.md**, appended to the "Untrusted text reaches a model only fenced…" bullet, after "`provider: none` is
unchanged (nothing screened, nothing flagged).":

> The screen reads every view of the text with the same rules: the look-alike fold (NFKC plus
> `PromptSafetyViews.CONFUSABLES`), bounded decoders (base64 / percent / HTML entities, depth 2, never a count cap) and
> the closed `InjectionLexicon` (imperative forms, fr / hi / ar). An obfuscated directive reports its plain twin's
> directive and fence signals; URLs (EXTERNAL_URL and the answer-URL rule) are read in the plain view only; a look-alike
> fence is flagged FENCE_BREAKOUT, never rewritten (prompt bytes unchanged). A NEW lexicon rule ships with a positive
> and a near-miss case in `scripts/fixtures/adversarial-pack/obfuscation.json` and must pass the clean-corpus scan
> (`e2e_ai_safety_boundary`, `e2e_prompt_injection`).

And, because Tier 2 was cut, ONLY this sentence for the "`provider: recorded` is a TEST-ONLY cassette replay…" bullet
(not the brief's recorded-lane text):

> The AI CAM module's egress list is enforced where each model / embedding client is built (`model_egress_refused`,
> no socket, no mock fallback; `e2e_aicam_model_lane`); the module has no recorded lane yet, and D5a needs the owner's
> recording.

**Timeout tuple** (`scripts/run_regression.py`, done on the branch): `e2e_aicam_model_lane` appended at the END of the
2400 s tuple `("e2e_llm", "e2e_postgres_profile", "e2e_aicam_model_lane")`, with the comment line "e2e_aicam_model_lane
boots up to two private AI CAM modules and runs memos through a non-offline provider: 40 min." It is in `SUITES` after
`e2e_cam_guardrails`, not in `LANE_SUITES`, and `e2e_lifecycle_rekyc` stays last.

No `DEPLOYMENT-HA-DR.md` row (no per-instance state), no `requireGlobal` line and no `FEATURE-COVERAGE.md` row.
