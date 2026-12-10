"""Every failure but a job's last word was retried, and the retry is counted
(ADR-0045).

A failed job leaves `failed` only through the analyst's retry, and the retry
names it: the reaper fails a job only while it runs, and the blocked-run sweep
only while it waits, so neither takes one out of `failed`. R2 counted a job's
requeues and retries against its claims, and its failures against its
retries, and neither saw the retry of a job the sweep failed before its first
claim: its one claim asks for no requeue, and the failures are counted only
against the retries the trail holds. The lost retry, the one event saying who
put the job back in the queue, read complete.

So R2 holds a third count: a job has at least as many distinct retries naming
it as distinct failures naming it, besides its last word. Both are distinct by
the claims they record, so the sweep blocking a retried job again before any
claim, two retries of one failure, or a run.blocked that two processes both
wrote, counts once. The count is held only where every failure and retry
naming the job records its claims: a run written before they did is not
judged by it.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.services.orchestration import worker
from tests.test_job_lease_heartbeat import no_run_left_running  # noqa: F401
from tests.test_orchestration import _create_run, wired  # noqa: F401
from tests.test_run_audit_completeness import (BLOCKED, Trail, _assess, _job, _run,  # noqa: F401
                                               audit_service)
from tests.test_run_audit_completeness_review import (_jobs, _missing, _read, _replay, _retry,
                                                      _section)
from tests.test_run_audit_events import _snapshot_a_cycle

RETRY = ["run.section_retried"]
SECTIONS = ["exec_summary", "financial_analysis"]


def _retry_section(c, run_id: str, code: str, headers) -> None:
    c.post(f"/api/runs/{run_id}/sections/{code}/retry", headers=headers).raise_for_status()


def _blocked_cycle(c, headers) -> dict:
    """A run whose content jobs each wait on the other: the sweep fails both
    before either is claimed, at claims 0."""
    run = _create_run(c, headers).json()
    _snapshot_a_cycle(run["id"])
    worker.drain()
    return run


@pytest.mark.parametrize("lost", [None, "run.section_retried"], ids=["clean", "retry_lost"])
def test_a_job_blocked_before_its_first_claim_has_its_retry_counted(
        lost, wired, analyst_headers, captured_audit, audit_service):
    """The verifier's VF-1, inverted. The analyst retries the executive summary,
    whose partner has settled, and it drafts on its first claim. Its failure
    is not its last word, so a retry naming it is expected."""
    with TestClient(orch.app) as c:
        run = _blocked_cycle(c, analyst_headers)
        _retry_section(c, run["id"], "exec_summary", analyst_headers)
        worker.drain()                     # its partner settled: it drafts now
        _replay(captured_audit, run["id"], drop=lambda e: e["action"] == lost)
        body = _read(c, run["id"])
    (job,) = _jobs(run["id"], section_code="exec_summary")
    assert (job.status, job.attempts) == ("complete", 1)
    if lost is None:
        # the run's start, two settlements, the retry's failure, the failure's
        # retry, and its end
        assert (body["state"], body["expected"], body["found"]) == ("complete", 6, 6)
    else:
        assert body["state"] == "incomplete"
        assert _missing(body) == [("R2", job.id, RETRY)]


def test_a_job_retried_twice_with_no_claim_between_then_drafted_reads_complete(
        wired, analyst_headers, captured_audit, audit_service):
    """Both jobs are retried while each still waits on the other, so the sweep
    blocks them again before either is claimed. The executive summary is then
    retried again and drafts: two retries on the same claims, one counted, of
    two blocks on the same claims, one counted."""
    with TestClient(orch.app) as c:
        run = _blocked_cycle(c, analyst_headers)
        for code in SECTIONS:
            _retry_section(c, run["id"], code, analyst_headers)
        worker.drain()                     # neither is claimable: both blocked again
        _retry_section(c, run["id"], "exec_summary", analyst_headers)
        worker.drain()
        _replay(captured_audit, run["id"])
        body = _read(c, run["id"])
    exec_summary, fin = (_jobs(run["id"], section_code=code)[0] for code in SECTIONS)
    assert (exec_summary.status, exec_summary.attempts) == ("complete", 1)
    assert (fin.status, fin.attempts) == ("failed", 0)
    retries = [e for e in captured_audit if e["run_id"] == run["id"]
               and e["action"] == "run.section_retried"]
    assert [e["detail"]["claims"] for e in retries] == [
        {exec_summary.id: 0}, {fin.id: 0}, {exec_summary.id: 0}]
    assert (body["state"], body["expected"], body["found"]) == ("complete", 7, 7), body


def test_two_retries_of_one_failure_count_once():
    """Two clicks can retry one failure before the job is claimed again, and
    both record the claims it failed on: one retry, of one failure."""
    run = _run()
    fin = _job("financial_analysis")
    fin.attempts = 2
    jobs = [_job("exec_summary"), fin]
    t = Trail()
    t.add("run.started", sections=SECTIONS, audit_contract=1)
    _section(t, "run.section_completed", jobs[0], claims=1)
    _section(t, "run.section_failed", fin, kind="initial", cause="exception", claims=1,
             error_type="RuntimeError")
    t.add("run.completed", cam_id="cam-1", status="partial")
    for _click in range(2):
        _retry(t, fin, claims={fin.id: 1})
    _section(t, "run.section_completed", fin, claims=2)
    _section(t, "run.section_regenerated", fin, late_join=True, cam_id="cam-1")
    t.add("run.completed", cam_id="cam-1", status="complete", resettled=True)
    got = _assess(run, jobs, t.events)
    # the start, two settlements, the join, the end, and the job's history:
    # its second claim's retry, the retry's failure, and the failure's retry
    assert (got["state"], got["expected"], got["found"]) == ("complete", 8, 8), got


def _vf1(*, blocked_claims: bool = True, retried: bool, retry_claims: bool = True,
         drafted_claims: bool = True) -> tuple:
    """VF-1 made by hand: blocked unclaimed, retried, drafted on its first claim."""
    run = _run()
    fin = _job("financial_analysis")
    jobs = [_job("exec_summary"), fin]
    t = Trail()
    t.add("run.started", sections=SECTIONS, audit_contract=1)
    _section(t, "run.section_completed", jobs[0], claims=1)
    t.add("run.blocked", queued=["financial_analysis"], unmet=["exec_summary"],
          job_ids=[fin.id], **({"claims": {fin.id: 0}} if blocked_claims else {}))
    t.add("run.completed", cam_id="cam-1", status="partial")
    if retried:
        _retry(t, fin, claims={fin.id: 0} if retry_claims else None)
    _section(t, "run.section_completed", fin, **({"claims": 1} if drafted_claims else {}))
    _section(t, "run.section_regenerated", fin, late_join=True, cam_id="cam-1")
    t.add("run.completed", cam_id="cam-1", status="complete", resettled=True)
    return run, jobs, t.events


def test_events_without_claims_are_not_judged_by_it():
    """Without claims a failure cannot be told from a retried one, so the count
    holds only where every failure and every retry naming the job records them.
    A run written before they did reads as it always did."""
    run, jobs, events = _vf1(retried=False)
    fin = jobs[1]
    assert _missing(_assess(run, jobs, events)) == [("R2", fin.id, RETRY)]
    # the same loss on a run whose block recorded no claims, with or without
    # claims on what came after it
    for drafted_claims in (True, False):
        run, jobs, events = _vf1(blocked_claims=False, retried=False,
                                 drafted_claims=drafted_claims)
        assert _assess(run, jobs, events)["state"] == "complete"
    # a retry that records no claims is not counted against the failures either
    whole = _assess(*_vf1(retried=True))
    unclaimed = _assess(*_vf1(retried=True, retry_claims=False))
    assert whole["state"] == unclaimed["state"] == "complete"
    assert unclaimed["expected"] == whole["expected"] - 1


def test_a_block_written_twice_as_the_jobs_last_word_needs_no_retry():
    """The sweep's lock is local to one process, so two processes can both block
    a run and both say so. The second record is the same failure on the same
    claims, which makes it the job's last word as well, not one that was
    retried."""
    run = _run("partial")
    fin = _job("financial_analysis", status="failed", error=BLOCKED)
    fin.attempts = 0
    jobs = [_job("exec_summary"), fin]
    t = Trail()
    t.add("run.started", sections=SECTIONS, audit_contract=1)
    _section(t, "run.section_completed", jobs[0], claims=1)
    for _process in range(2):
        t.add("run.blocked", queued=["financial_analysis"], unmet=["exec_summary"],
              job_ids=[fin.id], claims={fin.id: 0})
    t.add("run.completed", cam_id="cam-1", status="partial")
    got = _assess(run, jobs, t.events)
    assert (got["state"], got["missing"], got["disagreements"]) == ("complete", [], [])
    assert (got["expected"], got["found"]) == (4, 4)
