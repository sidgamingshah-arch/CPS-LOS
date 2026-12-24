# Client branch authoring week: brief

**The client overlay manifest, its suite and its perf targets.** This lane works on the client branch `client/bdb` only. It turns `client/bdb/BRANCH-PLAN.md` §5 into files: the `helix.overlay/1` manifest that brings the BH-CBB pack into force for BDB, a byte-for-byte copy of the base content that the manifest applies, the client suite `e2e_bdb_overlay` that applies it to a private ENFORCED stack and proves the result, `client/bdb/regression.json`, and `client/bdb/perf-targets.json`.

**Branch, block, handoff.**
- **Branch:** `claude/client-bdb-authoring`, cut at `<cut>`, which is a commit on the `client/bdb` line. Your session prompt names `<cut>`, the reference green count and the commit trailer. Do not invent any of them.
- **Migration:** none. **Seeder:** none. Config `@Order` 20–37, 40, 42, 43 and 60 are taken, and 44–62 are claimed by the product lanes (U3 44–49, U4 50–55, U5 56–59, 61, 62). This lane claims no order. It uses no migration block: the product blocks are U3 460–519, U3b / U4 470–479 and 520–579, U5 580–639, and this lane takes none of them.
- **Services touched:** none. No file outside `client/bdb/**` changes (R2; `scripts/check_overlay_thin.py` enforces it).
- **Suite:** `e2e_bdb_overlay` (`client/bdb/suites/e2e_bdb_overlay.py`), listed in `client/bdb/regression.json`.
- **Depends on:** U1 merged forward into `client/bdb`, which is done. `d0cbe561` merges base `669c599a`, and `scripts/apply_overlay.py` there is the one U1 lane a shipped (1315 lines, identical to base `cd91fc72`). It depends on no in-flight lane.
- **Handoff:** `client/bdb/handoff/authoring-week.md`. The integrator commits this brief at `client/bdb/handoff/authoring-brief.md`.

**Read these before you write anything:**
- `client/bdb/BRANCH-PLAN.md` §5 (the tree, the manifest order, the role sequence, the ten assertions) and §6–§9. This brief implements §5. Where they differ, this brief wins, because it was measured on the tool as built.
- `client/bdb/README.md` (the five rules) and `client/bdb/OPEN-QUESTIONS.md` (the eleven questions).
- `docs/OVERLAYS.md` (the tool as built: §1 running it, §2 the format, §3 roles and the receipt, §4 pack patches, §5 modes, §7 rules R1–R4).
- `docs/handoff/u1-lane-a.md` ("Decisions", and Round 3 on the seeding race).
- `scripts/e2e_overlay_applier.py`. It is the model for this suite: a private ENFORCED stack, a bearer per person, the tool run as a subprocess, audit marks, and the canon snapshot.
- `CLAUDE.md`, which is binding.

**The client name.** This branch is the one place the client may be named: in `client/bdb/**`, in your commit messages and in your handoff. `scripts/check_client_content.py` in client mode skips `client/bdb/`, holds every other tracked path to the base rule (a deny-pattern hit fails it) and fails any other `client/<x>/` directory (`check_client_content.py:159-183`). So never put the client name, or the deny patterns of `scripts/client_content_policy.json`, in any path outside `client/bdb/`. That includes a temp file or a stack label you commit. Do not name any other client anywhere.

## What exists already

Every anchor below was measured at `client/bdb` `d0cbe561` (base `669c599a`), with the tool cross-checked against base `cd91fc72`. Re-check each one verbatim at `<cut>`.

- **The client tree.** `client/bdb/README.md` (64 lines). Two rows are stale: `:12` says `overlay/` is *(coming)*, and `:13` reads "`scripts/` *(coming)* | `e2e_bdb_overlay_posture.py`". Rule 3 (`:57-60`) still ends "or a jurisdiction profile switch". `BRANCH-PLAN.md` §2 (`:72-74`) asks for the `scripts/` row (`:13`) and Rule 3 to be corrected in the first authoring commit. The stale `overlay/` row (`:12`) is this brief's addition. `OPEN-QUESTIONS.md` has 92 lines. `client/bdb/docs/` holds 20 verbatim copies with their sha256 (`README.md:25-46`). No `overlay/`, `suites/`, `regression.json` or `perf-targets.json` exists yet.
- **The tool** (`scripts/apply_overlay.py`).
  - Basics: `CONTRACT` `:30`, `STAGES` `:32`, `KIND_ROLES` `:35-46`, `NOT_PROVED = {module-setting}` `:48`, `PREVIEW_TYPES` `:50`, `GOVERNED_TYPES` `:57` (ACTOR_ROLE, LOGIN_POLICY and four more), `ROLE_AUTHORITY` `:58-68`, `MASTER_OPS` / `PACK_OPS` `:70-71`.
  - References: `_walk_refs` `:225` resolves `$file` / `$input` anywhere in a step. A `$file`'s content is NOT walked again, so a `$input` inside a content file is never resolved. Keep every `$input` in the manifest itself. `_resolve_file` `:235` takes a relative path under the manifest's directory and a JSON pointer. `_resolve_input` `:257` takes dotted keys into objects only, never list indexes.
  - Validation: `validate_manifest` `:303` accepts exactly these top-level fields: contract, name, description, illustrative (a boolean) and steps. Each step's `after` must name EARLIER steps, and `stages` must be drawn from uat / production. `_validate_kind` `:360`: a `pack-patch` may name `base: {code, version}` (`:415`).
  - In-force rules: `in_force` `:720` (a master is ACTIVE with exactly the wanted payload; a master-approve is in force when all its targets are). `approve_targets` `:751` (explicit `steps`, else every EARLIER master / master-patch step in the stage). `waiting_on` `:756`.
  - Production rules: `production_refusals` `:760` refuses an `illustrative:true` payload (the MERGED payload for a master-patch) and a pack-patch or a named signoff over a seeded illustrative version. `seeded_illustrative` `:599` (`createdBy "seed"` and a code containing `illustrative`).
  - Role runs: `run_role` `:844`. A maker or master-checker run whose steps touch a GOVERNED type refuses the whole run unless the person holds ACCESS_ADMIN (`:854-862`).
  - A master-approve whose target has no pending record reports "nothing pending" and is SKIPPED, not refused (`:961-980`).
- **The tool's proof** (`scripts/e2e_overlay_applier.py`).
  - The private ENFORCED stack is at `:464-466`: counterparty, origination, risk, decision, portfolio, limit, workflow and gateway, with gateway env `HELIX_AUTH_MODE=ENFORCED`, `HELIX_AUTH_ALLOW_DEV_SECRET=true`. It checks `/auth/mode` (`:469-471`).
  - People: `PEOPLE` `:37-40`, password `:36`, `login` `:83-88`.
  - Helpers: `tool()` strips the inherited `HELIX_TOKEN` / `HELIX_GATEWAY` (`:91-104`), `audit_marks` `:114-123`, `canon_snapshot` `:149-156`.
  - Assertion 11 (`:383-408`) already proves the base rule on the BH-CBB EXPOSURE_LIMITS line: v1 to v2, `basedOnVersion 0`, v1 unsigned, and a late v1 activation refused by the stale guard.
  - `main` turns an abort into a FAIL (`:459-490`).
