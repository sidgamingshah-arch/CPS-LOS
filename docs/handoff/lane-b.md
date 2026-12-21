# Lane B handoff — Theme J: notifications wired to the lifecycle and SLAs

Branch `claude/bdb-w1-b-notifications`. No pull request was opened and nothing was merged.

## 1. What is done

| Commit | What it does |
|---|---|
| `c927076` | **Lifecycle notice outbox (helix-common `notify/`).** A lifecycle act writes one `lifecycle_notices` row inside its own transaction, with no HTTP call. The row is delivered after commit: the owner's enrichers are read, `NOTIFICATION_ROUTE` gives the roles and whether the applicant is told, `EMAIL_TEMPLATE` gives the wording, and the applicant's governed channel preference gives the channels. Then it is enqueued. Rows are idempotent on `event|subject|dedupe`. A failure records the error, backs off and retries, and becomes FAILED after 12 attempts. The first failure and the final failure are stamped `LIFECYCLE_NOTICE_FAILED`; a late success is stamped `LIFECYCLE_NOTICE_DELIVERED_LATE`. The scheduled sweep runs under `ClusterLock.runIfFree`. Also in this commit: the migrations, the read API, the sweep API and a test-only fault arm. |
| `6ae7053` | **The emitters.**<br>• decision: routed, decided (approve / conditional / decline / refer = returned, with an `AUTO_` prefix tolerated), disbursed, written off.<br>• origination: withdrawn.<br>• counterparty: closed.<br>**Seeds:** templates and routes for every event, including SETTLED; customer-facing `*_APPLICANT` templates (the decline one carries `{{customerReasonText}}`); the SLA templates; `SLA_NOTICE_POLICY/DEFAULT` with a share of 0.8.<br>**Validators** for `APPLICANT_CHANNEL_PREFERENCE` and `SLA_NOTICE_POLICY`.<br>**SLA notices** (workflow `SlaNoticeService`): ABOUT_TO_BREACH, then BREACHED, then escalating reminders, each sent once.<br>**WorkItem** gains a derived `slaState`.<br>**UI:** `ABOUT_TO_BREACH`, `ON_TRACK`, `NOT_ROUTED` and `ENQUEUED` tones; the chip in Casework and RoleDashboard; master forms. |
| `2ec7bd6` | **Scheduled sweeps.**<br>• `ScheduledSweepRunner` and `/api/sweeps` (status, plus a run-now that takes the same cluster lock).<br>• MER (decision), rating review (risk) and collateral monitoring (origination) run daily on cron.<br>• MER renewal items inside their reminder window become ONE `MER_RENEWAL` WorkItem per cycle for their owner. That item closes when the renewal is cleared or waived. A mirror the workflow service refuses is stamped `MER_RENEWAL_TASK_FAILED` and retried. |
| `9186b99` | `scripts/e2e_lifecycle_notifications.py`, registered in `run_regression.py`, plus smoke section **J**. |
| `a479c6b` | **Fixes from the independent review** (section 3). |
| (this file) | The handoff. |

### How it works

1. **A credit decision is approved.** The approver, the RM of record and CAD ops get one internal notice. The applicant gets one e-mail and one SMS, because their governed preference says EMAIL+SMS. A second sweep sends nothing more.
2. **A deal is declined for a borrower with no preference on file.** The internal notice still goes. The applicant leg is recorded as `NOT_STATED: no APPLICANT_CHANNEL_PREFERENCE record for …`. Nobody's address is guessed.
3. **A task has a 10-hour SLA.**
   - At 8.5 h the assignee is warned (ABOUT_TO_BREACH).
   - At 11 h the assignee, the pool supervisor and the line manager are told (BREACHED).
   - 24 h after the due time, one reminder goes one level further up, to `cro`.
   - Each state is sent once.

## 2. Checks that ran, and their results

These ran on a fresh `HELIX_DATA_DIR` with `bash scripts/run-all.sh`, after `mvn -DskipTests clean package -Dmaven.compiler.release=21` (command line only; this JDK cannot build release 25).

### Run 1: the code before the review fixes (all green)

