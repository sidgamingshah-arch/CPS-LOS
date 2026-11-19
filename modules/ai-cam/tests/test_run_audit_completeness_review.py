"""The run's audit check as the W2 review left it (ADR-0045).

Four kinds of loss read complete. The hand-off's own `run.completed`, which is
the run's whole record, could be lost once a re-settle named the memo. A
regeneration's request, the one event that says who asked, could be lost
outright. The history before a job's last settlement could be lost: the failure
a retry was of, the retry itself, or a requeue the job's own claims count
proves happened. And an event filed under no case, or another case, which a
reader of the case never sees, was found like any other. One clean run read the
other way: its settlement reached the audit service before its retry's event.

Each is now held to account: only the hand-off names the memo, a settled
regeneration expects its request (R10), a job's history is counted against its
claims and its retries, every event is held to the run's case, and a settlement
is placed after a retry by the claims both record. One loss still reads
complete, and is kept as a documented residual: a run end that a later one
masks.

Real runs go through TestClient(orch.app), their events are replayed into the
real audit service, and the check is read through its route, as the review's
probes did. The rules are also held on events made by hand.
"""
from __future__ import annotations

import contextlib
import copy
import logging
import types
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import String, create_engine, event, exc as sa_exc, select, text

import cam.services.audit.main as audit_main
import cam.services.orchestration.main as orch
from cam.common import audit as audit_client
from cam.common import db as common_db
from cam.common.db import iso, utcnow
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.models import SectionJob
from tests.conftest import make_service_headers
from tests.test_job_lease_heartbeat import no_run_left_running  # noqa: F401
from tests.test_orchestration import CASE, RESOLVED_TEMPLATE, _create_run, wired  # noqa: F401
from tests.test_run_audit_completeness import (AUDITOR, BLOCKED, Trail, _age, _assess, _job,
                                               _recorded, _run, audit_service)  # noqa: F401

# An exception's own words, which no event or log line may carry.
SECRET = "the endpoint said: never repeat this sentence"
TWO_OBLIGORS = {**CASE, "parties": [
    {"id": "b1", "name": "Acme Steel Ltd", "kind": "borrower"},
    {"id": "b2", "name": "Acme Steel Trading LLC", "kind": "borrower"}]}
REQUEST = ["run.regeneration_requested"]
REQUEUES = ["run.job_requeued", "run.section_retried"]


def _raise(*_args, **_kwargs):
    raise RuntimeError(SECRET)


def _jobs(run_id: str, **where) -> list[SectionJob]:
    with orch.SessionLocal() as db:
        q = select(SectionJob).where(SectionJob.run_id == run_id)
        for key, value in where.items():
            q = q.where(getattr(SectionJob, key) == value)
        return list(db.scalars(q.order_by(SectionJob.order_no)).all())


def _set(job_id: str, **values) -> None:
    with orch.SessionLocal() as db:
        job = db.get(SectionJob, job_id)
        for key, value in values.items():
            setattr(job, key, value)
        db.commit()


def _stale():
    return utcnow() - timedelta(seconds=worker.JOB_LEASE_SECONDS + 5)


def _events(captured: list[dict], run_id: str, action: str | None = None) -> list[dict]:
    return [e for e in captured
            if e["run_id"] == run_id and (action is None or e["action"] == action)]


def _replay(captured: list[dict], run_id: str, *, drop=lambda e: False, alter=None,
            order=None) -> None:
    """Write the run's events into the audit service as emit would. `drop(e)`
    leaves events out, `alter(body)` changes what is sent, and `order(events)`
    lands them in another order, as two emits can."""
    events = _events(captured, run_id)
    if order is not None:
        events = order(events)
    svc = make_service_headers("orchestration")
    with TestClient(audit_main.app) as c:
        for e in events:
            if drop(e):
                continue
            body = {k: copy.deepcopy(e[k]) for k in ("action", "entity_type", "entity_id",
                                                     "case_id", "run_id", "cam_id", "detail")}
            body["actor"] = "svc:orchestration" if e["actor"] == "svc" else e["actor"]
            if alter is not None:
                body = alter(body)
            r = c.post("/api/audit/events", headers=svc, json=body)
            assert r.status_code == 201, r.text


def _read(c, run_id: str) -> dict:
    """The check through its route, read once every grace has run out."""
    _age(run_id, 400)
    r = c.get(f"/api/runs/{run_id}/audit-completeness", headers=AUDITOR)
    assert r.status_code == 200, r.text
    return r.json()


