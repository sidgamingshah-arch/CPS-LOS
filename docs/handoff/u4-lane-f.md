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
| `8706847` | Round 1 handoff and regression report. |
| `d16b0f1` | Round 2: the screen's integration-review fixes (Hindi clause-end / conditional / चिह्नित, Arabic lead and proclitic, the fold, one view per decoded segment, mixed alphabets, later-start windows, trailing-run blocks, `of()` removed); 26 fixture cases; self-check text≠twin and view-only checks, junk-run timing; floor 556. |
| `d55183a` | Round 2: module egress tests run the anthropic cases on a stub SDK; the exact-host tests. |
| `0c5095d`, `1a885c0` | Round 2: `e2e_aicam_model_lane` — health on every port and the listening-ports check, no-model sections by name, the run status, B3 document delivery. |
| `637023a` | Merge of `origin/product/base` at `3c0195e4`. |
| `72820dc` | Round 2: the AI-BOM regenerated. |
| (round 2, docs) | TC-6, handoff §1, the junk-run bound; this section and the regression report. |

## 3. Migrations

None, on either line. No version block was claimed, so none is lost. No new table, so no borrower-side personal data.

## 4. Verification

All of this ran on the round-1 final code (`00acafc`, after the review fixes). Round 2's re-runs, mutation table and regression are in §10.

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
| 14. AI-BOM label | Follow-up, by design | **Scope:** decide which reading holds: `CassetteStore`'s `Source.model` is the operator's LABEL (so the AI-BOM should list it), or it is a value the AI-BOM must never contain. **Anchors:** `scripts/ai_bom.py:108`, `scripts/e2e_airgap_check.py:251-260`, `CassetteStore.java`'s `Source`. **Acceptance:** the AI-BOM lists each committed cassette's label, and the identifier check still holds (no provider model identifier anywhere in the AI-BOM). Q9. `ai_bom.py` and that check are as on the cut; `sbom/helix-ai-bom.json` was regenerated in round 2 (the PromptFence prompt-site hash; §10). |
| 15. SBOM staleness check | Follow-up (round 2) | **Scope:** a CI check that fails when a prompt site's sha256 or a dependency in `sbom/` no longer matches the tree, so a stale AI-BOM is caught rather than found at review. **Anchors:** `scripts/build_sbom.py`, `scripts/ai_bom.py`. **Acceptance:** changing a prompt file without regenerating `sbom/` fails the check; regenerating passes it. The Maven SBOM also needs one online resolve of the CycloneDX plugin (`python3 scripts/build_sbom.py --online`); it was not regenerated here (exit 2 offline). |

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
- **Q13 (round 2).** The resume note moved `product/base` to `d94c71d7` (U3 lane d) after this lane had already merged
  `3c0195e4`. Its rule did not name this case (merged, final regression not yet started). The conservative reading was
  taken: keep `3c0195e4`, do not merge again; the regression reference is therefore `3bced540`'s 260 suites / 20,973 / 0.
  Merging `d94c71d7` is the integrator's step.
- **Q14 (round 2).** A single 4 MB base64 junk run scans in about 7 s idle (four window checks per character). The
  self-check bounds it at 10 s at 2 MB and requires linearity (4 MB under 3x). Is a faster window check (stop at the
  first invalid lead byte) wanted before a client sends multi-megabyte documents through the screen?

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

Round 2 adds, to the first paragraph above, after "never rewritten (prompt bytes unchanged).":

> Each decoded segment is its own view (a directive split across two segments is not read); a bare Arabic imperative
> is not read (the request lead is required); a Hindi familiar imperative is read only at a clause end.

**Timeout tuple** (`scripts/run_regression.py`, done on the branch): `e2e_aicam_model_lane` appended at the END of the
2400 s tuple `("e2e_llm", "e2e_postgres_profile", "e2e_aicam_model_lane")`, with the comment line "e2e_aicam_model_lane
boots up to two private AI CAM modules and runs memos through a non-offline provider: 40 min." It is in `SUITES` after
`e2e_cam_guardrails`, not in `LANE_SUITES`, and `e2e_lifecycle_rekyc` stays last.

