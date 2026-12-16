"""A stored value is read where it is used the way the settings save reads it
(ADR-0046).

The save is lax: "2" is stored as 2, and a whole number takes a float only when
it is integral. The run's snapshot clamp and the live levers read strictly, so a
legacy "2" (which the save stores as 2, and the worker read as 2 before) ran as
the fallback 1, recorded as not a number, and a stored top-k "10" ran on 6.
The live levers were the other way about: "abc" fell back and 7.9 was cut to 7
with nothing recorded, where the snapshot records the same values. Each read
now coerces as the save does, then holds the number to its row, and records a
value it did not use as stored.
"""
from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import cam.services.orchestration.main as orch
from cam.common import limits
from cam.services.master_config.main import SettingsPatch
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.models import Run
from cam.services.tagging import main as tagging
from tests.test_orchestration import wired  # noqa: F401
from tests.test_run_limits import (_create, _events, _resolution, live,  # noqa: F401
                                   no_run_left_running)

# Values a stored setting can hold: what the save stores, and what an unchecked
# bundle import stored before the save's own model checked each key.
STORED = ["2", " 2 ", "+2", "2.0", "2.5", "1e1", "abc", "", True, False, 2.0, 2.5, 7.9,
          math.nan, math.inf, [3], {"n": 3}, "nan", "inf", 10**30, "0x10", "1_0", "-0", -0.0,
          "0.5", 0.5, "1.0", 5.0, "5", 99, "99", 0, -1, 64, 65, "64", "65"]


def _clamps(captured: list[dict]) -> list[dict]:
    return [e["detail"] for e in captured if e["action"] == "settings.limit_clamped"]


# ------------------------------------------------------- read as the save reads it
@pytest.mark.parametrize("key", sorted(limits.MASTER))
def test_a_stored_value_reads_as_the_settings_save_would_store_it(key):
    """Coerced exactly as `SettingsPatch` coerces, before any bound: what the
    save stores is what the reader uses, and what the save refuses for its type
    is not a number here either. Only the range is left to the clamp."""
    row = limits.MASTER[key]
    for value in STORED:
        number, reason = limits.coerced(row, value)
        try:
            saved = getattr(SettingsPatch.model_validate({key: value}), key)
        except ValidationError as error:
            refused = error.errors()[0]["type"]
            if refused in ("greater_than_equal", "less_than_equal"):
                assert reason is None, (key, value, reason)  # a number, out of range
            else:
                assert reason is not None, (key, value, number)
            continue
        assert reason is None and number == saved and type(number) is type(saved), (
            key, value, number, saved)
    assert limits.coerced(row, None) == (None, "no_value")


# ------------------------------------------------------- the run's snapshot
def test_a_numeric_string_runs_as_its_number_with_no_record():
    snapshot, clamped = limits.clamp_run_settings(
        {"agent_revision_limit": "2", "rag_top_k": "10", "rag_mode": "keyword"})
    # the run holds the number, so every reader of the snapshot reads one
    assert snapshot == {"agent_revision_limit": 2, "rag_top_k": 10, "rag_mode": "keyword"}
    assert clamped == []
    for stored, read in (("2.0", 2), (" 3 ", 3), (True, 1), (False, 0), (2.0, 2)):
        snapshot, clamped = limits.clamp_run_settings({"agent_revision_limit": stored})
        assert (snapshot["agent_revision_limit"], clamped) == (read, []), stored
        assert type(snapshot["agent_revision_limit"]) is int, stored


def test_a_value_that_does_not_read_as_a_number_falls_back_and_is_recorded():
    snapshot, clamped = limits.clamp_run_settings({"agent_revision_limit": "abc"})
    assert snapshot["agent_revision_limit"] == 1
    assert clamped == [{"key": "agent_revision_limit", "stored": None, "stored_type": "string",
                        "applied": 1, "reason": "not_a_number"}]


def test_a_fraction_for_a_whole_number_falls_back_as_the_save_refuses_it():
    for stored in ("2.5", 2.5):
        with pytest.raises(ValidationError):
            SettingsPatch.model_validate({"agent_revision_limit": stored})
    snapshot, clamped = limits.clamp_run_settings({"agent_revision_limit": "2.5"})
    assert snapshot["agent_revision_limit"] == 1
    assert clamped == [{"key": "agent_revision_limit", "stored": None, "stored_type": "string",
                        "applied": 1, "reason": "not_a_number"}]
    # a number that is not whole is named as one, and never cut to 2
    snapshot, clamped = limits.clamp_run_settings({"agent_revision_limit": 2.5})
    assert snapshot["agent_revision_limit"] == 1
    assert clamped == [{"key": "agent_revision_limit", "stored": 2.5, "applied": 1,
                        "reason": "not_a_whole_number"}]


