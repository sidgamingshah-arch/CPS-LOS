# Week U5 · Lane c hand-off: AI sizing (the load suite's AI lane, the Auto-scoring OpenAI-compatible adapter, the sizing note)

Branch `claude/ubi-u5-c-ai-sizing`, cut from `80885914c1bf5ffd876694b0dc70fb57743a67e4` on `product/base`. No pull
request was opened, no other lane was merged, and every commit below is pushed.

| Tier | Status |
|---|---|
| Tier 1, items 1–4 (responder, targets `ai` block + validator, `--ai` lane + gates, selftest) | done |
| Tier 2, items 5–8 (the Auto-scoring adapter, as ONE unit with its safety net) | done, shipped together |
| Tier 3, items 9–10 (`docs/SIZING-AI.md`, external-model mode) | done |
| Tier 4, item 11 (`AI_AUTOSCORING` class in the AI lane) | CUT, follow-up in §7 |

No Java, helix-common or frontend file changed. No migration, no seeder, no `run_regression.py` entry, no CI change.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1. The responder | `scripts/perf_llm_responder.py` (new) | A deterministic OpenAI-compatible `/v1/chat/completions` stand-in, never a model. It holds each call for `ttftMs + completion tokens × 1000 / tokensPerSecond` inside a fixed number of FIFO slots, then answers labelled filler: a lead sentence saying it is a load-suite answer, then words from a closed list with no digit, URL, `ABSTAIN(` or directive word (the selftest scans every capability × every length up to 1024 words). It binds 127.0.0.1 only, on an OS-assigned port; a reserved port (8080–8093, 8101–8110, 5173) or a non-loopback bind is refused. It refuses streaming, tools in the prose profile, a non-object body and no user message (400, one plain sentence each). `/stats` reports calls, held-time percentiles, prompt characters, a token estimate (characters / 4, labelled so) and refusals; `/stats/reset` clears them. Profile `autoscoring` answers tools requests with the Auto-scoring fixture's own scripted answers, through the one wrapper in `modules/autoscoring/tests/helpers.py`. Python stdlib only, 3.8 floor. |
| 2. Targets `ai` block + validator | `config/perf/targets.json` (one new top-level `ai` key; every existing key byte-identical), `scripts/perf_load_suite.py` `_validate_ai` | `responder` (ttft 300 ms, 40 tok/s, completion tokens per capability, 8 slots, label `perf-responder`), `llmTimeoutMs` 20000, classes `AI_DRAFT` (overhead bound 3000 ms) and `AI_COPILOT` (5000 ms), load nominal 2 / peak 6, `services ["copilot"]`, four endpoints (rag, commentary, translate, copilot) with their own drafted flag. Each refusal names its key: unknown keys, peak above the responder's slots, a modelled call not at least 1000 ms under `llmTimeoutMs`, an AI class named like a classic one, more than 1024 completion tokens, and so on (22 refusal cases in the selftest). A targets file with no `ai` key validates exactly as before. |
| 3. The `--ai` lane and its gates | `scripts/perf_load_suite.py` `run`, `ai_gates`, `classify_ai_answer`, `compare_ai_figures`, `ledger_summary`, `build_report`, `ai_report_lines` | Opt-in. With `--ai` the private stack also boots copilot, points `HELIX_LLM_*` at the in-process responder, pre-flights every AI endpoint (each must answer 200 model-drafted, else NOT RUN, exit 2) and runs the AI virtual users inside each level beside the classic ones, on their own deals. Gates: `AI_LATENCY` per class × percentile × level (overhead = latency − modelled call); `AI_MODEL_DRAFTED` (a fallback is never a sample); `AI_NO_5XX`; `AI_NO_UNEXPECTED_STATUS`; `AI_LEDGER` per capability (rows in the run window, ANSWERED with `modelCall`, at least the samples, none QUARANTINED / EGRESS_REFUSED / FAILED; the summary copies no row and never `model`, `error` or `subjectRef`); `AI_RESPONDER_HONEST` (the responder served every sample at its modelled time); `AI_FIGURES_UNCHANGED` (strict, status-checked figures of record of the AI deals, byte-identical). AI peak over nominal is reported, not gated. Without `--ai` the run, the report's keys, its `targets` copy and the gate list are the cut's (selftest). |
| 4. Selftest | `scripts/perf_load_suite.py` `ai_selftest`, called from `selftest()` | The shipped block valid; the stripped block identical; every refusal; `evaluate()` byte-identical with and without the block and on the six vendored golden cases with the block added; the report shape (the cut's key list, `ai` the only key added); classify / gates / figures / ledger cases; external-mode refusals and NOT_ASSESSED; the model name never in a report; the responder's pure parts; a live mini check (OpenAI shape, held ≥ ttft, one slot serialises a 300 ms call, every refusal 400, a chunked body read, `/stats`, `AI_RESPONDER_HONEST` on live stats, reset); and the `autoscoring` profile live (Call A, Call B, an unknown code, its stats). About 4 s, stack-free; CI's existing `deploy-perf-static` step runs it. |
| 5. `OpenAICompatibleClient` | `modules/autoscoring/assessment/llm.py` | `AUTOSCORING_LLM=openai-compatible`, OFF as shipped. Subclasses `OpenRouterClient` through four hooks (`_open`, `_wire_model`, `_missing_credentials`, `_no_tool_call_error`). Egress: an EXACT host on `AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS` (loopback by default), checked at construction and again before every call (`EGRESS_REFUSED: …`, no byte sent); http only to localhost / 127.0.0.1 / ::1, https otherwise, optional CA bundle; no userinfo, query or fragment; no proxy (`ProxyHandler({})`); a redirect is refused, never followed. The server's model NAME is sent only in the request body; the LABEL is `model_id`, every response, every error, repr and the stored rows; a label equal to the name is refused; the name is scrubbed from the error text and the stored raw body. A bearer only when a key is set. Per-call timeout 60 s; retries inherited. |
| 6. Wiring | `api/__main__.py` (`--openai-compatible`, one-client rule, env reading, the banner with label and host only), `cps-run.sh` (the `openai-compatible` value; `AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS` exported with the loopback default right after `SEARCH=`; default stays `fixture`), `api/index_service.py` (provider text), `api/assessment_service.py` (`llm_call_provider` follows `_inner` wrappers to the innermost client's `LLM_CALL_PROVIDER`; every existing client still records `anthropic`) | The assessment AND coherence clients are both the adapter. |
| 7. Tests | `modules/autoscoring/tests/test_openai_compatible.py` (new, 39 tests), `tests/helpers.py` (`openai_tool_call_body`, `NO_SCRIPTED_ANSWER`, `scripted_tool_reply_factory`) | The request; the label everywhere else; egress (unlisted, suffix host, http off loopback, loopback spellings, a moved endpoint, a 302, the proxy environment, the CA bundle as the https handler's context); the inherited behaviour (429 retried, 400 not, parsing, truncation, an error inside a 200, the JSON-content fallback, usage); the raw body scrub; the whole CPS answers flow on this client (answers equal `cps_probe.EXPECTED`, every citation quote-verified, a model call under the label, `llm_call.provider` `openai-compatible`, no rating stored); the launcher (both clients wired and the banner, the four refusals, the timeout refusal). |
| 8. Safety net | `scripts/airgap_check.py` (`MODULE_AUTOSCORING`, `autoscoring_egress_problems`, `autoscoring_effective_hosts`), `scripts/e2e_airgap_check.py` (6 plants, 2 pass cases, 3 launcher-default plants), `scripts/ai_bom.py` (one label-only entry), `docs/DEPLOYMENT-AIR-GAPPED.md` (the Auto-scoring row, the §2 bullet), module `README.md`, `docs/FEATURE-COVERAGE.md`, `docs/FOUR-PRODUCT-MERGE-PLAN.md` | `openai-compatible` passes only with a base URL stated http(s), plain http only to the literal loopback names, a host that is loopback or declared internal, and on the effective list (the deployment's list, else the launcher default, else the module's); the launcher default must be present and loopback only; a deployment list naming an outside host fails. Still ONE row, so the CLI count stays 2. |
| 9. Sizing note | `docs/SIZING-AI.md` (new), pointer at the end of `DEPLOYMENT-AIR-GAPPED.md` §3 | What Helix adds (measured, from the committed report, labelled with host and the synthetic profile) versus what the GPU must serve; what to measure per capability; Auto-scoring's calls per case stated from the code (63 parameters, at most 10 at once, inside risk's 180 s read: about 25 s per call at most, "a derived bound, not a measurement"); how to measure; the GPU table with every cell **Not stated**. |
| 10. External-model mode | `perf_load_suite.py --ai --model-base-url <url> --model-egress-host <host> --model-label <label> [--model-name <name>]` | No responder. Refused before boot (exit 2): a host neither loopback nor exactly `--model-egress-host`, userinfo, query, fragment, a missing label, `--model-*` without `--ai`. `AI_LATENCY` is NOT_ASSESSED with its reason; `AI_RESPONDER_HONEST` is absent; the other gates stay. A key comes only from `PERF_MODEL_API_KEY`. The report carries the label and never the `--model-name` value. A loopback server needs no `--model-egress-host`. |
| Measured run | `docs/handoff/u5-lane-c-perf/report.md`, `report.json` | PASS on every gate (figures in §4). |

## 2. Commits

| Commit | Subject |
|---|---|
| `6fcb5e7` | the deterministic LLM responder and the load suite's AI lane |
| `5c53615` | the AI lane's selftest |
| `f1456ea` | the Auto-scoring OpenAI-compatible adapter and its air-gap safety net (Tier 2, one unit) |
| `a8c7a2c` | the selftest's one-slot check measures the pair's wall time |
| `d261ae2` | the measured `--ai` reference run |
| `3b1a24f` | `docs/SIZING-AI.md` and its pointer |
| `829225d` | fixes from the independent review (§5) |
| `40a83b1` | the hand-off (round 1) |
| `2c92978` | merge of `origin/product/base` |
| `9d034d9` | a malformed reply fails one parameter (u5c-module-2) |
| `658bc01` | the name scrubbed as a token and by structure; reserved labels refused (u5c-module-3, -4) |
| `5343425` | the banner never says none on the adapter (u5c-module-7) |
| `4e1d0dd` | the moved-endpoint test can fail (u5c-module-6) |
| `ddbf2c3` | a name starting 127. is not loopback for the Auto-scoring rules (u5c-module-5) |
| `458ce9a` | the AI-BOM hashes the module's prompts (u5c-module-9) |
| `a635412` | the loop's AI accounting is a tested function (u5c-perf-docs-5) |
| `0cd95f8` | an internal CA; a reportable name refused before boot (u5c-perf-docs-4, -2) |
| `5a0b406` | SIZING-AI's measuring steps work as written (u5c-perf-docs-3, -4) |
| `9cf84d5` | the adapter starts through cps-run.sh only (u5c-module-8) |
| `c83f08d` | merge of `origin/product/base` (`d94c71d`) |
| `c1afcec` | the hand-off's text says what the code does (u5c-perf-docs-1, -6, -7) |
| `46aebfd` | the final regression report |
| (this) | the hand-off, round 2 (§10) |

Round 2's findings and proofs are in §10. Only `origin/product/base` was merged; no other lane.

## 3. Migrations

None, on either line. The lane's block 600–609 is unused on every service (decision `V99.8.600`–`609`, origination
`V106.600`–`609`, counterparty `V109.600`–`609`, portfolio `V1.600`–`609`, config `V2.600`–`609`, risk
`V109.600`–`609`, workflow `V1.600`–`609`, limit `V2.600`–`609`); those numbers are lost. Config seeder `@Order(58)` is
unused.

## 4. Verification

**Full regression** (`scripts/run_regression.py` on a clean build and a fresh `data/` stack, after round 2 and the
merge of `d94c71d`, started 2026-12-25T14:43:12Z): **261 suites, 21,220 passed, 0 failed**
(`regression-reports/20261225T144312.md`). Against the base's report (261 suites, 21,200 passed, 0 failed at
`d94c71d`) only `e2e_airgap_check` differs (84 → 104, this lane's plants). The earlier run of round 1 was stopped
unfinished (212 suites OK) and not resumed, as the integrator asked.

**This lane's own checks** (all on the branch head):
- `perf_load_suite.py --selftest`: 0 failed (the cut's checks plus the AI lane's, including the live responder checks).
- Module unit tests: `test_openai_compatible.py` and `test_openrouter.py` OK. The module's full suite: 1630 tests, 18 failures + 82 errors,
  the IDENTICAL set at the cut (compared name by name in a worktree of the cut): every one needs the module's
  `frontend/` sources, which this environment does not hold. None is in a new test.
- `e2e_airgap_check.py`: 104 passed, 0 failed. `airgap_check.py` on the shipped posture: 23 checks, 0 failed.
- `e2e_base_posture --live` on the fresh stack: 31 passed, 0 failed.
- Static guards: migration parity, HTTP client timeouts, `gen_http_client_inventory --check`, pinned supply chain
  (14 files), masters catalogue (96 seeded), the client-content check (base mode, 0 hits), the commit-message deny
  check (no hit) — all OK.

**Measured `--ai` run** (`docs/handoff/u5-lane-c-perf/`, re-made after round 2 at commit `3b32162`, the shared stack
stopped; a 4-CPU VM, JDK 21.0.13.1, `-Xms1g -Xmx1g`, PostgreSQL 16.16, durable commits): PASS on every gate. Classic
p95 nominal / peak: INTERACTIVE_READ 161 / 201 ms, TRANSACTION_WRITE 153 / 176 ms, HEAVY_COMPUTE 132 / 176 ms. AI
overhead p90 / p95: AI_DRAFT 140 / 250 ms nominal, 209 / 224 ms peak; AI_COPILOT 194 / 216 ms nominal, 376 / 398 ms
peak. Zero fallbacks; the ledger agreed (commentary 46 answered / 39 samples, copilot 42 / 37, rag 40 / 36,
translation 42 / 37); the responder was honest; the AI deals' figures were unchanged. A first attempt beside the
running shared stack did not boot (portfolio-service took 135 s) and measured nothing.

**Mutation proofs** (each broken on purpose, each CAUGHT, each restored): the label sent as the model name; the name
left in an error; the raw body not scrubbed; the per-call host check dropped; `urlopen` used in `_open`; a suffix /
prefix host match; the CA context not passed; the provider read without following `_inner`; the adjudication client
not wired; the timeout guard removed; the banner printing the name; the index mapping removed; the responder's sleep
skipped; a digit in the filler; a drafted-false answer counted; the peak ≤ slots rule dropped; the timeout margin
dropped; the AI classes merged into `evaluate()`; the slot limit ignored; the autoscoring reply dropped; autoscoring
stats under the wrong capability; the external-mode crash restored; the air-gap egress helper returning nothing; its
public / unlisted host checks; its scheme / http rule. `AI_FIGURES_UNCHANGED` was proven on a mutated copy that read
the compute deals instead: it FAILED with the rating block moved on all 12 (the classic lane re-rates them), which is
why the gate reads the AI lane's own deals (D6).

**Not run, with the reason:** a measured classic run without `--ai` (byte-identity is carried by the selftest's golden
and report-shape checks, D1); `e2e_postgres_profile` (this lane touches no service, lock or migration);
`rtl_ltr_parity` (exits 2 here, as at the cut).

## 5. Independent review

A Workflow ran two lenses that did not write the code, each followed by an adversarial verifier that tried to refute
every finding: a scripts / backend lens (the load suite, the responder, the adapter and its wiring, the air-gap check)
and a test-honesty lens (does every new assertion fail when its behaviour breaks?). The first run was stopped by the
account's usage limit; it was resumed from its cache. All ten findings were CONFIRMED by the verifiers, and all ten were
fixed in `829225d`.

| # | Lens | Finding | Fix |
|---|---|---|---|
| 1 | scripts | External-model mode crashed (`None.lower()`) on a loopback base URL given without `--model-egress-host`, which the validator accepts. | `external_egress_hosts()` (loopback, plus the host when given); the report's `egressHost` is null then; selftest case; mutation: putting the crash back fails the selftest. |
| 2 | scripts | The model name was scrubbed from the error text but not from the raw body, which `llm_call.response_raw` stores; OpenAI-compatible servers echo `"model"`. | The raw body is scrubbed too; test over four error shapes and a success; mutation caught. This reverses the earlier lane choice to leave the raw body untouched (§6, D11). |
| 3 | scripts | `airgap_check` passed a base URL the module refuses (no scheme; plain http to an internal host or a 127.x address other than 127.0.0.1). | The check uses the module's rules; two plants (http to an internal host, no scheme) and one pass case (http to loopback); mutation caught. |
| 4 | tests | The one-slot check (wall ≥ 40 ms over two 20 ms calls) could pass with no slot limit on a slow host. | A second responder with a 300 ms call: the queued call must be held ≥ 500 ms; with the slot ignored it reads ~300 ms. |
| 5 | tests | The responder's `autoscoring` profile was never exercised. | Live selftest: Call B gets the scripted tool call under the label, Call A one verbatim sentence item, an unknown code prose, every call under capability `autoscoring`; three mutations caught. |
| 6 | tests | A valid CA bundle was never shown to reach the https handler. | Test: the opener's only `HTTPSHandler` carries the client's context, beside the empty `ProxyHandler`; mutation caught. (It uses the host's system bundle as the stand-in and skips if the host has none.) |
| 7 | tests | The launcher's success path never ran (both clients wired, the banner). | Subprocess test: `/api/health` names the label for both clients; the banner prints label and host; neither carries the name or the key; two mutations caught. |
| 8 | tests | The timeout refusal had no test. | Test over `0`, `-5`, `ten`; mutation caught. |
| 9 | tests | `index_service._provider` for the new client had no test. | Test; mutation caught. |
| 10 | tests | `assertNotIn(NAME, json.dumps(c.usage))` could never fail (fixed integer keys), and one `assertNotIn(NAME, out)` was on a host-only text. | Both removed; the name is asserted absent where it could appear (raw body, error, banner, health). |

Co-edited hunks, quoted by their anchors:
- `scripts/airgap_check.py`: the Auto-scoring block from `# Auto-scoring` through `rep.add("MODULE_AUTOSCORING"`,
  reshaped to call `autoscoring_egress_problems(env, internal)`; the new constants and helpers right after
  `check_modules`' last line, before `def check_telemetry(env, rep):`. AI CAM's block is untouched.
- `scripts/e2e_airgap_check.py`: plants after `({"AUTOSCORING_LLM": "anthropic"}, set(), "MODULE_AUTOSCORING"),`;
  pass cases directly after `check("AI CAM's anthropic provider pointed (ANTHROPIC_BASE_URL) at a declared internal
  host passes", …)` and before `rep = AC.run({"CAM_LLM_EGRESS_ALLOWED_HOSTS": "localhost,llm.bank.internal"}, …)`;
  the launcher plants after the AI CAM loop's `os.unlink(_t.name)`, before `rc, out = cli([...])`. AI CAM's plants are
  untouched; the CLI count `failed == 2` holds.
- `scripts/ai_bom.py`: one entry appended before `return labels` in `model_labels()`.
- `docs/DEPLOYMENT-AIR-GAPPED.md`: the `| Auto-scoring module |` row; the §2 bullet that read "Auto-scoring stays
  `fixture` until its adapter lands"; one line at the end of §3, before `## 4. Offline build: packages and images`.
  The "GPU sizing" heading and the word "assumptions" are kept.
- `docs/FEATURE-COVERAGE.md`: only the clause "Auto-scoring has no OpenAI-compatible adapter yet".
- `docs/FOUR-PRODUCT-MERGE-PLAN.md`: the Auto-scoring row of the provider table (`:121`) and the step-3 bullet (`:156`).
- `config/perf/targets.json`: one new top-level `ai` key after `endpoints`; every other key byte-identical.

## 6. Decisions taken

The brief's conservative defaults 1–19 apply as written; those that needed a concrete choice:

- **D1. Opt-in.** Without `--ai` nothing changes: `evaluate()` is untouched (the golden proves it), the report's key
  list is the cut's, and the classic run path is the cut's code. A classic measured run without `--ai` was NOT re-made
  on this branch: the selftest's report-shape and golden checks carry that claim (§4).
- **D2. The responder is a fixture.** Deterministic content, labelled, loopback, OS-assigned port; jitter 0 as
  shipped.
- **D3. Overhead, not model time.** `AI_LATENCY` gates latency − modelled call. The bounds (3000 / 5000 ms) are borrowed
  from the classic classes, not measured (Q5).
- **D4. A fallback is never a sample**; a 200 that is not model-drafted fails `AI_MODEL_DRAFTED`.
- **D5. Concurrency within slots, calls within the timeout.** Refused in the targets, never discovered in a run.
- **D6. The AI lane's figures proof uses its own deals**, never `compute` (classic writes re-rate those), and reads
  STRICTLY: the risk, analysis, application, limit by-application and country-limit reads must each answer 200 (the
  harness's `figures_of_record` does not check statuses). The book-wide `countryLimits`, which classic writes may
  move, is compared per deal only when it alone moved, and the report says so.
- **D7. A fourth hook.** Beyond the brief's three (`_open`, `_wire_model`, `_missing_credentials`), the adapter adds
  `_no_tool_call_error` so its "no tool call" text names the label, not OpenRouter. The parent's text is unchanged.
- **D8. Egress.** Exact host match only (never a suffix, never a wildcard); checked at construction and before every
  call; no proxy; no redirect (a 3xx is an `HTTP 302: redirect refused` error, not retried); https off loopback; plain
  http allowed only to the literal names `localhost`, `127.0.0.1`, `::1` (not every 127.x address; Q2).
- **D9. No key is required.** A bearer only when `AUTOSCORING_LLM_API_KEY` is set. The key is never printed, never in
  health, never in an error.
- **D10. Per-call timeout 60 s** (`AUTOSCORING_LLM_TIMEOUT_SECONDS`, positive whole seconds), inside risk's 180 s read;
  retries inherited unchanged.
- **D11. The name is scrubbed from the error text AND the stored raw body** (changed after review finding 2; the first
  version scrubbed only the error). The request body still carries it, since the server needs it.
- **D12. Provider text.** Only the new client records `openai-compatible`; every existing client's rows keep
  `anthropic`, byte-identical (Q3). The provider is read from the innermost client, following `_inner` wrappers.
- **D13. External mode's key** comes from the `PERF_MODEL_API_KEY` environment variable only, never a flag (a flag
  lands in shell history and process lists); unset, the stack gets the placeholder `unused`.
- **D14. External mode's egress list** is loopback plus `--model-egress-host` when one is given; a loopback server needs
  none (changed after review finding 1).
- **D15. The responder imports the fixture wrapper lazily** from `modules/autoscoring/tests/helpers.py`; nothing in
  `modules/autoscoring` imports from `scripts/`.
- **D16. Outputs that are not byte-identical:** `airgap_check`'s `MODULE_AUTOSCORING` row text is unchanged on the
  shipped defaults ("off (fixture model, no research search)") and adds a new PASS text only on the adapter; the module's
  `--help` lists the new flag; `cps-run.sh` exports one more variable; the AI-BOM gains one entry (`sbom/` NOT
  regenerated, §9).
- **D17. A capability off at pre-flight is NOT RUN (exit 2), never enabled** (round 2, u5c-perf-docs-6; a deviation
  from the brief, which asks that it be enabled untimed and reported). `/config/api/governance/ai` only reads the
  resolved state; switching a capability on is an `AI_GOVERNANCE` master change (maker ≠ checker), a governance write
  the measured harness does not make. The private stack's fresh seed drafts all four. The brief's route is Q6.
- **D18. The shared parser now returns an error where it raised** (round 2, u5c-module-2). The fix is in
  `OpenRouterClient.complete_json`, so the OpenRouter client also gets a one-parameter error in place of an exception
  for a malformed reply; its other behaviour, and `test_openrouter.py`, are unchanged.
- **D19. The banner guard also covers `--openrouter`** (round 2, u5c-module-7): the same "assessment: none"
  contradiction existed there before this lane, and the one guard fixes both; only the adapter's case is tested.

## 7. What was cut, and what must follow

- **Tier 4, item 11 (`AI_AUTOSCORING`) is CUT.** It would add `POST /risk/api/risk/{ref}/model/suggest` as an AI class,
  reported only, with the shared Auto-scoring module on the adapter pointed at the responder's `autoscoring` profile.
  What it needs: the MODEL_DEFINITION and AUTOSCORING_MAP published as `e2e_autoscoring_answers` does (fixed keys, maker
  ≠ checker); a FRESH probe deal per sample carrying `fixtures/cps_probe.py`'s text (a repeated package the same day is
  a replay with no model call); the module started by the suite on an OS-assigned port with
  `AUTOSCORING_SERVICE_URL` pinned for risk-service; samples counted only where every answer reads `AUTOSCORING`. The
  responder's `autoscoring` profile, which it would use, is built and selftested now.
- **Not done in this lane, by the brief:** the container image's CMD and compose still offer only fixture / anthropic /
  none (Q1); no CI job runs the module's unit tests (Q4).
- **Seeder:** none; this lane writes no master type.
- **Follow-up: the shared `is_loopback`** (`scripts/airgap_check.py`) treats any name starting `127.` as loopback.
  Round 2 fixed it for the Auto-scoring rules only (`autoscoring_is_loopback`, u5c-module-5), as the integrator asked;
  `is_loopback` is wrong for `EGRESS_LLM` and `MODULE_AICAM` too, and for U4 lanes a / b's FILING / ESIGN checks once
  they merge. One shared literal-only rule should replace it, with a plant per check.
- **Follow-up: Q6** (a capability off at pre-flight, D17).
- **Fixed: the `--openrouter` banner** (D19, u5c-module-7): no vendor-key banner branch prints "assessment: none" on
  the adapter.
- **Clean-up:** the scratch worktree of the cut used to compare the module's test failures was removed.

## 8. Open questions for the owner

- **Q1. The container value.** Should the module image's CMD (`docker/Dockerfile.autoscoring:48`) and compose offer
  `openai-compatible`? No U5 lane edits either file. The default stays `fixture` either way.
- **Q2. Plain http.** Should plain http to an internal model host be allowed behind an explicit switch, or stay refused
  for any host but the three loopback names?
- **Q3. The legacy provider text.** Should `llm_call.provider` be corrected for the scripted fixture and the direct
  vendor clients? It would change the text of the module's existing ledger rows.
- **Q4. CI.** Should CI run the module's unit tests? No job does today (and 100 of them fail in an environment without
  the module's `frontend/` sources, §4).
- **Q5. The AI bounds.** What should the overhead bounds be, and should the shipped responder profile mirror a model
  class the bank names? Both are configuration in `config/perf/targets.json`.
- **Q6. A capability found off at pre-flight** (D17). Should the harness enable it, as a governed write by two named
  persons, and report that it did?

## 9. Proposed text for the files the integrator edits

**CLAUDE.md**, two bullets.

After "**The load suite gates degradation** (F7)":

> - **The load suite's AI lane measures what Helix adds around a model call** (U5c). `perf_load_suite.py --ai` points
>   the private stack at `scripts/perf_llm_responder.py`: deterministic, loopback-only, on an OS-assigned port, with a
>   stated SYNTHETIC latency profile — never a model. The run gates the overhead (latency − the modelled call) per AI
>   class from `config/perf/targets.json` `ai`, and requires every measured answer to be model-drafted (a fallback is
>   never a sample); the ledger must agree, and the AI deals' figures of record must be byte-identical (read strictly).
>   `--model-base-url` measures a real internal server instead: latency is reported only, and the label goes in the
>   report, never the model name. Without `--ai` the classic path, `evaluate()` (golden) and the report's keys, gate list
>   and `ai`-free `targets` copy are the cut's (selftest). GPU figures live in `docs/SIZING-AI.md`, Not stated until
>   measured.

After AI CAM's "**Module egress.**" sub-bullet:

> - **Auto-scoring's OpenAI-compatible lane is OFF as shipped** (U5c). `AUTOSCORING_LLM=openai-compatible`
>   (`cps-run.sh`) calls `AUTOSCORING_LLM_BASE_URL`, and only a host on `AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS` (loopback
>   by default, an exact match, checked at boot and before every call; no proxy, no redirect, https off loopback). The
>   label (`AUTOSCORING_LLM_MODEL_LABEL`) is what every artefact and CPS's snapshot carry; the server's model name goes
>   only in the request body and is scrubbed, as a token and by structure, from stored errors and failed raw bodies.
>   Airgap `MODULE_AUTOSCORING` judges the same rules. It runs through `modules/autoscoring/cps-run.sh` only; the
>   container image (`docker/Dockerfile.autoscoring`) still accepts fixture / anthropic / none, an owner follow-up
>   (U5c Q1).

**`sbom/`**: regenerate once after the merge (`python3 scripts/build_sbom.py --skip-maven`): `scripts/ai_bom.py`
gained the Auto-scoring adapter's label-only entry and (round 2) a `modulePrompts` list hashing the module's prompt
files. This lane committed no regeneration. For the air-gapped guide's SBOM table, the `sbom/helix-ai-bom.json` row
(which U5d rewrites) can add: "and the Auto-scoring module's prompt files (`modulePrompts`)".

**DEPLOYMENT-HA-DR.md**, **`requireGlobal`**, **`e2e_base_posture.py`**, the 1800 s timeout set: nothing from this lane
(no lock, no cache, no master, no seed, no new regression suite).

## 10. Round 2 — integration review

The integrator's review confirmed 16 findings (1 medium, 15 low). Each is fixed in its own commit or a tight group,
each test-type finding with a case that fails on the defect (mutation table below). `origin/product/base` was merged
twice (`2c92978`, then `c83f08d` for `d94c71d`, U3 lane d) before the final regression; the second merge brings Java,
so the tree was rebuilt clean (`mvn -DskipTests -Dmaven.compiler.release=21 clean package`) on a fresh `data/`.

| Finding | Change | Proof |
|---|---|---|
| u5c-module-1 (medium) | The brief's manual integration check was run and is recorded below. | Both outcomes below. |
| u5c-module-2 | A reply body that is not an object, tool arguments already an object or not an object, a content that is not text, a `choices` entry of the wrong shape and a non-numeric port: each is an `LLMResponse` error ("malformed reply: …", or "The base URL is not a URL." at construction), never a raise. The parser is shared with `OpenRouterClient` (D18). | `MalformedReplies` (6 cases). |
| u5c-module-3 | The name is scrubbed only as a whole token (`<the configured model>`), and a failed raw body by its structure: a top-level `model` equal to the name, the `error` value token-scrubbed. A label containing the name, or contained in it, is refused. | The common-name (`default`) and one-letter-name (`m`) tests; the contains-rule test. |
| u5c-module-4 | `none`, `unknown`, `scripted`, `scripted-fixture` are refused as labels. | `test_a_reserved_label_is_refused`. |
| u5c-module-5 | The Auto-scoring rules use `autoscoring_is_loopback` (literal-only loopback) at the call check and in both loops of `autoscoring_egress_problems`. The shared `is_loopback` is unchanged (follow-up, §7). | Three `e2e_airgap_check` plants on `127.evil.example`, plus a detail check naming the call. |
| u5c-module-6 | The moved-endpoint test uses a localhost-only list, moves the endpoint to a live server, and asserts the exact EGRESS_REFUSED text, no request seen, no retry. | Mutation: send before the check → FAIL. |
| u5c-module-7 | The `OPENROUTER_API_KEY` and `ANTHROPIC_API_KEY` banner branches and the no-client branch never print "assessment: none" on the adapter (D19). | The launcher test boots three times (no key, each vendor key). |
| u5c-module-8 | `DEPLOYMENT-AIR-GAPPED.md` (row and §2) and the module README say the adapter starts through `cps-run.sh` only; the image still accepts fixture / anthropic / none (Q1). | Docs. |
| u5c-module-9 | The AI-BOM's `modulePrompts` hashes the module's five prompt files with their version constants. | `e2e_airgap_check` modulePrompts check. |
| u5c-perf-docs-1 | §1's "reserved word" targets refusal removed (it was never in the code). | Docs. |
| u5c-perf-docs-2 | `--model-name` equal to, containing or contained in the label, or occurring in the targets text, is refused before boot; the post-run backstop prints NOT RUN and exits 2. | Three selftest cases. |
| u5c-perf-docs-3 | SIZING-AI §3 step 5 says to raise `ai.responder.slots` with the concurrency. | Docs. |
| u5c-perf-docs-4 | `--model-ca-bundle` reaches the stack as `HELIX_LLM_CA_BUNDLE` (absolute path); a file that is not readable, or the flag outside external mode, is refused before boot. | Two selftest cases. |
| u5c-perf-docs-5 | The loop's AI accounting is `record_ai_answer`, a pure function; the tautological clause is gone. | Selftest: a FALLBACK 200 is counted and never a sample. |
| u5c-perf-docs-6 | The brief's "enable, untimed" was not taken: a capability off at pre-flight stays NOT RUN, never enabled by the harness (D17, Q6). | D17. |
| u5c-perf-docs-7 | §9's CLAUDE.md text no longer claims a byte-identical run; it states the scrub and the `cps-run.sh`-only clause. | Docs. |

**Mutation table** (each broken on purpose, CAUGHT, restored):

| Finding | Mutation | Caught by |
|---|---|---|
| u5c-module-2 | delete the not-an-object body guard | `test_each_malformed_shape_is_an_exact_error` FAIL |
| u5c-module-2 | delete the catch-all wrapper | the same test ERROR (raises) |
| u5c-module-2 | stop reading `u.port` at construction | `test_a_non_numeric_port_is_refused_at_construction` FAIL |
| u5c-module-3 | restore the blind `str.replace` | the common-name and one-letter-name tests FAIL |
| u5c-module-3 | drop the label-contains-name rule | the contains-rule test FAIL |
| u5c-module-4 | drop the reserved-label check | `test_a_reserved_label_is_refused` FAIL |
| u5c-module-7 | drop the guard on the `ANTHROPIC_API_KEY` branch | launcher test FAIL (that boot) |
| u5c-module-6 | send through the parent before the per-call check | the moved-endpoint test FAIL |
| u5c-module-5 | `is_loopback` back at the call check | the "calls 127.evil.example …" check FAIL |
| u5c-module-5 | `is_loopback` back in the launcher-default loop | the launcher-default plant FAIL |
| u5c-module-5 | `is_loopback` back in the deployment-list loop | the `AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS` plant FAIL |
| u5c-module-9 | drop `modulePrompts` from `build()` | the module-prompt-file check FAIL |
| u5c-perf-docs-5 | count a FALLBACK as a sample | the `record_ai_answer` FALLBACK case FAIL |
| u5c-perf-docs-4 | drop `HELIX_LLM_CA_BUNDLE` from `external_llm_env` | the CA-bundle case FAIL |
| u5c-perf-docs-4 | drop the readable-file refusal | the unreadable-bundle case FAIL |
| u5c-perf-docs-2 | drop the `--model-name` check | the three name cases FAIL |

**The manual integration check** (u5c-module-1; the shared stack, no regression running). The responder ran with
`--profile autoscoring --ttft-ms 20 --tokens-per-second 2000` on loopback; the module was restarted on
`AUTOSCORING_LLM=openai-compatible`, base URL the responder, a served model name and the label `local-perf-a` (health
showed the label for both clients, never the name).
- On the adapter: `e2e_autoscoring_answers` took branch ONLINE-LIVE (`client=local-perf-a callsAModel=True`):
  **129 passed, 0 failed**; the responder counted 20 calls under `autoscoring`.
- Back on the fixture: branch ONLINE-FIXTURE (`client=scripted-fixture callsAModel=False`): **143 passed, 0 failed**.

**Counts** (branch head, merged base): full regression **261 suites, 21,220 passed, 0 failed**
(`regression-reports/20261225T144312.md`); against the base's 21,200 only `e2e_airgap_check` differs (84 → 104, this
lane's plants). `e2e_airgap_check` 104 / 0; `airgap_check` 23 checks / 0 failed; perf selftest 0 failed; module
`test_openai_compatible` + `test_openrouter` OK; the module's full suite 1630 tests with the same 18 failures + 82
errors as the cut, by name; static guards OK (migration parity, HTTP timeouts and inventory, pinned supply chain
14 files, masters catalogue 96 seeded, client content 0 hits, commit-message deny check no hit).