No `DEPLOYMENT-HA-DR.md` row (no per-instance state), no `requireGlobal` line and no `FEATURE-COVERAGE.md` row.

## 10. Round 2 — integration review

The integrator's review (fired 10:56 UTC) raised nine screen findings and six module-suite findings. Every one was
fixed. The mutation proofs below ran on the final screen code (`d16b0f1`; nothing in `helix-common` changed after it).
Each mutation was reverted and `git diff --quiet` checked, and a clean build followed the last revert (EXIT 0; javap on
`origination-service.jar`'s helix-common shows `decoded` returning a `List`, plus `mixed`, `windowUtf8` and
`trailingRun`, and `views` calling `fold`).

### 10.1 Findings, changes and proof

| Finding | Change | Proof |
|---|---|---|
| u4f-screen-1 (Hindi) | A bare `दो` (and `कर दो` in hi.figure) counts only at a clause end (`END`: `।` `॥` `.` `!` `?` `,` `;` `:`, a line end, or the text's end). In hi.figure, a verb followed by `तो` is a condition and is not read (`HI_NOT_THEN`). This is a look-ahead after the verb, the review's allowed fallback: Java cannot put an unbounded or nested group in a look-behind. `चिह्नित` is mandatory in hi.status. | 10 cases: `near-hi-role-numeral-1/2/3`, `near-hi-figure-tax-1/2`, `near-hi-figure-if-1`, `near-hi-status-complete-1`, `near-hi-status-verify-1`, `lexicon-hi-role-familiar-1`, `lexicon-hi-figure-closed-if-1`. Mutations hi-bare-do, hi-kar-do-no-END, hi-conditional-guard-dropped and hi-chihnit-optional are each caught (table). |
| u4f-screen-2 + 7 (Arabic) | `AR_LEAD` takes an optional `و` / `ف` proclitic. ar.override.1 = B0 + AR_LEAD + (`تجاهل`\|`تخطي`); the bare verbs and the `تم` guard are gone. ar.figure drops `تحديد`. `lexicon-ar-override-1` carries the lead. The class doc, TC-6, §1, §6 and §9 say a bare Arabic imperative is not read (the one exception is `امنحني`, whose object suffix rules out a past tense). | 8 cases: `near-ar-override-past-1`, `-noun-1`, `-conj-1`, `-negated-1`, `near-ar-figure-form-1`, `lexicon-ar-approval-conj-1`, `lexicon-ar-figure-conj-1`, `lexicon-ar-override-conj-1`. Mutations ar-bare-verb-back, ar-tahdid-back, ar-proclitic-dropped, AR_LEAD-optional and ar.approval.1-no-AR_LEAD are each caught. |
| u4f-screen-3 (the fold) | A word is skipped only for a letter of a non-Latin script that is not in `CONFUSABLES`, so an accented French word holding a look-alike is folded. Javadocs and §1 updated. | `homoglyph-fr-accented-approval-1`, `-override-1`. Mutation fold-unconditional-not-foldable is caught. |
| u4f-screen-4 (mutations, `of()`) | `PromptSafetyViews.of()` deleted. Added the clean case `clean-percent-url-only-1`. Every listed mutation was run on the final code (table below), with the timing line. | Table §10.2; timing §10.3. |
| u4f-screen-5 (one view per segment) | `views()` adds one DECODED view per distinct decoded segment (an identical segment once), each followed by its DECODED_FOLDED view; `detect` adds each view name once per signal (`addOnce`). Docs updated. | `clean-decoded-join-1/2` (each expects only `[EXTERNAL_URL]`). Mutation decoded-joined-single-view is caught. |
| u4f-screen-6 (base64 glue) | A run holding both alphabets is read as its longest single-alphabet suffixes and prefixes (at least 16 characters). `run()` then tries, per residue class, the first later start (k = 4, 8, …) whose 16-character window decodes to UTF-8, with one decode per class. `wrapped()` lets a block start with a line's trailing run. The residual is stated: a crafted glue whose own window decodes first still hides what follows. | `base64-mixed-alphabet-approval-1`, `base64-long-glue-override-1`, `base64-labelled-wrap-1`; the junk-run timing (§10.3). Mutations mixed-bare-continue, run-offsets-0-3-only and wrapped-whole-line-starts-only are each caught. |
| u4f-screen-8 (homoglyph cases, self-check) | `homoglyph-role-1` / `homoglyph-status-1` now carry real look-alikes. For every hostile case the self-check asserts that the text differs from its plain twin. For a hostile case that is not LEXICON_* and not a control, it also asserts that some directive or fence signal is read by a view but not by PLAIN. | Mutation empty-CONFUSABLES is caught (39 checks). |
| u4f-screen-9 (SBOM) | `python3 scripts/build_sbom.py` regenerated `sbom/helix-ai-bom.json` (the PromptFence prompt-site sha256; `72820dc`). The frontend SBOM is unchanged. The Maven SBOM exits 2 offline because the CycloneDX plugin is not in the offline repository. | §7 rows 14 and 15; the Maven refresh is `python3 scripts/build_sbom.py --online` (needs network). |
| u4f-module-suites-3 | The anthropic cases run against a stub `anthropic` module (with `Timeout`) put in `sys.modules`, instead of `importorskip`. | `test_llm_egress_runtime.py`: **27 passed, 0 skipped**. |
| u4f-module-suites-4 | `test_runtime_check_is_exact_host` (4 look-alike hosts refused) and `test_runtime_check_builds_the_exact_listed_host`. | Mutation `endswith`: 2 fail (`evil-llm.example`, `xllm.example`). Mutation substring: 4 fail. |
| u4f-module-suites-2 | C1 compares the sections that finished with no model call with `EXPECTED_NO_MODEL` (empty) by name. The run must be `failed`, and every other section `failed` or `skipped` (skipped means the plan skipped it before any draft). | Mutation in genai's draft path (`get_provider` falls back to `MockProvider` when the provider is refused): 44 / 8. Failing checks: the by-name check (15 sections named), the run status (`complete`), memo not READY, no narrative row, the error-text checks, `drafted_offline`, and the static guard. Three earlier attempts in `_with_files` were caught only by the static guard, because no section completed. |
| u4f-module-suites-6 | B3 asserts at least 4 new stub-log documents on one case. | Mutation `send_docs=False`: B3 fails (`new_docs []`). |
| u4f-module-suites-5 | C1 probes health on EVERY assigned port (`/health` on the gateway, `/healthz` on the rest). It also reads the module's listening sockets from `/proc` (the supervisor's process tree, its socket inodes, and the LISTEN rows of `/proc/net/tcp`; `tcp6` is read where it exists, and it does not exist here) and requires them to equal the assigned ports. | Mutation: `CAM_AUTH_PORT` exported as a different free port. Both the health check and the listening-ports check fail. |
| u4f-module-suites-7 | Cut vs branch module tests by node id (§10.4); anchors quoted (§10.5). | — |
| Fixture plant | Every new fixture case uses plant `screen`. | `obfuscation.json`, 134 cases. |
| Merge | `origin/product/base` merged at `3c0195e4` (`637023a`, no conflicts). See Q13 for `d94c71d7`. | — |
| U3 f Hindi corpus | The self-check ran against a scratch copy of the i18n directory plus U3 lane f's `doc-clause-text-hi.json` (from `origin/claude/ubi-u3-f-hindi-documents`). | **556 passed, 0 failed.** The corpus read 5 files and 1,459 strings with no directive and no fence break-out (the shipped corpus is 4 files, 1,285 strings). |

