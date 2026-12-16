"""A reading reused in part says which parts (D-19, A7, RC-REUSE-LINE).

A later run reuses each part of a long document that an earlier run read under
the same key, and reads the others again. "reused from run <id>" alone is said
only when every part came from that run. Otherwise the words name the parts:
"parts 1, 3–4 reused from run <id>", or "part 2 reused from run <id>", one
clause per run. A range of parts is written with an en dash, as a range of
pages is ("pp. 1–3"). The reading view and each source entry list the reused parts
by run (`reused_parts`), and the source line, the reading line and the trace
line say the same words, from one helper.

Through the recording double of tests/grounding_support.py: synthetic text,
invented names, no model call."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.common import grounding as G
from cam.common.errors import ApiError
from cam.services.orchestration import worker
from tests.grounding_support import (FACTS, SECTION_SPECS, extraction_step, job_of, jobs_of,
                                     read_like_the_stand_in, recorded, report, section,
                                     start_run, template)

__all__ = ["recorded"]  # the fixture, imported for pytest


@pytest.mark.parametrize("reused, parts, words", [
    ([], 4, ""),
    ([{"run_id": "r1", "parts": [1, 2, 3, 4]}], 4, "reused from run r1"),
    ([{"run_id": "r1", "parts": [4, 1, 3, 2]}], 4, "reused from run r1"),
    ([{"run_id": "r1", "parts": [1, 3, 4]}], 4, "parts 1, 3–4 reused from run r1"),
    ([{"run_id": "r1", "parts": [2]}], 4, "part 2 reused from run r1"),
    ([{"run_id": "r1", "parts": [1, 2, 3, 5, 6, 8]}], 9,
     "parts 1–3, 5–6, 8 reused from run r1"),
    ([{"run_id": "r1", "parts": [1, 2]}, {"run_id": "r2", "parts": [3, 4]}], 4,
     "parts 1–2 reused from run r1; parts 3–4 reused from run r2"),
    ([{"run_id": "r2", "parts": [2]}, {"run_id": "r1", "parts": [1, 3]}], 3,
     "part 2 reused from run r2; parts 1, 3 reused from run r1"),
    ([{"run_id": "r1", "parts": [1]}], 1, "reused from run r1"),
])
def test_the_words_name_the_parts_unless_every_part_came_from_one_run(reused, parts, words):
    assert G.reuse_words(reused, parts) == words


def _job(part, *, run_id=None, parts=4):
    g = {"set_id": "s1", "part": part, "parts": parts, "part_chars": 20_000,
         "range": [(part - 1) * 100, part * 100], "gaps": [],
         "answered": [[(part - 1) * 100, part * 100, ["financial_analysis"]]],
         "sections": [{"section_code": "financial_analysis"}],
         "created_at": "2026-11-11T00:00:00", "calls": 0 if run_id else 1}
    if run_id:
        g["reused_from"] = {"run_id": run_id, "job_id": f"j{part}"}
    return {"job_id": f"x{part}", "doc_id": "doc-ar", "status": "complete",
            "updated_at": "", "grounding": g, "facts": []}


def test_the_reading_view_lists_each_runs_reused_parts_in_order():
    jobs = [_job(4, run_id="r1"), _job(2), _job(1, run_id="r1"), _job(3, run_id="r0")]
    view = G.reading_view(jobs, section_code="financial_analysis", sha256=None,
                          can_wait=False, text_len=400, page_map=[])
    assert view.status == "complete"
    assert view.reused_from == ["r0", "r1"]
    assert view.reused_parts == [{"run_id": "r1", "parts": [1, 4]},
                                 {"run_id": "r0", "parts": [3]}]
    none = G.reading_view([_job(k) for k in (1, 2, 3, 4)], section_code="financial_analysis",
                          sha256=None, can_wait=False, text_len=400, page_map=[])
    assert none.reused_from == [] and none.reused_parts == []


def _down() -> ApiError:
    return ApiError(502, "genai_upstream_error", "model endpoint failed",
                    {"attempts": 2, "reason": "connection", "status": None, "code": None,
                     "request_id": None})


def _two_sections(recorded):
    text, page_map = report(20, 3_000, facts={7: FACTS["financial_analysis"],
                                              8: FACTS["security"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    specs = {c: (n, p) for c, n, p in SECTION_SPECS}
    recorded["template"] = template(
        [section("financial_analysis", *specs["financial_analysis"], ["annual_report"], 1),
         section("security", *specs["security"], ["annual_report"], 2)],
        grounding_budget_chars=20_000)


def _sources_line(state, head: str) -> str:
    cam = state["cams"][-1]
    content = next(s["content"] for s in cam["sections"] if s["section_code"] == "_sources")
    return next(line for line in content.splitlines() if line.startswith(head))


HEAD = "Annual report — FY2025 (fabrikam-ar-2025.pdf)"


def test_a_reading_reused_in_part_names_the_parts_in_every_line(recorded, analyst_headers):
    """Run 1 cannot read part 2; a regeneration re-reads it for one section
    only. Run 2 reuses parts 1, 3 and 4 and reads part 2 again (VA-02), so
    its lines say which parts came from run 1."""
    _two_sections(recorded)
    down = {"on": True}

    def part_two_down(payload):
        if payload["part"] == 2 and down["on"]:
            raise _down()
        return read_like_the_stand_in(payload)

    rec = recorded["rec"]
    rec.read_answer = part_two_down
    with TestClient(orch.app) as c:
        first = start_run(c, analyst_headers, recorded)
        worker.drain()
        down["on"] = False
        resp = c.post(f"/api/runs/{first['id']}/sections/financial_analysis/regenerate",
                      json={}, headers=analyst_headers)
        assert resp.status_code in (200, 202), resp.text
        worker.drain()
        before = len(rec.of("read"))
        second = start_run(c, analyst_headers, recorded)
        worker.drain()
        assert {p["part"] for p in rec.of("read")[before:]} == {2}
        security = job_of(second["id"], "security")
        readings = jobs_of(second["id"], "reading")
    reused = {j.grounding["part"] for j in readings if j.grounding.get("reused_from")}
    assert reused == {1, 3, 4}
    words = f"parts 1, 3–4 reused from run {first['id']}"
    src = security.sources[0]
    record = next(r for r in extraction_step(security)["grounding"]
                  if r.get("doc_id") == "doc-ar")
    # the reading line, the trace line and the memo's source line
    lines = {"reading": src["reading_line"], "trace": record["line"],
             "memo": _sources_line(recorded, HEAD)}
    for name, line in lines.items():
        assert f"; reused from run {first['id']}" not in line, (name, line)
        assert line.endswith(f"; {words}"), (name, line)
    # the source entry: reused_from as before, and the parts by run
    assert src["reused_from"] == [first["id"]]
    assert src["reused_parts"] == [{"run_id": first["id"], "parts": [1, 3, 4]}]
    assert record["reused_parts"] == src["reused_parts"]


def test_a_reading_reused_whole_says_so_in_every_line(recorded, analyst_headers):
    _two_sections(recorded)
    rec = recorded["rec"]
    with TestClient(orch.app) as c:
        first = start_run(c, analyst_headers, recorded)
        worker.drain()
        reads = len(rec.of("read"))
        second = start_run(c, analyst_headers, recorded)
        worker.drain()
        assert len(rec.of("read")) == reads
        job = job_of(second["id"], "financial_analysis")
    src = job.sources[0]
    record = next(r for r in extraction_step(job)["grounding"] if r.get("doc_id") == "doc-ar")
    for line in (src["reading_line"], record["line"], _sources_line(recorded, HEAD)):
        assert line.endswith(f"; reused from run {first['id']}"), line
        assert "parts 1" not in line
    assert src["reused_from"] == [first["id"]]
    assert src["reused_parts"] == [{"run_id": first["id"], "parts": [1, 2, 3, 4]}]


def test_a_reading_made_in_the_run_names_no_reuse(recorded, analyst_headers):
    _two_sections(recorded)
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
    src = job.sources[0]
    assert "reused_from" not in src and "reused_parts" not in src
    record = next(r for r in extraction_step(job)["grounding"] if r.get("doc_id") == "doc-ar")
    assert "reused_parts" not in record
    for line in (src["reading_line"], record["line"], _sources_line(recorded, HEAD)):
        assert "reused" not in line, line


def test_a_source_stored_before_the_parts_were_listed_keeps_its_memo_line():
    """A source entry from before this change has `reused_from` and no
    `reused_parts`: its memo line is printed as it was."""
    source = {"label": "annual_report:FY2025", "doctype_code": "annual_report",
              "filename": "fabrikam-ar-2025.pdf", "read": "parts", "parts": 4,
              "pages_read": "pp. 1–20", "locator": "pp. 7–8", "unread": [],
              "reading_status": "complete", "reused_from": ["r1"],
              "reading_line": "read in full in 4 parts (pp. 1–20); 1 fact used; "
                              "reused from run r1"}
    assert worker._source_line(source) == (
        f"{HEAD}, read in full in 4 parts (pp. 1–20); passages sent: pp. 7–8")
