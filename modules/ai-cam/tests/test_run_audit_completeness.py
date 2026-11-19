"""A run's audit record, checked against what the run did (ADR-0045).

The run's own rows say what happened: which jobs settled, how, and how the run
ended. The trail says what was recorded. The check compares the two and answers
one of four states, so a lost event is found rather than assumed away:

  - `not_assessable` when the trail could not be read, or the run predates the
    events the check relies on. An unreadable trail never reads as complete.
  - `incomplete` when anything is missing or disagrees, even while the run is
    still going.
  - `in_progress` while the run is live or an expected event is still inside
    the time allowed for it.
  - `complete` otherwise.

Each event read is re-hashed against its own stored hash. That is not a
verification of the chain, and nothing here says it is.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.audit.main as audit_main
import cam.services.orchestration.main as orch
from cam.common import audit as audit_client
from cam.common.config import get_settings
from cam.common.db import iso
from cam.common.security import decode_token
from cam.services.audit.models import AuditEvent
from cam.services.orchestration import auditcheck, trail
from cam.services.orchestration.models import Run, SectionJob
from tests.conftest import make_service_headers, make_user_headers
from tests.test_orchestration import _create_run, wired  # noqa: F401

NOW = datetime(2026, 11, 6, 12, 0, 0, tzinfo=timezone.utc)
AUDITOR = make_user_headers("auditor1", ["auditor"])
KEYS = {"run_id", "state", "reason", "run_status", "stalled", "expected", "found", "missing",
        "awaiting", "disagreements", "checked_at", "grace_seconds"}
BLOCKED = ("blocked: this run cannot progress. Unmet dependencies: exec_summary. The "
           "dependency graph on this run is snapshotted and cannot be repaired by retrying "
           "— fix the template's depends_on and generate again.")
DELIVERY = ["run.section_regenerated", "run.delivery_failed"]

# Each job kind's settlement, by how its job ended.
SETTLES = {("initial", "complete"): "run.section_completed",
           ("initial", "failed"): "run.section_failed",
           ("regeneration", "complete"): "run.section_completed",
           ("regeneration", "failed"): "run.section_failed",
           ("policy", "complete"): "run.policy_assessed",
           ("policy", "failed"): "run.policy_failed",
           ("deviation", "complete"): "run.deviations_checked",
           ("deviation", "failed"): "run.deviations_failed",
           ("reconcile", "complete"): "run.reconciled",
           ("reconcile", "failed"): "run.reconcile_failed"}


def ago(seconds: float) -> datetime:
    """A moment before NOW, naive, as SQLite hands timestamps back."""
    return (NOW - timedelta(seconds=seconds)).replace(tzinfo=None)


def _run(status: str = "complete", *, cam_id: str | None = "cam-1", contract: int | None = 1,
         settled: float = 1800) -> Run:
    live = status in ("queued", "running")
    return Run(id="run-1", case_id="case-1", template_key="corp-etb", created_by="analyst1",
               status=status, cam_id=cam_id, audit_contract=contract, created_at=ago(3600),
               finished_at=None if live else ago(settled), updated_at=ago(settled),
               resolution={})


def _job(code: str, kind: str = "initial", status: str = "complete", *,
         finished: float = 1900, error: str | None = None) -> SectionJob:
    ended = status in ("complete", "failed")
    return SectionJob(id=f"job-{kind}-{code}", run_id="run-1", section_code=code, kind=kind,
                      status=status, attempts=0 if status in ("queued", "skipped") else 1,
                      error=error, finished_at=ago(finished) if ended else None,
                      updated_at=ago(finished))


class Trail:
    """Events as the audit service serves them: numbered, and each hashed over
    its own core fields exactly the way ingest hashes it."""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self._prev = ""

    def add(self, action: str, *, entity_type: str = "run", entity_id: str = "run-1",
            cam_id: str | None = None, **detail) -> dict:
        seq = len(self.events) + 1
        core = {"id": f"event-{seq}", "ts": "2026-11-06T11:00:00Z",
                "actor": "svc:orchestration", "actor_roles": ["service"], "action": action,
                "entity_type": entity_type, "entity_id": entity_id, "case_id": "case-1",
                "run_id": "run-1", "cam_id": cam_id, "correlation_id": "", "detail": detail}
        digest = hashlib.sha256((self._prev + json.dumps(
            core, sort_keys=True, separators=(",", ":"), ensure_ascii=False)).encode()).hexdigest()
        event = {"seq": seq, **core, "prev_hash": self._prev, "hash": digest}
        self.events.append(event)
        self._prev = digest
        return event

    def settle(self, job: SectionJob, cam_id: str | None) -> None:
        if (job.error or "").startswith("blocked:"):
            self.add("run.blocked", queued=[job.section_code], unmet=[], job_ids=[job.id])
            return
        section = "run_section" if job.kind in ("initial", "regeneration") else "run"
        self.add(SETTLES[(job.kind, job.status)], entity_type=section,
                 entity_id=f"run-1:{job.section_code}" if section == "run_section" else "run-1",
                 section=job.section_code, job_id=job.id)
        if job.kind == "regeneration" and job.status == "complete":
            self.add("run.section_regenerated", entity_type="run_section",
                     entity_id=f"run-1:{job.section_code}", cam_id=cam_id,
                     section=job.section_code, late_join=False, job_id=job.id)


def _names(event: dict, job_id: str) -> bool:
    detail = event["detail"]
    return detail.get("job_id") == job_id or job_id in (detail.get("job_ids") or [])


def _recorded(run: Run, jobs: list[SectionJob], *, drop=lambda e: False) -> Trail:
    """The trail a run like this one writes when nothing is lost."""
    t = Trail()
    t.add("run.started", sections=sorted({j.section_code for j in jobs
                                          if j.kind in ("initial", "policy")}),
          audit_contract=1)
    for job in jobs:
        if job.kind == "regeneration":
            # the person's request, written when the job was made
            t.add("run.regeneration_requested", entity_type="run_section",
                  entity_id=f"run-1:{job.section_code}", cam_id=run.cam_id,
                  section=job.section_code, job_ids=[job.id])
        if job.status in ("complete", "failed"):
            t.settle(job, run.cam_id)
    if run.status in ("complete", "partial", "failed"):
        t.add("run.completed", cam_id=run.cam_id, status=run.status)
    elif run.status == "cancelled":
        t.add("run.cancelled", sections_not_started=1)
    t.events = [e for e in t.events if not drop(e)]
    return t


def _assess(run, jobs, events, now=NOW, **kwargs) -> dict:
    return auditcheck.assess(run, jobs, events, now=now, **kwargs)


def _two_sections(**kw) -> list[SectionJob]:
    return [_job("exec_summary", **kw), _job("financial_analysis", **kw)]


# ================================================================ the rules
def test_a_clean_run_is_complete_and_a_skipped_section_expects_nothing():
    run = _run()
    jobs = [*_two_sections(), _job("project_review", status="skipped")]
    got = _assess(run, jobs, _recorded(run, jobs).events)
    assert set(got) == KEYS
    assert (got["run_id"], got["state"], got["reason"], got["run_status"]) == (
        "run-1", "complete", None, "complete")
    # the run's start, two settlements and the run's end: nothing for the skip
    assert (got["expected"], got["found"]) == (4, 4)
    assert got["missing"] == got["awaiting"] == got["disagreements"] == []
    assert got["stalled"] is False
    assert got["checked_at"] == "2026-11-06T12:00:00Z"
    assert got["grace_seconds"] == {"settlement": 30, "run_end": 60, "delivery": 300}


@pytest.mark.parametrize("kind, status, action", [
    *[(k, s, a) for (k, s), a in SETTLES.items()],
    ("blocked", "failed", "run.blocked")])
def test_each_lost_settlement_event_is_reported(kind, status, action):
    blocked = kind == "blocked"
    job = _job("subject_section", kind="initial" if blocked else kind, status=status,
               error=BLOCKED if blocked else ("model endpoint timed out" if status == "failed"
                                              else None))
    run = _run("partial")
    jobs = [_job("exec_summary"), job]
    events = _recorded(run, jobs, drop=lambda e: e["action"] == action and _names(e, job.id))
    got = _assess(run, jobs, events.events)
    assert got["state"] == "incomplete"
    assert got["missing"] == [{"rule": "R2", "job_id": job.id, "section": "subject_section",
                               "kind": job.kind, "db_status": status,
                               "expected_actions": [action], "since": iso(job.finished_at)}]
    assert got["awaiting"] == got["disagreements"] == []
    assert got["found"] == got["expected"] - 1


def test_the_latest_event_wins_after_a_retry():
    """A failure, then the analyst's retry, then the section drafted: the
    failure was true when it was written and is not the job's last word."""
    run = _run()
    retried = _job("financial_analysis")
    jobs = [_job("exec_summary"), retried]
    t = Trail()
    t.add("run.started", sections=["exec_summary", "financial_analysis"], audit_contract=1)
    t.add("run.section_completed", entity_type="run_section", section="exec_summary",
          job_id="job-initial-exec_summary")
    t.add("run.section_failed", entity_type="run_section", section="financial_analysis",
          job_id=retried.id, error="model endpoint timed out after 4 attempts")
    t.add("run.completed", cam_id="cam-1", status="partial")
    t.add("run.section_retried", entity_type="run_section", section="financial_analysis",
          job_ids=[retried.id])
    t.add("run.section_completed", entity_type="run_section", section="financial_analysis",
          job_id=retried.id)
    # it joined a memo that was already delivered, and reached it
    t.add("run.section_regenerated", entity_type="run_section", cam_id="cam-1",
          section="financial_analysis", late_join=True, job_id=retried.id)
    t.add("run.completed", cam_id="cam-1", status="complete", resettled=True)
    got = _assess(run, jobs, t.events)
    assert got["state"] == "complete", got

    # failed again after the retry: the event for the SECOND failure is what
    # the trail must hold, and the first one does not stand in for it
    again = _job("financial_analysis", status="failed", error="model endpoint timed out")
    t = Trail()
    t.add("run.started", sections=["exec_summary", "financial_analysis"], audit_contract=1)
    t.add("run.section_completed", entity_type="run_section", section="exec_summary",
          job_id="job-initial-exec_summary")
    t.add("run.section_failed", entity_type="run_section", section="financial_analysis",
          job_id=again.id, error="model endpoint timed out")
    t.add("run.completed", cam_id="cam-1", status="partial")
    t.add("run.section_retried", entity_type="run_section", section="financial_analysis",
          job_ids=[again.id])
    t.add("run.completed", cam_id="cam-1", status="partial", resettled=True)
    got = _assess(_run("partial"), [_job("exec_summary"), again], t.events)
    assert got["state"] == "incomplete"
    assert [(m["rule"], m["job_id"], m["expected_actions"]) for m in got["missing"]] == [
        ("R2", again.id, ["run.section_failed"])]