def test_a_number_read_from_a_string_is_held_to_its_range_and_recorded():
    snapshot, clamped = limits.clamp_run_settings({"agent_revision_limit": "99", "rag_top_k": "0"})
    assert (snapshot["agent_revision_limit"], snapshot["rag_top_k"]) == (3, 6)
    assert clamped == [
        {"key": "agent_revision_limit", "stored": 99, "applied": 3, "reason": "above_max"},
        # a stored 0 for the top-k still means six, however it was stored
        {"key": "rag_top_k", "stored": 0, "applied": 6, "reason": "below_min"}]


def test_a_run_reads_its_stored_numbers_as_the_save_would_have_stored_them(
        wired, analyst_headers, captured_audit, monkeypatch):
    asked: list[int] = []

    def retrieve(ids, query, k, mode="embedding"):
        asked.append(k)
        return {"results": [], "query_embedded": True}

    monkeypatch.setattr(resolver, "retrieve_chunks", retrieve)
    with TestClient(orch.app) as c:
        run = _create(c, analyst_headers, monkeypatch, agent_revision_limit="2",
                      rag_top_k="2.0", rag_mode="keyword")
        worker.drain()
    resolution = _resolution(run["id"])
    assert (resolution["settings"]["agent_revision_limit"], resolution["settings"]["rag_top_k"]) \
        == (2, 2)
    assert "settings_clamped" not in resolution
    assert _events(captured_audit, run["id"], "run.limit_clamped") == []
    # "2.0" is read as the 2 the save stores, where int("2.0") failed every
    # section; keyword mode reads as the built-in ranking and calls no
    # retrieval (D-19)
    assert asked == []
    with orch.SessionLocal() as db:
        assert db.get(Run, run["id"]).status == "complete"


# ------------------------------------------------------- the worker's live levers
def test_a_lever_that_is_not_a_number_falls_back_and_is_recorded_once(
        live, captured_audit, monkeypatch):
    stored = {"max_concurrent_runs": "abc"}
    monkeypatch.setattr(worker.resolver, "fetch_settings", lambda: dict(stored))
    for _ in range(3):
        assert worker._max_concurrent_runs() == 4  # the deployment's default
        worker._record_live_clamps()
    assert _clamps(captured_audit) == [
        {"key": "max_concurrent_runs", "stored": None, "stored_type": "string", "applied": 4,
         "reason": "not_a_number"}]
    event = next(e for e in captured_audit if e["action"] == "settings.limit_clamped")
    assert (event["actor"], event["entity_type"], event["entity_id"], event["case_id"]) == (
        "svc", "settings", "global", None)


def test_a_fraction_of_a_lever_is_never_cut_to_a_whole_number(live, captured_audit, monkeypatch):
    stored = {"max_concurrent_runs": 7.9}
    monkeypatch.setattr(worker.resolver, "fetch_settings", lambda: dict(stored))
    for _ in range(2):
        assert worker._max_concurrent_runs() == 4
        worker._record_live_clamps()
    assert _clamps(captured_audit) == [
        {"key": "max_concurrent_runs", "stored": 7.9, "applied": 4,
         "reason": "not_a_whole_number"}]


def test_the_concurrency_lever_falls_back_the_same_way(live, captured_audit, monkeypatch):
    stored = {"worker_concurrency": [3]}
    monkeypatch.setattr(worker.resolver, "fetch_settings", lambda: dict(stored))
    monkeypatch.setattr(worker, "_pool_size", 4)
    for _ in range(2):
        assert worker._active_concurrency() == 2
    assert _clamps(captured_audit) == [
        {"key": "worker_concurrency", "stored": None, "stored_type": "array", "applied": 2,
         "reason": "not_a_number"}]


def test_a_lever_that_falls_back_records_what_the_pool_lets_it_use(
        live, captured_audit, monkeypatch):
    """The deployment's default is held to the pool as it is for an unset
    lever, so the record says the number the worker uses."""
    monkeypatch.setattr(worker.resolver, "fetch_settings", lambda: {"worker_concurrency": "x"})
    monkeypatch.setattr(worker.settings, "worker_concurrency", 6)
    monkeypatch.setattr(worker, "_pool_size", 3)
    assert worker._active_concurrency() == 3
    assert _clamps(captured_audit) == [
        {"key": "worker_concurrency", "stored": None, "stored_type": "string", "applied": 3,
         "reason": "not_a_number"}]


