"""What a job's settlement records about its claim, and what survives an error
after its result is committed (ADR-0044, ADR-0045).

A job's events reach the audit service in the order their emits land, which is
not always the order things happened: a retry's event is sent after its commit,
and a worker can settle the retried job first. So each settlement says how many
claims the job had when it settled, and a retry says how many each job it
re-queued had then, and the two can be ordered without trusting arrival.

An error raised after a job's own result was committed is not a lost claim. It
used to be judged as one: the job stayed complete, its event was never written,
the run was never settled, and the log blamed a newer claim that did not exist.
"""
from __future__ import annotations

import copy
import json
import logging
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.orchestration.main as orch
from cam.common.db import utcnow
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.models import Run, SectionJob
from tests.test_deviation_agent import _with_policy
from tests.test_job_lease_heartbeat import no_run_left_running  # noqa: F401
from tests.test_orchestration import CASE, RESOLVED_TEMPLATE, _create_run, wired  # noqa: F401

# An exception's own words, which no event or log line may carry.
SECRET = "the endpoint said: never repeat this sentence"

# The settlement events, by the kind of job that writes them.
SETTLED = {"initial": "run.section_completed", "policy": "run.policy_assessed",
           "deviation": "run.deviations_checked", "reconcile": "run.reconciled"}


def _events(captured: list[dict], run_id: str, action: str | None = None) -> list[dict]:
    return [e for e in captured
            if e["run_id"] == run_id and (action is None or e["action"] == action)]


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


def _add_job(run_id: str, kind: str, code: str, order: int) -> str:
    with orch.SessionLocal() as db:
        job = SectionJob(run_id=run_id, section_code=code, name=code, order_no=order,
                         kind=kind, status="queued")
        db.add(job)
        db.commit()
        return job.id


def _set_run(run_id: str, **values) -> None:
    with orch.SessionLocal() as db:
        run = db.get(Run, run_id)
        for key, value in values.items():
            setattr(run, key, value)
        db.commit()


def _run_status(run_id: str) -> str:
    with orch.SessionLocal() as db:
        return db.get(Run, run_id).status


def _post_generation() -> dict:
    tmpl = copy.deepcopy(RESOLVED_TEMPLATE)
    tmpl["settings"] = {"tagging_confidence_threshold": 0.55,
                        "consistency_scope": "post_generation"}
    return tmpl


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


def _snapshot_a_cycle(run_id: str) -> None:
    """Every content job waits on every other: a graph that cannot progress."""
    with orch.SessionLocal() as db:
        jobs = db.scalars(select(SectionJob).where(
            SectionJob.run_id == run_id, SectionJob.kind.in_(worker.CONTENT_KINDS))).all()
        codes = [j.section_code for j in jobs]
        for job in jobs:
            job.depends_on = [c for c in codes if c != job.section_code]
        db.get(Run, run_id).status = "running"
        db.commit()


# ------------------------------------------------------------------ claims
def test_every_settlement_says_how_many_claims_its_job_had(wired, analyst_headers,
                                                           captured_audit, monkeypatch):
    """A section, the policy table, the deviation annexure and the reconcile
    phase each settle once, on their first claim."""
    _with_policy(monkeypatch)
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_axes: _post_generation())
    monkeypatch.setattr(resolver, "genai_deviations", lambda payload: {
        "findings": [{"ref": "policy:generic:kyc", "status": "compliant", "observed": "",
                      "rationale": "pack on file"}],
        "notes": "1 assessed", "model": "mock", "usage": {}})
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        _add_job(run["id"], "policy", worker.POLICY_SECTION_CODE, 50)
        worker.drain()
    jobs = [j for j in _jobs(run["id"]) if j.status == "complete"]
    assert sorted({j.kind for j in jobs}) == ["deviation", "initial", "policy", "reconcile"]
    for job in jobs:
        (event,) = [e for e in _events(captured_audit, run["id"], SETTLED[job.kind])
                    if e["detail"]["job_id"] == job.id]
        assert event["detail"]["claims"] == job.attempts == 1, job.kind


def test_a_retry_records_each_jobs_claims_and_its_settlements_count_on(
        wired, analyst_headers, captured_audit, monkeypatch):
    """revw2 L4, the emitter half. The failure settles claim 1, the retry
    re-queues the job at claim 1, and the retried attempt settles claim 2:
    ordered by claims, the settlement is after the retry whichever reached the
    audit service first."""
    failing = _flaky(monkeypatch)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        (job,) = _jobs(run["id"], status="failed")
        failing["on"] = False
        c.post(f"/api/runs/{run['id']}/sections/financial_analysis/retry",
               headers=analyst_headers).raise_for_status()
        worker.drain()
    (failed,) = _events(captured_audit, run["id"], "run.section_failed")
    (retried,) = _events(captured_audit, run["id"], "run.section_retried")
    settled = [e for e in _events(captured_audit, run["id"], "run.section_completed")
               if e["detail"]["job_id"] == job.id]
    assert failed["detail"]["claims"] == 1
    assert retried["detail"] == {"section": "financial_analysis", "job_ids": [job.id],
                                 "claims": {job.id: 1}}
    assert [e["detail"]["claims"] for e in settled] == [2]