def test_a_trail_that_contradicts_the_database_is_a_disagreement():
    run = _run("partial")
    job = _job("financial_analysis", status="failed", error="model endpoint timed out")
    jobs = [_job("exec_summary"), job]
    t = _recorded(run, jobs, drop=lambda e: e["action"] == "run.section_failed")
    wrong = t.add("run.section_completed", entity_type="run_section",
                  section="financial_analysis", job_id=job.id)
    got = _assess(run, jobs, t.events)
    assert got["state"] == "incomplete"
    assert got["disagreements"] == [{"rule": "R2", "job_id": job.id, "db_status": "failed",
                                     "trail_action": "run.section_completed",
                                     "seq": wrong["seq"]}]
    assert got["missing"] == []


def test_a_lost_or_stale_run_end_is_reported():
    run = _run()
    jobs = _two_sections()
    end = {"rule": "R3", "job_id": None, "section": None, "kind": None, "db_status": "complete",
           "expected_actions": ["run.completed"], "since": iso(run.updated_at)}
    no_end = lambda e: e["action"] == "run.completed"  # noqa: E731

    lost = _assess(run, jobs, _recorded(run, jobs, drop=no_end).events)
    assert (lost["state"], lost["missing"]) == ("incomplete", [end])

    # the trail's last run end still says "partial"; the run went on to complete
    stale = _recorded(run, jobs, drop=no_end)
    stale.add("run.completed", cam_id="cam-1", status="partial")
    got = _assess(run, jobs, stale.events)
    assert (got["state"], got["missing"]) == ("incomplete", [end])

    # a run that delivered a memo has a run end that names it
    nameless = _recorded(run, jobs, drop=no_end)
    nameless.add("run.completed", status="complete")
    got = _assess(run, jobs, nameless.events)
    assert (got["state"], got["missing"]) == ("incomplete", [end])