- **The base content** (`config/jurisdiction-packs/BH-CBB/islamic-finance.json`, 101 lines, sha256 `18abf116…2d2d` on both trees). JSON pointers:
  - `/packs/0/stage` (`:14-23`: SHARIA_REVIEW, `when.facilityTypes` `:21`, `approval {SHARIA_BOARD_VOTE, minQuorum 2}` `:22`; insert after CREDIT_PROPOSAL `:12`);
  - `/packs/1/value` (PRICING `islamic` block, `:31-40`) and `/packs/2/value` (CAPITAL_SA `islamic` block, `:48-54`);
  - `/recommendations/0/value` (`release_required_for_utilisation` true, `:60-62`);
  - `/masters/0/payload/values/11`, `/12` and `/13` (MURABAHA / IJARA / MUSHARAKA scoped `["BH-CBB"]`, `:87-89`);
  - `/masters/1/payload` (`{"rereviewScholarsMustDiffer": false, "illustrative": true}`, `:97`).
- **The seeded BH-CBB lines** (`RulePackSeeder.java:174-201`, `seedCbb`). There are 16 unsigned, inactive v1s, so every line has head 0:
  - `cbb_sa_basel3_illustrative` CAPITAL_SA, `cbb_ecra_illustrative`, `cbb_rating_pd_illustrative`, `cbb_scorecard_illustrative`, `cbb_lgd_illustrative`;
  - `cbb_ifrs_9_sicr_illustrative` PROVISIONING, `cbb_npa_staging_illustrative`;
  - `cbb_doa_matrix_illustrative` (BHD tiers, `:184-185`), `cbb_group_grade_illustrative`, `cbb_aml_tiers_illustrative` CDD_TIERS;
  - `cbb_large_exposure_illustrative` EXPOSURE_LIMITS (currency BHD, `:188-192`), `cbb_concentration_limits_illustrative`;
  - `cbb_pricing_illustrative`, `workflow_mid_corp_cbb_illustrative`, `cbb_assessment_methods_illustrative`;
  - `cbb_auto_decision_sme_illustrative` (`:200-201`, never signed by this lane). With no automated-decision pack in force the lane REFERs and routing is unchanged (`AutoDecisionService.java:247-248`).
- **Sign-off refusals** (`ConfigService.signoffRefusals`, `:665-786`):
  - DOA_MATRIX needs a quotable currency (`:687-693`), so its sign-offs wait for BHD;
  - STAGING_OVERLAP (`:718-721`: a PROVISIONING sign-off is checked against an NPA_STAGING in force), so PROVISIONING is signed before NPA_STAGING;
  - the Islamic PRICING (`:729-735`) and CAPITAL_SA (`:736-746`) schemas. CAPITAL_SA also runs `CapitalDueDiligenceRule.problems` (`:742-745`), which checks only an optional `due_diligence_required` boolean. Neither the seeded payload nor the `islamic` block states it, so it passes;
  - the activating stale guard (`:747-749`);
  - the calibration preview (`:770-776`) and the staging preview (`:777-784`).
  - These replace the plan's line numbers (`BRANCH-PLAN.md` §5.2 cites `:761-775`, which moved).
- **Onboarding.** `JURISDICTION_AVAILABILITY` is seeded `{onboarding:false}` for AE-CBUAE and BH-CBB at `@Order(32)` (`JurisdictionAvailabilitySeeder.java:26`, `:40-41`, `seedIfAbsent`). Its payload is exactly `{onboarding}` (`JurisdictionAvailabilityValidator.java:42-50`), and it is global only (`:56`). It decides what the onboarding screens offer; it refuses nothing at the API.
- **Masters the manifest touches.**
  - `CODE_VALUE/FACILITY_TYPE` is seeded with no `illustrative` key (`MasterSeeder.java:1609`, `:1907-1908`), so a list-add over it passes a production run.
  - `DOCUMENT_LANGUAGE/ar` is seeded `illustrative` true and `active` false (`DocumentLanguageSeeder.java:74-75`). `LANGUAGE/ar` is seeded active (`LanguageSeeder.java:61-62`), which DOCUMENT_LANGUAGE requires.
  - `SHARIA_REVIEW_POLICY/<jurisdiction>` accepts exactly `{rereviewScholarsMustDiffer, illustrative?}` (`IslamicFacilityMasterValidator.java:280-313`). Absent, decision reads the built-in default (`ShariaReviewService.java:1487-1500`).
- **People.** `UserSeeder.java:26` sets the login password `Helix@2026`. `MasterSeeder.java` ACTOR_ROLE seeds:
  - credit.ops CREDIT_OPS `:878`, compliance.officer `:881`;
  - treasury.ops / finance.ops TREASURY_OPS `:885-886`, ops.checker `:887`;
  - lie.engineer LIE `:891`, legal.counsel LEGAL `:895`;
  - policy.officer POLICY_APPROVER `:903`, model.risk.officer MODEL_RISK `:904`;
  - config.admin / config.checker ACCESS_ADMIN `:922-923`.
  - The seed gives no one SHARIA_BOARD (`_islamic_fixture.py:384-389`).
- **Deal helpers** (`scripts/_islamic_fixture.py`). Every helper calls the module-level `g()` (`:65-66`), which sends X-Actor through the gateway. That works only on a PERMISSIVE gateway.
  - Helpers: `make_party` `:143`, `make_app` `:155`, `rate_and_capital` `:169`, `price_accept` `:189`, `verdict` `:199`, `convene` `:204` (default actor sharia.convener, which has no login), `opine` `:208`, `route` `:213`, `figures` `:305-312`.
  - The proved Sharia path: routing is 409 `SHARIA_APPROVAL_REQUIRED` before review (`e2e_islamic_finance.py:282-284`; `ShariaReviewService.java:400`). Two approvals give APPROVED, and the route is then 200 with `routingBasis.sharia` naming the approvers and the pinned pricing id (`e2e_islamic_finance.py:336-348`).
- **Harness** (`scripts/_ai_safety_harness.py`).
  - `ROOT` `:36`; `call` `:99` (X-Actor, direct to a service); `canon` `:149`.
  - `Stack` `:168-239`: config first, every `*_SERVICE_URL` pinned, `data_dir` `:179`.
  - `make_counterparty` `:532`, `make_deal` `:543`, `figures_of_record` `:567`. These three call the services directly with X-Actor, which works on a private stack because the services run behind the gateway in security mode none.
