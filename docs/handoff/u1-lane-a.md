# Week U1, lane a: handoff (guards, base posture, overlay tool, demo posture)

Branch `claude/ubi-u1-a-posture`, cut `3633ce6416381b66e04a45e38d879f012806cedb`. All four tiers were built; nothing
was cut except the `module-setting` step kind, which stays NOT_PROVED (§7).

## 1. What was built

| # | Item | Where | Summary |
|---|---|---|---|
| 1 | Content policy | `scripts/client_content_policy.json` | The deny patterns, names, exclusions and allow rows, in the shape the brief gives. The guard reads everything from it. |
| 2 | Content guard | `scripts/check_client_content.py` | `git grep` over the tracked tree with the policy's patterns. Base mode fails a top-level `client/` directory. `--report` lists hits and exits 0, the hard mode exits 1. `--selftest` plants one hit per pattern class and proves each is caught, and that each exclusion and allow row holds. |
| 3 | Client suite hook | `scripts/run_regression.py` | The four new suites after `e2e_bahrain_pack`. Each `client/*/regression.json` entry is inserted before `e2e_rekyc_*`. If rekyc is not last, the run exits 2. `--list` prints the final order. |
| 4 | Thin-overlay guard | `scripts/check_overlay_thin.py` | On a client branch, only the client's own directory may differ from base. Uses `--no-renames`, so moving a base file into `client/<x>/` is listed as a deleted base file. Every client manifest goes through `apply_overlay.py --validate`. Has a `--selftest`. |
| 5 | Perf targets | `scripts/perf_load_suite.py` | `--targets <file>` (default `config/perf/targets.json`). `--selftest` still passes. |
| 6 | CI | `.github/workflows/ci.yml` | Push branches include `client/**`. A new `content-guard` job after the anchor runs the guard's selftest, then the guard with `--report`, then the thin guard's selftest, then the thin guard (on a client branch only), then `run_regression.py --list`. |
| 7 | Reason-text language fix | `config-service/.../DecisioningMasterValidator.java` | Applies when editing a record. A `customerTexts` language that the live ACTIVE record (`findActive`) already carries may be a governed but retired LANGUAGE (`languageRecord`). Any other key, and every key on a new record, must still be ACTIVE. The script check and the shipped-language check are unchanged. |
| 8 | `JURISDICTION_AVAILABILITY` | `JurisdictionAvailabilityValidator.java`, `MasterController.java`, `MasterDataService.java`, `JurisdictionAvailabilitySeeder.java` (`@Order(32)`), `frontend/src/pages/onboarding-shared.tsx`, `Masters.tsx`, `frontend/e2e/browser_smoke.mjs`, `docs/JURISDICTION-PACK-BH-CBB.md` step 7 | Payload exactly `{onboarding: boolean}`. The key must be an existing profile, written exactly: a key with spaces around it is refused, not trimmed. Records are global only: `requireGlobal` runs in submit (which bulk reaches) and in approve. Seeded AE-CBUAE and BH-CBB `{onboarding:false}`; IN-RBI has no record, which means it is offered. The onboarding hook drops every code whose ACTIVE record says false. While either read fails, it reports the error and offers nothing. |
| 9 | Neutral identity-type order | helix-common `IndividualIdentityPolicySchema.seed()` | PASSPORT, then EMIRATES_ID, CPR, PAN. Labels, `onlineChecks` and the AADHAAR note unchanged. No suite indexes `idTypes`. Checked by grep: suites select by value. |
| 10 | Base posture audit | `scripts/e2e_base_posture.py`, `config/base-posture/in-force.d/u1-a.json`, `config/base-posture/README.md` | Read-only. Classifies every seeded master record and rule pack by its SEEDED version into IN_FORCE / SHIPPED_OFF / ILLUSTRATIVE / JURISDICTION_SCOPED. The seeder principal is `system` for masters and `createdBy "seed"` for packs. Every IN_FORCE item must be declared with a reason: 681 explicit entries, matched exactly, no wildcard. It asserts the brief's posture list; a switch it cannot read is a FAIL. `--live` audits every ACTIVE record instead. |
| 11 | Overlay tool | `scripts/apply_overlay.py` | Applies a `helix.overlay/1` manifest through governed public APIs only. Ten kinds; `module-setting` is NOT_PROVED. Supports roles, `after`, `stages`, `$file` / `$input`, a receipt, the stale check and the read-back, the production refusals, idempotent re-runs and exit codes 0/1/2/3. Has a `--selftest`. |
| 11 | Overlay suite | `scripts/e2e_overlay_applier.py`, `scripts/fixtures/overlay_synthetic/` (22-step synthetic manifest + `pd_ladder.json`) | A private ENFORCED stack where every role signs in with its own bearer. Assertions 1–16 plus a stale-pending-record block and the Tier 4 demo `--plan`. Assertion 17 is NOT_PROVED. |
| 11 | Overlay doc | `docs/OVERLAYS.md` | The format, kinds, roles and authorities, receipt, `after` / `stages` (the two-steps-per-stage pattern), the stale check and read-back, NOT_PROVED kinds, the manual preview-ack fallback, the base rule for a line with no version in force, the two homes, the exit codes, and rules R1–R4. |
| 12 | Demo overlay | `config/overlays/demo/manifest.json`, `docs/DEMO-POSTURE.md` | Stage `uat`, `illustrative:true`. Two `master-patch merge {active:true}` steps, for the illustrative ELIGIBILITY_POLICY/SME_STANDARD of IN-RBI and of AE-CBUAE, then `master-approve`. The doc covers ENFORCED, the 32-character secret, the personas and applying the overlay with two people. |