def test_a_cancelled_run_expects_run_cancelled_only():
    run = _run("cancelled", cam_id=None)
    jobs = [_job("exec_summary"), _job("financial_analysis", status="skipped")]
    assert _assess(run, jobs, _recorded(run, jobs).events)["state"] == "complete"

    got = _assess(run, jobs, _recorded(
        run, jobs, drop=lambda e: e["action"] == "run.cancelled").events)
    assert got["state"] == "incomplete"
    assert got["missing"] == [{"rule": "R3", "job_id": None, "section": None, "kind": None,
                               "db_status": "cancelled", "expected_actions": ["run.cancelled"],
                               "since": iso(run.updated_at)}]

    # a cancel on the trail for a run its rows say finished: one of the two is wrong
    done = _run()
    jobs = _two_sections()
    t = _recorded(done, jobs)
    cancel = t.add("run.cancelled", sections_not_started=1)
    got = _assess(done, jobs, t.events)
    assert got["state"] == "incomplete"
    assert got["disagreements"] == [{"rule": "R3", "job_id": None, "db_status": "complete",
                                     "trail_action": "run.cancelled", "seq": cancel["seq"]}]


def test_inside_the_grace_window_an_event_is_awaited_not_missing():
    # a settlement is awaited for 30 s after its job finished
    run = _run("running", cam_id=None)
    job = _job("exec_summary", finished=10)
    jobs = [job, _job("financial_analysis", status="running")]
    t = _recorded(run, jobs, drop=lambda e: e["action"] == "run.section_completed")
    got = _assess(run, jobs, t.events)
    assert got["state"] == "in_progress"
    assert [(a["rule"], a["job_id"]) for a in got["awaiting"]] == [("R2", job.id)]
    assert got["missing"] == []
    later = _assess(run, jobs, t.events, now=NOW + timedelta(seconds=25))
    assert later["state"] == "incomplete"
    assert [(m["rule"], m["job_id"]) for m in later["missing"]] == [("R2", job.id)]

    # the run's end is awaited for 60 s after it settled
    settled = _run(settled=50)
    jobs = [_job("exec_summary", finished=55), _job("financial_analysis", finished=52)]
    t = _recorded(settled, jobs, drop=lambda e: e["action"] == "run.completed")
    got = _assess(settled, jobs, t.events)
    assert (got["state"], [a["rule"] for a in got["awaiting"]]) == ("in_progress", ["R3"])
    later = _assess(settled, jobs, t.events, now=NOW + timedelta(seconds=11))
    assert (later["state"], [m["rule"] for m in later["missing"]]) == ("incomplete", ["R3"])

    # a regenerated section has 300 s to reach the memo: a fetch and a push,
    # each on the 120 s client
    regen = _job("financial_analysis", kind="regeneration", finished=200)
    jobs = [*_two_sections(), regen]
    t = _recorded(_run(), jobs, drop=lambda e: e["action"] == "run.section_regenerated")
    item = {"rule": "R4", "job_id": regen.id, "section": "financial_analysis",
            "kind": "regeneration", "db_status": "complete", "expected_actions": DELIVERY,
            "since": iso(regen.finished_at)}
    got = _assess(_run(), jobs, t.events)
    assert (got["state"], got["awaiting"], got["missing"]) == ("in_progress", [item], [])
    later = _assess(_run(), jobs, t.events, now=NOW + timedelta(seconds=101))
    assert (later["state"], later["awaiting"], later["missing"]) == ("incomplete", [], [item])


