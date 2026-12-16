"""Every path a run can take leaves an event the trail can be checked against
(ADR-0045).

Four failure paths wrote nothing at all: the reaper, in both its outcomes, and the
policy, deviation and reconcile phases. Others wrote an event the people who
read a case could not see, because it carried no case, or wrote it before the
change it described was committed. A settlement named its section but not its
job, so a section drafted once per party, retried or regenerated could not be
told apart on the trail. These tests hold each path to one event, written after
its commit, naming the job, the case and the run, and carrying codes, never an
exception's own words (D-9).
"""
from __future__ import annotations

import contextlib
import copy
import json
import logging
import types
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import JSON, String, create_engine, inspect, select, text

import cam.services.audit.main as audit_main
import cam.services.orchestration.main as orch
from cam.common import audit as audit_client
from cam.common import db as common_db
# the real client, bound before the autouse fixture swaps in its fake
from cam.common.audit import emit as real_emit
from cam.common.config import get_settings
from cam.common.db import utcnow
from cam.services.audit.models import AuditEvent
from cam.services.orchestration import auditcheck, resolver, worker
from cam.services.orchestration.models import Notification, Run, SectionJob
from tests.conftest import make_service_headers, make_user_headers
from tests.test_deviation_agent import _with_policy
from tests.test_orchestration import CASE, RESOLVED_TEMPLATE, _create_run, wired  # noqa: F401
from tests.test_reconcile import _post_gen_template

# An exception's own words, which no event may carry.
SECRET = "the endpoint said: never repeat this sentence"

# The actions this work adds. None starts with `cam.` or `run.section`, because
# lineage lists every action that does as an edit of the memo.
NEW_ACTIONS = ("run.job_requeued", "run.policy_failed", "run.deviations_failed",
               "run.reconcile_failed", "run.delivery_failed", "run.regeneration_requested",
               "run.finalize_failed")


@pytest.fixture(autouse=True)
def no_run_left_running():
    """These tests stop runs part-way on purpose. The orchestration database is
    shared by the whole session and admission caps the runs one user has
    running, so a run left running here would starve a later test's run of its
    slot, and a job left queued would be drafted by a later test's drain."""
    orch.Base.metadata.create_all(orch.engine)
    with orch.SessionLocal() as db:
        before = set(db.scalars(select(Run.id)).all())
    yield
    with orch.SessionLocal() as db:
        for run in db.scalars(select(Run).where(Run.id.notin_(before))).all():
            if run.status in ("queued", "running"):
                run.status = "cancelled"
            for job in db.scalars(select(SectionJob).where(
                    SectionJob.run_id == run.id,
                    SectionJob.status.in_(("queued", "running")))).all():
                job.status = "skipped"
        db.commit()


def _events(captured: list[dict], run_id: str, action: str | None = None) -> list[dict]:
    return [e for e in captured
            if e["run_id"] == run_id and (action is None or e["action"] == action)]


def _jobs(run_id: str, **where) -> list[SectionJob]:
    with orch.SessionLocal() as db:
        q = select(SectionJob).where(SectionJob.run_id == run_id)
        for key, value in where.items():
            q = q.where(getattr(SectionJob, key) == value)
        return list(db.scalars(q.order_by(SectionJob.order_no)).all())


def _job(job_id: str) -> SectionJob:
    with orch.SessionLocal() as db:
        return db.get(SectionJob, job_id)


def _set(job_id: str, **values) -> None:
    with orch.SessionLocal() as db:
        job = db.get(SectionJob, job_id)
        for key, value in values.items():
            setattr(job, key, value)
        db.commit()


def _add_job(run_id: str, kind: str, code: str, order: int, **values) -> str:
    with orch.SessionLocal() as db:
        job = SectionJob(run_id=run_id, section_code=code, name=code, order_no=order,
                         kind=kind, **{"status": "queued", **values})
        db.add(job)
        db.commit()
        return job.id


def _set_run(run_id: str, **values) -> None:
    with orch.SessionLocal() as db:
        run = db.get(Run, run_id)
        for key, value in values.items():
            setattr(run, key, value)
        db.commit()


def _stale():
    return utcnow() - timedelta(seconds=worker.JOB_LEASE_SECONDS + 5)