## 2. Commits

| Commit | Content |
|---|---|
| `3f72f83` | Tier 1: content guard, thin-overlay guard, client suite hook, perf `--targets`, CI content-guard job |
| `d1a6520` | Tier 2: reason-text fix, `JURISDICTION_AVAILABILITY` (validator, global-only, seeder, onboarding read), identity-type order |
| `6e08a02` | Tier 2: `e2e_base_posture` and the in-force declarations |
| `00300d5` | Tier 3: `apply_overlay.py` |
| `ec3dfac` | Tier 3/4: `e2e_overlay_applier`, the synthetic fixture, `docs/OVERLAYS.md`, the demo overlay, `docs/DEMO-POSTURE.md` |
| `d619f44` | Review fixes (§5) |
| `cf66bab` | In-force declarations regenerated from a pristine seeded store |
| `c3587fa` | `e2e_base_posture`: a re-signed seeded pack's declaration is not stale (§4) |
| (this) | This handoff |

The integrator named no `product/base` fix commit, so none was merged.

## 3. Migrations

None, on either line. Lane a's block 340–349 is unused, and is lost.

## 4. Verification

**Build.** `mvn -DskipTests -Dmaven.compiler.release=21 clean package`: exit 0. The deployed helix-common was checked with the `javap` recipe (the reordered `IndividualIdentityPolicySchema`).

**Full regression.** It ran on a FRESH `HELIX_DATA_DIR` with `bash scripts/run-all.sh`, alone on its stack. Its report is `regression-reports/20261223T231238.md` (and `.json`).
- **The counts:** 245 suites, 19,394 assertions passed, 1 failed, in 4,637 s (77 minutes). The cut's reference was 241 suites, 19,267 passed and 0 failed.
- **The SHA.** The report names `c3587fa`. The run started on `cf66bab`; the SHA is read when the report is written, and `c3587fa` changes only the suite fixed below.
- **The one failure was mine:** `e2e_base_posture`, 29 passed and 1 failed, on the check "every declaration matches an in-force seed".
  - **Cause.** An earlier suite in the regression re-signs and supersedes the seeded `IN-RBI PRICING rbi_pricing_v1` v1. Its signers are then no longer the seeder's, so the seeded-mode classifier read it as off, and its declaration read as stale.
  - **Fix (`c3587fa`).** A declaration naming a seeded pack that shipped dual-signed and was re-signed since is not stale. A declaration naming no seed is still stale (a planted probe declaration fails the check).
  - **Re-run.** Rerun on the same post-regression store, it is 30 passed, 0 failed.