def test_a_retry_of_several_parties_records_each_ones_claims(wired, analyst_headers,
                                                             captured_audit, monkeypatch):
    template = copy.deepcopy(RESOLVED_TEMPLATE)
    next(s for s in template["sections"] if s["section_code"] == "financial_analysis").update(
        subject="repayment_source", commentary="per_entity")
    two_obligors = {**CASE, "parties": [
        {"id": "b1", "name": "Acme Steel Ltd", "kind": "borrower"},
        {"id": "b2", "name": "Acme Steel Trading LLC", "kind": "borrower"}]}
    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_axes: template)
    monkeypatch.setattr(resolver, "fetch_case", lambda c: two_obligors)
    _flaky(monkeypatch)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        failed = _jobs(run["id"], status="failed")
        assert len(failed) == 2
        # one of the parties had been claimed twice: its worker was lost once
        _set(failed[1].id, attempts=2)
        c.post(f"/api/runs/{run['id']}/sections/financial_analysis/retry",
               headers=analyst_headers).raise_for_status()
    (retried,) = _events(captured_audit, run["id"], "run.section_retried")
    assert sorted(retried["detail"]["job_ids"]) == sorted(j.id for j in failed)
    assert retried["detail"]["claims"] == {failed[0].id: 1, failed[1].id: 2}


