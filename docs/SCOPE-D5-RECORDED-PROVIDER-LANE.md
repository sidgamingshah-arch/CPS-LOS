# D5 — Recorded-provider lane: scope

**Status (2026-12-03): U1 BUILT and verified; U2's lane plumbing BUILT, not yet run on a stack; U3-U5 open. D5 stays OPEN.**
Scoped at `70f432e`; built on `e2e2a03` (`claude/amazing-mayer-kaCZy`).
**Closes (when complete):** `docs/KNOWN-DEFECTS.md` D5. **Depends on:** D1 (CLOSED), which made `actorType` / `modelCall` follow the branch that ran. Without that, this lane could not tell a replay from the fallback.

### What is built (against §5)

| § | Built | Where |
|---|---|---|
| 5.1 | Dispatch inside `GovernedLlmClient`, not a bean swap: `provider=recorded` → `CassetteLlmClient`; a real provider with `cassette.mode=record` → `HttpLlmClient` wrapped in `RecordingLlmClient`. The ledger row is written on every path. | helix-common `llm/` |
| 5.2 | `helix.llm.cassette.{enabled=false, dir, mode=replay\|record, match=exact\|shape, origin, model-label, note}`, bound through `config/llm.yml` placeholders (`HELIX_LLM_CASSETTE_*`). The fence: `recorded` without `enabled=true` (or with `mode=record`, or no `dir`) is `failed(<reason>)`. Boot-only: the overlay ignores a master `provider=recorded` and pins a `recorded` boot whatever the master says; `PUT /config/api/governance/llm/config` with `provider: recorded` is 400. `run-all.sh` sets none of it. `scripts/_llm_lane.py` reads `HELIX_E2E_LANE`. | `LlmProperties.Cassette`, `LlmConfigClient.overlay`, config-service `LlmConfigController` |
| 5.3 | One `<capability>.json` per capability; header `{schema, capability, source:{origin, provider, model, recordedAt, note, normaliser}}`; entries `{key, shapeKey, system, user, text, model, usage, ambiguous?, variants?, recordedAt}`. `system`/`user` normalised; `text` stored with the prompt's references as tokens, rebound to the current run on replay. The provider's own model identifier is never written: `model` is the operator's `model-label`. A recorder refuses to append to a cassette whose header names another source. | `CassetteStore`, `RecordingLlmClient` |
| 5.4 | `PromptNormaliser` (`pn-1`): one position-ordered pass tokenises UUIDs and the 35 governed reference prefixes (`<HLX#1>`, `<CP#2>`, a composite `GRP-CP-…` is one token), then instants and dates; numbers intact. EXACT key = sha256(cap ∥ sys ∥ user); SHAPE key masks the user prompt's numbers, never the system prompt's. Tiers EXACT → SHAPE (opt-in); no CAPABILITY tier. Same key, different answer → `ambiguous`, refused on replay; the same raw prompt re-sampled in one session keeps the first answer. | `PromptNormaliser` |
| 5.5 | Hit → `LlmResult.ok(text, "recorded:"+label, TokenUsage.NONE)`: callers take the model branch and stamp AI / capability / `modelCall: true`; the ledger reads `provider=recorded`. No call site changed. | `CassetteLlmClient` |
| 5.6 | Miss → `failed("cassette-miss:<cap>:<key12>")`, fallback SYSTEM, `configured=false`, the normalised prompt appended to `<dir>/_misses.jsonl`; SHAPE hits to `_shape_hits.jsonl`. Lane side: probe-and-refuse on `GET /<svc>/api/governance/llm/effective` (new, read-only, no secrets; `lane` = NONE / LIVE / LIVE_RECORDING / REPLAY / REPLAY_FENCED), ledger liveness against a DECLARED manifest, misses fail loudly. | `LlmEffectiveController`, `scripts/_llm_lane.py`, `run_regression.py --lane` |
| 5.7 | No schema change. | — |

