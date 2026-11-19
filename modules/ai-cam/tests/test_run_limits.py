"""Where a stored value is used, a value out of range is clamped and the clamp
is recorded (ADR-0046, D-7).

A run takes its settings once, when it is created, so that is where they are
clamped: an agent revision limit of 99 stored by an unchecked bundle import
allowed 99 redrafts per check, and "abc" failed every section. The clamp is
stored on the run and written to its trail once, and the run's audit check
expects exactly that one event (R9, contract version 2). Runs created before
the clamp existed are clamped where the worker reads them, and that is
recorded too, once. The two live levers are clamped when read and recorded
once per process for each value, never on every refresh.
"""
from __future__ import annotations

import copy
import types
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.orchestration.main as orch
from cam.common import audit as audit_client
from cam.common import limits
from cam.common.db import iso
from cam.services.orchestration import auditcheck, resolver, worker
from cam.services.orchestration.models import Run, SectionJob
from tests.test_orchestration import RESOLVED_TEMPLATE, _create_run, wired  # noqa: F401

NOW = datetime(2026, 11, 6, 12, 0, 0, tzinfo=timezone.utc)


def _template(**values) -> dict:
    template = copy.deepcopy(RESOLVED_TEMPLATE)
    template["settings"] = {**template["settings"], **values}
    return template


def _create(c, headers, monkeypatch, **values) -> dict:
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_axes: _template(**values))
    r = _create_run(c, headers)
    assert r.status_code == 202, r.text
    return r.json()


def _resolution(run_id: str) -> dict:
    with orch.SessionLocal() as db:
        return db.get(Run, run_id).resolution


def _events(captured: list[dict], run_id: str, action: str) -> list[dict]:
    return [e for e in captured if e["run_id"] == run_id and e["action"] == action]


@pytest.fixture(autouse=True)
def no_run_left_running():
    """The orchestration database is the session's: a run left running here
    would hold an admission slot, and a job left queued would be drafted by a
    later test's drain."""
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


# ------------------------------------------------------- the snapshot
def test_a_stored_revision_limit_above_the_bound_is_clamped_at_snapshot_and_recorded_once(
        wired, analyst_headers, captured_audit, monkeypatch):
    with TestClient(orch.app) as c:
        run = _create(c, analyst_headers, monkeypatch, agent_revision_limit=99)
        worker.drain()
    resolution = _resolution(run["id"])
    assert resolution["settings"]["agent_revision_limit"] == 3
    assert resolution["settings_clamped"] == [
        {"key": "agent_revision_limit", "stored": 99, "applied": 3, "reason": "above_max"}]
    [clamped] = _events(captured_audit, run["id"], "run.limit_clamped")
    assert clamped["detail"] == {"settings_clamped": resolution["settings_clamped"]}
    # the service chose it, not the analyst, and the case's readers see it
    assert (clamped["actor"], clamped["entity_type"], clamped["entity_id"],
            clamped["case_id"]) == ("svc", "run", run["id"], "case-1")
    actions = [e["action"] for e in captured_audit if e["run_id"] == run["id"]]
    assert actions.index("run.started") < actions.index("run.limit_clamped")
    # the worker read the clamped value, so it recorded nothing more
    assert len(_events(captured_audit, run["id"], "run.limit_clamped")) == 1


def test_an_in_range_snapshot_is_stored_unchanged_and_records_nothing(
        wired, analyst_headers, captured_audit, monkeypatch):
    with TestClient(orch.app) as c:
        run = _create(c, analyst_headers, monkeypatch)
    resolution = _resolution(run["id"])
    # the partial snapshot these tests use gains no keys
    assert resolution["settings"] == RESOLVED_TEMPLATE["settings"]
    assert "settings_clamped" not in resolution
    assert _events(captured_audit, run["id"], "run.limit_clamped") == []
    with orch.SessionLocal() as db:
        assert db.get(Run, run["id"]).audit_contract == auditcheck.AUDIT_CONTRACT == 2


# `True` is not among them: the settings save stores it as 1, and a run reads it
# as the save would have (test_stored_value_coercion)
@pytest.mark.parametrize("stored, kind", [
    ("abc", "string"), (None, "null"), ([3], "array"), ({"n": 3}, "object")])
