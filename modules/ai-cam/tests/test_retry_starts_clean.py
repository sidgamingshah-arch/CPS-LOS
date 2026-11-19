"""A retried section starts clean, and the calls its failed attempt made stay on
record (ADR-0006, ADR-0043).

A failed section keeps the trace of the calls it made before it failed. A retry
re-queued that row as it was, so the queued job showed the failed attempt's
trace and tokens as its own, and the next attempt's write then replaced them:
calls that were made and billed were recorded nowhere once the retry finished.
They now travel on the failure's own event, and a row that a retry or the
reaper puts back in the queue starts with no trace and no tokens.
"""
from __future__ import annotations

import json
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.orchestration.main as orch
from cam.common.db import utcnow
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.models import SectionJob
from tests.test_job_lease_heartbeat import no_run_left_running  # noqa: F401
from tests.test_orchestration import FAKE_FACTS, _create_run, wired  # noqa: F401

# An exception's own words, which no event may carry.
SECRET = "the endpoint said: never repeat this sentence"


def CALL(tag: str) -> dict:
    return {"attempts": 2, "request_id": f"req-{tag}", "reported_model": "served-x",
            "requested_model": "asked-x"}


def _row(job_id: str) -> SectionJob:
    with orch.SessionLocal() as db:
        return db.get(SectionJob, job_id)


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


def _calls(monkeypatch, attempt: dict) -> None:
    """Agent doubles that answer as a live genai does, each reply with its call
    record. While `attempt["fail"]` is set, the materiality check of the
    financial analysis fails, after its extraction and its draft were made."""
    def extract(payload):
        return {"facts": FAKE_FACTS, "parse_ok": True, "model": "served-x",
                "usage": {"input_tokens": 40, "output_tokens": 20},
                "call": CALL(f"extract-{attempt['tag']}")}

    def generate(payload):
        return {"content": "Draft Rs. 4,210 Cr", "model": "served-x",
                "usage": {"input_tokens": 10, "output_tokens": 5}, "untraceable_numbers": [],
                "call": CALL(f"generate-{attempt['tag']}")}

    def materiality(payload):
        if attempt["fail"] and payload["section_prompt"].startswith("Analyse"):
            raise RuntimeError(SECRET)
        return {"passed": True, "omissions": [], "flags": [], "notes": "covered",
                "model": "served-x", "usage": {}}

    monkeypatch.setattr(resolver, "genai_extract", extract)
    monkeypatch.setattr(resolver, "genai_generate", generate)
    monkeypatch.setattr(resolver, "genai_materiality", materiality)
    # the retried section joins the memo already delivered without it
    monkeypatch.setattr(resolver, "create_cam_section",
                        lambda cam_id, payload: {"section_id": "new", "version_no": 1})


def test_a_failed_attempts_calls_stay_on_record_and_its_retry_starts_clean(
        wired, analyst_headers, captured_audit, monkeypatch):
    """revw1 F6, inverted. The section fails after two model calls: the failure's
    event carries both, the row the retry re-queues holds neither, and once the
    retry finishes the row holds only the new attempt's calls."""
    attempt = {"fail": True, "tag": "first"}
    _calls(monkeypatch, attempt)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        (failed,) = _jobs(run["id"], status="failed")
        assert failed.section_code == "financial_analysis"
        # the failed attempt keeps its partial trace, as before (ADR-0006)
        assert [t["agent"] for t in failed.agent_trace] == ["extraction", "summarisation"]
        assert (failed.tokens_in, failed.tokens_out) == (50, 25)
        r = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/retry",
                   headers=analyst_headers)
        assert r.status_code == 202, r.text
        queued = _row(failed.id)
        assert (queued.status, queued.error) == ("queued", None)
        assert (queued.agent_trace, queued.tokens_in, queued.tokens_out) == ([], 0, 0)
        attempt.update(fail=False, tag="retry")
        worker.drain()
    done = _row(failed.id)
    assert (done.status, done.attempts) == ("complete", 2)
    assert [t["call"]["request_id"] for t in done.agent_trace if t.get("call")] == [
        "req-extract-retry", "req-generate-retry"]
    assert done.tokens_in == sum(t["tokens_in"] for t in done.agent_trace)
    assert done.tokens_out == sum(t["tokens_out"] for t in done.agent_trace)

    (event,) = [e for e in captured_audit if e["action"] == "run.section_failed"
                and e["run_id"] == run["id"]]
    assert event["detail"]["token_usage"] == [
        {"agent": "extraction", "model": "served-x", "tokens_in": 40, "tokens_out": 20,
         "call": CALL("extract-first")},
        {"agent": "summarisation", "model": "served-x", "tokens_in": 10, "tokens_out": 5,
         "call": CALL("generate-first")}]
    # numbers, codes and model names: the exception's words are only in the
    # `error` the event has always kept (R-W2-2), never in what this adds
    assert SECRET not in json.dumps(event["detail"]["token_usage"])
    # the same shape as a settled section's usage; the retry's own is its own
    (settled,) = [e for e in captured_audit if e["action"] == "run.section_completed"
                  and e["detail"]["job_id"] == failed.id]
    assert [u["call"]["request_id"] for u in settled["detail"]["token_usage"]
            if "call" in u] == ["req-extract-retry", "req-generate-retry"]
    assert {k for u in settled["detail"]["token_usage"] for k in u} <= {
        "agent", "model", "tokens_in", "tokens_out", "call"}


def test_the_reaper_requeues_a_section_with_no_trace(wired, analyst_headers):
    """A row that reaches the reaper with a trace on it (a retry made before
    retries started clean leaves one) is re-queued as a retry now leaves one."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
    job = _jobs(run["id"], status="queued")[0]
    _set(job.id, status="running", attempts=1, claimed_at=_stale(), tokens_in=40,
         tokens_out=20, agent_trace=[{"agent": "extraction", "model": "served-x",
                                      "tokens_in": 40, "tokens_out": 20}])
    assert worker.reap_stuck_jobs() == 1
    row = _row(job.id)
    assert (row.status, row.attempts) == ("queued", 1)
    assert (row.agent_trace, row.tokens_in, row.tokens_out) == ([], 0, 0)


def test_a_lost_worker_claims_no_calls_for_its_failed_attempt(wired, analyst_headers,
                                                             captured_audit):
    """At the attempt cap the reaper fails the job, and nobody recorded what the
    lost worker called. Its event says nothing about calls rather than "none"."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
    job = _jobs(run["id"], status="queued")[0]
    _set(job.id, status="running", attempts=worker.MAX_SECTION_ATTEMPTS, claimed_at=_stale())
    assert worker.reap_stuck_jobs() == 1
    (event,) = [e for e in captured_audit if e["action"] == "run.section_failed"
                and e["run_id"] == run["id"]]
    assert event["detail"]["cause"] == "lease_expired"
    assert "token_usage" not in event["detail"]