def _missing(body: dict) -> list[tuple]:
    return [(m["rule"], m["job_id"], m["expected_actions"]) for m in body["missing"]]


def _flaky(monkeypatch) -> dict:
    """The financial analysis fails while `failing["on"]` is set."""
    failing = {"on": True}
    drafted = resolver.genai_generate

    def flaky(payload):
        # "in", not a prefix: a per-party block's prompt opens with its subject
        if failing["on"] and "Analyse" in payload["layers"]["section_prompt"]:
            raise RuntimeError(SECRET)
        return drafted(payload)

    monkeypatch.setattr(resolver, "genai_generate", flaky)
    monkeypatch.setattr(resolver, "create_cam_section",
                        lambda cam_id, payload: {"section_id": "new", "version_no": 1})
    return failing


def _retried(c, analyst_headers, failing, *, again: bool) -> dict:
    """The financial analysis fails, the memo is handed off partial, and the
    analyst retries the section: drafted this time, or failing again."""
    run = _create_run(c, analyst_headers).json()
    worker.drain()
    failing["on"] = again
    c.post(f"/api/runs/{run['id']}/sections/financial_analysis/retry",
           headers=analyst_headers).raise_for_status()
    worker.drain()
    return run


def _regenerate(c, run_id: str, section: str, headers) -> None:
    c.post(f"/api/runs/{run_id}/sections/{section}/regenerate",
           headers=headers).raise_for_status()
    worker.drain()


def _rehash(events: list[dict]) -> list[dict]:
    """Re-chain hand-made events after one was changed, as ingest would have
    hashed them, so the change is a fact of the trail and not a broken hash."""
    prev = ""
    for e in events:
        e["prev_hash"] = prev
        e["hash"] = prev = audit_client.event_hash(prev, {k: e[k]
                                                          for k in audit_client.CORE_FIELDS})
    return events


def _section(t: Trail, action: str, job: SectionJob, **detail) -> dict:
    return t.add(action, entity_type="run_section", entity_id=f"run-1:{job.section_code}",
                 section=job.section_code, job_id=job.id, **detail)


def _retry(t: Trail, *jobs: SectionJob, claims: dict | None = None) -> dict:
    extra = {} if claims is None else {"claims": claims}
    return t.add("run.section_retried", entity_type="run_section",
                 entity_id=f"run-1:{jobs[0].section_code}", section=jobs[0].section_code,
                 job_ids=[j.id for j in jobs], **extra)


# ================================================== M1: only the hand-off names the memo
@pytest.mark.parametrize("again", [False, True], ids=["drafted", "failed_again"])
def test_a_lost_handoff_record_is_missing_though_a_resettle_names_the_memo(
        again, wired, analyst_headers, captured_audit, audit_service, monkeypatch):
    """revw2 M1, inverted. The hand-off's `run.completed` is the run's own
    record: master versions, model, inputs and gaps. A re-settle names the memo
    too, with three keys, and used to stand in for it when it was lost."""
    failing = _flaky(monkeypatch)
    with TestClient(orch.app) as c:
        run = _retried(c, analyst_headers, failing, again=again)
        ends = _events(captured_audit, run["id"], "run.completed")
        assert [e["detail"].get("resettled") for e in ends] == [None, True]
        assert "master_versions" in ends[0]["detail"] and ends[0]["cam_id"] == ends[1]["cam_id"]
        _replay(captured_audit, run["id"], drop=lambda e: e is ends[0])
        body = _read(c, run["id"])
    assert body["state"] == "incomplete"
    assert _missing(body) == [("R3", None, ["run.completed"])]


@pytest.mark.parametrize("again", [False, True], ids=["drafted", "failed_again"])
def test_a_run_resettled_after_its_handoff_reads_complete(again, wired, analyst_headers,
                                                         captured_audit, audit_service,
                                                         monkeypatch):
    failing = _flaky(monkeypatch)
    with TestClient(orch.app) as c:
        run = _retried(c, analyst_headers, failing, again=again)
        _replay(captured_audit, run["id"])
        body = _read(c, run["id"])
    assert (body["state"], body["missing"], body["disagreements"]) == ("complete", [], [])
    assert body["expected"] == body["found"]