def test_a_garbage_value_falls_back_to_the_default_and_says_so(
        wired, analyst_headers, captured_audit, monkeypatch, stored, kind):
    with TestClient(orch.app) as c:
        run = _create(c, analyst_headers, monkeypatch, agent_revision_limit=stored,
                      rag_top_k=stored)
    resolution = _resolution(run["id"])
    assert resolution["settings"]["agent_revision_limit"] == 1
    assert resolution["settings"]["rag_top_k"] == 6
    reason = "no_value" if stored is None else "not_a_number"
    # what was stored is named by its type only, never copied onto the trail
    assert resolution["settings_clamped"] == [
        {"key": "agent_revision_limit", "stored": None, "stored_type": kind, "applied": 1,
         "reason": reason},
        {"key": "rag_top_k", "stored": None, "stored_type": kind, "applied": 6,
         "reason": reason}]
    assert len(_events(captured_audit, run["id"], "run.limit_clamped")) == 1


def test_rag_top_k_zero_still_means_six(wired, analyst_headers, captured_audit, monkeypatch):
    """`int(x or 6)` has always read 0 as unset. Clamped to the floor of 1, a
    stored 0 would have grounded every section on one passage per document."""
    asked: list[int] = []

    def retrieve(ids, query, k, mode="embedding"):
        asked.append(k)
        return {"results": [], "query_embedded": True}

    monkeypatch.setattr(resolver, "retrieve_chunks", retrieve)
    with TestClient(orch.app) as c:
        run = _create(c, analyst_headers, monkeypatch, rag_top_k=0, rag_mode="keyword")
        worker.drain()
    resolution = _resolution(run["id"])
    assert resolution["settings"]["rag_top_k"] == 6
    assert resolution["settings_clamped"] == [
        {"key": "rag_top_k", "stored": 0, "applied": 6, "reason": "below_min"}]
    # keyword mode reads as the built-in ranking and calls no retrieval (D-19)
    assert asked == []
    for falsy in (0, False, "", None, 0.0):
        snapshot, _ = limits.clamp_run_settings({"rag_top_k": falsy})
        assert snapshot["rag_top_k"] == 6, falsy
    # above the document service's own ceiling of 50, a value had every section
    # silently fall back to full text; it is now the ceiling
    snapshot, clamped = limits.clamp_run_settings({"rag_top_k": 80})
    assert snapshot["rag_top_k"] == 50 and clamped[0]["reason"] == "above_max"


# ------------------------------------------------------- runs created before
def _legacy(run_id: str, value) -> None:
    """A run as one created before the snapshot clamp left it: its settings
    as the unchecked bundle import stored them."""
    with orch.SessionLocal() as db:
        run = db.get(Run, run_id)
        resolution = copy.deepcopy(run.resolution)
        resolution["settings"]["agent_revision_limit"] = value
        run.resolution = resolution
        run.audit_contract = 1
        db.commit()


def _always_short(payload):
    return {"passed": False, "omissions": ["the debt service cover ratio"], "flags": [],
            "notes": "", "model": "mock-cam-composer-v1", "usage": {}}


def _redrafts(run_id: str) -> dict[str, int]:
    with orch.SessionLocal() as db:
        jobs = db.scalars(select(SectionJob).where(SectionJob.run_id == run_id,
                                                   SectionJob.kind == "initial",
                                                   SectionJob.status == "complete")).all()
        return {j.section_code: sum(1 for t in (j.agent_trace or [])
                                    if t.get("agent") == "summarisation:revision"
                                    and t.get("trigger") == "materiality")
                for j in jobs}


def test_the_worker_clamps_a_legacy_snapshot(wired, analyst_headers, monkeypatch):
    monkeypatch.setattr(resolver, "genai_materiality", _always_short)
    with TestClient(orch.app) as c:
        run = _create(c, analyst_headers, monkeypatch)
        _legacy(run["id"], 99)
        worker.drain()
    # at most three redrafts for the check, not ninety-nine
    redrafts = _redrafts(run["id"])
    assert redrafts and set(redrafts.values()) == {3}, redrafts


def test_a_legacy_run_clamp_is_recorded_once(wired, analyst_headers, captured_audit,
                                             monkeypatch):
    monkeypatch.setattr(resolver, "genai_materiality", _always_short)
    with TestClient(orch.app) as c:
        run = _create(c, analyst_headers, monkeypatch)
        _legacy(run["id"], 99)
        worker.drain()
    assert len(_redrafts(run["id"])) == 2  # two sections each read the limit
    [clamped] = _events(captured_audit, run["id"], "run.limit_clamped")
    assert clamped["detail"] == {
        "settings_clamped": [{"key": "agent_revision_limit", "stored": 99, "applied": 3,
                              "reason": "above_max"}],
        "legacy": True}
    assert (clamped["actor"], clamped["case_id"]) == ("svc", "case-1")


