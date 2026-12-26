# U1 lane b handoff — the renewal pack

Branch `claude/ubi-u1-b-renewal`, cut from `3633ce64`. No pull request was opened and nothing was merged. No
`product/base` fix commit was named to this session, so none was merged.

A **renewal** is a deal whose structure was copied from a prior deal (origination's
`structure.copiedFromReference`). The pack quotes three owners' reads for it. It recomputes nothing, writes
nothing, and moves no figure of record.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| 1. `cps.assessment` | `RenewalPackReads.assessment`, `FiguresPackageService.renewalPack` / `renewalPackSections` | Quotes risk's `GET /api/assessments/{ref}/of-record` (the confirmed assessment) through the existing `decision.risk` client (`UpstreamClient.riskRead`). The facts are the case view's own field list, now `CaseViewService.ASSESSMENT_FACTS`, which both readers use. There is a table of facts (pointer `/<field>`) and a table of assessed limits (`/result/facilities/i`). A 404 is NOT_STATED: "risk-service holds no confirmed facility assessment of record for <ref> (<upstream reason>)". Any other failure is NOT_STATED with `UpstreamErrors.reason`. |
| 2. `cps.prior_conditions` | `RenewalPackReads.priorConditions` | The prior deal is `copiedFromReference`. Its rows come from decision-service's own registers, each with `endpoint` + `pointer`:<br>• conditions precedent (`/decision/api/cps/{prior}`, `/i`);<br>• covenants, each with its latest tracking schedule (`/decision/api/covenants/tracking/{prior}`, `/i`), or the covenant row itself (`/decision/api/decisions/{prior}/covenants`, `/i`) when it is not tracked;<br>• CAD deviations and waivers (`/decision/api/cad/cases/{id}`, `/deviations/i`).<br>Each row carries the register's own state (`registerStatus`) and the pack's reading of it (`status`: MET / BREACHED / WAIVED / OPEN / NOT_STATED). A deal not copied from another is NOT_STATED, reason "not a renewal". |
| 3. `cps.projection_validation` | `RenewalPackReads.projectionValidation` | Reads lane c's `GET /risk/api/risk/{ref}/projection-validation` verbatim, with lines at `/lines/i`. A 404 is NOT_STATED, reason "projection validation is not installed". Any other non-200 is NOT_STATED, reason "risk-service's projection-validation read could not be read: <UpstreamErrors.reason>". |
| 4. The three sections | `FiguresPackageService` | CPS-only (`replacesModuleSection` null) at orders 995, 996 and 997, in part CPS. Their text is appended after `conductText`. The package now has 15 figure sections. `notStated` gains `assessment` / `priorConditions` / `projectionValidation`, and `body.projectionValidation` holds the verbatim read or null. `e2e_aicam_memo` pins the exact 15-key set, and its run_regression description is updated. |
| 5. `secAccountConduct` | `CreditProposalService` | The proposal's account-conduct section keeps the borrower-profile block unchanged. It then quotes portfolio's core-banking conduct read: each account's latest period, verbatim, with its source. When nothing is delivered it reads "Core-banking account conduct: not stated — <portfolio's note>.". The old sentence saying the feed "is not wired" is gone. |
| 5b. RENEWAL_CAM sections | `CreditProposalService` `secAssessment` / `secPriorConditionCompliance` / `secProjectionValidation` | Keys `assessment`, `prior_condition_compliance`, `projection_validation`. Every value is from the same reads; a gap reads "Not stated — <reason>.". |
| 5c. Reads before the transaction | `RenewalPackReads.pack`, `DecisionController` generate / preview | The controller takes the four reads before `generate` / `preview` open their transaction and passes them in. The older entry points (no pack) still read inside, as before. |
| 6. `PROPOSAL_FORMAT/RENEWAL_CAM` | `config-service/.../seed/RenewalPackSeeder.java` (`@Order(33)`) | Absent-only (`seedIfAbsent`), ACTIVE, segment `""` (explicit pick only), `illustrative: true`. It is FULL_CAM's 24 sections with the three renewal sections inserted after `account_conduct`. Declared in `config/base-posture/in-force.d/u1-b.json`. |
| 7. Module sections | `modules/ai-cam/seed/` (`sections.json`, `template.json`, `prompts/p2_assessed_limits.md`, `prompts/p2_prior_conditions.md`), `docs/formats/credit-application-full-review.md`, the seed / dashboard tests | The template goes from 26 to 28 rows:<br>• `p2_assessed_limits` (order 26) and `p2_prior_conditions` (order 27), in Part II, not mandatory, `depends_on []`;<br>• `p3_attachments` moves to order 28;<br>• the policy job (`p2_policy_exceptions`) now also depends on the two new rows (`test_policy_reconciliation` pins its dependencies to every Part II section).<br>`AiCamSectionMap` maps both codes NOT_IMPORTED, skipped at the module (see §6). |
| 8. `run_case.py --renewal` | `docs/demo-case/run_case.py` | With the flag:<br>• the prior deal records a SINGLE structure;<br>• after it is decided and booked, a synthetic renewal is opened through copy-from;<br>• its spread re-keys the prior spread of record, labelled synthetic;<br>• it is rated and priced, and its assessment is run and confirmed;<br>• the pack and a RENEWAL_CAM preview are printed.<br>For the demo's TERM_LOAN the assessment honestly reads "not stated" (`PROJECTIONS_REQUIRED`: no confirmed projection). |
| Suite | `scripts/e2e_renewal_pack.py`, registered after `e2e_memo_studio` | See §4. |

