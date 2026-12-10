# ADR-0044 — A running job renews its lease

**Status:** accepted · **Date:** 2026-11-07
**Amends:** ADR-0004 (the DB-backed queue's lease is no longer fixed at claim time: a
running job renews it, the reaper changes a row only while the lease it judged is still the
row's, and a worker writes its results only while its own claim stands)
**Builds on:** ADR-0043 (a model call's deadline bounds how long one call can hold a job)

## Context

A section job is a `section_jobs` row claimed by a worker. Before this change the claim set
`claimed_at`, and nothing renewed it. The reaper, every 30 s on worker 0, took any job running
with `claimed_at` older than `CAM_JOB_LEASE_SECONDS` (600) and either queued it again or, at
`MAX_SECTION_ATTEMPTS` (3), failed it as "worker lost". A healthy job that ran longer than the
lease (many model calls, each with retries under ADR-0043's 150 s deadline) was therefore
claimed a second time while the first worker was still running it, and both wrote their
results. `claimed_at` could not simply be moved: it is the start of `duration_ms`, the idle
measure of the blocked-run sweep, and what the run page shows.

## Decision

### 1 — A heartbeat column and a heartbeat thread

- **`section_jobs.heartbeat_at`**, a nullable timestamp, added through `ensure_columns`. It
  is not in `SectionJob.to_dict`. A claim sets it to null.
- **`_lease_heartbeat(job_id)`** wraps `process_job` in `process_next`. It starts a daemon
  thread that calls `_beat(job_id, attempt)` every `CAM_JOB_HEARTBEAT_SECONDS`.
  - `_beat` is one `UPDATE` matching the id, `status = 'running'` and the attempts count the
    job was claimed at. It sets `heartbeat_at` to now and writes `updated_at` to itself, so
    `onupdate` does not move it (it decides which job's row the run view shows).
  - A beat that matches no row ends the thread: the job has finished, or another claim owns
    it. A beat that fails is logged at WARNING by its type and tried again; it never raises
    into the job.
- **The interval.** `CAM_JOB_HEARTBEAT_SECONDS` is read with `limits.env_number` like the
  lease. While it is unset it is `limits.heartbeat_default(lease)`: a third of the lease, at
  most 60 s and at least 1 s. Startup refuses a heartbeat above a third of the lease only
  when the operator set the heartbeat (ADR-0046).

### 2 — The reaper changes only the row it judged

- `reap_stuck_jobs` uses conditional updates:
  `WHERE id = :id AND status = 'running' AND attempts = :a AND
  coalesce(heartbeat_at, claimed_at) < :cutoff`.
  - Below the attempt cap it sets the job `queued` and clears `claimed_at`, `heartbeat_at`,
    `agent_trace`, `tokens_in` and `tokens_out`.
  - At the cap it fails the job: "worker lost after N attempt(s); lease of Ns expired".
- Only a row the update changed counts, so a beat or a newer claim that lands between the
  reaper's select and its update keeps the job. The events of ADR-0045 follow the changed
  rows: `run.job_requeued` for a requeue, and the kind's failed action with cause
  `lease_expired` for a failure.

### 3 — The final-write fence

- `_claim_holds(db, job_id, attempt)` is the first statement of every transaction that writes
  a job's results. It is an `UPDATE` of the row's `updated_at` to itself, matching the id,
  `running` and the claim's attempts count, so the row stays held until the write commits. A
  reaper or a newer claim either lands first, and the fence answers False, or waits and then
  finds the job settled.
- On False, `_superseded(job_id)` logs a WARNING that the job was claimed again, the
  transaction rolls back, and the worker writes nothing and emits nothing. The newer claim
  owns the job, its settlement and the run's finalisation.
- A write a job makes to another job's row (the reconcile re-drafting a sibling section)
  raises `_ClaimLost` when its fence refuses, and the job stops there.

### Corrected after review

- **FX-W1-2: a superseded reconcile writes nothing.** `_run_reconcile` passes its own
  (job id, attempt) to `_revise_section_for_consistency` and to the clean-verdict write,
  including the `revision_limit < 1` branch and every write a re-draft makes to a sibling
  section's row. Each of those transactions starts with `_claim_holds`. On False the
  reconcile rolls back, re-drafts nothing further, writes none of its own results and
  leaves the settlement to the newer claim. The model call itself may already have been
  made; only the writes are fenced.
- **FX-W1-8: the heartbeat tests do not depend on the queue other files leave.**
  `tests/test_job_lease_heartbeat.py` settles every queued or running run at setup, so it
  passes in any order.
- **FX-W2-8: an error after a job's own commit is not a superseded claim.** In the section,
  reconcile, policy and deviation runners, the work after the result commit runs outside the
  branch that re-checks the claim. The run still settles, and the error is logged once at
  ERROR by its type, never as "claimed again". When building the settlement event's detail is
  what raised, the event is still written with the keys that cannot fail (`section`, `kind`,
  `job_id`, `claims`; `_ids_only`), so the audit check of ADR-0045 finds it.
  Integrator's note beside it (fix gate point 4): the test forces a check value that is not a
  dict, which also breaks `run.completed`'s `agent_checks` in `_maybe_finalize`, so that test
  expects the drain to raise and `run.finalize_failed` to be recorded. The worker builds
  every checks entry as a dict itself, so a real run cannot produce that value.
- **FX3-7: the comment above the reconcile's `revised_job_ids` now says what is true.** A
  re-draft committed under a claim that is lost before the reconcile settles is named by no
  event. That is a residual (below), and the comment points to it.
- **FX-W3-4: a lease alone never refuses on a heartbeat nobody set.** The default heartbeat
  follows the lease (section 1); a fixed 60 s default had refused any lease under 180 s.

## Consequences

- A job may run as long as it needs. It is reaped only when its heartbeat stops, which means
  its worker has gone.
- A job is never written twice. Work a lost claim did is redone by the newer claim, and the
  lost claim's results are discarded.
- `attempts` still counts claims, analyst retries included, so a job retried by hand and then
  lost can reach the cap sooner than three lost leases.

## Residuals

- A database outage longer than the lease stops the beats, so a live job can be queued again
  while its first worker still runs. The work is redone; it is never written twice, because
  the first worker's fence then refuses.
- **VF-2 (FX3-7).** A reconcile re-draft committed under a claim that is lost before the
  reconcile settles is named by no event. The newer claim's `run.reconciled` does not name
  it, and when the newer claim finds that section consistent, its clean verdict replaces the
  section's consistency record. Only the section's trace keeps the reconcile's call. Closing
  it needs an event at each re-draft's own commit, which is a new action and out of scope.
  ADR-0045 records it too.
- The reaper still runs only from worker 0's loop, between worker 0's own jobs.
