# Branch plan: `client/bdb`

This file lives at `client/bdb/BRANCH-PLAN.md`. I wrote it read-only on 2026-12-23, against `product/base` at `16ad25b8` and `client/bdb` at `9a43bd2f`. Nothing was edited in either checkout, nothing was built and no service was started. `file:N` means line N at `16ad25b8`, unless a `client/bdb/` path is named.

**What binds what.**
- **The shared artefacts.** `docs/handoff/u1-brief-a.md` on base is NORMATIVE for every artefact this branch shares with base: the overlay tool and format, the step kinds, roles, receipt and exit codes, the content guard, the thin-overlay check, the client suite hook, `JURISDICTION_AVAILABILITY` and the CI job. This plan names them (§4) and never restates them.
  - If this plan and that brief ever differ, the brief wins.
  - A change to one of them is made in the brief and in `docs/OVERLAYS.md` on base first, then merged forward.
- **The whole programme.** `docs/rfp/BUILD-PLAN-U1-U5.md` is the plan for base and every client branch: the branch model §0, the content guard §0.4, the relabel §4.0, the decisions and questions §8.
- **This plan** keeps only what is specific to `client/bdb`: what is already here (§2), the overlay tree and manifest order (§5), the deployment settings (§5.5) and the proof suite (§5.4).

---

## 1. Principle

- **`client/bdb` is `product/base` plus one directory, `client/bdb/`.** That directory holds documents, an overlay manifest of governed records, deployment properties and one client suite. It changes no file outside `client/bdb/`. It carries no code, no migration and no seeder (rules R1 and R2 of the build plan §0.3).
- **Why the difference is data, never code.**
  1. CLAUDE.md says: "A new regime is overlay data, never a code branch". Every difference this bank needs has a governed home: rule packs, masters, the governed FX table, the language default switch.
  2. Flyway runs `validate-on-migrate` true and `out-of-order` false. A client-only migration would refuse every later base migration numbered below it, so there is none.
  3. Seeders are absent-only product Java, identical on both branches.
  4. A file deleted or rewritten on base reaches this branch at the next merge. So this branch keeps COPIES at its own paths (R3), never references to base paths.
- **BH-CBB is a product jurisdiction (D1).** Its seeders stay byte-identical on every branch:
  - the 16 unsigned, inactive `cbb_*_illustrative` packs (`RulePackSeeder.java:174-201`, through `unsignedPack` `:1007`);
  - the profile (`:205-222`);
  - the `BH_*` domains (`MasterSeeder.java:1088`, `:1097`, `:1106`) with stub providers priced in BHD (`:1114-1116`) and `approved: false` (`:1131`).

  On base, BH-CBB is hidden from onboarding by `JURISDICTION_AVAILABILITY` (U1a). This branch switches it on once the pack lines are signed: §5.2 step 12 at `uat`, step 12P at `production`. Only the automated-decision step 13 comes after it.
- **Arabic and Islamic finance on base.** Arabic ships as on base (D2; build plan §1.2). Islamic finance is off in the data (build plan §1.3). This branch turns on what the bank wants, through governed acts only.
- **Applied migrations are never edited, renamed or moved.** 31 SQLite / PostgreSQL pairs name the client or Bahrain. They are allowlisted by exact path (build plan §0.4).

---

## 2. What is on `client/bdb` now (`9a43bd2f`)

**History.** `aa72df5f` (the week-4 tip), then three commits that add only `client/bdb/**`:
- `4f8c3cfe`: the overlay directory, with the verbatim BRD alignment plan and the open questions;
- `0d55b6ad`: the README lists the base files reworded for the split;
- `e5cce834`: the verbatim copies and the eleven open questions;