def test_run_blocked_records_the_claims_of_each_job_it_failed(wired, analyst_headers,
                                                              captured_audit):
    """The blocked-run sweep fails jobs without claiming them, so a job blocked
    after a retry settles with the claims its retry recorded."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
    _snapshot_a_cycle(run["id"])
    queued = _jobs(run["id"], status="queued")
    assert len(queued) == 2
    _set(queued[0].id, attempts=1)     # failed once and retried
    worker.fail_blocked_runs(0)
    (blocked,) = _events(captured_audit, run["id"], "run.blocked")
    assert sorted(blocked["detail"]["job_ids"]) == sorted(j.id for j in queued)
    assert blocked["detail"]["claims"] == {queued[0].id: 1, queued[1].id: 0}


def test_a_requeued_jobs_settlement_counts_the_reapers_claim_too(wired, analyst_headers,
                                                                captured_audit):
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        job_id = worker._claim_next()
        # its worker is lost: the reaper takes the job back at claim 1
        _set(job_id, claimed_at=utcnow() - timedelta(seconds=worker.JOB_LEASE_SECONDS + 5))
        assert worker.reap_stuck_jobs() == 1
        worker.drain()
    (requeued,) = _events(captured_audit, run["id"], "run.job_requeued")
    (settled,) = [e for e in _events(captured_audit, run["id"], "run.section_completed")
                  if e["detail"]["job_id"] == job_id]
    assert (requeued["detail"]["claims"], settled["detail"]["claims"]) == (1, 2)


# ------------------------------------------------------- a run that failed to settle
def test_a_finalize_failure_whose_case_could_not_be_read_says_so(monkeypatch,
                                                                 captured_audit):
    """revw2 L3, the emitter half. Such an event may carry no case, and is the
    only event that may; `case_unread` is how the check tells it apart."""
    def database_down():
        raise RuntimeError(SECRET)

    monkeypatch.setattr(worker, "SessionLocal", database_down)
    with pytest.raises(ValueError):
        with worker._finalize_failure_recorded("run-unreadable"):
            raise ValueError(SECRET)
    (event,) = [e for e in captured_audit if e["action"] == "run.finalize_failed"]
    assert (event["run_id"], event["case_id"]) == ("run-unreadable", None)
    assert event["detail"] == {"cause": "exception", "error_type": "ValueError",
                               "case_unread": True}
    assert SECRET not in json.dumps(captured_audit)


def test_a_finalize_failure_whose_case_was_read_carries_no_mark(captured_audit):
    """Read, whatever it found: a run that is not there has no case, and that
    is a case read that answered, not one that failed."""
    with pytest.raises(ValueError):
        with worker._finalize_failure_recorded("run-that-is-not-there"):
            raise ValueError(SECRET)
    (event,) = [e for e in captured_audit if e["action"] == "run.finalize_failed"]
    assert event["case_id"] is None
    assert event["detail"] == {"cause": "exception", "error_type": "ValueError"}


# ------------------------------------------- an error after a job's own commit
def _post_commit_errors(caplog, job_id: str) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.levelno == logging.ERROR and job_id in r.getMessage()]


def test_an_error_after_a_section_commits_is_not_a_lost_claim(wired, analyst_headers,
                                                               captured_audit, monkeypatch,
                                                               caplog):
    """revw2 L5, inverted. A check value that is not a dict makes the section's
    event detail raise once its result is committed. The job stays complete,
    its settlement is still written with the keys that cannot fail, the run is
    settled, and nothing is blamed on a newer claim. The same value breaks the
    run's own end, which records itself as `run.finalize_failed` and raises,
    exactly as before (ADR-0045)."""
    real = worker._run_agent_pipeline

    def pipeline(run, job, trace=None):
        out = real(run, job, trace)
        if job.section_code == "financial_analysis":
            out = {**out, "checks": {**out["checks"], "odd": True}}
        return out

    monkeypatch.setattr(worker, "_run_agent_pipeline", pipeline)
    caplog.set_level(logging.WARNING, logger="cam.orchestration.worker")
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        with pytest.raises(AttributeError):
            worker.drain()
    (fin,) = _jobs(run["id"], section_code="financial_analysis")
    assert fin.status == "complete"
    settled = [e for e in _events(captured_audit, run["id"], "run.section_completed")
               if e["detail"]["job_id"] == fin.id]
    assert [e["detail"] for e in settled] == [{"section": "financial_analysis",
                                               "kind": "initial", "job_id": fin.id,
                                               "claims": 1}]
    assert _run_status(run["id"]) == "complete" and wired["cams"]
    assert [e["detail"]["error_type"]
            for e in _events(captured_audit, run["id"], "run.finalize_failed")] == [
        "AttributeError"]
    assert not any("claimed again" in r.getMessage() for r in caplog.records)
    (logged,) = _post_commit_errors(caplog, fin.id)
    assert "AttributeError" in logged.getMessage() and logged.exc_info is None
    assert "has no attribute" not in logged.getMessage()


def test_an_error_after_the_policy_and_deviation_jobs_commit_settles_the_run(
        wired, analyst_headers, captured_audit, monkeypatch, caplog):
    """Their events read the run's master versions once their results are
    committed; a run whose versions are not a mapping makes that raise."""
    _with_policy(monkeypatch)
    monkeypatch.setattr(resolver, "genai_deviations", lambda payload: {
        "findings": [{"ref": "policy:generic:kyc", "status": "compliant", "observed": "",
                      "rationale": "pack on file"}],
        "notes": "1 assessed", "model": "mock", "usage": {}})
    caplog.set_level(logging.WARNING, logger="cam.orchestration.worker")
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        policy_id = _add_job(run["id"], "policy", worker.POLICY_SECTION_CODE, 50)
        _set_run(run["id"], master_versions=["not", "a", "mapping"])
        worker.drain()
    (deviation,) = _jobs(run["id"], kind="deviation")
    for job_id, kind, code in ((policy_id, "policy", worker.POLICY_SECTION_CODE),
                               (deviation.id, "deviation", worker.DEVIATION_SECTION_CODE)):
        assert _jobs(run["id"], id=job_id)[0].status == "complete"
        events = [e for e in _events(captured_audit, run["id"], SETTLED[kind])
                  if e["detail"]["job_id"] == job_id]
        assert [e["detail"] for e in events] == [{"section": code, "kind": kind,
                                                  "job_id": job_id, "claims": 1}]
        (logged,) = _post_commit_errors(caplog, job_id)
        assert "AttributeError" in logged.getMessage() and logged.exc_info is None
    assert _run_status(run["id"]) == "complete"
    assert [e["detail"]["status"] for e in _events(captured_audit, run["id"],
                                                   "run.completed")] == ["complete"]
    assert not any("claimed again" in r.getMessage() for r in caplog.records)


def test_an_error_after_the_reconcile_commits_settles_the_run(wired, analyst_headers,
                                                              captured_audit, monkeypatch,
                                                              caplog):
    """A fault that appears only once the reconcile's own result is committed:
    naming a flagged block raises from then on."""
    mine: dict = {}
    real_label = worker._ref_label

    def label(section_code, subject_name):
        with orch.SessionLocal() as db:
            settled = db.scalar(select(SectionJob.status).where(
                SectionJob.run_id == mine["run"], SectionJob.kind == "reconcile"))
        if settled == "complete":
            raise RuntimeError(SECRET)
        return real_label(section_code, subject_name)

    monkeypatch.setattr(worker, "_ref_label", label)
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_axes: _post_generation())
    monkeypatch.setattr(resolver, "genai_reconcile", lambda payload: {
        "sections": [{"section_code": s["section_code"],
                      "consistent": s["section_code"] != "financial_analysis",
                      "issues": ["revenue differs"], "guidance": "Align revenue."}
                     for s in payload["sections"]],
        "parse_ok": True, "notes": "", "model": "mock", "usage": {}})
    caplog.set_level(logging.WARNING, logger="cam.orchestration.worker")
    with TestClient(orch.app) as c:
        mine["run"] = _create_run(c, analyst_headers).json()["id"]
        worker.drain()
    (rec,) = _jobs(mine["run"], kind="reconcile")
    assert rec.status == "complete"
    events = _events(captured_audit, mine["run"], "run.reconciled")
    assert [e["detail"] for e in events] == [{"section": "_reconcile", "kind": "reconcile",
                                              "job_id": rec.id, "claims": 1}]
    assert _run_status(mine["run"]) == "complete" and wired["cams"]
    assert not any("claimed again" in r.getMessage() for r in caplog.records)
    (logged,) = _post_commit_errors(caplog, rec.id)
    assert "RuntimeError" in logged.getMessage() and SECRET not in logged.getMessage()
    assert SECRET not in json.dumps(captured_audit)