- **Every other suite passed,** including the four new suites, which run after `e2e_bahrain_pack`.
- `e2e_base_posture --live` on the post-regression store fails 4 posture checks: switches the earlier suites turned on, such as CHANNEL_INTAKE_POLICY/PARTNER. That is the purpose of `--live`, and why the integrator runs it first, on the untouched merged stack. On the fresh stack before the regression, `--live` was 30 passed, 0 failed.

**New suites:**

| Suite | Result |
|---|---|
| `e2e_reason_text_languages` | 11 passed, 0 failed |
| `e2e_jurisdiction_availability` | 22 passed, 0 failed |
| `e2e_base_posture` (seeded mode and `--live`, fresh stack) | 30 passed, 0 failed, each mode |
| `e2e_overlay_applier` | 65 passed, 0 failed (59 s; private ENFORCED stack) |

The `e2e_arabic_rtl` checks the brief pins (`:447-448`, `:461-462`) are green, unmodified, in the regression. So are `e2e_individuals`, `e2e_individuals_ekyc_config`, `e2e_individuals_lifecycle` and `e2e_bahrain_pack`.

**Frontend:**
- `npm ci`, `npx tsc --noEmit -p .` and `npx vite build`: clean.
- `ui-contract-lint --strict` on `onboarding-shared.tsx` and `Masters.tsx`: 0 violations.
- All ten `npm run *:selftest`: pass.
- Browser suites against Vite on the regression stack: `browser_smoke.mjs` 86 checks passed, 0 failed. These include "neither BH-CBB nor AE-CBUAE is offered at onboarding" and "exactly the active profiles less those JURISDICTION_AVAILABILITY hides". `ui_contract_sweep.mjs`: 89 routes, 0 failed. `individuals_ui.mjs`: 26 passed, 0 failed.

**Static guards:**
- `check_migration_parity`, `check_http_client_timeouts`, `check_pinned_supply_chain`, `airgap_check` and `gen_http_client_inventory --check`: pass.
- `perf_load_suite --selftest`, `check_client_content --selftest`, `check_overlay_thin --selftest` and `apply_overlay --selftest`: pass.
- Client-name grep over `git diff --name-only <cut>`: no hits.
- `check_client_content --report`: 0 hits.

**Mutation proofs.** Each guard was reverted, the check run, then restored:

| Guard reverted | Check that failed |
|---|---|
| Reason-text fix (`languageRecord` branch removed) | `e2e_reason_text_languages` step 3: the edit keeping the retired text was 400 |
| Availability validator (`existsById` check removed) | `e2e_jurisdiction_availability`: an unknown profile was accepted |
| `requireGlobal` in `MasterDataService` | `e2e_jurisdiction_availability`: a submit with a jurisdiction was accepted |
| Hook (rekyc-last check) | A planted order with rekyc not last exits 2; with the check disabled it ran with exit 0 |
| Content guard (`git grep` pattern emptied) | `check_client_content --selftest` failed 6 plants |
| `--no-renames` in the thin guard | The rename plant (base `README.md` moved into `client/acme/`) passed unflagged |
| Tool: stale check disabled, `--check` treating PENDING as in force, `after` ignored, `stages` ignored (one combined run) | Assertions 7, 5, 14 and 15 failed (50 passed, 11 failed) |

**What did not run, and why:**
- Assertion 17 (`module-setting`): no private AI CAM module is booted, so the kind is NOT_PROVED (§7).
- `e2e_postgres_profile`: not run. Lane a adds no migration and no persistent state; the integrator runs it once after lane f.

## 5. Independent review

A Workflow with six agents: a backend lens, a frontend lens and a test-honesty lens, each followed by an adversarial verifier.