def test_a_present_event_is_found_inside_its_grace():
    """Grace is for an event not there yet. One that is there is found at once,
    so a run checked the moment it settles reads complete, not in progress."""
    run = _run(settled=1)
    jobs = [_job("exec_summary", finished=3), _job("financial_analysis", finished=2)]
    got = _assess(run, jobs, _recorded(run, jobs).events)
    assert (got["state"], got["awaiting"]) == ("complete", [])
    assert got["expected"] == got["found"] == 4


def test_a_provable_gap_in_a_running_run_is_incomplete():
    """A run still going can already be shown to have lost an event: one of its
    jobs settled five minutes ago and the trail has nothing for it."""
    run = _run("running", cam_id=None)
    jobs = [_job("exec_summary", finished=300), _job("financial_analysis", status="running")]
    got = _assess(run, jobs, _recorded(
        run, jobs, drop=lambda e: e["action"] == "run.section_completed").events)
    assert (got["state"], got["run_status"]) == ("incomplete", "running")


def test_a_run_that_never_settled_is_flagged_stalled():
    run = _run("running", cam_id=None)
    jobs = [_job("exec_summary", finished=950), _job("financial_analysis", finished=901)]
    got = _assess(run, jobs, _recorded(run, jobs).events)
    assert (got["state"], got["stalled"]) == ("in_progress", True)
    recent = [_job("exec_summary", finished=950), _job("financial_analysis", finished=600)]
    assert _assess(run, recent, _recorded(run, recent).events)["stalled"] is False
    pending = [_job("exec_summary", finished=950), _job("financial_analysis", status="queued")]
    assert _assess(run, pending, _recorded(run, pending).events)["stalled"] is False


def test_a_run_from_before_the_contract_is_not_assessable():
    """Without the marker a lost `run.started` would read as an old run, so the
    marker is a column, and NULL is the only thing that reads as old."""
    run = _run(contract=None)
    jobs = _two_sections()
    for events in (_recorded(run, jobs).events, [], None):
        got = _assess(run, jobs, events)
        assert (got["state"], got["reason"]) == ("not_assessable", "predates_audit_contract")
        assert got["missing"] == got["awaiting"] == got["disagreements"] == []
        assert (got["expected"], got["found"]) == (0, 0)


def test_an_unreadable_trail_is_never_complete():
    run = _run()
    jobs = _two_sections()
    got = _assess(run, jobs, None)
    assert (got["state"], got["reason"]) == ("not_assessable", "trail_unreadable")
    got = _assess(run, jobs, None, reason="trail_too_large")
    assert (got["state"], got["reason"]) == ("not_assessable", "trail_too_large")
    # a trail that could not be read whole is not judged on the part that was
    got = _assess(run, jobs, _recorded(run, jobs).events, reason="trail_unreadable")
    assert (got["state"], got["missing"], got["found"]) == ("not_assessable", [], 0)


def test_an_altered_event_fails_its_own_hash():
    run = _run()
    jobs = _two_sections()
    t = _recorded(run, jobs)
    event = next(e for e in t.events if e["action"] == "run.section_completed")
    event["detail"]["tokens_out"] = 9999          # changed after it was hashed
    got = _assess(run, jobs, t.events)
    assert got["state"] == "incomplete"
    assert got["disagreements"] == [{"rule": "event_hash_mismatch",
                                     "job_id": event["detail"]["job_id"], "db_status": None,
                                     "trail_action": "run.section_completed",
                                     "seq": event["seq"]}]
    # an event that does not match its own hash is not evidence of anything,
    # so the settlement it claims is unrecorded
    assert [(m["rule"], m["job_id"]) for m in got["missing"]] == [
        ("R2", event["detail"]["job_id"])]