def test_a_resettle_neither_names_the_memo_nor_marks_when_it_was_delivered():
    """Two sections failed and were retried one at a time, each re-settling
    the run, and the hand-off's own end was lost. A section that drafts after
    a re-settle is not measured as joining a memo delivered at that re-settle:
    the memo was delivered at the hand-off, and only the hand-off says so."""
    run = _run()
    first, second = (_job("financial_analysis", finished=1200),
                     _job("project_review", finished=1100))
    jobs = [_job("exec_summary"), first, second]
    t = Trail()
    t.add("run.started", sections=["exec_summary", "financial_analysis", "project_review"],
          audit_contract=1)
    _section(t, "run.section_completed", jobs[0], claims=1)
    for job in (first, second):
        _section(t, "run.section_failed", job, claims=1)
    # the hand-off's run.completed {partial, cam-1} is what was lost here
    for job, status in ((first, "partial"), (second, "complete")):
        _retry(t, job, claims={job.id: 1})
        _section(t, "run.section_completed", job, claims=2)
        if job is first:
            _section(t, "run.section_regenerated", job, cam_id="cam-1", late_join=True)
        t.add("run.completed", cam_id="cam-1", status=status, resettled=True)
    for job in (first, second):
        job.attempts = 2
    got = _assess(run, jobs, t.events)
    assert got["state"] == "incomplete"
    assert [(m["rule"], m["expected_actions"]) for m in got["missing"]] == [
        ("R3", ["run.completed"])]


