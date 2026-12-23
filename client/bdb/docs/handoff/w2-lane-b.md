# Week 2 · Lane b handoff — H.5: monitoring, QA sampling and the kill switch

Branch `claude/bdb-w2-b-monitoring`, cut from `e38f9ee`. No pull request was opened and nothing was merged.

The automated decision lane (H.2/H.3: a dual-signed `AUTO_DECISION_POLICY` that may only decline) now has the controls a
bank runs it under:

- **A kill switch.** One person holding CRO or Head of Credit stops it at once. A second person approves the restart.
- **A QA sample.** A share of its decisions, drawn deterministically, goes to a credit officer for a confirm or flag.
- **A monitoring read.** It states every rate with its numerator and denominator.
- **A drift alert.** It fires when the lane moves outside the bounds its own pack states.

Nothing here decides a deal or moves a figure. A suspension only makes the policy REFER, which leaves routing exactly as it
is today.

## 1. What was built

| Item | Where | Summary |
|---|---|---|
| Kill switch record `AUTO_DECISION_CONTROL` | helix-common `AutoDecisionPolicyValidator` (`CONTROL_TYPE`, `controlProblems`, `controlKey`, `controlCovers`); config `AutoDecisionControlStore`, `AutoDecisionControlController` (`/api/auto-decision-control`, SERVICE-only writes) | One record per scope: `ALL`, `PACK:<pack>`, `SCHEME:<scheme>[@<pack>]`. Suspending writes a new ACTIVE version in one step: the maker is the checker, the person who pulled it. Resuming is a PENDING request approved or rejected by a different person. The store re-checks the person in-process: a non-HUMAN principal (by name, declared kind or AI_AGENT role) is 403, and so is a person holding neither CRO nor CREDIT_HEAD. Only `system.decision-service` (`helix.auto-decision-control.writers`) may call it. A stale resumption (the record moved since it was requested) is 409 `AUTO_DECISION_CONTROL_MOVED`. |
| One source of truth (absorbs `AUTO_DECISION_SUSPENSION`) | config `V2.160` (both lines); `DecisioningMasterValidator`; `MasterController.reject` | Every ACTIVE legacy suspension is copied into one control record per scope. When two records disagree, the suspending one wins, so a lane stays at least as suspended as week 1 read it; otherwise the newest wins. A record naming no pack maps to `ALL`. The legacy rows go INACTIVE and any PENDING ones go REJECTED. Writing either type through the generic master engine is now 400: submit, bulk, approve and reject all refuse. The only reader is `AutoDecisionControlService.suspension`. |
| Kill-switch API and route-lock effect | decision `AutoDecisionControlService`, `AutoDecisionMonitoringController` (`/api/auto-decision/control`, `/suspend`, `/resume-requests`, `/{id}/approve`, `/{id}/reject`) | Missing X-Actor is 400. A reason under 10 characters is 400. A non-person, or a person without the `AUTO_DECISION_SUSPEND` / `AUTO_DECISION_RESUME` ProtectedAction (CRO, CREDIT_HEAD), is 403. A suspend holds the credit-route `ClusterLock` (`DecisionService.ROUTE_LOCK`) while it writes, so the next route REFERs. Each act is audited HUMAN on decision's trail (`AUTO_DECISION_KILL_SWITCH_PULLED`, `_RESUME_REQUESTED`, `_RESUMED`, `_RESUME_REJECTED`; subject `AutoDecisionControl/<key>`) and on config's trail. Suspension and resumption each record a lifecycle notice. |
| Unreadable = suspended | `AutoDecisionControlService` | A route that cannot read the control REFERs, naming why. The state read and every write are 502, never "not suspended". The test-only fault arm `POST /api/auto-decision/control/_test/simulate-unreadable?on=` exists only when `helix.auto-decision.control.test-fault-enabled=true`; `run-all.sh` sets that for the local / e2e stack. |
| QA sampling | helix-common `AutoDecisionQaSampler`; decision `AutoDecisionQaService`, `AutoDecisionQaSweep`, `V99.8.160` `auto_decision_qa_reviews` | Every AUTOMATED decision is considered exactly once (unique index on `decision_id`). It is sampled when SHA-256(`helix.auto-decision.qa\|<id>`), read as 52 bits / 2^52, is below the PINNED pack's `qaSampleRate` and its outcome is in `qaSampleOutcomes` (seeded `["AUTO_DECLINE"]`; `AUTO_APPROVE` is accepted ready for approvals). A sample opens ONE WorkItem (`AUTO_DECISION_QA`, pool `auto-decision-qa.queue`, subject `Application/<ref>`, dedupe `auto-qa:<id>`). The review is CONFIRM or FLAG with a reason, by a person holding `AUTO_DECISION_QA_REVIEW` (CREDIT_OFFICER, CREDIT_HEAD) who did not sign the pack. It closes the WorkItem through `TaskClient.closeMirrorAfterCommit`. Sampling runs after the route lock is released and never touches the decision; a failure is caught up by the hourly sweep. |
| Monitoring read | decision `AutoDecisionMonitoringService`, `GET /decision/api/auto-decision/monitoring?from=&to=&scheme=` | Totals, per scheme and per UTC month: volume, declines, refers and the decline / approve / refer rates. Also the QA counts with sampled share and flag rate, the SHADOW would-be rates and the drift assessment with alerts. Every rate is `{numerator, denominator, basis, status, value}`; with no denominator it is `NOT_STATED`, value null. Override and appeal rates are `NOT_STATED`, because H.4 is lane a's. Early delinquency (DPD > 30 within 6 months, from portfolio exposures) is stated per cohort; the automated cohort is `NOT_STATED` while no automated approval exists. A malformed or inverted date is 400. |
| Drift | `AutoDecisionMonitoringService.assessDrift` / `raiseAlerts`, `AutoDecisionDriftSweep` (daily, and `POST /decision/api/sweeps/auto-decision-drift/run-now` by a person), `auto_decision_drift_alerts` | Thresholds come from the pack's `driftThresholds`, with a scheme's own overriding them: `windowDays`, `minVolume`, `minQaReviews`, `expectedDeclineRate` ± `maxDeclineRateDeviation`, `maxReferRate`, `maxQaFlagRate`. They are validated at draft. Each pack VERSION is judged only on its own evaluations and reviews. A ceiling whose pack states no minimum is NOT_ASSESSED; there is no minimum in code. A breach raises one alert per metric per UTC day (key `drift:<pack>@<v>:<scheme>:<metric>:<day>`, under `KeyedLock`), with an `AUTO_DECISION_DRIFT_ALERT` audit event (SYSTEM) and an `AUTO_DECISION_DRIFT` notice to CRO / CREDIT_HEAD. |
| Seeds | config `RulePackSeeder` (the shipped OFF pack gains `qaSampleOutcomes` and `driftThresholds`), `AutoDecisionMonitoringSeeder`, `UserSeeder` | `credit.head` (CREDIT_HEAD) as a demo person. The QA pool (credit.officer; supervisor credit.head; SLA 72 h). EMAIL_TEMPLATE and NOTIFICATION_ROUTE for `AUTO_DECISION_DRIFT`, `_SUSPENDED`, `_RESUMED` and `_QA_SAMPLED`. |
| Screen | `frontend/src/pages/AutoDecisionMonitoring.tsx`, registered in `screens.ts`, `screen-loaders.ts`, `workbenches.ts` (AI Governance & Telemetry), `case-stages.ts` (`modules`) and `role-scope.ts` (a CREDIT_OFFICER item); `api.ts` `autoDecisionMonitor`; `app-context.tsx` (`credit.head` sign-in persona) | Kill-switch GateButtons (suspend every lane / a policy / a scheme, request / approve / reject resumption), each showing its reason before the click, with confirm dialogs stating the consequence. A QA queue whose deal links open the Deal Workspace, with confirm / flag. The monitoring table shows "x % · n of d" or Not stated. Drift and alerts. Provenance is DETERMINISTIC · POLICY; there is no AI badge. |
| Tests | `scripts/e2e_auto_decision_monitoring.py` (registered in `run_regression.py`, before the last-running `e2e_lifecycle_rekyc`); `scripts/e2e_auto_decisioning.py` §8 now pulls the kill switch; `frontend/e2e/auto_decision_monitoring.mjs` | See section 4. |
| Fixture updates for the new screen | `frontend/scripts/workbench-selftest.mjs`, `frontend/scripts/case-rules-selftest.mjs` (pinned counts +1), `frontend/e2e/fixtures/nav-baseline.json` (stated delta 7), `scripts/case_nav_needles/foundation.json` (the CREDIT_OFFICER line), `docs/HTTP-CLIENT-INVENTORY.md` (regenerated) | These are additive. Nothing else in them moved. |

