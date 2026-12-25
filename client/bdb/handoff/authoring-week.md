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
  2. treasury-maker, maker (which must exit 3: waiting), policy-signer (DOA WAITING on FX), treasury-checker, policy-signer again, model-risk, master-checker, maker, master-checker (which must exit 0);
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
| (this one) | this handoff |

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
| maker | DRAFTED 4, SUBMITTED 9, WAITING 4 (exit 3) |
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
- **U2 lane a (DoA org placement).** If a forward merge brings it, assertions 4, 5 and 7 are where a BHD-tier difference would show.

## Generic defect found (proposed base change, not fixed here)

- **`scripts/e2e_overlay_applier.py` raises `H.Abort`, and `scripts/_ai_safety_harness.py` defines no `Abort`.** An intended abort therefore surfaces as an `AttributeError`. The generic `except` still reports a FAIL, so nothing passes wrongly, but the message names the wrong error.

  Proposed change on base: define `class Abort(Exception)` in `_ai_safety_harness.py`, or raise a local one in `e2e_overlay_applier.py`. `e2e_bdb_overlay.py` defines its own `Abort`.
