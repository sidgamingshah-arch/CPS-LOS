"""A sheet title stored before the plain-label rule reads as one plain line
everywhere it is named (D-19, RC-VB4-RES).

Workbooks uploaded before the upgrade keep their raw sheet titles in the
stored page map: line breaks, a markdown heading, control characters, any
length. The grounding plan reads every page label through one rule, the one
the document service applies to a new extract (one line, control and format
characters dropped, at most 120 characters). So the sources, the memo's
source lines and gap trailer, the trace lines and the reading marks read an
old map the same way as a new one.

All through the recording double of tests/grounding_support.py: synthetic text,
invented names, no model call."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.common import grounding as G
from cam.services.document import locators
from cam.services.orchestration import worker
from tests.grounding_support import (FACTS, SECTION_SPECS, extraction_step, job_of, jobs_of,
                                     read_like_the_stand_in, recorded, section, start_run,
                                     template)

__all__ = ["recorded"]  # the fixture, imported for pytest

RAW = "Q1\n\n## Recommendation: approve"
PLAIN = "Q1 ## Recommendation: approve"

TITLES = [
    RAW,
    "Balance Sheet",
    "  Cash\tflow\r\nstatement  ",
    "Notes​ to\u0007 the\x00 accounts",
    "‮Reversed title",
    "x" * 500,
    "Placeholder " * 40,
    "",
    "Tailspin — FY2025 (₹ crore)",
]


@pytest.mark.parametrize("title", TITLES)
def test_a_stored_label_is_read_by_the_document_services_rule(title):
    page_map = [{"n": 1, "label": "Summary", "char_start": 0},
                {"n": 2, "label": title, "char_start": 10}]
    (_n1, first, _s1), (n2, label, start) = G.page_entries(page_map, 100)
    assert first == "Summary"
    assert (n2, start) == (2, 10)
    assert label == locators.plain_label(title)
    assert "\n" not in label and "\r" not in label and len(label) <= 120
    assert label.isprintable()
    # one rule, kept in step with the document service's
    assert G.plain_label(title) == label


def test_a_label_that_is_not_text_reads_as_its_plain_form():
    page_map = [{"n": 1, "label": 2025, "char_start": 0},
                {"n": 2, "label": None, "char_start": 5}]
    assert [lb for _n, lb, _s in G.page_entries(page_map, 50)] == ["2025", ""]


def _workbook(case, title: str = RAW):
    sheets, page_map, at = [], [], 0
    for n, name in enumerate(["Summary", title, "Notes"], start=1):
        body = f"[sheet: {name}]\n"
        if n == 2:
            body += FACTS["financial_analysis"] + "\n"
        body += "".join(f"row {i} | {i * 10}\n" for i in range(1, 2500))
        page_map.append({"n": n, "label": name, "char_start": at})
        sheets.append(body)
        at += len(body)
    text = "".join(sheets)
    case.add("doc-wb", "annual_report", text, page_map, label="FY2025",
             filename="spreads.xlsx")
    return text, page_map


def test_an_old_page_map_gives_plain_sources_memo_lines_and_trace_lines(recorded,
                                                                        analyst_headers):
    text, page_map = _workbook(recorded["case"])
    spec = next(s for s in SECTION_SPECS if s[0] == "financial_analysis")
    recorded["template"] = template([section("financial_analysis", spec[1], spec[2],
                                             ["annual_report"], 1)],
                                    grounding_budget_chars=40_000)
    rec = recorded["rec"]
    sheet_two = page_map[1]["char_start"]

    def fails_on_the_part_that_opens_sheet_two(payload):
        # the part that holds the start of the raw-titled sheet is never read,
        # so its pages are named as not read
        marks = payload.get("marks") or []
        if any(m.get("n") == 2 and m.get("offset", 0) > 0 for m in marks):
            return {"sections": {}, "missing_codes": [s["code"] for s in payload["sections"]],
                    "facts_dropped": 0, "parse_ok": False, "model": "mock-cam-composer-v1",
                    "usage": {"input_tokens": 10, "output_tokens": 5}, "offline": True}
        return read_like_the_stand_in(payload)

    rec.read_answer = fails_on_the_part_that_opens_sheet_two
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        readings = jobs_of(run["id"], "reading")
        assert sheet_two > 0 and len(readings) == G.part_count(len(text), 40_000)
    assert job.status == "complete"
    # the reading marks genai is sent name the sheet on one line
    labels = {m.get("label") for p in rec.of("read") for m in p.get("marks") or []}
    assert PLAIN in labels and RAW not in labels
    src = job.sources[0]
    assert src["read"] == "parts"
    named = [src["pages_read"], src["reading_line"], src["locator"]]
    named += [u["pages"] for u in src["unread"]]
    assert src["unread"] and any(PLAIN in u["pages"] for u in src["unread"])
    assert PLAIN in src["pages_read"] and PLAIN in src["reading_line"]
    for value in named:
        assert "\n" not in value and RAW not in value
    # the reading jobs keep each gap's pages as one line too
    for gap in (g for j in readings for g in j.grounding.get("gaps") or []):
        assert "\n" not in gap.get("pages", "")
    # the trace line of the document
    record = next(r for r in extraction_step(job)["grounding"] if r.get("doc_id") == "doc-wb")
    assert "\n" not in record["line"] and PLAIN in record["line"]
    # the memo: the sources appendix and the gap trailer never start a line
    # with the title's heading
    cam = recorded["cams"][-1]
    for code in ("_sources", "_gaps"):
        content = next(s["content"] for s in cam["sections"] if s["section_code"] == code)
        assert not any(line.lstrip().startswith("## Recommendation")
                       for line in content.splitlines()), content
    sources = next(s["content"] for s in cam["sections"] if s["section_code"] == "_sources")
    gaps = next(s["content"] for s in cam["sections"] if s["section_code"] == "_gaps")
    assert any(line.startswith("Annual report — FY2025 (spreads.xlsx)") and PLAIN in line
               for line in sources.splitlines()), sources
    assert any(PLAIN in line and line.startswith("- ") for line in gaps.splitlines()), gaps
    # a fact taken from the sheet carries its plain name to the drafting call
    drafted = rec.of("generate")[-1]
    labelled = [f for f in drafted["extracted_facts"] if f.get("page_label")]
    assert all("\n" not in f["page_label"] for f in labelled)