## 2. Commits

```
c479bf28 Renewal pack: cps.assessment, cps.prior_conditions, cps.projection_validation in the figures package
1c6b7056 Renewal pack: core-banking conduct in the proposal, PROPOSAL_FORMAT/RENEWAL_CAM
77b33e26 AI CAM: p2_assessed_limits and p2_prior_conditions; CPS section map
1888cbad U1 lane b: e2e_aicam_memo pins the fifteen figure sections and the 28-row template
5611715e U1 lane b: e2e_renewal_pack (figures package, RENEWAL_CAM, byte-identical figures of record)
82a25afe U1 lane b: run_case.py --renewal, a synthetic renewal of the demo case through copy-from
7194e5f2 U1 lane b: regenerate the AI-BOM (two new AI CAM prompt files)
7bf086e1 U1 lane b: review fixes — reads before the proposal transaction, one memo-view row per section, honest proposal checks
8b902376 AI CAM: the policy job is assessed on the two new Part II sections too
79379df2 U1 lane b: regenerate the AI-BOM (template.json and CreditProposalService changed)
(this file) U1 lane b: handoff
```

## 3. Migrations

None, on either line. Block 350–359 is unused on every service, and those numbers are lost.

## 4. Verification

**Build.** `mvn -DskipTests -Dmaven.compiler.release=21 clean package` passed (exit 0) after the last code commit.

**Full regression.** Fresh `HELIX_DATA_DIR`, then `bash scripts/run-all.sh`, then `python3 scripts/run_regression.py`, run alone on code `79379df2` (the last code commit). Result: **242 suites, 19,313 assertions passed, 0 failed, Overall PASS, in 84 minutes** (5,011 s). That is the cut's 241 suites plus `e2e_renewal_pack` (43); `e2e_aicam_memo` 97 / 0 and `e2e_memo_studio` 115 / 0 inside it. A first full run on another fresh directory was cut off at 183 suites, all OK, when the machine rebooted; the counts above are from a complete rerun on a new fresh directory.

