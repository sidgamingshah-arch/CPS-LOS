"""Whether a run's audit record holds everything the run did (ADR-0045).

The run's own rows are the account of what happened: each job and how it
settled, and how the run ended. The trail is the account of what was recorded.
`assess` compares the two. It is pure: it reads no database and calls no
service, so every rule can be tested with rows and events made by hand.

A job that settled is expected to have left the event its kind writes for that
outcome, and the run's end its own. An event the trail holds is found at once;
one it does not hold is awaited for as long as its rule allows the emit that
writes it, then reported missing. Each event read is re-hashed against the hash
stored with it. That shows only that the event still matches its own hash: any
service able to append could append one that matches, so it is not a
verification of the chain, and nothing here says it is.

Rules:
  R1  the run has a `run.started`.
  R2  each settled job's latest settlement agrees with how its row says it
      ended. A retry starts the job's record again: what it settled as before
      is history, not its last word. A settlement is after the job's latest
      retry when it records more claims than the retry gave the job, or as
      many and comes later in the trail; the trail's order alone decides only
      where either event records no claims. The job's history is counted,
      never ordered: a job claimed N times has at least N - 1 requeues and
      retries naming it; at least as many failures, besides its last word, as
      distinct retries (two retries that record the same claims are one); and,
      since a failed job leaves `failed` only by a retry, at least as many
      distinct retries as distinct failures besides its last word. This last
      count holds only where every failure and retry naming the job records
      its claims, so a run written before they did is not judged by it. A
      failure is distinct by the claims it records, and one with the last
      word's action and claims is read as the last word written twice,
      because the two cannot be told apart. So a job that fails more than once
      on the same claims, blocked again after a retry before any claim, is
      counted as failing once, and losing any one of its retries reads
      complete (a residual, ADR-0045). A skipped job that a failure or a retry
      names was skipped by the cancel after its retry, since only a retry
      queues a failed job again: no settlement is its last word, so it is held
      to the last two counts, with every failure naming it counted.
  R3  a settled run's latest `run.completed` has the run's status, and a run
      with a memo has the hand-off's own `run.completed` naming it: a
      re-settle names the memo too, but never stands in for the hand-off. A
      cancelled run has `run.cancelled` in place of its status and, when it
      has a memo, the hand-off's own `run.completed` as well: it was handed
      off before a retry set it running again. A `run.cancelled` on a run that
      is not cancelled is a disagreement, and so is a `run.completed` after a
      run's cancel. The run is held to its last recorded end, not to every
      re-settle before it, so an earlier end that a later one masks reads
      complete when it is lost (a residual, ADR-0045).
  R4  a completed regeneration, or a section that joined a memo already
      delivered, has reached the memo or recorded that it could not. The memo
      was delivered when the hand-off's own `run.completed` says it was.
  R5  `run.started` names the sections the run was created with.
  R6  each event matches the hash stored with it; one that does not is not
      evidence of anything (`event_hash_mismatch`).
  R7  no event names a job the run does not have (`unknown_job`).
  R9  a run whose settings were clamped when it was created has exactly one
      `run.limit_clamped` saying so, and a run that was not has none
      (contract 2 and later). A legacy clamp, recorded where the worker reads a
      run created before that, is read and expected by no rule.
  R10 each settled regeneration has a `run.regeneration_requested` naming it:
      the job proves someone asked for it, and that event is the one record
      of who did.
  case_mismatch: every event is filed under the run's case, since a reader of
      the case sees only the events filed under it. The one event that may
      carry no case is a `run.finalize_failed` whose own read of the case
      failed, and that says so with `case_unread`.
"""
from __future__ import annotations

from datetime import datetime

from cam.common.audit import CORE_FIELDS, event_hash
from cam.common.db import iso

# Which events a run writes for this check to rely on. 1: every settlement names
# its job, every failure path writes an event, and a re-settle writes the run's
# end again. 2: a run whose settings snapshot was clamped writes one
# `run.limit_clamped` (ADR-0046). Stored on the run when it is created and in
# its `run.started`; a run is held to the rules of the contract it was written
# under.
AUDIT_CONTRACT = 2

# How long an expected event is awaited before it is reported missing, by what
# writes it. A settlement is emitted straight after its commit, inside one
# emit's ten-second timeout: three of those. The run's end follows the memo
# hand-off's commit, and a re-settle waits on the finalize lock. A regenerated
# section reaches the memo only after a fetch and a push, each on the 120 s
# client.
GRACE_SECONDS = {"settlement": 30, "run_end": 60, "delivery": 300}