then `9a43bd2f`, the forward merge of `product/base` at `16ad25b8` (PR #53's commits and the relabel series, §3). `git diff --name-only 16ad25b8 9a43bd2f` lists only `client/bdb/**`, and `client/bdb/**` is unchanged since `e5cce834`.

**Files.**
- **`client/bdb/README.md`** (64 lines).
  - It states what the branch is and the five rules: forward only, a conflict means a breach, no migration / seeder / code, copies not references, secrets and people outside git.
  - It lists the 20 copies, with the first 16 hex digits of each sha256.
- **`client/bdb/OPEN-QUESTIONS.md`** (92 lines). It holds 11 questions, each quoted verbatim from `aa72df5f` with its `path:line`:
  1. Default language, `en` or Arabic;
  2. clause text per jurisdiction, or one global text;
  3. CBB / IFSB Islamic risk weights, Musharaka especially;
  4. whether re-review scholars must differ;
  5. limit release before utilisation for Islamic deals;
  6. which BRD response-time line maps to which endpoint;
  7. PDPL obligations;
  8. accepted ID types, their patterns and the eKYC provider;
  9. providers, licences, hosts and costs for the three Bahrain data domains;
  10. what the bank supplies for each BH-CBB pack, and whether any automated lane applies;
  11. who brings the pack into force, and in what order.
- **`client/bdb/docs/<path>`.** These are 20 verbatim copies, at the source path with its leading `docs/` dropped. Each was written with `git show aa72df5f:<source> > <copy>` and checked with `cmp` (README).
  - `PRODUCT-ROADMAP.md` and `RFP-ROADMAP-PLAN.md`;
  - `config/perf/targets.json`;
  - the 17 handoffs `handoff/lane-a.md`, `w2-lane-b.md`, `w3-lane-b.md`, `w4-lane-a.md`, `w3-brief-{a,b,c,common,d,e}.md` and `w4-brief-{a,b,c,common,d,e,f}.md`.

  I re-checked `client/bdb/docs/config/perf/targets.json` against `aa72df5f` with `diff`: it is identical.

**Not here, and not needed.** These lost a label only, or are product content, so they have no copy:
- `CLAUDE.md`, `docs/UI-CONTRACT.md` and `docs/DEPLOYMENT-AWS.md` (a label only);
- `docs/INTEGRATIONS.md`, `docs/JURISDICTION-PACK-BH-CBB.md` and `config/jurisdiction-packs/BH-CBB/islamic-finance.json` (product content under D1; the relabel corrected a pack type, §3);
- about 30 scripts and the frontend and Java files (labels in comments and descriptions, and four runtime strings, build plan §4.0).

The earlier plan's `client/bdb/tools/relabel_rules.py` was not written. The relabel ran as commands on base, and it is done.

**Two README rows to correct in the first authoring commit** (§5):
- **The `scripts/` row** (`client/bdb/README.md:13`, "`scripts/` *(coming)* | `e2e_bdb_overlay_posture.py`"). It becomes `suites/` with `e2e_bdb_overlay.py`, the normative name (§5.4).
- **Rule 3** ("a master record, a rule-pack draft with its two signatures, or a jurisdiction profile switch"). It becomes "a master record, a rule-pack draft with its two signatures, an FX proposal and its approval, or the default-language switch". There is no jurisdiction profile switch. Onboarding is a `JURISDICTION_AVAILABILITY` master record.

---

## 3. The relabel (done on `product/base`)

- **What landed.** Six commits after `08ebe0d1` (PR #53's head): `9943fb85`, `4b6fc2da`, `75f54f38`, `427ac8b7`, `937a7684` and `16ad25b8`. The build plan §4.0 lists what each one landed.
- **Acceptance.** This command prints nothing at `16ad25b8`:
  ```
  git grep -nwI -e BDB -e UBI -- . ':!*/db/migration/*' ':!*/db/migration-postgres/*' ':!regression-reports' ':!docs/handoff/*-perf/report.json' ':!docs/rfp'
  ```
- **What this means here.**
  - The relabel already reached this branch at `9a43bd2f`: the base files under `docs/`, `config/` and `scripts/` here are the relabelled ones (the acceptance command above, with `':!client/bdb'` added, prints nothing at `9a43bd2f`). The copies under `client/bdb/docs/` keep the text as it stood at `aa72df5f`.
  - In particular, `client/bdb/docs/RFP-ROADMAP-PLAN.md` keeps the BRD wording. The base file was rewritten to 339 lines, with no `BRD` left. It keeps the fast-build branch refs at `:302-321`, as identifiers.
  - `docs/rfp/**` is untouched on base (D6).
- **The next forward merge.** It is the first act on this branch after this plan is committed (build plan §0.2 remaining step 2), and it brings the plan and briefs commit from base:
  ```
  git fetch origin
  git merge --no-ff origin/product/base     # on a PR branch into client/bdb, or locally by the integrator
  git diff --name-only origin/product/base...HEAD | grep -v '^client/bdb/'   # must print nothing
  ```
  It does not conflict, because this branch has changed nothing outside `client/bdb/`.

---

## 4. Shared artefacts: defined in `docs/handoff/u1-brief-a.md`

| Artefact | Brief a item |
|---|---|
| `scripts/client_content_policy.json` (`helix.content-policy/1`), `scripts/check_client_content.py` (base and client mode, `--ref`, `--report`, `--selftest`) | 1, 2 |
| `client/<name>/regression.json` entries `{name, script, description}`; `run_regression.py --list` | 3 |
| `scripts/check_overlay_thin.py --ref client/<name> --base origin/product/base`; it runs `apply_overlay.py --validate client/<name>/overlay/manifest.json` | 4 |
| `perf_load_suite.py --targets <file>` | 5 |
| CI job `content-guard` (push on `[main, product/base, 'client/**']`, `fetch-depth: 0`, `REF` from `github.base_ref || github.ref_name`) | 6 |
| The reason-text language rule and `e2e_reason_text_languages` (`e2e_arabic_rtl` unchanged) | 7 |
| `JURISDICTION_AVAILABILITY/<profile>` `{onboarding: boolean}`: global only (`requireGlobal` in `MasterDataService`); seeded `@Order(32)` with AE-CBUAE and BH-CBB false; read by onboarding; step 7 of `docs/JURISDICTION-PACK-BH-CBB.md` | 8 |
| The neutral identity-type order (PASSPORT first) | 9 |
| `e2e_base_posture` | 10 |
| `scripts/apply_overlay.py` and `helix.overlay/1`. Step kinds: `master`, `master-patch`, `master-approve`, `pack`, `pack-patch`, `signoff`, `preview-ack`, `fx`, `language-default`, `module-setting`. Also: `after`, `stages` (a step for `uat`, `production` or both; SKIPPED_BY_STAGE outside its stage), `{"$file", "pointer"}` content references, roles and their authorities, the receipt (written by `--plan --receipt`), identity by `HELIX_TOKEN`, modes, the production refusals, exit codes 0 / 1 / 2 / 3, and `NOT_PROVED` for a kind lane a cut (Tier 3b: `preview-ack staging`, `preview-ack auto-decision`, `module-setting`). The patch base rule for a line with no version in force. `e2e_overlay_applier`, including the BH-CBB `cbb_large_exposure_illustrative` v1 → v2 proof (assertion 11), the stage filter (assertion 15) and the Tier 3b preview-acks on BH-CBB lines (assertion 16) | 11 |
| The demo overlay and `docs/DEMO-POSTURE.md` | 12 |

Until U1 has merged forward, none of these exist on this branch. Nothing in §5 can be applied before then.

---

## 5. The overlay

### 5.1 Tree

```
client/bdb/README.md                              # exists; two rows corrected (§2)
client/bdb/OPEN-QUESTIONS.md                      # exists
client/bdb/BRANCH-PLAN.md                         # this file
client/bdb/docs/<path>                            # exists: the 20 verbatim copies
client/bdb/overlay/manifest.json                  # helix.overlay/1 (§5.2)
client/bdb/overlay/content/islamic-finance.json   # COPY of the base file after 427ac8b7 (step 3, uat)
client/bdb/overlay/content/data-protection.json   # the 11 records as the bank's legal function confirms them (step 8)
client/bdb/overlay/content/identity-policy.json   # the CPR-first INDIVIDUAL_IDENTITY_POLICY payload, no illustrative key (step 9)
client/bdb/overlay/packs/<code>.json              # the bank's own pack payloads (step 3P), added when the bank supplies them
client/bdb/overlay/inputs.schema.json             # the $input keys the manifest uses, with types; not read by the tool
client/bdb/regression.json                        # [{name: e2e_bdb_overlay, script: client/bdb/suites/e2e_bdb_overlay.py, description}]
client/bdb/suites/e2e_bdb_overlay.py              # the proof (§5.4)
client/bdb/perf-targets.json                      # this bank's response-time classes, for perf_load_suite.py --targets
client/bdb/deploy/bdb.properties                  # non-secret deployment properties (§5.5)
```

- **When it is written.** Everything except the files that exist already is added after U1 merges forward.
- **How the manifest reaches a content file.** Through brief a's `{"$file": …, "pointer": …}` reference, under `client/bdb/overlay/`. `--validate` refuses a reference to a file that is not there, so a step whose file the bank has not supplied yet (steps 3P, 8 and 13) is added to the manifest in the same commit as its file, and step 12P with step 3P, whose sign-offs it waits for. Until then a `--stage production` run does not open onboarding, and BH-CBB stays hidden there.
- **What is never committed:** a person's name, a credential, a host or a rate. They come from the `--inputs` file the bank holds outside git.
- **What `check_overlay_thin.py` allows.** It forbids `.java`, `.sql`, `.ts`, `.tsx`, `.css`, `.yml` and `.yaml` inside `client/bdb/`. That is why the deployment file is `.properties`, and the suite is Python.

### 5.2 Activation (manifest order)

**Roles** are brief a's: `maker`, `master-checker`, `policy-signer`, `model-risk-signer`, `treasury-maker`, `treasury-checker`, `language-requester`, `language-approver`.

**The base rule.** Every BH-CBB rule-pack line has head 0 (v1 unsigned and inactive). So a patched line is drafted from v1 into v2, and only v2 is signed (brief a item 11, the base rule; assertion 11).

**Stages.** The last column is each step's `stages` field (brief a item 11); a blank means both.
- A step outside the run's `--stage` is SKIPPED_BY_STAGE. `--check` does not count it, and an `after` that names it ignores it.
- A production run refuses a `signoff` or `pack-patch` whose base is a seeded illustrative version, and any payload still marked `illustrative:true`. So every step that signs or patches a seeded version, or applies illustrative content, is `uat` only, and its production twin (a `P` step) applies the bank's own content.

| # | Step | Kind and records | Roles | `stages` |
|---|---|---|---|---|
| 1 | BHD quotable | `fx` BHD, the rate from `$input fx.bhd` (`e2e_bahrain_pack.py:193-200` shows the maker refused as checker, 403) | treasury-maker, then a different treasury-checker | |
| 2 | The 11 lines kept as shipped | `signoff` of the seeded v1, `{code, version: 1}`, `control` policy then model-risk. The lines: ECRA_MAPPING, RATING_PD_MAP, SCORECARD, LGD_MAP, PROVISIONING (`cbb_ifrs_9_sicr_illustrative`), NPA_STAGING, DOA_MATRIX, GROUP_GRADE, CDD_TIERS (`cbb_aml_tiers_illustrative`), CONCENTRATION_LIMITS and ASSESSMENT_METHOD (`RulePackSeeder.java:176-201`).<br>• `preview-ack calibration` comes before the RATING_PD_MAP model-risk sign-off (`ConfigService.java:770-776`).<br>• `preview-ack staging` comes before NPA_STAGING's (`:777-784`). This kind is brief a's Tier 3b (§8 risks).<br>• PROVISIONING is signed before NPA_STAGING (§9).<br>• The DOA_MATRIX sign-offs carry `after: [step 1]`: until BHD is on the FX table they are refused 409 (`e2e_bahrain_pack.py:187-191`). | policy-signer; model-risk-signer | `["uat"]` |
| 3 | The 4 Islamic lines | `pack-patch` from v1 into a v2 draft, from `content/islamic-finance.json`, then `signoff` of v2 by both signers:<br>• WORKFLOW_DEFINITION `workflow_mid_corp_cbb_illustrative`: `insert-stage` SHARIA_REVIEW after CREDIT_PROPOSAL (`islamic-finance.json:8-25`, `when` `:21`, `approval {SHARIA_BOARD_VOTE, minQuorum 2}` `:22`);<br>• PRICING `cbb_pricing_illustrative`: `add-block islamic` (`:26-42`);<br>• CAPITAL_SA `cbb_sa_basel3_illustrative`: `add-block islamic` (`:43-56`; its risk weights are OPEN-QUESTIONS 3);<br>• EXPOSURE_LIMITS `cbb_large_exposure_illustrative`: `set-key release_required_for_utilisation true` (`:58-64`; OPEN-QUESTIONS 5).<br>v1 of these lines stays unsigned. | maker; policy-signer; model-risk-signer | `["uat"]` |
| 3P | The bank's own packs | `pack` of each of the 15 lines of steps 2 and 3, from `packs/<code>.json`: the bank's values, its Islamic stage, blocks and key included, with codes that do not say illustrative and no `illustrative:true` (OPEN-QUESTIONS 3, 5 and 10). Each lands as v2 over head 0 (`basedOnVersion 0`). Then `signoff` of each by both signers, with step 2's preview-acks, its PROVISIONING-before-NPA_STAGING order and its `after: [step 1]` on DOA_MATRIX. | maker; policy-signer; model-risk-signer | `["production"]` |
| 4 | Islamic vocabulary | `master-patch` `list-add` to `CODE_VALUE/FACILITY_TYPE` of MURABAHA / IJARA / MUSHARAKA, each with `jurisdictions:["BH-CBB"]` (`islamic-finance.json:87-89`). It is applied over the live list, so every shipped and bank-added value is kept. An unscoped Islamic value is 400 `ISLAMIC_TYPE_UNSCOPED`. | maker; master-checker | |
| 5 | Sharia review | `master` `SHARIA_REVIEW_POLICY/BH-CBB` with the bank's answer to OPEN-QUESTIONS 4 and no `illustrative` key. The base content's payload (`islamic-finance.json:97`) is illustrative, so a production run would refuse it. The scholars' `ACTOR_ROLE` grants of `SHARIA_BOARD`, names from `$input sharia.scholars`, are a governance type, so both people hold ACCESS_ADMIN. | maker; master-checker | `["uat"]` |
| 6 | Murabaha (only if used) | `master` `COMMODITY_BROKER/<code>`, plus `LLM_EGRESS_ALLOWLIST` channel BROKER with the exact host from `$input broker.host` | maker; master-checker | |
| 7 | External data | `master` `EXTERNAL_DATA_PROVIDER` per `BH_*` domain (approved, licence, exact `host`, cost in BHD), `EXTERNAL_DATA_ROUTING`, and `LLM_EGRESS_ALLOWLIST` channel DATA with exact hosts from `$input`. `SCORECARD_BUREAU_INPUT` only if a BUREAU factor is used (OPEN-QUESTIONS 9). | maker; master-checker | |
| 8 | PDPL | `master`, the 11 records of `content/data-protection.json`, as the bank's legal function confirmed them (OPEN-QUESTIONS 7). Each confirmed payload drops `illustrative`: every payload of the base file says `illustrative: true` (for example `data-protection.json:11`), and a production run refuses one that still does. Each replaces the shipped record of the same key (`data-protection.json:5`). | maker; master-checker | `["production"]` |
| 9 | Identity | `master` `INDIVIDUAL_IDENTITY_POLICY/DEFAULT` from `content/identity-policy.json`, as a new version: CPR first (base's order is PASSPORT first after U1a), the `BH_EKYC` check (`IndividualIdentityPolicySchema.java:432-433`), and `kycSignOffGate` if the bank wants it (OPEN-QUESTIONS 8). The payload carries no `illustrative` key (the seed's says `true`, `IndividualIdentityPolicySchema.java:436`). The tool's ops cannot reorder a list, so this step is a whole payload, reviewed in `--plan` and by the checker. | maker; master-checker | |
| 10 | Arabic documents | `master-patch` `merge {active:true}` on `DOCUMENT_LANGUAGE/ar` (shipped inactive and illustrative, `DocumentLanguageSeeder.java:74-75`). | maker; master-checker | `["uat"]` |
| 10P | Arabic documents | `master-patch` `merge {active:true, illustrative:false}` on the same record, once the bank has reviewed its document labels. A production run reads the merged payload, which otherwise still says `illustrative: true`. | maker; master-checker | `["production"]` |
| 10L | Default language (optional) | `language-default` `ar` (OPEN-QUESTIONS 1) | language-requester, then a different language-approver | |
| 11 | Bank identity | `master` `BRANDING/DEFAULT`, NOMENCLATURE terms and `LOGIN_POLICY/DEFAULT` (a governance type: ACCESS_ADMIN maker and checker), and any `LLM_PRICE` | maker; master-checker | |
| 12 | Onboarding | `master` `JURISDICTION_AVAILABILITY/BH-CBB {onboarding:true}`, global, with `after` naming every `signoff` of steps 2 and 3. It is the last step of a uat run. | maker; master-checker | `["uat"]` |
| 12P | Onboarding | the same record, with `after` naming every `signoff` of step 3P | maker; master-checker | `["production"]` |
| 13 | Automated decisions | `master` `ELIGIBILITY_POLICY` for BH-CBB, the bank's own, in force (only IN-RBI and AE-CBUAE are seeded, `EligibilitySeeds.java:18-19`, both `active:false`). Then ONE `pack` version of `AUTO_DECISION_POLICY`, in the mode the bank has reached, dual-signed, with `preview-ack auto-decision` (Tier 3b) before the model-risk sign-off of a version above SHADOW (`ConfigService.java:750-757`).<br>• Moving up (SHADOW → DECLINE_ONLY → APPROVE_AND_DECLINE) is a manifest revision, applied after the bank has reviewed the previous mode. A superseded version is inactive, so `--check` would read it as drift.<br>• An APPROVE_AND_DECLINE version activates only after its schemes ran under a dual-signed DECLINE_ONLY version (409 `AUTO_DECISION_ROLLOUT_ORDER`).<br>• The seeded `cbb_auto_decision_sme_illustrative` (mode OFF, `docs/JURISDICTION-PACK-BH-CBB.md:35`) is never signed.<br>• Step 12P does not wait for this step: onboarding opens with the automated lane OFF, and it stays OFF until this step is signed. Only this step follows 12P. | maker; master-checker; policy-signer; model-risk-signer | `["production"]`, after OPEN-QUESTIONS 10 |

**People are never in the manifest.** The scholars, the signers and the operators are `$input` names, or are entered by the bank's ACCESS_ADMIN.

### 5.3 Applying it

Each person runs their own role from a `client/bdb` checkout, against the deployment's gateway `$GW` under ENFORCED, with their own bearer in `HELIX_TOKEN`. `--actor` is refused under ENFORCED (exit 2).

```
M=client/bdb/overlay/manifest.json
A="--gateway $GW --inputs /secure/bdb-inputs.json --receipt /secure/bdb-receipt.json --stage uat"
python3 scripts/apply_overlay.py --validate $M
python3 scripts/apply_overlay.py $M $A --plan                       # writes only the receipt; shows every base, after, role and SKIPPED_BY_STAGE step
python3 scripts/apply_overlay.py $M $A --role treasury-maker
python3 scripts/apply_overlay.py $M $A --role treasury-checker
python3 scripts/apply_overlay.py $M $A --role maker                 # drafts and submissions; step 12 reports WAITING
python3 scripts/apply_overlay.py $M $A --role master-checker        # approvals, each diff shown
python3 scripts/apply_overlay.py $M $A --role policy-signer
python3 scripts/apply_overlay.py $M $A --role model-risk-signer     # previews, preview-acks, the activating sign-offs
python3 scripts/apply_overlay.py $M $A --role language-requester    # only if step 10L is in the manifest
python3 scripts/apply_overlay.py $M $A --role language-approver
python3 scripts/apply_overlay.py $M $A --role maker                 # step 12 now runs
python3 scripts/apply_overlay.py $M $A --role master-checker
python3 scripts/apply_overlay.py $M $A --check                      # must exit 0
python3 scripts/perf_load_suite.py --targets client/bdb/perf-targets.json   # a reference measurement, not regression
```

- **At production** the same sequence runs with `--stage production`, against the production gateway, with its own receipt. Steps 2, 3, 10 and 12 are skipped, and steps 3P, 8, 10P, 12P and 13 run.
- **If lane a cut Tier 3b,** the manifest carries no `preview-ack staging` or `preview-ack auto-decision` step. Before the `--role model-risk-signer` run, the model-risk signer reads the preview and records the ack through `POST /config/api/rulepacks/{id}/preview-ack` (brief a, Tier 3b). The tool's `signoff` steps then pass.
- **The exit codes are brief a's:** 0 done, 1 refused, 2 invalid or `NOT_PROVED`, 3 drift.
- **A refusal** names the step, and the server's reason is quoted. Fix the cause, then run the same role again; the run resumes and never duplicates.
- **Never on the shared stack.** The overlay is never applied to the shared regression stack.

### 5.4 Proof: `client/bdb/suites/e2e_bdb_overlay.py`

**The stack.**
- It runs on a private ENFORCED stack: `_ai_safety_harness.Stack` with all twelve `*_SERVICE_URL`s pinned, OS-assigned ports, and a private gateway with `HELIX_AUTH_ALLOW_DEV_SECRET=true`.
- The stubs are `scripts/external_data_stub.py` and `scripts/commodity_broker_stub.py`. The Bahrain answers are the stub's own `THEME_U` entries (`external_data_stub.py:60`). Its `EXTRA` table (`:61`, read at `:204-205`) is only for a domain code a suite adds.
- It applies the `uat` stage in role runs by distinct persons, each signed in with their own bearer, in the §5.3 order.

**It asserts:**
1. `--plan` writes nothing to the stack (audit counts unchanged), and the receipt is the only file it writes. A re-apply is all SKIPPED.
2. `--check` exits 3 while any step is pending or WAITING (for example after the maker's first run, with step 12 WAITING), and 0 after the full run.
3. BH-CBB is offered at onboarding only after step 12, and `JURISDICTION_AVAILABILITY/BH-CBB` carries no jurisdiction.
4. Every BH-CBB pack line except AUTO_DECISION_POLICY has an active version, dual-signed by two named people. The four patched lines are at v2 with `basedOnVersion 0`, and their v1 is unsigned and inactive.
5. BHD is on the FX table, and the DOA_MATRIX sign-off ran only after it.
6. `CODE_VALUE/FACILITY_TYPE` holds the three values scoped `["BH-CBB"]`, and every shipped value is kept.
7. A BHD Murabaha probe deal reaches the Sharia stage and is refused routing until its review is APPROVED (`SHARIA_APPROVAL_REQUIRED`).
8. The IN-RBI and AE-CBUAE pack canon is byte-identical before and after (as `e2e_bahrain_pack.py:61-67` builds it), and so are an IN-RBI probe deal's rating, capital and pricing of record.
9. `python3 scripts/check_client_content.py --ref client/bdb` and `check_overlay_thin.py --ref client/bdb --base origin/product/base` both exit 0 on the branch.
10. `--plan --stage production` lists steps 2, 3, 10 and 12 as SKIPPED_BY_STAGE. Every production step the manifest holds passes the production refusals: no illustrative base and no `illustrative:true` payload.

### 5.5 How a deployment of this branch is configured

| Setting | Where | Value |
|---|---|---|
| Jurisdictions offered at onboarding | `JURISDICTION_AVAILABILITY` | BH-CBB true (§5.2 step 12 at `uat`, 12P at `production`) |
| Packs in force | dual-signed rule packs on the BH-CBB lines | §5.2 steps 2 and 3 at `uat`; 3P and 13 at `production` |
| Reporting currency | `helix.portfolio.reporting-currency` (`portfolio-service/src/main/resources/application.yml:79`, env `HELIX_PORTFOLIO_REPORTING_CURRENCY`; `BookCurrencyPolicy.java:43`) | `BHD` |
| Jurisdiction currencies | `helix.portfolio.jurisdiction-currency` (`application.yml:82`; `BookCurrencyPolicy.java:44`), `helix.decision.doa.jurisdiction-currency` (`DoaExposure.java:63`), `helix.limit.norms.jurisdiction-currency` (`limit-service/src/main/resources/application.yml:79`; `ExposureNormService.java:106`). None of the defaults names BH-CBB. | each `IN-RBI=INR,AE-CBUAE=AED,BH-CBB=BHD`, in `deploy/bdb.properties` |
| FX ledger base | code constant `FxService.java:64` `BASE = "INR"`. U2b makes it a property, fixed per store | INR (BHD is quoted against it) |
| Minor units | JDK currency digits | 3 for BHD; nothing to set |
| Arabic documents, language default and a person's language | `DOCUMENT_LANGUAGE/ar`; the default switch; `PUT /config/api/preferences/me` | §5.2 steps 10 / 10P and 10L; each person |
| Egress hosts | `LLM_EGRESS_ALLOWLIST` records | §5.2 steps 6, 7 |
| Database, auth mode ENFORCED, gateway secret, `HELIX_TOKENISATION_KEY`, S3, CORS | the deployment environment | never committed |
| "Which client" | nothing; there is no client switch | — |

The properties file is loaded through Spring Boot's `SPRING_CONFIG_ADDITIONAL_LOCATION` (or `--spring.config.additional-location`). Nothing in the repository uses it today, and I have not run it (§9).

---

### 5.6 Authored in the authoring week

Written on `claude/client-bdb-authoring` from cut `d307592d`; detail in `handoff/authoring-week.md`.

**Exists** (`overlay/manifest.json`, 54 steps; proved by `suites/e2e_bdb_overlay.py`):
- step 1 (BHD quotable), step 2 (the 11 lines, with both preview-acks), step 3 (workflow Sharia stage, pricing and capital `islamic` blocks, exposure release flag), step 4 (Islamic facility types), step 5 at `uat` (the base content's payload), steps 6 and 7 at `uat` only (a contract-stub broker and three data providers on loopback, from `$input`), step 10 at `uat` (Arabic documents active, still illustrative), step 12 at `uat`;
- step 10P is not authored (the brief's Decision 10): production has no Arabic-documents step until the bank has reviewed its labels;
- `deploy/bdb.properties` (§5.5's reporting and jurisdiction currencies), `perf-targets.json` (reference only), `regression.json`.

**Waits** for the bank's answers (OPEN-QUESTIONS 1–11): 3P, 5P, 6P / 7P (real broker and providers, their hosts and licences), 8, 9, 10P, 10L, 11, 12P, 13, and the scholars' `SHARIA_BOARD` grants (people are never in the manifest; the suite grants two test people itself).

## 6. Merge-forward rules and the two checks

1. **Direction (D5).**
   - Week PRs target `main` and merge on the owner's OK. After a merge, `product/base` is fast-forwarded to `main` only when it is an ancestor of `main`; until then it holds unmerged commits (PR #53's and those the build plan §0.2 lands on it directly; build plan §0.1).
   - This branch takes `git merge --no-ff origin/product/base` after every change to `product/base` (a fast-forward, or a commit landed on it directly), and at least weekly.
   - Never merge or cherry-pick this branch into `main` or `product/base`. A generic fix found here is re-implemented on base (build plan §0.1) and merged forward.
2. **What a conflict means.** This branch changes nothing outside `client/bdb/`, so a merge conflict means the overlay was breached.
   - Resolve to base's version.
   - Then move the client change into `client/bdb/` as data, or take it to base as a generic change.
3. **Copies, not references.** Any base content the overlay applies is copied into `client/bdb/overlay/content/`, so a base rewrite never reaches it. `e2e_bdb_overlay` catches a copy that no longer applies.
4. **Check 1: `check_client_content.py --ref client/bdb`** (CI job `content-guard`).
   - The tree outside `client/bdb/` is held to the base rule.
   - Any other `client/<x>/` directory fails.
   - It reports during U1, and enforces from the end of U1.
5. **Check 2: `check_overlay_thin.py --ref client/bdb --base origin/product/base`**, in the same job.
   - The diff is only `client/bdb/**`, with no forbidden extension.
   - The manifest passes `--validate`.

---

## 7. Regression per branch

| Set | `product/base` (after U1) | `client/bdb` |
|---|---|---|
| `mvn -DskipTests clean package` | yes when helix-common is touched | yes after every forward merge |
| Full `run_regression.py` on a fresh `HELIX_DATA_DIR`, run alone on its stack: `e2e_smoke` (the safety contract), the Islamic suites, `e2e_bahrain_pack`, the individuals suites and the Arabic suites, all unchanged under D2 | green | green on a fresh, un-overlaid stack, the same result as base at the merged commit |
| U1a's new suites: `e2e_base_posture`, `e2e_jurisdiction_availability`, `e2e_reason_text_languages`, `e2e_overlay_applier` | green | green |
| Client suites from `client/bdb/regression.json` (`e2e_bdb_overlay`, through the `run_regression.py` hook) | not present | green, on its own private overlaid stack |
| Browser: `browser_smoke`, `case_nav`, `ui_contract_sweep`, `ui_chains`, `nomenclature_ui`, `individuals_ui`, `individuals_lifecycle_ui`, `arabic_rtl_ui`, `rtl_ltr_parity`, `arabic_docs_ui` | green | green |
| CI static checks: parity, pinned supply chain, HTTP timeouts and inventory, deploy lint, `perf --selftest`, npm selftests, UI lint | yes | yes |
| CI `content-guard` | base mode; `--report` until U1's last commit, then hard | client mode, plus `check_overlay_thin` |
| `perf_load_suite.py --targets client/bdb/perf-targets.json` | — | a reference measurement only, not regression |

---

## 8. Owner questions and risks

**This branch's questions** are `client/bdb/OPEN-QUESTIONS.md` 1–11. What each one gates:
- 1: step 10L, the default-language switch;
- 2 (clause text per jurisdiction, or one global): no manifest step. `DOC_CLAUSE_TEXT` is global on base (CLAUDE.md, Theme O), so the answer decides whether a base change is needed;
- 3: the CAPITAL_SA `islamic` block of step 3, and the bank's CAPITAL_SA values in step 3P;
- 4: step 5;
- 5: step 3's EXPOSURE_LIMITS key, and the bank's EXPOSURE_LIMITS values in step 3P;
- 6: no manifest step. It gates `client/bdb/perf-targets.json`;
- 7: step 8;
- 8: step 9;
- 9: step 7;
- 10: steps 3P and 13 (what the bank supplies for each pack, and whether any automated lane applies). Step 2 signs the shipped values at `uat` only;
- 11: the whole order. Once lane a merges, `docs/JURISDICTION-PACK-BH-CBB.md:58-72` (its steps 1–6) gains step 7.

**Questions shared with base** are in the build plan §8: Q1 (base offering `ar`), Q2 (`docs/rfp`), Q3 (deny names), Q4 (ICON), Q5 (the India literals), Q15 (the CPR label). Three more are recorded here:
- **Stores that already booted.** On a store that booted at `aa72df5f` or earlier, the ASSIGNMENT_POOL `auto-decision-qa.queue` description keeps the old label, because seeding is absent-only. Recommended: a maker-checker edit, only on a deployment for another bank that already booted.
- **A server refusal for `onboarding:false`.** Should counterparty create refuse a jurisdiction marked `onboarding:false`? Recommended: UI-only for now, as strong as today's literal. A server refusal would be a later generic base item.
- **Islamic types through the origination API.** Routing fails closed (`SHARIA_STAGE_NOT_IN_FLOW`, `ShariaReviewService.java:974`). Channel intake refuses an Islamic type (CLAUDE.md, Theme T1a). I have not re-traced the origination create path. Recommended: a separate generic PR on base if it accepts one.

**Risks.**
- **Tool power.** `apply_overlay.py` can drive sign-offs. It calls only governed APIs, as real signed-in people. It checks each role's authority before writing, never stores credentials, and is planned first and checked last.
- **`after` and `stages` are new.** If lane a cuts `after`, steps 12 and 12P are run by hand after the signers: a maker run with the step's record, then the master-checker. Without `after`, `--check` still catches a missing record. `stages` is not optional for this branch: without it, a production run would meet the seeded illustrative bases of steps 2 and 3 and refuse. If lane a cut it, this branch would need two manifests until it lands.
- **Tier 3b may be cut.** Steps 2, 3P and 13 use `preview-ack staging` and `preview-ack auto-decision`, which brief a puts in Tier 3b. The NPA_STAGING model-risk sign-off is refused 409 until its signer has recorded the Staging Impact Preview (`ConfigService.java:777-784`), and so is an AUTO_DECISION_POLICY version above SHADOW without its preview (`:750-757`). If lane a cut those kinds, the manifest carries no step of them, and the model-risk signer records each ack by hand before their run (§5.3).
- **One automated-decision version at a time.** `--check` reads a superseded version as drift, so step 13 names only the version the bank has reached. Moving the mode up is a manifest revision.
- **Absent-only seeds.** U1a's identity order and `JURISDICTION_AVAILABILITY` records reach a store on its next boot. Step 9 restores CPR first here.
- **The bilingual renderer and its fonts are right-to-left only** until U3f (`DocGenService.java:1076`, `:1161`; `PrintFonts.java:31-35`). Arabic is right-to-left, so this branch is unaffected.

---

## 9. Not checked

- Nothing was built, booted or run. Every "green" and "unchanged" is read from code and assertions.
- Whether a PROVISIONING sign-off after NPA_STAGING is in force would be refused `STAGING_OVERLAP` when it moves no staging key. I ordered PROVISIONING first so that the question does not arise.
- Loading `deploy/bdb.properties` through `SPRING_CONFIG_ADDITIONAL_LOCATION` on every service. The three `jurisdiction-currency` properties have no environment placeholder; only `HELIX_PORTFOLIO_REPORTING_CURRENCY` does.
- The body of the three preview endpoints, and the AI CAM settings route. Lane a states them.
- Whether `islamic-finance.json`'s PRICING block (`:26-42`) passes `IslamicPricingSchema` at draft and sign-off without change. Its `illustrative:true` blocks it at `production` anyway.
- GitHub branch protection for `client/**`, which is a repository setting.
- The remote after 2026-12-23. `origin/product/base` was pushed at `16ad25b8` (`aa72df5f`, then `a24265b1`, `8461f064`, `9ff1f2d7`, `08ebe0d1`, then the six relabel commits), and `origin/client/bdb` at `9a43bd2f` (build plan §0.2 State). Fetch and check both tips before the next forward merge.

---

## Corrections applied (from the verification of the earlier branch plan)

| Defect | Applied as |
|---|---|
| 0 (two specifications of the shared artefacts) | §4 references `docs/handoff/u1-brief-a.md` and restates nothing. §5 uses brief a's manifest path, kinds, role names, CLI and exit codes. The policy is `helix.content-policy/1`, the CI job is `content-guard`, the seeder is `@Order(32)` `seedIfAbsent`, the payload is exactly `{onboarding}`, the copy path is `client/bdb/docs/<path>`, the D3 suite is `e2e_reason_text_languages` (`e2e_arabic_rtl` unchanged), and the suite is `e2e_bdb_overlay` |
| 1 (`basedOnVersion` cannot be passed) | The tool's stale check and read-back (brief a item 11). Assertion 4 above checks `basedOnVersion 0` on the v2 drafts |
| 2 (no head on the BH-CBB lines) | §5.2: the base is the seeded v1; patch v1 into v2 and sign only v2; proved in U1a before this overlay is authored |
| 3 (global-only check in `gate()`) | `requireGlobal` in `MasterDataService` (brief a item 8). Assertion 3 above |
| 4 ("e.g. BH" refusal texts) | Landed on base in `4b6fc2da` (build plan §4.0) |
| 5 (D3 jurisdiction wording) | Brief a item 7 (`findActive`) |
| 6 (FX and default-switch authorities) | Per-step roles in §5.2, from brief a's role table |
| 8 (three `LIMIT` mentions) | Landed in `16ad25b8`; the build plan §4.0 acceptance grep |
| 10 (the branch refs miscited) | `RFP-ROADMAP-PLAN.md:302-321` at `16ad25b8` (§3) |

## Corrections applied (from the second verification)

| Problem | Applied as |
|---|---|
| A production run was refused at the seeded illustrative bases, and §5 restated the shared contract | Brief a item 11 gains the `stages` field (SKIPPED_BY_STAGE) and the `$file` reference. §5.2 marks steps 2, 3, 10 and 12 `uat` only, and adds the production steps 3P, 10P and 12P. Steps 5, 8 and 9 carry no illustrative payload (`islamic-finance.json:97`, `data-protection.json:11`, `IndividualIdentityPolicySchema.java:436`), and 10P sets `illustrative:false` (`DocumentLanguageSeeder.java:74`). §4 names the new fields, and §5 no longer restates them |
| Tier 3b kinds were used with no fallback | §5.2 marks them, §5.3 gives the hand fallback, and §8 records the risk. Brief a adds probes on BH-CBB lines (assertion 16) |
| `--plan` "writes nothing", while it records the receipt | §5.3 and assertion 1: `--plan` writes nothing to the stack, and the receipt is the only file it writes |
| The Bahrain stub answers were said to come through `EXTRA` | §5.4: they are the stub's own `THEME_U` entries (`external_data_stub.py:60`), and `EXTRA` (`:61`, `:204-205`) is for a domain a suite adds |
| Step 12 was "LAST" while step 13 follows it | Step 12 is the last `uat` step; at `production`, 12P is followed only by step 13 (§1, §5.2) |
| The OPEN-QUESTIONS gating list | §8 now names what each of the 11 questions gates, including 2, 3 and 6 |
| `JURISDICTION-PACK-BH-CBB.md:58-71`; `DocumentLanguageSeeder.java:75-76` | `:58-72` (steps 1–6 end at line 72); `:74-75` (`illustrative` and `active`) |
| Step 13 drove three modes through one manifest | One version at a time, because a superseded version reads as drift under `--check` (§5.2, §8) |