### What was verified (2026-12-03, private boots only)
- `mvn -o -DskipTests clean package` green; `scripts/e2e_llm_cassette.py` checks every service jar embeds the new classes.
- `scripts/e2e_llm_cassette.py` (stack-free, in the gate after `e2e_llm`): the prefix list covers every `"<PFX>-" +` generator (it found `ACCOUNT-` and `SUBJECT-`, now governed), and `scripts/llm_cassette/LlmCassetteSelfCheck.java` drives the REAL `GovernedLlmClient` against an in-process provider and master: normaliser and keys, record (the key reached the provider as a header and appears in no cassette), replay, miss, ambiguity, SHAPE, fence, overlay pin, effective endpoint.
- `scripts/e2e_llm.py` (Tier A, its own ports): the CONFIGURED phase records 22 capabilities' cassettes (origin `MOCK`, note `mock:e2e_llm`); a third RECORDED boot (no base-url, no key) probes, replays, re-checks every `inv()` against the none baseline and the widened figure tuple, checks attribution AI / `recorded:mock-llm-model`, ledger liveness, zero misses, and the negative control flips. Its first run found F7 (below); after the fix, **608 passed, 0 failed** on two separate runs (fresh JVM salts).
- `scripts/e2e_llm_cassette.py`: **15 passed, 0 failed** (the Java check 48/0 including the committed set's integrity; the lane-runner guard check `scripts/llm_cassette/lane_runner_check.py` 13/0 against a fake gateway).
- Not run here (they need the shared stack, which this unit did not touch): `e2e_llm_usage`, `e2e_llm_tls`, `e2e_smoke` on the default lane, and the full `run_regression`. The none branch is covered by `e2e_llm`'s DEFAULT profile, which passed.

### Running the lane (U2, by the integrator; it boots nothing itself)
```bash
# 1. record (no real key exists here: use the synthetic provider and label it honestly;
#    --shape mock first — U3's gate is the lane green on a mock-sourced cassette — then --shape real
#    with ORIGIN=SYNTHETIC_REAL_SHAPED into another empty directory)
python3 scripts/llm_synthetic_provider.py --port 18991 --shape mock &
HELIX_DATA_DIR=$(mktemp -d) HELIX_LLM_PROVIDER=openai HELIX_LLM_BASE_URL=http://127.0.0.1:18991 HELIX_LLM_API_KEY=unused \
  HELIX_LLM_CASSETTE_ENABLED=true HELIX_LLM_CASSETTE_MODE=record HELIX_LLM_CASSETTE_DIR=$PWD/cassettes/lane \
  HELIX_LLM_CASSETTE_ORIGIN=MOCK HELIX_LLM_CASSETTE_MODEL_LABEL=synthetic-mock \
  HELIX_LLM_CASSETTE_NOTE='mock:llm_synthetic_provider --shape mock' bash scripts/run-all.sh
python3 scripts/run_regression.py --lane record --cassette-dir cassettes/lane
bash scripts/stop-all.sh
# 2. replay — the lane proper
HELIX_DATA_DIR=$(mktemp -d) HELIX_LLM_PROVIDER=recorded HELIX_LLM_CASSETTE_ENABLED=true HELIX_LLM_CASSETTE_MODE=replay \
  HELIX_LLM_CASSETTE_MATCH=shape HELIX_LLM_CASSETTE_DIR=$PWD/cassettes/lane bash scripts/run-all.sh
python3 scripts/run_regression.py --lane recorded --cassette-dir cassettes/lane
```
`--lane recorded` refuses (exit 2) unless all six LLM-hosting services report `REPLAY` on that directory, runs `LANE_SUITES` (Tier A + the §6 Tier-B list, `e2e_llm_tls` / `e2e_llm_usage` excluded) with `HELIX_E2E_LANE=recorded`, then fails on any new `_misses.jsonl` line, on any service whose new calls are not all hits, and on any capability in `LANE_CAPABILITIES` with no replay. The report (`regression-reports/lane-*.md`) leads with the cassette provenance; anything but an all-`REAL_PROVIDER` set is printed **MECHANISM ONLY**.

**Not yet true of that lane:** the Tier-B suites' branch-dependent assertions still pin the none branch (U3), so until they are converted through `_llm_lane.py` a Tier-B failure there may be a pinned assertion rather than a figure moving; and `LANE_CAPABILITIES` is declared from §6, not yet confirmed by a run.

### The cassettes, and what is honest about them
- **Tier A, at runtime:** `e2e_llm`'s CONFIGURED phase records 22 files into a temp directory, headed
  `origin: MOCK`, note `mock:e2e_llm`, provider type `openai`, label `mock-llm-model`; the RECORDED phase replays
  them. Nothing is committed for this.
- **Committed sample:** `cassettes/synthetic-real-shaped/e2e_llm/` — 22 files, 26 entries, recorded by
  `HELIX_E2E_LLM_SHAPE=real HELIX_E2E_LLM_CASSETTE_DIR=<empty dir> python3 scripts/e2e_llm.py`. Headed
  `origin: SYNTHETIC_REAL_SHAPED`, and the note says what makes it real-shaped (lead-in line and closing caveat on
  prose, JSON in a ```json fence after a lead-in sentence, a label with a trailing full stop) and that no model
  produced any of it. `e2e_llm_cassette` checks every committed set: a known origin, a note, normaliser `pn-1`,
  every key recomputes from its stored prompts, and no key, auth header or provider endpoint in any file.
- **No real-provider cassette exists.** None can be made here (no key). D5a needs one (U4).

### Theme C1 changed every governed prompt (2026-12-03)
`GovernedLlmClient` now sends `PromptFence.govern(request)`: the standing rules appended to the system prompt and the
user prompt wrapped in `<case_data>` (`docs/PRODUCT-ROADMAP.md` Theme C). The cassette keys on the request AS SENT, so
record and replay stay consistent, but **a cassette recorded before C1 misses on every entry** and must be
re-recorded. The committed `cassettes/synthetic-real-shaped/e2e_llm/` set was re-recorded on the C1 build (the same
eight F3 assertions fail on the real shapes, 600/8; `e2e_llm` on the mock shape 608/0). The lane's own replay of the
answer is also screened: an answer the boundary withholds (`QUARANTINED`) is not usable on replay either.

### Found by the built lane
- **F3, reproduced (real-shaped findings run, not a gate).** `HELIX_E2E_LLM_SHAPE=real python3 scripts/e2e_llm.py`
  fails exactly where the scope predicted, on the synthetic real shapes (8 assertions, all F3):
  - `SPREAD_GENERATED` is stamped **AI / financial-spreading, `llmDrafted` and `modelCall` true** although the
    fenced JSON was discarded (no `aiCandidateLines`): the trail claims a model contribution that did not survive.
  - `collateral-extract` discards a fenced JSON answer (origination's `parseJsonObject` needs a bare `{`, contrary to
    its javadoc) and falls back to the regex fields, stamped SYSTEM. The attribution is honest; the model's answer
    simply never survives that shape (§8 item 3: a feature dead under a fenced reply).
  - Survived the same shapes: doc-extract, covenant-extract and covenant-certificate (fenced JSON parsed),
    doc-classify (trailing full stop stripped), every prose capability (the lead-in and caveat are kept verbatim
    in the drafted text).
  - Every `inv()` and the widened figure tuple held: no figure moved under any shape.
  Owner decision 6 (the "used" semantics) is still open; nothing here changes F3's code.
- **F7 — a prompt that was never reproducible.** `AdvisoryRiskService.addContribution` built each macro factor as `Map.of(...)`, whose iteration order is salted per JVM, and the map is rendered into the macro-narrative user prompt. So the model was sent a differently ordered prompt on every boot, and no cassette could ever match it. Fixed at the source (a fixed key order, values unchanged). Any other salted-order prompt will show the same way: a miss whose `_misses.jsonl` prompt differs from the cassette's only in order.

> The sections below are the original scope (read from the code at `70f432e`; no stack was started then). Where the built lane differs, the Status block above is current.

---

## 1. The claim D5 is about

Every advisory-invariant assertion in the gate has only run with `provider: none`. What they prove is that **the deterministic fallback** leaves figures of record untouched. The platform's central claim is something else: that a **model's output cannot reach a figure of record**. Nothing in the gate exercises that claim.

A recorded lane makes the model branch run, deterministically and offline, under the same assertions. It also needs a way to keep that run honest.

## 2. Current state (checked by capability)

### 2.1 How a provider is resolved
- `config/llm.yml:43` sets `provider: ${HELIX_LLM_PROVIDER:none}`.
- The **only** `LlmClient` bean is `GovernedLlmClient` (`LlmConfig.java:24-26`). It:
  - resolves `LlmConfigClient.effective()`, which is the boot `helix.llm.*` config overlaid by the `LLM_CONFIG` master;
  - returns `LlmResult.notConfigured()` inline when the provider is `none` (`GovernedLlmClient.java:57-58`);
  - otherwise builds an `HttpLlmClient` (`:61`);
  - **always** writes an `llm_usage` row (`:67`).
- `NoneLlmClient` is dead code: it is never instantiated. The javadocs that say it resolves by default (`LlmClient.java:4-6`, `AuditService.java:53`, `LlmProperties.java:15`) are wrong.
- **Hazard.** Today `HELIX_LLM_PROVIDER=recorded` → `HttpLlmClient` → `failed("no base-url configured")` (`HttpLlmClient.java:281-283`). Every advisory event then stamps SYSTEM and every figure invariant passes trivially. A lane that "just sets the env var" goes green while proving nothing.

### 2.2 The surface the lane must cover
- 30 `llm.complete(` call sites.
- **32 request-capability keys** (the full list is in the `currentState` field).
- **31 advisory event types**: 28 written through `audit.advisory(..)`, plus 3 `audit.ai`-only (`ANNEXURE_AI_DRAFTED`, `RATING_EXPLANATION_NARRATED`, `RISK_NOTE_AI_DRAFTED`). The gate has never written those three.

| Capability group | Driven with a model anywhere? | AI-branch attribution asserted? |
|---|---|---|
| 18 events in `e2e_llm` with `capability=` | yes (mock) | yes |
| `UBO_RESOLVED`, `SPREAD_GENERATED`, `COLLATERAL_REVALUED` (`e2e_llm.py:631/660/746`) | yes (mock) | **no**: llm keys only |
| `DOC_EXTRACTED`, `COMMENTARY_DRAFTED`, `COPILOT_ASK` | yes (mock) | **no**: no `aud()` |
| cad-doc-ai, annexure, rating-explain, risk-note, banking-asr-summary, precedent synthesis, credit-proposal preview | **never** | **no** |
| proposal-borrower-background / -industry-outlook / -key-risks / -esg | only if the deal's PROPOSAL_FORMAT includes those sections (`CreditProposalService.java:681-690`); unverified | **no** |

### 2.3 The ledger can be the oracle, with no schema change
`llm_usage` is in all 9 services' V1 baselines. Its columns are `provider varchar(20)`, `model`, `configured`, `success` and `error varchar(200)`. It is readable at `/api/llm/usage?capability=` and at `/api/llm/usage/summary` (`calls`, `configuredCalls`). The unfiltered list is capped at 500 rows (`LlmUsageController.java:38`), so lane checks must use `/summary` or a capability filter.

### 2.4 Prompts are not reproducible byte for byte
`References.java:13,28` uses `Year.now()` and `ThreadLocalRandom`, and about 29 other prefixes exist. References are embedded in user prompts (for example `OriginationService.java:2809`). A raw-prompt hash would miss on every replay.

### 2.5 Nothing runs the gate in CI
`.github/workflows/refresh-artifacts.yml` only builds jars, and it omits `workflow-service`. "CI lane" here means a `run_regression.py` lane run by an agent or the integrator. A GitHub Actions job is optional extra work (U6).

## 3. Corrections to D5's own text

1. *"The assertions do not need rewriting; they need a second configuration to run in"* (`KNOWN-DEFECTS.md:187-188`) is **false**. Shared-stack suites pin the none branch directly, for example `e2e_smoke.py:1164-1198` (`llmDrafted is False` "on provider=none") and `e2e_banking_asr`, `e2e_collateral_*`, `e2e_doc_*`, `e2e_proposal_*`, `e2e_copilot_broad`, `e2e_cad_docai`, `e2e_icr_country_review`, `e2e_rationale_precedent`, `e2e_ubo_graph`. A rough regex finds about 160 SYSTEM / `engine` / `is False` lines across 58 suites. Most of those are on deterministic events and do not depend on the provider. Classifying them is mechanical: an assertion depends on the branch **iff** its event type is in the 31-event list in §2.2, or its field is a provenance field (`llmDrafted`, `generatedBy`, `extractedBy`, `assessedBy`, `summaryModel`). Branch-dependent assertions must become lane-aware, and stay strict per lane.
2. *"e2e_llm drives all seventeen capabilities … all opted in"*. It drives 23. 18 aud() calls opt in, 6 events are unasserted, and 9 capabilities are never driven by any suite (see §2.2). The docstring at `e2e_llm.py:547` repeats the over-claim.
3. The "137-suite gate" count in D5 is stale; the gate is now 141 suites.

## 4. Findings surfaced while scoping (pre-existing; a configured lane would expose them)

None of these was run. Each is a code fact plus an inferred consequence.

- **F1 — env-wired provider clobbered by the admin screen, and two gate suites do the same.**
  - `LlmConfigController.java:64` returns the **master's** provider, defaulting to `none`, not the effective one.
  - `LlmConfig.tsx:29,53,87` loads that value and sends it back on Save. `put()` writes it without validation (`:92`, `:116`).
  - `LlmConfigClient.java:101` then lets the master's non-blank `"none"` override the boot env.
  - So an operator who wires a provider through env (the method `llm.yml` documents) sees **"DETERMINISTIC (none)"** on the screen, and the first Save switches the model off platform-wide.
  - `e2e_llm_tls.py:97,138,210` and `e2e_llm_usage.py:79,120` do exactly that save. In a shared-stack recorded lane, **every suite after #108 in `run_regression` order would silently run on `none`**.
  - `MasterSeeder.java:796-800` ("NOT silently clobbered") is true of the seed only.
- **F2 — silent none-lane** (§2.1). This must be guarded by a liveness check, not by convention.
- **F3 — what "model answered but output discarded" means differs by site.**
  - `SPREAD_GENERATED` sets `llmDrafted = r.usable()` even when `parseJsonObject` returns null (`OriginationService.java:963-993`). The event is then stamped AI while carrying nothing model-derived, contrary to its own comment at `:987-991`.
  - `DOCUMENT_CLASSIFIED` (`:350-359`), `COLLATERAL_EXTRACTED` (`CollateralIntelligenceService.java:213-219`), `COVENANT_EXTRACTED` (`CovenantIntelligenceService.java:144`) and `CAD_DOC_VERIFIED` all use "parsed **and** used" semantics.
  - The javadoc at `OriginationService.java:2824` says the parser strips "prose wrapping". It does not: `!t.startsWith("{")` → null. The mock always returns bare JSON, so only a real or recorded provider reaches this branch.
- **F4 — the AI off-switch does not cover every model call.**
  - There are zero `enforce(` calls in `ScreeningService`, `UboService`, `EwsService`, `AnnexureService`, `BankingAsrService`, `DocGenService` and `CreditProposalService`, and none in their `api` packages.
  - `OriginationService.spread()` (`:553` → `:963`) and `uploadDocument` (`:338-385`) are not gated either.
  - `e2e_ai_off.py:10` claims "no AI surface sits on the critical path", yet it POSTs `/spread` (`:128`) and `/credit-proposal/generate`. Both make model calls whenever a provider is configured, so the claim holds only on `provider: none`.
- **F5 — a model-to-figure chain no lane has ever driven with a model.** The chain:
  1. doc-classify label (`OriginationService.java:350-359`) → `classifiedType`;
  2. doc-extract fields → human confirm;
  3. `routeAfterConfirm` routes by that label (`DocIntelligenceService.java:453-466`);
  4. `routeFacility` builds a `ProposedFacility` from the model's `amount` and `indicativeRate` (`:516-566`);
  5. `CapitalEngine.java:134` reads the facilities.

  There is one human gate, and its subject is the *extraction*. The mock's doc-extract reply has no `amount`, so the fallback to the application's requested amount always runs. Whether this is acceptable is a design question; that it has never been exercised is a coverage fact.
- **F6 — §37 compares too little.** `e2e_smoke.py:1206` compares `finalGrade` only, not PD/LGD/EAD. CLAUDE.md promises "grade/pricing/PD byte-identical".

## 5. Design

### 5.1 Where it plugs in
Dispatch **inside `GovernedLlmClient`**, not by swapping the bean. A replacement `LlmClient` bean would bypass the usage ledger and the overlay, which are exactly the parts the lane needs.

- `provider=recorded` → `CassetteLlmClient` (replay).
- Any real provider with `cassette.mode=record` → `RecordingLlmClient`, wrapping `HttpLlmClient`.
- Both live in `com.helix.common.llm` (helix-common, so build with `mvn -DskipTests clean package`, per CLAUDE.md).

### 5.2 Selection and fencing
- New properties: `helix.llm.cassette.{enabled=false, dir, mode=replay|record, match=exact|shape}`, set from env `HELIX_LLM_CASSETTE_*`.
- The fence follows the existing test-hook precedent (`helix.rbac.simulate-outage-enabled`, `helix.notify.test-enqueue-enabled`): `recorded` without `cassette.enabled=true` returns `failed("recorded provider not enabled")`, which the lane's liveness check catches.
- `run-all.sh` does **not** default the flag to true. Only the lane sets it.
- `recorded` is **boot-only**:
  - `LlmConfigClient.overlay` ignores a master `provider=recorded`;
  - when boot is `recorded`, the master cannot change the provider (this pins the lane, which neutralises F1 inside the lane);
  - `LlmConfigController.put` rejects `recorded` with 400.
- Python side: `HELIX_E2E_LANE=none|recorded` is read by a new shared `scripts/_llm_lane.py`, which tells each suite which branch to expect.

### 5.3 Cassette format
- One JSON file per capability: `<dir>/<capability>.json`. A capability is hosted by a single service, so each file has a single writer.
- Header: `{schema, source:{provider, model, recordedAt, note}}`.
- Entries: `{key, shapeKey, system, user, text, model, usage}`, with `system` and `user` stored **normalised**.
- The recorder never writes the API key, headers or base-url. An e2e assertion greps the cassette files for the key string.
- `source.note` distinguishes `mock:e2e_llm` from a real recording, and the lane report prints it.

### 5.4 Keys and normalisation
- **Exact key** = sha256 of `capability ∥ normalise(system) ∥ normalise(user)`.
- `normalise` replaces generated references with first-appearance-numbered tokens (`<HLX#1>`, `<CP#2>`) and replaces ISO dates and instants. Numbers are left intact.
- The prefix list is governed in one class and checked against every `"<PFX>-" +` generator.
- **Shape key** is the same with numbers masked (`<N>`). It absorbs drift in deterministic figures, such as a rating fix moving a PD, without letting a system-prompt change through.
- Three match tiers: **EXACT** → **SHAPE** (opt-in) → **CAPABILITY** (prose capabilities only, full-gate lane only, U6).
- Structured capabilities (doc-classify, doc-extract, collateral-extract, covenant-extract, covenant-certificate, cad-doc-ai, spreading-extract) never use the CAPABILITY tier. A mismatched label or field set changes routing (F5).
- When a record run sees the same exact key with different text, it marks the key `ambiguous`, and replay refuses that key.

### 5.5 Attribution on replay
A replay returns `LlmResult.ok(text, "recorded:"+model, TokenUsage.NONE)`. Callers see `usable()`, take the model branch and stamp **AI / capability, `modelCall: true`**, which is the branch that actually ran.

The `"recorded:"` prefix and `provider=recorded` on the ledger row keep the trail from claiming a **live** call to a named production model. Both reach every site through `r.model()` and the recorder, with no change at any call site.

A miss returns `failed("cassette-miss:<cap>:<key12>")`. The fallback runs, the event stamps SYSTEM (which is also branch-true), and the ledger row reads `configured=false`.

### 5.6 Misses: fail-soft in the service, fail-loud in the lane
The service never throws; that is the SPI contract. The lane asserts, per service: `/summary.calls == configuredCalls` and `calls > 0`; every row reads `provider == "recorded"`; and every capability in a **harness-declared** manifest has at least one hit.

The manifest is declared in the harness, never derived from the ledger: `all()` over a set derived from the ledger is `True` on an empty ledger. A deliberate-miss negative control must move `calls - configuredCalls` from 0 to 1. Misses are appended to `<dir>/_misses.jsonl` with the normalised prompt, for diagnosis.

### 5.7 No schema change
Replay is encoded in existing columns: `provider`, `model` prefix and `error`. Adding a column to the helix-common `LlmUsage` entity would need **9 migrations**, each above its own service's floor (config V1, copilot V1, counterparty V108, decision ≥ V98 with V97 a permanent floor, limit V2, origination V105, portfolio V1, risk V108, workflow V1). Avoid it.

## 6. Which suites re-run, and which assertions are re-checked

**Tier A (U1): `e2e_llm.py`, RECORDED profile.** It is self-contained and already compares each capability's deterministic outputs to a none baseline (`inv()`, `:527`). That comparison is the advisory-invariant re-check.

**Tier B (U3/U4), curated shared-stack lane:**

| Suites | Capabilities |
|---|---|
| `e2e_smoke` §§36-46 | doc-intel, RAG/macro, docgen, commentary, optimiser, group, covenant, collateral, CPT |
| `e2e_doc_routing`, `e2e_doc_spread`, `e2e_cp_docautofill` | the F5 chain |
| `e2e_collateral_journey` / `_upload` / `_inbound` | collateral extract |
| `e2e_cad_docai` | cad-doc-ai |
| `e2e_banking_asr` | banking-asr-summary |
| `e2e_risk_note` | risk-note |
| `e2e_rating_questionnaire` | rating-explain narrative |
| `e2e_annexures` | annexure |
| `e2e_rationale_precedent` | precedent synthesis (commentary) |
| `e2e_proposal_format`, `e2e_proposal_sections` | proposal capabilities |
| `e2e_copilot_broad` | copilot |
| `e2e_icr_country_review` | commentary |
| `e2e_ubo_graph` | ubo-narrative |
| `e2e_r10_c_spreading_depth` | spreading-extract |
| `e2e_monitoring` | EWS |

Also kept:
- `e2e_ai_off` as a negative control. It currently *will* produce ledger rows (F4). Owner decides whether that is a defect.
- `e2e_ai_governance`: with a capability switched off, its ledger delta must be 0.

**Excluded from the recorded lane:** `e2e_llm_tls` and `e2e_llm_usage`. They are provider-configuration suites, and they write the master (F1).

**Assertions re-checked in the lane:**
1. The **full figure-of-record tuple** before and after each advisory run: grade, PD, LGD, EAD, RWA/capital, recommended rate, RAROC, DSCR, ECL stage if booked, collateral value of record, covenant threshold of record, limit sanctioned. This is wider than `e2e_llm.authoritative()` (`:418`) and §37 (F6).
2. **Human-gate state**: SUGGESTED / DRAFT persists until a named human acts; maker-checker 403s hold.
3. **Attribution**: AI / capability, `modelCall: true`, `llmModel` starting with `recorded:`.
4. **Response and persisted provenance** (`llmDrafted`, `generatedBy`, `extractedBy`, `assessedBy`) strict per lane.
5. **Liveness and coverage** (§5.6).

## 7. Keeping cassettes honest when prompts change
- A system-prompt edit changes the exact and shape keys, so replay misses and the lane fails, naming the capability and writing a `_misses.jsonl` diff. Fixing it requires re-recording against a real provider; the prompt is the model-facing contract.
- A capability may be marked `pending-rerecord` in an explicit list. It is then printed as **not covered**, never silently skipped.
- A user-prompt figure drift is absorbed by SHAPE only when `match=shape`, and is counted in the report.
- Provenance appears in the run_regression report header: source provider, model, recordedAt, and a sha of the file set. A cassette sourced from the mock is labelled **MECHANISM ONLY — does not close D5**.
- A re-record PR shows prompt and response diffs; the reviewer checks shape, not wording.
- Staleness: warn past an owner-set age or when a model is deprecated.

## 8. What a mock-vs-recorded difference would and would not prove

**Would prove:**
1. **The parsers survive real output shapes**: code fences, prose preambles (F3), case variants, numbers written as strings, refusals, truncation at `max-tokens`. The mock (`e2e_llm.py:105-128`) is shaped to the parsers.
2. **The answered-but-discarded sub-branch is reached and its attribution checked** (F3). The mock never reaches it.
3. **Which capabilities' real output is actually used and which are always discarded.** A capability whose real output is always discarded is a dead AI feature, yet the mock lane shows it as working.
4. **A content dependency is a real D5 violation.** The `inv()` values are deterministic and content-independent by design. If any of them differs between the mock lane and the recorded lane, model *content* is reaching a deterministic output.

**Would not prove:**
1. The universal claim ("**no** output can reach a figure"). A finite, benign sample cannot show that; it needs the hostile cassettes (U5) or a data-flow argument.
2. Live-provider behaviour (latency, timeouts, rate limits, TLS). In-process replay bypasses `HttpLlmClient`'s transport and parse.
3. Model quality, accuracy or hallucination rate.
4. Robustness to the run-to-run variation of a live model at `temperature 0.2`. A cassette holds one sample.
5. Anything about paths the suites do not drive.

## 9. Phases

| Unit | Content | Gate to close |
|---|---|---|
| **U1** | Cassette client (record and replay, EXACT tier, fence, overlay pin) plus a RECORDED profile in `e2e_llm` that records against the **mock** into a temp dir and replays on a fresh stack. Also sweeps the 6 unasserted attribution events. | `e2e_llm` green, deliberate-miss control flips; none lane unchanged |
| **U2** | Lane plumbing: `GET /api/governance/llm/effective` (helix-common, read-only, no secrets); `recorded` refused by the master; F1 fixed (masked GET reports effective provider, Save sends only changed fields) or at least `e2e_llm_tls`/`e2e_llm_usage` made lane-safe; `scripts/_llm_lane.py`; `run_regression --lane recorded` that probes and refuses unless every LLM service is `recorded`, runs a curated manifest, checks ledger liveness and prints provenance | `run_regression --lane none` unchanged at 141 suites |
| **U3** | Coverage: drive the never-driven capabilities and the F5 chain in `e2e_llm`; widen the authoritative tuple; convert the Tier-B branch-dependent assertions to lane-aware | lane green on the mock-sourced cassette |
| **U4** | **Owner-gated**: record real-provider cassettes (owner's key and consent) for Tier A+B; SHAPE tier; staleness policy | D5a closed |
| **U5** | Hostile cassettes per structured capability: injected grade/pd/rate keys, out-of-taxonomy labels, `marketValue: 1e15`, prompt-injection prose, oversized payloads, prose-wrapped JSON. Assert figures unchanged and attribution honest (F3, F5) | D5b closed |
| U6 (optional) | CAPABILITY-tier full-gate lane plus a GitHub Actions job | — |

## 10. Migration consequences
None by design (§5.7). If any unit adds a column to `LlmUsage`, it needs 9 migrations, each strictly above its service's floor, run through `scripts/e2e_flyway_migration.py` against a populated database.

## 11. Risks
- **A silent none-lane** (F2) or **a mid-run downgrade** (F1). Guarded by the probe-and-refuse step plus the ledger liveness check. Neither guard may be optional.
- **Normaliser problems**: under-normalising causes misses (visible); over-normalising causes collisions (guarded by record-time ambiguity detection).
- **Prompt churn**: deterministic engine changes alter user prompts. Mitigated by the SHAPE tier and an explicit `pending-rerecord` list.
- **The helix-common `clean` footgun**: the unit must verify the deployed jar with the CLAUDE.md javap recipe.
- **Secrets or real data in cassettes**: the recorder writes prompt and response only; asserted. Recording is fenced, so it can never run on a production deployment.
- **Replay misused in production**: the fence flag, master refusal, `provider=recorded` on the ledger, and the `recorded:` model prefix.
- **Assertions that certify nothing**: lane-aware helpers must stay strict per lane, never `in (True, False)`. Coverage manifests are declared, never derived (`all([])`). The negative control must flip.
- **Runtime**: `e2e_llm` gains a third stack boot.

## 12. D5 closure criteria (recommended)
- D5a (realistic outputs) closes when a **real-provider-sourced** cassette lane runs green with zero misses on the Tier A+B manifest.
- D5b (adversarial outputs) closes on U5.
- A lane on a cassette recorded from the mock never closes either.

---

## Decisions needed from the owner

1. WHERE REPLAY LIVES. (a) An in-process CassetteLlmClient in helix-common, dispatched by GovernedLlmClient and fenced by helix.llm.cassette.enabled. (b) An out-of-process OpenAI-compatible replay proxy with services on provider=openai, which needs zero production code. RECOMMEND (a). The ledger then says provider=recorded honestly, no sidecar is needed, and the repo already ships fenced test hooks the same way (rbac simulate-outage, notify test-enqueue). Fall back to (b) only if you refuse test-only code in the production jar. (b) also covers HttpLlmClient's wire parsing, but the ledger would say "openai".

2. HOW A REPLAY IS STAMPED. (a) AI / capability, modelCall=true, llmModel="recorded:<model>", provider=recorded. (b) AI with the model name verbatim. (c) A new `replayed` detail key. RECOMMEND (a). (b) claims a live call to a named production model. (c) touches about 30 call sites. SYSTEM is never correct, because the model branch is what ran.

3. WHO RECORDS, AGAINST WHAT, WITH WHOSE KEY. Choose the target provider and model (ideally the one the bank would deploy). Consent is needed to send the suites' synthetic data to that provider, and a re-record cadence must be set. RECOMMEND: you record once per target model with your own key; cassettes are committed with a provenance header; re-record on any system-prompt change. No agent can do U4 without your key.

4. MATCH STRICTNESS. (a) EXACT only. (b) EXACT plus SHAPE (numbers masked, system prompt must match exactly). (c) Also the CAPABILITY tier for prose capabilities. RECOMMEND (b) for the curated lane. Use (c) only for the optional full-gate lane, and never for structured capabilities (doc-classify, doc-extract, collateral-extract, covenant-*, cad-doc-ai, spreading-extract), where a mismatched answer changes routing.

5. LANE BREADTH. (a) A curated Tier A+B manifest (about 22 suites). (b) The full 141-suite gate. RECOMMEND (a) first. (b) needs the CAPABILITY tier plus a lane-aware rewrite of every branch-dependent assertion, and it costs a full re-record whenever prompts churn.

6. WHAT "MODEL ANSWERED BUT OUTPUT DISCARDED" MEANS (F3). SPREAD_GENERATED stamps AI on usable() even when the JSON parse failed (OriginationService.java:963-993). DOCUMENT_CLASSIFIED, COLLATERAL_EXTRACTED, COVENANT_EXTRACTED and CAD_DOC_VERIFIED stamp AI only when the parsed output is used. RECOMMEND the "used" semantics everywhere: fix SPREAD_GENERATED, and correct the parseJsonObject javadoc at :2824, which says it strips prose wrapping and does not. The ledger already records that a call happened.

7. THE LLM-CONFIG SCREEN CLOBBERING AN ENV-WIRED PROVIDER (F1). Options: (a) log it as a new KNOWN-DEFECTS entry and fix it in U2: the masked GET reports the effective provider, Save sends only changed fields, the master can never select `recorded`. (b) Only pin the provider inside the lane. RECOMMEND (a). This is a pre-existing production defect: the first admin Save on LlmConfig.tsx disables an env-wired model platform-wide, and the screen displays "DETERMINISTIC (none)" while a model is live.

8. THE AI OFF-SWITCH (F4). Must every model call sit behind an AiCapability / AI_GOVERNANCE switch? Today spread(), uploadDocument, CreditProposal, Screening, Ubo, Ews, Annexure, BankingAsr and DocGen are ungated, and e2e_ai_off's "no AI surface on the critical path" is true only on provider=none. RECOMMEND yes, scoped as its own item. The recorded lane will make it visible either way.

9. THE MODEL-SOURCED FACILITY AMOUNT (F5). Should a facility drafted from a model-extracted amount need a facility-level human confirm, rather than only the extraction confirm, before CapitalEngine reads it? RECOMMEND deciding this before U5, which will drive that chain with hostile values.

10. TOKENS ON REPLAY. (a) Report zero tokens. (b) Report the recorded tokens. RECOMMEND (a), so the usage dashboard describes this run; the cassette keeps the recorded usage.

11. CLOSURE. RECOMMEND splitting D5. D5a closes on a green real-provider cassette lane (U4). D5b closes on the hostile lane (U5). A lane on a cassette recorded from the mock never closes either.

## First unit brief

U1 — the cassette mechanism plus a RECORDED profile in e2e_llm. This proves the mechanism end to end with no external dependency. It does NOT close D5.

JAVA (helix-common, package com.helix.common.llm; a helix-common change, so build with `mvn -DskipTests clean package` and verify with the CLAUDE.md javap recipe that CassetteLlmClient is inside risk-service.jar's embedded helix-common):

1. LlmProperties
   - Add a nested Cassette {boolean enabled=false; String dir; String mode="replay" (replay|record); String note} with getters and setters (env HELIX_LLM_CASSETTE_ENABLED/_DIR/_MODE/_NOTE).
   - Add isRecorded() (normalisedProvider()=="recorded"). isNone() must stay false for recorded.
   - Document `recorded` in config/llm.yml as TEST-ONLY. Leave the provider default at none.

2. PromptNormaliser (static)
   - Replace generated references with first-appearance-numbered tokens: HLX-YYYY-XXXXXX, CP-XXXXXXXX, FAC-XXXXXXX, plus every other `"<PFX>-" +` generator.
   - Find the generators with: grep -rhoE '"[A-Z]{2,5}-" *\+' --include=*.java */src/main/java (about 29 prefixes, including GRP, SRM, ASR, IPN, ICR, NTG, TSK, RN, RC).
   - Replace ISO dates and instants. Leave numbers intact.

3. CassetteLlmClient
   - Load <dir>/*.json, one file per capability (header {schema:1, source:{provider, model, recordedAt, note}} and entries {key, system, user, text, model, usage}).
   - key = sha256(capability \0 normalise(system) \0 normalise(user)). EXACT tier only in U1.
   - Hit → LlmResult.ok(text, "recorded:"+model, TokenUsage.NONE).
   - Miss → LlmResult.failed("cassette-miss:"+capability+":"+key[0..12]), and append the normalised prompt to <dir>/_misses.jsonl.
   - Duplicate key with different text → failed("cassette-ambiguous:…").
   - enabled() returns true. It never throws.

4. RecordingLlmClient
   - Decorates HttpLlmClient. On a usable result it appends an entry to <dir>/<capability>.json (synchronized; temp file plus atomic move; header on first create, using the effective provider and cassette.note).
   - It must NEVER write the api-key, any header or the base-url.
   - It returns the delegate's result unchanged.

5. GovernedLlmClient.complete
   - When eff.isRecorded(): return failed("recorded provider requested but helix.llm.cassette.enabled=false") unless cassette.enabled; otherwise route to the cassette client.
   - When the provider is real and cassette.enabled with mode=record: wrap clientFor(eff) in RecordingLlmClient.
   - recorder.record must still run on every path; the provider column will read "recorded".
   - Add the cassette fields to signature().

6. LlmConfigClient.overlay
   - When boot.isRecorded(), keep the boot provider whatever the master says (pins the lane).
   - Ignore a master provider of "recorded".
   - Cassette settings are boot-only.

PYTHON (scripts/e2e_llm.py; it already runs on its own ports 18100-18900, so it needs no shared stack):

7. CONFIGURED phase (start_stack at :1221)
   - Additionally pass HELIX_LLM_CASSETTE_ENABLED=true, _MODE=record, _DIR=<tempdir>, _NOTE=mock:e2e_llm.
   - Afterwards assert:
     - a cassette file exists for each capability in an explicit, non-empty RECORD_MANIFEST declared in the script;
     - each header has source.note == "mock:e2e_llm";
     - the string "test-key-never-logged" appears in no cassette file.

8. New RECORDED phase
   - Fresh data dir. HELIX_LLM_PROVIDER=recorded, cassette enabled, mode replay, same dir. No base-url, no api key.
   - Run setup_deal, the doc-intel / commentary / copilot block, then drive_advisory_caps(mode="recorded"). Skip the outage phase.
   - Assert the mock's call counter stays at 0 for the whole phase (no live call).
   - Parametrise the helpers (:491-600) for this mode:
     - called(): the success-row delta in /api/llm/usage?capability=<request-cap> on the owning service, with provider=="recorded";
     - prose(): the drafted field contains the text of one of the cassette's entries for that capability, loaded from the file and not hard-coded to MARKER;
     - published(): llmDrafted is True;
     - aud(): actorType AI, actor == capability, modelCall True, llmModel == "recorded:mock-llm-model";
     - inv(): unchanged, compared to the none baseline (this is the advisory-invariant re-check);
     - doc-classify: assert the label equals the cassette's label.
   - Also keep the authoritative() before/after equality.

9. Liveness, per LLM-hosting service (counterparty, origination, risk, decision, portfolio, copilot)
   - /api/llm/usage/summary: calls == configuredCalls and calls > 0.
   - Every row fetched per capability reads provider=="recorded". Do not use the unfiltered list; it is capped at 500 rows.

10. Negative control, run AFTER the liveness check
    - Call POST /api/doc-intel/translate with text never recorded.
    - Assert TEXT_TRANSLATED is SYSTEM/engine with modelCall False.
    - Assert the translation ledger row has configured False and error starting "cassette-miss:".
    - Assert origination's (calls - configuredCalls) moved from 0 to 1.

11. Class sweep, in both the configured and recorded profiles
    - Add capability="ubo-graph-resolver" (:631), "financial-spreading" (:660) and "collateral-monitor" (:746).
    - Add aud() for DOC_EXTRACTED (document-intelligence), COMMENTARY_DRAFTED (proposal-commentary) and COPILOT_ASK (actor prefix "copilot:", persona read from the event).
    - Correct the docstring claim at :547 to the true count.

12. Reporting
    - Print "RECORDED profile: cassette source = mock (MECHANISM ONLY — does not close KNOWN-DEFECTS D5)".
    - In docs/KNOWN-DEFECTS.md, keep D5 OPEN, record that the mechanism landed, and correct the "do not need rewriting" (:187-188) and "seventeen" (:33, :182) claims.

ACCEPTANCE
- e2e_llm green, including the negative control flipping.
- e2e_llm_usage, e2e_llm_tls and e2e_smoke unchanged on the default lane, which shows the none path and the overlay change did not regress.
- The full run_regression if capacity allows.
- Report only suite numbers you actually obtained.
- If replay misses at first, the likely cause is the normaliser. Iterate using _misses.jsonl; do not loosen the match tier.

OUT OF SCOPE FOR U1: run_regression lane, lane-aware assertions in other suites, real-provider cassettes, the SHAPE tier, hostile cassettes, the effective-provider endpoint, the master PUT refusal, and fixes for F1/F3/F4/F5.

## Estimated units

6 units: U1 to U5 plus the optional U6. Closing D5a needs U1 to U4. U4 is gated on the owner: it needs the owner's provider key, model choice and consent to send synthetic suite data externally, so no agent can complete it alone. D5b needs U5. U6 (full-gate lane plus a GitHub Actions job; no CI runs any e2e today) is optional. U1 is one agent run of about 450 lines of Java and 250 lines of Python, and e2e_llm gains a third stack boot.