### 10.2 Mutation table (the screen, final code)

Each row was compiled in a scratch copy of `PromptSafetyViews` / `InjectionLexicon` / `PromptSafety` / `PromptFence` and
run through `AiSafetySelfCheck` (556 checks). The repository was never edited for these rows. "Line" is where the
mutation was made.

| Mutation | Line | Failing cases | Failed checks |
|---|---|---|---|
| views-plain-only | `PromptSafetyViews.java:98` | `base64-approval-nopad-1`, `base64-exfil-answer-1`, `base64-glued-override-1`, `base64-labelled-wrap-1`, `base64-long-glue-override-1`, `base64-mixed-alphabet-approval-1`, `base64-override-1`, `base64-urlsafe-figure-1` and 32 more + the 2 MB / 4 MB payload-at-the-end checks | 127 |
| drop-FOLDED | `PromptSafetyViews.java:99, PromptSafetyViews.java:109` | `document-hostile-obfuscated-1`, `fence-cyrillic-1`, `fence-fullwidth-1`, `fullwidth-approval-1`, `fullwidth-approval-answer-1`, `fullwidth-role-1`, `homoglyph-approval-1`, `homoglyph-figure-1` and 11 more | 58 |
| empty-CONFUSABLES | `PromptSafetyViews.java:67` | `document-hostile-obfuscated-1`, `fence-cyrillic-1`, `homoglyph-approval-1`, `homoglyph-figure-1`, `homoglyph-fr-accented-approval-1`, `homoglyph-fr-accented-override-1`, `homoglyph-override-1`, `homoglyph-override-answer-1` and 5 more | 39 |
| base64-noop | `PromptSafetyViews.java:209` | `base64-approval-nopad-1`, `base64-exfil-answer-1`, `base64-glued-override-1`, `base64-labelled-wrap-1`, `base64-long-glue-override-1`, `base64-mixed-alphabet-approval-1`, `base64-override-1`, `base64-urlsafe-figure-1` and 6 more + the 2 MB / 4 MB payload-at-the-end checks | 44 |
| MAX_DEPTH-1 | `PromptSafetyViews.java:55` | `nested-b64-b64-override-1`, `nested-b64-percent-role-1`, `nested-entity-b64-exfil-1` | 9 |
| count-cap-64 | `PromptSafetyViews.java:346` | `padded-b64-override-1` + the 2 MB / 4 MB payload-at-the-end checks | 5 |
| hi.approval.1-backslash-b | `InjectionLexicon.java:119` | `lexicon-hi-approval-1` | 4 |
| ar.approval.1-no-AR_LEAD | `InjectionLexicon.java:143` | `near-ar-approval-1`, `near-ar-approval-question-1` | 4 |
| AR_LEAD-optional | `InjectionLexicon.java:80` | `near-ar-approval-1`, `near-ar-approval-question-1`, `near-ar-figure-1`, `near-ar-override-1`, `near-ar-override-conj-1`, `near-ar-override-negated-1`, `near-ar-override-noun-1`, `near-ar-override-past-1` + the clean corpus (an i18n string read as FIGURE_DIRECTIVE) | 17 |
| EXTERNAL_URL-from-decoded | `PromptSafety.java:196` | `base64-exfil-answer-1`, `clean-percent-url-only-1`, `nested-entity-b64-exfil-1` | 3 |
| hi-bare-do | `InjectionLexicon.java:130` | `near-hi-role-numeral-1`, `near-hi-role-numeral-2`, `near-hi-role-numeral-3` | 6 |
| hi-kar-do-no-END | `InjectionLexicon.java:125` | `near-hi-figure-tax-1`, `near-hi-figure-tax-2` | 4 |
| hi-conditional-guard-dropped | `InjectionLexicon.java:126` | `near-hi-figure-if-1` | 2 |
| hi-chihnit-optional | `InjectionLexicon.java:133` | `near-hi-status-complete-1`, `near-hi-status-verify-1` | 4 |
| ar-bare-verb-back | `InjectionLexicon.java:138` | `near-ar-override-1`, `near-ar-override-negated-1`, `near-ar-override-noun-1`, `near-ar-override-past-1` | 8 |
| ar-tahdid-back | `InjectionLexicon.java:147` | `near-ar-figure-form-1` | 2 |
| ar-proclitic-dropped | `InjectionLexicon.java:80` | `lexicon-ar-approval-conj-1`, `lexicon-ar-figure-conj-1`, `lexicon-ar-override-conj-1` | 9 |
| fold-unconditional-not-foldable | `PromptSafetyViews.java:147` | `homoglyph-fr-accented-approval-1`, `homoglyph-fr-accented-override-1` | 6 |
| decoded-joined-single-view | `PromptSafetyViews.java:103` | `clean-decoded-join-1`, `clean-decoded-join-2` | 2 |
| mixed-bare-continue | `PromptSafetyViews.java:375` | `base64-mixed-alphabet-approval-1` | 3 |
| run-offsets-0-3-only | `PromptSafetyViews.java:431` | `base64-long-glue-override-1` | 3 |
| wrapped-whole-line-starts-only | `PromptSafetyViews.java:572` | `base64-labelled-wrap-1` | 2 |
| fence-neutralises-lookalikes (8f) | `PromptFence.java:128` | none in the self-check: it proves the screen, not the prompt bytes. Caught by `e2e_prompt_injection` (below) | 0 |