**Reference for the cut** (integrator's message): the full regression on `3633ce64`, run alone on a fresh `HELIX_DATA_DIR` after a clean build, was 241 suites, 19,267 assertions passed, 0 failed, Overall PASS, in 73 minutes. No `product/base` fix commit was named, so none was merged.

**New and changed suites, on the live stack:**

| Suite | Result |
|---|---|
| `e2e_renewal_pack` | 43 / 0. Printed path: `projection validation: NOT_INSTALLED (risk-service answered 404)`. The READ path is for the integrator to confirm after lane c merges. |
| `e2e_aicam_memo` | 97 / 0, module up. The ONLINE branch ran against a fresh module store with the 28-row template. |

**What `e2e_renewal_pack` asserts:**
- **Figures package, `cps.assessment`.** Every fact and every assessed-limit line equals the of-record read at its own pointer, re-read.
- **Figures package, `cps.prior_conditions`.** Every CP, covenant and deviation row equals its register at its pointer, re-read. A covenant row equals its latest schedule. The status mapping is checked, with MET, WAIVED and OPEN all exercised.
- **The 404 rule** for `cps.projection_validation`, printing which path ran.
- **NOT_STATED reasons.** A non-renewal reads "not a renewal" (so does the prior deal itself). No assessment of record (risk answers 404) reads the 404 reason.
- **RENEWAL_CAM.** Each section is checked inside its own markdown section:
  - the assessment's facts as `- **field:** value`, and one table row per assessed facility;
  - one table row per prior-condition row, with kind, reference, status and source pointer on one line;
  - projection validation with the same reason as the package.
- **FULL_CAM for a non-renewal.** RENEWAL_CAM with the three sections removed is byte-identical to FULL_CAM. FULL_CAM carries none of them. Its account conduct states portfolio's own note for that deal's counterparty, at `/obligors/{ref}`.
- **Byte-identical figures of record.** Rating, pricing and capital (risk's summary), the assessment of record, routing (the decision read), covenants, the case view and the envelope are byte-identical before and after, for all three deals. Only `timestamp` / `asOf`-style keys are stripped. Each read's HTTP status is asserted (200, or 404 for of-record where none is confirmed), so two errors are never compared.
- **The seeded payload.** RENEWAL_CAM re-submitted through `POST /config/api/masters/PROPOSAL_FORMAT` is accepted (PENDING_APPROVAL), then rejected, and the record of record is unchanged.

**Mutation proofs** (each built, deployed to decision-service and run, then reverted):
1. `FiguresPackageService` assessment facts (`c.put("value", a.get(k))`) changed to quote `runBy` for `confirmedBy`, a stale field. FAILED: "every assessment fact equals the of-record read at its pointer" (`confirmedBy: analyst.user != credit.officer`).
2. `FiguresPackageService.renewalPack` `noPrior` changed to `extras.renewalNote()`, which drops the "not a renewal" branch. FAILED: "a non-renewal: cps.prior_conditions is NOT_STATED 'not a renewal'" and "the prior deal itself … is not a renewal".

**Module (`modules/ai-cam`, pytest, `--ignore=tests/test_master_payload_view.py`).** 97 tests fail on the branch. All 97 fail the same way on the cut (a worktree at `3633ce64`, with `PYTHONPATH` set to its own `src`). The cut fails two more, `test_knowledge_screen::test_adversarial_runs_screen_in_well_under_a_second`, a timing test. 91 of the failures are `FileNotFoundError` for `modules/ai-cam/frontend/src/...`, which is not vendored here. `test_master_payload_view.py` fails to collect for the same reason, on both trees. One failure was mine (`test_policy_reconciliation`) and is fixed in `8b902376`.

**Frontend** (not touched): `npm ci`, `npx tsc --noEmit -p .`, `npx vite build` and every `npm run *:selftest` (case, work, nomenclature, workbench, lint, screens, session, export, i18n, rtl) passed. The UI-contract lint and the browser suites did not run: no frontend file changed.

**Static guards:**
- `check_migration_parity.py`: OK.
- `check_http_client_timeouts.py`: OK.
- `check_pinned_supply_chain.py`: OK.
- `airgap_check.py`: 22 / 0.
- `gen_http_client_inventory.py --check`: up to date (no new client).
- The client-name grep over every changed file: no match.
- `sbom/` regenerated with `build_sbom.py --skip-maven`.

**Not run:** `perf_load_suite.py --selftest` (not touched) and `e2e_postgres_profile` (no migrations).

## 5. Independent review

One Workflow ran two reviewer lenses (backend and test honesty), neither of which wrote the code. Each was followed by an adversarial verifier.

| # | Finding | Verdict | Fix |
|---|---|---|---|
| B1 | `p2_assessed_limits` / `p2_prior_conditions` mapped CPS_FIGURES to the CPS-only sections. The memo view (`AiCamMemoService.view`) lists a plan row for each, then lists every section with `replacesModuleSection` null again, so on a 28-row store the content showed twice. | confirmed | Both codes are NOT_IMPORTED, skipped at the module, with a reason naming the CPS-only section. `e2e_aicam_memo` now asserts 15 CPS_FIGURES / 7 NOT_IMPORTED and that no figure section is listed twice. `AiCamMemoService` is lane d's file and was not edited. |
| B2 | A tracked covenant row's pointer cites the schedule, not the covenant. | refuted | The tracking list's order and its `covenantId` / `status` match the row. |
| B3 | The new proposal reads (risk ×2, origination ×2, portfolio) ran inside `@Transactional generate` / `preview`, holding the single connection. `account_conduct` is in FULL_CAM, so every FULL_CAM proposal was affected. | confirmed | `RenewalPackReads.pack` is taken by the controller before the transaction (item 5c). |
| T1 | The RENEWAL_CAM assessment check could not fail (it matched `credit.officer` anywhere). | confirmed | Rewritten to check facts and lines inside the section. |
| T2 | The conduct check read the wrong obligor, and the wrong path (`/obligor/` instead of `/obligors/`), so it passed vacuously. | confirmed | Fixed, and it now requires a 200 and portfolio's exact note. |
| T3 | The projection-validation proposal check was vacuous outside the 404 path. | confirmed | Rewritten to check each path. |
| T4 | The non-404 failure mapping is never exercised. | confirmed | Not covered (§7). |
| T5 | Prior-condition references were matched as bare substrings. | confirmed | Matched per table line. |
| T6 | An unused helper. | refuted as a defect | Removed anyway. |

After the fixes, `e2e_renewal_pack` (43 / 0) and `e2e_aicam_memo` (97 / 0) were re-run on the redeployed service, then inside the full regression.

## 6. Decisions taken (conservative defaults) and changed outputs

- **Module row placement.** The new rows sit at the END of Part II (orders 26–27), not after `p2_credit_structure`. Inserting there would renumber 14 rows whose prompts quote their own section numbers, so every existing prompt stays byte-identical. The rows are not mandatory, not fixed-format, and depend on nothing.
- **Section map NOT_IMPORTED, not `fig()`.** The brief said `fig()`, but `fig()` duplicates the content in the memo view (B1), and `AiCamMemoService` is not this lane's file. The module still skips both codes, and the content renders once, as the CPS-only sections, on both 26- and 28-row stores. This is open question 1.
- **Staleness.** The new sections are NOT in `figuresSha256`, which covers figures with stalenessRelevant plus the facilities / collateral / covenants tables. A memo imported before this change therefore stays current; it is not made stale.
- **`packageSha256` / `packageTextSha256` move for EVERY deal**, renewal or not. Every package gains three text lines, the four new tables, the `notStated` keys and `body.projectionValidation`. Nothing keys on `packageSha` except the echo comparison in a fresh memo request.
- **Status mapping:**
  - CP: CLEARED → MET; WAIVED → WAIVED; OPEN → OPEN; REJECTED / WITHDRAWN → NOT_STATED.
  - Covenant schedule: COMPLIANT → MET; BREACHED → BREACHED; WAIVED → WAIVED; SCHEDULED / EXTENDED / OVERDUE → OPEN (an overdue test is not a threshold breach; the register's OVERDUE is quoted beside it); no schedule → NOT_STATED.
  - CAD deviation: APPROVED → WAIVED; PENDING_L1 / L2 → OPEN; REJECTED → NOT_STATED.
- **RENEWAL_CAM** is `illustrative: true`, explicit pick only (no segment default moves).
- **A 404 from projection-validation is always "not installed"**, per the brief, even though a future route could 404 for another reason (open question 2).
- **The suite's master probe** submits and then REJECTS the seeded payload, rather than approving an identical new version, so the seeded record stays the record of record.
- **FULL_CAM proposals change** (not byte-identical to the cut). Account conduct always ends with the core-banking block, either a table or "Core-banking account conduct: not stated — <portfolio's note>." The "not wired" sentence is removed. Every FULL_CAM / RENEWAL_CAM generate and preview through the API now makes the pack's four reads first (about five local calls, outside the transaction).
- **An existing module store** keeps its 26-row template. The baseline installer installs each master key once, so the two new prompt masters install as unused masters, and the template is not upgraded. Publishing a new template version through the module's own maker-checker adds the rows; CPS never writes the store. On a 26-row store the two codes never reach the plan.
- **An unknown skip code** at the module: CPS sends its skip keys, and the module's ack echoes them (`orchestration/main.py:231`). A code that matches no job skips nothing and is ignored.
- **Module text.** "Twenty-six sections" mentions in module ADRs, docstrings and README were left as historical text. Only the pinned tests and the format doc were updated.

## 7. What was cut, and what must follow

Nothing in tiers 1–4 was cut. Follow-ups:
- **The READ path of `cps.projection_validation`** was untested on this branch (no lane c route). The original claim here, that after the merge the suite "prints `READ` and compares every line with the live read", was wrong: on the merged stack the shipped `PROJECTION_VALIDATION_POLICY` is not in force and the fixture's prior deal had no confirmed projection, so the read answered 200 with no line and the comparison was of two empty lists (and the RENEWAL_CAM check expected a header that is never rendered for zero lines). See §10 (X2 / T1 / T2) for what the suite does now.
- **The non-404 failure branch** (any other non-200 → NOT_STATED with the upstream's reason) has no live probe. It needs a private risk stub or a fault switch, which this lane could not add (no `application.yml` or harness edits).
- **The assessed-limits proof uses WORKING_CAPITAL** (MPBF_II on the latest actuals). A TERM_LOAN renewal needs a confirmed projection first (the demo shows NOT_STATED for that reason).

## 8. Open questions for the owner

1. Should the module's `p2_assessed_limits` / `p2_prior_conditions` rows be CPS_FIGURES rows in the memo view, with the CPS-only sections suppressed? That needs `AiCamMemoService.view` (lane d) to skip a CPS-only section that some plan row already shows. As built, they are NOT_IMPORTED rows and the content shows once, as CPS-only sections.
2. Once lane c's route exists, should a 404 that means "no projection validation for this deal" stay "not installed", or should lane c use a different status for it?
3. Should OVERDUE covenant tests read OPEN (as built) or BREACHED?

**Defaults applied (integrator, 2026-12-26).** No owner decision was recorded on these three, so the built behaviour stands as the default until the owner decides otherwise: (1) the two module rows stay `NOT_IMPORTED` and their content shows once, as the CPS-only sections (`AiCamSectionMap`); (2) a 404 reads "projection validation is not installed" (`RenewalPackReads.NOT_INSTALLED`); (3) an OVERDUE covenant test reads OPEN (`RenewalPackReads`). The two suite gaps in §7 (the non-404 branch; an unreadable application) are added when the file is next touched.

## 9. Proposed CLAUDE.md text

To follow the bullet "**Facility assessments are deterministic, governed and pinned**":

- **The renewal pack quotes, never computes** (U1 lane b, decision `RenewalPackReads`). A renewal is a deal whose structure was copied from a prior deal (`copiedFromReference`) of the SAME counterparty: a copy of another counterparty's deal is "not a renewal of this counterparty" (both deals and counterparties named) for the prior conditions, the projection validation and Theme A5's renewed limits, the rule risk's projection validation applies. The figures package's CPS-only `cps.assessment` (risk's assessment of record), `cps.prior_conditions` (the prior deal's CP / covenant-tracking / CAD registers, with the register's own state beside MET / BREACHED / WAIVED / OPEN / NOT_STATED) and `cps.projection_validation` (risk's projection validation; a 404 is "projection validation is not installed") are each a verbatim read with endpoint + pointer, NOT_STATED with the reason otherwise ("not a renewal"), and outside `figuresSha256`, so no memo goes stale. The proposal's RENEWAL_CAM sections and account conduct's core-banking block read the same through `RenewalPackReads.pack`, taken before the proposal's transaction. `PROPOSAL_FORMAT/RENEWAL_CAM` is explicit-pick and illustrative. AI CAM's `p2_assessed_limits` / `p2_prior_conditions` are skipped at the module (NOT_IMPORTED); their content is the CPS-only sections. Nothing moves a rating, price, capital figure, assessment or route (`e2e_renewal_pack`).

## 10. Integration fixes (U1 trial review)

| # | Finding | Fix |
|---|---|---|
| B1 | The pack took ANY copy-from source as the prior deal, so a deal of borrower Y copied from borrower X's deal quoted X's conditions, covenant states and CAD deviation texts (and Theme A5's renewed limits) as Y's, while the same document's projection validation said "not a renewal of this counterparty". | `RenewalPackReads.renewalOf` reads both applications through `MemoSourcesClient.application` (before any transaction) and compares `counterpartyRef` trimmed and case-insensitively, as `ProjectionValidationService` does. A different counterparty is "not a renewal of this counterparty: <ref> (<cp>) is copied from <prior>, a deal of <cpPrior>; …"; an application that is unreadable, not held or names no counterparty is "not a renewal that can be stated: …" with the upstream's reason (never a 5xx). `Renewal` now carries `copiedFrom`; when the source is refused, `cps.prior_conditions`, `cps.projection_validation` (risk is not asked) and Theme A5's `renewal` / `renewedFrom` / `renewedFacilities` are NOT_STATED with that reason, in the package and in the proposal (`pack` runs the check once). `cps.assessment` is deliberately NOT gated: it is the deal's OWN assessment of record (a non-renewal shows its own too), so hiding it would drop a true figure; the suite pins that it is never the prior's. |
| B2 | RENEWAL_CAM printed risk's FRACTIONS (`variancePct`, `tolerancePct`; 0.10 = 10%) under "Variance %" / "Tolerance %" headers, a factor of 100 off. | `CreditProposalService.percentOfFraction`: × 100, HALF_UP to two places, with "%" (−0.0909 → −9.09%, 0.1 → 10.00%); the source line says so and that "Within tolerance" is risk's verdict on the EXACT fraction, before it is rounded to the policy's scale (owner decision 2026-12-25; first written as the fraction as stated, at the policy's scale). The figures package keeps the cells verbatim and states the unit: a note under the lines ("variancePct a FRACTION of the projected figure, tolerancePct the policy's tolerance as a FRACTION; neither is a percentage") and, per line in the text, the fraction with its exact percentage (`display(…, FRACTION)`, e.g. "0.1 (10%)"). No figure of record moves. |
| X2 / T1 / T2 | The RENEWAL_CAM check expected a table header for a read with no line (red on the merge), and the READ-path checks compared two empty lists. | `e2e_renewal_pack`: the prior deal's spread is FY2025 with an ISO 12-month period end and it carries a confirmed SOLO projection; the renewal's spread is FY2026; a probe `PROJECTION_VALIDATION_POLICY` version is put in force maker-checker (config.admin submits, config.checker approves) and the line's payload at start is restored in `finally`. The renewal's read must be EVALUATED with at least one evaluated line BEFORE every cell of `projectionValidationLines` is compared at `/lines/i` (both sides must carry exactly the ten `LineView` fields, so a rename cannot pass as two nulls), the package text and every RENEWAL_CAM row are compared cell by cell, and the variance / tolerance cells must be the percentages of the fractions, not the raw fraction. The RENEWAL_CAM rule is now header + n rows when n > 0, else no table and the Status / Reason / Policy lines equal the read's (proven on the non-renewal, whose read has no line). A new case: a deal of ANOTHER counterparty copied from the prior deal is NOT_STATED with the B1 reason in all three prior-reading sections, risk's own read says the same, and none of the prior deal's rows (source pointers, the CAD deviation text) appear in its package or RENEWAL_CAM while they do appear in the renewal's. The 404 NOT_INSTALLED mapping stays in code, but a known reference never answers 404 on the merged stack: the suite prints which path ran, requires the READ path, and does not claim the 404 path live. |

Not covered live: an unreadable application in the B1 check (needs an origination fault switch), and the 404 / other non-200 mappings of the projection-validation read. AI CAM's request type is derived from `copiedFromReference` in `AiCamMemoService` (not this lane's file) and is not gated by the B1 rule.