- **Seeding race.** Health answers before the CommandLineRunners finish, and RulePackSeeder runs last. `e2e_base_posture.settled` (`:257-273`) waits until master_records and rule_packs have been unchanged for 3 s (budget 120 s). It reads `config.db` read-only (`:69-76`; the path is `config-service/src/main/resources/application.yml:10`).
- **The regression hook** (`scripts/run_regression.py`). `_load_client_suites` (comment `:339-343`, def `:348-384`, called at `:387`) reads `client/*/regression.json`, which is a list of `{name, script, description}`. The script must sit under `client/<name>/`, and the name must not collide with a base suite. The client suites run before `e2e_lifecycle_rekyc`. `run_suite` (`:404-422`) runs the script with cwd ROOT and a 900 s timeout. The timeout is a base file setting, so the suite must finish well inside it.
- **The guards.**
  - `check_client_content.py`: `--ref client/<name>` only selects client mode and must resolve as given, as `origin/<ref>` or as `refs/remotes/origin/<ref>` (`:112-126`). It scans `git ls-files` (`:162`), so `git add` new files before you run it.
  - `check_overlay_thin.py` diffs `<base>...HEAD` (`:47`), forbids `.java .sql .ts .tsx .css .yml .yaml` (`:28`) and runs `--validate` on `client/<name>/overlay/manifest.json` only (`:60-71`). It exits 2 when the base is unavailable.
- **Perf targets.** `perf_load_suite.py` has `TARGETS` `:55` and `CONTRACT "helix.perf.targets/1"` `:56`, and `validate_targets` `:87-160`. `--selftest --targets <file>` validates the given file (`:349-350`, `:679-682`). `config/perf/targets.json` sets classes 2000 / 3000 / 5000 ms, p90 / p95, degradation, load nominal / peak and eight endpoints. `client/bdb/docs/config/perf/targets.json` differs from it only in `note`.
- **Deployment properties** (U2 lane b, on the cut).
  - Each service still has its own currency properties: `helix.portfolio.reporting-currency` (`portfolio-service/.../application.yml:79`, default INR) and `helix.portfolio.jurisdiction-currency` (`:82`), `helix.limit.norms.jurisdiction-currency` (`limit-service/.../application.yml:79`) and `helix.decision.doa.jurisdiction-currency` (`DoaExposure.java:63`). None of the defaults names BH-CBB.
  - The deployment-wide keys are `helix.deployment.*` (`DeploymentDefaults.java:29-35`, shipped values `:37-41`). An unknown `helix.deployment.*` name refuses to boot. The FX base is fixed per store at first boot.
- **Stubs** (Tier 3 only). `scripts/external_data_stub.py` `THEME_U` `:60` already answers `bh_cr_registry`, `bh_credit_bureau` and `bh_ekyc`; `EXTRA` is at `:61`. `scripts/commodity_broker_stub.py` runs with `--port 0`. Record shapes: `e2e_commodity_murabaha.py:57-62` (`broker`, `good_broker`) and `e2e_connector_hub.py:270` (a DATA egress record for `localhost`, which is not on the loopback default).

## Priority and cut lines

- **Tier 1 (must):** items 1–7. Together they give the manifest's uat stage for the 15 pack lines, BHD, the Islamic vocabulary, Arabic documents and onboarding, plus the suite with assertions S, 1–6, 8, 9, 10 and 11, the regression entry, the perf targets and the handoff.
- **Tier 2:** items 8 and 9: the Murabaha probe through the Sharia gate (assertion 7), and step 5 at uat.
- **Not authored:** item 10, step 10P at production (Decision 10).
- **Tier 3 (cut first):** items 11–12: steps 6 and 7 at uat on the stubs, and `deploy/bdb.properties` with its boot proof.

No tier leaves a switch ON without its safety net:
- Onboarding (step 12) opens only `after` every pack sign-off of steps 2 and 3, so it can never open over an unsigned line.
- Nothing here signs AUTO_DECISION_POLICY or approves a data provider at production.
- The default language stays `en`.

If item 8 is cut, assertion 7 is absent, and the handoff says the Sharia gate is proved on base by `e2e_islamic_finance` only, not on the overlaid stack.

## Items

1. **README rows** (`client/bdb/README.md`), in the first authoring commit.
   - `:12`: drop *(coming)*. The row describes `overlay/manifest.json`, `overlay/content/` and `overlay/inputs.schema.json`.
   - `:13`: the row becomes `suites/` with `e2e_bdb_overlay.py` ("applies the overlay to a private ENFORCED stack and proves the result"). Add rows for `regression.json`, `perf-targets.json`, `handoff/` and (Tier 3) `deploy/`.
   - Rule 3 (`:57-60`): "a master record, a rule-pack draft with its two signatures, an FX proposal and its approval, or the default-language switch" (`BRANCH-PLAN.md:74`).
   - Add a small table "Overlay content copies (source at `<cut>`)": `config/jurisdiction-packs/BH-CBB/islamic-finance.json` → `overlay/content/islamic-finance.json`, with the first 16 hex digits of its sha256. Keep it separate from the existing table, which is sourced at `aa72df5f` (`:19`).
   - Never edit the 20 copies under `client/bdb/docs/` or the verbatim quotes in `OPEN-QUESTIONS.md`.

2. **The content copy** `client/bdb/overlay/content/islamic-finance.json`.
   - Write it with `git show <cut>:config/jurisdiction-packs/BH-CBB/islamic-finance.json > …` and check it with `cmp`. It is byte for byte; never reformat it, or the pointers and the sha stop matching.
   - The suite never compares it with base (R3: copies, not references). The live apply proves that it still applies.

