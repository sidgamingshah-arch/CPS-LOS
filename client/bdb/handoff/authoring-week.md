# Client branch authoring week: handoff

Branch `claude/client-bdb-authoring`. It was cut from `client/bdb` at `d307592d`, whose product code is base `669c599a`. The lane was unattended and followed `handoff/authoring-brief.md`. Where the brief and `BRANCH-PLAN.md` differ, the brief was followed.

**Result.** All three tiers are built. The overlay's uat stage applies to a private ENFORCED stack. It is run in role runs by distinct people, and then proved by `suites/e2e_bdb_overlay.py`: **106 passed, 0 failed, 112 s wall**.

The full regression on a fresh shared stack: **257 suites, 20,745 passed, 0 failed, Overall PASS**. The 256 base suites give 20,639 passed and 0 failed, equal to the reference count.

Every file written is under `client/bdb/**`. Both guards exit 0 on every commit, and no base fault was fixed here.

## What was built, tier by tier

### Tier 1 (items 1–7)

- **`README.md`**:
  - the `overlay/` row now describes the manifest, `content/` and the inputs schema;
  - the old `scripts/` row became `suites/`;
  - new rows for `regression.json`, `perf-targets.json`, `handoff/` and `deploy/`;
  - rule 3 now names every act the overlay performs;
  - a new table, "Overlay content copies", with source `d307592d`.
- **`overlay/content/islamic-finance.json`** is a byte-for-byte copy of `config/jurisdiction-packs/BH-CBB/islamic-finance.json` taken at `d307592d`. `cmp` reports the two files identical, and its sha256 begins `18abf11610b47706`.
- **`overlay/manifest.json`** (`helix.overlay/1`, `name: bdb`, 54 steps; `--validate` exits 0). Its steps, in order:
  - `fx-bhd` runs in both stages and takes its rate from `$input fx.bhd`.
  - The 11 shipped lines (ECRA, RATING_PD_MAP, SCORECARD, LGD, PROVISIONING, NPA_STAGING, DOA_MATRIX, GROUP_GRADE, CDD_TIERS, CONCENTRATION_LIMITS, ASSESSMENT_METHOD):
    - each v1 gets a policy sign-off, then a model-risk sign-off;
    - `ack-rating-pd` (calibration) and `ack-npa-staging` (staging) come before their model-risk sign-offs;
    - PROVISIONING is signed before NPA_STAGING;
    - both DOA sign-offs carry `after: [fx-bhd]`;
    - all of these are uat only.
  - The four Islamic lines are each patched from v1 into a v2 draft, then dual-signed:
    - WORKFLOW_DEFINITION gets `insert-stage` SHARIA_REVIEW after CREDIT_PROPOSAL;
    - PRICING gets `add-block islamic`;
    - CAPITAL_SA gets `add-block islamic`;
    - EXPOSURE_LIMITS gets `set-key release_required_for_utilisation`.
  - `facility-types-islamic` (both stages) adds MURABAHA, IJARA and MUSHARAKA to `CODE_VALUE/FACILITY_TYPE` with `list-add`, matched on `code`.
  - `doc-language-ar` (uat) merges `{active: true}` into `DOCUMENT_LANGUAGE/ar`.
  - `approve-content` approves the content steps.
  - `onboarding-bh` (uat, global) sets `JURISDICTION_AVAILABILITY/BH-CBB {onboarding: true}`, with `after` naming all 30 sign-offs. `approve-onboarding` follows it.
- **`overlay/inputs.schema.json`**: `fx.bhd` (a number above 0), `broker.{baseUrl, host, buyerId}` and `data.{baseUrl, host}`. `additionalProperties` is false throughout. The inputs file itself is generated in a temporary work directory and deleted; it is never committed.
- **`regression.json`**: one entry, `e2e_bdb_overlay`. `run_regression.py --list` shows 257 suites, with this one at #256, before `e2e_lifecycle_rekyc`.
- **`perf-targets.json`**: `config/perf/targets.json` with only its `note` changed. It is a reference measurement, the endpoint map waits for OPEN-QUESTIONS 6, and `perf_load_suite.py --selftest --targets client/bdb/perf-targets.json` passes.
- **`suites/e2e_bdb_overlay.py`** covers assertions S1, S2 and 1–14. It runs on a private ENFORCED stack (`_ai_safety_harness.Stack`, OS-assigned ports, gateway `HELIX_AUTH_ALLOW_DEV_SECRET=true`), and each role run uses that person's own bearer. The run, in order:
  1. a plan;
  2. treasury-maker, maker (exit 0, `onboarding-bh` WAITING; the `--check` after it must exit 3), policy-signer (DOA WAITING on FX), treasury-checker, policy-signer again, model-risk, master-checker, maker, master-checker (which must exit 0);
  3. a re-run of each of the six roles, which must be all SKIPPED;
  4. a production plan, where only `fx-bhd`, `facility-types-islamic` and `approve-content` are not SKIPPED_BY_STAGE;
  5. the checks of the result;
  6. the IN-RBI / AE-CBUAE canon and an IN-RBI probe deal, both byte-identical across the whole run;
  7. both branch guards.