**How `AUTO_DECISION_SUSPENSION` was absorbed.** Week 1's register was a generic maker-checker master. It could not meet
the H.5 rules: suspension by ONE named CRO / Head of Credit, effective at once, and a resumption gated by role. So
`AUTO_DECISION_CONTROL` replaces it:

- Its records live in the same `master_records` table, so history, `/api/masters` reads and audit all still work.
- The type can be written only through decision-service. That path checks the person and role and takes the route lock.
- `V2.160` migrates any live legacy suspension. It errs towards *more* suspended, never less.
- The legacy type is refused for every write, with a message that names the kill switch.
- `AutoDecisionService` now reads only the control. The `SUSPENDED:` refer-reason prefix is unchanged, so lane a's replay
  and the existing evaluation rows read as before.

## 2. Commits

| Commit | What |
|---|---|
| `f711602` | Backend: control record, store, kill-switch API, QA sampler / service / sweep, monitoring, drift, migrations, seeds, ProtectedActions. |
| `cf6dca7` | `e2e_auto_decision_monitoring`. The fault arm covers every config call. `e2e_auto_decisioning` §8 uses the kill switch. V2.160 maps a legacy record with no pack to ALL instead of failing NOT NULL. |
| `6629f1a` | UI screen, registry, role scope, `credit.head` persona, browser check. |
| `dafbda5` | HTTP client inventory regenerated. |
| `2df5a3c` | Fixes from the independent review (section 5). |
| (this file) | The handoff, plus the final regression report `regression-reports/20261222T032637.*`. |