| Suite | Result |
|---|---|
| `e2e_smoke` | 545 / 0 |
| `e2e_notifications` | 20 / 0 |
| `e2e_notify_center` | 21 / 0 |
| `e2e_notify_lifecycle_events` | 94 / 0 |
| `e2e_notify_schedule` | 28 / 0 |
| `e2e_notify_transport` | 27 / 0 |
| `e2e_lifecycle_outbox` | 66 / 0 |
| `e2e_lifecycle_hardening_emitters` | 98 / 0 |
| `e2e_lifecycle_hardening_origination` | 84 / 0 |
| `e2e_lifecycle_hardening_workflow` | 230 / 0 |
| `e2e_lifecycle_coherence` | 158 / 0 |
| `e2e_workflow` | 148 / 0 |
| `e2e_workflow_engine` | 102 / 0 |
| `e2e_auto_movement` | 69 / 0 |
| `e2e_tat_mis` | 29 / 0 |
| `e2e_covenant_mer_dates` | 33 / 0 |
| `e2e_srm` | 22 / 0 |
| `e2e_rating_validity` | 82 / 0 |
| `e2e_collateral_journey` | 126 / 0 |
| `e2e_exceptions` | 19 / 0 |
| `e2e_collections` | 26 / 0 |
| `e2e_case_view` | 456 / 0 |
| `e2e_lifecycle_notifications` | 66 / 0 |

### Run 2: the code after the review fixes (`a479c6b`, fresh stack)

- `e2e_lifecycle_notifications`: **68 / 0**. This includes the two new person-only refusals.
- The same set of suites as run 1 was re-run on this build. The results are in section 2a below.

### Other checks

| Check | Result |
|---|---|
| `python3 scripts/check_migration_parity.py` | OK |
| `python3 scripts/airgap_check.py` | 17 checks, 0 failed |
| Frontend `npm run build` | OK |
| `node frontend/scripts/ui-contract-lint.mjs --strict` on the 6 changed UI files | 0 violations |
| `nomenclature:selftest` | 14 / 0 |
| `workbench:selftest` | 130 / 0 |
| `case:selftest` | 268 / 0 |
| `tsc --noEmit` | clean |

### 2a. Re-run on `a479c6b`

Every suite of run 1 was re-run on `a479c6b` (fresh stack, fresh data dir) with the same counts and **0 failures**:
smoke 545, notifications 20, notify_center 21, notify_lifecycle_events 94, notify_schedule 28, notify_transport 27,
lifecycle_outbox 66, lifecycle_hardening_emitters 98 / origination 84 / workflow 230, lifecycle_coherence 158,
workflow 148, workflow_engine 102, auto_movement 69, tat_mis 29, covenant_mer_dates 33, srm 22, rating_validity 82,
collateral_journey 126, exceptions 19, collections 26, case_view 456; plus e2e_lifecycle_notifications 68 / 0.

## 3. Independent review: what it found and what was fixed

A code-reviewer subagent read the diff (static read only). The core outbox held: no HTTP call inside a transaction, no deadlock on the single connection, no path where a notice failure rolls back or blocks an act. These points were confirmed and fixed:

- **Bug: one MER item with a null owner stopped the nightly MER sweep.** `Map.of` threw on the null outside the try block, so every scheduled run failed. The payloads are now null-safe.
- **A notice that could not be built was only logged.** It is now stamped `LIFECYCLE_NOTICE_NOT_BUILT` on the deal's trail. A persistence failure is not caught; it fails the act, exactly like the existing outbox row.
- **An enqueue that produced no internal notification looked like a success.** It is now stamped `LIFECYCLE_NOTICE_NO_INTERNAL`.
- **The idempotency key was looked up untrimmed but stored trimmed.** A very long key would have broken the "once" guarantee. The key is now built from the stored parts.
- **The `LIFECYCLE_CLOSED` dedupe key used the clock.** It now uses the closure's own audit event.
- **The notice sweep and sweep run-now accepted any X-Actor.** They now require a named PERSON; a SERVICE or AI_AGENT principal, or an identity the directory cannot resolve, gets 403 `forbiddenAutonomy`.
- **A what-if SLA sweep (`asOf`, test-gated) used the real dedupe keys.** It could suppress the real breach notice later. What-if notices now use a `whatif:` namespace.
- **A failed scheduled SLA sweep was swallowed with an empty catch.** It is now logged.
- **The withdrawn notice's reason** now reads "Not stated".