- **`BRANCH-PLAN.md`**, changed only where the brief allows:
  - the ConfigService anchors in §5.2 and §8 (calibration `:770-776`, staging `:777-784`, automated-decision preview `:750-757`);
  - step 5's `stages` set to `["uat"]`;
  - a new §5.6, "Authored in the authoring week".

### Tier 2 (items 8, 9)

- **Step 5 at uat.** `sharia-review-policy` applies `/masters/1/payload` and is approved in `approve-content`. Assertion 12 shows it ACTIVE with that payload and covered by `--check`.
- **Assertion 7, the Murabaha probe through the Sharia gate.**
  - **Before the grants:** the seed gave no one SHARIA_BOARD.
  - **The grants (a suite fixture, never the manifest):**
    - config.admin re-submits the ACTOR_ROLE records of legal.counsel and lie.engineer, each with its own payload and SHARIA_BOARD appended;
    - config.checker approves them;
    - the RBAC caches of decision and workflow are then invalidated.
  - **The probe** is a BHD MURABAHA of 2,000,000 over 12 months, rated, capitalised and priced.
  - **What the route did:**
    - it was refused 409 `SHARIA_APPROVAL_REQUIRED`;
    - credit.ops convened the review;
    - after one opinion the route was still refused and the verdict was IN_REVIEW;
    - after the second opinion the verdict was APPROVED;
    - the route was then 200, its approvers equal to the two scholars.
  - **Figures:** the rating, pricing and capital were byte-identical from before the convene to after the route.
  - **No other refusal:** there was no DOA or norm refusal on the BHD tiers, so the uat stage does route a BHD deal.

### Tier 3 (items 11, 12)

- **Steps 6 and 7 at uat, on the contract stubs** (`scripts/commodity_broker_stub.py` and `scripts/external_data_stub.py`, both on OS-assigned ports):
  - `broker-uat`: `COMMODITY_BROKER/BDB_UAT_BROKER`, plus `broker-egress-uat` (channel BROKER);
  - `data-<domain>-uat`: `EXTERNAL_DATA_PROVIDER/BDB_UAT_<DOMAIN>` for BH_CR_REGISTRY, BH_CREDIT_BUREAU and BH_EKYC, plus `data-egress-uat` (channel DATA);
  - `approve-uat-connectors`;
  - `data-routing-<domain>-uat`, each `after` its provider;
  - `approve-data-routing`.
- **Assertion 13** checks the result:
  - the broker record and the provider records are ACTIVE;
  - the hub's registry lists the providers as callable, with egress source MASTER;
  - a BH_CR_REGISTRY fetch through the hub LANDED.

  The broker is proved as records only. No purchase is made.
- **`deploy/bdb.properties`** sets `helix.portfolio.reporting-currency=BHD` and the three jurisdiction-currency maps, each `IN-RBI=INR,AE-CBUAE=AED,BH-CBB=BHD`. It has no `helix.deployment.*` key and no secret.
- **Assertion 14**, on a second private boot of config, limit, portfolio and decision with `SPRING_CONFIG_ADDITIONAL_LOCATION=file:<abs path>`:
  - every service booted;
  - `GET /portfolio/api/portfolio/summary` states `reportingCurrency` BHD;
  - without the file, the first stack states INR.

### Not authored

- **Step 10P** (Arabic documents at production), by Decision 10.
- **Steps 3P, 5P, 6P / 7P, 8, 9, 10L, 11, 12P and 13**, and the scholars' grants, which wait for the bank (BRANCH-PLAN §5.6).

## Every commit