## 3. Migrations

| Service | SQLite | PostgreSQL twin | What |
|---|---|---|---|
| config-service | `db/migration/V2.160__h5_auto_decision_control.sql` | `db/migration-postgres/V2.160__h5_auto_decision_control.sql` | Data only: absorbs ACTIVE `AUTO_DECISION_SUSPENSION` rows into `AUTO_DECISION_CONTROL` and retires the legacy rows. It is a no-op on a fresh database. |
| decision-service | `db/migration/V99.8.160__h5_auto_decision_monitoring.sql` | `db/migration-postgres/V99.8.160__h5_auto_decision_monitoring.sql` | New tables `auto_decision_qa_reviews` (unique `decision_id`) and `auto_decision_drift_alerts` (unique `dedupe_key`), with their indexes. |

`python3 scripts/check_migration_parity.py`: OK. The V2.160 data migration was exercised against planted rows; it runs as
§0 of the e2e suite. That covers suspending + lifting rows on one pack, a scheme row, a lifted row, a PENDING row, a
no-pack row and an unrelated type. It ran on SQLite only; the PostgreSQL twin was not executed against rows (see section 7).

## 4. Verification

The JDK here is 21, so `-Dmaven.compiler.release=21` was passed on the command line only; no pom was changed.

1. **Build.** `mvn -DskipTests -Dmaven.compiler.release=21 clean package`: success, 12 jars.
2. **Full regression on a fresh `HELIX_DATA_DIR`** with `bash scripts/run-all.sh`, then `python3 scripts/run_regression.py`.
   - **Run 2, the final code** (`regression-reports/20261222T032637.md`): 195 suites, **14 790 passed, 1 failed**, 39 min.
     - `e2e_auto_decision_monitoring` 111 / 0.
     - `e2e_auto_decisioning` 77 / 0.
     - `e2e_frontend_labels` 799 / 0.
   - **The one failure** was `e2e_prompt_injection`: "origination-service did not come up". Its PRIVATE stack did not boot
     while I was running `npm ci` and a Vite build on the same machine.
     - Re-run alone on the same stack right after: **87 passed, 0 failed**.
     - It also passed (87 / 0) in run 1.
     - It touches nothing in this lane. I did not re-run it on `e38f9ee`, because it is not a pre-existing failure.
   - **Run 1, before the review fixes:** 14 809 passed, 4 failed. All four were mine:
     - `e2e_frontend_labels` (1): a case-nav needle pinned the old CREDIT_OFFICER line.
     - `e2e_auto_decision_monitoring` (3): the suite file was edited mid-run, ahead of the jars it was running against.
     - Both were fixed and are green in run 2.
   - No suite that was green on `e38f9ee` is red on this branch.
3. **Frontend.**
   - `npm ci`, `npx tsc --noEmit -p .` and `npx vite build`: clean.
   - `node scripts/ui-contract-lint.mjs --strict`: 0 violations in 189 files.
   - Selftests:
     - case 268 / 0
     - work 110 / 0
     - nomenclature 14 / 0
     - workbench 130 / 0
     - lint 194 / 0
     - screens 18 / 0
     - session 36 / 0
   - Against `npm run dev` and the run-2 stack:
     - `node e2e/browser_smoke.mjs`: 84 passed, 0 failed, 0 page errors.
     - `node e2e/ui_contract_sweep.mjs` (after `e2e/contract_fixtures.mjs`): 2 790 assertions, 0 failed. This includes M1,
       the sidebar baseline with the stated delta.
     - `node e2e/auto_decision_monitoring.mjs`: 19 / 0.
