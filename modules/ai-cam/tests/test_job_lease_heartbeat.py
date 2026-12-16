"""A running job renews its lease (ADR-0044): the heartbeat column, the claim
that resets it, the reaper whose conditional updates can never undo a live
heartbeat or a newer claim, and the final-write fence that keeps a superseded
worker's results out of the row."""
from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections import Counter
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, or_, select, text

import cam.services.orchestration.main as orch
from cam.common.db import utcnow
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.models import Run, SectionJob, _ms_between
from tests.test_orchestration import _create_run, wired  # noqa: F401

_UNFINISHED = ("queued", "running")


def _settle(db, runs) -> None:
    """Cancel each of `runs` that is still queued or running, and skip each of
    its jobs that is."""
    for run in runs:
        if run.status in _UNFINISHED:
            run.status = "cancelled"
        for job in db.scalars(select(SectionJob).where(SectionJob.run_id == run.id,
                                                       SectionJob.status.in_(
                                                           _UNFINISHED))).all():
            job.status = "skipped"


@pytest.fixture(autouse=True)
def no_run_left_running():
    """These tests stop runs part-way on purpose, and claim from the one queue
    the whole session shares. Admission promotes the oldest queued runs first and
    a claim takes the first ready job, so work an earlier file left unfinished
    would be claimed in place of this test's own: it is settled before the test
    starts. A run left running here would likewise starve a later test's run of
    its slot, so the runs a test created are settled after it."""
    orch.Base.metadata.create_all(orch.engine)   # as startup does, if no test has yet
    with orch.SessionLocal() as db:
        # a regeneration is claimable whatever its run's status, so a run with a
        # job still queued is settled too, not only a run still queued or running
        _settle(db, db.scalars(select(Run).where(or_(
            Run.status.in_(_UNFINISHED),
            Run.id.in_(select(SectionJob.run_id).where(
                SectionJob.status.in_(_UNFINISHED)))))).all())
        db.commit()
        before = set(db.scalars(select(Run.id)).all())
    yield
    with orch.SessionLocal() as db:
        _settle(db, db.scalars(select(Run).where(Run.id.notin_(before))).all())
        db.commit()


def _row(job_id: str) -> SectionJob:
    with orch.SessionLocal() as db:
        return db.get(SectionJob, job_id)


def _set(job_id: str, **values) -> None:
    with orch.SessionLocal() as db:
        job = db.get(SectionJob, job_id)
        for key, value in values.items():
            setattr(job, key, value)
        db.commit()


def _stale() -> object:
    return utcnow() - timedelta(seconds=worker.JOB_LEASE_SECONDS + 5)


def _draft(payload: dict) -> dict:
    return {"content": "drafted Rs. 4,210 Cr", "model": "mock", "usage": {},
            "untraceable_numbers": []}


def test_beat_renews_lease_without_moving_updated_at(wired, analyst_headers):
    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers)
        job_id = worker._claim_next()
    before = _row(job_id)
    time.sleep(0.02)   # long enough that a bumped updated_at would differ
    assert worker._beat(job_id, before.attempts) is True
    after = _row(job_id)
    assert after.heartbeat_at is not None
    # updated_at decides which job wins per section in the run view, so a beat
    # must never move it; nor does it move the claim a duration runs from
    assert after.updated_at == before.updated_at
    assert after.claimed_at == before.claimed_at
    assert after.status == "running"


def test_fresh_heartbeat_is_not_reaped(wired, analyst_headers):
    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers)
        job_id = worker._claim_next()
    _set(job_id, claimed_at=_stale())             # claimed long ago...
    assert worker._beat(job_id, _row(job_id).attempts)  # ...but still beating
    assert worker.reap_stuck_jobs() == 0
    assert _row(job_id).status == "running"


def test_stopped_heartbeat_is_reaped_and_cleared(wired, analyst_headers):
    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers)
        job_id = worker._claim_next()
    _set(job_id, claimed_at=_stale(), heartbeat_at=_stale() + timedelta(seconds=1))
    assert worker.reap_stuck_jobs() == 1
    row = _row(job_id)
    assert row.status == "queued"
    assert row.claimed_at is None and row.heartbeat_at is None