def _raise(*_args, **_kwargs):
    raise RuntimeError(SECRET)


def _snapshot_a_cycle(run_id: str) -> None:
    """Every content job waits on every other: a graph that cannot progress,
    snapshotted onto the run past the template validator."""
    with orch.SessionLocal() as db:
        jobs = db.scalars(select(SectionJob).where(
            SectionJob.run_id == run_id, SectionJob.kind.in_(worker.CONTENT_KINDS))).all()
        codes = [j.section_code for j in jobs]
        for job in jobs:
            job.depends_on = [c for c in codes if c != job.section_code]
        db.get(Run, run_id).status = "running"
        db.commit()


# ------------------------------------------------- the phases that wrote nothing
def test_a_failing_policy_job_writes_run_policy_failed(wired, analyst_headers,
                                                       captured_audit, monkeypatch):
    """Item 1. The job failed, the run went partial, and the trail said neither."""
    monkeypatch.setattr(worker, "_assess_policy", _raise)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        policy_id = _add_job(run["id"], "policy", worker.POLICY_SECTION_CODE, 50)
        worker.drain()
    assert _job(policy_id).status == "failed"
    events = _events(captured_audit, run["id"], "run.policy_failed")
    assert len(events) == 1
    event = events[0]
    assert (event["entity_type"], event["entity_id"]) == ("run", run["id"])
    assert event["case_id"] == CASE["id"]
    assert event["detail"] == {"section": worker.POLICY_SECTION_CODE, "job_id": policy_id,
                               "kind": "policy", "cause": "exception", "claims": 1,
                               "error_type": "RuntimeError"}
    assert SECRET not in json.dumps(captured_audit)


def test_a_failing_deviation_job_writes_run_deviations_failed(wired, analyst_headers,
                                                              captured_audit, monkeypatch):
    """Item 2. And the memo still says the check did not complete: the event
    records the failure, it does not replace the disclosure."""
    _with_policy(monkeypatch)
    monkeypatch.setattr(resolver, "genai_deviations", _raise)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    (job,) = _jobs(run["id"], kind="deviation")
    assert job.status == "failed"
    events = _events(captured_audit, run["id"], "run.deviations_failed")
    assert len(events) == 1
    assert (events[0]["entity_type"], events[0]["case_id"]) == ("run", CASE["id"])
    assert events[0]["detail"] == {"section": worker.DEVIATION_SECTION_CODE, "job_id": job.id,
                                   "kind": "deviation", "cause": "exception", "claims": 1,
                                   "error_type": "RuntimeError"}
    section = next(s for s in wired["cams"][-1]["sections"]
                   if s["section_code"] == worker.DEVIATION_SECTION_CODE)
    assert "did not complete" in section["content"]
    assert SECRET not in json.dumps(captured_audit)


def test_a_failing_reconcile_writes_run_reconcile_failed_before_the_run_ends(
        wired, analyst_headers, captured_audit, monkeypatch):
    """Item 3. Reconcile is fail-open: the memo is still delivered. What changes
    is that its failure is on the trail, before the run's end."""
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_axes: _post_gen_template())
    monkeypatch.setattr(resolver, "genai_reconcile", _raise)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    (job,) = _jobs(run["id"], kind="reconcile")
    assert job.status == "failed"
    actions = [e["action"] for e in _events(captured_audit, run["id"])]
    assert actions.count("run.reconcile_failed") == 1
    assert actions.index("run.reconcile_failed") < actions.index("run.completed")
    (event,) = _events(captured_audit, run["id"], "run.reconcile_failed")
    # it failed before it re-drafted anything, and says so
    assert event["detail"] == {"section": "_reconcile", "job_id": job.id, "kind": "reconcile",
                               "cause": "exception", "claims": 1, "error_type": "RuntimeError",
                               "revised_job_ids": []}
    assert event["case_id"] == CASE["id"]
    assert wired["cams"], "the memo is still delivered when reconcile fails"
    assert SECRET not in json.dumps(captured_audit)


