"""The check calls carry no documents block (D-19, A6(a) as amended).

The materiality check, its recheck and the consistency check are built from the
draft and the facts. They are laid out as before the long-document build: the
knowledge block first, then the check's instructions, the draft and the facts.
So they share the knowledge block's prefix with the section's other calls, and
nothing more. Sending the documents only so the calls would share the section's
cached prefix never made a call cheaper, and it made a check that is too long
for the model fail the section and the run (RC-N1).

All through the recording double of tests/grounding_support.py: synthetic text,
invented names, no model call."""
from __future__ import annotations

import copy

from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.common.errors import ApiError
from cam.services.orchestration import resolver, worker
from tests.grounding_support import (FACTS, SECTION_SPECS, job_of, plain, recorded, report,
                                     section, sha, start_run, template)

__all__ = ["recorded"]  # the fixture, imported for pytest

PROMPT = dict((c, p) for c, _n, p in SECTION_SPECS)
BLOCK = "Placeholder guide: read the facility terms first.\n" * 40


def _one(recorded, doctypes=("annual_report",), **settings):
    code = "financial_analysis"
    spec = next(s for s in SECTION_SPECS if s[0] == code)
    recorded["template"] = template([section(code, spec[1], spec[2], list(doctypes), 1)],
                                    **settings)


def _block(monkeypatch, text: str = BLOCK):
    body = {"text": text, "sha256": sha(text), "chars": len(text), "est_tokens": len(text) // 4,
            "guides": [{"guide_id": "general", "scope": "general", "sector_code": "",
                        "name": "General guide", "version_no": 1}], "skipped": []}
    monkeypatch.setattr(resolver, "fetch_knowledge_block", lambda sectors: copy.deepcopy(body),
                        raising=False)


def _docs_chars(payload: dict) -> int:
    return sum(len(d.get("text") or "") for d in payload.get("grounding_docs") or [])


def test_a_check_call_never_carries_the_documents_block(recorded, analyst_headers,
                                                        monkeypatch):
    """Every materiality check, recheck and consistency check of a section, in
    its first claim, its retry and its regeneration, sends no `grounding_docs`
    key at all. It sends the same knowledge block as the section's extraction
    and drafting calls, which still carry the documents."""
    _block(monkeypatch)
    text, page_map = report(20, 3_000, facts={9: FACTS["financial_analysis"]})
    recorded["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    recorded["case"].add("doc-ts", "term_sheet", plain(2_000), filename="term-sheet.txt")
    _one(recorded, doctypes=("term_sheet", "annual_report"), grounding_budget_chars=20_000)
    rec = recorded["rec"]
    state = {"materiality": 0, "consistency": 0, "generate": 0}

    def materiality(payload):
        rec.calls.append(("materiality", payload))
        state["materiality"] += 1
        return {"passed": state["materiality"] > 1, "omissions": ["the revenue figure"],
                "flags": [], "notes": "", "model": "mock-cam-composer-v1", "usage": {}}

    def consistency(payload):
        rec.calls.append(("consistency", payload))
        state["consistency"] += 1
        return {"passed": state["consistency"] > 1, "inconsistencies": ["revenue differs"],
                "notes": "", "model": "mock-cam-composer-v1", "usage": {}}

    def first_claim_fails(payload):
        state["generate"] += 1
        if state["generate"] == 1:
            raise RuntimeError("the model could not be reached")
        return {"content": "A synthetic draft.", "model": "mock-cam-composer-v1",
                "usage": {"input_tokens": 1, "output_tokens": 1}, "untraceable_numbers": []}

    monkeypatch.setattr(resolver, "genai_materiality", materiality)
    monkeypatch.setattr(resolver, "genai_consistency", consistency)
    rec.generate_answer = first_claim_fails
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        assert job_of(run["id"], "financial_analysis").status == "failed"
        resp = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/retry",
                      headers=analyst_headers)
        assert resp.status_code in (200, 202), resp.text
        worker.drain()
        resp = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/regenerate",
                      json={}, headers=analyst_headers)
        assert resp.status_code in (200, 202), resp.text
        worker.drain()
        assert job_of(run["id"], "financial_analysis").status == "complete"

    checks = rec.of("materiality") + rec.of("consistency")
    # the retry's check, its recheck, the consistency check and its recheck, and
    # the regeneration's checks
    assert len(rec.of("materiality")) >= 3 and len(rec.of("consistency")) >= 3
    for payload in checks:
        assert "grounding_docs" not in payload, sorted(payload)
        assert payload["knowledge_block"] == BLOCK
        assert payload["draft"] == "A synthetic draft."
    # the calls that need the documents still carry them, in the section's order
    drafting = [p for p in rec.of("extraction") if p["section_prompt"] == PROMPT[
        "financial_analysis"]] + [p for p in rec.of("generate")
                                  if p["layers"]["section_prompt"] == PROMPT[
                                      "financial_analysis"]]
    assert len(drafting) >= 5
    for payload in drafting:
        assert payload["knowledge_block"] == BLOCK
        assert [d["doctype_code"] for d in payload["grounding_docs"]] == ["term_sheet",
                                                                          "annual_report"]