| Lens | Finding | Verdict | Fix |
|---|---|---|---|
| backend | The thin guard missed a rename of a base file into `client/<x>/` | CONFIRMED | `--no-renames` and a selftest plant |
| backend | A pending `master-patch` record whose live record had moved since the maker's run would be approved, dropping the bank's later value | CONFIRMED | The checker refuses STALE with exit 1 and names the record to reject. New suite block: the bank's later value is kept, and the stale record is rejected |
| frontend | A `JURISDICTION_AVAILABILITY` key with spaces around it was accepted but never matched a profile at onboarding | CONFIRMED | Refused with a sentence; the suite adds `"BH-CBB "` |
| tests | Wildcard in-force declarations could hide a new seeded item | CONFIRMED | 681 explicit entries; `match()` is exact, `*` refused |
| tests | `--live` posture checks read seeded keys only | CONFIRMED | `load_active`: posture checks read every ACTIVE record |
| tests | The overlay suite's audit count failed open on an unreadable trail | CONFIRMED | Fails closed on non-200; an empty trail reads 0 |
| tests | The production plan's exit code was not checked | REFUTED (the refusal text was checked) | Exit-code check added anyway |
| tests | The demo-overlay check sat behind an `if exists` | CONFIRMED | A presence check first |

The affected suites and selftests were re-run after the fixes (§4).

## 6. Decisions taken

- **The principal read.** `GET /config/api/governance/rbac/principal` is not served by config-service (404). Every helix-common service serves it, so the tool reads it from limits, then risk, then decision. The role check is otherwise as the brief describes.
- **`--plan` always re-records the patch values** (base, latest, head) into the receipt. A stale receipt is never trusted past a fresh plan.
- **Pack-patch rediscovery without a receipt.** The tool accepts the line's head, or an inactive version above it, when that version is a fixed point of the ops. A re-run therefore never re-drafts over its own draft, and `--check` reads green once activated.
- **A stale pending record is refused, not re-submitted.** A person rejects it and re-runs the maker. This keeps maker ≠ checker visible on the trail.
- **`list-add` with `match` refuses to overwrite** an existing element that matches but differs.
- **A padded availability key is refused, not normalised.**
- **Where the probes live.** The probe workflow line is on jurisdiction `XO-PROBE`. The PD, staging, auto-decision and EXPOSURE_LIMITS probes are on BH-CBB lines. So the IN-RBI / AE-CBUAE canon (assertion 12) is byte-identical.
- **The language "and back"** is a second one-step manifest run inside the suite, so the fixture's `--check` stays meaningful (the default is `ar` when it runs).
- **The auto-decision probe.** `set-key /mode DECLINE_ONLY` over `cbb_auto_decision_sme_illustrative` v1. The validator needed no extra keys for that mode.
- **What the preview endpoints return.**
  - Calibration: `activeBasis NO_ACTIVE_PACK` for a BH-CBB line with nothing in force.
  - Staging: `exposuresInScope`.
  - Auto-decision: `casesConsidered`.

  The server refuses a truncated or incomplete preview; the tool quotes the refusal.
- **`--live` scope.** `e2e_base_posture --live` still classifies seeded keys only, but runs its posture checks over every ACTIVE record.
- **Outputs that are not byte-identical:**
  - Fresh installs list identity types PASSPORT first. Existing stores are unchanged: the seed is absent-only.
  - BH-CBB is no longer offered at onboarding (AE-CBUAE already was not). Existing stores get both records on their next boot, by design.
  - The Masters catalogue gains one entry.
  - A DECLINE_REASON edit that keeps a retired language's text is now accepted; it was 400 before.

## 7. What was cut, and what must follow

