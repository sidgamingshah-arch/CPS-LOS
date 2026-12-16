"""Run.to_dict section shaping (FR-D06 regeneration).

A regeneration creates a second SectionJob with the same section_code; the run
view must collapse to one entry per section — the latest (regeneration) — so it
neither shows duplicate rows nor lets a poller match the stale original.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from cam.services.orchestration.models import Run, SectionJob


def _job(code, *, kind, status, updated_at, order_no=0, name=None):
    j = SectionJob(run_id="r1", section_code=code, name=name or code.title(),
                   order_no=order_no, kind=kind, status=status)
    j.updated_at = updated_at
    return j


def test_regeneration_collapses_to_single_latest_entry():
    run = Run(id="r1", case_id="c1", template_key="t", status="complete", created_by="analyst1")
    run.created_at = datetime(2026, 1, 1)
    t0 = datetime(2026, 1, 1, 10, 0, 0)
    initial = _job("exec", kind="initial", status="complete", updated_at=t0, order_no=0)
    regen = _job("exec", kind="regeneration", status="queued",
                 updated_at=t0 + timedelta(minutes=5), order_no=0)
    other = _job("risk", kind="initial", status="complete", updated_at=t0, order_no=1)
    reconcile = _job("_reconcile", kind="reconcile", status="complete", updated_at=t0, order_no=2)

    sections = run.to_dict([initial, regen, other, reconcile])["sections"]
    codes = [s["section_code"] for s in sections]

    assert codes == ["exec", "risk"]                       # one per code, order preserved, no reconcile
    exec_entry = next(s for s in sections if s["section_code"] == "exec")
    assert exec_entry["status"] == "queued"                 # the regeneration, not the stale complete


def test_regeneration_wins_tie_on_equal_timestamp():
    run = Run(id="r1", case_id="c1", template_key="t", status="complete", created_by="analyst1")
    run.created_at = datetime(2026, 1, 1)
    t0 = datetime(2026, 1, 1, 10, 0, 0)
    initial = _job("exec", kind="initial", status="complete", updated_at=t0)
    regen = _job("exec", kind="regeneration", status="running", updated_at=t0)  # same ts
    sections = run.to_dict([initial, regen])["sections"]
    assert len(sections) == 1 and sections[0]["status"] == "running"
