"""A run's audit record with reading jobs in it (D-19, spec 3.11), checked by
the completeness check against what the run did (ADR-0045).

Every reading settles with `run.reading_completed` or `run.reading_failed`; a
claim it gives up is a `run.job_requeued`, as a section's is; a section that
waited has N claims and N - 1 requeues; a reading a cancel skipped writes
nothing, as a skipped section writes nothing. Real runs through the recording
double, replayed into the audit service in process. Synthetic text only."""
from __future__ import annotations

import pytest

from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.common.errors import ApiError
from cam.services.orchestration import auditcheck, worker
from tests.grounding_support import (FACTS, SECTION_SPECS, events, five_sections, job_of,
                                     jobs_of, read_like_the_stand_in, recorded, report,
                                     section, start_run, template)
from tests.test_run_audit_completeness import (_check, _replay, audit_service,
                                               no_run_left_running)

__all__ = ["recorded", "audit_service", "no_run_left_running"]

BUDGET = 20_000
PAGES = {"financial_analysis": 3, "security": 7, "management": 11, "liquidity": 15,
         "key_risks": 19}


def _annual_report(case, **kw):
    text, page_map = report(20, 3_000, facts={PAGES[c]: FACTS[c] for c in FACTS})
    case.add("doc-ar", "annual_report", text, page_map, label="FY2025",
             filename="fabrikam-ar-2025.pdf", **kw)


def _one_section(recorded):
    recorded["template"] = template([section("financial_analysis", "Financial Analysis",
                                             SECTION_SPECS[0][2], ["annual_report"], 1)],
                                    grounding_budget_chars=BUDGET)


def _upstream() -> ApiError:
    return ApiError(502, "genai_upstream_error", "model endpoint failed",
                    {"attempts": 2, "reason": "connection", "status": None, "code": None,
                     "request_id": None})


def _complete(c, captured_audit, run_id: str) -> dict:
    _replay(captured_audit, run_id)
    resp = _check(c, run_id)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["state"], body["reason"]) == ("complete", None), body
    assert body["missing"] == body["awaiting"] == body["disagreements"] == []
    assert body["expected"] == body["found"]
    return body


def test_the_contract_is_still_two():
    assert auditcheck.AUDIT_CONTRACT == 2


def test_a_run_with_readings_is_complete(recorded, analyst_headers, captured_audit,
                                         audit_service):
    _annual_report(recorded["case"])
    _one_section(recorded)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        assert len(readings) == 4 and {j.status for j in readings} == {"complete"}
        assert len(events(captured_audit, "run.reading_completed", run["id"])) == 4
        body = _complete(c, captured_audit, run["id"])
    # the run's start, four readings, one section and the run's end
    assert body["expected"] == 7


def test_a_run_with_a_requeued_reading_is_complete(recorded, analyst_headers, captured_audit,
                                                   audit_service):
    _annual_report(recorded["case"])
    _one_section(recorded)
    failed: set[int] = set()

    def each_part_fails_once(payload):
        if payload["part"] not in failed:
            failed.add(payload["part"])
            raise _upstream()
        return read_like_the_stand_in(payload)

    recorded["rec"].read_answer = each_part_fails_once
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = jobs_of(run["id"], "reading")
        assert {(j.status, j.attempts) for j in readings} == {("complete", 2)}
        requeued = [e for e in events(captured_audit, "run.job_requeued", run["id"])
                    if e["detail"].get("reason") == "reading_failed"]
        assert len(requeued) == 4
        _complete(c, captured_audit, run["id"])


def test_a_run_with_a_failed_reading_is_complete(recorded, analyst_headers, captured_audit,
                                                 audit_service):
    _annual_report(recorded["case"])
    recorded["template"] = template(five_sections(), grounding_budget_chars=BUDGET)

    def part_three_down(payload):
        if payload["part"] == 3:
            raise _upstream()
        return read_like_the_stand_in(payload)

    recorded["rec"].read_answer = part_three_down
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        third = next(j for j in jobs_of(run["id"], "reading") if j.grounding["part"] == 3)
        assert third.status == "failed"
        assert len(events(captured_audit, "run.reading_failed", run["id"])) == 1
        _complete(c, captured_audit, run["id"])


def test_a_run_whose_section_waited_is_complete(recorded, analyst_headers, captured_audit,
                                                audit_service):
    # the listing gave no length, so the section plans the reading when claimed
    _annual_report(recorded["case"], listed_chars=False)
    _one_section(recorded)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        assert job.status == "complete" and job.attempts == 2 and job.grounding["waits"] == 1
        waited = [e for e in events(captured_audit, "run.job_requeued", run["id"])
                  if e["detail"].get("reason") == "waiting_for_reading"]
        assert [e["detail"]["job_id"] for e in waited] == [job.id]
        _complete(c, captured_audit, run["id"])


def test_a_cancelled_run_with_a_stopped_reading_and_a_skipped_one_is_complete(
        recorded, analyst_headers, captured_audit, audit_service):
    _annual_report(recorded["case"])
    # seven sections: two calls a part, so the reading is stopped between them
    codes = [f"sec_{i:02d}" for i in range(7)]
    recorded["template"] = template(
        [section(code, f"Topic {code}", "Assess revenue and margin.", ["annual_report"], i + 1)
         for i, code in enumerate(codes)], grounding_budget_chars=BUDGET)
    holder: dict = {}

    def cancel_during_the_first_call(payload):
        reply = read_like_the_stand_in(payload)
        if "cancelled" not in holder:
            resp = holder["client"].post(f"/api/runs/{holder['run']}/cancel",
                                         headers=analyst_headers)
            holder["cancelled"] = resp.status_code
        return reply

    recorded["rec"].read_answer = cancel_during_the_first_call
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        holder.update(client=c, run=run["id"])
        worker.drain()
        assert holder["cancelled"] in (200, 202)
        readings = jobs_of(run["id"], "reading")
        stopped = [j for j in readings if j.status == "complete"]
        skipped = [j for j in readings if j.status == "skipped"]
        assert len(stopped) == 1 and len(skipped) == 3
        assert {x["reason"] for x in stopped[0].grounding["gaps"]} == {"run_cancelled"}
        # the stopped reading settles; the skipped ones write nothing
        completed = events(captured_audit, "run.reading_completed", run["id"])
        assert [e["detail"]["job_id"] for e in completed] == [stopped[0].id]
        assert {job_of(run["id"], code).status for code in codes} == {"skipped"}
        body = _complete(c, captured_audit, run["id"])
    assert body["run_status"] == "cancelled"


@pytest.fixture(autouse=True)
def _a_model_whose_longest_reply_is_8192_tokens(monkeypatch):
    """These tests read a part in groups of sections, which a model with a short
    longest reply needs. A reply now runs to the model's own maximum (D-23), so
    they size the groups for such a model, as the old 8,192-token cap did."""
    from cam.services.orchestration import worker as _worker
    monkeypatch.setattr(_worker, "_READING_FALLBACK_CAP", 8192)