**`module-setting` (assertion 17).** It stays NOT_PROVED: exit 2 in every mode, `--validate` included.
- **Why.** The suite boots no private AI CAM module, and lane a's stack harness has no recipe for one.
- **What must follow:**
  - the scope: boot the module on an OS-assigned port beside the private stack, and find its route (the gateway's AI CAM module route, or its base URL);
  - the anchors: `NOT_PROVED` in `apply_overlay.py`, and a new block in `e2e_overlay_applier.py`;
  - the assertions: as brief assertion 17. A `masters:settings` holder writes a probe setting, it reads back, and it is restored in `finally`. A non-holder is refused, and the module is quoted.

## 8. Open questions for the owner

None that change an answer.

## 9. Proposed CLAUDE.md text

To follow the bullet "**Air-gapped is the default posture; `scripts/airgap_check.py` proves it**":

- **Base names no client; an overlay is applied, never coded** (U1, `docs/OVERLAYS.md`).
  - **The content guard.** `scripts/check_client_content.py` reads every deny pattern, exclusion and allow row from `scripts/client_content_policy.json`; the script names no client. In base mode, a top-level `client/` directory fails it. A client branch keeps everything in `client/<name>/`, and `check_overlay_thin.py` (`--no-renames`) fails any other difference from base. A client's `client/<name>/regression.json` suites run before the rekyc suites, which stay last (`run_regression.py`, exit 2 otherwise).
  - **The overlay tool.** `scripts/apply_overlay.py` applies a `helix.overlay/1` manifest through the governed public APIs only: masters, master patches, packs, pack patches, sign-offs, preview-acks, FX and the default language. It never uses a SERVICE door, `auto-decision/control` or a `_test` switch.
  - **Roles.** Each person runs only their `--role`, with their own bearer under ENFORCED (`--actor` only under PERMISSIVE). The tool checks HUMAN, the authority and maker ≠ checker before any write; the server still enforces every rule.
  - **`after` and `stages`.** An `after` step WAITS until its named steps are in force. A step outside the run's `stages` is SKIPPED_BY_STAGE.
  - **Stale check.** A `pack-patch` re-reads its line before the POST against the receipt's base / latest / head, and reads `basedOnVersion` back. A pending master-patch record that the live record has moved past is refused STALE.
  - **Production.** It refuses an `illustrative:true` payload and a seeded illustrative base.
  - **Two homes.** Generic overlays go under `config/overlays/<name>/`; a client's goes in `client/<name>/overlay/manifest.json` on its branch only.
  - **`JURISDICTION_AVAILABILITY/<profile>` `{onboarding: boolean}`** is global only: `requireGlobal` runs in `MasterDataService` submit and approve, and a jurisdiction is 400. The key is an existing profile, written exactly. An absent record means the jurisdiction is offered. AE-CBUAE and BH-CBB ship `false`. It hides a jurisdiction at onboarding and blocks nothing at the API.
  - **Reason texts.** An edited DECLINE_REASON may keep or correct a `customerTexts` language that the live record already carries, even once that LANGUAGE is retired. A new key, or a new record, needs an ACTIVE language.
  - **Base posture.** `e2e_base_posture` (read-only; `--live` on a merged stack) fails any seeded IN_FORCE item not declared, exactly and with a reason, in `config/base-posture/in-force.d/*.json`.
  - **Suites:** `e2e_overlay_applier`, `e2e_jurisdiction_availability`, `e2e_reason_text_languages`, `e2e_base_posture`.

## Integration fixes (round 2)

Review findings closed on the integration tree (uncommitted there; the integrator commits).

| Finding | Fix |
|---|---|
| F1 | `frontend/src/pages/IpNotes.tsx`: the IP-note dialog no longer reads the onboarding list. Its jurisdiction is the counterparty's own, shown read-only (as + New deal books one), checked against every ACTIVE profile (`config.jurisdictions()`). A counterparty with no jurisdiction, a jurisdiction that is not an active profile, or an unreadable profile list blocks the draft with a sentence naming it. Nothing picks another jurisdiction. **Not done (follow-up):** a server refusal of a mismatched jurisdiction. `IpNoteService` holds only the request's counterparty id / ref / name, and origination's `CounterpartyClient` reads the sector fail-soft (its DTO has no jurisdiction), so the refusal needs a NEW strict counterparty read. No suite sends a mismatched jurisdiction today (`e2e_ip_note`, `e2e_queue_truth` both IN-RBI on IN-RBI). |
| F2 | `frontend/src/pages/Counterparties.tsx`: the onboarding hint names no jurisdiction ("Only the jurisdictions open for onboarding are listed (Master Data → Jurisdiction availability)."). The integrator re-keyed the Arabic catalogue entry to the new text (`ui-translation-ar.json`, onboarding namespace). |
| X3 | `config/base-posture/README.md`: the format section is the schema `load_declarations` enforces (master `type` + `key` exact, optional exact `jurisdiction`, absent = global; pack `jurisdiction` + `type` + `code` exact; a reason on every entry; no `*`), with an exact example drawn from `u1-a.json`, and the re-signed seeded pack rule (c3587fa). `e2e_base_posture --selftest` parses the README's example and fails if the suite would refuse it. |
| T1 | `scripts/check_client_content.py`: an excludeLines match no longer drops the line. `mask_excluded` blanks each span (found on the original line; word characters → `_`, others → space, so a neighbouring token keeps its word boundary) and the line is matched again. The policy's `data:` pattern now covers the URI's base64 body (`…;base64,[A-Za-z0-9+/=]*`), so plant 3 still skips. New plants 3a / 4a / 5a: a token beside a short `data:` URI, after a 200-character run, and beside an integrity hash are hits. Hard run over the tree: 0 hits, so CI's guard step dropped `--report`. |
| T2 | `scripts/e2e_base_posture.py`: under `--live`, `load_packs` reads every `rule_packs` row whoever drafted it; an ACTIVE person-drafted pack is in force (JURISDICTION_SCOPED, like every pack) and needs its declaration; the BH-CBB unsigned / inactive check reads every BH-CBB row; "its 16 seeded rule packs" counts the seeder's rows. Seeded mode is unchanged. The c3587fa exemption reads seeded rows only (a person-drafted signed, inactive row never excuses a declaration). New `--selftest` (no stack, scratch SQLite): a person-drafted ACTIVE BH-CBB pack FAILS both checks under `--live` and passes them once removed. |

**Run:** `e2e_base_posture --selftest` 26/0 (and FAILS with the old seed-only filter, the old exemption or the old README); `check_client_content --selftest` PASS (and FAILS with the whole-line skip or the old `data:` pattern); `check_client_content` hard: 0 hits; `check_overlay_thin --selftest` PASS; `npx tsc --noEmit -p .`, `vite build`, `ui-contract-lint --strict` on both screens (0) and every `npm run *:selftest`: pass. Not run: any live suite.

**Integrator, after the round:** the README states that `in-force.d` declares base seeds only (a person-drafted new line that `--live` reports is a finding for that deployment, never an entry here); the `--selftest` scratch store is removed at exit; CI runs the content guard hard (row 6's `--report` no longer applies), re-checked at zero hits on the final tree.

## Integration fixes (round 3: the seeding race)

The integrator's full run on a fresh stack failed `e2e_base_posture --live` once, 29 / 1: "BH-CBB has its 16 seeded
rule packs" read 9. `run-all.sh` reports a service UP when `/actuator/health` answers, and Spring Boot answers it before
the CommandLineRunners run; `RulePackSeeder` (no `@Order`) runs last, so the audit, started at once, read the store
while BH-CBB's packs were still being written (created 04:22:59.356–.537, the audit at 04:22:59). The store held 16 a
moment later.

`scripts/e2e_base_posture.py` now waits for the store to settle before its audit (`settled`: the row counts and highest
ids of `master_records` and `rule_packs` unchanged for 3 s, within 120 s) and states it as a check ("config-service's
store settled before the audit"), so each mode has one more check than before. `--selftest` does not call it (26 / 0).
The general fix, a readiness signal `run-all.sh` waits for after the seeders, is a follow-up: any suite started the
moment `run-all.sh` returns can meet the same window.
