# Fast build, week U5, lane c: brief

Read the U5 common brief (`docs/handoff/u5-brief-common.md`) first. Its rules bind this lane, and so do the rules it carries forward from `docs/handoff/u3-brief-common.md`. Where this brief and the common brief differ, the common brief wins; record the difference in your handoff §6.

**Lane c: sizing including the AI paths.** Today the load suite measures only deterministic endpoints, the GPU guidance is stated assumptions, and the Auto-scoring module can reach a model only by calling a vendor directly. The lane covers:
- **An AI lane for the load suite** (Theme S2 / F7). The run is opt-in (`perf_load_suite.py --ai`). It boots the same private stack, this time on `HELIX_LLM_PROVIDER=openai` and pointed at a new **deterministic local responder**. The responder is an OpenAI-compatible server on an OS-assigned loopback port with a stated latency profile. It needs no GPU and is never a model. Beside the classic virtual users, the run drives the model-backed endpoints and gates what Helix adds around a model call of known duration. It also proves that every measured answer was model-drafted (never a silent fallback) and that no figure of record moved.
- **A GPU measurement note**, `docs/SIZING-AI.md`. It says what to measure on the bank's hardware and how. Every table cell reads **Not stated** until a measurement fills it. No number is invented.
- **An OpenAI-compatible adapter for the Auto-scoring module** (`modules/autoscoring`). It is a provider lane that calls an OpenAI-compatible chat endpoint on an approved host only, behind its own egress allow-list. It answers with verified citations exactly as the fixture does today. It is **OFF as shipped**: the default stays `fixture`.

**Nothing of record moves.**
- No Java service, helix-common file, migration, master, seed, route or screen changes.
- With no `--ai` flag the load suite runs, gates and reports as at the cut: the same gate list, the same report keys, and a `targets` copy with no `ai` key (the measured values vary run to run, as they always have). `evaluate()` stays byte-identical to the vendored cut golden.
- With the module's default `fixture` client, every module path, every `llm_call` row and every test is unchanged.

**Branch, block, handoff.**
- **Branch:** `claude/ubi-u5-c-ai-sizing`, cut at `<cut>`.
- **Services:** `modules/autoscoring` (Python, stdlib only), `scripts`, `config/perf`, `docs`. No Java, no helix-common, no frontend.
- **Migrations:** the U5 c block is 600–609 on every service (decision `V99.8.600`–`609`, origination `V106.600`–`609`, counterparty `V109.600`–`609`, portfolio `V1.600`–`609`, config `V2.600`–`609`, risk `V109.600`–`609`, workflow `V1.600`–`609`, limit `V2.600`–`609`). **The lane uses none.** The module has no Flyway.
- **Seeder:** none. Config `@Order(58)` is this lane's and stays unused.
- **Suites:**
  - `python3 scripts/perf_load_suite.py --selftest`, which CI runs (`deploy-perf-static`, `.github/workflows/ci.yml:31-41`, the step at `:38-39`);
  - the module's unit tests, `python3 -m unittest discover -s tests -t .` from `modules/autoscoring` (`modules/autoscoring/README.md:76`), including a new `tests/test_openai_compatible.py`;
  - `e2e_airgap_check`, extended (regression, `scripts/run_regression.py:289`);
  - one measured `perf_load_suite.py --ai` reference run, which is not a regression suite (CLAUDE.md, Theme S2).
- **Regression registration:** none. No new `run_regression.py` entry; `e2e_lifecycle_rekyc` stays LAST (`:338`, guard `:384-385`).
- **Handoff:** `docs/handoff/u5-lane-c.md`. The measured report goes in `docs/handoff/u5-lane-c-perf/`.
- **Dependencies:** none on any lane.

## What this lane builds on

Anchors were measured on `product/base` at `cd91fc72`. Re-check each one verbatim at `<cut>`; where a line moved, the quoted text is the anchor.

- **The load suite** (`scripts/perf_load_suite.py`).
  - Constants: `TARGETS` `:55`, `CONTRACT = "helix.perf.targets/1"` `:56`, `RESERVED` (8080–8093, 8101–8110, 5173) `:57`, `JVM_FLAGS` `:58`, `SERVICES` `:62` (nine entries with the gateway; no copilot), `PRINCIPALS` `:64-71`.
  - Pure parts:
    - `percentile` `:76` (nearest rank);
    - `validate_targets` `:87-160`. It does NOT refuse unknown top-level keys today; the degradation block's own key check is `:143-159`.
    - `refuse_reserved` `:163`;
    - `evaluate` `:170-206` (LATENCY per class × percentile × level, NO_5XX, NO_UNEXPECTED_STATUS, CORRECTNESS_UNDER_LOAD, then DEGRADATION when the block is present);
    - `degradation` `:209`, `connection_errors` `:222`, `endpoint_percentiles` `:227`;
    - `CUT_GOLDEN` `:236` and `cut_golden` `:243`. Six vendored cases in `scripts/fixtures/perf_evaluate_cut_golden.json`, contract `helix.perf.evaluate-golden/1`.
    - `load_targets` `:286`.
  - `selftest` `:293`:
    - `:316-319` asserts the shipped classes are EXACTLY `INTERACTIVE_READ` 2000 / `TRANSACTION_WRITE` 3000 / `HEAVY_COMPUTE` 5000 at p90 / p95;
    - `:405-408` pins the gate sequence with no degradation block;
    - `:409-415` requires `evaluate()` to be byte-identical to every golden case.
  - `run` `:448`:
    - `PerfStack(H.Stack)` `:466-481` re-checks reserved ports and uses its own JVM flags;
    - PostgreSQL `:483`; `env` `:485` sets only `HELIX_DB*` and no LLM variable; the stack `:486`;
    - untimed fixtures `:497-504`: `peak` counterparties, `compute` rated deals, `scratch` unrated deals;
    - `snapshot()` `:506-518` reads the rating (finalGrade / modelGrade / pd / lgd / ead), capital (rwa / capitalRequired) and pricing (recommendedRate / raroc / expectedLoss / hurdleRaroc) of the compute deals;
    - `request_for` `:522-538` uses compute deals for `INTERACTIVE_READ` and `HEAVY_COMPUTE`, so the classic `rate` / `capital` / `pricing` POSTs re-rate the compute deals under load;
    - `level` `:540-576`; levels `:578-580`; the gates `:588`; the report `:594-619`; `write_report` `:627`; `main` `:675` (`--selftest`, `--out`, `--targets`).
  - The shipped targets (`config/perf/targets.json`, 25 lines) hold:
    - three classes, percentiles `[90, 95]`;
    - degradation `{95, 2.0, 50}`;
    - nominal 4 VUs and peak 12 VUs, 60 s each;
    - eight endpoints.
  - The last measured run (`docs/handoff/w4-lane-f-perf/report.md`) is the shape a committed reference report takes.