3. **The manifest** `client/bdb/overlay/manifest.json` and `client/bdb/overlay/inputs.schema.json`.
   - **Top level:** `contract: "helix.overlay/1"`, `name: "bdb"`, a description that names the branch plan §5.2 and says it is the uat activation of the illustrative pack, and `illustrative: true`. The flag stays true until step 3P lands; the tool prints it, and no production rule reads it.
   - **Step ids** are plain and stable. The suite and the receipt read them, so never rename one once a receipt exists. In manifest order:

   | Step ids | Kind | Target | `stages` | `after` |
   |---|---|---|---|---|
   | `fx-bhd` | `fx` | BHD, `rate {"$input": "fx.bhd"}`, a reason | both | |
   | `sign-<line>-policy`, `sign-<line>-model-risk` for each of the 11 lines: `ecra`, `rating-pd`, `scorecard`, `lgd`, `provisioning`, `npa-staging`, `doa`, `group-grade`, `cdd`, `concentration`, `assessment` | `signoff` | `pack {code, version: 1}` with the seeded code; `control` policy, then model-risk | `["uat"]` | `["fx-bhd"]` on both `doa` steps |
   | `ack-rating-pd` (before `sign-rating-pd-model-risk`) | `preview-ack` `calibration` | `pack {cbb_rating_pd_illustrative, 1}` | `["uat"]` | |
   | `ack-npa-staging` (before `sign-npa-staging-model-risk`; both `provisioning` sign-offs come earlier) | `preview-ack` `staging` | `pack {cbb_npa_staging_illustrative, 1}` | `["uat"]` | |
   | `patch-workflow-sharia`, then `sign-workflow-policy` and `sign-workflow-model-risk` (`step: patch-workflow-sharia`) | `pack-patch`; `signoff` | BH-CBB WORKFLOW_DEFINITION, `base {workflow_mid_corp_cbb_illustrative, 1}`, `insert-stage after CREDIT_PROPOSAL`, `stage {"$file": "content/islamic-finance.json", "pointer": "/packs/0/stage"}` | `["uat"]` | |
   | `patch-pricing-islamic` + two sign-offs | as above | PRICING, `base {cbb_pricing_illustrative, 1}`, `add-block` key `islamic`, value from `/packs/1/value` | `["uat"]` | |
   | `patch-capital-islamic` + two sign-offs | as above | CAPITAL_SA, `base {cbb_sa_basel3_illustrative, 1}`, `add-block islamic`, value from `/packs/2/value` (OPEN-QUESTIONS 3) | `["uat"]` | |
   | `patch-exposure-release` + two sign-offs | as above | EXPOSURE_LIMITS, `base {cbb_large_exposure_illustrative, 1}`, `set-key /release_required_for_utilisation`, value from `/recommendations/0/value` (OPEN-QUESTIONS 5) | `["uat"]` | |
   | `facility-types-islamic` | `master-patch` | `CODE_VALUE/FACILITY_TYPE`, three `list-add` on `/values`, `match: "code"`, values from `/masters/0/payload/values/11`, `/12` and `/13` | both | |
   | `sharia-review-policy` (Tier 2, item 9) | `master` | `SHARIA_REVIEW_POLICY/BH-CBB`, payload from `/masters/1/payload` | `["uat"]` | |
   | `doc-language-ar` | `master-patch` | `DOCUMENT_LANGUAGE/ar`, `merge` at `""` with `{active: true}` | `["uat"]` | |
      | `approve-content` | `master-approve` | `steps` = the three master steps above (`approve_targets` keeps only those in the run's stage, `apply_overlay.py:751-754`) | both | |
   | `onboarding-bh` | `master` | `JURISDICTION_AVAILABILITY/BH-CBB`, no jurisdiction, payload `{onboarding: true}` | `["uat"]` | every `sign-*` id of steps 2 and 3 (30 ids) |
   | `approve-onboarding` | `master-approve` | `steps: ["onboarding-bh"]` | `["uat"]` | |

   - **Field names** are the tool's (`_validate_kind`, `apply_overlay.py:360-443`):
     - `master` / `master-patch`: `type`, `recordKey`, an optional `jurisdiction`, and `payload` or `ops`;
     - `pack-patch`: `jurisdiction`, `type`, `base {code, version}`, `ops`;
     - `signoff`: `control` (`policy` / `model-risk`) and exactly one of `step` or `pack {code, version}`;
     - `preview-ack`: `preview` (`calibration` / `staging`) and `pack`;
     - `fx`: `currency`, `rate`, `reason`;
     - the ops: `insert-stage {after, stage}`, `add-block {key, value}`, `set-key {path, value}`, `list-add {path, match, value}`, `merge {path, value}` (an object).
     - The table's `CODE_VALUE/FACILITY_TYPE` is shorthand for `type` `CODE_VALUE`, `recordKey` `FACILITY_TYPE`.
   - **Why each rule is there:**
     - `base` is named on every pack-patch, so a line that later holds a second code can never be patched from the wrong one (`patch_base` takes the highest version otherwise, `:637-652`).
     - PROVISIONING is fully signed before NPA_STAGING's model-risk sign-off, so `STAGING_OVERLAP` can never arise (BRANCH-PLAN §9).
     - Each preview-ack precedes its model-risk sign-off in manifest order, because a role run executes its steps in order (`:879-892`).
     - The two master-approve steps are explicit, so the checker's diff for onboarding is shown on its own.
   - **Not authored this week, each with its reason:**
     - 3P, 8, 12P and 13: the bank has not supplied their files (`BRANCH-PLAN.md` §5.1).
     - 6 and 7 at production: OPEN-QUESTIONS 9 (Tier 3 authors them at uat only).
     - 9: OPEN-QUESTIONS 8 (Decision 4).
     - 10P: Decision 10 (the bank has not reviewed the Arabic labels).
     - 10L: OPEN-QUESTIONS 1.
     - 11: no brand, nomenclature or login policy has been supplied, and LOGIN_POLICY is a governed type (Decision 1).
     - The scholars' SHARIA_BOARD grants: people are never in the manifest (Decision 1).
   - **`inputs.schema.json`.** A JSON Schema document (2020-12) describing every `$input` key the manifest uses. In Tier 1 that is `fx.bhd`: a number greater than 0, "BHD stated in the FX base (INR on a shipped store), from the treasury function". Tier 3 adds its own keys. The tool never reads it. The suite checks it (assertion S2).

4. **The regression entry** `client/bdb/regression.json`: `[{"name": "e2e_bdb_overlay", "script": "client/bdb/suites/e2e_bdb_overlay.py", "description": "…"}]`. The description says, in one sentence, that it applies the client overlay's uat stage to a private ENFORCED stack in role runs by distinct people and proves the result, the canon and an IN-RBI probe unchanged. The hook refuses a name that collides with a base suite, and a script outside `client/bdb/` (`run_regression.py:368-374`).

5. **The suite** `client/bdb/suites/e2e_bdb_overlay.py`.
   - **Shape.** Follow `e2e_overlay_applier.py`:
     - `ROOT` is four `dirname`s of `__file__` (suites → bdb → client → the repository root);
     - `sys.path.insert(0, os.path.join(ROOT, "scripts"))`, then `import _ai_safety_harness as H` and `import _islamic_fixture as F`;
     - `H.Results()` checks;
     - the summary line `N passed, M failed` (the hook's `RESULT_RE`, `run_regression.py:389`);
     - an abort or an exception is a FAIL ("the suite ran to completion"), never a silent exit;
     - the work directory is a `tempfile.mkdtemp`, removed in `finally`;
     - `stack.stop()` always.
   - **The stack.** `H.Stack(["counterparty", "origination", "risk", "decision", "portfolio", "limit", "workflow", "gateway"], {}, "client-overlay", per_service_env={"gateway": {"HELIX_AUTH_MODE": "ENFORCED", "HELIX_AUTH_ALLOW_DEV_SECRET": "true"}})`, with OS-assigned ports.
     - Portfolio serves the Staging Impact Preview, and risk serves the calibration preview.
     - Keep the label neutral: it names temp directories, not repo paths.
     - Check `/auth/mode` is ENFORCED, then wait for `settled()` on `stack.data_dir/config.db`. Copy the helper from `e2e_base_posture.py:257-273`; do not import that module. A store still moving after 120 s is an Abort.
     - It never talks to the shared stack: every request goes to `stack.url(...)`, and the tool's subprocess env sets `HELIX_GATEWAY` to the private gateway after removing any inherited `HELIX_TOKEN` / `HELIX_GATEWAY` (`e2e_overlay_applier.py:91-104`).
   - **People.** Log in once per person with `POST /config/api/auth/login` and keep each bearer in memory, never on disk. Roles:
     - maker config.admin, master-checker config.checker;
     - policy-signer policy.officer, model-risk-signer model.risk.officer;
     - treasury-maker treasury.ops, treasury-checker finance.ops;
     - deal actors rm.user, analyst.user, credit.officer, credit.ops, compliance.officer;
     - scholars legal.counsel and lie.engineer (item 8).
   - **Inputs.** The suite writes its own inputs file in the work directory. `fx.bhd` is derived as `e2e_bahrain_pack.py:193-200` does it: USD's rate × 2.6596, rounded to 4 places, else 221.0. The file is deleted with the work directory and never committed.
   - **The run** (uat, receipt `work/receipts/uat.json`). Each line is one subprocess `apply_overlay.py <manifest> --role <r> --inputs … --receipt …` with that person's bearer. In this order:
     1. `--validate`;
     2. `--plan` as maker;
     3. treasury-maker;
     4. maker;
     5. policy-signer;
     6. treasury-checker;
     7. policy-signer again;
     8. model-risk-signer;
     9. master-checker;
     10. maker again;
     11. master-checker again;
     12. `--check`.
     - This is BRANCH-PLAN §5.3's order, with the first policy-signer run moved before the treasury-checker. That makes `after` observable (assertion 5).
   - **Assertions.** The number is BRANCH-PLAN §5.4's. Every positive has its negative.
     - **S1 (static).** `--validate` on the manifest exits 0. `perf_load_suite.py --selftest --targets client/bdb/perf-targets.json` exits 0. `regression.json` parses as one entry whose script exists.
     - **S2 (static).** The set of `$input` keys in the manifest equals the set of leaf keys `inputs.schema.json` declares. Every `$file` names `content/…` and resolves; `--validate` proves the resolution, and S2 proves no stray path.
     - **1.** `--plan` exits 0, and the audit marks of config, limits, risk, portfolio and decision are unchanged (`audit_marks`, `e2e_overlay_applier.py:114-123`). The receipt is the only file the plan wrote. After the full run, a second run of each of the six roles the manifest uses (maker, master-checker, policy-signer, model-risk-signer, treasury-maker, treasury-checker) exits 0. Its `done:` line counts only SKIPPED and SKIPPED_BY_STAGE, and the audit marks are unchanged ("a re-apply is all SKIPPED"). Test the `done:` counts, not a list of verbs: the tool also answers RESUMED, PROPOSED, ACKNOWLEDGED, WAITING and NOTHING … (`apply_overlay.py:879-892`, `:946-1093`). The language and module roles have no step and are not run: a run of a role with no step is refused for a person who lacks that role's authority (`:863-866`).
     - **2.** `--check` exits 3 after the maker's first run (`onboarding-bh` WAITING on the sign-offs), and exits 0 after the full run.
     - **3.** `JURISDICTION_AVAILABILITY/BH-CBB` reads `{onboarding: false}`:
       - before any run;
       - after the maker's first run, when `onboarding-bh` is listed WAITING;
       - after the maker's second run, when the record is pending, not active.
       - It reads `{onboarding: true}` with no jurisdiction only after the second master-checker run. AE-CBUAE still reads `{onboarding: false}`.
     - **4.** Each of the 15 BH-CBB lines:
       - has an active version whose `policySignedOffBy` and `modelRiskSignedOffBy` are two different named people (policy.officer and model.risk.officer, never the maker);
       - the four patched lines are at v2 with `basedOnVersion 0` and the patch in the payload (the stage, the block, the key), and their v1 is unsigned and inactive;
       - the 11 kept lines are active at v1;
       - AUTO_DECISION_POLICY has no active version.
     - **5.** After the first policy-signer run (the FX proposal is still pending), `sign-doa-policy` is listed `WAITING on fx-bhd`, and the DOA_MATRIX v1 carries no policy signature. Every other policy sign-off is recorded. After the treasury-checker, BHD is on `GET /limits/api/limits/eod/fx`. After the second policy-signer run, the DOA policy signature is recorded.
     - **6.** `CODE_VALUE/FACILITY_TYPE` holds MURABAHA, IJARA and MUSHARAKA, each `jurisdictions: ["BH-CBB"]`, and every value it held before the run is still there, unchanged, in its order.
     - **8.** The IN-RBI and AE-CBUAE pack canon is byte-identical before and after the whole run (`canon_snapshot`, `e2e_overlay_applier.py:149-156`, over the same `PACK_TYPES`). So is an IN-RBI probe deal's `H.figures_of_record(stack, ref)` (`_ai_safety_harness.py:567`). The probe is made with `H.make_counterparty` / `H.make_deal` before the first tool run, and read again after the last.
     - **9.** `check_client_content.py --ref client/bdb` and `check_overlay_thin.py --ref client/bdb --base origin/product/base` each exit 0, run as subprocesses with cwd ROOT. Exit 2 (a ref that does not resolve, or a shallow clone) is a FAIL that names `git fetch origin product/base client/bdb`, never a pass and never a skip.
     - **10.** `--plan --stage production` (its own receipt) exits 0. It lists every uat-only step as SKIPPED_BY_STAGE: steps 2, 3, 10, 12, and 5 when present. It prints no "production refuses" (`--plan` runs `production_refusals`, `apply_overlay.py:1298-1302`). Its production steps are `fx-bhd`, `facility-types-islamic` and `approve-content`, each SAME, and no DOCUMENT_LANGUAGE step is in it. The audit marks are unchanged.
     - **11.** `DOCUMENT_LANGUAGE/ar` reads `active: true` after the run. It was `active: false` before. Every other key is unchanged.
   - **Budget.** Record the wall time. The suite must pass in under 600 s on the lane's machine, with the 900 s hook timeout as the hard ceiling. If it runs over 600 s, cut item 12's second boot first.

6. **The perf targets** `client/bdb/perf-targets.json`.
   - Start from `config/perf/targets.json` at `<cut>` and keep the same contract, classes, bounds (2000 / 3000 / 5000 ms), percentiles, degradation, load and default endpoint map.
   - Only `note` changes. It says that the class bounds are this bank's RFP response-time classes, that the mapping of BRD lines to endpoints is OPEN-QUESTIONS 6, and that the endpoint map is a default.
   - It is used only as `perf_load_suite.py --targets client/bdb/perf-targets.json`, a reference measurement and never regression (`BRANCH-PLAN.md` §7). The suite proves only that the file is valid (S1). Never edit `config/perf/targets.json`.

7. **The handoff and the plan's anchors.**
   - `client/bdb/handoff/authoring-week.md`:
     - what was built, tier by tier;
     - every commit;
     - verification (each command, its exit and counts, and the suite's wall time);
     - what was cut and why;
     - the open questions below, with their defaults;
     - the risks;
     - any generic defect found, as a proposed base change (never fixed here).
   - In `BRANCH-PLAN.md`, update only: the ConfigService line numbers in §5.2 and §8 to the ones under "What exists already"; §5.2's `stages` cell of step 5 to `["uat"]` (Decision 3); and a short §5.6 "Authored in the authoring week" naming the steps that exist and those that wait.

8. **(Tier 2) The Murabaha probe through the Sharia gate** (assertion 7).
   - **Scholars.** This is the bank's ACCESS_ADMIN act, done by the suite as a fixture, never by the manifest. For legal.counsel and lie.engineer, read their ACTOR_ROLE record and submit its own payload with `SHARIA_BOARD` appended to `roles`, every other key kept as read (never a rebuilt `{displayName, roles}`, which would drop a key a later base change adds), as config.admin. config.checker approves it (`/config/api/masters/records/{id}/approve`, as `e2e_overlay_applier.py:437` does). Then invalidate the RBAC caches of decision and workflow directly on the service (`POST /api/governance/rbac/cache/invalidate`, as `_islamic_fixture.py:393-394` does). Assert that the seed gave no one SHARIA_BOARD before the grants.
   - **Bearer wrapper.** Rebind `F.g` to a bearer version that maps `actor` to that person's cached token through the private gateway. `None` maps to analyst.user. Call `F.bind(stack, check)`. Always pass the actors explicitly: `convene(ref, actor="credit.ops")`, and `opine` as each scholar.
   - **The probe.** Only after the full run: `F.make_app(F.make_party("OverlayProbe"), "MURABAHA", 2_000_000, tenor=12)`, then `F.rate_and_capital`, then `F.price_accept`.
   - **Assert:**
     - routing is 409 `SHARIA_APPROVAL_REQUIRED`;
     - after the convene and ONE opinion, it is still 409 and the verdict is IN_REVIEW;
     - after the second opinion, the verdict is APPROVED;
     - the route is then 200 with `routingBasis.sharia.status` APPROVED and its approvers equal to the two scholars (`e2e_islamic_finance.py:341-348`);
     - the probe's rating, pricing and capital (`F.figures`, `_islamic_fixture.py:305-312`) are byte-identical from before the convene to after the route. The Sharia acts move no figure of record.
   - A refusal from the route that is not a Sharia code (for example a DOA or norm refusal on the BHD tiers) is a FAIL that quotes the server's message. Record it in the handoff, because it means the uat stage does not route a BHD deal.

9. **(Tier 2) Step 5 at uat.** `sharia-review-policy` applies `/masters/1/payload` and is approved in `approve-content`. Assertion 12: `SHARIA_REVIEW_POLICY/BH-CBB` is ACTIVE with that payload, and a `--check` covers it. Its value (`false`) is the built-in default's, so no verdict changes. It carries `illustrative: true`, so it is uat-only, and its production twin 5P waits for OPEN-QUESTIONS 4.

10. **Step 10P at production: not authored this week (Decision 10).**
    - BRANCH-PLAN §5.2 makes 10P conditional: "once the bank has reviewed its document labels". That review has not happened.
    - A merge of `{active: true, illustrative: false}` would be no substitute for it. The master-checker's diff shows only changed keys (`diff`, `apply_overlay.py:503-523`), so it would read `~ active` and `~ illustrative`, never one Arabic label or template title. The seeded illustrative labels would then go live under a production flag that says they are not illustrative.
    - When the bank's reviewed labels arrive, 10P becomes a production `master-patch` that merges THEIR `labels` and `templates` with `active: true` and `illustrative: false`. The checker's diff then lists each label the bank changed. It is authored then, with a content copy of the bank's file and a README row.

11. **(Tier 3, cut first) Steps 6 and 7 at uat on the stubs.**
    - **Step 6, `broker-uat`:** `master` `COMMODITY_BROKER/<code>` with the shape `e2e_commodity_murabaha.py:57-62` builds, plus an `LLM_EGRESS_ALLOWLIST` record on channel BROKER for `{"$input": "broker.host"}`.
    - **Step 7, `data-<domain>-uat`:** `master` `EXTERNAL_DATA_PROVIDER` for BH_CR_REGISTRY, BH_CREDIT_BUREAU and BH_EKYC, with approved, licence and coverage strings that say UAT, an exact `host`, and cost in BHD. Add `EXTERNAL_DATA_ROUTING` per domain and one `LLM_EGRESS_ALLOWLIST` channel DATA record for `{"$input": "data.host"}`.
    - All are `stages: ["uat"]`, and every value is inline in the manifest, because a `$input` inside a `$file` is not resolved.
    - The stubs listen on OS-assigned ports, so each record's base URL is a `$input` in the manifest too (`broker.baseUrl`, `data.baseUrl`, beside `broker.host` / `data.host`). The suite writes them into its inputs file, and `inputs.schema.json` declares them (S2).
    - Read `ExternalDataMasterValidator.provider()` and the broker validator before you write a payload. Do not guess fields.
    - The suite starts both stubs on OS-assigned ports and uses `localhost` as the host, so that the egress record is the thing that opens it (`e2e_connector_hub.py:9`, `:270`).
    - Assertion 13: the registry view lists each provider with no blocker. One `BH_CR_REGISTRY` fetch for the probe counterparty lands a record.
    - Production twins 6P and 7P wait for OPEN-QUESTIONS 9 and the bank's licences. A production `--plan` must list 6 and 7 as SKIPPED_BY_STAGE.

12. **(Tier 3, cut first) `client/bdb/deploy/bdb.properties`.**
    - Non-secret settings only:
      - `helix.portfolio.reporting-currency=BHD`;
      - `helix.portfolio.jurisdiction-currency`, `helix.limit.norms.jurisdiction-currency` and `helix.decision.doa.jurisdiction-currency`, each `IN-RBI=INR,AE-CBUAE=AED,BH-CBB=BHD`.
    - No `helix.deployment.*` key (Decision 7, Q2 and Q3).
    - The file says, in a comment line, that it is loaded with `SPRING_CONFIG_ADDITIONAL_LOCATION=file:<abs path>`.
    - Assertion 14 runs after the main stack has stopped. It makes a second short boot of config, limit, portfolio and decision with that variable set for each. Each service boots. Portfolio's book read states its reporting currency as BHD (find the read that names it; `BookMoney` in CLAUDE.md). Nothing else is asserted.
    - This proves BRANCH-PLAN §9's unchecked load path. If the load path does not work, record it and cut the file. Do not change a base file to make it work.

**Item count:** 12 numbered, 11 authored (Tier 1: 7, Tier 2: 2, Tier 3: 2). Item 10 records why 10P waits.

## Decisions taken (conservative defaults)

1. **People are not in the manifest.** The scholars' SHARIA_BOARD grants and any LOGIN_POLICY stay out of `manifest.json`.
   - ACTOR_ROLE and LOGIN_POLICY are governed types. One such step would make every maker and master-checker run need ACCESS_ADMIN (`apply_overlay.py:854-862`).
   - A `master` ACTOR_ROLE step would replace a person's whole role list.
   - A deployment grants SHARIA_BOARD through Master Data by its ACCESS_ADMIN. The suite does the same as a fixture (item 8). This narrows `BRANCH-PLAN.md` §5.2 step 5, which named the grants. The handoff records the change.
2. **Production gets only what is the bank's or is generic.** The steps authored for production are `fx-bhd` (the rate is the bank's input) and `facility-types-islamic` (generic labels; the seeded list carries no illustrative marker), plus `approve-content` for the latter. Every step that signs or patches a seeded illustrative version, or applies illustrative content, is `["uat"]`.
3. **Step 5 is uat-only.** Its payload is illustrative (`islamic-finance.json:97`), so a production run would refuse it. 5P waits for OPEN-QUESTIONS 4.
4. **Step 9 is not authored.** The identity policy can only be applied as a whole payload, since the ops cannot reorder a list. A copy of today's seed, with CPR first, would silently drop any id type or online check a later base change adds to `IndividualIdentityPolicySchema.seed()` (`:415-440`) on this deployment. It waits for OPEN-QUESTIONS 8 and is then written from the bank's list.
5. **The default language stays `en`.** Step 10L is not in the manifest (OPEN-QUESTIONS 1). Arabic documents are on at uat through `DOCUMENT_LANGUAGE/ar` (step 10).
6. **One manifest, one suite, one regression entry.** There is no second governance manifest: `check_overlay_thin` validates only `overlay/manifest.json` (`:60-71`).
7. **No `helix.deployment.*` key in `deploy/bdb.properties`.** The FX base is fixed per store at first boot, so choosing it is an owner decision (Q2), and so is the deployment jurisdiction (Q3). The file sets only the per-service currency properties.
8. **No fix on this branch.** A generic defect found here is written up in the handoff as a proposed base change and is re-implemented on base later (README rule 1). Never edit a file outside `client/bdb/`, not even `scripts/apply_overlay.py`.
9. **No forward merge by the lane.** The integrator merges `product/base` forward into `client/bdb`. The lane never fetches, merges or cherry-picks another branch. Base `cd91fc72` (U2 lane a: DoA org placement, `DoaMatrixValidator` / `DoaRouter`) may or may not be on `<cut>`. Assertions 4, 5 and 7 cover the DOA_MATRIX sign-off and a BHD route either way.
10. **Step 10P is not authored.** It waits for the bank's reviewed Arabic labels (item 10). A production stage never flips `illustrative` to `false` over content the bank has not supplied or reviewed, because the checker's diff cannot show content that did not change. Arabic documents stay a uat setting (step 10).

## Open questions (for the owner; the defaults above apply until answered)

- **Q1. Scholars and governance in the overlay.** Should SHARIA_BOARD grants and LOGIN_POLICY be applied by a separate governance manifest that ACCESS_ADMIN holders run? Or should they stay Master Data acts by the bank's ACCESS_ADMIN, as the default has it? A separate manifest would need its own `--validate` in the suite, because the thin check reads only `manifest.json`.
- **Q2. The FX base of a production store.** It is `helix.deployment.base-currency`, fixed when the store first boots. Should it stay INR (shipped, with BHD quoted against it, as the uat run does) or be BHD? It must be decided before the production store first boots, and it cannot be changed afterwards.
- **Q3. The deployment's default jurisdiction.** Should `helix.deployment.jurisdiction` be IN-RBI (shipped) or BH-CBB? It decides what a read with no jurisdiction parameter answers.
- **Q4. Step 10P.** Will the bank supply its own reviewed Arabic document labels and template titles, or name the person who reviews the seeded ones line by line? Default (Decision 10): 10P is not authored until it does. The master-checker's approval of an `{active, illustrative}` merge is not a review of the labels, because the diff shows only the two flags.
- The branch's own eleven questions (`client/bdb/OPEN-QUESTIONS.md`) still gate:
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
  - (`BRANCH-PLAN.md` §8.)

## Cut lines

The tier list above.
- Item 8 cut: assertion 7 is absent, and the handoff says so.
- Item 9 cut: step 5 is absent, and decision reads its built-in default.
- Item 10 is not authored (Decision 10): production has no Arabic-documents step.
- Item 11 cut: no data or broker records.
- Item 12 cut: no properties file, and BRANCH-PLAN §5.5 stays the record of the settings.

Never cut `after` on `onboarding-bh` or on the `doa` sign-offs, and never move a uat-only step to both stages to save an item.

## Do not touch

- Any path outside `client/bdb/**`, including:
  - `scripts/apply_overlay.py`, `run_regression.py`, `check_client_content.py`, `check_overlay_thin.py`, `_ai_safety_harness.py`, `_islamic_fixture.py`, the stubs, `perf_load_suite.py`;
  - `config/perf/targets.json`, `config/jurisdiction-packs/BH-CBB/**`, `docs/JURISDICTION-PACK-BH-CBB.md`, `docs/OVERLAYS.md`;
  - `CLAUDE.md`, `.github/**`.
- Inside `client/bdb/`: the 20 copies under `docs/`, and the verbatim quotes of `OPEN-QUESTIONS.md`.
- Every in-flight lane's files and claims. The U2 lane d IN-RBI pack and its PAN_VERIFY / CKYC domain data; the U3 lanes a, b, c, d, e and f; the U4 lanes a–f; the U5 lanes a–f. This lane creates no master type, route, seeder, migration or anchor in base, so it cannot collide with any of them.
- The FinExtract ICON template.
- The shared regression stack. The overlay is never applied to it.

## Verification (run before your handoff)

1. Build the jars the private stack boots: `mvn -DskipTests clean package`. Pass `-Dmaven.compiler.release=21` on the command line only, if the JDK is 21.
2. `python3 scripts/apply_overlay.py --validate client/bdb/overlay/manifest.json` exits 0.
3. Commit your files, then run `python3 scripts/check_client_content.py --ref client/bdb` and `python3 scripts/check_overlay_thin.py --ref client/bdb --base origin/product/base`. Both must exit 0. Fetch `origin product/base client/bdb` first if either answers exit 2. Commit first because the content guard reads tracked files only (`git ls-files`, `:162`) and the thin check reads committed changes only (`<base>...HEAD`, `:47`). A file that is not committed passes both unseen. The same holds for assertion 9.
4. `python3 scripts/perf_load_suite.py --selftest --targets client/bdb/perf-targets.json` exits 0.
5. `python3 client/bdb/suites/e2e_bdb_overlay.py`: `N passed, 0 failed`. Record its wall time.
6. Run the suites nearest the overlay, unchanged, on the shared stack (`scripts/run-all.sh`, fresh `HELIX_DATA_DIR`): `e2e_overlay_applier`, `e2e_bahrain_pack`, `e2e_islamic_finance`, `e2e_base_posture`, `e2e_jurisdiction_availability`. If time allows, run the full `scripts/run_regression.py`, which picks up the client suite through the hook. Its base suites must equal the reference green count your prompt names, because nothing outside `client/bdb/` changed.
7. Grep every new file outside `client/bdb/` for the deny patterns. There must be none, because there are no such files.

Commit often, with the trailer your prompt names, and push only `claude/client-bdb-authoring`. Never open a pull request and never merge.

## Risks

- **The seeding race.** If the suite starts the tool before RulePackSeeder has finished, a line can be missing ("holds no version to patch"). `settled()` comes first, and an unsettled store aborts as a FAIL.
- **Time.** The run is about a dozen tool subprocesses plus two deals, on eight JVMs. `e2e_overlay_applier` runs in about a minute on a similar stack (`docs/handoff/u1-lane-a.md`). The 900 s hook timeout is a base setting, so a suite that grows past it cannot be given more time from this branch.
- **Base moves under the copy.** If base rewrites `islamic-finance.json`, the copy still applies the old content. That is R3 by design. The live apply proves it still validates, and the handoff of each forward merge should compare the two and decide.
- **U2 lane a (DoA org placement)** changes the DOA_MATRIX validator and router on base. If `<cut>` carries it, assertions 4, 5 and 7 are where a BHD-tier difference shows. A refusal there is a finding for base, not a reason to edit the seeded tiers.
- **The guards need refs.** Assertion 9 needs `client/bdb` (or `origin/client/bdb`) and `origin/product/base` in the checkout. A shallow CI checkout fails it, loudly and by design.
- **ENFORCED only.** The tool refuses `--actor` under ENFORCED (exit 2), so the suite never falls back to X-Actor through the gateway. Direct service calls with X-Actor (the IN-RBI probe, the cache invalidation) are made only on the private stack's own services.

## Verification notes

Measured at `client/bdb` `d0cbe561` (base `669c599a`), and for the tool at base `cd91fc72`. Every file:line above was opened. Checked by reading the code, not by running it: nothing was built, booted or run.
1. `BRANCH-PLAN.md`'s ConfigService anchors (`:761-775`, `:741-748`) predate the current file. The current ones are `:747-749` (stale guard), `:750-757` (automated-decision preview), `:770-776` (calibration) and `:777-784` (staging).
2. The `e2e_bahrain_pack` canon is built at `:60-66`, not `:61-67`.
3. A `$input` inside a `$file` is not resolved (`_walk_refs`, `:225-232`). §5.2's plan to take step 7's hosts from `$input` therefore needs inline payloads, as item 11 has them.
4. Step 5's ACTOR_ROLE grants would force ACCESS_ADMIN on every maker and checker run (`:854-862`). That is the reason for Decision 1.
5. Step 9's whole-payload replacement would drop later base additions. That is the reason for Decision 4.
6. `_islamic_fixture`'s helpers send X-Actor through the gateway (`:65-66`), which an ENFORCED gateway strips. Hence the bearer wrapper in item 8.

## Verification notes (second pass)

A second read-only pass opened every file:line above. It covered `client/bdb` `d0cbe561` and, for the tool, base `cd91fc72` (the two copies are identical). What it changed, and why:

1. **Step 10P is no longer authored (Decision 10, Q4, item 10).** The brief had made the master-checker's approval "the bank's review of the document labels". The tool's `diff` (`apply_overlay.py:503-523`) shows only changed keys, so that checker would see `active` and `illustrative` flip and not one label. That turned 10P into a way to relabel seeded illustrative content as the bank's. BRANCH-PLAN §5.2 itself conditions 10P on the bank's review. Tier 2 is now items 8–9. `approve-content` names three master steps, and assertion 10 says production holds only `fx-bhd`, `facility-types-islamic` and `approve-content`.
2. **Assertion 1's re-run check could pass while the tool still acted.** It listed SUBMITTED / DRAFTED / SIGNED / APPROVED, but the tool also answers RESUMED, PROPOSED, ACKNOWLEDGED, WAITING and NOTHING …. It now tests the `done:` counts: SKIPPED and SKIPPED_BY_STAGE only. "Every role" is now the six roles the manifest uses. A role with no step is refused for a person without its authority (`:863-866`), so the language and module roles are not run.
3. **The scholars' grant would have rebuilt ACTOR_ROLE as `{displayName, roles}`,** dropping any other key. It now appends SHARIA_BOARD to the payload as read.
4. **The thin check reads commits only** (`<base>...HEAD`). Verification step 3 now commits before it runs either guard.
5. **Tier 3 base URLs.** The stubs' ports are OS-assigned, so the base URLs are `$input`s in the manifest, declared in the schema.
6. **The tool's field names** (`_validate_kind` `:360-443`) are listed under the table, because the table's `TYPE/KEY` shorthand is not a field.
7. **Anchors corrected:**
   - `signoffRefusals` `:665-786`; DOA `:687-693`; STAGING_OVERLAP `:718-721`; PRICING `:729-735`; CAPITAL_SA `:736-746`, which also runs `CapitalDueDiligenceRule` (`:742-745`, an optional key the seed does not state); stale guard `:747-749`;
   - `check_client_content.py` `resolve_mode` `:112-126` (it also tries `origin/<ref>`) and `scan` `:159-183`;
   - the client hook (comment `:339-343`, def `:348-384`, call `:387`) and its refusals `:368-374`;
   - BRANCH-PLAN `:72-74` asks for the `scripts/` row and Rule 3, not "both rows".
8. **Re-checked and found correct:**
   - every other `apply_overlay.py` anchor (`approve_targets` and `waiting_on` filter by stage, `:751-757`; master-approve "nothing pending" is SKIPPED; `--plan` runs `production_refusals`, `:1298-1302`);
   - the `_islamic_fixture` helpers and `bind` (`:35-39`), and the Sharia path in `e2e_islamic_finance.py:282-284` / `:336-348` (convene needs only the accepted price);
   - `RulePackSeeder.seedCbb` (16 packs, `:174-201`); the seeders and validators;
   - `e2e_overlay_applier` (`PEOPLE`, `tool`, `audit_marks`, `canon_snapshot`, assertion 11, `main`);
   - the harness `Stack`, `make_*` and `figures_of_record`; services default to `helix.security.mode` none, so direct X-Actor calls work on the private stack;
   - `perf_load_suite` `--selftest --targets`; the deployment properties; `IndividualIdentityPolicySchema.seed()` `:416-441`;
   - the 59 s `e2e_overlay_applier` run time (`docs/handoff/u1-lane-a.md:66`);
   - the client name appears only as this branch's own name, inside `client/bdb/`, which client mode skips. No other client is named, and no model identifier appears.

**Residual risks (second pass).**
- Arabic documents at production wait for the bank's labels. A uat sign-off by the bank does not move them.
- The probe's BHD route depends on the seeded BHD DOA tiers and exposure norms. A refusal there is recorded as a finding (item 8), not fixed here.