4. **Static guards.**
   - `check_migration_parity.py`: OK.
   - `check_http_client_timeouts.py`: OK.
   - `gen_http_client_inventory.py --check`: up to date after regeneration.
   - `check_pinned_supply_chain.py`: OK.
   - `airgap_check.py`: 18 checks, 0 failed.
   - `build_sbom.py --online` was **not run**: no dependency and no prompt changed. The new clients call only
     config / portfolio / workflow inside the stack.
5. **What `e2e_auto_decision_monitoring` asserts:**
   - The planted-row migration.
   - Validator 400s.
   - Generic master submit / approve / reject refused, and the config store refusing a person directly.
   - Suspending one scheme, and then ALL, makes the very next route REFER (the human route), with every refusal
     (400 / 403).
   - Resume maker-checker: self-approval 403, a second pending request 409, a rejected request leaves the lane suspended,
     resuming a lifted lane is 409.
   - Both trails and the notices.
   - Unreadable means REFER, and the reads and writes are 502.
   - QA sampling is recomputed in Python from the hash at rates 1.0 and 0.5.
   - QA gates: reason, non-person, no role and pack signer are refused; re-review and NOT_SAMPLED are 409.
   - The review closes the WorkItem, and the sweep is idempotent.
   - Monitoring reconciles with the evaluation rows; an empty window is NOT_STATED; override / appeal / automated early
     delinquency are NOT_STATED.
   - The drift sweep: a person only, alerts keyed by version, idempotent, with an audit event and a notice per alert.
   - The baseline deal's rating, pricing, capital, status and decision history are byte-identical after QA, monitoring
     and drift.

## 5. Independent review

I ran a Workflow with two fresh reviewers that had not written the code, a backend lens and a frontend lens, each over
`git diff e38f9ee..HEAD`. Each was followed by an adversarial verifier.

| # | Lens | Finding | Verdict | Fix |
|---|---|---|---|---|
| 1 | backend (important) | The generic `POST /config/api/masters/records/{id}/reject` could reject a pending resumption, skipping the role, person and audit checks. | CONFIRMED | `MasterController.reject` refuses `AUTO_DECISION_CONTROL` (400); asserted in the e2e. |
| 2 | backend | Drift fell back to a minimum of 1 when the pack stated none. | CONFIRMED | No minimum in code: such a metric is NOT_ASSESSED. |
| 3 | backend | Drift judged all versions' evaluations against the newest version's thresholds, and the key had no version. | CONFIRMED | Window and reviews filtered to the version; the key carries `@<v>`; asserted. |
| 4 | backend | The QA sweep could open an orphan task for a sample reviewed mid-sweep. | CONFIRMED | Re-read before opening; close the task if a review overtook it. |
| 5 | backend | QA sampling held the credit-route lock across config and workflow HTTP calls. | CONFIRMED | Sampling runs after the lock is released. |
| 6 | frontend (important) | Early delinquency misread the server's cohort block when it is stated. | CONFIRMED | Renders `rate` with observed / approvals. |
| 7 | frontend | The scheme suspension forced a pack, although the server allows a scheme-wide one. | CONFIRMED | Pack optional for SCHEME ("every policy"). |
| 8 | frontend | Filter and dialog options came from the filtered read. | CONFIRMED | Options come from an unfiltered read. |
| 9 | frontend | "Evaluations 0" when totals are absent. | REFUTED (the server always states a count) | none |

Every affected suite was re-run after the fixes: the whole regression (run 2) and all the frontend checks above.

## 6. Decisions taken (the most conservative option, each reversible)

1. **Suspension is one step, resumption is two.** A suspension is recorded with maker = checker = the person, as the brief
   says. Only the restart needs a second person.
2. **Unreadable means suspended.** The route REFERs, and the state read and the writes are 502.
3. **The legacy register is absorbed, not kept beside the new one.** Conflicts resolve to suspended, and a record with no
   pack maps to ALL.
4. **Generic master writes of the control type are refused.** This covers submit, bulk, approve and reject. The kill switch
   is decision-service's alone, under the route lock.