def test_claim_resets_a_stale_heartbeat(wired, analyst_headers):
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
    # a beat left over from an earlier claim, as an analyst retry leaves one
    with orch.SessionLocal() as db:
        for job in db.scalars(select(SectionJob).where(SectionJob.run_id == run["id"])):
            job.heartbeat_at = _stale()
        db.commit()
    job_id = worker._claim_next()
    assert _row(job_id).heartbeat_at is None
    # so a fresh claim is not reaped at once for a beat it never made
    assert worker.reap_stuck_jobs() == 0
    assert _row(job_id).status == "running"


def test_beat_from_a_lost_claim_does_nothing(wired, analyst_headers):
    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers)
        job_id = worker._claim_next()
    # the lease was lost and another worker claimed the job
    _set(job_id, attempts=2, claimed_at=utcnow(), heartbeat_at=None)
    assert worker._beat(job_id, 1) is False
    assert _row(job_id).heartbeat_at is None
    # ...and a requeued job is beaten by nobody
    _set(job_id, status="queued", claimed_at=None)
    assert worker._beat(job_id, 2) is False
    assert _row(job_id).heartbeat_at is None


def test_process_next_beats_while_section_runs(wired, analyst_headers, monkeypatch):
    monkeypatch.setattr(worker, "JOB_HEARTBEAT_SECONDS", 0.01)
    beats: list[tuple[str, int, bool]] = []
    real_beat = worker._beat

    def counting(job_id, attempt):
        renewed = real_beat(job_id, attempt)
        beats.append((job_id, attempt, renewed))
        return renewed

    def held_open(payload):
        # the section stays in flight until its lease has been renewed twice
        until = time.monotonic() + 5
        while sum(1 for b in beats if b[2]) < 2 and time.monotonic() < until:
            time.sleep(0.005)
        return _draft(payload)

    monkeypatch.setattr(worker, "_beat", counting)
    monkeypatch.setattr(resolver, "genai_generate", held_open)
    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers)
        assert worker.process_next() is True
    renewed = [b for b in beats if b[2]]
    assert len(renewed) >= 2
    job_id, attempt, _ = renewed[0]
    assert attempt == 1
    row = _row(job_id)
    assert row.status == "complete" and row.heartbeat_at is not None
    # the heartbeat stops with the job
    count = len(beats)
    time.sleep(0.05)
    assert len(beats) == count


def test_slow_section_is_not_run_twice(wired, analyst_headers, monkeypatch):
    """A section that runs for longer than the lease, with the reaper sweeping
    the whole time: the heartbeat keeps the claim alive, so nothing is requeued
    and nothing is drafted twice."""
    monkeypatch.setattr(worker, "JOB_LEASE_SECONDS", 1)
    monkeypatch.setattr(worker, "JOB_HEARTBEAT_SECONDS", 0.1)
    drafted: Counter = Counter()

    def slow(payload):
        drafted[payload["layers"]["section_prompt"]] += 1
        time.sleep(2.5)
        return _draft(payload)

    monkeypatch.setattr(resolver, "genai_generate", slow)
    stop = threading.Event()
    reaped: list[int] = []

    def sweep():
        while not stop.is_set():
            reaped.append(worker.reap_stuck_jobs())
            stop.wait(0.1)

    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        sweeper = threading.Thread(target=sweep, daemon=True)
        sweeper.start()
        try:
            assert worker.process_next() is True
        finally:
            stop.set()
            sweeper.join(5)
    assert reaped and sum(reaped) == 0
    assert list(drafted.values()) == [1]
    with orch.SessionLocal() as db:
        done = db.scalars(select(SectionJob).where(SectionJob.run_id == run["id"],
                                                   SectionJob.status == "complete")).all()
    assert [j.attempts for j in done] == [1]