Two findings were not fixed:

- **`SchedulingEnabler` in helix-common.** Every service already had scheduling switched on through `NotificationSweeper.SchedulingEnabler`, so nothing new is switched on.
- **The notice read is not role-gated.** It matches the existing, ungated `GET /api/notifications`. See open question 3.

## 4. What did not run, and why

- **PostgreSQL two-instance sweep proof** (`scripts/e2e_postgres_profile.py`, about 20 minutes, needs a private PostgreSQL 16 cluster).
  - Not run in this lane.
  - On SQLite the suite proves the lock is taken: two concurrent run-nows give one `RAN` and one `SKIPPED_LOCK_HELD`, in decision, risk and origination.
  - Across two JVMs, the lock relies on `ClusterLock.runIfFree`'s session advisory lock, which is unchanged and already proven by that suite for the notification sweep.
  - The new PostgreSQL twins were only parity-checked, never applied to a live PostgreSQL.
- **Rebuild and table-rebuild migration harnesses.** Not needed: every migration only creates a new table (no ADD COLUMN on a populated table, no rebuild).
- **Browser suites** (`ui_contract_sweep.mjs`, `browser_smoke.mjs`). Not run; static lint and build only.
- **The full `run_regression.py`.** Not run; only the notification / lifecycle / SLA / MER / collateral set listed above.
- **The SETTLED notice has no emitter.** The platform has no settlement act yet (Theme Q). Its template and route are seeded, so Theme Q only has to call `LifecycleNoticeService.record(…"LIFECYCLE_SETTLED"…)`.

## 5. Decisions taken (the most conservative option each time)

- **Notices use their own table, `lifecycle_notices`**, not a third target on decision's `lifecycle_outbox`. `e2e_lifecycle_outbox` asserts that table holds exactly two targets. The table exists in every service, because helix-common's entity is scanned everywhere.
- **The notice row joins the act's transaction**, like the outbox row. If that row's database write fails, the act fails too. Delivery itself never blocks or rolls back the act.
- **CLOSED is the counterparty relationship closure.** Collections cases have no close act. **RETURNED** is a decided REFER.
- **The decided notice is generic over `decisionMode` and reason codes.** It reads `getReasonCodes` / `getDeclineReasonCodes` reflectively, plus `routingBasis.reasonCodes`, so lane a's AUTOMATED / AUTO_DECLINE decisions need no change here. Customer reason text comes from a `DECLINE_REASON` master if one exists; otherwise it is `[reason text not stated]`.
- **The applicant channel preference is the governed master `APPLICANT_CHANNEL_PREFERENCE`**, keyed by counterparty reference, with maker-checker. None is seeded. If it cannot be read, the notice is retried. If it is absent, `NOT_STATED` is recorded.
- **Notification transport is unchanged** (outbox by default). Applicant addresses go only into outbox rows, so no external host is reached. The router sends an SMS-channel row to SMS only.
- **SLA notices never set `slaBreached` and never move a task.** The existing flagging pass is unchanged.
- **The sweep crons are daily and off-peak:** MER 02:17, rating review 02:41, collateral 03:07. Each has an `enabled` property.

## 6. Open questions (answer-changing only)

1. **Who receives the applicant notices in production?**
   - Today they land in the notification outbox; no SMTP or SMS provider is wired here.
   - Should a decline notice to the customer need a human release step (draft → approve) before it is sent?
2. **Where should the customer-facing decline text come from?**
   - Lane a's reason codes, a `DECLINE_REASON` master, or a template field?
   - The code reads a `DECLINE_REASON` master if one exists; none is seeded.
3. **Should the lifecycle-notice read (`GET …/lifecycle-notices`) be role-gated?**
   - It shows rationale and amounts.
   - The existing `/api/notifications` list is not gated, so the two were kept consistent.