def test_a_legacy_value_that_is_not_a_number_no_longer_fails_the_section(
        wired, analyst_headers, monkeypatch):
    """`int("abc")` raised, so every section of such a run failed. It runs on
    the default instead, and says so."""
    monkeypatch.setattr(resolver, "genai_materiality", _always_short)
    with TestClient(orch.app) as c:
        run = _create(c, analyst_headers, monkeypatch)
        _legacy(run["id"], "abc")
        worker.drain()
    assert set(_redrafts(run["id"]).values()) == {1}


# ------------------------------------------------------- the live levers
@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(worker, "_ACTIVE_TTL_SECONDS", -1.0)
    monkeypatch.setattr(worker, "_live_clamps_seen", set())
    monkeypatch.setattr(worker, "_live_clamps_due", [])
    monkeypatch.setattr(worker, "settings", types.SimpleNamespace(
        max_concurrent_runs=4, worker_concurrency=2))
    worker._runs_cache["value"] = worker._active_cache["value"] = None
    yield
    worker._runs_cache["value"] = worker._active_cache["value"] = None


def test_max_concurrent_runs_has_a_ceiling_at_read(live, monkeypatch):
    stored = {}
    monkeypatch.setattr(worker.resolver, "fetch_settings", lambda: dict(stored))
    for value, read in ((1000, 64), (0, 1), (12, 12), (64, 64)):
        stored["max_concurrent_runs"] = value
        assert worker._max_concurrent_runs() == read, value
    stored.clear()
    assert worker._max_concurrent_runs() == 4  # the deployment's default


def test_a_live_clamp_is_recorded_once(live, captured_audit, monkeypatch):
    stored = {"max_concurrent_runs": 1000, "worker_concurrency": 100}
    monkeypatch.setattr(worker.resolver, "fetch_settings", lambda: dict(stored))
    monkeypatch.setattr(worker, "_pool_size", 4)

    def clamps():
        return [e["detail"] for e in captured_audit if e["action"] == "settings.limit_clamped"]

    read: list[int] = []

    # read under the claim lock, so it is sent only once the lock is released
    def claim():
        with worker._claim_lock:
            before = len(clamps())
            read.append(worker._max_concurrent_runs())
            assert len(clamps()) == before  # nothing is sent while the lock is held
        return None

    monkeypatch.setattr(worker, "_claim_next", claim)
    for _ in range(3):
        assert worker.process_next() is False
    assert read == [64, 64, 64]
    assert clamps() == [{"key": "max_concurrent_runs", "stored": 1000, "applied": 64,
                         "reason": "above_max"}]
    # the pool clamp of the concurrency lever, read outside any lock: 100 is
    # above its own row, which it is held to first
    for _ in range(3):
        assert worker._active_concurrency() == 4
    assert clamps()[1:] == [{"key": "worker_concurrency", "stored": 100, "applied": 4,
                             "reason": "above_max"}]
    # a new stored value is a new record; the old one again is not
    stored["max_concurrent_runs"] = 2000
    worker.process_next()
    stored["max_concurrent_runs"] = 1000
    worker.process_next()
    assert clamps()[2:] == [{"key": "max_concurrent_runs", "stored": 2000, "applied": 64,
                             "reason": "above_max"}]
    event = next(e for e in captured_audit if e["action"] == "settings.limit_clamped")
    assert (event["actor"], event["entity_type"], event["entity_id"], event["case_id"]) == (
        "svc", "settings", "global", None)
    # a value inside every bound records nothing, and neither does a lever that
    # could not be read
    captured_audit.clear()
    stored.update(max_concurrent_runs=8, worker_concurrency=3)
    worker.process_next()
    assert worker._active_concurrency() == 3 and read[-1] == 8
    monkeypatch.setattr(worker.resolver, "fetch_settings", lambda: {})
    worker.process_next()
    assert read[-1] == 4  # the deployment's default
    assert clamps() == []


# ------------------------------------------------------- the run's audit check (R9)
def _trail(*entries: tuple[str, dict]) -> list[dict]:
    """Events as the audit service serves them, each hashed as ingest hashes it."""
    events, prev = [], ""
    for seq, (action, detail) in enumerate(entries, 1):
        core = {"id": f"event-{seq}", "ts": "2026-11-06T11:00:00Z",
                "actor": "svc:orchestration", "actor_roles": ["service"], "action": action,
                "entity_type": "run_section" if action == "run.section_completed" else "run",
                "entity_id": "run-1", "case_id": "case-1", "run_id": "run-1",
                "cam_id": "cam-1" if action == "run.completed" else None,
                "correlation_id": "", "detail": detail}
        digest = audit_client.event_hash(prev, core)
        events.append({"seq": seq, **core, "prev_hash": prev, "hash": digest})
        prev = digest
    return events


CLAMPED = [{"key": "agent_revision_limit", "stored": 99, "applied": 3, "reason": "above_max"}]