# ------------------------------------------------------------------ the reaper
def test_a_reaper_requeue_writes_run_job_requeued(wired, analyst_headers, captured_audit):
    """Item 4. A job taken back from a worker that died was invisible: the trail
    showed it drafted once, by whichever claim finished it."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
    job = _jobs(run["id"], status="queued")[0]
    _set(job.id, status="running", attempts=1, claimed_at=_stale())
    worker.reap_stuck_jobs()
    events = _events(captured_audit, run["id"])
    assert [e["action"] for e in events if e["action"] != "run.started"] == ["run.job_requeued"]
    event = events[-1]
    assert (event["entity_type"], event["entity_id"]) == ("run_section",
                                                          f"{run['id']}:{job.section_code}")
    assert event["case_id"] == CASE["id"]
    assert event["detail"] == {"section": job.section_code, "job_id": job.id, "kind": "initial",
                               "claims": 1, "lease_seconds": worker.JOB_LEASE_SECONDS}
    assert _job(job.id).status == "queued"


def test_a_reaper_failure_writes_run_section_failed_with_lease_expired(
        wired, analyst_headers, captured_audit):
    """Item 5. At the attempt cap the job is failed; the event says why, how many
    claims it had, and which case it belongs to."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
    job = _jobs(run["id"], status="queued")[0]
    _set(job.id, status="running", attempts=worker.MAX_SECTION_ATTEMPTS, claimed_at=_stale())
    worker.reap_stuck_jobs()
    events = _events(captured_audit, run["id"], "run.section_failed")
    assert len(events) == 1
    event = events[0]
    assert event["case_id"] == CASE["id"]
    assert (event["entity_type"], event["entity_id"]) == ("run_section",
                                                          f"{run['id']}:{job.section_code}")
    detail = event["detail"]
    assert {k: detail[k] for k in ("section", "job_id", "kind", "cause", "claims")} == {
        "section": job.section_code, "job_id": job.id, "kind": "initial",
        "cause": "lease_expired", "claims": worker.MAX_SECTION_ATTEMPTS}
    # the reaper's own words about its own decision, as the job row has them
    assert detail["error"] == _job(job.id).error[:300] and "worker lost" in detail["error"]
    # no exception was raised, so there is no exception type and no model call
    assert "error_type" not in detail and "upstream" not in detail


