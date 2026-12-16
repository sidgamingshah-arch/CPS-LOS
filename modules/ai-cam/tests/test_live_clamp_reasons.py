"""A live clamp says why (ADR-0046).

The worker holds two levers where it reads them: the run cap to its row, and
the concurrency to its row and then to the worker pool this deployment
started. Its records said only what was stored and what was applied, so a
reader could tell why only by comparing the two, and a concurrency of 12 the
settings save accepts, applied as 8 because the pool has 8 workers, read as
"above its maximum" of 64. Each record now carries its reason: the one the
row gives a value outside it, `below_min` or `above_max`, and `above_pool` for
a value inside its row that the pool lowered.
"""
from __future__ import annotations

import pytest

from cam.services.orchestration import worker
from tests.test_run_limits import live  # noqa: F401


def _clamps(captured: list[dict]) -> list[dict]:
    return [e["detail"] for e in captured if e["action"] == "settings.limit_clamped"]


@pytest.mark.parametrize("stored, applied, reason", [
    (12, 8, "above_pool"),     # inside 1 to 64, above the pool of 8
    (0, 1, "below_min"),
    (1000, 8, "above_max"),    # held to 64 first, then to the pool
], ids=["above_pool", "below_min", "above_max"])
def test_the_concurrency_clamp_records_why(stored, applied, reason, live, captured_audit,
                                           monkeypatch):
    monkeypatch.setattr(worker.resolver, "fetch_settings",
                        lambda: {"worker_concurrency": stored})
    monkeypatch.setattr(worker, "_pool_size", 8)
    for _ in range(3):
        assert worker._active_concurrency() == applied
    assert _clamps(captured_audit) == [
        {"key": "worker_concurrency", "stored": stored, "applied": applied, "reason": reason}]


def test_the_run_cap_clamp_records_why(live, captured_audit, monkeypatch):
    """The run cap has no pool: it takes its row's reason."""
    monkeypatch.setattr(worker.resolver, "fetch_settings", lambda: {"max_concurrent_runs": 999})
    for _ in range(3):
        assert worker._max_concurrent_runs() == 64
        worker._record_live_clamps()
    assert _clamps(captured_audit) == [
        {"key": "max_concurrent_runs", "stored": 999, "applied": 64, "reason": "above_max"}]


def test_each_record_is_told_apart_by_every_key_the_reason_included(live, captured_audit):
    for reason in ("above_max", "above_pool", "above_max"):
        worker._live_clamp("worker_concurrency", 64, 8, reason)
    worker._record_live_clamps()
    assert [d["reason"] for d in _clamps(captured_audit)] == ["above_max", "above_pool"]


def test_a_concurrency_inside_every_bound_records_nothing(live, captured_audit, monkeypatch):
    monkeypatch.setattr(worker.resolver, "fetch_settings", lambda: {"worker_concurrency": 8})
    monkeypatch.setattr(worker, "_pool_size", 8)
    assert worker._active_concurrency() == 8
    assert _clamps(captured_audit) == []