def test_an_event_naming_a_job_the_run_lacks_is_a_disagreement():
    run = _run()
    jobs = _two_sections()
    t = _recorded(run, jobs)
    forged = t.add("run.section_completed", entity_type="run_section",
                   section="exec_summary", job_id="job-from-another-run")
    got = _assess(run, jobs, t.events)
    assert got["state"] == "incomplete"
    assert got["disagreements"] == [{"rule": "unknown_job", "job_id": "job-from-another-run",
                                     "db_status": None, "trail_action": "run.section_completed",
                                     "seq": forged["seq"]}]


def test_run_started_naming_other_sections_than_the_run_is_a_disagreement():
    run = _run()
    jobs = [*_two_sections(), _job("project_review", status="skipped")]
    t = _recorded(run, jobs, drop=lambda e: e["action"] == "run.started")
    started = t.add("run.started", sections=["exec_summary", "financial_analysis"],
                    audit_contract=1)
    got = _assess(run, jobs, t.events)
    assert got["state"] == "incomplete"
    assert got["disagreements"] == [{"rule": "R5", "job_id": None, "db_status": None,
                                     "trail_action": "run.started", "seq": started["seq"]}]


def test_a_lost_run_start_is_reported():
    run = _run()
    jobs = _two_sections()
    got = _assess(run, jobs, _recorded(
        run, jobs, drop=lambda e: e["action"] == "run.started").events)
    assert got["missing"] == [{"rule": "R1", "job_id": None, "section": None, "kind": None,
                               "db_status": "complete", "expected_actions": ["run.started"],
                               "since": iso(run.created_at)}]


def test_duplicate_blocked_events_are_tolerated():
    """The blocked-run sweep's lock is local to one process, so two orchestration
    processes can both fail the same run and both say so."""
    run = _run("failed", cam_id=None)
    jobs = [_job("exec_summary", status="failed", error=BLOCKED),
            _job("financial_analysis", status="failed", error=BLOCKED)]
    t = Trail()
    t.add("run.started", sections=["exec_summary", "financial_analysis"], audit_contract=1)
    for _process in range(2):
        t.add("run.blocked", queued=["exec_summary", "financial_analysis"],
              unmet=["exec_summary", "financial_analysis"], job_ids=[j.id for j in jobs])
    t.add("run.completed", status="failed")
    t.add("run.completed", status="failed")
    got = _assess(run, jobs, t.events)
    assert (got["state"], got["disagreements"], got["missing"]) == ("complete", [], [])


def test_a_regenerated_section_must_reach_the_memo():
    run = _run()
    regen = _job("financial_analysis", kind="regeneration", finished=1000)
    jobs = [*_two_sections(), regen]
    assert _assess(run, jobs, _recorded(run, jobs).events)["state"] == "complete"

    no_delivery = lambda e: e["action"] == "run.section_regenerated"  # noqa: E731
    # a push that failed is an outcome on the record, not a gap in it
    failed_push = _recorded(run, jobs, drop=no_delivery)
    failed_push.add("run.delivery_failed", entity_type="run_section",
                    entity_id="run-1:financial_analysis", cam_id="cam-1",
                    section="financial_analysis", job_id=regen.id, kind="regeneration",
                    cause="exception", claims=1, error_type="ApiError", late_join=False)
    assert _assess(run, jobs, failed_push.events)["state"] == "complete"

    lost = _recorded(run, jobs, drop=no_delivery)
    got = _assess(run, jobs, lost.events)
    assert got["missing"] == [{"rule": "R4", "job_id": regen.id, "section": "financial_analysis",
                               "kind": "regeneration", "db_status": "complete",
                               "expected_actions": DELIVERY, "since": iso(regen.finished_at)}]


def test_a_section_that_joined_a_delivered_memo_late_must_reach_it():
    run = _run()
    late = _job("financial_analysis", finished=1000)
    jobs = [_job("exec_summary"), late]
    t = Trail()
    t.add("run.started", sections=["exec_summary", "financial_analysis"], audit_contract=1)
    t.add("run.section_completed", entity_type="run_section", section="exec_summary",
          job_id="job-initial-exec_summary")
    t.add("run.section_failed", entity_type="run_section", section="financial_analysis",
          job_id=late.id, error="model endpoint timed out")
    t.add("run.completed", cam_id="cam-1", status="partial")
    t.add("run.section_retried", entity_type="run_section", section="financial_analysis",
          job_ids=[late.id])
    t.add("run.section_completed", entity_type="run_section", section="financial_analysis",
          job_id=late.id)
    t.add("run.completed", cam_id="cam-1", status="complete", resettled=True)
    got = _assess(run, jobs, t.events)
    assert [(m["rule"], m["job_id"], m["expected_actions"]) for m in got["missing"]] == [
        ("R4", late.id, DELIVERY)]
    t.add("run.section_regenerated", entity_type="run_section", cam_id="cam-1",
          section="financial_analysis", late_join=True, job_id=late.id)
    assert _assess(run, jobs, t.events)["state"] == "complete"