| Commit | What |
|---|---|
| `e348b7c` | README rows, rule 3, and the Islamic-finance content copy |
| `363c80e` | the overlay manifest (uat stage), its inputs schema, the regression entry and the perf targets |
| `9aa660d` | `e2e_bdb_overlay`: the overlay applied to a private ENFORCED stack and proved |
| `e2fea46` | `deploy/bdb.properties` and its boot proof (assertion 14) |
| `f9efbf5` | steps 6 and 7 at uat on the contract stubs (assertion 13) |
| `7d916c5` | BRANCH-PLAN line references, step 5 at uat, §5.6; the README `deploy/` row |
| `87dbdb8` | this handoff (round 1) |
| `0c4c104` | round 2: inputs schema and README (cba-content-1, cba-content-2) |
| `5d76561` | round 2: suite checks that can fail (bdb-suite-1..4, 6a; cba-content-1/2) |
| `06e1c6d` | round 2: handoff corrections and the Round 2 section (bdb-suite-5, 6b) |
| `53b07a7` | round 2: forward merge of `origin/client/bdb` (`fc830e39`), approved once by the owner |
| `27c15e0` | round 2: merged-tip counts in this handoff |
| `14fe556` | the authoring week merged into `client/bdb` at `c6b342a` (the forward merge of `product/base` `3c0195e4`) |
| `a0bcc5f` | forward merge of `product/base` `18633f70` (`3c0195e4..18633f70`), no conflict |
| `7e9b4c3` | the row above and the section "Forward merge of product/base `18633f70`" |
| `2e0fad5` | forward merge of `product/base` `d9b35f06` (`18633f70..d9b35f06`), no conflict |
| `c5867fa` | the row above and the section "Forward merge of product/base `d9b35f06`" |
| (this one) | the full regression of the forward merge at `c5867fa`, recorded in that section, and its report under `handoff/regression/` |

## Verification