def test_a_draft_that_fits_never_fails_its_section_through_a_check(recorded, analyst_headers,
                                                                   monkeypatch):
    """RC-N1, kept as a test. A provider that holds 175,000 characters: the
    drafting call (a whole 150,000-character document) fits. A check that also
    carried the documents (150,000 plus a 30,000-character draft) would not,
    and the section and the run failed. A check carries the draft and the
    facts only, so it fits."""
    limit = 175_000
    rec = recorded["rec"]
    text = plain(150_000, facts=[FACTS["financial_analysis"]])
    recorded["case"].add("doc-ar", "annual_report", text, label="FY2025",
                         filename="fabrikam-ar-2025.pdf")
    _one(recorded)
    draft = ("The Example Fabrikam Holdings revenue was 4,210 crore. " * 600)[:30_000]
    rec.generate_answer = lambda p: {"content": draft, "model": "mock-cam-composer-v1",
                                     "usage": {"input_tokens": 100, "output_tokens": 50},
                                     "untraceable_numbers": []}
    seen: list[tuple[str, int]] = []

    def window(agent, payload, answer):
        rec.calls.append((agent, payload))
        size = _docs_chars(payload) + len(payload.get("draft") or "")
        seen.append((agent, size))
        if size > limit:
            raise ApiError(413, "prompt_too_long", "the prompt is too long for the model", {})
        return answer

    monkeypatch.setattr(resolver, "genai_materiality", lambda p: window("materiality", p, {
        "passed": True, "omissions": [], "flags": [], "notes": "covered",
        "model": "mock-cam-composer-v1", "usage": {}}))
    monkeypatch.setattr(resolver, "genai_consistency", lambda p: window("consistency", p, {
        "passed": True, "inconsistencies": [], "notes": "aligned",
        "model": "mock-cam-composer-v1", "usage": {}}))
    with TestClient(orch.app) as c:
        run = start_run(c, analyst_headers, recorded)
        worker.drain()
        job = job_of(run["id"], "financial_analysis")
        shown = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
    # the drafting call carried the whole document and fitted
    assert [_docs_chars(p) for p in rec.of("generate")] == [150_000]
    assert seen == [("materiality", 30_000), ("consistency", 30_000)]
    assert job.status == "complete", "a check call rejected as too long failed the section"
    assert shown["status"] == "complete"
    steps = {t["agent"]: t for t in job.agent_trace}
    assert steps["materiality"]["passed"] is True and steps["consistency"]["passed"] is True
    assert job.checks["materiality"]["passed"] is True
    assert job.checks["consistency"]["passed"] is True