# Every job finished this long ago and the run never settled: it has stalled.
# Longer than the worst memo hand-off, four attempts on the 120 s client with
# 13 s of backoff between them.
STALL_SECONDS = 900

# The most events the check reads for one run. A trail with more is not judged
# on the part of it that was read.
MAX_EVENTS = 5000

# What each kind of job writes when it settles: (complete, failed). Data for the
# check to read; each action is emitted as a literal where its job settles.
_SETTLED = {
    "initial": ("run.section_completed", "run.section_failed"),
    "regeneration": ("run.section_completed", "run.section_failed"),
    "policy": ("run.policy_assessed", "run.policy_failed"),
    "deviation": ("run.deviations_checked", "run.deviations_failed"),
    "reconcile": ("run.reconciled", "run.reconcile_failed"),
    # one part of a long document, read before its sections are drafted (D-19)
    "reading": ("run.reading_completed", "run.reading_failed"),
}
_BLOCKED = "run.blocked"
_COMPLETIONS = {complete for complete, _failed in _SETTLED.values()}
_SETTLEMENTS = {a for pair in _SETTLED.values() for a in pair} | {_BLOCKED}
_RETRIED = "run.section_retried"
# What puts a job back in the queue, so each claim after its first follows one
_REQUEUES = ("run.job_requeued", _RETRIED)
_REQUESTED = "run.regeneration_requested"
_DELIVERIES = ("run.section_regenerated", "run.delivery_failed")
# The jobs a run is created with, so the sections `run.started` names.
_CREATED_KINDS = ("initial", "policy")
_TERMINAL = ("complete", "failed", "skipped")
# How a job the blocked-run sweep failed begins its error.
_BLOCKED_ERROR = "blocked:"


def _naive(when: datetime) -> datetime:
    # SQLite hands back naive datetimes while utcnow() is aware; both are UTC
    return when.replace(tzinfo=None)


def _age(when: datetime | None, now: datetime) -> float | None:
    return None if when is None else (_naive(now) - _naive(when)).total_seconds()


def _detail(event: dict) -> dict:
    detail = event.get("detail")
    return detail if isinstance(detail, dict) else {}


def _named_jobs(event: dict) -> list:
    """Every job an event names, as `job_id` or in `job_ids`."""
    detail = _detail(event)
    named = [detail["job_id"]] if "job_id" in detail else []
    if isinstance(detail.get("job_ids"), list):
        named.extend(detail["job_ids"])
    return named


def _claims(event: dict, job_id: str) -> int | None:
    """How many claims the job had when the event was written, or None when the
    event does not say. A settlement or a requeue records its own job's; a
    retry or a `run.blocked`, which can name several jobs, maps each to its own."""
    detail = _detail(event)
    claims = detail.get("claims")
    if isinstance(claims, dict):
        claims = claims.get(job_id)
    elif detail.get("job_id") != job_id:
        return None
    # bool is an int, and `true` is not a count
    return claims if isinstance(claims, int) and not isinstance(claims, bool) else None


def _after_retry(event: dict, retry: dict | None, job_id: str) -> bool:
    """Whether a settlement came after the job's latest retry. The retry's event
    is sent after its commit, so the retried job can settle, and its settlement
    reach the trail, first: claims place it, not arrival. On the retry's own
    claims it is after only when it is also later in the trail, as a job the
    blocked-run sweep fails after a retry is, unclaimed; the failure the retry
    was of has the same claims and comes before it."""
    if retry is None:
        return True
    settled, retried = _claims(event, job_id), _claims(retry, job_id)
    if settled is None or retried is None:
        return event["seq"] > retry["seq"]
    return settled > retried or (settled == retried and event["seq"] > retry["seq"])


def _last_word(settled: list[dict], job_id: str) -> dict | None:
    """The settlement that is the job's last word: the one on its latest claim,
    or the latest in the trail where any of them records no claims."""
    if not settled:
        return None
    if any(_claims(e, job_id) is None for e in settled):
        return settled[-1]
    return max(settled, key=lambda e: (_claims(e, job_id), e["seq"]))


def _names_memo(event: dict, run) -> bool:
    """Whether an event is the hand-off's own record of the run's memo: a
    `run.completed` naming it that is not a re-settle. Every hand-off writes one
    before any re-settle can exist, the sweep's and the deliver route's too,
    since both hand off through the same finalize."""
    return (event["action"] == "run.completed" and bool(run.cam_id)
            and event.get("cam_id") == run.cam_id
            and _detail(event).get("resettled") is not True)