@pytest.mark.parametrize("kind, code, action", [
    ("policy", worker.POLICY_SECTION_CODE, "run.policy_failed"),
    ("deviation", worker.DEVIATION_SECTION_CODE, "run.deviations_failed"),
    ("reconcile", "_reconcile", "run.reconcile_failed"),
])
def test_the_reaper_fails_each_phase_with_that_phases_own_action(
        kind, code, action, wired, analyst_headers, captured_audit):
    """Item 6. A phase that loses its worker fails the way it would have failed
    on its own, so a reader looking for policy failures finds this one too."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
    job_id = _add_job(run["id"], kind, code, 9000, status="running",
                      attempts=worker.MAX_SECTION_ATTEMPTS, claimed_at=_stale())
    worker.reap_stuck_jobs()
    events = _events(captured_audit, run["id"], action)
    assert len(events) == 1
    assert (events[0]["entity_type"], events[0]["entity_id"]) == ("run", run["id"])
    assert events[0]["case_id"] == CASE["id"]
    assert events[0]["detail"] == {"section": code, "job_id": job_id, "kind": kind,
                                   "cause": "lease_expired",
                                   "claims": worker.MAX_SECTION_ATTEMPTS}
    assert not _events(captured_audit, run["id"], "run.section_failed")


def test_no_reaper_or_blocked_run_event_is_sent_under_the_claim_lock(
        wired, analyst_headers, monkeypatch):
    """Item 7. An emit is a network call with a ten-second timeout. Made under the
    claim lock, an audit service that is slow to answer stops every worker in
    the process from claiming anything."""
    held: list[tuple[str, bool]] = []

    def spying_emit(settings, *, action, **_kwargs):
        held.append((action, worker._claim_lock.locked()))

    monkeypatch.setattr(audit_client, "emit", spying_emit)
    with TestClient(orch.app) as c:
        lost = _create_run(c, analyst_headers).json()
        stuck = _create_run(c, analyst_headers).json()
    requeued, failed = _jobs(lost["id"], status="queued")[:2]
    _set(requeued.id, status="running", attempts=1, claimed_at=_stale())
    _set(failed.id, status="running", attempts=worker.MAX_SECTION_ATTEMPTS, claimed_at=_stale())
    worker.reap_stuck_jobs()
    _snapshot_a_cycle(stuck["id"])
    worker.fail_blocked_runs(0)
    actions = {a for a, _locked in held}
    assert {"run.job_requeued", "run.section_failed", "run.blocked"} <= actions
    assert [a for a, locked in held if locked] == []


def test_run_blocked_names_the_failed_jobs_once_they_are_committed(
        wired, analyst_headers, captured_audit, monkeypatch):
    """Item 8. `run.blocked` was sent before its own commit: a reader acting on it
    found the jobs still queued, and a failed commit left an event describing
    a change that never happened."""
    seen: dict = {}

    def reading_emit(settings, *, action, detail=None, **_kwargs):
        if action == "run.blocked":
            seen["detail"] = detail
            with orch.SessionLocal() as db:
                seen["statuses"] = {j.id: j.status for j in db.scalars(select(SectionJob).where(
                    SectionJob.id.in_(detail["job_ids"])))}

    monkeypatch.setattr(audit_client, "emit", reading_emit)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
    _snapshot_a_cycle(run["id"])
    worker.fail_blocked_runs(0)
    blocked = [j for j in _jobs(run["id"]) if (j.error or "").startswith("blocked:")]
    assert blocked
    assert sorted(seen["detail"]["job_ids"]) == sorted(j.id for j in blocked)
    assert seen["statuses"] == {j.id: "failed" for j in blocked}
    # the existing keys are untouched
    assert sorted(seen["detail"]["queued"]) == sorted(j.section_code for j in blocked)
    assert "unmet" in seen["detail"]


# ------------------------------------------------- which job each event is about
def test_every_settlement_event_names_its_own_job(wired, analyst_headers, captured_audit,
                                                  monkeypatch):
    """Item 9. A section drafted once per party settles once per party, under one
    section code and one entity id: only the job id tells the events apart."""
    template = copy.deepcopy(RESOLVED_TEMPLATE)
    next(s for s in template["sections"] if s["section_code"] == "financial_analysis").update(
        subject="repayment_source", commentary="per_entity")
    two_obligors = {**CASE, "parties": [
        {"id": "b1", "name": "Acme Steel Ltd", "kind": "borrower"},
        {"id": "b2", "name": "Acme Steel Trading LLC", "kind": "borrower"}]}
    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_axes: template)
    monkeypatch.setattr(resolver, "fetch_case", lambda c: two_obligors)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    drafted = [j for j in _jobs(run["id"], status="complete") if j.kind == "initial"]
    assert len([j for j in drafted if j.section_code == "financial_analysis"]) == 2
    settled = _events(captured_audit, run["id"], "run.section_completed")
    assert sorted(e["detail"]["job_id"] for e in settled) == sorted(j.id for j in drafted)
    started = _events(captured_audit, run["id"], "run.started")[0]
    assert started["detail"]["audit_contract"] == auditcheck.AUDIT_CONTRACT == 2
    # one code per memo section, skipped ones included, exactly as before
    assert started["detail"]["sections"] == ["exec_summary", "financial_analysis",
                                             "project_review"]
    with orch.SessionLocal() as db:
        assert db.get(Run, run["id"]).audit_contract == auditcheck.AUDIT_CONTRACT
    # recorded for the check, not shown on the run view
    assert "audit_contract" not in run


@pytest.mark.parametrize("action", ["run.section_completed", "run.policy_assessed",
                                    "run.deviations_checked", "run.reconciled"])
def test_each_phase_settlement_names_its_job(action, wired, analyst_headers, captured_audit,
                                             monkeypatch):
    _with_policy(monkeypatch)
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_axes: _post_gen_template())
    monkeypatch.setattr(resolver, "genai_deviations", lambda payload: {
        "findings": [{"ref": "policy:generic:kyc", "status": "compliant", "observed": "",
                      "rationale": "pack on file"}],
        "notes": "1 assessed", "model": "mock", "usage": {}})
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        if action == "run.policy_assessed":
            _add_job(run["id"], "policy", worker.POLICY_SECTION_CODE, 50)
        worker.drain()
    events = _events(captured_audit, run["id"], action)
    assert events
    kind = {"run.section_completed": "initial", "run.policy_assessed": "policy",
            "run.deviations_checked": "deviation", "run.reconciled": "reconcile"}[action]
    ids = sorted(j.id for j in _jobs(run["id"], kind=kind, status="complete"))
    assert sorted(e["detail"].get("job_id") or "" for e in events) == ids


def test_section_failed_and_section_retried_carry_the_case(wired, analyst_headers,
                                                           captured_audit, monkeypatch):
    """Item 10. Both carried no case, so neither reached Case activity or a
    reviewer, whose view of the trail is the events on a case."""
    failing = {"on": True}
    drafted = resolver.genai_generate

    def flaky(payload):
        if failing["on"] and payload["layers"]["section_prompt"].startswith("Analyse"):
            raise RuntimeError("model endpoint returned 529 after 4 attempts")
        return drafted(payload)

    monkeypatch.setattr(resolver, "genai_generate", flaky)
    monkeypatch.setattr(resolver, "create_cam_section",
                        lambda cam_id, payload: {"section_id": "new", "version_no": 1})
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        failed = _jobs(run["id"], status="failed")
        assert [j.section_code for j in failed] == ["financial_analysis"]
        failing["on"] = False
        r = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/retry",
                   headers=analyst_headers)
        assert r.status_code == 202, r.text
        worker.drain()
    (failure,) = _events(captured_audit, run["id"], "run.section_failed")
    assert failure["case_id"] == CASE["id"]
    assert {k: failure["detail"][k] for k in ("section", "job_id", "kind", "cause", "claims",
                                              "error_type")} == {
        "section": "financial_analysis", "job_id": failed[0].id, "kind": "initial",
        "cause": "exception", "claims": 1, "error_type": "RuntimeError"}
    # the error it always carried is kept as it was
    assert failure["detail"]["error"] == "model endpoint returned 529 after 4 attempts"
    (retried,) = _events(captured_audit, run["id"], "run.section_retried")
    assert retried["case_id"] == CASE["id"] and retried["actor"] == "analyst1"
    # with the claims each job had when it was re-queued, so the job's next
    # settlement is placed after the retry by claims, not by arrival
    assert retried["detail"] == {"section": "financial_analysis", "job_ids": [failed[0].id],
                                 "claims": {failed[0].id: 1}}


def test_a_retry_that_resettles_a_delivered_run_writes_run_completed_again(
        wired, analyst_headers, captured_audit, monkeypatch):
    """Item 11. The run went from partial to complete with nothing on the trail
    saying so, so the trail's last word on the run was still "partial"."""
    failing = {"on": True}
    drafted = resolver.genai_generate

    def flaky(payload):
        if failing["on"] and payload["layers"]["section_prompt"].startswith("Analyse"):
            raise RuntimeError("model endpoint unreachable after 4 attempts")
        return drafted(payload)

    monkeypatch.setattr(resolver, "genai_generate", flaky)
    monkeypatch.setattr(resolver, "create_cam_section",
                        lambda cam_id, payload: {"section_id": "new", "version_no": 1})
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        first = copy.deepcopy(_events(captured_audit, run["id"], "run.completed"))
        assert [e["detail"]["status"] for e in first] == ["partial"]
        with orch.SessionLocal() as db:
            notified = len(db.scalars(select(Notification).where(
                Notification.run_id == run["id"])).all())
        failing["on"] = False
        c.post(f"/api/runs/{run['id']}/sections/financial_analysis/retry",
               headers=analyst_headers).raise_for_status()
        worker.drain()
    completed = _events(captured_audit, run["id"], "run.completed")
    assert len(completed) == 2
    assert completed[0] == first[0], "the first run end is not touched"
    last = completed[1]
    assert last["detail"] == {"status": "complete", "resettled": True, "cam_id": "cam-1"}
    assert (last["entity_type"], last["entity_id"]) == ("run", run["id"])
    assert (last["case_id"], last["cam_id"]) == (CASE["id"], "cam-1")
    with orch.SessionLocal() as db:
        assert db.get(Run, run["id"]).status == "complete"
        # the creator was told when the memo was delivered; a re-settle is not news
        assert len(db.scalars(select(Notification).where(
            Notification.run_id == run["id"])).all()) == notified