def test_a_lever_stored_as_a_numeric_string_is_its_number(live, captured_audit, monkeypatch):
    stored = {"max_concurrent_runs": "12", "worker_concurrency": "3.0"}
    monkeypatch.setattr(worker.resolver, "fetch_settings", lambda: dict(stored))
    monkeypatch.setattr(worker, "_pool_size", 8)
    assert worker._max_concurrent_runs() == 12
    assert worker._active_concurrency() == 3
    worker._record_live_clamps()
    assert _clamps(captured_audit) == []
    # out of its range it is held to the range, and recorded as the number it is
    stored["max_concurrent_runs"] = "1000"
    assert worker._max_concurrent_runs() == 64
    worker._record_live_clamps()
    assert _clamps(captured_audit) == [
        {"key": "max_concurrent_runs", "stored": 1000, "applied": 64, "reason": "above_max"}]


def test_an_unset_lever_uses_the_default_and_records_nothing(live, captured_audit, monkeypatch):
    monkeypatch.setattr(worker.resolver, "fetch_settings", lambda: {})
    monkeypatch.setattr(worker, "_pool_size", 4)
    assert worker._max_concurrent_runs() == 4
    assert worker._active_concurrency() == 2

    def unreachable():
        raise ConnectionError("master-config is down")

    # nor does a lever that could not be read
    monkeypatch.setattr(worker.resolver, "fetch_settings", unreachable)
    assert worker._max_concurrent_runs() == 4
    assert worker._active_concurrency() == 2
    worker._record_live_clamps()
    assert _clamps(captured_audit) == []


# ------------------------------------------------------- the tagging threshold
@pytest.fixture
def served(monkeypatch):
    """The settings master-config serves the tagging service, set per test."""
    body: dict = {}

    class Response:
        status_code = 200

        def json(self):
            return dict(body)

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, *args, **kwargs):
            return Response()

    monkeypatch.setattr(tagging, "gateway_client", lambda *a, **k: Client())
    monkeypatch.setattr(tagging, "raise_for_error", lambda *a, **k: None)
    monkeypatch.setattr(tagging, "_clamps_seen", set(), raising=False)
    return body


def test_a_threshold_above_its_range_is_clamped_and_recorded_once(served, captured_audit):
    served["tagging_confidence_threshold"] = 5.0
    for _ in range(2):
        assert tagging.fetch_threshold() == 1.0
    assert _clamps(captured_audit) == [
        {"key": "tagging_confidence_threshold", "stored": 5.0, "applied": 1.0,
         "reason": "above_max"}]
    event = next(e for e in captured_audit if e["action"] == "settings.limit_clamped")
    assert (event["actor"], event["entity_type"], event["entity_id"], event["case_id"]) == (
        "svc", "settings", "global", None)


def test_a_threshold_below_its_range_is_clamped_and_says_why(served, captured_audit):
    served["tagging_confidence_threshold"] = -0.5
    assert tagging.fetch_threshold() == 0.0
    assert _clamps(captured_audit) == [
        {"key": "tagging_confidence_threshold", "stored": -0.5, "applied": 0.0,
         "reason": "below_min"}]


def test_every_live_record_says_why_its_value_was_not_used():
    """A number held to its row is recorded with its reason, as a value that is
    not a number is and as the worker records its levers, so every record of
    the action has one shape. Records written before this release have no
    reason for a number held to its row; the Audit screen compares the two
    values for those."""
    row = limits.MASTER["max_concurrent_runs"]
    assert limits.live_record(row, "max_concurrent_runs", "1000", 64, "above_max") == {
        "key": "max_concurrent_runs", "stored": 1000, "applied": 64, "reason": "above_max"}
    assert limits.live_record(row, "max_concurrent_runs", 0, 1, "below_min") == {
        "key": "max_concurrent_runs", "stored": 0, "applied": 1, "reason": "below_min"}
    assert limits.live_record(row, "max_concurrent_runs", 7.9, 4, "not_a_whole_number") == {
        "key": "max_concurrent_runs", "stored": 7.9, "applied": 4,
        "reason": "not_a_whole_number"}


def test_a_threshold_that_is_not_a_number_falls_back_and_is_recorded_once(
        served, captured_audit):
    served["tagging_confidence_threshold"] = "abc"
    for _ in range(2):
        assert tagging.fetch_threshold() == tagging.DEFAULT_THRESHOLD == 0.55
    assert _clamps(captured_audit) == [
        {"key": "tagging_confidence_threshold", "stored": None, "stored_type": "string",
         "applied": 0.55, "reason": "not_a_number"}]


def test_a_threshold_read_as_the_save_reads_it_records_nothing(served, captured_audit):
    for stored, read in (("0.7", 0.7), (0.25, 0.25), (1, 1.0), (True, 1.0)):
        served["tagging_confidence_threshold"] = stored
        assert tagging.fetch_threshold() == read, stored
    # unset, it is the platform default
    served["tagging_confidence_threshold"] = None
    assert tagging.fetch_threshold() == 0.55
    served.clear()
    assert tagging.fetch_threshold() == 0.55
    assert _clamps(captured_audit) == []