def _on_the_case(event: dict, run) -> bool:
    """Whether an event is filed under the run's case, where the case's readers
    see it. Only a `run.finalize_failed` whose own read of the case failed may
    carry none, and it says so."""
    if event.get("case_id") is None:
        return (event["action"] == "run.finalize_failed"
                and _detail(event).get("case_unread") is True)
    return event["case_id"] == run.case_id


def _hash_holds(event: dict) -> bool:
    try:
        return event_hash(event["prev_hash"], {k: event[k] for k in CORE_FIELDS}) == event["hash"]
    except (KeyError, TypeError):
        return False


class _Findings:
    def __init__(self, now: datetime) -> None:
        self.now = now
        self.expected = 0
        self.found = 0
        self.missing: list[dict] = []
        self.awaiting: list[dict] = []
        self.disagreements: list[dict] = []

    def check(self) -> None:
        self.expected += 1

    def hit(self) -> None:
        self.found += 1

    def absent(self, rule: str, actions, *, grace: str, since: datetime | None,
               db_status: str | None, job=None) -> None:
        """An expected event the trail does not hold: awaited while its rule's
        grace runs from `since`, missing after."""
        item = {"rule": rule, "job_id": job.id if job is not None else None,
                "section": job.section_code if job is not None else None,
                "kind": job.kind if job is not None else None, "db_status": db_status,
                "expected_actions": list(actions), "since": iso(since)}
        age = _age(since, self.now)
        waiting = age is not None and age <= GRACE_SECONDS[grace]
        (self.awaiting if waiting else self.missing).append(item)

    def disagree(self, rule: str, event: dict, *, job_id=None,
                 db_status: str | None = None) -> None:
        self.disagreements.append({"rule": rule, "job_id": job_id, "db_status": db_status,
                                   "trail_action": event.get("action"),
                                   "seq": event.get("seq")})


def _stalled(run, jobs: list, now: datetime) -> bool:
    if run.status not in ("queued", "running"):
        return False
    if any(j.status not in _TERMINAL for j in jobs):
        return False
    ended = [j.finished_at or j.updated_at for j in jobs if j.finished_at or j.updated_at]
    age = _age(max(ended, key=_naive) if ended else run.created_at, now)
    return age is not None and age > STALL_SECONDS


def _answer(run, now: datetime, *, state: str, reason: str | None, stalled: bool,
            findings: _Findings | None = None) -> dict:
    f = findings or _Findings(now)
    return {"run_id": run.id, "state": state, "reason": reason, "run_status": run.status,
            "stalled": stalled, "expected": f.expected, "found": f.found,
            "missing": f.missing, "awaiting": f.awaiting,
            "disagreements": sorted(f.disagreements,
                                    key=lambda d: (d["seq"] is None, d["seq"] or 0)),
            "checked_at": iso(now), "grace_seconds": dict(GRACE_SECONDS)}


def _started(f: _Findings, run, jobs: list, evidence: list[dict]) -> None:
    """R1 and R5."""
    started = [e for e in evidence if e["action"] == "run.started"]
    f.check()
    if not started:
        f.absent("R1", ["run.started"], grace="settlement", since=run.created_at,
                 db_status=run.status)
        return
    f.hit()
    created = {j.section_code for j in jobs if j.kind in _CREATED_KINDS}
    for event in started:
        named = _detail(event).get("sections")
        if (not isinstance(named, list) or not all(isinstance(c, str) for c in named)
                or set(named) != created):
            f.disagree("R5", event)