# ================================================== M3: a regeneration's request (R10)
def test_a_lost_regeneration_request_is_missing(wired, analyst_headers, captured_audit,
                                                audit_service):
    """revw2 M3, inverted. The regeneration's job row proves someone asked for
    it, and the request is the one event that says who: it is expected once the
    job has settled."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        _regenerate(c, run["id"], "financial_analysis", analyst_headers)
        _replay(captured_audit, run["id"],
                drop=lambda e: e["action"] == "run.regeneration_requested")
        body = _read(c, run["id"])
    (regen,) = _jobs(run["id"], kind="regeneration")
    assert body["state"] == "incomplete"
    assert body["missing"] == [{"rule": "R10", "job_id": regen.id,
                                "section": "financial_analysis", "kind": "regeneration",
                                "db_status": "complete", "expected_actions": REQUEST,
                                "since": iso(regen.finished_at)}]
    assert body["found"] == body["expected"] - 1


@pytest.mark.parametrize("lost", [None, 0, 1], ids=["none_lost", "parties_lost", "summary_lost"])
def test_each_regeneration_request_is_expected_for_every_job_it_made(
        lost, wired, analyst_headers, captured_audit, audit_service, monkeypatch):
    """The review's per-party run: one request re-queues both parties' blocks
    of the financial analysis, a second the summary. A lost request is missing
    once for each job it made, and a run that lost none reads complete."""
    template = copy.deepcopy(RESOLVED_TEMPLATE)
    next(s for s in template["sections"] if s["section_code"] == "financial_analysis").update(
        subject="repayment_source", commentary="per_entity")
    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_axes: template)
    monkeypatch.setattr(resolver, "fetch_case", lambda c: TWO_OBLIGORS)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        _regenerate(c, run["id"], "financial_analysis", analyst_headers)
        _regenerate(c, run["id"], "exec_summary", analyst_headers)
        requests = _events(captured_audit, run["id"], "run.regeneration_requested")
        assert [len(e["detail"]["job_ids"]) for e in requests] == [2, 1]
        _replay(captured_audit, run["id"],
                drop=lambda e: lost is not None and e is requests[lost])
        body = _read(c, run["id"])
    if lost is None:
        # the run's start, three blocks drafted, its end, and each of the
        # three regenerations settled, delivered and asked for
        assert (body["state"], body["expected"], body["found"]) == ("complete", 14, 14)
        return
    assert body["state"] == "incomplete"
    assert sorted((m["rule"], m["job_id"], m["expected_actions"]) for m in body["missing"]) == \
        sorted(("R10", job_id, REQUEST) for job_id in requests[lost]["detail"]["job_ids"])


def test_a_lost_request_for_a_regeneration_that_never_reached_the_memo_is_missing(
        wired, analyst_headers, captured_audit, audit_service, monkeypatch):
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        monkeypatch.setattr(resolver, "push_section_version", _raise)
        _regenerate(c, run["id"], "financial_analysis", analyst_headers)
        assert len(_events(captured_audit, run["id"], "run.delivery_failed")) == 1
        _replay(captured_audit, run["id"],
                drop=lambda e: e["action"] == "run.regeneration_requested")
        body = _read(c, run["id"])
    (regen,) = _jobs(run["id"], kind="regeneration")
    assert _missing(body) == [("R10", regen.id, REQUEST)]


def test_a_regeneration_expects_its_request_only_once_it_has_settled():
    """Queued or running, a regeneration has nothing to answer for yet; settled,
    complete or failed, it expects its request, awaited for as long as a
    settlement is."""
    run = _run()
    base = [_job("exec_summary"), _job("financial_analysis")]
    unasked = lambda e: e["action"] == "run.regeneration_requested"  # noqa: E731

    queued = _job("financial_analysis", kind="regeneration", status="queued")
    plain = _assess(run, base, _recorded(run, base).events)
    got = _assess(run, [*base, queued], _recorded(run, [*base, queued], drop=unasked).events)
    assert (got["state"], got["expected"], got["found"]) == ("complete", plain["expected"],
                                                             plain["found"])

    drafted = _job("financial_analysis", kind="regeneration", finished=1000)
    jobs = [*base, drafted]
    asked = _assess(run, jobs, _recorded(run, jobs).events)
    # its settlement, its delivery and its request
    assert (asked["state"], asked["expected"], asked["found"]) == (
        "complete", plain["expected"] + 3, plain["found"] + 3)
    item = {"rule": "R10", "job_id": drafted.id, "section": "financial_analysis",
            "kind": "regeneration", "db_status": "complete", "expected_actions": REQUEST,
            "since": iso(drafted.finished_at)}
    got = _assess(run, jobs, _recorded(run, jobs, drop=unasked).events)
    assert (got["state"], got["missing"], got["awaiting"]) == ("incomplete", [item], [])

    just = _job("financial_analysis", kind="regeneration", finished=10)
    jobs = [*base, just]
    got = _assess(run, jobs, _recorded(run, jobs, drop=unasked).events)
    assert (got["state"], [(a["rule"], a["job_id"]) for a in got["awaiting"]]) == (
        "in_progress", [("R10", just.id)])

    # failed, by the blocked-run sweep as much as by its own worker
    blocked = _job("financial_analysis", kind="regeneration", status="failed", error=BLOCKED)
    jobs = [*base, blocked]
    got = _assess(run, jobs, _recorded(run, jobs, drop=unasked).events)
    assert [(m["rule"], m["job_id"]) for m in got["missing"]] == [("R10", blocked.id)]


# ================================================== L2: a job's history, by counts
@pytest.mark.parametrize("lost, short", [
    ("run.section_failed", [["run.section_failed", "run.blocked"]]),
    # the claim the retry led to, and the failure it was of, each ask for it
    ("run.section_retried", [REQUEUES, ["run.section_retried"]])])
def test_a_lost_failure_before_a_retry_or_the_retry_itself_is_missing(
        lost, short, wired, analyst_headers, captured_audit, audit_service, monkeypatch):
    """revw2 L2, inverted. A retry is of a failure, a failure that is not the
    job's last word was retried, and a job claimed twice was re-queued once in
    between: each is a count the job's row and its other events can be held
    to, whatever order they reached the trail in."""
    failing = _flaky(monkeypatch)
    with TestClient(orch.app) as c:
        run = _retried(c, analyst_headers, failing, again=False)
        _replay(captured_audit, run["id"], drop=lambda e: e["action"] == lost)
        body = _read(c, run["id"])
    (fin,) = _jobs(run["id"], section_code="financial_analysis")
    assert (fin.status, fin.attempts) == ("complete", 2)
    assert body["state"] == "incomplete"
    assert _missing(body) == [("R2", fin.id, actions) for actions in short]


def test_a_lost_requeue_is_missing(wired, analyst_headers, captured_audit, audit_service):
    """The job's row says it was claimed twice; the only event that says why,
    the reaper's requeue, was lost."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        job_id = worker._claim_next()
        # its worker is lost: the reaper takes the job back at claim 1
        _set(job_id, claimed_at=_stale())
        assert worker.reap_stuck_jobs() == 1
        worker.drain()
        _replay(captured_audit, run["id"], drop=lambda e: e["action"] == "run.job_requeued")
        body = _read(c, run["id"])
    (job,) = _jobs(run["id"], id=job_id)
    assert (job.status, job.attempts) == ("complete", 2)
    assert _missing(body) == [("R2", job_id, REQUEUES)]