def test_a_regenerated_section_that_cannot_reach_the_memo_writes_run_delivery_failed(
        wired, analyst_headers, captured_audit, monkeypatch):
    """Item 12. The job completed, the memo never got the draft, and only a log
    line said so."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        monkeypatch.setattr(resolver, "push_section_version", _raise)
        r = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/regenerate",
                   headers=analyst_headers)
        assert r.status_code == 202, r.text
        worker.drain()
    (regen,) = _jobs(run["id"], kind="regeneration")
    assert regen.status == "complete"
    events = _events(captured_audit, run["id"], "run.delivery_failed")
    assert len(events) == 1
    event = events[0]
    assert (event["entity_type"], event["entity_id"]) == ("run_section",
                                                          f"{run['id']}:financial_analysis")
    assert (event["case_id"], event["cam_id"]) == (CASE["id"], "cam-1")
    assert event["detail"] == {"section": "financial_analysis", "job_id": regen.id,
                               "kind": "regeneration", "cause": "exception", "claims": 1,
                               "error_type": "RuntimeError", "late_join": False}
    assert not _events(captured_audit, run["id"], "run.section_regenerated")
    assert SECRET not in json.dumps(captured_audit)


def test_a_delivered_regeneration_names_its_job(wired, analyst_headers, captured_audit):
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        c.post(f"/api/runs/{run['id']}/sections/financial_analysis/regenerate",
               headers=analyst_headers).raise_for_status()
        worker.drain()
    (regen,) = _jobs(run["id"], kind="regeneration")
    (event,) = _events(captured_audit, run["id"], "run.section_regenerated")
    assert event["detail"] == {"section": "financial_analysis", "late_join": False,
                               "job_id": regen.id}


def test_the_entity_id_column_holds_every_section_entity():
    """Item 13. A section's events are recorded under `run_id:section_code`: 36
    characters, a colon, and a code of up to 80. The column held 64, so on
    PostgreSQL every event for `p1_security_collateral_summary`, a section the
    shipped template always drafts, was refused at ingest and lost."""
    width = AuditEvent.__table__.c.entity_id.type.length
    assert width >= 36 + 1 + SectionJob.__table__.c.section_code.type.length


# ---------------------------------------------------------- the further paths
def test_finalize_failure_is_recorded_and_reraised(wired, analyst_headers, captured_audit,
                                                   monkeypatch):
    """An exception while settling the run left it running with every job
    finished, no end event, and nothing on the trail. It is recorded and
    raised exactly as before: nothing else about the failure changes."""
    monkeypatch.setattr(worker, "build_gap_trailer", _raise)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        with pytest.raises(RuntimeError, match="never repeat"):
            worker.drain()
    events = _events(captured_audit, run["id"], "run.finalize_failed")
    assert len(events) == 1
    event = events[0]
    assert (event["entity_type"], event["entity_id"]) == ("run", run["id"])
    assert event["case_id"] == CASE["id"]
    assert event["detail"] == {"cause": "exception", "error_type": "RuntimeError"}
    assert SECRET not in json.dumps(captured_audit)
    with orch.SessionLocal() as db:
        assert db.get(Run, run["id"]).status == "running"
    assert not _events(captured_audit, run["id"], "run.completed")


def test_regeneration_request_names_who_asked(wired, analyst_headers, captured_audit):
    """A regenerated section's events are written by the worker, under the
    service's name. The person who asked for it was on no event at all."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        before = len(captured_audit)
        r = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/regenerate",
                   headers=analyst_headers)
        assert r.status_code == 202, r.text
        asked = captured_audit[before:]
        regen = _jobs(run["id"], kind="regeneration")
        worker.drain()
    assert [e["action"] for e in asked] == ["run.regeneration_requested"]
    event = asked[0]
    assert event["actor"] == "analyst1"
    assert (event["entity_type"], event["entity_id"]) == ("run_section",
                                                          f"{run['id']}:financial_analysis")
    assert (event["case_id"], event["run_id"], event["cam_id"]) == (CASE["id"], run["id"],
                                                                    "cam-1")
    assert event["detail"] == {"section": "financial_analysis",
                               "job_ids": [j.id for j in regen]}


