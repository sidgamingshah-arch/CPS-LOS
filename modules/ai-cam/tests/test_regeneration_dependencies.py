"""Section interlinking (FR-D08) must survive regeneration.

The regeneration clone used to copy eight fields off the source job but not
``depends_on``. The column defaults to ``list``, so the clone carried ``[]`` and
``_section_payload`` appended no ``section_output`` grounding — a regenerated
summary was drafted from its documents alone, with no upstream section context,
while still looking well-formed because document grounding survived.

For the bank's Credit Application format that is the whole memo: p1_credit_summary
and p1_recommendation each declare a dependency on every PART II section.
"""
from __future__ import annotations

import copy

from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.orchestration.main as orch
from cam.services.orchestration import worker
from cam.services.orchestration.models import SectionJob

# registers the shared orchestration fakes as fixtures
from tests.test_orchestration import (  # noqa: F401
    RESOLVED_TEMPLATE, _create_run, wired)


def _template_exec_depends_on_financials():
    tmpl = copy.deepcopy(RESOLVED_TEMPLATE)
    for s in tmpl["sections"]:
        if s["section_code"] == "exec_summary":
            s["depends_on"] = ["financial_analysis"]
    return tmpl


def _section_output_labels(payload: dict) -> list[str]:
    return [g["label"] for g in payload.get("grounding_docs", [])
            if g.get("doctype_code") == "section_output"]


def _exec_calls(wired) -> list[dict]:
    return [p for p in wired["genai"]
            if "Summarise" in str(p.get("layers", {}).get("section_prompt", ""))]


def test_initial_generation_grounds_a_dependent_on_its_dependency(wired, analyst_headers,
                                                                 monkeypatch):
    """Baseline: the behaviour regeneration has to preserve."""
    monkeypatch.setattr(orch.resolver, "fetch_resolved_template",
                        lambda k, *_axes: _template_exec_depends_on_financials())
    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers)
        worker.drain()

    calls = _exec_calls(wired)
    assert calls, "exec_summary was never drafted"
    assert _section_output_labels(calls[-1]) == ["Section output · Financial Analysis"]


def test_regeneration_clone_carries_depends_on(wired, analyst_headers, monkeypatch):
    monkeypatch.setattr(orch.resolver, "fetch_resolved_template",
                        lambda k, *_axes: _template_exec_depends_on_financials())
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        assert c.post(f"/api/runs/{run['id']}/sections/exec_summary/regenerate",
                      headers=analyst_headers).status_code == 202

        with orch.SessionLocal() as db:
            clone = db.scalar(select(SectionJob).where(
                SectionJob.run_id == run["id"],
                SectionJob.section_code == "exec_summary",
                SectionJob.kind == "regeneration"))
        assert clone is not None, "no regeneration job was queued"
        assert clone.depends_on == ["financial_analysis"]


def test_regenerated_section_still_receives_its_dependency_output(wired, analyst_headers,
                                                                 monkeypatch):
    """The defect this guards: grounding silently empty on the regenerated draft."""
    monkeypatch.setattr(orch.resolver, "fetch_resolved_template",
                        lambda k, *_axes: _template_exec_depends_on_financials())
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        before = len(wired["genai"])
        c.post(f"/api/runs/{run['id']}/sections/exec_summary/regenerate",
               headers=analyst_headers)
        worker.drain()

    regen = [p for p in wired["genai"][before:]
             if "Summarise" in str(p.get("layers", {}).get("section_prompt", ""))]
    assert regen, "regeneration produced no draft call for exec_summary"
    assert _section_output_labels(regen[-1]) == ["Section output · Financial Analysis"]


def test_regeneration_of_an_independent_section_grounds_on_nothing_extra(wired,
                                                                        analyst_headers,
                                                                        monkeypatch):
    """A section with no declared dependencies must not acquire any."""
    monkeypatch.setattr(orch.resolver, "fetch_resolved_template",
                        lambda k, *_axes: _template_exec_depends_on_financials())
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        before = len(wired["genai"])
        c.post(f"/api/runs/{run['id']}/sections/financial_analysis/regenerate",
               headers=analyst_headers)
        worker.drain()

    regen = wired["genai"][before:]
    assert regen, "regeneration produced no draft call"
    assert _section_output_labels(regen[-1]) == []