def test_core_fields_match_the_audit_model():
    event = AuditEvent(id="e", ts=NOW, actor="a", actor_roles=[], action="run.started",
                       entity_type="run", entity_id="r", detail={})
    assert list(event.core_fields()) == list(audit_client.CORE_FIELDS)


def test_the_check_rehashes_exactly_as_ingest_hashes():
    """One definition of the hash, used by ingest, by verify-chain and by the
    check. The audit service keeps `_canonical` as the name its export test
    imports."""
    assert audit_main._canonical is audit_client.canonical
    with TestClient(audit_main.app) as c:
        c.post("/api/audit/events", headers=make_service_headers("orchestration"), json={
            "action": "run.started", "entity_type": "run", "entity_id": "run-rehash",
            "run_id": "run-rehash", "detail": {"sections": ["a"], "ünïcode": "✓"}}
               ).raise_for_status()
        (served,) = c.get("/api/audit/events?run_id=run-rehash", headers=AUDITOR).json()["events"]
    core = {k: served[k] for k in audit_client.CORE_FIELDS}
    assert audit_client.event_hash(served["prev_hash"], core) == served["hash"]


# ================================================================ the route
@pytest.fixture(autouse=True)
def no_run_left_running():
    """A run created here and not finished would hold an admission slot, and its
    queued jobs would be drafted by a later test's drain."""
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


@pytest.fixture
def audit_service(monkeypatch):
    """The trail reader pointed at the real audit service, in process."""
    monkeypatch.setattr(trail, "gateway_client",
                        lambda settings, timeout=None: TestClient(audit_main.app))


def _replay(captured: list[dict], run_id: str, *, drop=lambda e: False) -> None:
    """Write the events a run emitted into the audit service, as emit would."""
    svc = make_service_headers("orchestration")
    with TestClient(audit_main.app) as c:
        for e in captured:
            if e["run_id"] != run_id or drop(e):
                continue
            body = {k: e[k] for k in ("action", "entity_type", "entity_id", "case_id",
                                      "run_id", "cam_id", "detail")}
            body["actor"] = "svc:orchestration" if e["actor"] == "svc" else e["actor"]
            r = c.post("/api/audit/events", headers=svc, json=body)
            assert r.status_code == 201, r.text


def _age(run_id: str, seconds: float) -> None:
    """Move the run's and its jobs' timestamps into the past, as if the check ran
    that much later."""
    shift = timedelta(seconds=seconds)
    with orch.SessionLocal() as db:
        run = db.get(Run, run_id)
        for name in ("created_at", "started_at", "finished_at", "updated_at"):
            if getattr(run, name):
                setattr(run, name, getattr(run, name) - shift)
        for job in db.scalars(select(SectionJob).where(SectionJob.run_id == run_id)):
            for name in ("claimed_at", "finished_at", "updated_at"):
                if getattr(job, name):
                    setattr(job, name, getattr(job, name) - shift)
        db.commit()


def _check(c, run_id: str, headers=AUDITOR):
    return c.get(f"/api/runs/{run_id}/audit-completeness", headers=headers)


def test_a_real_run_replayed_into_the_audit_service_is_complete(
        wired, analyst_headers, captured_audit, audit_service):
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        orch.worker.drain()
        _replay(captured_audit, run["id"])
        r = _check(c, run["id"])
    assert r.status_code == 200, r.text
    assert r.headers.get("cache-control") == "no-store"
    body = r.json()
    assert set(body) == KEYS
    assert (body["state"], body["reason"], body["run_status"]) == ("complete", None, "complete")
    # the run's start, two drafted sections and the run's end: the skipped
    # section expects nothing
    assert body["expected"] == body["found"] == 4
    assert body["missing"] == body["awaiting"] == body["disagreements"] == []


def test_dropping_one_event_from_a_real_run_makes_it_incomplete(
        wired, analyst_headers, captured_audit, audit_service):
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        orch.worker.drain()
        with orch.SessionLocal() as db:
            fin = db.scalar(select(SectionJob).where(
                SectionJob.run_id == run["id"], SectionJob.section_code == "financial_analysis"))
        _replay(captured_audit, run["id"], drop=lambda e: e["action"] == "run.section_completed"
                and e["detail"].get("job_id") == fin.id)
        _age(run["id"], 120)
        body = _check(c, run["id"]).json()
    assert body["state"] == "incomplete"
    assert [(m["rule"], m["job_id"], m["section"], m["expected_actions"])
            for m in body["missing"]] == [("R2", fin.id, "financial_analysis",
                                           ["run.section_completed"])]
    assert body["found"] == body["expected"] - 1