def test_a_job_requeued_twice_and_then_drafted_reads_complete(wired, analyst_headers,
                                                             captured_audit, audit_service):
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        job_id = worker._claim_next()
        for claim in (1, 2):
            if claim == 2:
                assert worker._claim_next() == job_id
            _set(job_id, claimed_at=_stale())
            assert worker.reap_stuck_jobs() == 1
        worker.drain()
        assert [e["detail"]["claims"] for e in _events(captured_audit, run["id"],
                                                        "run.job_requeued")] == [1, 2]
        _replay(captured_audit, run["id"])
        body = _read(c, run["id"])
    (job,) = _jobs(run["id"], id=job_id)
    assert (job.status, job.attempts) == ("complete", 3)
    # the run's start, two sections, its end, and the job's two requeues
    # counted against its three claims
    assert (body["state"], body["expected"], body["found"]) == ("complete", 5, 5)


def test_a_job_claimed_three_times_has_two_requeues_or_retries_naming_it():
    run = _run()
    job = _job("financial_analysis")
    job.attempts = 3
    jobs = [_job("exec_summary"), job]

    def trail(*claims_requeued: int) -> list[dict]:
        t = Trail()
        t.add("run.started", sections=["exec_summary", "financial_analysis"], audit_contract=1)
        _section(t, "run.section_completed", jobs[0], claims=1)
        for claims in claims_requeued:
            _section(t, "run.job_requeued", job, kind="initial", claims=claims,
                     lease_seconds=600)
        _section(t, "run.section_completed", job, claims=3)
        t.add("run.completed", cam_id="cam-1", status="complete")
        return t.events

    got = _assess(run, jobs, trail(1, 2))
    assert (got["state"], got["expected"], got["found"]) == ("complete", 5, 5)
    got = _assess(run, jobs, trail(2))
    assert got["missing"] == [{"rule": "R2", "job_id": job.id, "section": "financial_analysis",
                               "kind": "initial", "db_status": "complete",
                               "expected_actions": REQUEUES, "since": iso(job.finished_at)}]
    # a job claimed once has nothing to account for
    once = _job("financial_analysis")
    assert _assess(run, [jobs[0], once], _recorded(run, [jobs[0], once]).events)[
        "expected"] == 4


def test_a_job_blocked_after_a_retry_reads_complete():
    """The blocked-run sweep fails a job without claiming it, so a job blocked
    after its retry settles on the retry's own claims, later in the trail."""
    run = _run("partial")
    fin = _job("financial_analysis", status="failed", error=BLOCKED)
    jobs = [_job("exec_summary"), fin]
    t = Trail()
    t.add("run.started", sections=["exec_summary", "financial_analysis"], audit_contract=1)
    _section(t, "run.section_completed", jobs[0], claims=1)
    _section(t, "run.section_failed", fin, kind="initial", cause="exception", claims=1,
             error_type="RuntimeError")
    t.add("run.completed", cam_id="cam-1", status="partial")
    _retry(t, fin, claims={fin.id: 1})
    t.add("run.blocked", queued=["financial_analysis"], unmet=["exec_summary"],
          job_ids=[fin.id], claims={fin.id: 1})
    t.add("run.completed", cam_id="cam-1", status="partial", resettled=True)
    got = _assess(run, jobs, t.events)
    # the run's start, two settlements, its end, the retry's failure, and the
    # failure's retry: the block after it is the job's last word
    assert (got["state"], got["expected"], got["found"]) == ("complete", 6, 6)


def test_each_retry_is_of_a_failure_and_one_retried_twice_unclaimed_counts_once():
    """A blocked job retried twice without a claim between shows the same
    claims on both retries, so they count as one: the direction that reads
    complete. Retries written before they recorded claims count one each."""
    run = _run("partial")
    fin = _job("financial_analysis", status="failed", error=BLOCKED)
    fin.attempts = 0
    jobs = [_job("exec_summary"), fin]

    def trail(*, lost: tuple = (), claims: bool) -> list[dict]:
        """Blocked, retried, blocked again, retried, blocked: the sweep blocks
        it each time, unclaimed, and re-settles the run partial."""
        t = Trail()
        t.add("run.started", sections=["exec_summary", "financial_analysis"], audit_contract=1)
        _section(t, "run.section_completed", jobs[0], claims=1)
        for n in range(3):
            if n:
                _retry(t, fin, claims={fin.id: 0} if claims else None)
            if n not in lost:
                t.add("run.blocked", queued=["financial_analysis"], unmet=["exec_summary"],
                      job_ids=[fin.id], **({"claims": {fin.id: 0}} if claims else {}))
            t.add("run.completed", cam_id="cam-1", status="partial",
                  **({"resettled": True} if n else {}))
        return t.events

    short = [("R2", fin.id, ["run.section_failed", "run.blocked"])]
    assert _assess(run, jobs, trail(claims=True))["state"] == "complete"
    # the two retries are one: with the middle block lost, the first still
    # answers for it
    assert _assess(run, jobs, trail(lost=(1,), claims=True))["state"] == "complete"
    assert _missing(_assess(run, jobs, trail(lost=(0, 1), claims=True))) == short
    # without claims each retry counts, so each needs a failure of its own
    assert _assess(run, jobs, trail(claims=False))["state"] == "complete"
    assert _missing(_assess(run, jobs, trail(lost=(1,), claims=False))) == short