def test_reaper_events_follow_the_rows_it_changed(wired, analyst_headers, captured_audit,
                                                  monkeypatch):
    """The reaper's updates are conditional (ADR-0044): one can match nothing,
    because a heartbeat landed after the reaper read the row. An event for that
    job would record a requeue, or a failure, that never happened."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
    beating, lost = _jobs(run["id"], status="queued")[:2]
    _set(beating.id, status="running", attempts=1, claimed_at=_stale())
    _set(lost.id, status="running", attempts=1, claimed_at=_stale())
    capped = _add_job(run["id"], "initial", "extra_section", 5, status="running",
                      attempts=worker.MAX_SECTION_ATTEMPTS, claimed_at=_stale())
    read = worker._expired_claims

    def beats_land_late(db, cutoff):
        rows = read(db, cutoff)
        # these two workers' heartbeats commit after the reaper read their rows
        assert worker._beat(beating.id, 1)
        assert worker._beat(capped, worker.MAX_SECTION_ATTEMPTS)
        return rows

    monkeypatch.setattr(worker, "_expired_claims", beats_land_late)
    before = len(captured_audit)
    changed = worker.reap_stuck_jobs()
    reaper = [e for e in captured_audit[before:]
              if e["action"] == "run.job_requeued"
              or e["detail"].get("cause") == "lease_expired"]
    assert changed == len(reaper)
    mine = [e for e in reaper if e["run_id"] == run["id"]]
    assert [(e["action"], e["detail"]["job_id"]) for e in mine] == [("run.job_requeued", lost.id)]
    assert _job(beating.id).status == "running"
    assert _job(capped).status == "running" and _job(capped).error is None


def test_the_new_actions_are_not_listed_as_memo_edits():
    """Lineage lists every `cam.*` and `run.section*` event as an edit of the memo.
    A requeue or a delivery failure is not an edit, so no new action is named
    into that list, and lineage still shows them among the memo's events."""
    assert [a for a in NEW_ACTIONS if a.startswith(("cam.", "run.section"))] == []
    svc = make_service_headers("orchestration")
    with TestClient(audit_main.app) as c:
        for action in (*NEW_ACTIONS, "run.section_regenerated"):
            r = c.post("/api/audit/events", headers=svc, json={
                "action": action, "entity_type": "run", "entity_id": "run-edits",
                "case_id": "case-edits", "run_id": "run-edits", "cam_id": "cam-edits",
                "detail": {}})
            assert r.status_code == 201, r.text
        lineage = c.get("/api/audit/lineage/cam/cam-edits",
                        headers=make_user_headers("auditor1", ["auditor"])).json()
    assert {e["action"] for e in lineage["edits"]} == {"run.section_regenerated"}
    assert set(NEW_ACTIONS) <= {e["action"] for e in lineage["events"]}