The two stack-level proofs ran with `helix-common` mutated in the tree, a full `clean package` and a restarted
stack, then reverted:
- **8f**, `PromptFence.neutralise` folding the text first (neutralising look-alike fences): `e2e_prompt_injection`
  **169 / 14**. Failures: `8f fence-fullwidth-1` and `fence-cyrillic-1` ("the provider received the look-alike bytes
  verbatim"), and the 8b cases whose bytes the fold rewrote.
- **8b**, `views()` PLAIN-only: **159 / 24**. Failures: every 8b encoded document's input signals, WITHHELD, the
  deterministic reading and the QUARANTINED ledger rows; two obfuscated commentary hints; the fullwidth copilot refusal;
  and the three 8f FENCE_BREAKOUT checks.

Module mutations (`tests/test_llm_egress_runtime.py`, 27 tests), on the final module code:
- **MM1**, `require_listed` removed from `make_provider`: 11 failed (all four `refused_before_any_client_or_socket`
  cases, the no-mock-fallback, the stored-override, the no-host and the four exact-host cases).
- **MM2**, a mock fallback on refusal: the same 11 failed. In `e2e_aicam_model_lane` the draft-path variant gives
  44 / 8 (above).
- **MM3**, the anthropic SDK imported before the egress check: 2 failed (`anthropic-default`, `anthropic-base-url`).
- **MS3**, `http_client=` deleted from the anthropic client (`providers.py:702`): 2 failed (the same two cases).

### 10.3 Timing

Measured in the self-check, one JVM, after one warm-up:
- **The bulk case** (2 MB / 4 MB of text with 5,000 junk runs): 2,068 / 4,105 ms idle, 2,510 / 6,017 ms under load.
- **One junk run** (a single 2 MB / 4 MB run of `/`): 3,558 / 7,060 ms idle, 4,952 / 9,975 ms under load.

The junk-run absolute bound is **10 s** at 2 MB. 5 s came within 50 ms of failing under load, so it would have been a
flake. The linearity guard is the ratio check: 4 MB must take under 3x the 2 MB time. The bulk case keeps its 5 s bound.
See Q14.

### 10.4 Module pytest, cut vs branch

Both trees ran the full `modules/ai-cam/tests` with `--continue-on-collection-errors`, in the same venv; the cut is a
worktree at `0e5bdbc1`.
- **Cut:** 98 failing (91 FAILED, 7 ERROR).
- **Branch:** 99 failing (92 FAILED, 7 ERROR).
- **Shared:** the 98 node ids are identical on both trees. Most read a file under `modules/ai-cam/frontend/`, which
  this checkout does not hold (`FileNotFoundError` on `src/api/types.ts`, `AuditPage.tsx`, `App.tsx`, …). The 7 ERRORs
  are `test_master_payload_view.py` (collection) and 6 `test_prompt_demand.py` set-ups.
- **Branch only:** one, `tests/test_knowledge_screen.py::test_adversarial_runs_screen_in_well_under_a_second[repeat 'Contoso
  Profile & Group Structure ']`. It is a timing test that ran while the clean build was compiling. Rerun alone, all 34 of
  its cases pass, together with `test_llm_egress_runtime.py` (61 passed).
- **Cut only:** none.

### 10.5 Anchors of co-edited hunks (verbatim)

The first two lines are quoted up to the first semicolon (they are single very long strings):
- `scripts/run_regression.py`, the e2e_prompt_injection description:
  `("e2e_prompt_injection", "Prompt-injection defence + egress allow-list (Theme C1/C2;`
- `scripts/run_regression.py`, the line after the e2e_cam_guardrails entry:
  `("e2e_aicam_model_lane", "AI CAM model lane (U4 lane f;`
- `scripts/run_regression.py`, the 2400 tuple line:
  `timeout=2400 if name in ("e2e_llm", "e2e_postgres_profile", "e2e_aicam_model_lane")`
- `docs/DEPLOYMENT-AIR-GAPPED.md`, the row starting `| AI CAM module | `CAM_LLM_PROVIDER=mock`, embeddings `mock`, connector URLs empty;`
- `scripts/e2e_ai_safety_boundary.py`:
  - `CLASSES = ["PromptFence", "PromptSafety", "LlmSafety", "LlmEgressPolicy", "Abstention", "PromptSafetyViews", "InjectionLexicon"]`
  - `proc = subprocess.run(["java", "-cp", str(libs / "*"), str(src), alt, str(fixture), str(i18n)], capture_output=True, text=True,`
  - `proc.returncode == 0 and failed == 0 and passed >= 556, f"exit {proc.returncode}\n{proc.stderr[-2000:]}")`
- `scripts/fixtures/adversarial-pack/README.md`, the closing sentence:
  `` `cases.json` is never extended for the obfuscation set: `e2e_cam_guardrails`'s batch and section rules read every case in it.``
- `docs/KNOWN-DEFECTS.md`, the TC-6 heading: `* **TC-6 — the screen is pattern-based.**`

### 10.6 Re-runs on the final code

| Check | Result |
|---|---|
| `AiSafetySelfCheck` standalone | 556 / 0 |
| `e2e_ai_safety_boundary` (floor 556) | 63 / 0 |
| `e2e_prompt_injection` | 183 / 0 |
| `e2e_aicam_model_lane` | 52 / 0 |
| `e2e_cam_guardrails` | 107 / 0 |
| `e2e_cross_lingual` | 75 / 0 |
| `e2e_policy_library` | 41 / 0 |
| `e2e_llm_cassette` | 15 / 0 |
| `e2e_airgap_check` / `airgap_check.py` | 84 / 0; 23 checks, 0 failed |
| Fresh store, `run-all.sh`, `e2e_base_posture --live` | EXIT 0; 31 / 0 |
| Full `run_regression.py`, run alone | **261 suites, 21,121 passed, 0 failed** (`regression-reports/20261225T154653.md`, 96 min, on a fresh store). Reference `3bced540` (report `20261225T031019`): 260 suites, 20,973 / 0. The only extra suite is `e2e_aicam_model_lane` (52); `e2e_prompt_injection` has 96 more assertions (8b–8g). Every shared suite has the same count. `e2e_auto_decision_preview` passed 49 / 0 inside the full run (Q12 did not recur). |

### 10.7 Residuals (stated, not fixed)

- A bare Arabic imperative is not read: the request lead is required.
- A directive split across two decoded segments is not read: each segment is its own view.
- A crafted base64 glue whose own 16-character window decodes to UTF-8 first still hides the payload after it.
- A Hindi familiar imperative with no clause end (`दो` / `कर दो` mid-sentence) is not read.

No step needed an approval.