5. **The QA reviewer.** CREDIT_OFFICER or CREDIT_HEAD may review, but never a signer of the pack that decided. The sample is
   drawn from the PINNED pack version's rate. With a missing or unreadable pack the decision is deferred to the sweep and is
   never sampled at a guessed rate.
6. **Only automated declines are sampled for now.** `qaSampleOutcomes` defaults to `["AUTO_DECLINE"]`; `AUTO_APPROVE` is
   accepted so the pack is ready for approvals.
7. **Flags count against the scheme in drift** (`maxQaFlagRate`) and in the monitoring flag rate.
8. **Drift's baseline is the pack's stated `expectedDeclineRate`.** It is not a computed history. A version is judged on its
   own decisions. No threshold or minimum lives in code.
9. **Early delinquency: DPD > 30 within 6 months, from portfolio exposure rows.** A row is counted only when its reading
   falls inside the window. The human cohort is person-decided approvals of deals the lane REFERred in the period. The
   automated cohort is NOT_STATED until automated approvals exist.
10. **Override and appeal rates are NOT_STATED, with the reason.** Lane a builds H.4; nothing was built here for it.
11. **`credit.head` is seeded** as a demo person (CREDIT_HEAD) and added to the sign-in list, so maker-checker can be
    exercised. The H.5 ProtectedActions are new enum entries whose roles are fixed in code (CRO, CREDIT_HEAD /
    CREDIT_OFFICER, CREDIT_HEAD).
12. **The screen sits in the AI Governance & Telemetry workbench** (the brief's "AI & Controls"). It is also a
    CREDIT_OFFICER item, so the QA reviewer can reach it.

## 7. Open questions for the owner

1. **Should the monitoring read be role-gated?** It is open to any caller today, like the other monitoring reads. It holds
   no personal data, only counts and deal references.
2. **ACTION_ROLE overrides.** config's in-process re-check of the person uses the enum roles (CRO, CREDIT_HEAD). An
   ACTION_ROLE override that widens `auto-decision-suspend` / `-resume` takes effect in decision-service but not in config's
   store. Should config honour overrides, or should the enum stay fixed? I kept it fixed (narrower).
3. **H.4 integration.** When lane a's override / appeal records land, the monitoring read needs their reads to state the
   two rates. The response keys `overrides` / `appeals` are already reserved.
4. **Early-delinquency definition.** Is DPD > 30 within 6 months of the decision, read from the current exposure row only
   when its reading falls in the window, the bank's measure? Exposure history per month would make it exact.
5. **The PostgreSQL twin of V2.160 was not executed against planted rows**, because no private PostgreSQL ran in this lane.
   `e2e_postgres_profile.py` (about 20 min) should run at integration.

## 8. Proposed CLAUDE.md text (not applied — CLAUDE.md is not edited by a lane)

Add after the "automated decision lane declines only" bullet:

- **The automated lane has a kill switch, a QA sample and a drift alert, all deterministic** (BDB H.5, config V2.160,
  decision V99.8.160).
  - **The switch.** `AUTO_DECISION_CONTROL` (scope ALL / PACK / SCHEME; it absorbed `AUTO_DECISION_SUSPENSION`, now
    refused) is written ONLY through decision-service `/api/auto-decision/control`. The generic master submit / bulk /
    approve / reject of either type is 400. Config's `/api/auto-decision-control` is SERVICE-only and re-checks the person
    in-process.
  - **Suspending and resuming.** One person holding `auto-decision-suspend` (CRO, CREDIT_HEAD) suspends, under the
    credit-route lock, so the next route REFERs. Resuming is maker-checker (`auto-decision-resume`, requester ≠ approver;
    a stale request is 409). Unreadable = suspended (REFER; reads and writes 502).
  - **QA.** An automated decision is sampled when SHA-256(`helix.auto-decision.qa|<id>`) < the PINNED pack's
    `qaSampleRate` and its outcome is in `qaSampleOutcomes`, one row per decision, considered after the route lock. A
    sample is one `AUTO_DECISION_QA` WorkItem. Confirm / flag (`auto-decision-qa-review`, a reason, never a signer of the
    pack) closes it via `closeMirrorAfterCommit`.
  - **Monitoring.** `GET /decision/api/auto-decision/monitoring` states every rate with numerator + denominator
    (NOT_STATED with none).
  - **Drift.** Drift reads only the pack's `driftThresholds` (no minimum in code; each version on its own decisions) and
    alerts once per metric per day (`auto-decision-drift` sweep).
  - **Provenance.** The UI says DETERMINISTIC · POLICY, never AI.
  - **Test.** `e2e_auto_decision_monitoring`.