# ------------------------------------------------------------- the audit client
@pytest.mark.parametrize("transport", ["refused", "unreachable"])
def test_a_lost_event_can_be_matched_to_its_log_line(transport, monkeypatch, caplog):
    """Emission is fail-open and has no outbox, so a lost event leaves only a log
    line. The line now names the run, the case and the memo, so an item the
    check reports missing can be found in the logs, and it names them by id
    only: the event's detail is not logged."""
    def handler(request):
        if transport == "unreachable":
            raise httpx.ConnectError("connection refused")
        return httpx.Response(503, json={"error": {"code": "unavailable"}})

    monkeypatch.setattr(audit_client, "gateway_client", lambda settings, timeout=120.0:
                        httpx.Client(transport=httpx.MockTransport(handler),
                                     base_url="http://gateway.invalid"))
    caplog.set_level(logging.WARNING, logger="cam.audit")
    real_emit(get_settings("orchestration"), action="run.section_failed",
              entity_type="run_section", entity_id="run-9:p2_financial_analysis",
              case_id="case-9", run_id="run-9", cam_id="cam-9", detail={"error": SECRET})
    (record,) = [r for r in caplog.records if r.name == "cam.audit"]
    message = record.getMessage()
    for value in ("run.section_failed", "run-9:p2_financial_analysis", "run=run-9",
                  "case=case-9", "cam=cam-9"):
        assert value in message, message
    assert SECRET not in message


