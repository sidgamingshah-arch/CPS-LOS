"""A run cancelled after a retry is still held to its record (ADR-0045).

A run that handed off its memo with a section failed can be set running again
by the analyst's retry of that section, and then cancelled before the retried
job is claimed: the cancel skips the job. R2 read only complete and failed
jobs, and R3 held a cancelled run only to its `run.cancelled`, so the lost
failure, the lost retry, and the lost hand-off record of the memo that was
delivered each read complete.

A job is skipped only when the run is created, for a section whose document
the case does not have, or by the cancel, and the cancel skips only a queued
job. A failed job is queued again only by a retry, which names it. So a
skipped job that a failure or a retry names was skipped after its retry: no
settlement is its last word, and it is held to R2's counts of its failures
and retries. And a run gets a memo only from the hand-off, which writes its
own `run.completed` naming it, before a retry can set the run running and so
let it be cancelled: a cancelled run with a memo is held to that event too.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.services.orchestration import worker
from cam.services.orchestration.models import Run
from tests.test_job_lease_heartbeat import no_run_left_running  # noqa: F401
from tests.test_orchestration import _create_run, wired  # noqa: F401
from tests.test_run_audit_completeness import (Trail, _assess, _job, _run, ago,  # noqa: F401
                                               audit_service)
from tests.test_run_audit_completeness_review import (_events, _flaky, _jobs, _missing, _read,
                                                      _replay, _retry, _section)

FAILURES = ["run.section_failed", "run.blocked"]
RETRY = ["run.section_retried"]
END = ["run.completed"]


def _cancelled_after_a_retry(c, headers) -> dict:
    """The financial analysis fails and the memo is handed off partial; the
    analyst retries the section, which sets the run running, and cancels the
    run before the retried job is claimed."""
    run = _create_run(c, headers).json()
    worker.drain()
    c.post(f"/api/runs/{run['id']}/sections/financial_analysis/retry",
           headers=headers).raise_for_status()
    c.post(f"/api/runs/{run['id']}/cancel", headers=headers).raise_for_status()
    worker.drain()
    return run


@pytest.mark.parametrize("lost", [None, "run.section_failed", "run.section_retried", "hand-off"],
                         ids=["clean", "failure_lost", "retry_lost", "handoff_lost"])
def test_a_run_cancelled_after_a_retry_is_held_to_its_failure_retry_and_hand_off(
        lost, wired, analyst_headers, captured_audit, audit_service, monkeypatch):
    """The verifier's V3-3, inverted: each of its three drops reads incomplete,
    and the run with nothing lost reads complete."""
    _flaky(monkeypatch)
    with TestClient(orch.app) as c:
        run = _cancelled_after_a_retry(c, analyst_headers)
        (handoff,) = _events(captured_audit, run["id"], "run.completed")
        assert handoff["cam_id"] and not handoff["detail"].get("resettled")
        _replay(captured_audit, run["id"],
                drop=lambda e: e is handoff if lost == "hand-off" else e["action"] == lost)
        body = _read(c, run["id"])
    (fin,) = _jobs(run["id"], section_code="financial_analysis")
    with orch.SessionLocal() as db:
        cancelled = db.get(Run, run["id"])
        assert (cancelled.status, cancelled.cam_id) == ("cancelled", handoff["cam_id"])
    assert (fin.status, fin.attempts) == ("skipped", 1)
    if lost is None:
        # the run's start, the executive summary's settlement, the skipped
        # job's failure and its retry, the cancel, and the hand-off's own end
        assert (body["state"], body["expected"], body["found"]) == ("complete", 6, 6), body
        return
    assert body["state"] == "incomplete"
    assert _missing(body) == {"run.section_failed": [("R2", fin.id, FAILURES)],
                              "run.section_retried": [("R2", fin.id, RETRY)],
                              "hand-off": [("R3", None, END)]}[lost]


@pytest.mark.parametrize("in_flight", [False, True], ids=["while_queued", "job_in_flight"])
def test_a_run_cancelled_before_any_hand_off_expects_no_run_completed(
        in_flight, wired, analyst_headers, captured_audit, audit_service):
    """The harness's cancelled run, with one job in flight when the cancel
    lands, and a run cancelled before any job was claimed. A queued job is
    skipped by the cancel, beside the section skipped when the run was created.
    Nothing was handed off and nothing failed: the run expects its start, the
    settlement of a job in flight, and the cancel, and no end."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        job_id = worker._claim_next() if in_flight else None
        c.post(f"/api/runs/{run['id']}/cancel", headers=analyst_headers).raise_for_status()
        if job_id:
            with worker._lease_heartbeat(job_id):
                worker.process_job(job_id)
        assert _events(captured_audit, run["id"], "run.completed") == []
        _replay(captured_audit, run["id"])
        body = _read(c, run["id"])
    with orch.SessionLocal() as db:
        assert db.get(Run, run["id"]).cam_id is None
    jobs = {j.section_code: j for j in _jobs(run["id"])}
    assert jobs["project_review"].status == "skipped"   # its document is not on the case
    cancelled = [(j.status, j.skip_reason == "run cancelled") for code, j in jobs.items()
                 if code != "project_review"]
    assert sorted(cancelled) == ([("complete", False), ("skipped", True)] if in_flight
                                 else [("skipped", True), ("skipped", True)])
    expected = 3 if in_flight else 2
    assert (body["state"], body["expected"], body["found"]) == (
        "complete", expected, expected), body