# ================================================== L3: the run's case
def test_an_event_recorded_under_no_case_disagrees(wired, analyst_headers, captured_audit,
                                                   audit_service, monkeypatch):
    """revw2 L3, inverted. A reviewer reads the trail as the events filed under
    a case, so an event filed under none, as `run.section_failed` was before
    ADR-0045, is on no case's record at all."""
    _flaky(monkeypatch)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        _replay(captured_audit, run["id"],
                alter=lambda b: {**b, "case_id": None}
                if b["action"] in ("run.section_failed", "run.completed") else b)
        body = _read(c, run["id"])
    (fin,) = _jobs(run["id"], section_code="financial_analysis")
    assert body["state"] == "incomplete"
    assert [(d["rule"], d["job_id"], d["trail_action"]) for d in body["disagreements"]] == [
        ("case_mismatch", fin.id, "run.section_failed"),
        ("case_mismatch", None, "run.completed")]
    assert body["missing"] == []


@pytest.mark.parametrize("case_id", ["case-OTHER", None], ids=["another_case", "no_case"])
def test_every_event_is_held_to_the_runs_case(case_id):
    run = _run()
    jobs = [_job("exec_summary"), _job("financial_analysis")]
    t = _recorded(run, jobs)
    moved = t.events[1]
    moved["case_id"] = case_id
    got = _assess(run, jobs, _rehash(t.events))
    assert got["state"] == "incomplete"
    assert got["disagreements"] == [{"rule": "case_mismatch", "job_id": jobs[0].id,
                                     "db_status": None, "trail_action": "run.section_completed",
                                     "seq": moved["seq"]}]
    # filed elsewhere, it is still the event it is: nothing is missing
    assert (got["missing"], got["found"]) == ([], got["expected"])


@pytest.mark.parametrize("case_id, unread, disagrees", [
    (None, True, False), (None, False, True), ("case-OTHER", True, True),
    ("case-1", False, False)])
def test_only_a_finalize_failure_that_could_not_read_its_case_may_carry_none(
        case_id, unread, disagrees):
    """Settling the run failed, and so may the read of the run's case that the
    event is filed under: the event then carries no case and says why
    (`case_unread`). That is the one event allowed no case, and only so marked."""
    run = _run("running", cam_id=None)
    jobs = [_job("exec_summary"), _job("financial_analysis")]
    t = _recorded(run, jobs)
    failed = t.add("run.finalize_failed", cause="exception", error_type="RuntimeError",
                   **({"case_unread": True} if unread else {}))
    failed["case_id"] = case_id
    got = _assess(run, jobs, _rehash(t.events))
    assert [(d["rule"], d["seq"]) for d in got["disagreements"]] == (
        [("case_mismatch", failed["seq"])] if disagrees else [])


# ================================================== L4: placed by claims
def test_a_settlement_that_reached_the_trail_before_its_retry_reads_complete(
        wired, analyst_headers, captured_audit, audit_service, monkeypatch):
    """revw2 L4, inverted. Nothing is lost: the worker's settlement reached the
    audit service before the retry route's own event, which is sent after the
    retry's commit. The claims both record place the settlement after it."""
    failing = _flaky(monkeypatch)

    def settled_first(events):
        events = list(events)
        r = next(i for i, e in enumerate(events) if e["action"] == "run.section_retried")
        done = next(i for i, e in enumerate(events)
                    if i > r and e["action"] == "run.section_completed")
        events[r], events[done] = events[done], events[r]
        return events

    with TestClient(orch.app) as c:
        run = _retried(c, analyst_headers, failing, again=False)
        _replay(captured_audit, run["id"], order=settled_first)
        body = _read(c, run["id"])
    assert (body["state"], body["missing"], body["disagreements"]) == ("complete", [], [])