def test_the_check_writes_nothing_to_the_trail(wired, analyst_headers, captured_audit,
                                               audit_service):
    svc = make_service_headers("orchestration")
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        orch.worker.drain()
        _replay(captured_audit, run["id"])
        emitted = list(captured_audit)
        with TestClient(audit_main.app) as a:
            total = a.get("/api/audit/events?limit=1", headers=svc).json()["total"]
        for _ in range(2):
            assert _check(c, run["id"]).status_code == 200
        with TestClient(audit_main.app) as a:
            assert a.get("/api/audit/events?limit=1", headers=svc).json()["total"] == total
    assert captured_audit == emitted


def test_the_check_is_read_afresh_each_time(wired, analyst_headers, monkeypatch):
    """Not cached: a check that answered from a copy would go on saying
    "complete" after the trail it was read from had changed."""
    answers = [[], None]

    def changing(settings, run_id):
        events = answers.pop(0)
        if events is None:
            raise httpx.ConnectError("audit service down")
        return events

    monkeypatch.setattr(trail, "fetch_run_events", changing)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        first = _check(c, run["id"]).json()
        second = _check(c, run["id"]).json()
    assert first["state"] in ("incomplete", "in_progress")
    assert (second["state"], second["reason"]) == ("not_assessable", "trail_unreadable")


@pytest.mark.parametrize("who, status", [
    ("analyst who ran it", 200), ("another analyst", 403), ("business_admin", 403),
    ("it_admin", 403), ("reviewer", 200), ("auditor", 200), ("service", 200)])
def test_who_may_read_the_check(who, status, wired, analyst_headers, monkeypatch):
    """The case's readers who also read the trail. A business admin reads the
    trail but not the case; an IT admin reads neither."""
    monkeypatch.setattr(trail, "fetch_run_events", lambda settings, run_id: [])
    headers = {"analyst who ran it": analyst_headers,
               "another analyst": make_user_headers("analyst2", ["analyst"]),
               "business_admin": make_user_headers("admin1", ["business_admin"]),
               "it_admin": make_user_headers("itadmin1", ["it_admin"]),
               "reviewer": make_user_headers("reviewer1", ["reviewer"]),
               "auditor": AUDITOR, "service": make_service_headers("tests")}[who]
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        r = _check(c, run["id"], headers)
    assert r.status_code == status, (who, r.text)


def test_an_unknown_run_is_not_found(wired, monkeypatch):
    monkeypatch.setattr(trail, "fetch_run_events", lambda settings, run_id: [])
    with TestClient(orch.app) as c:
        assert _check(c, "no-such-run").status_code == 404


def test_a_run_from_before_the_contract_is_answered_without_reading_the_trail(
        wired, analyst_headers, monkeypatch):
    reads: list[str] = []
    monkeypatch.setattr(trail, "fetch_run_events",
                        lambda settings, run_id: reads.append(run_id) or [])
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        with orch.SessionLocal() as db:
            db.get(Run, run["id"]).audit_contract = None
            db.commit()
        body = _check(c, run["id"]).json()
    assert (body["state"], body["reason"]) == ("not_assessable", "predates_audit_contract")
    assert reads == []


@pytest.mark.parametrize("failure, reason", [("down", "trail_unreadable"),
                                             ("refused", "trail_unreadable"),
                                             ("too_large", "trail_too_large")])
def test_a_trail_that_cannot_be_read_is_not_assessable(failure, reason, wired,
                                                       analyst_headers, monkeypatch):
    def unreadable(settings, run_id):
        if failure == "too_large":
            raise trail.TrailTooLarge(run_id)
        if failure == "refused":
            raise orch.ApiError(503, "upstream_error", "audit trail read failed (503)")
        raise httpx.ConnectError("audit service down")

    monkeypatch.setattr(trail, "fetch_run_events", unreadable)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        r = _check(c, run["id"])
    assert r.status_code == 200, r.text
    assert (r.json()["state"], r.json()["reason"]) == ("not_assessable", reason)


# ================================================================ the reader
def _served(seq: int, action: str = "run.section_completed",
            entity_type: str = "run_section") -> dict:
    return {"seq": seq, "id": f"e{seq}", "ts": "2026-11-06T11:00:00Z", "actor": "svc",
            "actor_roles": ["service"], "action": action, "entity_type": entity_type,
            "entity_id": "run-1", "case_id": "case-1", "run_id": "run-1", "cam_id": None,
            "correlation_id": "", "detail": {}, "prev_hash": "", "hash": ""}


def _reading(monkeypatch, handler) -> None:
    monkeypatch.setattr(trail, "gateway_client", lambda settings, timeout=None: httpx.Client(
        transport=httpx.MockTransport(handler), base_url="http://gateway.invalid"))