def _history(f: _Findings, job, about: list[dict], retries: list[dict],
             latest: dict | None, failed: str) -> None:
    """R2's counts of what happened to a job before its last word: counts and
    never an order, so events that reached the trail out of order cannot throw
    them. A job the cancel skipped after a retry has no last word (`latest` is
    None) and is held to the counts of its failures and retries alone, dated
    from when it was skipped: each event they expect is sent after a commit
    made before then."""
    skipped = job.status == "skipped"
    since = job.updated_at if skipped else job.finished_at
    claims = job.attempts or 0
    if claims > 1 and not skipped:
        # every claim after the first followed a requeue or a retry, and each
        # of those names the job
        f.check()
        if sum(1 for e in about if e["action"] in _REQUEUES) >= claims - 1:
            f.hit()
        else:
            f.absent("R2", _REQUEUES, grace="settlement", since=since,
                     db_status=job.status, job=job)
    if retries:
        # Every retry was of a failure, which is not the job's last word. A job
        # blocked, retried, blocked again and retried again without a claim
        # between gives both retries the same claims, and they count once; a
        # retry that records no claims counts on its own.
        keyed = [_claims(e, job.id) for e in retries]
        distinct = len(set(keyed) - {None}) + keyed.count(None)
        failures = [e for e in about if e["action"] in (failed, _BLOCKED) and e is not latest]
        f.check()
        if len(failures) >= distinct:
            f.hit()
        else:
            f.absent("R2", (failed, _BLOCKED), grace="settlement", since=since,
                     db_status=job.status, job=job)
    # And every failure that is not the job's last word was retried: a failed
    # job leaves `failed` only by a retry, which names it, and nothing claims
    # it in between, so the retry records the failure's own claims. Both are
    # counted once per claims value; a failure on the claims and action of the
    # last word is read as the same settlement written twice (two processes
    # can both block a run), because the two cannot be told apart. Held only
    # where every failure and retry naming the job records its claims: a run
    # written before they did cannot say which failure a retry was of.
    fails = [e for e in about if e["action"] in (failed, _BLOCKED)]
    if all(_claims(e, job.id) is not None for e in fails + retries):
        last = None if latest is None else (latest["action"], _claims(latest, job.id))
        failed_on = {_claims(e, job.id) for e in fails
                     if (e["action"], _claims(e, job.id)) != last}
        if failed_on:
            f.check()
            if len({_claims(e, job.id) for e in retries}) >= len(failed_on):
                f.hit()
            else:
                f.absent("R2", [_RETRIED], grace="settlement", since=since,
                         db_status=job.status, job=job)


def _requested(f: _Findings, job, about: list[dict]) -> None:
    """R10: a settled regeneration's request, the one event that says who asked
    for it, awaited for as long as the job's own settlement."""
    f.check()
    if any(e["action"] == _REQUESTED for e in about):
        f.hit()
    else:
        f.absent("R10", [_REQUESTED], grace="settlement", since=job.finished_at,
                 db_status=job.status, job=job)


def _settlements(f: _Findings, run, jobs: list, evidence: list[dict]) -> None:
    """R2, R10, and R4 for the jobs whose drafts went to a memo already
    delivered."""
    delivered_at = min((e["seq"] for e in evidence if _names_memo(e, run)), default=None)
    by_job: dict[str, list[dict]] = {}
    for event in evidence:
        for job_id in _named_jobs(event):
            if isinstance(job_id, str) and by_job.get(job_id, [None])[-1] is not event:
                by_job.setdefault(job_id, []).append(event)
    for job in jobs:
        if job.kind not in _SETTLED:
            continue
        complete, failed = _SETTLED[job.kind]
        about = by_job.get(job.id, [])
        retries = [e for e in about if e["action"] == _RETRIED]
        if job.status == "skipped":
            # The cancel skips only a queued job, and a failed job is queued
            # again only by a retry: a skipped job that a failure or a retry
            # names was skipped after its retry, and its record is its history.
            # One skipped when the run was created never ran, and none names it.
            if retries or any(e["action"] in (failed, _BLOCKED) for e in about):
                _history(f, job, about, retries, None, failed)
            continue
        if job.status not in ("complete", "failed"):
            continue  # queued and running jobs have nothing to settle yet
        if job.status == "complete":
            wanted = [complete]
        elif (job.error or "").startswith(_BLOCKED_ERROR):
            wanted = [_BLOCKED]
        else:
            wanted = [failed]
        retry = retries[-1] if retries else None
        latest = _last_word([e for e in about if e["action"] in _SETTLEMENTS
                             and _after_retry(e, retry, job.id)], job.id)
        f.check()
        if latest is not None and latest["action"] in wanted:
            f.hit()
        elif latest is not None and ((latest["action"] in _COMPLETIONS)
                                     != (job.status == "complete")):
            # the trail's last word on the job is the other outcome
            f.disagree("R2", latest, job_id=job.id, db_status=job.status)
        else:
            f.absent("R2", wanted, grace="settlement", since=job.finished_at,
                     db_status=job.status, job=job)
        _history(f, job, about, retries, latest, failed)
        if job.kind == "regeneration":
            _requested(f, job, about)

        if job.status != "complete" or not run.cam_id:
            continue
        drafted = latest if latest is not None and latest["action"] == complete else None
        joined_late = (job.kind == "initial" and drafted is not None
                       and delivered_at is not None and drafted["seq"] > delivered_at)
        if job.kind != "regeneration" and not joined_late:
            continue
        after = drafted["seq"] if drafted is not None else 0
        f.check()
        if any(e["action"] in _DELIVERIES and e["seq"] > after for e in about):
            f.hit()
        else:
            f.absent("R4", _DELIVERIES, grace="delivery", since=job.finished_at,
                     db_status=job.status, job=job)