def _skipped_after_a_retry(*, claims: bool = True, handoff: bool = True,
                           resettle: bool = False):
    """Rows and trail of a run handed off partial, then retried and cancelled
    before the retried job was claimed, beside a section skipped when the run
    was created. `claims` says whether its events record them, as every run
    written since they did does; `resettle` puts a re-settle naming the memo
    before the cancel, as a run retried, settled again and retried again has."""
    run = _run("cancelled", cam_id="cam-1")
    done = _job("exec_summary")
    fin = _job("financial_analysis", status="skipped")
    # the failure's moment and claim stay on the row: a retry clears neither
    fin.attempts, fin.finished_at = 1, ago(1900)
    never = _job("project_review", status="skipped")
    claimed = {"claims": 1} if claims else {}
    t = Trail()
    t.add("run.started", sections=["exec_summary", "financial_analysis", "project_review"],
          audit_contract=1)
    _section(t, "run.section_completed", done, **claimed)
    _section(t, "run.section_failed", fin, kind="initial", cause="exception",
             error_type="RuntimeError", **claimed)
    if handoff:
        t.add("run.completed", cam_id="cam-1", status="partial")
    _retry(t, fin, claims={fin.id: 1} if claims else None)
    if resettle:
        t.add("run.completed", cam_id="cam-1", status="partial", resettled=True)
    t.add("run.cancelled", sections_not_started=1)
    return run, [done, fin, never], t, fin


def test_a_skipped_job_is_held_to_its_failures_and_retries():
    """Its last word is no settlement: the cancel skipped it after the retry.
    So every failure naming it counts, and each needs a retry; and a retry
    needs a failure, as for any job. A section skipped when the run was created
    never ran, and expects nothing."""
    run, jobs, t, fin = _skipped_after_a_retry()
    got = _assess(run, jobs, t.events)
    # the start, the settlement, the skipped job's failure and its retry, the
    # cancel, and the hand-off's own end
    assert (got["state"], got["expected"], got["found"]) == ("complete", 6, 6), got

    def without(action):
        return _assess(run, jobs, [e for e in t.events if e["action"] != action])
    assert [(m["rule"], m["job_id"], m["expected_actions"])
            for m in without("run.section_failed")["missing"]] == [("R2", fin.id, FAILURES)]
    assert [(m["rule"], m["job_id"], m["expected_actions"])
            for m in without("run.section_retried")["missing"]] == [("R2", fin.id, RETRY)]


def test_a_skipped_job_whose_events_record_no_claims_is_not_judged_by_the_retry_count():
    """Count (c)'s rule is unchanged: held only where every failure and retry
    naming the job records its claims. Count (b) holds as it does for any job."""
    run, jobs, t, fin = _skipped_after_a_retry(claims=False)
    got = _assess(run, jobs, t.events)
    # the start, the settlement, the skipped job's count (b), the cancel and the end
    assert (got["state"], got["expected"], got["found"]) == ("complete", 5, 5), got
    lost = _assess(run, jobs, [e for e in t.events if e["action"] != "run.section_failed"])
    assert [(m["rule"], m["job_id"], m["expected_actions"]) for m in lost["missing"]] == [
        ("R2", fin.id, FAILURES)]


def test_a_cancelled_runs_hand_off_is_its_own_and_a_resettle_does_not_stand_in():
    """A cancelled run with a memo is held to the hand-off's own `run.completed`
    naming it, as every other run is: a re-settle names the memo too, and is
    not the hand-off's record."""
    for resettle in (False, True):
        run, jobs, t, _fin = _skipped_after_a_retry(handoff=False, resettle=resettle)
        got = _assess(run, jobs, t.events)
        assert got["state"] == "incomplete", resettle
        assert [(m["rule"], m["expected_actions"]) for m in got["missing"]] == [("R3", END)]
    run, jobs, t, _fin = _skipped_after_a_retry(resettle=True)
    assert _assess(run, jobs, t.events)["state"] == "complete"
    # a run cancelled with no memo is held to its cancel alone
    run, jobs, t, _fin = _skipped_after_a_retry(handoff=False)
    bare = _run("cancelled", cam_id=None)
    got = _assess(bare, jobs, t.events)
    assert (got["state"], got["expected"], got["found"]) == ("complete", 5, 5), got