4. **Should settlement (Theme Q) notify the applicant?** The seeded route says yes.

## 7. Migration versions used (block 120–129; both lines each)

All files are named `V<v>__j_lifecycle_notices.sql`, in `db/migration/` and `db/migration-postgres/`.

| Service | Version |
|---|---|
| config-service | V2.120 |
| counterparty-service | V109.120 |
| origination-service | V106.120 |
| risk-service | V109.120 |
| decision-service | V99.8.120 |
| portfolio-service | V1.120 |
| copilot-service | V1.120 |
| limit-service | V2.120 (the floor was 2.102) |
| workflow-service | V1.120 |

## 8. Proposed CLAUDE.md text (for the integrator; CLAUDE.md was not edited)

> - **A lifecycle act notifies through its notice row, never inline** (Theme J, helix-common `notify/LifecycleNoticeService`,
>   every service's `lifecycle_notices`).
>   - **Recording.** The act calls `record(Notice)` in its own transaction: one row, idempotent on `event|subject|dedupe`, no HTTP.
>   - **Delivery** happens after commit, OUTSIDE any transaction:
>     - the service's `LifecycleNoticeEnricher`s state the applicant and named people; an owner outage throws, so the notice is retried, never sent to fewer people;
>     - `NOTIFICATION_ROUTE` gives the roles and `payload.applicant`, and `EMAIL_TEMPLATE` the wording (`<EVENT>` internal, `<EVENT>_APPLICANT` customer-facing);
>     - the governed `APPLICANT_CHANNEL_PREFERENCE` (per counterparty ref, EMAIL / SMS) decides the applicant legs. An unreadable preference retries; an absent one is recorded `NOT_STATED`, never guessed.
>   - **Failure.** A failed enqueue stays PENDING with its error. It is stamped `LIFECYCLE_NOTICE_FAILED`, retried with backoff by the sweep (`ClusterLock.runIfFree`), and becomes FAILED after max attempts. It never rolls back or blocks the act. A notice that cannot be built is stamped `LIFECYCLE_NOTICE_NOT_BUILT`.
>   - **Content.** The decided notice carries `decisionMode` and any reason codes generically.
>   - **Invariant.** Nothing on this path writes a status, figure or decision (`e2e_lifecycle_notifications`).
>   - **A NEW lifecycle act** records a notice with a stable dedupe key (an id or an audit-event id, never the clock), and seeds its template and route.
> - **SLA notices are derived, once per state, and never move a task** (workflow `SlaNoticeService`).
>   - `ABOUT_TO_BREACH` is at the governed `SLA_NOTICE_POLICY.aboutToBreachShare` of `slaHours` (seeded 0.8) and goes to the assignee (the pool supervisors when nobody holds it).
>   - `BREACHED` goes to the assignee, the pool supervisors and the `USER_HIERARCHY` manager. Reminders follow every `reminderEveryHours`, at most `maxReminders`, each one level further up.
>   - Dedupe is `sla:<clock>:<dueAt>:<state>[#r<k>]`. The test-gated `asOf` what-if uses a `whatif:` namespace.
> - **A book-wide sweep runs through `ScheduledSweepRunner`** (helix-common; `ClusterLock.runIfFree` under `<app>.<sweep>`), registered as a `ScheduledSweep`.
>   - `POST /<svc>/api/sweeps/{name}/run-now` takes the same lock and is a named person's act (403 for a SERVICE / AI principal).
>   - MER renewal items in their window are ONE `MER_RENEWAL` WorkItem per cycle for their owner, closed on clear / waive.

---
ASSUMPTIONS: lane a's decisions expose reason codes as `getReasonCodes()` / `getDeclineReasonCodes()` or `routingBasis.reasonCodes`; an AUTOMATED decision's `decisionMode` is stored on the decision row.
UNVERIFIED ITEMS: the PostgreSQL behaviour of the new tables and of the two-instance sweep skip (parity-checked only); the browser rendering of the new chips.
OPEN QUESTIONS: section 6.