def test_duration_still_runs_from_claim(wired, analyst_headers, monkeypatch):
    monkeypatch.setattr(worker, "JOB_HEARTBEAT_SECONDS", 0.01)
    claimed: dict = {}
    mine: dict = {}

    def held_open(payload):
        with orch.SessionLocal() as db:
            job = db.scalars(select(SectionJob).where(SectionJob.run_id == mine["run"],
                                                      SectionJob.status == "running")).one()
            claimed[job.id] = job.claimed_at
        until = time.monotonic() + 5
        while time.monotonic() < until:
            row = _row(next(iter(claimed)))
            if row.heartbeat_at is not None and row.heartbeat_at > row.claimed_at:
                break
            time.sleep(0.005)
        return _draft(payload)

    monkeypatch.setattr(resolver, "genai_generate", held_open)
    with TestClient(orch.app) as c:
        mine["run"] = _create_run(c, analyst_headers).json()["id"]
        worker.process_next()
    (job_id, claimed_at), = claimed.items()
    row = _row(job_id)
    assert row.heartbeat_at is not None and row.heartbeat_at > row.claimed_at
    assert row.claimed_at == claimed_at
    assert row.duration_ms == _ms_between(row.claimed_at, row.finished_at)
    # the column is not part of the run view
    assert "heartbeat_at" not in row.to_dict()


def test_heartbeat_column_added_to_existing_table(tmp_path, monkeypatch):
    legacy = create_engine(f"sqlite:///{tmp_path / 'orchestration.db'}")
    with legacy.begin() as conn:
        conn.execute(text("CREATE TABLE section_jobs (id VARCHAR(36) PRIMARY KEY, "
                          "run_id VARCHAR(36), section_code VARCHAR(80), status VARCHAR(16), "
                          "attempts INTEGER, claimed_at TIMESTAMP, updated_at TIMESTAMP)"))
    monkeypatch.setattr(orch, "engine", legacy)
    asyncio.run(orch.startup())
    columns = {c["name"] for c in inspect(legacy).get_columns("section_jobs")}
    assert "heartbeat_at" in columns


def test_a_heartbeat_between_select_and_requeue_keeps_the_job_running(wired, analyst_headers,
                                                                      monkeypatch):
    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers)
        job_id = worker._claim_next()
    real = worker._expired_claims

    def beat_lands_late(db, cutoff):
        rows = real(db, cutoff)
        for expired_id, attempt in rows:
            # the worker's heartbeat commits after the reaper read the row
            assert worker._beat(expired_id, attempt)
        return rows

    monkeypatch.setattr(worker, "_expired_claims", beat_lands_late)
    _set(job_id, claimed_at=_stale())
    assert worker.reap_stuck_jobs() == 0
    row = _row(job_id)
    assert row.status == "running" and row.claimed_at is not None and row.attempts == 1
    # the same guard serves the other outcome: at the attempt cap a late beat
    # keeps the job running rather than failing it
    _set(job_id, attempts=worker.MAX_SECTION_ATTEMPTS, claimed_at=_stale(), heartbeat_at=None)
    assert worker.reap_stuck_jobs() == 0
    row = _row(job_id)
    assert row.status == "running" and row.error is None and row.finished_at is None


def test_a_superseded_claim_writes_nothing(wired, analyst_headers, monkeypatch, caplog,
                                           captured_audit):
    taken: list[str] = []
    mine: dict = {}

    def taken_over(payload):
        # while this worker drafts, its lease is lost and another worker claims
        # the job: the row now belongs to that newer claim
        with orch.SessionLocal() as db:
            job = db.scalars(select(SectionJob).where(SectionJob.run_id == mine["run"],
                                                      SectionJob.status == "running",
                                                      SectionJob.attempts == 1)).one()
            job.attempts += 1
            job.claimed_at, job.heartbeat_at = utcnow(), None
            db.commit()
            taken.append(job.id)
        if len(taken) == 2:
            raise RuntimeError("model endpoint unavailable")
        return {"content": "a stale draft Rs. 4,210 Cr", "model": "mock", "usage": {},
                "untraceable_numbers": []}

    monkeypatch.setattr(resolver, "genai_generate", taken_over)
    caplog.set_level(logging.WARNING, logger="cam.orchestration.worker")
    with TestClient(orch.app) as c:
        mine["run"] = _create_run(c, analyst_headers).json()["id"]
        assert worker.process_next() is True     # finishes after losing its claim
        assert worker.process_next() is True     # fails after losing its claim
    assert len(taken) == 2
    for job_id in taken:
        row = _row(job_id)
        # nothing written over the newer claim: not the draft, not the failure
        assert (row.status, row.attempts) == ("running", 2)
        assert row.content is None and row.error is None and row.finished_at is None
        assert row.agent_trace == []
    assert not [e for e in captured_audit
                if e["action"] in ("run.section_completed", "run.section_failed")]
    assert sum("claimed again" in r.getMessage() for r in caplog.records) == 2
