"""The reconcile phase writes only while its own claim holds, and says which
sections it re-drafted (ADR-0044, ADR-0045).

Reconcile is the one job that writes to rows other than its own: it re-drafts
the sections it flags and stamps a clean verdict on the rest. The final-write
fence covered only its own row, so a reconcile that lost its claim still
rewrote other sections, possibly after the newer claim had delivered the memo.
Every one of those writes is now fenced on the reconcile job's claim. And the
re-drafts it committed are named, by job, on the event it ends with, whether
it settled or failed: a failed reconcile used to leave a re-drafted section in
the memo with nothing on the trail saying so.
"""
from __future__ import annotations

import copy
import json
import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.orchestration.main as orch
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.models import SectionJob
from tests.test_job_lease_heartbeat import no_run_left_running  # noqa: F401
from tests.test_orchestration import RESOLVED_TEMPLATE, _create_run, wired  # noqa: F401

# An exception's own words, which no event may carry.
SECRET = "the endpoint said: never repeat this sentence"

# What a re-draft or a verdict writes on a section's row.
WRITTEN = ("content", "citations", "sources", "agent_trace", "tokens_in", "tokens_out",
           "checks")


def _template(revision_limit: int) -> dict:
    tmpl = copy.deepcopy(RESOLVED_TEMPLATE)
    tmpl["settings"] = {"tagging_confidence_threshold": 0.55,
                        "consistency_scope": "post_generation",
                        "agent_revision_limit": revision_limit}
    return tmpl


def _jobs(run_id: str) -> dict[str, SectionJob]:
    with orch.SessionLocal() as db:
        return {j.section_code: j for j in db.scalars(select(SectionJob).where(
            SectionJob.run_id == run_id)).all()}


def _sections_as_written(run_id: str) -> dict[str, dict]:
    return {code: {name: getattr(job, name) for name in WRITTEN}
            for code, job in _jobs(run_id).items() if job.kind == "initial"}


def _verdicts(payload: dict, flagged: tuple[str, ...]) -> dict:
    return {"sections": [{"section_code": s["section_code"],
                          "consistent": s["section_code"] not in flagged,
                          "issues": ["revenue differs"], "guidance": "Align revenue."}
                         for s in payload["sections"]],
            "parse_ok": True, "notes": "", "model": "served-x", "usage": {}}


def _draft(content: str) -> dict:
    return {"content": content, "model": "served-x",
            "usage": {"input_tokens": 11, "output_tokens": 7}, "untraceable_numbers": []}


def _take_over_the_reconcile(run_id: str) -> None:
    """The reconcile's lease is lost and another worker claims it: its row now
    belongs to that newer claim."""
    with orch.SessionLocal() as db:
        job = db.scalars(select(SectionJob).where(SectionJob.run_id == run_id,
                                                  SectionJob.kind == "reconcile")).one()
        job.attempts += 1
        db.commit()


def _events(captured: list[dict], run_id: str, action: str | None = None) -> list[dict]:
    return [e for e in captured
            if e["run_id"] == run_id and (action is None or e["action"] == action)]


# ------------------------------------------------------- a claim that was lost
@pytest.mark.parametrize("revision_limit", [1, 0])
def test_a_superseded_reconcile_writes_nothing_to_any_section(
        revision_limit, wired, analyst_headers, captured_audit, monkeypatch, caplog):
    """revw1 F2, inverted. Its claim is taken over while the reconcile agent
    answers. The re-draft's model call may still be made, but nothing it found
    is written: not the re-draft, not the unresolved verdict a revision limit
    of 0 records instead, and not the clean verdict on the section it passed.
    Its own row is the newer claim's, and it says nothing on the trail."""
    mine: dict = {}

    def reconcile(payload):
        _take_over_the_reconcile(mine["run"])
        mine["before"] = _sections_as_written(mine["run"])
        mine["events"] = len(captured_audit)
        return _verdicts(payload, flagged=("financial_analysis",))

    def generate(payload):
        if payload.get("feedback", {}).get("guidance"):
            return _draft("STALE RE-DRAFT FROM A SUPERSEDED WORKER Rs. 4,210 Cr")
        return _draft("First draft Rs. 4,210 Cr")

    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_axes: _template(revision_limit))
    monkeypatch.setattr(resolver, "genai_reconcile", reconcile)
    monkeypatch.setattr(resolver, "genai_generate", generate)
    caplog.set_level(logging.WARNING, logger="cam.orchestration.worker")
    with TestClient(orch.app) as c:
        mine["run"] = _create_run(c, analyst_headers).json()["id"]
        worker.drain()
    rec = _jobs(mine["run"])["_reconcile"]
    assert (rec.status, rec.attempts) == ("running", 2)
    assert _sections_as_written(mine["run"]) == mine["before"]
    assert sum("claimed again" in r.getMessage() for r in caplog.records) == 1
    assert _events(captured_audit[mine["events"]:], mine["run"]) == []
    assert not wired["cams"], "finalising is the newer claim's to do"