def _run_end(f: _Findings, run, evidence: list[dict]) -> None:
    """R3."""
    cancels = [e for e in evidence if e["action"] == "run.cancelled"]
    ends = [e for e in evidence if e["action"] == "run.completed"]
    if run.status != "cancelled":
        for event in cancels:
            f.disagree("R3", event, db_status=run.status)
    else:
        # a run is never delivered once it is cancelled, so an end after its
        # cancel is wrong
        last_cancel = cancels[-1]["seq"] if cancels else 0
        for event in ends:
            if event["seq"] > last_cancel and cancels:
                f.disagree("R3", event, db_status=run.status)
    if run.status in ("queued", "running"):
        return
    f.check()
    moments = [m for m in (run.finished_at, run.updated_at) if m is not None]
    since = max(moments, key=_naive) if moments else None
    if run.status == "cancelled":
        if cancels:
            f.hit()
        else:
            f.absent("R3", ["run.cancelled"], grace="run_end", since=since,
                     db_status=run.status)
        if run.cam_id:
            # Only the hand-off gives a run its memo, and it writes its own end
            # naming it. That came before the cancel: a run is cancelled only
            # while it runs, and a settled one runs again only after a retry.
            f.check()
            if any(_names_memo(e, run) for e in ends):
                f.hit()
            else:
                f.absent("R3", ["run.completed"], grace="run_end", since=since,
                         db_status=run.status)
        return
    # the latest end, a re-settle or not, says how the run ended; only the
    # hand-off's own end says it delivered the memo
    latest = ends[-1] if ends else None
    status_holds = latest is not None and _detail(latest).get("status") == run.status
    memo_named = not run.cam_id or any(_names_memo(e, run) for e in ends)
    if status_holds and memo_named:
        f.hit()
    else:
        f.absent("R3", ["run.completed"], grace="run_end", since=since, db_status=run.status)


def _clamps(f: _Findings, run, evidence: list[dict]) -> None:
    """R9."""
    if (run.audit_contract or 0) < 2:
        return
    clamped = (run.resolution or {}).get("settings_clamped")
    events = [e for e in evidence if e["action"] == "run.limit_clamped"
              and not _detail(e).get("legacy")]
    if not clamped:
        for event in events:
            f.disagree("R9", event, db_status=run.status)
        return
    f.check()
    if events:
        f.hit()
    else:
        # emitted straight after `run.started`, so it is awaited as long as that is
        f.absent("R9", ["run.limit_clamped"], grace="settlement", since=run.created_at,
                 db_status=run.status)
    for event in events[1:]:
        f.disagree("R9", event, db_status=run.status)


def assess(run, jobs, events: list[dict] | None, *, now: datetime,
           reason: str | None = None) -> dict:
    """The run's audit record checked against its rows.

    `jobs` are all of the run's jobs. `events` are its `run.*` events as the
    audit service serves them, or None when the trail could not be read;
    `reason` names why a trail could not be read whole, when the reader knows.
    """
    jobs = sorted(jobs, key=lambda j: (j.order_no or 0, j.section_code, j.kind or "", j.id))
    stalled = _stalled(run, jobs, now)
    if run.audit_contract is None:
        return _answer(run, now, state="not_assessable", reason="predates_audit_contract",
                       stalled=stalled)
    if reason is not None or events is None:
        return _answer(run, now, state="not_assessable", reason=reason or "trail_unreadable",
                       stalled=stalled)

    f = _Findings(now)
    evidence = []
    for event in sorted(events, key=lambda e: e["seq"]):
        if _hash_holds(event):
            evidence.append(event)
        else:
            job_id = _detail(event).get("job_id")
            f.disagree("event_hash_mismatch", event,
                       job_id=job_id if isinstance(job_id, str) else None)
    known = {j.id for j in jobs}
    for event in evidence:
        for job_id in _named_jobs(event):
            if not isinstance(job_id, str) or job_id not in known:
                f.disagree("unknown_job", event,
                           job_id=job_id if isinstance(job_id, str) else None)
        if not _on_the_case(event, run):
            job_id = _detail(event).get("job_id")
            f.disagree("case_mismatch", event,
                       job_id=job_id if isinstance(job_id, str) else None)
    _started(f, run, jobs, evidence)
    _settlements(f, run, jobs, evidence)
    _run_end(f, run, evidence)
    _clamps(f, run, evidence)

    if f.missing or f.disagreements:
        state = "incomplete"
    elif run.status in ("queued", "running") or f.awaiting:
        state = "in_progress"
    else:
        state = "complete"
    return _answer(run, now, state=state, reason=None, stalled=stalled, findings=f)