def test_settlements_are_placed_after_a_retry_by_claims_and_otherwise_by_the_trail():
    run = _run()
    fin = _job("financial_analysis")
    fin.attempts = 2
    jobs = [_job("exec_summary"), fin]

    def trail(*, claims: bool, retry_last: bool) -> list[dict]:
        t = Trail()
        t.add("run.started", sections=["exec_summary", "financial_analysis"], audit_contract=1)
        _section(t, "run.section_completed", jobs[0], **({"claims": 1} if claims else {}))
        _section(t, "run.section_failed", fin, claims=1)
        t.add("run.completed", cam_id="cam-1", status="partial")
        if not retry_last:
            _retry(t, fin, claims={fin.id: 1} if claims else None)
        _section(t, "run.section_completed", fin, **({"claims": 2} if claims else {}))
        if retry_last:
            _retry(t, fin, claims={fin.id: 1} if claims else None)
        _section(t, "run.section_regenerated", fin, cam_id="cam-1", late_join=True)
        t.add("run.completed", cam_id="cam-1", status="complete", resettled=True)
        return t.events

    for retry_last in (False, True):
        assert _assess(run, jobs, trail(claims=True, retry_last=retry_last))[
            "state"] == "complete", retry_last
    # written before settlements recorded their claims: the trail's order is
    # all there is, and a settlement it puts before the retry is not after it
    assert _assess(run, jobs, trail(claims=False, retry_last=False))["state"] == "complete"
    got = _assess(run, jobs, trail(claims=False, retry_last=True))
    assert _missing(got) == [("R2", fin.id, ["run.section_completed"])]


def test_on_the_retrys_own_claim_only_a_later_settlement_is_after_it():
    """The failure a retry was of has the retry's own claims: it is history.
    Retried and lost, the job's next settlement is missing, and the failure
    does not stand in for it as a contradiction."""
    run = _run()
    fin = _job("financial_analysis")
    fin.attempts = 2
    jobs = [_job("exec_summary"), fin]
    t = Trail()
    t.add("run.started", sections=["exec_summary", "financial_analysis"], audit_contract=1)
    _section(t, "run.section_completed", jobs[0], claims=1)
    _section(t, "run.section_failed", fin, claims=1)
    t.add("run.completed", cam_id="cam-1", status="partial")
    _retry(t, fin, claims={fin.id: 1})
    t.add("run.completed", cam_id="cam-1", status="complete", resettled=True)
    got = _assess(run, jobs, t.events)
    assert (_missing(got), got["disagreements"]) == (
        [("R2", fin.id, ["run.section_completed"])], [])


# ================================================== L1: a residual, kept
def test_residual_a_lost_resettle_that_left_the_status_unchanged_reads_complete(
        wired, analyst_headers, captured_audit, audit_service, monkeypatch):
    """revw2 L1, a documented residual (ADR-0045): the check holds the run to
    its last recorded end, not to every re-settle before it. A retry that
    failed again re-settled the run as the partial it already was; with that
    re-settle lost, the run's rows cannot be told from a clean run's."""
    failing = _flaky(monkeypatch)
    with TestClient(orch.app) as c:
        run = _retried(c, analyst_headers, failing, again=True)
        ends = _events(captured_audit, run["id"], "run.completed")
        assert [(e["detail"]["status"], e["detail"].get("resettled")) for e in ends] == [
            ("partial", None), ("partial", True)]
        _replay(captured_audit, run["id"], drop=lambda e: e is ends[-1])
        body = _read(c, run["id"])
    assert body["state"] == "complete"


def test_residual_a_lost_failed_handoff_on_a_run_delivered_later_reads_complete(
        wired, analyst_headers, captured_audit, audit_service, monkeypatch):
    """The second case of the same residual: no row says the first hand-off
    failed once a later one, the sweep's, delivered the memo."""
    created = resolver.create_cam
    state = {"fail": True}

    def flaky_cam(payload):
        if state["fail"]:
            raise RuntimeError(SECRET)
        return created(payload)

    monkeypatch.setattr(resolver, "create_cam", flaky_cam)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        state["fail"] = False
        # what the hand-off sweep does for each stranded run
        worker._maybe_finalize(run["id"])
        failed, delivered = _events(captured_audit, run["id"], "run.completed")
        assert failed["detail"].get("handoff_failed") is True and delivered["cam_id"]
        _replay(captured_audit, run["id"], drop=lambda e: e is failed)
        body = _read(c, run["id"])
    assert body["state"] == "complete"


