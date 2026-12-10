"""Run observability (FR-D13): what a memo cost and how long it took, at run,
section and agent level.

Tokens were already recorded per section and per agent. What was missing was a
run-level total and any notion of TIME — so "which run was expensive" and "which
agent is slow" could not be answered from the product, only from log grepping.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from cam.services.orchestration.models import Run, SectionJob, _ms_between
from tests.test_orchestration import (  # noqa: F401
    RESOLVED_TEMPLATE, _create_run, wired)

T0 = datetime(2026, 8, 20, 9, 0, 0)


def _job(code, *, claimed=None, finished=None, ti=0, to=0, trace=None,
         status="complete", subject_id="", kind="initial"):
    job = SectionJob(section_code=code, name=code, order_no=1, status=status,
                     kind=kind, tokens_in=ti, tokens_out=to,
                     agent_trace=trace or [], subject_id=subject_id,
                     subject_name=subject_id, claimed_at=claimed, finished_at=finished)
    job.updated_at = finished or claimed or T0
    return job


def _run(**kw):
    run = Run(id="r1", case_id="c1", template_key="t", created_by="analyst1",
              status="complete", **kw)
    run.created_at = kw.pop("created_at", T0) if "created_at" in kw else T0
    return run


# ---- durations -----------------------------------------------------------

def test_a_section_that_never_ran_has_no_duration_rather_than_zero():
    """A skipped section did no work. Zero would read as instantaneous work and
    drag down any average taken over the run."""
    assert _job("s", status="skipped").duration_ms is None
    # and one still running has no duration yet either
    assert _job("s", claimed=T0, status="running").duration_ms is None


def test_a_section_duration_is_measured_from_claim_to_finish():
    job = _job("s", claimed=T0, finished=T0 + timedelta(seconds=4, milliseconds=500))
    assert job.duration_ms == 4500


def test_naive_and_aware_timestamps_do_not_break_the_arithmetic():
    """SQLite returns naive datetimes while utcnow() is tz-aware, so one side of
    a subtraction can be naive and the other aware. Both are UTC."""
    aware = T0.replace(tzinfo=timezone.utc) + timedelta(seconds=2)
    assert _ms_between(T0, aware) == 2000
    assert _ms_between(aware, T0 + timedelta(seconds=3)) == 1000
    assert _ms_between(None, aware) is None


def test_a_clock_that_goes_backwards_does_not_report_negative_time():
    assert _ms_between(T0 + timedelta(seconds=5), T0) == 0


# ---- run-level totals ----------------------------------------------------

def test_run_usage_sums_every_job_including_each_party_s_block():
    """A per-entity section did its work once per party (FR-D12), so the cost of
    the memo counts it once per party — even though the run view collapses those
    jobs into one row."""
    jobs = [
        _job("p2_financial_analysis", subject_id="b1", ti=1000, to=400,
             claimed=T0, finished=T0 + timedelta(seconds=3),
             trace=[{"agent": "extraction", "ms": 900}, {"agent": "summarisation", "ms": 2100}]),
        _job("p2_financial_analysis", subject_id="b2", ti=1100, to=380,
             claimed=T0, finished=T0 + timedelta(seconds=4),
             trace=[{"agent": "extraction", "ms": 800}, {"agent": "summarisation", "ms": 3200}]),
        _job("p2_credit_structure", ti=500, to=200,
             claimed=T0, finished=T0 + timedelta(seconds=2),
             trace=[{"agent": "summarisation", "ms": 1900}]),
    ]
    body = _run(started_at=T0, finished_at=T0 + timedelta(seconds=6)).to_dict(jobs)
    usage = body["usage"]
    assert usage["tokens_in"] == 2600 and usage["tokens_out"] == 980
    assert usage["agent_calls"] == 5
    assert usage["section_jobs"] == 3
    assert usage["section_ms"] == 3000 + 4000 + 2000
    # ...while the run view still shows ONE row for the per-entity section
    assert len(body["sections"]) == 2


def test_queue_wait_and_generation_time_are_reported_apart():
    """A queued run waits for a concurrency slot. Reporting one number would
    make a slow queue look like a slow model."""
    run = _run(started_at=T0 + timedelta(seconds=30),
               finished_at=T0 + timedelta(seconds=90))
    body = run.to_dict([_job("s", claimed=T0, finished=T0)])
    assert body["queued_ms"] == 30_000
    assert body["elapsed_ms"] == 60_000


def test_a_run_still_generating_reports_elapsed_so_far():
    run = _run(started_at=datetime.now(timezone.utc) - timedelta(seconds=5))
    body = run.to_dict([])
    assert body["finished_at"] is None
    assert body["elapsed_ms"] >= 4500


def test_a_run_that_never_started_has_no_elapsed():
    body = _run().to_dict([])
    assert body["queued_ms"] is None and body["elapsed_ms"] is None


# ---- the rate limiter's two planes ---------------------------------------

def test_the_service_plane_is_limited_separately_from_users():
    """The platform's own agents all share ONE service principal, so a single
    memo's generation is a burst on one bucket — a per-entity section fans out to
    one job per party and each makes five or six agent calls. Sizing that plane
    separately means raising it does not weaken the guard on the surface that
    faces people."""
    from cam.gateway import main as gw

    assert gw.SERVICE_RATE_LIMIT > gw.RATE_LIMIT
    # the per-minute window is enforced per key, against the limit it is given
    gw._hits.clear()
    for _ in range(gw.RATE_LIMIT):
        gw._throttle("user:alice", gw.RATE_LIMIT)
    try:
        gw._throttle("user:alice", gw.RATE_LIMIT)
        raise AssertionError("the user plane should have throttled")
    except Exception as exc:  # ApiError
        assert "too many requests" in str(exc)
    # a service principal on its own key is unaffected by the user's burst
    gw._throttle("service:orchestration", gw.SERVICE_RATE_LIMIT)


def test_a_finished_run_stops_counting(wired, analyst_headers):
    """A run whose finish is never persisted keeps reporting elapsed-so-far, so a
    completed memo appeared to take longer every time the page was refreshed. The
    success path settles through a re-read row, not the in-memory copy the audit
    payload is built from."""
    import time

    from fastapi.testclient import TestClient

    import cam.services.orchestration.main as orch

    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        orch_worker = __import__("cam.services.orchestration.worker",
                                 fromlist=["drain"])
        orch_worker.drain()
        body = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        assert body["status"] in ("complete", "partial")
        assert body["finished_at"] is not None, "a settled run must record its finish"
        first = body["elapsed_ms"]
        time.sleep(0.05)
        again = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        assert again["elapsed_ms"] == first