def test_a_superseded_reconcile_that_then_fails_records_no_failure(
        wired, analyst_headers, captured_audit, monkeypatch, caplog):
    """A claim that no longer holds emits nothing, its failure event included:
    the newer claim is the one that settles the job."""
    mine: dict = {}

    def reconcile(payload):
        _take_over_the_reconcile(mine["run"])
        mine["events"] = len(captured_audit)
        return _verdicts(payload, flagged=("financial_analysis",))

    def generate(payload):
        if payload.get("feedback"):
            raise RuntimeError(SECRET)
        return _draft("First draft Rs. 4,210 Cr")

    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_axes: _template(1))
    monkeypatch.setattr(resolver, "genai_reconcile", reconcile)
    monkeypatch.setattr(resolver, "genai_generate", generate)
    caplog.set_level(logging.WARNING, logger="cam.orchestration.worker")
    with TestClient(orch.app) as c:
        mine["run"] = _create_run(c, analyst_headers).json()["id"]
        worker.drain()
    rec = _jobs(mine["run"])["_reconcile"]
    assert (rec.status, rec.attempts, rec.error) == ("running", 2, None)
    assert _events(captured_audit[mine["events"]:], mine["run"]) == []
    assert sum("claimed again" in r.getMessage() for r in caplog.records) == 1


# ------------------------------------------------------- a claim that holds
def test_a_reconcile_whose_claim_holds_redrafts_and_records_verdicts_as_before(
        wired, analyst_headers, captured_audit, monkeypatch):
    """The fence changes nothing for a reconcile that keeps its claim: the
    flagged section is re-drafted, the other gets its clean verdict, and the
    reconcile settles as it always has. Each of those writes checked the
    reconcile job's own claim first."""
    fenced: list[tuple[str, int]] = []
    real_fence = worker._claim_holds

    def watched(db, job_id, attempt):
        fenced.append((job_id, attempt))
        return real_fence(db, job_id, attempt)

    def generate(payload):
        if payload.get("feedback", {}).get("guidance"):
            return _draft("REVISED per reconcile Rs. 4,210 Cr")
        return _draft("First draft Rs. 4,210 Cr")

    monkeypatch.setattr(worker, "_claim_holds", watched)
    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_axes: _template(1))
    monkeypatch.setattr(resolver, "genai_reconcile",
                        lambda payload: _verdicts(payload, flagged=("financial_analysis",)))
    monkeypatch.setattr(resolver, "genai_generate", generate)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    jobs = _jobs(run["id"])
    fin, summary, rec = jobs["financial_analysis"], jobs["exec_summary"], jobs["_reconcile"]
    assert (rec.status, rec.attempts, rec.error) == ("complete", 1, None)
    assert fin.content == "REVISED per reconcile Rs. 4,210 Cr"
    assert fin.checks["consistency"] == {
        "passed": True, "scope": "post_generation", "inconsistencies": [],
        "notes": "re-drafted to resolve cross-section inconsistencies", "offline": False,
        "revisions": 1}
    redraft = fin.agent_trace[-1]
    assert (redraft["agent"], redraft["trigger"], redraft["issues"]) == (
        "summarisation:reconcile", "reconcile", ["revenue differs"])
    assert (redraft["tokens_in"], redraft["tokens_out"]) == (11, 7)
    assert fin.tokens_in == sum(t["tokens_in"] for t in fin.agent_trace)
    assert fin.tokens_out == sum(t["tokens_out"] for t in fin.agent_trace)
    assert summary.content == "First draft Rs. 4,210 Cr"
    assert summary.checks["consistency"] == {
        "passed": True, "scope": "post_generation", "inconsistencies": [], "revisions": 0,
        "offline": False, "notes": "no cross-section inconsistency"}
    assert "summarisation:reconcile" not in [t["agent"] for t in summary.agent_trace]
    assert rec.checks == {"reconcile": {"flagged": ["financial_analysis"],
                                        "revised": ["financial_analysis"], "notes": ""}}
    memo = {s["section_code"]: s for s in wired["cams"][-1]["sections"]}
    assert memo["financial_analysis"]["content"] == "REVISED per reconcile Rs. 4,210 Cr"
    # the re-draft, the clean verdicts and its own result: each fenced on its claim
    assert [f for f in fenced if f[0] == rec.id] == [(rec.id, 1)] * 3