def _checked(events, *, clamped=CLAMPED, contract=2, created=3600):
    ago = (NOW - timedelta(seconds=created)).replace(tzinfo=None)
    run = Run(id="run-1", case_id="case-1", template_key="corp-etb", created_by="analyst1",
              status="complete", cam_id="cam-1", audit_contract=contract, created_at=ago,
              finished_at=(NOW - timedelta(seconds=600)).replace(tzinfo=None),
              updated_at=(NOW - timedelta(seconds=600)).replace(tzinfo=None),
              resolution={"settings": {}, **({"settings_clamped": clamped} if clamped else {})})
    job = SectionJob(id="job-1", run_id="run-1", section_code="exec_summary", kind="initial",
                     status="complete", attempts=1, order_no=1,
                     finished_at=(NOW - timedelta(seconds=900)).replace(tzinfo=None),
                     updated_at=(NOW - timedelta(seconds=900)).replace(tzinfo=None))
    return auditcheck.assess(run, [job], events, now=NOW)


def _settled(*middle: tuple[str, dict]) -> list[dict]:
    return _trail(("run.started", {"sections": ["exec_summary"], "audit_contract": 2}),
                  *middle,
                  ("run.section_completed", {"section": "exec_summary", "job_id": "job-1"}),
                  ("run.completed", {"status": "complete"}))


def test_a_clamped_run_needs_exactly_one_limit_clamped_event():
    assert auditcheck.AUDIT_CONTRACT == 2
    one = ("run.limit_clamped", {"settings_clamped": CLAMPED})
    got = _checked(_settled(one))
    assert (got["state"], got["expected"], got["found"]) == ("complete", 4, 4)
    # none: missing once its grace has run, awaited while it has not
    got = _checked(_settled())
    assert (got["state"], got["expected"], got["found"]) == ("incomplete", 4, 3)
    assert got["missing"] == [{"rule": "R9", "job_id": None, "section": None, "kind": None,
                               "db_status": "complete", "expected_actions": ["run.limit_clamped"],
                               "since": iso((NOW - timedelta(seconds=3600)).replace(tzinfo=None))}]
    got = _checked(_settled(), created=10)
    assert [a["rule"] for a in got["awaiting"]] == ["R9"] and got["missing"] == []
    # two: the second disagrees with a run that was clamped once
    got = _checked(_settled(one, one))
    assert got["state"] == "incomplete"
    assert [(d["rule"], d["trail_action"], d["seq"]) for d in got["disagreements"]] == [
        ("R9", "run.limit_clamped", 3)]
    # and a run that was never clamped has none
    got = _checked(_settled(one), clamped=None)
    assert [(d["rule"], d["seq"]) for d in got["disagreements"]] == [("R9", 2)]
    assert _checked(_settled(), clamped=None)["state"] == "complete"


def test_r9_holds_only_runs_written_under_contract_two():
    legacy = ("run.limit_clamped", {"settings_clamped": CLAMPED, "legacy": True})
    # a run created before the snapshot clamp is read with its legacy clamps,
    # which no rule expects
    got = _checked(_settled(legacy), contract=1, clamped=None)
    assert (got["state"], got["expected"], got["found"], got["disagreements"]) == (
        "complete", 3, 3, [])
    # nor is a legacy clamp counted against a contract-two run's own
    got = _checked(_settled(("run.limit_clamped", {"settings_clamped": CLAMPED}), legacy))
    assert (got["state"], got["disagreements"]) == ("complete", [])


# ------------------------------------------------------- the connector ceiling
def test_the_connector_cap_bounds_a_prompts_own_ask(monkeypatch):
    """A prompt's per-query `max_items` (up to 20) replaced the platform's
    ceiling instead of being held under it."""
    sent: list[dict] = []

    class Endpoint:
        def __init__(self, timeout=None):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def post(self, url, json=None, headers=None):
            sent.append(json)
            return httpx.Response(200, json={"items": [
                {"text": f"report {i}", "source": "wire"} for i in range(20)]})

    monkeypatch.setattr(resolver.httpx, "Client", Endpoint)
    monkeypatch.setattr(resolver.settings, "connector_news_url", "http://connector.invalid/news")
    monkeypatch.setattr(resolver.settings, "connector_news_provider", "endpoint")
    monkeypatch.setattr(resolver.settings, "connector_max_items", 5)
    for asked, kept in ((20, 5), (3, 3), (None, 5)):
        docs = resolver.fetch_connector_context("news", "Acme Steel", "Steel", max_items=asked,
                                                query="Acme litigation")
        assert sent[-1]["max_items"] == kept and len(docs) == kept, asked