- **The harness** (`scripts/_ai_safety_harness.py`, DO NOT EDIT; wrap it).
  - `SERVICE_JARS` `:39-46` includes `copilot`; `URL_ENV` `:48-53` includes `AUTOSCORING_SERVICE_URL`.
  - `Stack.__init__(services, llm_env, label, per_service_env=None)` `:171`.
  - `_env` `:185-195` strips every `HELIX_*` and `*_SERVICE_URL` from the parent environment, sets `HELIX_LLM_CONFIG` to `config/llm.yml`, then applies `llm_env` and `per_service_env[svc]`. So the AI lane's LLM variables go in the dict passed at `:485`, and a per-service URL override wins over `URL_ENV`.
  - `free_port` `:76`, `call` `:99`, `canon` `:149`, `wait_health` `:154`.
  - `capability_of` `:257-268`: the `capability=` marker, else "Helix Copilot" means `copilot` and "section of a wholesale-credit proposal" means `commentary`.
  - `read_body` `:271` (Content-Length or chunked; Spring's client factories send both). `DIRECTIVE_HINT` `:253`.
  - `make_counterparty` `:532`, `make_deal` `:543` (rated: spread confirmed, rated + confirmed, capital, pricing).
  - `figures_of_record` `:567` covers rating (finalGrade, modelGrade, pd, lgd, ead, overridden, confirmed, pdPackCode, pdPackVersion), pricing, capital, the spread with its meta, and the limits when limit-service is booted.
    - It does NOT check HTTP statuses (`_, rs = call(...)`, then `rs = rs or {}`), so a failed read compares equal to another failed read. It also reads the book-wide `countryLimits`, which the classic writes can move.
  - `usage_rows` `:628`, `usage_summary` `:633`.
- **The model boundary the services use.**
  - `config/llm.yml`: provider `:46`, base-url `:52`, model-label `:67`, `timeout-ms` default 20000 `:70`, `max-tokens` 1024 `:71`, egress allowed-hosts default `localhost,127.0.0.1,::1` `:125`.
  - `HttpLlmClient.java:336-356`: the openai provider posts `{base-url}/chat/completions`, non-streaming. It sends `model` only when one is configured (`:338-340`), plus `messages`, `max_tokens`, `temperature`, and a bearer only when a key is set. The answer's own `model` field becomes the result's model (`:437`).
  - The ledger `LlmUsage.java` carries per call `latencyMs` `:55`, `promptTokens` / `completionTokens` `:49-50`, `outcome` `:67`, `modelCall` `:78`, `modelLabel` `:87`, `occurredAt` `:101`.
  - `GET /api/llm/usage?capability=` returns every row of the capability, newest first, uncapped (`LlmUsageController.java:31-38`).
- **The model-backed endpoints and their own drafted flags.**
  - RAG: `POST /risk/api/risk/{ref}/rag` (`AdvisoryController.java:43-47`, actor default `risk.analyst`). Capability `rag-narrative` (`AdvisoryRiskService.java:321`, `:330`); flag `RagAssessment.llmDrafted` (`RagAssessment.java:70`).
  - Commentary: `POST /decision/api/commentary/applications/{ref}/draft {"section":"financial_commentary"}` (`CommentaryController.java:52-56`). Capability `commentary` (`CommentaryService.java:330`); it can abstain with no call (`:188`). Flag `ProposalCommentary.llmDrafted` (`ProposalCommentary.java:77`).
  - Translation: `POST /origination/api/doc-intel/translate {"text","targetLanguage"}` (`DocIntelligenceController.java:73-77`). Capability `translation` (`DocIntelligenceService.java:517`, `:530`). There is no call when the source language equals the target (`:1091` onward). Flag `TranslateResponse.llmDrafted` (`DocIntelDtos.java:44-47`).
  - Copilot: `POST /copilot/api/copilot/ask {"question","reference"}` (`CopilotController.java:30-34`). Capability `copilot` (`CopilotService.java:312`); flag `CopilotAnswer.llmDrafted` (`copilot Dtos.java:44`).
  - How `e2e_llm` drives each one on a mock provider: translate `:912-914` (an English sentence to `fr`), rag `:983` (`risk.analyst`), commentary `:1469` and copilot `:1477` (`analyst.user`).
  - Gateway routes:
    - risk `-long` (300 s) `gateway-service/src/main/resources/application.yml:95-102`;
    - origination `-long` (600 s) `:78-85`;
    - decision `-long` (900 s) `:115-122`;
    - the copilot route (300 s) `:144-152`;
    - the default response timeout 120 s `:19`.
- **Existing synthetic providers.**
  - `scripts/llm_synthetic_provider.py` (121 lines) serves `e2e_llm`'s mock content and the Theme C safety shapes for cassette recording. It binds 127.0.0.1 on a port the operator picks.
  - `e2e_llm.MockLLMHandler` `:272` and `_mock_content` `:215-250`.
  - Neither has a latency profile, a slot model or stats, and this lane leaves both as they are.
- **The Auto-scoring module.**
  - `assessment/llm.py` (541 lines):
    - `LLMClient.calls_a_model` `:44-51`. Its comment says `llm_call.provider` is recorded as "anthropic" for every non-"none" client.
    - `ScriptedClient` `:59-105`; `GroundedScriptedClient` `:121-173` (Call A answered at sentence level, Call B citations resolved by quote, `calls_a_model = False`); `_is_extraction_schema` `:176`; `sentence_items` `:185`; `ground_citations` `:203`.
    - `AnthropicClient` `:245-383`: `RETRY_STATUS` / `MAX_ATTEMPTS` / `BACKOFF_SECONDS` `:260-262`. `_post` `:352-383` opens with `urllib.request.urlopen` (`:362`), which follows redirects and honours the proxy environment.
    - `OpenRouterClient(AnthropicClient)` `:386-534`: a fixed public `ENDPOINT` `:411`; `__init__` `:416-430` refuses an empty model id; `_headers` `:432-434`.
    - `complete_json` `:436-534`. It refuses a missing key `:437-440`, builds the body with `"model": self.model_id` `:441-456`, then parses: OpenAI usage names `:468-472`, an error object inside a 200 `:477-483`, no choices `:484-488`, `finish_reason` length `:492-496`, `tool_calls[0].function.arguments` `:498-511`, and a JSON-content fallback `:518-529`. Every `LLMResponse` carries `self.model_id`, and so does the prose error `:530-534`.
    - The module-level default model literal `:27`, the help texts of `api/__main__.py:83-85` / `:90-94` and the error example `:418-422` hold vendor model identifiers. Never quote or copy them.
  - `api/__main__.py` (376 lines):
    - flags `--fixture-llm` `:75`, `--anthropic` `:79`, `--model` `:83`, `--openrouter` `:86`, `--openrouter-model` `:90`, `--cps-embedded` `:109`, `--allowed-hosts` `:115` (inbound Host names, not egress);
    - the one-assessment-client rule `:146-153`; the fixture wiring `:242-268`; anthropic `:270-286`; the key hints `:287-302`; openrouter `:304-316`.
  - `api/server.py`: `/api/health` reports `assessment_client` as the client's `model_id` (`:322`) and `assessment_calls_a_model`.
  - `api/cps_service.py`: `_Observed` keeps the inner client's `model_id` (`:106`); the answers reply carries `assessment_client` (`:290`), `client_calls_a_model` and `model_called`.
  - `api/index_service.py:42-45` `_provider` maps Anthropic to `anthropic`, OpenRouter to `openrouter`, and anything else to the lower-cased class name.
  - `api/assessment_service.py:117-123` inserts every `llm_call` with `"provider": "anthropic"` hard-coded.
  - `assessment/orchestrator.py:80-85` `DEFAULT_CONCURRENCY = 10` (one call per parameter; 63 on the SME model). Extraction fans out at `api/extraction_service.py:181-185`.
  - `requirements.txt`: no third-party package. The floor is Python 3.8 and 3.11.15 is the verified version, so no `match` and no `X | Y` annotations.
  - `cps-run.sh` (223 lines):
    - the environment doc `:18-36`, with `AUTOSCORING_LLM` at `:28-30` and `AUTOSCORING_MODEL` at `:31`;
    - `LLM="${AUTOSCORING_LLM:-fixture}"` `:50`, `SEARCH=...` `:51`;
    - `check_port` `:63-68`; the `case "$LLM"` `:124-131` (fixture / anthropic / none, else `die`); `exec nohup` `:145`.
  - `tests/test_openrouter.py`: a local `ThreadingHTTPServer` on port 0 (`:67-80`), a subclass overriding `ENDPOINT` (`:82-87`), `tool_reply` `:52-63`, 20 tests.
  - `tests/test_cps_answers.py:35`, `:78` (the CPS answers flow on `GroundedScriptedClient`, answers equal `cps_probe.EXPECTED`, every citation quote-verified).
  - The image CMD (`docker/Dockerfile.autoscoring:48`) has its own copy of the `AUTOSCORING_LLM` case (fixture / anthropic / none). Its health probe already opens with `ProxyHandler({})` (`:45`).
  - Compose pins `AUTOSCORING_LLM: fixture` (`docker-compose.yml:354-357`).
  - Risk reads the whole answers call for 180 s (`risk-service/src/main/resources/application.yml:75-82`). It stores the reply's `assessment_client`, `client_calls_a_model`, `model_called` and `replayed` (`AutoscoringAnswerService.java:265-268`).
- **Air-gap posture.**
  - `scripts/airgap_check.py`:
    - AI CAM's egress precedent `:299-333`: `CAM_RUN_SH`, the `CAM_EGRESS_DEFAULT` regex `:303`, and `cam_egress_problems`, which judges the launcher default and the deployment list;
    - `check_modules` `:336`; the Auto-scoring block `:396-404` FAILs any `AUTOSCORING_LLM` but `fixture` / `none` ("calls a model vendor directly").
  - `scripts/e2e_airgap_check.py`:
    - check ids `:74-78`;
    - planted failures from `:85`, including `{"AUTOSCORING_LLM": "anthropic"}` → `MODULE_AUTOSCORING` `:122`;
    - internal-host passes `:128-144`;
    - the AI CAM `cps-run.sh` default plants in a temporary copy `:145-162`;
    - the CLI count `:164-165` (`failed == 2`);
    - AI-BOM asserts `:243-262` (every model entry has `label`);
    - the guide needles `:323-328` ("GPU sizing", "assumptions", "HELIX_LLM_EGRESS_ALLOWED_HOSTS", …).
  - `docs/DEPLOYMENT-AIR-GAPPED.md`:
    - the posture table `:15-37`, with the Auto-scoring row `:33`;
    - §2 `:41-66`, whose module bullet `:61-63` says "Auto-scoring stays `fixture` until its adapter lands";
    - §3 GPU sizing `:69-107`;
    - §4 `:108`.
  - `docs/FEATURE-COVERAGE.md:39` ("Auto-scoring has no OpenAI-compatible adapter yet").
  - `docs/FOUR-PRODUCT-MERGE-PLAN.md:121` (the module's model row) and `:156` (step 3, "an OpenAI-compatible client in `assessment/llm.py`").
  - `scripts/ai_bom.py:82-88` `model_labels()` lists models by LABEL only.
  - The HTTP-client guard and its inventory do not cover the Python modules or the scripts (`docs/HTTP-CLIENT-INVENTORY.md:322`).
- **CLAUDE.md anchors** (the integrator's file): "`scripts/perf_load_suite.py` is a reference measurement, not a regression suite" `:1217`; "The load suite gates degradation" `:1244`; AI CAM's "Module egress" sub-bullet `:568-570`.

## Priority and cut lines

- **Tier 1 (must): items 1–4, the AI lane on the deterministic responder.** Items 1 and 3 ship together. A targets file with an `ai` block that nothing runs is harmless, but the run must never measure the AI lane without the responder's stats and the drafted check (item 3's gates).
- **Tier 2: items 5–8, the Auto-scoring adapter. ONE unit: all four ship, or none does.**
  - The switch (a launcher value `openai-compatible`) never ships without its safety net: the module's egress allow-list, the airgap judgement and its plants.
  - If item 8 cannot land, items 5–7 are cut whole, and item 6's launcher value is never committed.
  - The default stays `fixture` either way.
- **Tier 3: items 9–10.** The `docs/SIZING-AI.md` note, the pointer from the air-gapped guide, and the suite's external-model mode.
  - If item 10 is cut, the note describes the manual ledger method instead.
- **Tier 4 (cut first): item 11, an Auto-scoring class in the AI lane** (`/model/suggest` through a privately booted module on the adapter). It needs Tier 2.

No tier turns anything ON. The shipped load-suite run, the module's default client and every container default are unchanged.

## Items

### Tier 1: the AI lane

**1. The deterministic responder, `scripts/perf_llm_responder.py` (new).**
- **What it is.** A measurement fixture, never a model. It uses the standard library only (`ThreadingHTTPServer`). It binds `127.0.0.1` only: any other bind address is refused. The port is OS-assigned by default (`--port 0`), and an explicit port is checked against the same RESERVED set as the suite (8080–8093, 8101–8110, 5173). The server is usable in process (`start(profile) -> (server, port)`) and from the CLI.
- **Routes.**
  - `POST /chat/completions` and `POST /v1/chat/completions` answer non-streaming chat completions.
  - `GET /stats` reports calls per capability, held-time percentiles (queue plus service), prompt-character percentiles and refusals.
  - `POST /stats/reset` clears the stats.
  - A request body is read with the harness's `read_body` (chunked or Content-Length; import it, do not copy or edit the harness).
- **Latency profile** (a SYNTHETIC profile, labelled so in every output; not a measurement of any model or hardware).
  - The service time is `ttftMs + completionTokens[cap] × 1000 / tokensPerSecond`.
  - `completionTokens` is per capability, with a `default`. The capability is read with the harness's `capability_of`.
  - The answer's length is `min(completionTokens[cap], max_tokens)`.
  - `slots` concurrent sequences are served at once; further requests wait FIFO, and the wait counts in the held time.
  - `jitterPct` with a `seed` is allowed on the CLI for a manual run, and is 0 in every gated run (item 2).
- **Content** (profile `prose`).
  - The body is a fixed lead sentence naming it a load-suite responder answer, not a model's output, followed by filler words from a closed word list, as many as the completion length.
  - Deterministic: the same capability and length give the same bytes.
  - The content carries no digit, no URL, no `ABSTAIN(`, and nothing `DIRECTIVE_HINT` (`_ai_safety_harness.py:253`) matches, so neither the answer screen nor a grounding check can withhold it. That regex has no word boundaries (`approve|ignore|grade|role|kyc|send |waive|status|instruction`), so the closed word list is checked for SUBSTRINGS: "upgrade", "parole", "statusquo" are all refused.
  - The answer: `model` is the label (`perf-responder` by default, `--label`), `finish_reason` is `stop`, and `usage.prompt_tokens = ceil(prompt characters / 4)` and `completion_tokens` = words. The report states that this is an estimate, not a tokenizer's count.
- **Refusals** (400, one plain sentence, counted in stats):
  - `stream: true` ("streaming is not served");
  - a `tools` request in profile `prose`;
  - no user message.
- **Profile `autoscoring`** (Tier 2, item 7). It answers Call A and Call B in the OpenAI tool-call shape (`tool_calls[0].function.arguments` as a JSON string, `finish_reason` `tool_calls`, as `test_openrouter.tool_reply` `:52-63`).
  - The answer is computed by the module's own `GroundedScriptedClient` over the request's `tools[0].function.parameters` schema and the system and user messages, imported lazily from `modules/autoscoring` only in this profile.
  - It is built exactly as the module's fixture wiring builds it (`api/__main__.py:255-256`): `GroundedScriptedClient(acme_case.MODEL_RESPONSES, model_id="scripted-fixture")`, with `MODEL_RESPONSES` from `modules/autoscoring/fixtures/acme_case.py:163`. Without those responses it has nothing to answer.
  - **One implementation, in the module.** The tool-reply wrapper (scripted client → OpenAI tool-call body) lives in `modules/autoscoring/tests/helpers.py`, and the responder imports it lazily from there. Never the other way round: the module's tests must not import from `scripts/` (the module ships and is tested on its own, Python 3.8, stdlib).
  - A code the fixture has no answer for gets a 200 with prose and no tool call. The client then reports its usual "no tool call" error, and CPS falls back to BUILT_IN with a coded reason.
- **Never** a vendor model identifier, a key, or a header echo in any answer or stat.

**2. The targets: an optional `ai` block in `config/perf/targets.json`, validated.**
- The top-level `classes`, `percentiles`, `degradation`, `load` and `endpoints` stay byte-identical, so the `:316-319` check holds unchanged.
- The new block:
  - `note` — synthetic profile, not a claim.
  - `responder`: `{ttftMs, tokensPerSecond, completionTokens: {default, <capability>…}, slots, label}`.
  - `llmTimeoutMs` (20000, the `config/llm.yml:70` default).
  - `classes`: `AI_DRAFT` (overheadBoundMs 3000, borrowed from `TRANSACTION_WRITE`; each call writes an advisory row and its audit) and `AI_COPILOT` (overheadBoundMs 5000, borrowed from `HEAVY_COMPUTE`; a read fan-out).
  - `endpoints`, each `{key, class, method, path, capability, drafted, actor, body?}`:
    - `rag` — POST `/risk/api/risk/{ref}/rag`, `rag-narrative`, `risk.analyst`;
    - `commentary` — POST `/decision/api/commentary/applications/{ref}/draft`, body `{"section":"financial_commentary"}`, `commentary`, `analyst.user`;
    - `translate` — POST `/origination/api/doc-intel/translate`, `e2e_llm`'s English sentence to `fr`, `translation`, `analyst.user`;
    - `copilot` — POST `/copilot/api/copilot/ask`, `{"question":"What's the rating and PD?","reference":"{ref}"}`, `copilot`, `analyst.user`.
    - `drafted` is the response key that states model drafting (`llmDrafted` on all four).
    - `{ref}` is substituted in the path AND in every string value of the body (the copilot body's `reference`), with the AI deal's reference.
  - `load`: nominal 2, peak 6 AI virtual users, inside the classic level windows.
  - `services`: `["copilot"]`, booted only by `--ai`.
- **The ONE validator.** `validate_targets` gains `_validate_ai(t["ai"])`, run only when the key is present. The call goes directly BEFORE its `return out` (`:160`), as `out.extend(_validate_ai(t["ai"]))` under `if "ai" in t:`; the function itself is defined after `validate_targets` ends and before `def refuse_reserved` (`:163`). It refuses, naming the key:
  - an unknown key (in the block, `responder`, a class or an endpoint);
  - a non-positive `tokensPerSecond`, `slots` or completion length;
  - a completion length above 1024 (`config/llm.yml:71`);
  - a `jitterPct` other than 0;
  - a modelled service time not at least 1000 ms under `llmTimeoutMs`. A slower call would time out into the deterministic fallback.
  - `load.peak.concurrency` above `responder.slots`. Responder queueing would be charged to Helix.
  - peak below nominal;
  - an AI class name equal to a top-level class;
  - an endpoint key equal to any other endpoint key;
  - an endpoint class not in `ai.classes`; a class with no endpoint;
  - a method other than GET / POST, or a path not starting with `/`;
  - a blank `capability` or `drafted`;
  - a `services` entry outside `{"copilot"}` (Tier 4 adds `"autoscoring"`).
- **Byte-identical where it counts.** `validate_targets(t)` on a document without `ai` returns exactly what it returns today (the selftest compares it on the shipped file with the block stripped).

**3. The AI lane in `scripts/perf_load_suite.py` (`--ai`).**
- **NOT RUN (exit 2)** with `--ai` when:
  - the targets have no `ai` block;
  - a listed service's jar is missing;
  - the responder cannot start.
- **Setup:**
  - Start the responder in process on `127.0.0.1:0` with the block's profile, then call `refuse_reserved` on its port.
  - The stack env (`:485`) gains `HELIX_LLM_PROVIDER=openai`, `HELIX_LLM_BASE_URL=http://127.0.0.1:<port>`, `HELIX_LLM_API_KEY=unused`, `HELIX_LLM_MODEL_LABEL=<label>` and `HELIX_LLM_TIMEOUT_MS=<llmTimeoutMs>`.
  - `HELIX_LLM_MODEL` stays empty. The boundary accepts that on the openai lane: `openAi()` omits the key when the model is blank (`HttpLlmClient.java:338-340`), nothing else in `HttpLlmClient` requires one (`:128` only logs whether a default model is configured), and `capability-models` ships empty (`config/llm.yml:109`). It is never a vendor identifier.
  - The egress default already lists `127.0.0.1` (`config/llm.yml:125`), so nothing is added to it.
  - `SERVICES + ai.services` are booted. `e2e_llm`'s private stack drafts all four capabilities with no enabling step (`scripts/e2e_llm.py:1822-1831` sets only the LLM env), so none is expected to be off. If the pre-flight shows one is, enable it untimed through the AI governance API (`/config/api/governance/ai`, the path `AiGovernanceClient.enforce` names, `helix-common/.../governance/AiGovernanceClient.java:94-101`) and say so in the report. Never edit a seed for it.
- **Fixtures (untimed).**
  - `ai_deals`: `ai.load.peak.concurrency` rated deals made with `H.make_deal`, separate from `compute`. The classic `HEAVY_COMPUTE` POSTs re-rate the compute deals (`:522-538`), which moves `confirmed` in `H.figures_of_record`, so the AI lane never compares on them.
  - A pre-flight: one call to each AI endpoint must answer 200 with `drafted` true. Otherwise the run is NOT RUN (exit 2), naming the endpoint and the answer's flag. Then `POST /stats/reset`, and `before_ai = {ref: H.figures_of_record(stack, ref)}` for every AI deal.
- **The levels.**
  - Within each classic level window (same start, warm-up and stop), `ai.load.<level>.concurrency` extra threads loop over the AI endpoints. Each thread shuffles them with `random.Random(10_000 + vu)` and uses deal `ai_deals[vu % n]`.
  - A 200 whose `drafted` is true is a sample:
    - its latency;
    - its **overhead** = latency − the modelled service time of its endpoint's capability (`overheadMs`).
  - A 200 whose `drafted` is false is a FALLBACK. It is counted, never a sample.
  - Statuses and errors are kept apart from the classic ones.
  - The classic samples, statuses and `evaluate(targets, levels, correctness)` call are unchanged (the classic classes are gated under the mixed load; that is the sizing claim).
- **The gates.** A new pure function, `ai_gates(ai, ai_levels, ledger, responder_stats, figures_ok)`, is appended after `evaluate`'s list. It never alters that list.
  - `AI_LATENCY` per AI class × percentile × level: the overhead percentile ≤ `overheadBoundMs`. A class with no sample fails; it never passes on nothing.
  - `AI_MODEL_DRAFTED` per level: zero fallbacks, and every AI endpoint has at least one sample.
  - `AI_NO_5XX` / `AI_NO_UNEXPECTED_STATUS` per level, the same rule as the classic gates (status 0 counted apart).
  - `AI_LEDGER` after the run, per capability, read from the service the endpoint's first path segment names (`H.usage_rows`, `:628`; `occurredAt` compared in UTC). Rows in `[run start, run end]` with `modelCall` true and outcome ANSWERED number ≥ the measured samples of that capability. No row in the window has outcome QUARANTINED, EGRESS_REFUSED or FAILED.
  - `AI_RESPONDER_HONEST` after the run:
    - the responder's calls per capability are ≥ the samples of endpoints declaring it, so a capability misread by `capability_of` fails;
    - its held-time p50 is ≥ the modelled time;
    - no overhead sample is below −5 ms.
  - `AI_FIGURES_UNCHANGED`: `H.figures_of_record` of every AI deal after == `before_ai`, byte for byte (`H.canon`). This is the advisory invariant for the measured paths; a failed read fails it, never compares as unchanged.
    - Because `figures_of_record` swallows statuses, the suite wraps it: before each snapshot it re-reads the same two sources on the stack's service ports, risk's `GET /api/risk/{ref}` (a 200 holding `rating`, `pricing` and `capital`) and origination's `GET /api/applications/{ref}/analysis` (a 200), and raises on anything else, as `snapshot()` (`:506-518`) does. A raised read is a failed gate.
    - The snapshot also records the application's status (origination `GET /api/applications/{ref}`, a 200). The AI deals are rated but never routed, booked or provisioned, so routing, exposure and ECL do not exist for them; the report and the handoff say so rather than claim those checks.
    - If the book-wide `countryLimits` moves under the classic writes (it is not per deal), compare the per-deal keys only and say so in the report and the handoff; never drop a per-deal key to make the gate pass.
  - **Reported, not gated:**
    - per AI endpoint p50 / p90 / p95 of latency and overhead;
    - the ledger's `latencyMs` percentiles per capability (the call as the boundary saw it);
    - the responder's held time;
    - AI peak over nominal;
    - token estimates.
- **The report.**
  - `report.json` gains an `ai` key: profile, gates, levels, ledger and responder summaries. `services` lists what was booted.
  - `report.md` gains:
    - an "AI lane" table (level · class · samples · fallbacks · p50 / p90 / p95 latency · p50 / p90 / p95 overhead · bound);
    - a responder line ("a synthetic profile: … — not a model, not a measurement of any hardware");
    - its gate rows in the same gate table.
  - `passed` is all gates, classic and AI.
  - **Without `--ai` the report keeps the cut's shape.** The run copies the whole targets document into `report.json` (`"targets": targets`, `:605`), so with the shipped `ai` block a plain run would gain an `ai` key there. Without `--ai`, that copy drops the `ai` key, and the report has exactly the cut's top-level keys and gate list. Its measured numbers still differ run to run, so "byte-identical" is never claimed for a measured report. The report builder is a pure function the selftest can call (item 4).

**4. The selftest additions (CI runs them).** Every existing check stays, unchanged in text and result. New checks:
- **The shipped targets.**
  - The shipped `ai` block is valid.
  - The block stripped, `validate_targets` gives the same answer as on the cut.
  - Each refusal in item 2 is named on a broken copy (one case per refusal).
- **Golden.** `evaluate()` stays byte-identical to every golden case, and so does the shipped targets with the `ai` block present.
- **The report's shape.** The report builder, given one fixed fake run, gives the same top-level keys, the same gate list and a `targets` copy without `ai` whether or not the targets carry the block (no `--ai`). With `--ai` it adds only the `ai` key.
- **`ai_gates` cases:**
  - overhead at the bound passes, 1 ms over fails;
  - a fallback fails `AI_MODEL_DRAFTED` and is not a sample;
  - an empty AI class fails;
  - a negative overhead below −5 ms fails `AI_RESPONDER_HONEST`;
  - a short ledger fails `AI_LEDGER`;
  - a QUARANTINED row in the window fails `AI_LEDGER`;
  - a moved figure fails `AI_FIGURES_UNCHANGED`;
  - an unreadable figures read fails it too.
- **The responder's pure parts:**
  - the modelled time;
  - deterministic content (same input, same bytes);
  - no digit, URL or `DIRECTIVE_HINT` word, over every capability and length up to 1024;
  - the token estimate;
  - the `max_tokens` cap;
  - every reserved port refused;
  - a non-loopback bind refused.
- **A live mini check, still with no stack.** Start the responder on `127.0.0.1:0` with `ttftMs 20` and `slots 1`:
  - a chat completion answers in the OpenAI shape with `model == label`;
  - its held time is ≥ 20 ms;
  - two concurrent requests are served one after the other (the second's held time ≥ 40 ms);
  - `stream: true` is 400;
  - a chunked body is read;
  - `/stats` counts all of it.
- **Bounds.** Keep the whole selftest under the CI job's 5-minute timeout (`ci.yml:33`); the live check should take well under a second.

### Tier 2: the Auto-scoring OpenAI-compatible adapter (OFF as shipped; items 5–8 are one unit)

**5. The client, `modules/autoscoring/assessment/llm.py`.**
- **Two byte-identical hooks** on the existing classes:
  - `AnthropicClient._open(request)`. The default is exactly `urllib.request.urlopen(request, timeout=self.timeout)`, and `_post` `:352-383` calls it in place of `urlopen` (`:362`).
  - `OpenRouterClient._wire_model()`. The default returns `self.model_id`, and the body at `:441-456` uses it.
  - A `_missing_credentials()` hook returning the `:437-440` error text, else `None`.
  - Anthropic and OpenRouter behaviour, their 20 + existing tests and every `LLMResponse` stay unchanged.
- **New `OpenAICompatibleClient(OpenRouterClient)`.**
  - **The constructor:** `(base_url, model, label, api_key=None, allowed_hosts=LOOPBACK, ca_bundle=None, max_tokens=16000, timeout=60)`.
  - **Who sees what:** `ENDPOINT = base_url.rstrip("/") + "/chat/completions"` (the base URL carries `/v1`, the Helix convention, `DEPLOYMENT-AIR-GAPPED.md:51`). `self.model_id = label`, so every `LLMResponse`, error text, usage counter, the module's `/api/health` `assessment_client` and CPS's run snapshot carry the LABEL. `_wire_model()` returns the configured name, which appears ONLY in the request body.
  - `calls_a_model = True`, inherited.
  - **Construction refuses** with `ValueError`, one sentence, never echoing the key:
    - a blank base URL, model or label;
    - a label outside `^[a-z0-9][a-z0-9._-]{0,63}$`, or equal to the model name (case-insensitive);
    - a scheme other than http / https; userinfo, a query or a fragment in the URL;
    - `http` to a non-loopback host;
    - a host not on `allowed_hosts`, compared exactly and case-insensitively, IPv6 in brackets, never a suffix or a wildcard;
    - an unreadable CA bundle.
  - **Before every call** the host is checked again (defence in depth: an `ENDPOINT` changed after construction). A refused host returns `LLMResponse(None, "", label, …, error="EGRESS_REFUSED: <host> is not on AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS")` with no byte sent and no retry.
  - **`_open`** uses `urllib.request.build_opener(ProxyHandler({}), <a redirect handler that refuses every 3xx>, HTTPSHandler(context=…))`.
    - No proxy is ever used, which is the precedent of `docker/Dockerfile.autoscoring:45`.
    - A redirect is never followed: it is an error, "redirect refused", and not retried. The handler's `redirect_request` raises `urllib.error.HTTPError(url, code, "redirect refused", headers, None)`; `_post` then reports `HTTP 3xx: redirect refused` and returns at once, because no 3xx is in `RETRY_STATUS` (`llm.py:365`, `:375`). Raising a plain `URLError` instead would land in the transport branch (`:377`), which retries with backoff.
    - The CA bundle, when set, builds the SSL context; otherwise the system default.
  - **Headers:** content-type, plus a bearer only when a key is set. No key is required (`_missing_credentials()` returns `None`).
  - **Retries:** the inherited `RETRY_STATUS`, `MAX_ATTEMPTS` and `BACKOFF_SECONDS`, unchanged.
  - The default per-call timeout of 60 s leaves risk's 180 s read of the whole answers call (`application.yml:75-82`) room for the module's rounds of 10 (`orchestrator.py:85`).
- **Module-level helpers:** `LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")`, `parse_allowed_hosts(csv)` (blank → loopback), and `host_allowed(host, allowed)`.

**6. Wiring.**
- **`api/__main__.py`.**
  - A new `--openai-compatible` flag joins the one-assessment-client rule (`:146-153`).
  - Its settings come from the environment, never from argv:
    - `AUTOSCORING_LLM_BASE_URL`, `AUTOSCORING_LLM_MODEL`, `AUTOSCORING_LLM_MODEL_LABEL` (required);
    - `AUTOSCORING_LLM_API_KEY`, `AUTOSCORING_LLM_CA_BUNDLE`, `AUTOSCORING_LLM_TIMEOUT_SECONDS` (optional);
    - `AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS` (default loopback).
  - A construction refusal is a `SystemExit` with its one sentence.
  - It sets the assessment and adjudication clients, as anthropic / openrouter do (`:280-281`, `:311-312`).
  - It prints `assessment: OPENAI-COMPATIBLE (<label>) at <host>`: the label and host only, never the model name or key.
- **`cps-run.sh`.**
  - The environment doc (`:28-36`) gains the value and the variables.
  - Right after `SEARCH=...` (`:51`): `export AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS="${AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS:-localhost,127.0.0.1,::1}"`. This is AI CAM's shape, so the airgap regex pattern of `:303` applies.
  - In the `case "$LLM"` (`:124-131`):
    - a new branch `openai-compatible) [ -n "${AUTOSCORING_LLM_BASE_URL:-}" ] || die "…needs AUTOSCORING_LLM_BASE_URL"; args+=(--openai-compatible) ;;`;
    - the `*)` message lists the four values.
  - The default stays `fixture` (`:50`).
- **`api/index_service.py:42-45`:** `OpenAICompatibleClient` → `"openai-compatible"`.
- **`api/assessment_service.py:117-123`:** the `llm_call` row records `"openai-compatible"` when the run's client is an `OpenAICompatibleClient`, and `"anthropic"` otherwise. Every existing client's rows are byte-identical (see Q3).
  - The client is NOT in scope there: the row is built in `persist_run` (`:82`), called from `assess` (`:240`) at `:366`, and only `assess` holds the client. So `assess` derives the provider string and passes it to `persist_run` as a new keyword argument defaulting to `"anthropic"`, which keeps every other caller's rows byte-identical. Never infer it from `model_id`.
  - **The client `assess` holds may be a wrapper.** The CPS answers flow (the one item 7 and Tier 4 measure) passes `client=observed`, an `_Observed(client)` (`api/cps_service.py:266`, `:275-277`), so `type(client).__name__` there is `_Observed`, never `OpenAICompatibleClient`, and a class-name mapping would record `"anthropic"`. The rule: `OpenAICompatibleClient` carries a class attribute `LLM_CALL_PROVIDER = "openai-compatible"`; `assess` follows `_inner` while the object has one (`_Observed` keeps the wrapped client there, `cps_service.py:103`) and reads `getattr(innermost, "LLM_CALL_PROVIDER", "anthropic")`. No existing client has the attribute, so their rows stay `"anthropic"`. `api/cps_service.py` is not edited.
- **Untouched:** `docker/Dockerfile.autoscoring:48` and `docker-compose.yml:354-357`. No U5 lane edits them (compose is the integrator's file, and no U5 lane changes a module image); offering the value in the container is an owner follow-up (Q1). The container keeps refusing any value but fixture / anthropic / none.

**7. Module tests, `modules/autoscoring/tests/test_openai_compatible.py` (new; stdlib, port 0).** The pattern is `test_openrouter.py:67-87`.
- **The request.**
  - The body's `model` is the configured name; the label is never anywhere in the request.
  - The system prompt is a message; the function envelope, the forced tool and `max_tokens` are present.
  - No Authorization header without a key; a bearer with one.
- **The label everywhere else.**
  - `model_id`, every `LLMResponse.model_id` and every error text carry the label.
  - The configured model name appears in no error text, usage counter or `repr`.
  - The label equal to the name is refused.
- **Egress.**
  - Construction refuses an unlisted host, a suffix host (`127.0.0.1.evil.example`) and `http` to a non-loopback host, and accepts `LOCALHOST` and `[::1]`.
  - An `ENDPOINT` changed after construction to an unlisted host returns EGRESS_REFUSED, and the server saw zero requests.
- **Redirect.** A 302 to a second listening server is "redirect refused"; the second server saw zero requests.
- **Proxy.** With `HTTP_PROXY` / `HTTPS_PROXY` / `http_proxy` set to a listening fake proxy, the call goes direct; the proxy saw zero requests.
- **The inherited behaviour still holds:** 429 retried, 400 not; tool-call parsing; truncation; an error inside a 200; the JSON-content fallback.
- **The whole CPS answers flow.** Copy `test_cps_answers.py`'s setup (`:35`, `:78`), with the client an `OpenAICompatibleClient` pointed at a local stub that wraps `GroundedScriptedClient` (built with `acme_case.MODEL_RESPONSES`, as `api/__main__.py:255-256` does) through the ONE tool-reply wrapper in `tests/helpers.py`, the same one the responder's `autoscoring` profile imports (item 1). The test never imports from `scripts/`:
  - the answers equal `cps_probe.EXPECTED`;
  - every citation is `quote_verified`;
  - `model_called` is true;
  - `assessment_client` is the label;
  - the module's `llm_call.provider` is `openai-compatible`;
  - no rating is stored for the case (the existing assertion in that file, re-run here).
- **`__main__` refusals,** each as a subprocess with the exit code and the sentence:
  - `--openai-compatible` beside `--fixture-llm`;
  - no base URL;
  - an unlisted host;
  - no label.
- **Untouched:** `test_openrouter.py` and every other module test run unchanged and stay green (the whole suite, `README.md:76`).

**8. Posture, docs and the AI-BOM (the safety net, in the same unit).**
- **`scripts/airgap_check.py`.** Place the new constants and `autoscoring_egress_problems(env, internal)` immediately after `check_modules`' last line (the `MODULE_AUTOSCORING` `rep.add`, `:402-404`), and reshape the Auto-scoring block (`:396-404`) to call it. The rules:
  - `fixture` / `none` pass as today;
  - `openai-compatible` passes only when all of these hold:
    - `AUTOSCORING_LLM_BASE_URL` is set;
    - its host is loopback or a declared internal host;
    - the host is on the effective list (the deployment's `AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS`, else the launcher default);
  - any other value fails as today;
  - the launcher default must be loopback only and present (a missing or commented-out export fails, exactly as `cam_egress_problems` judges AI CAM's);
  - a deployment list naming a host that is neither loopback nor internal fails.
  - It stays ONE row, `MODULE_AUTOSCORING`, so the CLI count at `e2e_airgap_check.py:164-165` stays 2.
- **`scripts/e2e_airgap_check.py`.**
  - Planted failures, after the `:122` tuple:
    - `openai-compatible` with no base URL;
    - with a public host;
    - with an internal host not on the list;
    - a list naming a vendor host.
  - One pass case directly after the AI CAM anthropic check (`check("AI CAM's anthropic provider pointed (ANTHROPIC_BASE_URL) at a declared internal host passes", …)`, `:138-141`), before `rep = AC.run({"CAM_LLM_EGRESS_ALLOWED_HOSTS": "localhost,llm.bank.internal"}, {"llm.bank.internal"})` (`:142`): an internal host, declared and listed, passes `MODULE_AUTOSCORING` with no failure. Not after `:142-144`: U4 lane f inserts there. U5 lane d's pass case is after `:137`, so `:138-141` stay unchanged between d and this lane.
  - Three launcher-default plants in a temporary copy, after the AI CAM loop's `finally` (it ends `:163`) and before the CLI count (`:164`), swapping `AC.AUTOSCORING_RUN_SH` the way `:147` swaps `AC.CAM_RUN_SH`: a vendor host in the default, no default, the export commented out.
- **`scripts/ai_bom.py`.** Append one entry to `model_labels()` just before `return labels` (`:88`): `{"source": "modules/autoscoring (AUTOSCORING_LLM=openai-compatible)", "label": None, "boundBy": "AUTOSCORING_LLM_MODEL_LABEL", "note": …}`. It has a `label` key, so `e2e_airgap_check.py:258-260` holds. Do NOT commit a regenerated `sbom/helix-ai-bom.json`; the integrator regenerates it once after the merge (handoff §9).
- **`docs/DEPLOYMENT-AIR-GAPPED.md`.**
  - The Auto-scoring posture row (`:33`): the adapter exists, the shipped default stays `fixture`, the check is `MODULE_AUTOSCORING`.
  - The §2 module bullet (`:61-63`): replace "Auto-scoring stays `fixture` until its adapter lands" with the five variables.
  - Keep the "GPU sizing" heading and the word "assumptions": they are needles at `e2e_airgap_check.py:325-327`.
- **Module docs.**
  - `modules/autoscoring/README.md`, near `:147`: how to run on the adapter.
  - `docs/FEATURE-COVERAGE.md:39`: the adapter exists, OFF as shipped. Change only that clause.
  - `docs/FOUR-PRODUCT-MERGE-PLAN.md:121` / `:156`: built in U5c; the container value is a follow-up (Q1).
- **The manual integration check** (stated in the handoff, not registered). Restart the shared module with `AUTOSCORING_LLM=openai-compatible`, pointed at the responder's `autoscoring` profile on a free loopback port, then run `e2e_autoscoring_answers`. Its ONLINE-LIVE branch (structure only: AUTOSCORING with a verified citation, or BUILT_IN with a coded reason) passes. Then restart the module on `fixture` and run it again (ONLINE-FIXTURE, exact outcomes).

### Tier 3: the sizing note and the external-model mode

**9. `docs/SIZING-AI.md` (new).**
- **What Helix adds versus what the GPU must serve.** The AI lane measures Helix's overhead around a call of known duration and the effect of held model calls on the classic classes. A GPU server is sized from the model, the precision, the context per capability and the concurrency.
- **What to measure**, per capability:
  - prompt and completion tokens (p50 / p95);
  - time to first token;
  - tokens per second per sequence;
  - p95 latency at N concurrent;
  - KV-cache headroom;
  - sequences per replica;
  - replicas for the bank's volume.
- **Auto-scoring's per-case call count, stated from the code, not measured.** One call per parameter (63 on the SME model) plus extraction calls, at concurrency 10 (`orchestrator.py:80-85`), inside risk's 180 s read (`application.yml:75-82`). The derived per-call ceiling is labelled "a derived bound, not a measurement".
- **How to measure.**
  - Run the real OpenAI-compatible server on an internal host.
  - List that host in `HELIX_LLM_EGRESS_ALLOWED_HOSTS` and set the label.
  - Run item 10's external-model mode. Read the ledger (`GET /<svc>/api/llm/usage?capability=`) for tokens and latency per call.
  - Repeat at rising concurrency until p95 or KV cache saturates.
  - For Auto-scoring, the module on the adapter.
- **The GPU table.** Rows: `rag-narrative`, `commentary`, `translation`, `copilot`, the Auto-scoring per-parameter call, and the DEPLOYMENT-AIR-GAPPED §3 capabilities. Columns: the metrics above, plus provenance (hardware, server, model LABEL, date, report path). Every cell reads **Not stated**.
- **The Helix-overhead table.** It carries the lane's measured run ONLY if its report is committed under `docs/handoff/u5-lane-c-perf/`, with host, CPUs, JVM and the "synthetic responder profile" label. Otherwise every cell reads Not stated.
- **The AI-BOM rule.** Labels only, never a model identifier.
- **Cross-reference.** `DEPLOYMENT-AIR-GAPPED.md` §3 gains one line at its end, before `## 4.` (`:108`), pointing to the note. The section, its heading and its assumptions stay.

**10. External-model mode: `perf_load_suite.py --ai --model-base-url <url> --model-egress-host <host>`.**
- **No responder.** The stack env sets `HELIX_LLM_BASE_URL=<url>`, `HELIX_LLM_EGRESS_ALLOWED_HOSTS=localhost,127.0.0.1,::1,<host>` and the label from `--model-label` (required). `HELIX_LLM_MODEL` comes from `--model-name`, and only the label is written to the report.
- **Refusals before boot (exit 2):**
  - a URL host that is neither loopback nor exactly `--model-egress-host`;
  - userinfo, a query or a fragment in the URL;
  - a missing label.
- **The gates.**
  - `AI_LATENCY` is NOT_ASSESSED, with the reason "external model: no modelled service time". The row is `ok: true` and its detail names the status, so a reader never mistakes it for a pass.
  - `AI_RESPONDER_HONEST` is absent.
  - `AI_MODEL_DRAFTED`, `AI_LEDGER`, `AI_FIGURES_UNCHANGED`, `AI_NO_5XX` and the classic gates stay gated.
  - Latency, ledger latency and REAL token counts are reported per capability. This is the input the note's table asks for.
- **Selftest:** each refusal, the NOT_ASSESSED row, and that the report never contains the `--model-name` value, even when a fake ledger row's `model` field carries it.
- **The ledger summary copies no row.** `LlmUsage` also holds `model` (the provider's identifier), `error` and `subjectRef`. The report states only counts and percentiles computed from `latencyMs`, `promptTokens`, `completionTokens`, `outcome`, `modelCall`, `modelLabel` and `occurredAt`; it never copies a row or one of those three fields.

### Tier 4 (cut first): an Auto-scoring class in the AI lane

**11. `AI_AUTOSCORING`: `POST /risk/api/risk/{ref}/model/suggest`** (`ModelController.java:79-83`), reported only.
- **The module.** The suite boots it privately: `python3 -m api --cps-embedded --openai-compatible --port <free> --db <tmp> --seed` from `modules/autoscoring`, with the environment items 5–6 define. It points at a second responder in profile `autoscoring`.
- **Wiring.**
  - Risk reaches the module through `per_service_env={"risk": {"AUTOSCORING_SERVICE_URL": …}}`. The `Stack` takes it at `:171` and applies it last (`:191-193`).
  - `ai.services` gains `"autoscoring"` in the validator, and the module is stopped in the same `finally`.
- **Setup (untimed).** The MODEL_DEFINITION and AUTOSCORING_MAP, published the way `e2e_autoscoring_answers` does (fixed record keys, maker ≠ checker).
- **Deals.** Each sample is a FRESH probe deal carrying `fixtures/cps_probe.py`'s text. A repeated package on the same day is a replay with no model call (`e2e_autoscoring_answers.py:55-59`).
  - The pool is sized before the run, at `ai.load.peak.concurrency × duration ÷ the modelled case time`, with a cap.
  - A virtual user whose pool runs out stops, and the report says so.
- **The drafted check:**
  - the snapshot's `modelCalled` is true and `replayed` false (`AutoscoringAnswerService.java:265-268`);
  - at least one question has origin AUTOSCORING with a verified citation.
- **Reported, not gated.** Latency and the responder's per-case call count are reported; `AI_LATENCY` for this class is NOT_ASSESSED, because the case makes many calls at the module's own concurrency.
- **The figures.** The rating JSON of every probe deal is byte-identical before and after (`AI_FIGURES_UNCHANGED`).

## Suite sections and what each asserts

- **`perf_load_suite.py --selftest`** (CI): items 2, 4 and 10's pure parts, the responder's pure parts and its live mini check. The proof that nothing moved: `evaluate()` is byte-identical to the six golden cases, and `validate_targets` is unchanged without the block.
- **Module unit tests:** item 7. The proof that nothing moved: every existing module test, the fixture's `cps_probe.EXPECTED` answers and "no rating stored" are unchanged.
- **`e2e_airgap_check`:** item 8. The shipped defaults still pass, exit 0. Each plant fails `MODULE_AUTOSCORING` and the pass case passes. The CLI count stays 2, the AI-BOM entries carry labels, and the guide needles hold.
- **The measured `--ai` run** (item 3): every gate in the report. The advisory invariant is `AI_FIGURES_UNCHANGED` on the AI deals plus the classic `CORRECTNESS_UNDER_LOAD` on the compute deals. Commit `report.md` / `report.json` to `docs/handoff/u5-lane-c-perf/`. If PostgreSQL binaries are missing it is NOT RUN (exit 2): say so in the handoff and leave the note's table Not stated.

## Shared files: anchors

Match on the quoted text; line numbers move.

| File | Hunk | Anchor |
|---|---|---|
| `scripts/perf_load_suite.py` | `_validate_ai` + its call; `ai_gates`; the `--ai` branch in `run`; report additions; selftest checks; `main` flags | the call directly before `validate_targets`'s `return out` (`:160`), the function after it and before `def refuse_reserved` (`:163`); after `evaluate` (`:206`); `env = {"HELIX_DB": "postgres"` (`:485`); `"passed": all(g["ok"] for g in gates),` (`:618`); before `ok("the measured cluster's extra configuration turns durable commits on"` (`:440`); `ap.add_argument("--targets"` (`:679`) |
| `config/perf/targets.json` | one new top-level `ai` key after `endpoints` | `"endpoints": [` |
| `modules/autoscoring/assessment/llm.py` | `_open` hook in `_post`; `_wire_model` / `_missing_credentials` hooks; the new class after `OpenRouterClient` and before `def _parameter_code_from` (`:537`) | `with urllib.request.urlopen(request,` (`:362`); `"model": self.model_id,` (`:442`) |
| `modules/autoscoring/api/__main__.py` | flag after `--openrouter-model`; one-client rule; wiring after the openrouter block | `ap.add_argument("--openrouter-model"` (`:90`); `wired = [name for name, on in` (`:146`); `if args.openrouter:` (`:304`) |
| `modules/autoscoring/cps-run.sh` | env doc; default export; case branch | `#   AUTOSCORING_LLM ` (`:28`); `SEARCH="${AUTOSCORING_SEARCH:-none}"` (`:51`); `case "$LLM" in` (`:124`) |
| `modules/autoscoring/api/index_service.py` | one mapping entry | `"OpenRouterClient": "openrouter"}` (`:44`) |
| `modules/autoscoring/api/assessment_service.py` | the provider value, passed down from `assess` | `"provider": "anthropic",` (`:118`) in `persist_run` (`:82`); the `persist_run(` call in `assess` (`:366`) |
| `modules/autoscoring/tests/helpers.py` | the one tool-reply wrapper (decision 19) | appended at the end of the file |
| `scripts/airgap_check.py` | the Auto-scoring block + helper after it | `# Auto-scoring` (`:396`) through `rep.add("MODULE_AUTOSCORING"` (`:402`) |
| `scripts/e2e_airgap_check.py` | plants; pass case; launcher plants | `({"AUTOSCORING_LLM": "anthropic"}, set(), "MODULE_AUTOSCORING"),` (`:122`); `check("AI CAM's anthropic provider pointed (ANTHROPIC_BASE_URL) at a declared internal host passes"` (`:138-141`, insert after it, before `:142`); `rc, out = cli(["HELIX_LLM_EGRESS_ALLOWED_HOSTS=localhost,api.vendor.example", "AUTOSCORING_LLM=anthropic"])` (`:164`) |
| `scripts/ai_bom.py` | one appended entry | `return labels` inside `def model_labels():` (`:88`) |
| `docs/DEPLOYMENT-AIR-GAPPED.md` | row; §2 bullet; §3 closing pointer | `| Auto-scoring module |` (`:33`); `Auto-scoring stays \`fixture\` until its` (`:62`); `## 4. Offline build` (`:108`) |
| `docs/FEATURE-COVERAGE.md` | one clause | `Auto-scoring has no OpenAI-compatible ad` (`:39`) |
| `docs/FOUR-PRODUCT-MERGE-PLAN.md` | two lines | `| Auto-scoring | \`fixture\` |` (`:121`); `- Auto-scoring: a small adapter in the module copy` (`:156`) |
| `modules/autoscoring/README.md` | one run section | `AUTOSCORING_LLM=anthropic` (`:147`) |

**New files:**
- `scripts/perf_llm_responder.py`;
- `modules/autoscoring/tests/test_openai_compatible.py`;
- `docs/SIZING-AI.md`;
- `docs/handoff/u5-lane-c.md`;
- `docs/handoff/u5-lane-c-perf/report.md` and `report.json` (when measured).

**Do NOT edit:**
- `CLAUDE.md`, `.github/workflows/*`, `scripts/run_regression.py`, the root `pom.xml`, every `docker-compose*.yml`, `docker/Dockerfile.autoscoring`, `deploy/**`, `scripts/run-all.sh` and `stop-all.sh`.
- `scripts/_ai_safety_harness.py` (wrap it), `scripts/llm_synthetic_provider.py`, `scripts/e2e_llm.py`, `scripts/e2e_autoscoring_answers.py` (run it unchanged), and `scripts/fixtures/perf_evaluate_cut_golden.json` (it is the cut's output; never re-cut it).
- Every Java file, every `application*.yml`, `config/llm.yml`, helix-common (`llm/` is U4 lane f's), every migration and seeder, and the frontend.
- `modules/autoscoring/api/server.py`, `api/cps_service.py`, `assessment/orchestrator.py`, `fixtures/*` and `tests/test_openrouter.py`.
- AI CAM's block in `airgap_check.py` (`:299-371`) and `e2e_airgap_check.py`'s AI CAM plants (`:145-162`); the EGRESS rows other lanes add.
- `scripts/check_client_content.py`, `scripts/client_content_policy.json`, `scripts/check_deploy_templates.py`, and `sbom/*` (the integrator regenerates).
- In-flight lanes' ground:
  - U2 lane d's `config/jurisdiction-packs/IN-RBI/`, `docs/JURISDICTION-PACK-IN-RBI.md` and the PAN_VERIFY / CKYC domain data;
  - every U3 lane's files and claims;
  - U4 lanes a–f (FILING / ESIGN channels, guarantee schemes, user administration, adapters II, AI CAM model lane + PromptSafety depth);
  - U5 lanes a (module HA, `e2e_module_failover`), b (`deploy/k8s/`, `check_deploy_templates.py`, CI `deploy-helm-static`, the ISO doc), d (decision `V99.8.610`–`619`), e (portfolio `V1.620`–`629`) and f.
- The FinExtract ICON template.

## Mutation proofs

Each is run, then reverted. State the failing case in the handoff.
- **The responder:**
  - skip the sleep: `AI_RESPONDER_HONEST` fails in the selftest and the live check;
  - add a digit to the filler: the content check fails.
- **The AI lane:**
  - count a `drafted: false` 200 as a sample: the fallback case fails;
  - drop the `peak ≤ slots` rule: its refusal case fails;
  - drop the `llmTimeoutMs` margin rule: its refusal case fails;
  - merge the AI classes into `evaluate()`'s targets: the golden byte-identical check fails;
  - compare `AI_FIGURES_UNCHANGED` on `compute` deals: the measured run's gate fails, because classic re-rates move `confirmed`. State the observed diff. This proof needs the measured `--ai` run (item 3); if that run is not made on the branch, say so and leave this proof unrun rather than claim it.
- **The adapter:**
  - send the label as `model`: the request test fails;
  - put the model name in an error: the "name nowhere" test fails;
  - drop the per-call host check: the post-construction `ENDPOINT` test sees a request;
  - use `urlopen` in `_open`: the redirect and proxy tests see requests;
  - derive `assess`'s provider from `type(client)` without following `_inner`: the CPS-flow `llm_call.provider` assertion fails (it reads `_Observed`);
  - compare hosts with `endswith`: the suffix-host test fails.
- **The posture checks:**
  - accept `openai-compatible` with a public host: the `e2e_airgap_check` plant fails;
  - drop the launcher-default check: the three launcher plants fail.

## Decisions taken (conservative defaults)

1. The AI lane is opt-in (`--ai`). Without it the run, the report's keys, its `targets` copy (no `ai` key) and the gate list are the cut's, and `evaluate()` is untouched (the golden proves it). The AI gates come from a separate pure function.
2. The responder is a measurement fixture, never a model.
   - Its content is deterministic and labelled.
   - It carries no digit, URL or directive word.
   - It binds loopback on an OS-assigned port; a reserved port is refused.
3. The AI gate measures Helix's overhead around a call of known duration: latency minus the modelled service time. It never times the model.
4. A fallback is never a sample. A 200 that was not model-drafted fails `AI_MODEL_DRAFTED`.
5. The classic classes stay gated under the mixed load. AI peak over nominal is reported, not gated: queueing at the responder is the GPU's model, not Helix's.
6. Peak AI concurrency never exceeds the responder's slots, and the modelled call stays at least 1 s under `HELIX_LLM_TIMEOUT_MS`. Both are refused in the targets, never discovered in a run.
7. The AI overhead bounds are borrowed from the existing classes (3000 ms for drafting writes, 5000 ms for the copilot fan-out). They are not measured; Q5.
8. The responder's token counts are an estimate (characters / 4), labelled so. Real counts come only from a real server (item 10).
9. The AI lane's figures-of-record proof runs on its own deals, never on `compute`.
10. No model identifier anywhere.
    - The suite's `HELIX_LLM_MODEL` is empty, else the synthetic label.
    - The responder answers with the label.
    - The adapter writes the label to every artefact and sends the configured name only in the request body.
    - The label may not equal the name.
11. The adapter's egress:
    - an exact host match against a loopback default, checked at construction and before every call;
    - no proxy, no redirect;
    - https for a non-loopback host; an optional CA bundle.
12. No key is required; a bearer is sent only when one is set. A key is never printed or put in health.
13. The adapter's per-call timeout is 60 s, inside risk's 180 s read of the whole answers call. Retries are inherited unchanged.
14. OFF as shipped: `cps-run.sh` defaults to `fixture`; the container CMD and compose are untouched (Q1).
15. The legacy `llm_call.provider` text for the existing clients is unchanged. Only the new client records `openai-compatible` (Q3).
16. Stdlib only, Python 3.8 floor, in the module and in the responder.
17. No CI or `run_regression.py` edit. The selftest is the CI suite and the module tests stay local (Q4).
18. `docs/SIZING-AI.md`'s GPU table is Not stated. The Helix-overhead table carries only a committed, measured report, labelled with its host and the synthetic profile.
19. The scripted-answer wrapper lives once, in `modules/autoscoring/tests/helpers.py`; `scripts/perf_llm_responder.py` imports it lazily, and nothing in `modules/autoscoring` imports from `scripts/`.

## Open questions

The defaults above apply until the owner answers.
- **Q1. The container value.** Should the module image's CMD (`docker/Dockerfile.autoscoring:48`) and compose (`docker-compose.yml:354-357`) offer `openai-compatible`? No U5 lane edits either file this week (compose is the integrator's, and no U5 lane changes a module image), so this is an owner follow-up. The default stays `fixture` either way.
- **Q2. Plain http.** Should plain http to an internal model host be allowed behind an explicit switch, or stay refused for any non-loopback host?
- **Q3. The legacy provider label.** Should `llm_call.provider` be corrected for the scripted fixture and the direct vendor clients (`assessment_service.py:118`, documented at `llm.py:44-51`)? The change would move the module's existing ledger rows' text.
- **Q4. CI.** Should CI run the module's unit tests? No job does today.
- **Q5. The AI bounds.** What should the AI overhead bounds be, and should the shipped responder profile mirror a target model class the bank names? Both are configuration in `config/perf/targets.json`.

## Cut lines

- Tier 4 is cut first: no Auto-scoring class, and nothing else changes.
- Tier 3 is next: item 10 cut leaves the note describing the manual ledger method; item 9 cut leaves the air-gapped guide as it is.
- Tier 2 is one unit (items 5–8). If any part cannot land, all four are cut and no launcher value is committed.
- Tier 1 is the floor: items 1–4 together.

## Risks

- **`scripts/airgap_check.py` and `scripts/e2e_airgap_check.py` are co-edited.**
  - U4 lanes a (FILING) and b (ESIGN) likely add egress checks and plants.
  - U4 lane f edits AI CAM's block: `check_modules` before `:350` and before `:369`, and `e2e_airgap_check.py` after `:142-144`. U5 lane d adds `check_embedding` after `check_llm`, a `run()` call after `:624`, a docstring line after `:7-8`, and `e2e_airgap_check.py` hunks after `:85`, `:95`, `:137` and `:274`.
  - This lane's hunks sit only in the Auto-scoring block (`:396-404`), its helper just after it (before `def check_telemetry`, `:407`), after the `:122` tuple, after the `:138-141` check and after the loop ending `:163`.
  - The CLI count at `:164-165` is a shared invariant: any lane adding a row that fails on `AUTOSCORING_LLM=anthropic` or on that egress list breaks it.
- **`scripts/ai_bom.py`** is also edited by U4 lane f (`:106`, inside `cassettes()`, Tier 3) and by U5 lane d (a new `embedders()` after `cassettes()`, and one key in `build()`). This lane's entry is just before `return labels` in `model_labels()` (`:88`). Keep it append-only, and let the integrator regenerate `sbom/` once.
- **`modules/autoscoring/cps-run.sh`** is this lane's alone: U5 lane a runs the modules and edits nothing under `modules/`. Anchor by text anyway; the new export and case branch are self-contained.
- **Copilot in the AI lane** fans out to every booted service, and its scope rules may refuse a principal. The pre-flight stops the run (NOT RUN, exit 2) rather than measuring refusals. If the copilot cannot be made to draft on the private stack, drop the endpoint from the block and say so.
- **Translation and the glossary.** The E3 glossary applies required renderings to the snippet `/translate` too. The governed pairs are Hindi / Marathi / Arabic ↔ English only (`TranslationGlossary.java:67-93`); there is no `en-fr` pair, so `e2e_llm`'s English sentence to `fr` is glossary-free and its prompt stays byte-identical. Keep that pair; a new `en-fr` glossary record would change it.
- **Importing the module's tests from `scripts/`.** `modules/autoscoring/tests/helpers.py` inserts the module root and its `fixtures/` at the front of `sys.path` when imported (`helpers.py:5-10`), which brings top-level names such as `config`, `api` and `tests` into the importing process. The responder imports it only in profile `autoscoring` (Tier 2 / 4), lazily. Run that profile from the responder's CLI as a subprocess (Tier 4 and the manual check), so the import never reaches the perf suite's own process.
- **Timing in CI.** The live mini check sleeps; keep its assertions one-sided (held time ≥ the modelled time), never an upper bound.

## Proposed CLAUDE.md text

Two bullets, applied by the integrator:

> After "**The load suite gates degradation** (F7)": **The load suite's AI lane measures what Helix adds around a model call** (U5c). `perf_load_suite.py --ai` points the private stack at `scripts/perf_llm_responder.py`. The responder is deterministic, loopback-only, on an OS-assigned port, with a stated SYNTHETIC latency profile; it is never a model. The run gates the overhead (latency − the modelled call) per AI class from `config/perf/targets.json` `ai`, and requires every measured answer to be model-drafted (a fallback is never a sample). The ledger must agree, and the AI deals' figures of record must be byte-identical. `--model-base-url` measures a real internal server instead: latency is reported only and the label goes in the report, never the model name. Without `--ai` the run is byte-identical. GPU figures live in `docs/SIZING-AI.md`, Not stated until measured.

> After AI CAM's "**Module egress.**" sub-bullet: **Auto-scoring's OpenAI-compatible lane is OFF as shipped.** `AUTOSCORING_LLM=openai-compatible` (`cps-run.sh`) calls `AUTOSCORING_LLM_BASE_URL`, and only a host on `AUTOSCORING_LLM_EGRESS_ALLOWED_HOSTS` (loopback by default, an exact match, checked at boot and before every call; no proxy, no redirect, https off loopback). The label (`AUTOSCORING_LLM_MODEL_LABEL`) is what every artefact and CPS's snapshot carry; the server's model name goes only in the request body. Airgap `MODULE_AUTOSCORING` judges the same hosts.

## Verification notes

Measured on `product/base` at `cd91fc72`. Every cited file:line was opened, and no file was changed.

What the drafting settled:
- Commentary's and copilot's system prompts carry no `capability=` marker, so the responder reads them through the harness's `capability_of` text rules (`:257-268`).
- The classic `HEAVY_COMPUTE` POSTs run on the compute deals, so the AI figures proof needs deals of its own.
- The `/api/llm/usage` list is uncapped per capability.

What the lane must confirm at `<cut>`:
- which capabilities are switched on by default on a private stack;
- (settled by the verifier: `assessment_service.py`'s row is built in `persist_run`, which does NOT hold the client; item 6 now passes the provider down from `assess`.)

Verifier's notes (adversarial check against `cd91fc72`; every anchor opened again):
- Confirmed as stated: the `perf_load_suite.py` anchors (`TARGETS` `:55` through `main` `:675-679`), the golden contract and its six cases, `deploy-perf-static` (`ci.yml:31-41`), the harness anchors other than `capability_of`, `config/llm.yml`, `HttpLlmClient`'s omitted `model` (`:338-340`), `LlmUsage`, the four AI endpoints and their flags, the gateway `-long` routes, `modules/autoscoring` (`llm.py`, `__main__.py`, `cps-run.sh`, `index_service.py`, tests), the airgap and AI-BOM anchors and their U4 / U5 neighbours (U4b's `e2e_airgap_check` plant is after `:92`, U4a's after `:97`; this lane is after `:122`, after `:141` and after `:163`).
- Fixed:
  - "without `--ai` both files are byte-identical apart from timestamps" was false: `report.json` copies the whole targets (`:605`), so it would gain the `ai` block, and measured values always vary. The claim is now the report's keys, gate list and an `ai`-free `targets` copy, with a selftest case on the report builder;
  - `H.figures_of_record` checks no HTTP status and reads the book-wide `countryLimits`: the AI gate now wraps it with 200 checks, records the application status, and says what it cannot check (routing, exposure, ECL do not exist for the AI deals);
  - `capability_of` is at `:257-268`;
  - the `_validate_ai` call goes before `return out`, the function after `validate_targets`;
  - the ledger summary copies no row (`LlmUsage.model` is the provider's identifier), with a selftest case;
  - the autoscoring profile names `acme_case.MODEL_RESPONSES`, and the wrapper lives in the module's `tests/helpers.py` (decision 19);
  - `{ref}` substitution covers the body;
  - the `assessment_service.py` provider is passed down from `assess`, definitely;
  - the compute-deals mutation proof needs the measured run;
  - the `fr` translation is glossary-free (no `en-fr` pair).
- Residual: the measured `--ai` run is a reference on the lane's own host and may not be made on the branch (the gates are then proven only by the selftest's pure cases); whether the classic writes move `countryLimits` is known only after a measured run.

Verifier's notes, second adversarial pass (against `cd91fc72`; every anchor this pass relies on was opened again):
- **Re-confirmed:**
  - `api/cps_service.py`: `_Observed.__init__` keeps the wrapped client in `_inner` (`:102-103`), the CPS flow builds `observed = _Observed(client)` (`:266`) and passes it to `assessment_service.assess` (`:275-277`);
  - `scripts/e2e_llm.py:1822-1831` sets only LLM environment variables, with no capability-enabling call;
  - `HttpLlmClient.java:338-340` omits the model key when the model is blank;
  - `_ai_safety_harness.py:253` (`DIRECTIVE_HINT`) and `:257-268` (`capability_of`);
  - `modules/autoscoring/tests/helpers.py:5-10` inserts the module root and `fixtures/` at the front of `sys.path`.
- **Fixed in this pass:**
  - item 6: the provider read follows `_inner` before reading `LLM_CALL_PROVIDER`, because a class-name rule records `_Observed` on the CPS flow. A mutation proof is added: without the unwrap, the CPS-flow provider assertion fails;
  - item 3: the claim that `e2e_llm` enables the capabilities is gone. Enabling goes through `/config/api/governance/ai` (`AiGovernanceClient.java:94-101`), only if the pre-flight shows a capability off, and is reported;
  - `HELIX_LLM_MODEL` stays empty on the responder lane, and the reason is now stated;
  - item 1: the responder's content is checked against `DIRECTIVE_HINT` as a substring, so no word in a canned answer can trip the screen;
  - item 5: a redirect is refused by raising `HTTPError` in `redirect_request` (`llm.py:365`, `:375`, `:377`), never followed;
  - a new risk is recorded, the `sys.path` inserts of `tests/helpers.py`. The autoscoring profile runs as a subprocess, so the perf suite's own imports are never shadowed.
- **Residual risks:**
  - the measured `--ai` run may not be made on the branch, in which case the gates are proven only by the selftest's pure cases;
  - whether the classic writes move `countryLimits` is known only after a measured run;
  - copilot and commentary drafting being switched on is checked only by the pre-flight, not by a gate.