# ------------------------------------------------- what the events name
def test_a_reconcile_that_fails_after_a_redraft_names_the_job_it_redrafted(
        wired, analyst_headers, captured_audit, monkeypatch):
    """revw2 M2, inverted. Both sections are flagged; the first re-draft is
    written and the second call fails. The memo ships the re-drafted section,
    and the failure event now names it, by job and by nothing else."""
    redrafts = {"n": 0}

    def generate(payload):
        if payload.get("feedback"):
            redrafts["n"] += 1
            if redrafts["n"] == 1:
                return _draft("REVISED BY RECONCILE")
            raise RuntimeError(SECRET)
        return _draft("First draft Rs. 4,210 Cr")

    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_axes: _template(1))
    monkeypatch.setattr(resolver, "genai_reconcile", lambda payload: _verdicts(
        payload, flagged=("exec_summary", "financial_analysis")))
    monkeypatch.setattr(resolver, "genai_generate", generate)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    jobs = _jobs(run["id"])
    revised = [j for j in jobs.values() if j.content == "REVISED BY RECONCILE"]
    assert [j.section_code for j in revised] == ["exec_summary"]
    rec = jobs["_reconcile"]
    assert rec.status == "failed"
    assert any(s["content"] == "REVISED BY RECONCILE" for s in wired["cams"][-1]["sections"])
    (failed,) = _events(captured_audit, run["id"], "run.reconcile_failed")
    assert failed["detail"] == {"section": "_reconcile", "job_id": rec.id, "kind": "reconcile",
                                "cause": "exception", "claims": 1,
                                "error_type": "RuntimeError",
                                "revised_job_ids": [revised[0].id]}
    assert SECRET not in json.dumps(captured_audit)


def test_a_reconcile_that_redrafts_a_section_names_its_job_when_it_settles(
        wired, analyst_headers, captured_audit, monkeypatch):
    def generate(payload):
        if payload.get("feedback", {}).get("guidance"):
            return _draft("REVISED per reconcile Rs. 4,210 Cr")
        return _draft("First draft Rs. 4,210 Cr")

    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_axes: _template(1))
    monkeypatch.setattr(resolver, "genai_reconcile",
                        lambda payload: _verdicts(payload, flagged=("financial_analysis",)))
    monkeypatch.setattr(resolver, "genai_generate", generate)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    jobs = _jobs(run["id"])
    (settled,) = _events(captured_audit, run["id"], "run.reconciled")
    # the labels it always carried, and beside them the jobs they are
    assert settled["detail"] == {"flagged": ["financial_analysis"],
                                 "revised": ["financial_analysis"],
                                 "revised_job_ids": [jobs["financial_analysis"].id],
                                 "sections_seen": 2, "job_id": jobs["_reconcile"].id,
                                 "claims": 1}


@pytest.mark.parametrize("outcome", ["settles", "fails"])
def test_a_reconcile_that_redrafts_nothing_names_no_job(outcome, wired, analyst_headers,
                                                        captured_audit, monkeypatch):
    def broken(payload):
        raise RuntimeError(SECRET)

    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_axes: _template(1))
    if outcome == "fails":
        monkeypatch.setattr(resolver, "genai_reconcile", broken)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    action = "run.reconciled" if outcome == "settles" else "run.reconcile_failed"
    (event,) = _events(captured_audit, run["id"], action)
    assert event["detail"]["revised_job_ids"] == []
    assert SECRET not in json.dumps(captured_audit)