# ================================================== L6: the widen's lock wait
class _Postgres:
    """Just enough of a PostgreSQL engine to drive `widen_columns`: the columns
    its table reports, and the statements each transaction is sent."""

    def __init__(self, columns: dict, *, refuse: Exception | None = None) -> None:
        self.dialect = types.SimpleNamespace(name="postgresql")
        self.columns = columns
        self.refuse = refuse
        self.transactions: list[list[str]] = []

    def get_table_names(self) -> list[str]:
        return ["audit_events"]

    def get_columns(self, table: str) -> list[dict]:
        return [{"name": name, "type": kind} for name, kind in self.columns.items()]

    @contextlib.contextmanager
    def begin(self):
        self.transactions.append([])
        yield self

    def execute(self, statement) -> None:
        sql = str(statement)
        if self.refuse is not None and sql.startswith("ALTER"):
            raise self.refuse
        self.transactions[-1].append(sql)


def test_each_alter_waits_for_its_lock_no_longer_than_the_timeout(monkeypatch):
    """An ALTER queues behind every open reader of the table, and every new
    reader queues behind it, so a wait without limit stops the trail for as
    long as the slowest reader. Each widen is bounded in its own transaction."""
    monkeypatch.setattr(common_db, "inspect", lambda engine: engine)
    pg = _Postgres({"entity_id": String(64), "actor": String(64)})
    assert common_db.widen_columns(pg, "audit_events", {"entity_id": 128, "actor": 96}) == [
        "entity_id", "actor"]
    assert pg.transactions == [
        ["SET LOCAL lock_timeout = '10s'",
         "ALTER TABLE audit_events ALTER COLUMN entity_id TYPE VARCHAR(128)"],
        ["SET LOCAL lock_timeout = '10s'",
         "ALTER TABLE audit_events ALTER COLUMN actor TYPE VARCHAR(96)"]]


class _LockNotAvailable(Exception):
    """What psycopg raises when a lock wait runs past `lock_timeout`."""
    sqlstate = "55P03"


class _LockNotAvailable2(Exception):
    """The same, as psycopg2 reports it."""
    pgcode = "55P03"


@pytest.mark.parametrize("driver_error", [_LockNotAvailable, _LockNotAvailable2])
def test_a_widen_that_waited_out_its_lock_refuses_to_start_and_says_what_to_do(
        driver_error, monkeypatch, caplog):
    monkeypatch.setattr(common_db, "inspect", lambda engine: engine)
    caplog.set_level(logging.ERROR, logger="cam.db")
    timed_out = sa_exc.OperationalError("ALTER TABLE audit_events", {},
                                        driver_error(f"{SECRET}: lock timeout"))
    pg = _Postgres({"entity_id": String(64)}, refuse=timed_out)
    with pytest.raises(sa_exc.OperationalError):
        common_db.widen_columns(pg, "audit_events", {"entity_id": 128})
    (record,) = [r for r in caplog.records if r.name == "cam.db"]
    message = record.getMessage()
    for said in ("audit_events.entity_id", "10s lock timeout", "let that session finish",
                 "start the service again"):
        assert said in message, message
    assert SECRET not in message and record.exc_info is None


def test_any_other_widen_failure_is_not_put_down_to_the_lock(monkeypatch, caplog):
    monkeypatch.setattr(common_db, "inspect", lambda engine: engine)
    caplog.set_level(logging.ERROR, logger="cam.db")
    pg = _Postgres({"entity_id": String(64)},
                   refuse=RuntimeError("must be owner of table audit_events"))
    with pytest.raises(RuntimeError):
        common_db.widen_columns(pg, "audit_events", {"entity_id": 128})
    (record,) = [r for r in caplog.records if r.name == "cam.db"]
    assert "audit_events.entity_id" in record.getMessage()
    assert "lock timeout" not in record.getMessage()


def test_on_sqlite_no_lock_timeout_is_set(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'trail.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE audit_events (seq INTEGER PRIMARY KEY, "
                          "entity_id VARCHAR(64))"))
    sent: list[str] = []
    event.listen(engine, "before_cursor_execute",
                 lambda conn, cursor, statement, *_rest: sent.append(statement))
    assert common_db.widen_columns(engine, "audit_events", {"entity_id": 128}) == []
    assert [s for s in sent if "lock_timeout" in s or s.startswith("ALTER")] == []
