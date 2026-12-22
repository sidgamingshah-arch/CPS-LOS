# Week 2 · Lane a handoff — H.4 override, appeal and customer reasons · H.6 impact preview before activation

Branch `claude/bdb-w2-a-override-preview` (from `e38f9ee`). No pull request opened, nothing merged.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| **H.4 override** | decision `AutoDecisionReversalService`, `AutoDecisionReversalController`, `DecisionService` (`routeReversal`, `RouteEvaluation`, `qualifyingAuthority`), V99.8.150 | `POST /decision/api/decisions/{ref}/auto/override` `{outcome, reason, reasonCode?, conditions?}`. X-Actor is required (400), and so is a reason (400). The outcome is APPROVE / CONDITIONAL_APPROVE / DECLINE (anything else is 400). A reason code is accepted on DECLINE only, and CONDITIONAL_APPROVE needs at least one condition (400 `CONDITIONS_REQUIRED`). **Who may override:** a person only (a SERVICE / AI principal gets 403 `forbiddenAutonomy`). They must hold authority ≥ the tier the case routes to *now*: a dry run of the ordinary route under the DoA in force, whose tier is recorded on the reversal. It is never the RM of record and never a signer of the pinned pack or of the pack in force (both 403). **Timing:** only within the pack's `overrideWindowDays` (409 after) and only on the decision of record while it is the AUTOMATED decline; a second override is 409. **What it writes:** the decision goes through the ordinary route + decide path, so a committee-tier case convenes the committee with the overrider excluded from voting. The new row carries `supersedesDecisionId` / `autoReversalId`. The automated row is kept byte-identical (append-only supersession). Lifecycle (origination + workflow) is delivered through the outbox. |
| **H.4 appeal** | same | `POST …/auto/appeal` `{reason}`. **Who:** the RM of record only (counterparty-service `rmId`, read live; anyone else 403; an outage 502). **Timing:** within `appealWindowDays` (default 15; 409 after), with one open appeal per decision (409). **Effect:** the case is routed per DoA with basis `REFERRED_ON_APPEAL`, and people decide it on the ordinary path. |
| **Workflow + status while a reversal is open** | workflow `EvidenceService` (`AUTO_DECISION_REVERSED`, `AUTO_DECISION_REVERSAL_FAILED`); origination `StatusOfRecord`, `ApplicationLifecycleService.moveCheck` | A reversal re-fetched from decision reopens the DECLINED workflow (transition `REOPENED`), re-arms APPROVAL at the reversal time (so a late automated DECIDED is stale) and moves the cursor to it. If the route is refused after the reopen, a `…_REVERSAL_FAILED` act puts the workflow back to DECLINED (`WORKFLOW_REOPEN_UNDONE`). Origination treats an AUTOMATED DECLINE that a later row supersedes as non-binding, so the application reads PENDING_APPROVAL during review. `moveCheck` allows leaving DECLINED only in that case. |
| **Customer reasons + held applicant notice** | helix-common `notify/ApplicantNoticeGate`, `LifecycleNoticeService.releaseApplicant`, `NoticeMasterReader.routeFlag`; decision `AutomatedDeclineNoticeGate`; config `LifecycleNotificationSeeder` | The applicant's decline text is the DECLINE_REASON `customerText` (Theme J `LIFECYCLE_DECLINED_APPLICANT`). For an AUTOMATED decline the applicant leg is **HELD** while the route flag `holdApplicantWhenAutomated` is true (seeded true; absent = true). Internal legs go out as before. **Release:** `POST /decision/api/decisions/{ref}/auto/release-notice` `{reason}`. Person-only, X-Actor required, and the releaser is never a pack signer (403). It runs under the route lock, is refused while a reversal is OPEN (409 `REVERSAL_IN_PROGRESS`) and is refused for a superseded decline (409). Outcomes: RELEASED · NOT_HELD · NOT_SENT (no template / leg; stays HELD, retryable) · FAILED (502, retryable). Once released, a second release is 409. |
| **Read endpoints** | decision `AutoDecisionReversalController` | `GET …/{ref}/auto/gates` (what each named person may do, with the server's reason), `GET …/{ref}/auto/reversals`, `GET /api/auto-decisions/reversals/{id}` (re-fetched by workflow). |
| **H.6 preview** | decision `AutoDecisionPreviewService`, `AutoDecisionController` | `GET /decision/api/auto-decision/preview?packCode=&version=`. **Input:** reads the pack strictly from config (404 / 409 another type / 502) and runs it over the F2 decision memory. The reader needs `decision-memory-bankwide` (own-book is 403). **Output:** the agreement matrix (candidate AUTO_DECLINE / REFER × people's APPROVE / CONDITIONAL / DECLINE, reconciling cell by cell with the memory) and every approved deal the candidate would decline, with later performance STATED or NOT_STATED. Labelled `DETERMINISTIC · POLICY`, `modelCall:false`, `writesNothing:true`, with a fingerprint (the same inputs give the same fingerprint). **Inputs not held:** KYC / screening / EWS are NOT_STATED in the reconstructed basis. The PD is quoted from risk's rating only when its grade equals the decision's grade. A missing fact makes the case REFER, never a guess. |
| **H.6 activation gate** | config `ConfigService` (`autoPreviewRequired`, `signoffRefusals`, `previewAckRefusals`, readiness), `RulePackSignoffService`, `client/DecisionPreviewClient` (HelixRestClients `config.decision-preview`, 3 s / 30 s) | For an inactive AUTO_DECISION_POLICY whose mode decides anything (DECLINE_ONLY; APPROVE_AND_DECLINE stays refused at draft), the model-risk sign-off is 409 until **that signer** recorded the preview (`POST /config/api/rulepacks/{id}/preview-ack`, same pattern as RATING_PD_MAP). The ack stores the preview's sha256 with source `decision-service`. OFF / SHADOW need no ack (an ack attempt is 409). |
| **UI** | `frontend/src/pages/AutoDecisionGates.tsx`, `DealWorkspace.tsx`, `RulePacks.tsx`, `api.ts` | **Deal Workspace:** an *Automated decline · people's review* card with the Override… / Appeal… / Release applicant notice… GateButtons. Each button shows the server's reason before the click. The Override dialog asks for the outcome, reason, reason code and conditions. The card also holds the reversal and release history. No AI badge. **Rule-pack sign-off:** the preview modal (DeterministicBadge `DETERMINISTIC · POLICY`, the matrix, the would-be declines) and *Record preview*. |

## 2. Commits

`5a57eca` (WIP) · `adb2a98` · `ee6bf7d` · `d61d1e2` (HTTP inventory) · `377aef6` (review fixes) · the final commit carrying this file and the browser-check pattern fix.

## 3. Migrations

| Service | SQLite | PostgreSQL twin |
|---|---|---|
| decision-service | `V99.8.150__h4_auto_decision_override_appeal.sql` | `migration-postgres/V99.8.150__h4_auto_decision_override_appeal.sql` |

These add nullable `credit_decisions.supersedes_decision_id` / `auto_reversal_id` and the new tables `auto_decision_reversals` and `applicant_notice_releases` (unique `decision_id`). No other service has a migration; the config changes are data (route flag, pack validator). `check_migration_parity.py`: OK.

## 4. Verification

- **Build:** `mvn -DskipTests -Dmaven.compiler.release=21 clean package` (flag on the command line only) → success.
- **Fresh stack:** new `HELIX_DATA_DIR`, then `bash scripts/run-all.sh`, then `python3 scripts/run_regression.py` → **Overall PASS: 196 suites, 14 864 passed, 0 failed** (2 250 s; report `regression-reports/20261222T033422.md`, not committed). Selected suites:

| Suite | Result |
|---|---|
| e2e_auto_decision_override (new) | 62 / 0 (58 on a standalone run: the committee-mode branch asserts only when the deal routes to a committee) |
| e2e_auto_decision_preview (new) | 37 / 0 |
| e2e_auto_decisioning (activation now records the preview-ack) | 76 / 0 |
| e2e_lifecycle_notifications | 68 / 0 |
| e2e_workflow | 148 / 0 |
| e2e_smoke | 549 / 0 |
| e2e_postgres_profile (activation now records the preview-ack) | 116 / 0 |

- **Frontend:** `npm ci`, `tsc --noEmit` OK, `vite build` OK. `ui-contract-lint --strict` has 0 violations in 190 files. All seven `*:selftest` pass. Against `npm run dev`:
  - `browser_smoke.mjs`: 0 non-benign console errors.
  - `ui_contract_sweep.mjs`: 84 / 0.
  - `auto_decision_ui.mjs` (new): **14 / 0**.
- **Static guards:** migration parity OK · HTTP timeouts OK · inventory `--check` up to date (regenerated for `config.decision-preview`) · pinned supply chain OK · `airgap_check` 18 / 0. No prompt or dependency changed, so `build_sbom.py` was not re-run.
- **Two flaky results in an earlier run, explained:**
  - That full run (before the review fixes were deployed) failed `e2e_postgres_profile` 57 / 3. Its decision-service entity probe got another private service's answer, so the failure came from that run's conditions, not from the code. It passed 116 / 0 standalone and again in the final run, so no comparison against `e38f9ee` was needed.
  - The same run failed `e2e_auto_decision_override` because the edited suite ran against undeployed jars. It now passes.
- **Not covered by e2e:** reverting the workflow when a reversal's route is refused after the reopen (`AUTO_DECISION_REVERSAL_FAILED`). It is hard to induce on a live stack; the code path is reviewed only.

## 5. Independent review

Review workflow `wf_e8c778ce-db3` used a backend lens and a frontend/test lens, each followed by an adversarial verifier. It returned 11 findings, all CONFIRMED and all fixed in `377aef6`:

| # | Finding | Fix |
|---|---|---|
| B-F1 | A refused route after the reopen left the workflow reopened | `enqueueReversalFailed` in the same tx; workflow `reopenUndone` back to DECLINED |
| B-F2 | Origination stayed DECLINED during an appeal | `StatusOfRecord` skips a superseded AUTOMATED decline; `moveCheck` allows only that move out of DECLINED |
| B-F3 | The reopen did not re-arm APPROVAL | Re-arm at the reversal time; cursor to APPROVAL |
| B-F4 | Release could race a reversal | Release under the route lock; 409 `REVERSAL_IN_PROGRESS` while OPEN |
| B-F5 | A failed release could not be retried | null / FAILED / NOT_SENT are retryable on the same row; exceptions give FAILED + 502 |
| FE-F1 | The gates read skipped the authority check | The gates precheck runs the dry route + `qualifyingAuthority` |
| FE-F2/F3 | The suites left the pack active on failure | `try/finally` restores OFF |
| FE-F4 | The signer test was vacuous | Signer `policy.signer.w2a` also holds CRO, so only the signer rule refuses it |
| FE-F5 | The browser `/RM/` regex was vacuous | Matches the server's reason under the button (pattern corrected in the final commit: the reason is on its own line) |
| FE-F6 | A conditional override was accepted without conditions | Server 400 `CONDITIONS_REQUIRED` + UI field |

The final regression and browser runs above are after these fixes.

## 6. Decisions taken (most conservative option)

1. **The applicant notice is held** by default for an AUTOMATED decline (`holdApplicantWhenAutomated` absent = true).
2. **Override outcomes** are APPROVE / CONDITIONAL_APPROVE / DECLINE. A reason code is accepted on DECLINE only, and conditions are mandatory for CONDITIONAL_APPROVE.
3. **Override window:** `overrideWindowDays` is optional (1..3650) and defaults to 15 days, the same as the appeal window.
4. **Override authority** is the tier the case routes to *now*, under the DoA in force, and is recorded. A committee-tier case convenes the committee, with the overrider excluded from voting.
5. **Who is excluded:** the signers of both the pinned pack and the pack in force, for override and for release. The RM of record cannot override; they appeal instead.
6. **Release** needs only a named person who is not a signer, with no other role gate.
7. **Outages fail closed:** a directory or RM read outage is 502, and nothing is written.
8. **Appeal routing:** the eligibility block still applies to an appeal route.
9. **Preview inputs:**
   - The preview does not refresh the memory index.
   - KYC / screening / EWS are NOT_STATED in the reconstructed basis, so a pack that tests them refers those cases.
   - The PD is quoted only when the current rating's grade equals the grade decided on.
10. **Preview-ack** is required only for a mode that decides something (DECLINE_ONLY), not for SHADOW / OFF.
11. **Workflow and status during a reversal:** a superseded automated decline is non-binding in origination, and the workflow is reopened (and undone if the route fails).
12. **Pre-existing UI bug fixed:** the preview-ack button on RATING_PD_MAP sign-off was blocked by its own "record the preview" reason. Fixed for both pack types.

## 7. Open questions for the owner (answer-changing only)

1. Should the override window default (15 days when the pack is silent) differ from the appeal window, or should the pack be made to state it?
2. Should releasing a held applicant notice need a role (for example a credit officer or compliance), or is any named non-signer enough?
3. Should an approved override also send the applicant a notice (today only the decline notice is held and released; the later decision's notices follow the normal Theme J routes)?
4. Should the preview refuse (rather than refer) when a pack tests a fact the memory cannot reconstruct (KYC / screening / EWS)?

## 8. Proposed CLAUDE.md text

> - **An automated decline is reversed only by people, append-only** (H.4, decision V99.8.150).
>   - **Override:** `POST /decision/api/decisions/{ref}/auto/override` is by a person with authority ≥ the tier the case routes to now (dry route under the DoA in force, recorded), within the pack's `overrideWindowDays` (default 15). It is never the RM of record and never a signer of the pinned or in-force pack. It decides through the ordinary route + decide path; the new row carries `supersedesDecisionId` and the automated row stays byte-identical.
>   - **Appeal:** `…/auto/appeal` is by the RM of record within `appealWindowDays`, one open appeal, routed `REFERRED_ON_APPEAL`.
>   - **While a reversal is open:** workflow reopens the DECLINED instance (`AUTO_DECISION_REVERSED`, APPROVAL re-armed) and undoes it on `AUTO_DECISION_REVERSAL_FAILED`. Origination treats a superseded AUTOMATED decline as non-binding.
>   - **Applicant notice:** the applicant leg of an AUTOMATED decline is HELD (route flag `holdApplicantWhenAutomated`, default true) until a named non-signer releases it (`…/auto/release-notice`, under the route lock, retryable on FAILED / NOT_SENT). The text is the DECLINE_REASON `customerText`.
>   - `e2e_auto_decision_override`.
> - **An AUTO_DECISION_POLICY that decides anything activates only after its preview** (H.6).
>   - `GET /decision/api/auto-decision/preview?packCode=&version=` reads the pack strictly and runs it over the bankwide decision memory: an agreement matrix and the approved deals it would decline, with later performance. It writes nothing, makes no model call and is shown `DETERMINISTIC · POLICY`.
>   - The model-risk sign-off of an inactive DECLINE_ONLY version is 409 until that signer recorded it (`preview-ack`, source decision-service).
>   - A suite that activates such a pack records the ack first. `e2e_auto_decision_preview`.