def test_the_trail_reader_makes_two_filtered_paged_deduplicated_reads_with_a_service_token(
        monkeypatch):
    requests: list[httpx.Request] = []
    # 501 run events, newest first, and one more written between the two pages,
    # which shifts the second page down by one: seq 3 is served on both
    run_events = [_served(s, "run.started", "run") for s in range(502, 1, -1)]
    pages = {("run", 0): run_events[:500],
             ("run", 500): [_served(3, "run.started", "run"), _served(2, "run.started", "run"),
                            _served(1, "retention.purged", "run")],
             ("run_section", 0): [_served(1100), _served(1001)]}

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        p = request.url.params
        return httpx.Response(200, json={"events": pages[(p["entity_type"], int(p["offset"]))],
                                         "total": 0})

    _reading(monkeypatch, handler)
    got = trail.fetch_run_events(get_settings("orchestration"), "run-1")
    asked = [(r.url.path, dict(r.url.params)) for r in requests]
    assert asked == [
        ("/api/audit/events", {"run_id": "run-1", "entity_type": "run", "limit": "500",
                               "offset": "0"}),
        ("/api/audit/events", {"run_id": "run-1", "entity_type": "run", "limit": "500",
                               "offset": "500"}),
        ("/api/audit/events", {"run_id": "run-1", "entity_type": "run_section",
                               "limit": "500", "offset": "0"})]
    for r in requests:
        principal = decode_token(get_settings("tests"),
                                 r.headers["Authorization"].removeprefix("Bearer "))
        assert principal.is_service and principal.svc == "orchestration"
    seqs = [e["seq"] for e in got]
    # once each, oldest first, and `run.*` only: the purge is another service's
    assert seqs == sorted(set(seqs)) and len(seqs) == 503
    assert seqs[:2] == [2, 3] and seqs[-2:] == [1001, 1100]
    assert all(e["action"].startswith("run.") for e in got)


@pytest.mark.parametrize("answer", ["error status", "not json", "no events", "bad event",
                                    "transport"])
def test_the_trail_reader_raises_on_any_failure(answer, monkeypatch):
    """The route turns any failure into `not_assessable`, so the reader must
    never hand back a partial trail as if it were the whole one."""
    def handler(request):
        if answer == "transport":
            raise httpx.ConnectError("refused")
        if answer == "error status":
            return httpx.Response(503, json={"error": {"code": "unavailable",
                                                       "message": "down"}})
        if answer == "not json":
            return httpx.Response(200, text="<html>gateway timeout</html>")
        if answer == "no events":
            return httpx.Response(200, json={"total": 3})
        return httpx.Response(200, json={"events": [{"action": "run.started"}], "total": 1})

    _reading(monkeypatch, handler)
    with pytest.raises(Exception):
        trail.fetch_run_events(get_settings("orchestration"), "run-1")


def test_the_trail_reader_stops_past_the_most_events_the_check_reads(monkeypatch):
    monkeypatch.setattr(auditcheck, "MAX_EVENTS", 3)
    requests: list[httpx.Request] = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"events": [_served(s, "run.started", "run")
                                                    for s in range(500, 0, -1)],
                                         "total": 500})

    _reading(monkeypatch, handler)
    with pytest.raises(trail.TrailTooLarge):
        trail.fetch_run_events(get_settings("orchestration"), "run-1")
    assert len(requests) == 1


def _same_page_every_time(requests: list[httpx.Request], action: str):
    """A server that serves one full page whatever offset it is asked for. It
    gives up after a few requests, so a reader that would keep asking fails
    here instead of hanging the suite."""
    def handler(request):
        requests.append(request)
        if len(requests) > 5:
            raise RuntimeError("the reader kept asking for the same page")
        return httpx.Response(200, json={"events": [_served(s, action, "run")
                                                    for s in range(500, 0, -1)],
                                         "total": 500})
    return handler


def test_the_trail_reader_raises_when_its_pages_do_not_advance(monkeypatch):
    """A full page with nothing on it the reader has not already read means
    the reads are not moving: the reader would ask for ever, so it is a
    failure like any other answer it cannot use."""
    requests: list[httpx.Request] = []
    _reading(monkeypatch, _same_page_every_time(requests, "run.started"))
    with pytest.raises(ValueError, match="do not advance"):
        trail.fetch_run_events(get_settings("orchestration"), "run-1")
    assert len(requests) == 2


def test_every_event_read_counts_towards_the_most_the_check_reads(monkeypatch):
    """The cap bounds the reading, so another service's events filed against
    the run count towards it too, though only `run.*` events are kept."""
    monkeypatch.setattr(auditcheck, "MAX_EVENTS", 3)
    requests: list[httpx.Request] = []
    _reading(monkeypatch, _same_page_every_time(requests, "retention.purged"))
    with pytest.raises(trail.TrailTooLarge):
        trail.fetch_run_events(get_settings("orchestration"), "run-1")
    assert len(requests) == 1
