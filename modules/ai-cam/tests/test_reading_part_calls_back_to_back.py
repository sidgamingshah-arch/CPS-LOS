"""A part's reading calls run back to back, in one reading job (D-19, A6(d)
and A6(e)).

A part is read by more than one call: one call per group of sections, and a
follow-up for a section that has more facts than one call takes. genai lays a
reading call out with the part before the group's section list, so every call
on one part shares its prompt's leading bytes through the end of the part, and
a provider that caches serves the part from its cache after the first call.
Provider caches expire after minutes without use, so the calls on a part are
made one after another by the part's own job: every group's first call, then
the follow-ups, with no call on another part in between.

All through the recording double of tests/grounding_support.py: synthetic text,
invented names, no model call."""
from __future__ import annotations

import pytest

from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.common import grounding as G
from cam.services.orchestration import worker
from tests.grounding_support import (FACTS, five_sections, jobs_of, read_like_the_stand_in,
                                     recorded, report, section, start_run, template)

__all__ = ["recorded"]  # the fixture, imported for pytest

BUDGET = 20_000
PAGES = {"financial_analysis": 3, "security": 7, "management": 11, "liquidity": 15,
         "key_risks": 19}
EXTRA = [("industry", "Industry", "Describe the sector outlook and competitors."),
         ("esg", "ESG", "Assess environmental and social practices."),
         ("business", "Business Description", "Describe the products and customers."),
         ("rating", "External Rating", "Report the external rating and its outlook."),
         ("conduct", "Account Conduct", "Report account conduct and overdue history.")]

# what genai builds the prompt from up to the end of the part: the same for
# every call on one part
PART_KEYS = ("doctype_code", "label", "part", "parts", "text", "marks", "agent_rules",
             "knowledge_block")


def _ten_sections(recorded):
    text, page_map = report(20, 3_000, facts={PAGES[c]: FACTS[c] for c in FACTS})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    sections = five_sections() + [section(c, n, p, ["annual_report"], 6 + i)
                                  for i, (c, n, p) in enumerate(EXTRA)]
    recorded["template"] = template(sections, grounding_budget_chars=BUDGET)
    return text


def _with_one_follow_up(payload: dict) -> dict:
    """The stand-in's reply, saying that the financial analysis section has
    more facts in the part than its first call took."""
    reply = read_like_the_stand_in(payload)
    codes = [s["code"] for s in payload["sections"]]
    if "financial_analysis" in codes and len(codes) > 1:
        reply["sections"]["financial_analysis"]["more"] = True
    return reply


def test_every_call_on_a_part_runs_back_to_back_in_its_own_job(recorded, analyst_headers):
    text = _ten_sections(recorded)
    rec = recorded["rec"]
    rec.read_answer = _with_one_follow_up
    assert G.sections_per_call(8192, 12) == 5   # ten sections: two groups a part
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        readings = sorted(jobs_of(run["id"], "reading"), key=lambda j: j.grounding["part"])
    parts = G.part_count(len(text), BUDGET)
    assert len(readings) == parts == 4
    calls = rec.of("read")
    order = [p["part"] for p in calls]
    # two group calls and one follow-up on every part
    assert len(calls) == 3 * parts
    # the calls on one part are one unbroken run: no call on another part
    # comes between them
    runs = [order[0]] + [b for a, b in zip(order, order[1:]) if b != a]
    assert sorted(runs) == list(range(1, parts + 1)), order
    for job in readings:
        k = job.grounding["part"]
        mine = [p for p in calls if p["part"] == k]
        # every call on the part is the part's own job's, in the order made:
        # each group's first call, then the follow-up
        assert [t["task"] for t in job.agent_trace] == ["first", "first", "more"]
        assert [t["sections"] for t in job.agent_trace] == [5, 5, 1]
        assert [len(p["sections"]) for p in mine] == [5, 5, 1]
        assert mine[2]["sections"][0]["code"] == "financial_analysis"
        # and every call on the part sends the same part, with its marks, so
        # genai lays each out with the same bytes through the end of the part
        assert len({tuple(repr(p.get(key)) for key in PART_KEYS) for p in mine}) == 1
        assert mine[0]["text"] == text[job.grounding["range"][0]:job.grounding["range"][1]]
    # two different parts send different text
    assert len({p["text"] for p in calls}) == parts


@pytest.fixture(autouse=True)
def _a_model_whose_longest_reply_is_8192_tokens(monkeypatch):
    """These tests read a part in groups of sections, which a model with a short
    longest reply needs. A reply now runs to the model's own maximum (D-23), so
    they size the groups for such a model, as the old 8,192-token cap did."""
    from cam.services.orchestration import worker as _worker
    monkeypatch.setattr(_worker, "_READING_FALLBACK_CAP", 8192)