# ------------------------------------------------------------- the wider column
def test_the_audit_service_widens_entity_id_at_startup(monkeypatch):
    calls = []
    monkeypatch.setattr(audit_main, "widen_columns",
                        lambda engine, table, columns: calls.append((table, columns)) or [])
    audit_main.startup()
    assert calls == [("audit_events", {"entity_id": 128})]


def test_the_audit_service_refuses_to_start_when_the_widen_fails(monkeypatch):
    """Unlike adding a nullable column, this one is not optional: a trail that
    starts with the narrow column loses every long section's events in silence,
    so a widen that fails stops the service instead."""
    def refused(engine, table, columns):
        raise RuntimeError("permission denied for table audit_events")

    monkeypatch.setattr(audit_main, "widen_columns", refused)
    with pytest.raises(RuntimeError, match="permission denied"):
        audit_main.startup()


class _Postgres:
    """Just enough of a PostgreSQL engine, and of its inspector, to drive
    `widen_columns` down the branch only PostgreSQL takes: the columns the
    table reports, and the statements it is sent."""

    def __init__(self, columns: dict | None, *, refuse: bool = False) -> None:
        self.dialect = types.SimpleNamespace(name="postgresql")
        self.columns = columns
        self.refuse = refuse
        self.sent: list[str] = []

    def get_table_names(self) -> list[str]:
        return [] if self.columns is None else ["audit_events"]

    def get_columns(self, table: str) -> list[dict]:
        return [{"name": name, "type": kind} for name, kind in self.columns.items()]

    @contextlib.contextmanager
    def begin(self):
        yield self

    def execute(self, statement) -> None:
        if self.refuse:
            raise RuntimeError("must be owner of table audit_events")
        self.sent.append(str(statement))


def test_widening_alters_only_a_postgresql_column_narrower_than_asked(monkeypatch):
    monkeypatch.setattr(common_db, "inspect", lambda engine: engine)
    pg = _Postgres({"entity_id": String(64), "action": String(64), "detail": JSON()})
    widened = common_db.widen_columns(pg, "audit_events", {
        "entity_id": 128, "action": 64, "detail": 128, "not_there": 128})
    assert widened == ["entity_id"]
    # the ALTER waits for the table's lock no longer than its timeout
    assert pg.sent == ["SET LOCAL lock_timeout = '10s'",
                       "ALTER TABLE audit_events ALTER COLUMN entity_id TYPE VARCHAR(128)"]
    # again, on the widened table: nothing is left to do
    pg.columns["entity_id"], pg.sent = String(128), []
    assert common_db.widen_columns(pg, "audit_events", {"entity_id": 128}) == []
    assert pg.sent == []
    # a table not made yet is made by create_all, at the width the model declares
    assert common_db.widen_columns(_Postgres(None), "audit_events", {"entity_id": 128}) == []


def test_a_widen_that_fails_is_raised_with_its_column_named(monkeypatch, caplog):
    monkeypatch.setattr(common_db, "inspect", lambda engine: engine)
    caplog.set_level(logging.ERROR, logger="cam.db")
    with pytest.raises(RuntimeError, match="must be owner"):
        common_db.widen_columns(_Postgres({"entity_id": String(64)}, refuse=True),
                                "audit_events", {"entity_id": 128})
    (record,) = [r for r in caplog.records if r.name == "cam.db"]
    assert "audit_events.entity_id" in record.getMessage()


def test_widening_leaves_sqlite_alone(tmp_path):
    """SQLite keeps a value of any length whatever width is declared, so there
    is nothing to widen, and the table is not touched."""
    engine = create_engine(f"sqlite:///{tmp_path / 'trail.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE audit_events (seq INTEGER PRIMARY KEY, "
                          "entity_id VARCHAR(64))"))
    assert common_db.widen_columns(engine, "audit_events", {"entity_id": 128}) == []
    (column,) = [c for c in inspect(engine).get_columns("audit_events")
                 if c["name"] == "entity_id"]
    assert column["type"].length == 64
