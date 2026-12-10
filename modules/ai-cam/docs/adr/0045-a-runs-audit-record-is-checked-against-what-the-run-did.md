# ADR-0045 — A run's audit record is checked against what the run did

**Status:** accepted · **Date:** 2026-11-07
**Amends:** ADR-0004 (a `section_jobs` row and the run row are now the account the trail is
checked against: every settlement names its job and the claims it settled under, every
failure path writes an event, and the trail's `entity_id` is 128 characters wide)
**Builds on:** ADR-0021 (the trail is append-only and hash-chained, emission is fail-open,
and new actions join an existing family: D-8), ADR-0043 (`failure_fields` builds every
failure event), ADR-0044 (a superseded claim writes and emits nothing)

**Note on ADR-0021.** ADR-0021 keeps the trail fail-open: a lost emit leaves no sign in the
trail itself. This ADR does not change that. It adds a reader that compares a run's rows with
its trail and says what is missing, so a loss is detected rather than prevented.

## Context

The audit trail is written by `audit.emit`, which never fails the work that calls it. A run
could therefore settle with events missing, and nothing would say so. Before this change the
gaps were not only lost emits:

- a failed policy assessment, deviation check or reconcile, a regenerated section that did
  not reach the memo, a failed finalisation and the reaper's requeues wrote no event;
- section events named the section, not the job, so two jobs of one section (two parties, or
  a draft and its regeneration) could not be told apart;
- `run.section_failed` and `run.section_retried` left `case_id` empty, so a reader of the
  case did not see them;
- a re-settle of the run after a retry wrote no new end;
- the trail's `entity_id` was too narrow for some ids: a run section's `{run_id}:{section}`
  with a long section code, and bank master keys of 65 to 80 characters.

## Decision

### 1 — The events a run writes (audit contract 2)

- **Every settlement names its job.** Each kind's completed and failed actions, and
  `run.blocked`, carry `job_id` and `claims` (the job's `attempts` when it settled).
  `run.section_retried` carries `job_ids` and `claims` as a map from job id to attempts.
- **Every failure path writes an event**, built from `failure_fields`
  (`{section, job_id, kind, cause, claims, error_type?, upstream?}`, codes only):
  `run.section_failed`, `run.policy_failed`, `run.deviations_failed`,
  `run.reconcile_failed`, `run.delivery_failed`, `run.finalize_failed`, and `run.blocked`
  for the jobs the blocked-run sweep fails.
- **The reaper writes `run.job_requeued`** for each row its conditional update queued again,
  with `lease_seconds`, and the kind's failed action with cause `lease_expired` for each row
  it failed at the cap.
- **A regeneration's request is recorded.** `run.regeneration_requested` names the jobs it
  queued (`job_ids`), with the requester as the actor.
- **A re-settle writes the run's end again**: `run.completed` with
  `{status, resettled: true, cam_id}`, and sends no notification.
- **`case_id` is set** on `run.section_failed` and `run.section_retried`.
- **`run.blocked` is sent after its commit**, outside the claim lock, and names its jobs
  (`job_ids`). Several orchestration processes can still send it twice; the check counts a
  duplicate once.
- **`audit.emit`'s two warning lines** carry the event's run, case and memo ids, ids only.
  `CORE_FIELDS`, `canonical` and `event_hash` moved into `common/audit.py`, so the check
  re-hashes an event exactly as the audit service did.
- **The contract version.** `runs.audit_contract` and `run.started.detail.audit_contract`
  hold `AUDIT_CONTRACT` (2) for every new run. Contract 1 is the events above; contract 2 adds
  `run.limit_clamped` when the run's settings were clamped as it was created (ADR-0046). A
  run is held to the rules of the contract it was written under.
- Each action is a literal at its call site, and the SPA's `AUDIT_ACTIONS` lists them.
  `docs/contracts.md` §8 lists every action the backend emits, and
  `tests/test_audit_trail.py` holds it to the code.

### 2 — The check

- **`GET /api/runs/{run_id}/audit-completeness`**, for a caller holding both `case:read` and
  `audit:read`, and only for a run the caller may see,
  answers with `orchestration/auditcheck.py` `assess`, which is pure: it reads no database
  and calls no service. The route reads the run's rows, then the trail's `run` and
  `run_section` events for the run (`orchestration/trail.py`, pages of 500, a 30 s timeout,
  at most 5000 events). It writes nothing and is never cached.
- **The states, in order of precedence:**
  - `not_assessable`: the run predates the contract (`predates_audit_contract`), the trail
    holds more than 5000 events for it (`trail_too_large`), or the trail cannot be read
    (`trail_unreadable`);
  - `incomplete`: something expected is missing past its grace, or the trail disagrees with
    the rows;
  - `in_progress`: something expected is still within its grace, or the run has not settled;
  - `complete`: every expected event was found, and nothing disagrees.
- **Grace per rule.** An expected event is awaited, then reported missing: 30 s for a
  settlement (three of `emit`'s ten-second timeouts), 60 s for the run's end, 300 s for a
  regenerated section's delivery. A run whose jobs all finished more than 900 s ago and that
  never settled is `stalled`.
- **The rules** (the module docstring is the full statement):
  - R1 the run has a `run.started`;
  - R2 each settled job's last settlement agrees with its row, and its history is counted
    (below);
  - R3 a settled run's latest `run.completed` has the run's status, and a run with a memo has
    the hand-off's own `run.completed` naming it;
  - R4 a completed regeneration, or a section that joined a memo already delivered, reached
    the memo or recorded that it could not;
  - R5 `run.started` names the sections the run was created with;
  - R6 each event matches the hash stored with it (`event_hash_mismatch`); this shows the
    event matches its own hash, not that the chain is intact;
  - R7 no event names a job the run does not have (`unknown_job`);
  - R9 a run clamped at creation has exactly one `run.limit_clamped`, and an unclamped run
    has none (contract 2);
  - R10 each settled regeneration has a `run.regeneration_requested` naming it;
  - `case_mismatch`: every event is filed under the run's case.
  - There is no R8; that number was not built, and is not reused.
- **R2's counts.** A job's history is counted, never ordered, so two events arriving out of
  order cannot throw it:
  - (a) a job claimed N times has at least N − 1 `run.job_requeued` and
    `run.section_retried` naming it;
  - (b) at least as many failure settlements, besides its last word, as distinct retries;
  - (c) at least as many distinct retries as distinct failure settlements besides its last
    word, judged only where every failure and retry naming the job records `claims`.

### 3 — The wider column

- `audit_events.entity_id` is `String(128)`. `common/db.py` `widen_columns` widens it at
  startup. On PostgreSQL each `ALTER` runs after `SET LOCAL lock_timeout = '10s'`, and a
  widen that fails stops the service with a line naming the table, the timeout and the step
  to take: let the reader finish, then start again.

### 4 — What the run page shows

- A chip and a panel on the run page give the state, and list what is missing, awaited or in
  disagreement, each named as the run page names its job (section, party, kind in words).

### Corrected after review

- **FX-W2-1: only the hand-off names the memo.** An event names the run's memo only when it
  is a `run.completed` with the run's `cam_id` and without `resettled`. That decides R3's
  "memo named" and the moment R4 counts delivery from. The latest `run.completed`, re-settle
  or not, still decides the status.
- **FX-W2-2: a failed reconcile records what it re-drafted.** `run.reconcile_failed` and
  `run.reconciled` carry `revised_job_ids`, the jobs whose re-draft was committed (ids only).
  A claim that no longer holds writes and emits nothing (ADR-0044).
- **FX-W2-3: a regeneration's request is expected (R10).** Each settled regeneration expects
  one `run.regeneration_requested` naming it, within the settlement grace from its
  `finished_at`. It applies from contract 1, since that event is absent only from runs that
  are not assessable.
- **FX-W2-4: residual, not fixed.** See Residuals.
- **FX-W2-5: lost history, by counts only.** R2's counts (a) and (b). Every path that queues
  a job again or adds a claim writes an event naming it: the claim (`_claim_next`) takes
  queued rows only, and a row returns to queued only through the reaper's conditional
  requeue or `retry_section`.
- **FX-W2-6: an event under another case is a disagreement** (`case_mismatch`). The one
  exception is a `run.finalize_failed` whose own read of the case failed, which says so with
  `case_unread: true`. This adds a detail key R-W2-4 did not list; the ruling wins.
- **FX-W2-7: a job's settlements are ordered by claims, not by arrival.** A settlement counts
  as after a retry when it records more claims than the retry gave the job, or as many and
  comes later in the trail. Without `claims` on either event, the trail's order decides.
- **FX-W2-8: an error after a job's own commit is not a superseded claim** (ADR-0044). The
  settlement event is still written, with its ids only if its detail raised.
- **FX-W2-9: `widen_columns` does not wait without limit** (section 3).
- **FX2-1: the run read lists every job.** `GET /api/runs/{id}`, each item of
  `GET /api/runs` and the 202 of `POST /api/runs` carry `jobs`: one entry per job of every
  kind, superseded and skipped jobs included, as `{id, section_code, name, kind, status,
  subject_name}`, so the page can name what the check names by id.
- **FX2-2: an event under another case says so.** The panel reads "Event N (action) is not
  filed under this run's case".
- **FX2-3: three comments the fixes made untrue** were corrected, with no change in
  behaviour.
- **FX-E2E-1: the run page reads the check again until it has an answer.** While the check is
  `in_progress`, the page reads it again just after the earliest awaited grace ends, never
  sooner than 5 s and never later than 60 s, and stops ten minutes after its first read. It
  also reads again when a regeneration finishes and when its poll sees the run's jobs change.
  **FX3-2 changes one stop rule of this:** an `incomplete` check with items still awaited is
  read again too. An `incomplete` check with nothing awaited stops, as do `complete`,
  `not_assessable` and a refused or failed read.
- **FX-E2E-6: the audit lists name things as the run page does**: the section's name, the
  party's name for a per-party job, and the kind in words. A job id appears only in a
  tooltip.
- **FX3-2: an incomplete check is read until nothing is awaited.** Once the page has stopped
  reading, the awaited group's hint says it is as of the last check.
- **FX3-6: every failure but the last is followed by a retry.** R2's count (c). A failed job
  leaves `failed` only through `retry_section`; the reaper fails a job only from `running`,
  and the sweep only from `queued`. Integrator's notes beside it: (c) sets aside a failure
  with the last word's action and claims, as the same settlement written twice (fix 3 gate
  point 2); one lost retry of a job claimed twice or more is named by both (a) and (c), two
  true lines for one lost event (point 3); and a retry lost between two blocks of one job on
  the same claims reads as one block written twice, which is a residual (point 4).
- **FX4-5: a page that has stopped says so.** After the ten minutes, an in-progress summary
  reads as of the last check, and the page says it stopped checking and that a reload checks
  again, for an incomplete check as well.
- **FX4-10: a run cancelled after a retry is still held to its record.** A cancelled run with
  a `cam_id` is also held to the hand-off's own `run.completed`, and a skipped job that a
  failure or a retry names is held to counts (b) and (c).
- **FX4-11: what the count cannot tell apart is said.** R2's docstring says that a failure
  with the last word's action and claims "is read as" the last word written twice. See
  Residuals.
- **FX5-7: the hand-off's own end, named as such.** The R3 item of a cancelled run that
  expects `run.completed` and names no job reads "the run's hand-off of its memo, before it
  was retried and cancelled".
- **Accepted deviations.** fix:audit's deviation 1 (fix gate point 3): count (b) counts
  failures besides the job's last word. It is still a count, and it agrees with the literal
  rule whenever the last word is a completion. The review's forged reaper replay, which set
  an unclaimed job straight to the attempt cap, was replaced in the harness by a run that
  reaches the cap through two real reaper requeues (fix gate point 2): no code path writes
  the forged row.

## Consequences

- A lost event is visible on the run page and through the route, with its rule and the job it
  concerns. It is detected, not repaired: there is no outbox.
- Every replay of a real run in the review harness reads complete, with expected equal to
  found, and every single-event drop the harness makes is caught, except the two FX-W2-4 cases.
- The check reads only run and run_section events; what other services write about the run is
  not checked.

## Residuals

- **R-W2-11.** The hand-off sweep re-emits `run.completed` and re-notifies on every pass for a
  stranded run. A cancel landing during a hand-off may be overwritten. There is no durable
  outbox; this is detection only. Other services' events are not checked. Analyst retries
  count as claims, so a job retried twice by hand and then lost once is failed at once
  (`claims` makes it visible). Runs created before W2 are not assessable.
- **FX-W2-4 (L1).** The check holds the run to its last recorded end, not to every re-settle
  before it, so an earlier end that a later one masks reads complete when it is lost: a
  partial-to-partial re-settle, or the first `run.completed` with `handoff_failed` on a run
  the sweep later delivered. verify3 adds a variant: a failed end with no memo, masked by a
  later hand-off.
- **FX-W2-2.** `run.reconciled`, `run.policy_assessed` and `run.deviations_checked` carry no
  token usage, so those jobs' calls are on the job rows and not in the trail.
- **VF-2 (FX3-7).** A reconcile re-draft committed under a claim lost before the reconcile
  settles is named by no event (ADR-0044).
- **FX4-11 (V3-1).** A job that fails more than once on the same claims (blocked again after a
  retry, before any claim) is counted as failing once, so losing any one of its retries reads
  complete.
- **Fix 3 gate point 4.** A retry lost between two blocks of one job on the same claims reads
  as one block written twice.
- **F4-3.** `cancel_run`'s skip is a write by primary key with no condition on the status it
  read, so a block or a failure that lands between its read and its write reads incomplete
  although every event is on the trail. The follow-up is a conditional skip
  (`status == 'queued'`), as the reaper's requeue is. The same write can overwrite a
  hand-off's settle (the R-W2-11 family).
- A regeneration job that the cancel skipped loses its request unseen.
- `retry_section`'s write is not conditional either, so on PostgreSQL two concurrent retries
  of one section can record stale claims.
- A retried job still in flight when the run is cancelled can still join the delivered memo.
- `run.finalize_failed` is written once for each failing attempt to settle, not once per run.