| # | Command | Result |
|---|---|---|
| 1 | `mvn -q -DskipTests -Dmaven.compiler.release=21 clean package` (the JDK here is 21) | exit 0 |
| 2 | `python3 scripts/apply_overlay.py --validate client/bdb/overlay/manifest.json` | exit 0, "valid (54 steps)" |
| 3 | `python3 scripts/check_client_content.py --ref client/bdb` after every commit | exit 0, 0 hits |
| 3 | `python3 scripts/check_overlay_thin.py --ref client/bdb` (base `origin/product/base`) after every commit | exit 0, 0 problems (31 changed paths at the last commit) |
| 4 | `python3 scripts/perf_load_suite.py --selftest --targets client/bdb/perf-targets.json` | exit 0, PASS |
| 5 | `python3 client/bdb/suites/e2e_bdb_overlay.py` | run 1 (Tiers 1 and 2): 93 passed, 0 failed, 79 s<br>run 2 (+ item 12): 96 passed, 0 failed, 108 s<br>run 3 (+ item 11): **106 passed, 0 failed, 112 s** |
| 6 | `bash scripts/run-all.sh` on a fresh `HELIX_DATA_DIR`, then `python3 scripts/run_regression.py` | run-all exit 0; regression Overall PASS: 257 suites, 20,745 passed, 0 failed, about 94 min of suite time (started 19:07 UTC)<br>• base suites: 256, 20,639 passed, 0 failed (= reference)<br>• `e2e_bdb_overlay` through the hook (#256, before `e2e_lifecycle_rekyc`): 106 / 0, 111 s<br>• neighbours: `e2e_overlay_applier` 65 / 0 · `e2e_bahrain_pack` 52 / 0 · `e2e_islamic_finance` 74 / 0 · `e2e_base_posture` 31 / 0 · `e2e_jurisdiction_availability` 22 / 0 · `e2e_channel_intake_safeguards` 83 / 0 (no rerun needed)<br>• the report under `regression-reports/` is outside `client/bdb/` and was not committed; the shared stack was stopped |
| 7 | new files outside `client/bdb/` | none (`check_overlay_thin` lists every changed path under `client/bdb/`) |

**Role runs in run 3** (the `done:` line of each):

| Run | `done:` |
|---|---|
| treasury-maker | PROPOSED 1 |
| maker | DRAFTED 4, SUBMITTED 9, WAITING 4 (exit 0; the `--check` after it exits 3) |
| policy-signer | SIGNED 14, WAITING 1 (`sign-doa-policy` waiting on `fx-bhd`) |
| treasury-checker | APPROVED 1 |
| policy-signer, again | SIGNED 1, SKIPPED 14 |
| model-risk | ACKNOWLEDGED 2, SIGNED 15 |
| master-checker | APPROVED 2, SKIPPED 2 |
| maker | SKIPPED 13, SUBMITTED 4 |
| master-checker | APPROVED 2, SKIPPED 2 (exit 0) |
| every re-run | only SKIPPED |

The fetch the guards needed was `git fetch origin product/base client/bdb`. It created remote-tracking refs only and merged nothing.

`origin/product/base` is now `80885914`, newer than the cut. Nothing from it was merged. The thin check compares against the merge base.

## What was cut, and why

Nothing in Tiers 1–3 was cut.

- **Step 10P** is not authored, by Decision 10 (the brief's item 10).
- **The broker** is proved as records and egress only, with no commodity purchase. A purchase needs a decided, CAD-complete Murabaha, which the brief did not ask for. `e2e_commodity_murabaha` proves that flow on base.

## Decisions taken

The brief's Decisions 1–10 apply as written. In particular:
- people are not in the manifest;
- production gets only `fx-bhd`, `facility-types-islamic` and `approve-content`;
- step 5 is uat only;
- step 9 is not authored;
- the default language stays `en`;
- the properties file carries no `helix.deployment.*` key;
- nothing was fixed in base and nothing was merged;
- step 10P is not authored.

Each decision below took the most conservative option, and each is listed again as an open question.

11. **The broker and the data hosts differ.** An `LLM_EGRESS_ALLOWLIST` record's key is its host, so a broker and a data stub on the same loopback host would share one record, and that record would carry both channels. The suite therefore runs the broker on `localhost` and the data stub on `127.0.0.2`, which keeps one record per channel. The manifest takes both hosts from `$input`.
12. **The suite waits for the egress cache instead of invalidating it.** The cache expires after 10 s, and no SERVICE door was used.
13. **The Tier 3 values are placeholders that say UAT:**
    - `unitCost` 0.0 BHD, quota 100 per MONTH;
    - `refreshDays` as the seeded stub providers have them (90 / 30 / 30);
    - the licence and coverage strings say "UAT only";
    - `buyerId` is an input, never a literal;
    - the broker's commodities are the stub's (COPPER, ALUMINIUM);
    - each routing record names only the UAT provider. It replaces the seeded STUB order, and no fallback was invented.
14. **Step 6 is authored at uat although BRANCH-PLAN says "only if used".** It is uat only and points at the contract stub, so it commits the bank to nothing. 6P waits for OPEN-QUESTIONS 9.
15. **The fx.bhd rate is not authored.** The suite derives a test rate from the store's own USD rate (USD × 2.6596, else 221.0). The manifest only names the input. The rate is the treasury function's.
16. **The content copy cites `d307592d` as its source**, the cut commit, not the base commit it came from.

## Open questions (the defaults above apply until answered)

- **Q1. Scholars and governance in the overlay.** Default: they stay Master Data acts by the bank's ACCESS_ADMIN. The suite grants SHARIA_BOARD as a fixture, which narrows BRANCH-PLAN §5.2 step 5.
- **Q2. The FX base of a production store.** Default: INR, with BHD quoted against it. It must be decided before the production store first boots.
- **Q3. The deployment's default jurisdiction.** Default: IN-RBI, as shipped.
- **Q4. Step 10P.** Default: not authored until the bank supplies, or names a reviewer for, its Arabic labels.
- **Q5. One egress host per channel (decision 11).** Should a deployment where one host serves both broker and data keep one record with two channels? The overlay can only express that as a single step.
- **Q6. The uat connector values (decision 13).** Are a zero unit cost and the stub's commodity list acceptable for uat, or should uat carry the bank's contracted figures?
- The branch's own eleven questions (`OPEN-QUESTIONS.md`) still gate:
  - 1: step 10L;
  - 3: the capital block;
  - 4: 5P;
  - 5: the exposure key;
  - 6: the endpoint map;
  - 7: step 8;
  - 8: step 9;
  - 9: 6P / 7P;
  - 10: 3P and 13;
  - 11: the whole order.

## Risks

- **Time.** The suite takes 112 s against the hook's 900 s timeout. It boots two stacks (the second for assertion 14).
- **Base moves under the copy.** `content/islamic-finance.json` is a copy (R3). Each forward merge should compare it with base's file and decide.
- **The seeding race.** `settled()` waits until config.db is quiet for 3 s, and an unsettled store aborts as a FAIL.
- **The guards need refs.** Assertion 9 needs `client/bdb` and `origin/product/base` in the checkout, so a shallow checkout fails it, by design.
- **The 127.0.0.2 loopback.** The data stub binds `127.0.0.2`, which Linux routes to loopback. On a host where that address does not answer, assertion 13 fails at the stub's start.
- **U2 lane a (DoA org placement).** If a forward merge brings it, assertion 7 is where a BHD-tier difference shows. Since round 2 it pins the route itself (pack code and version, the 2,000,000 BHD exposure in the matrix currency, the seeded ladder's authority and the decision mode), so a changed route fails it, not only a refusal. Assertions 4 and 5 cover the DOA_MATRIX lines and their sign-offs, not a route.

## Generic defect found (proposed base change, not fixed here)

- **`scripts/e2e_overlay_applier.py` names `H.Abort`, and `scripts/_ai_safety_harness.py` defines no `Abort`** (corrected in round 2, bdb-suite-5).
  - Python evaluates `except H.Abort` (`e2e_overlay_applier.py:477`) when ANY exception reaches that handler, so every exception there, an intended abort or any other, becomes an `AttributeError`.
  - The `except Exception` at `:480` is never consulted, so no "the suite ran to completion" FAIL is recorded.
  - `main()` raises after its `finally`, so no `N passed, M failed` line is printed.
  - `run_regression.py` marks the suite failed only by its non-zero exit. So nothing passes wrongly, but the report shows no counts and the wrong error.
  - Shown by a scratch script run outside the repository (a planted `ValueError` through the same handler shape: "AttributeError escapes: module '_ai_safety_harness' has no attribute 'Abort'").

  Proposed change on base: define `class Abort(Exception)` in `_ai_safety_harness.py`, or raise a local one in `e2e_overlay_applier.py`. Proof of the change: with `Abort` defined, a planted refusal through the same handler prints `0 passed, 1 failed` (the same scratch check with `Abort` defined). `e2e_bdb_overlay.py` defines its own `Abort`.
- **`e2e_overlay_applier.py`'s `PACK_TYPES` is not the seeder's** (round 2, bdb-suite-2). It names RATING_LGD, KYC_CDD and REPORTING, which RulePackSeeder does not seed, so those canon entries are constant nulls. It misses SCORECARD, LGD_MAP, GROUP_GRADE and CDD_TIERS. It also reads one active head per type, so IN-RBI's second WORKFLOW_DEFINITION line and the inactive drafts are never compared. Proposed change on base: the 16 seeded types, every version from `GET /config/api/rulepacks/history`, and an assertion that each type answers at least one version, as `e2e_bdb_overlay` now does.
- **`apply_overlay.py` resolves every `$input` before the stage filter** (round 2, cba-content-1). So `--stage production` with production inputs only (`{fx: {bhd}}`) exits 2 with `$input 'broker.baseUrl' is not in --inputs`, and `docs/OVERLAYS.md:62` does not hold. Proposed change on base: resolve `$input` only for steps in the run's stage, and keep `--validate` checking the shape of every step. Until then a production inputs file carries `broker.*` / `data.*` placeholders (README rule 5, the inputs schema), and assertion 10 expects the exit 2. Flip that check to exit 0 when base changes.
- **Two whole-payload `master` steps on one record never converge** (round 2, cba-content-2). Proposed base check: `validate_manifest`, once inputs are resolved, refuses two whole-payload `master` steps in one stage that resolve to the same (type, recordKey, jurisdiction). `e2e_bdb_overlay` S2 shows the collision for equal broker / data hosts.

## Round 2 — integration review

The integrator reviewed `87dbdb89`, with an adversarial verifier per area. There was no high-severity finding, and all 8 findings were confirmed. Each was fixed on this branch under `client/bdb/` only; the base changes they point to are proposed in "Generic defect found".

| Finding | Change | Proof |
|---|---|---|
| **cba-content-1** (low): production cannot run with production inputs | `inputs.schema.json` (top level, `broker`, `data`) and README rule 5 say a production inputs file still carries `broker.*` / `data.*` placeholders, never applied at production. Assertion 10 also plans `--stage production` with an fx-only inputs file and expects exit 2 naming `broker.baseUrl`, labelled the known base limitation. The base change is proposed. | Reproduced offline before the fix (`INVALID: $input 'broker.baseUrl' is not in --inputs`, exit 2). The new check passes and wrote nothing (audit marks unchanged). |
| **cba-content-2** (low): equal broker / data hosts never converge | The schema's `broker.host` / `data.host` and README rule 5 say the hosts must differ. S2 resolves the manifest through `apply_overlay.load` twice: distinct hosts give no collision, equal hosts make `broker-egress-uat` and `data-egress-uat` collide. The base check is proposed. | Both S2 checks pass, and the equal-host check finds exactly that pair. |
| **bdb-suite-1** (low): the probe's "rated, capitalised and priced" check could never fail | The probe is built by `make_probe_deal`, each step status-checked (a refusal is an `Abort` naming the step). The check reads real values: a grade, `confirmed` true, a recommended rate, an RWA. | Mutation in the suite: a second probe deal whose rating is confirmed by rm.user (no confirming authority) must abort with "rating confirm was refused". It does. |
| **bdb-suite-2** (low): the canon missed four seeded types and compared nulls | `CANON_TYPES` is the seeder's 16 types (`RulePackSeeder` `seedRbi` / `seedCbuae`). The snapshot is every version from `/config/api/rulepacks/history` (id, code, version, active, basedOnVersion, both signatures, payload). Each type must answer at least one version for IN-RBI and AE-CBUAE; NPA_STAGING's unsigned v1 answers too, so no exception was needed. The base defect is proposed. | Both "every canon type answers" checks pass. The canon is byte-identical across the whole run. |
| **bdb-suite-3** (medium): the safety-net `after` lists were not pinned | S2's `shape_problems`: `onboarding-bh.after` is exactly the 30 signoff ids, both doa sign-offs are `after ["fx-bhd"]`, and each pack-patch has `base {code: PATCHED[type], version: 1}`. The maker's WAITING list is parsed and compared as a set with the signoff ids. | Three in-suite mutations (onboarding cut to `fx-bhd`, the doa `after` removed, a patch based on v2) each fail the check. On disk, a temp copy of the manifest with `onboarding-bh.after: ["fx-bhd"]` passes `apply_overlay --validate` ("valid (54 steps)") but fails S2: `onboarding-bh.after is not exactly every signoff step`. |
| **bdb-suite-4** (low): assertion 4 checked only the patched key | `expected_v2` builds each v2 from v1 and the copied content alone (never from the manifest's ops): PRICING / CAPITAL_SA add `islamic`, EXPOSURE_LIMITS sets the release key, WORKFLOW_DEFINITION inserts the stage after CREDIT_PROPOSAL. The live v2 must equal it. | Per line: v1 under the step's own ops equals the expectation, and with a stray `set-key` it does not. The live comparison passes for all four lines. |
| **bdb-suite-5** (low): the generic defect text was wrong | "Generic defect found" rewritten: `except H.Abort` turns every exception into an `AttributeError`, the generic handler is never reached, no counts line is printed, and the suite fails only by its exit code. The proposed change is kept. | A scratch reproduction prints "AttributeError escapes". With `Abort` defined, a planted refusal prints `0 passed, 1 failed`. |
| **bdb-suite-6** (low): (a) assertion 7 could show only a refusal; (b) the maker's exit code was misstated | (a) `routing_on_ladder` pins the route: `doaPackCode cbb_doa_matrix_illustrative` v1, `routedExposure` 2,000,000, `matrixCurrency` / `dealCurrency` BHD, the seeded ladder's authority for the decision's grade and amount (above it only with a stated escalation: a deviation, below hurdle, a rating escalation, or a lifted exposure-norm escalation), and `decisionMode` COMMITTEE for a committee-class tier, else SINGLE_SIGNATORY. The Risks line is reworded. (b) The text now says the maker's first run exits 0 and the `--check` after it exits 3. | Observed: AA at 2,000,000 BHD routes to RM_HEAD, SINGLE_SIGNATORY, rule `amount <= 2000000 and grade >= BBB -> RM_HEAD`. The check can fail: the first draft, which read the norm section's always-present escalation record as an escalation, failed on this route. It now reads its `lifted` flag. |

**Where the review was not followed literally.**
- **bdb-suite-6(a): no `fxSnapshot` naming BHD.** The finding asked for `routingBasis.fxSnapshot` naming BHD. A BHD deal under the BHD matrix converts nothing, and decision pins an FX snapshot only when FX was used (`DecisionService.java:885-890`). So the check asserts that both currencies are BHD and that there is NO `fxSnapshot`. A snapshot appearing would mean an unexpected conversion.
- **bdb-suite-2: no exception for NPA_STAGING.** Its unsigned v1 is in the history, so every type, NPA_STAGING included, must answer at least one version.

**Counts.**
- `e2e_bdb_overlay`: **129 passed, 0 failed, 99 s wall** (round 1: 106 / 0, 112 s).
- `apply_overlay --validate` exit 0 (54 steps).
- `check_client_content --ref client/bdb`: 0 hits after every round-2 commit.
- `check_overlay_thin --ref client/bdb`: 0 problems after every round-2 commit.
- Q6 stays on its default, as the review asked.

**The forward merge of `origin/client/bdb` (`fc830e39`) is done: `53b07a7`.** This session's permission check refused it first. It ran once, as a single command, with the owner's explicit one-time approval. That command also confirmed that `origin/product/base` (`0e5bdbc`) contains `0e5bdbc1`. The merge brings U2 lane a's DoA org placement and the U3-U5 briefs (40 files). No conflict, and no file under `client/bdb/**` was changed by it.

**After the merge (on `53b07a7`):**
- `check_client_content --ref client/bdb`: 0 hits. `check_overlay_thin --ref client/bdb`: 32 paths, 0 problems.
- `mvn -DskipTests clean package`: exit 0.
- `e2e_bdb_overlay` on its own: **129 passed, 0 failed, 111 s wall**. U2 lane a does not move the BHD route: assertion 7 still routes the AA deal at 2,000,000 BHD to RM_HEAD, SINGLE_SIGNATORY, under `cbb_doa_matrix_illustrative` v1.
- **Full regression on the merged tip** (fresh data directory, `run-all.sh`, then `run_regression.py`; git sha `53b07a77ef3b`): **259 suites, 20,922 passed, 0 failed, Overall PASS**, 99 min.
  - Base suites (all except `e2e_bdb_overlay`): 258 suites, 20,793 passed, 0 failed. This is not comparable with the round-1 reference (256 / 20,639 / 0) because the merge adds base suites, `e2e_org_routing` (109 / 0) and `e2e_org_rollups` (52 / 0) among them.
  - Neighbours: `e2e_overlay_applier` 65 / 0, `e2e_bahrain_pack` 52 / 0, `e2e_islamic_finance` 74 / 0, `e2e_base_posture` 31 / 0, `e2e_jurisdiction_availability` 22 / 0, `e2e_channel_intake_safeguards` 83 / 0.
  - `e2e_bdb_overlay` in the regression hook (before the rekyc suites): 129 / 0, 111 s.
  - The report files went to scratch, not into the repo. The stack was stopped afterwards.

## Forward merge of product/base `18633f70`

**`a0bcc5f`** merges `product/base` `18633f70` into `client/bdb` `14fe556`. None of `3c0195e4..18633f70` was recorded here before (`c6b342a` brought `3c0195e4`):
- `3c0195e4..d94c71d7`: U3 lane d (Account Aggregator consents) with its round-2 review; base regression 261 suites, 21,200 passed, 0 failed.
- `d94c71d7..21be64df`: U3 lane e, the U1 lane c owner answers, the E4-E8 roadmap entry and batch 1 (U3 lanes c, a, f; U4 lanes a-d; U5 lanes c, d); base regression at `8fed3b07`: 274 suites, 23,126 passed, 0 failed.
- `21be64df..18633f70`: batch 2 (U3 lane b; U4 lanes f, e; U5 lane b), the integrator's commits after it, and the batch-2 report (at `e803e578`: 278 suites, 23,937 passed, 1 failed, the pre-existing `e2e_case_isolation` copilot-intent defect, 151 / 0 re-run alone).

**Conflicts: none.** No file under `client/bdb/**` changed, and the tree outside it equals `product/base` `18633f70`. The overlay tooling (`apply_overlay.py`, `e2e_overlay_applier.py`, `_ai_safety_harness.py`, `docs/OVERLAYS.md`, both guards) is unchanged in the range, so "Generic defect found" still stands. `overlay/content/islamic-finance.json` still equals base's `config/jurisdiction-packs/BH-CBB/islamic-finance.json` (sha256 `18abf11610b47706`), so the R3 risk needs no decision this time.

**On `a0bcc5f`:**
- `check_client_content --ref client/bdb`: 0 hits. `check_overlay_thin --ref client/bdb --base origin/product/base`: 32 paths, 0 problems. Both selftests PASS.
- `check_migration_parity`, `check_pinned_supply_chain`, `py_compile scripts/*.py`: OK. `run_regression.py --list`: 279 suites, no duplicate, `e2e_bdb_overlay` 278th, `e2e_lifecycle_rekyc` last.
- `apply_overlay --validate`: valid (54 steps). `perf_load_suite --selftest --targets client/bdb/perf-targets.json`: PASS.
- `mvn -q -DskipTests -Dmaven.compiler.release=21 clean package`: exit 0. Frontend `npm ci`, `tsc --noEmit`, `npm run build`: exit 0, and every `*:selftest` passes.
- Generated files: the HTTP client inventory is up to date, and `build_sbom.py --skip-maven` changed only the AI-BOM's wall-clock `generatedAt`, which was not committed.
- Not run here: `e2e_bdb_overlay` and the full regression on the merged tip.

## Forward merge of product/base `d9b35f06`

**`2e0fad5`** merges `product/base` `d9b35f06` into `client/bdb` `7e9b4c3`. None of `18633f70..d9b35f06` was recorded here before (`a0bcc5f` brought `18633f70`):
- `18633f70..a9113aa4`: batch 3 (U5 lane a; the round-3 and round-4 deltas of U3 lane c and U4 lanes b-f; U5 lane e), the integrator's commits after it, and the batch-3 report (at `c0312012`: 280 suites, 24,504 passed, 0 failed).
- `a9113aa4..e4b03bcd`: batch 4 (the last U4 lane e and f merges; U5 lanes a and f through round 6), merged into batch 5 at `70e0165a`; the batch-4 report (at `a64e9488`: 281 suites, 24,834 passed, 0 failed).
- the rest up to `d9b35f06`: batch 5 (the doors that outlast the default gateway route moved to the `-long` routes; U5 lanes a and f round 7; docs, the held roadmap) and its two regressions at `a403edd0` (281 / 281 suites, 24,838 passed, 0 failed; the gating run 280 / 281, its one failure the intermittent `e2e_module_failover` FinExtract drill timing, MH-4, 244 / 0 re-run alone).

**Conflicts: none.** No file under `client/bdb/**` changed in the range, and the tree outside it equals `product/base` `d9b35f06` (`git diff d9b35f06 HEAD -- . ':!client/bdb'` is empty). The overlay tooling (`apply_overlay.py`, `e2e_overlay_applier.py`, `check_overlay_thin.py`, `check_client_content.py`, `docs/OVERLAYS.md`, the CI workflow) is unchanged; `run_regression.py` changed only in its `SUITES` list (three new suites, four descriptions), its client hook untouched. `overlay/content/islamic-finance.json` still equals base's `config/jurisdiction-packs/BH-CBB/islamic-finance.json` (sha256 `18abf11610b47706`), so the R3 risk needs no decision this time. Base changed two sources of the verbatim copies (`docs/PRODUCT-ROADMAP.md`, `docs/handoff/lane-a.md`); the copies stay at `aa72df5f` by design.

**On `2e0fad5`:**
- `check_client_content --ref client/bdb`: 0 hits. `check_overlay_thin --ref client/bdb --base d9b35f06`: 32 paths, 0 problems. Both selftests PASS.
- `check_migration_parity`, `check_pinned_supply_chain`, `check_http_client_timeouts`, `py_compile scripts/*.py client/bdb/suites/*.py`: OK. `check_iso_controls`: 93 + 38 controls, 0 problems. `check_deploy_templates`: 38 checks, 0 findings.
- `run_regression.py --list`: 282 suites (281 base), no duplicate, `e2e_bdb_overlay` 281st, `e2e_lifecycle_rekyc` last.
- `apply_overlay --validate`: valid (54 steps). `perf_load_suite --selftest --targets client/bdb/perf-targets.json`: PASS.
- `mvn -q -DskipTests -Dmaven.compiler.release=21 clean package`: exit 0. Frontend `npm ci`, `tsc --noEmit`, `npm run build`: exit 0, and all ten `*:selftest` pass.
- Generated files: the HTTP client inventory is up to date, and `build_sbom.py --skip-maven` changed only the AI-BOM's wall-clock `generatedAt`, which was not committed.
- The full regression, `e2e_bdb_overlay` included, ran on the next commit, `c5867fa` (below).

**Full regression on `c5867fa`** (git sha `c5867fa112e026588c51eb2797a6e5a5bf59e325`; a clean build of that tip, a fresh data directory and stack, then `run_regression.py`, started 15:18:09Z, 6,211 s, about 104 min):
- **Overall PASS: 282 suites, 282 passed, 0 failed; 24,967 assertions passed. Failing: none.**
- Client overlay suite: passed: e2e_bdb_overlay 129 passed, 0 failed, 87.9 s. It ran second to last, ahead of e2e_lifecycle_rekyc, which still ran last (17/0) as the client hook requires.
- Base posture, live: passed: e2e_base_posture.py --live ran first on the fresh, untouched stack (15:18:06Z): 35 passed, 0 failed, exit 0. Log: /tmp/claude-0/s/677575430319/scratchpad/bdb-fwd4/fullreg_base_posture_live.log
- Base suites (all except `e2e_bdb_overlay`): 281 suites, 24,838 passed, 0 failed, the same count as base's own batch-5 regression at `a403edd0` (281 / 281, 24,838 passed).
- Neighbours: `e2e_overlay_applier` 65 / 0 · `e2e_bahrain_pack` 52 / 0 · `e2e_islamic_finance` 74 / 0 · `e2e_base_posture` 35 / 0 · `e2e_jurisdiction_availability` 22 / 0 · `e2e_channel_intake_safeguards` 83 / 0.
- Failed in the full run and passed alone: none. No suite failed, so none was re-run alone; `e2e_module_failover`, whose FinExtract drill bound is the intermittent MH-4, passed in the run (244 / 0).
- The report is committed this time, as the harness wrote it: `client/bdb/handoff/regression/20261226T151809.json` and `20261226T151809.md` (their `git_sha` is the short `c5867fa112e0`). The stack was stopped by pid afterwards, and the working tree was clean after the run.
