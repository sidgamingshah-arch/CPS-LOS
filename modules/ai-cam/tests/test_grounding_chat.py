"""The chat path (D-19, spec 5.2, L7): an attachment goes to the edit call whole
when it fits the run's budget; a longer one carries the run's reading facts and
the passages most relevant to the analyst's message; one no reading covers is
answered from its most relevant passages, the reply names the pages not read,
and a reading starts so the next message has it. Both services run in process;
synthetic text, no model call."""
from __future__ import annotations

import copy
import re

import pytest
from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.common import grounding as G
from cam.common.errors import ApiError
from cam.services.orchestration import worker
from cam.services.output import main as output_main
from tests.conftest import make_service_headers, make_user_headers
from tests.grounding_support import (FACTS, SECTION_SPECS, events, jobs_of, plain, recorded,
                                     report, section, sha, start_run, template)

__all__ = ["recorded"]

ANALYST1 = make_user_headers("analyst1", ["analyst"])
SERVICE = make_service_headers("tests")
BUDGET = 20_000


@pytest.fixture
def chat(recorded, monkeypatch):
    """Both services wired to each other: the chat reads attachments from the
    synthetic case, asks orchestration's routes for readings, and records every
    edit call."""
    case = recorded["case"]
    edits: list[dict] = []
    seen: list[tuple[str, str]] = []
    state = {"orch": None, "edit_error": None}

    def extract(doc_id, case_id):
        seen.append((doc_id, case_id))
        assert case_id == case.id
        return dict(case.extracts[doc_id])

    def readings(run_id, doc_ids, section_code=None):
        params = [("doc_id", d) for d in doc_ids]
        if section_code:
            params.append(("section_code", section_code))
        resp = state["orch"].get(f"/api/runs/{run_id}/readings", params=params,
                                 headers=SERVICE)
        return resp.json() if resp.status_code == 200 else None

    def ask(run_id, doc_id, codes, focus, ex):
        resp = state["orch"].post(f"/api/runs/{run_id}/readings", headers=SERVICE,
                                  json={"doc_id": doc_id, "section_codes": list(codes),
                                        "focus": focus, "doc_sha256": ex.get("sha256"),
                                        "text_chars": ex.get("text_chars") or 0,
                                        "cause": "chat"})
        return resp.json() if resp.status_code == 202 else None

    def edit(payload):
        edits.append(copy.deepcopy(payload))
        if state["edit_error"] is not None and state["edit_error"](payload):
            raise ApiError(413, "prompt_too_long", "the prompt is longer than the model accepts")
        return {"proposed_content": payload["current_content"] + "\n\nRevised.",
                "rationale": "Revised as asked.", "model": "mock",
                "usage": {"input_tokens": 10, "output_tokens": 5}}

    monkeypatch.setattr(output_main, "fetch_document_extract", extract)
    monkeypatch.setattr(output_main, "fetch_run_readings", readings)
    monkeypatch.setattr(output_main, "request_run_reading", ask)
    monkeypatch.setattr(output_main, "genai_edit", edit)
    # the same dict the recording double reads its template from
    recorded.update(edits=edits, seen=seen, state=state)
    return recorded


def _cam(out, run_id: str, case_id: str) -> dict:
    body = {"case_id": case_id, "run_id": run_id, "title": "CAM — Example Fabrikam Holdings",
            "template_key": "long-docs", "created_by": "analyst1",
            "sections": [{"section_code": "financial_analysis", "name": "Financial Analysis",
                          "order": 1, "content": "Revenue grew.", "fixed_format": False,
                          "generated": True}]}
    resp = out.post("/api/cams", json=body, headers=make_service_headers("orchestration"))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _ask(out, cam: dict, message: str, doc_ids: list[str], scope: str = "section") -> dict:
    sec = next(s for s in cam["sections"] if s["section_code"] == "financial_analysis")
    body = {"scope": scope, "message": message, "attached_document_ids": doc_ids}
    if scope == "section":
        body["section_id"] = sec["id"]
    resp = out.post(f"/api/cams/{cam['id']}/chat", json=body, headers=ANALYST1)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _fin_template():
    spec = SECTION_SPECS[0]
    return template([section(spec[0], spec[1], spec[2], ["annual_report"], 1)],
                    grounding_budget_chars=BUDGET)


def test_an_attachment_that_fits_goes_whole_with_no_facts(chat, analyst_headers,
                                                          captured_audit):
    chat["case"].add("doc-s", "annual_report", plain(4_000, [FACTS["liquidity"]]),
                     filename="short.txt")
    chat["template"] = _fin_template()
    with TestClient(orch.app) as oc, TestClient(output_main.app) as out:
        chat["state"]["orch"] = oc
        run = start_run(oc, analyst_headers, chat)
        worker.drain()
        cam = _cam(out, run["id"], chat["case"].id)
        reply = _ask(out, cam, "Add the cash position.", ["doc-s"])
        call = chat["edits"][-1]
        # labelled as the run labelled it (VA-04)
        assert call["grounding_docs"] == [{"doctype_code": "annual_report",
                                           "label": "annual_report:short.txt",
                                           "text": chat["case"].extracts["doc-s"]["text"]}]
        assert "facts" not in call
        assert "Not read" not in reply["reply"]["content"]
        event = [e for e in captured_audit if e["action"] == "cam.chat_message"][-1]
        assert event["detail"]["grounding"] == {"whole": 1, "in_parts": 0,
                                                "not_read_in_full": 0}


def test_a_section_chat_on_its_own_documents_sends_the_sections_documents_block(
        chat, analyst_headers):
    case = chat["case"]
    case.add("doc-fm", "financial_model", plain(2_000, tag="B"), filename="model.txt")
    case.add("doc-ar", "annual_report", plain(4_000, [FACTS["liquidity"]], tag="A"),
             label="FY2025", filename="ar25.txt")
    spec = SECTION_SPECS[0]
    chat["template"] = template([section(spec[0], spec[1], spec[2],
                                         ["annual_report", "financial_model"], 1)],
                                grounding_budget_chars=BUDGET)
    with TestClient(orch.app) as oc, TestClient(output_main.app) as out:
        chat["state"]["orch"] = oc
        run = start_run(oc, analyst_headers, chat)
        worker.drain()
        drafted = [p for p in chat["rec"].of("generate")
                   if p["layers"]["section_prompt"] == spec[2]][-1]["grounding_docs"]
        cam = _cam(out, run["id"], case.id)
        # attached in another order than the section's
        _ask(out, cam, "Add the cash position.", ["doc-fm", "doc-ar"])
        # the same labels, order and text, so the chat shares the section's
        # cached documents block (A6, VA-04)
        assert chat["edits"][-1]["grounding_docs"] == drafted
        assert [d["label"] for d in drafted] == ["annual_report:FY2025",
                                                 "financial_model:model.txt"]


def test_a_chat_on_a_reading_with_a_gap_names_the_file(chat, analyst_headers):
    text, page_map = report(20, 3_000, facts={14: FACTS["financial_analysis"]})
    chat["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                     filename="fabrikam-ar-2025.pdf")
    chat["template"] = _fin_template()
    from tests.grounding_support import read_like_the_stand_in

    def part_two_down(payload):
        if payload["part"] == 2:
            raise ApiError(502, "genai_upstream_error", "model endpoint failed",
                           {"attempts": 2, "reason": "connection", "status": None,
                            "code": None, "request_id": None})
        return read_like_the_stand_in(payload)

    chat["rec"].read_answer = part_two_down
    with TestClient(orch.app) as oc, TestClient(output_main.app) as out:
        chat["state"]["orch"] = oc
        run = start_run(oc, analyst_headers, chat)
        worker.drain()
        cam = _cam(out, run["id"], chat["case"].id)
        reply = _ask(out, cam, "Explain revenue.", ["doc-ar"])
        content = reply["reply"]["content"]
        line = next(ln for ln in content.splitlines() if ln.startswith("Not read"))
        # the file by its name, and its pages under one prefix (VA-12)
        assert "of fabrikam-ar-2025.pdf: the model could not read this part" in line
        assert "the attached file" not in line
        assert len(re.findall(r"\bpp?\. ", line)) == 1


def test_a_long_attachment_the_run_read_brings_its_facts_and_ranked_passages(
        chat, analyst_headers):
    text, page_map = report(20, 3_000, facts={14: FACTS["financial_analysis"],
                                              17: "Net profit rose to 612 crore in the year."})
    chat["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                     filename="fabrikam-ar-2025.pdf")
    chat["template"] = _fin_template()
    with TestClient(orch.app) as oc, TestClient(output_main.app) as out:
        chat["state"]["orch"] = oc
        run = start_run(oc, analyst_headers, chat)
        worker.drain()
        readings = len(jobs_of(run["id"], "reading"))
        cam = _cam(out, run["id"], chat["case"].id)
        _ask(out, cam, "Explain the net profit trend.", ["doc-ar"])
        call = chat["edits"][-1]
        quotes = {f["quote"] for f in call["facts"]}
        assert FACTS["financial_analysis"][:160] in quotes
        doc = call["grounding_docs"][0]
        assert doc["reading"]["mode"] == "parts" and doc["reading"]["parts"] == 4
        assert "Net profit rose to 612 crore" in doc["text"]
        assert text[:3_000] not in doc["text"]
        # the run's reading was used: no new reading job
        assert len(jobs_of(run["id"], "reading")) == readings


def test_a_long_attachment_with_no_reading_is_answered_from_passages_and_read(
        chat, analyst_headers, captured_audit):
    chat["case"].add("doc-s", "annual_report", plain(3_000), filename="short.txt")
    big, big_map = report(40, 10_000, facts={33: FACTS["financial_analysis"]})
    chat["case"].add("doc-new", "site_visit", big, big_map, filename="site-visit-notes.pdf")
    chat["template"] = _fin_template()
    with TestClient(orch.app) as oc, TestClient(output_main.app) as out:
        chat["state"]["orch"] = oc
        run = start_run(oc, analyst_headers, chat)
        worker.drain()
        assert jobs_of(run["id"], "reading") == []
        cam = _cam(out, run["id"], chat["case"].id)
        reply = _ask(out, cam, "What does the visit say about revenue?", ["doc-new"],
                     scope="document")
        call = chat["edits"][-1]
        doc = call["grounding_docs"][0]
        assert doc["reading"]["mode"] == "passages"
        assert len(doc["text"]) <= BUDGET + 2_000
        # a file no section maps is labelled from the case listing, as a run would
        assert (doc["doctype_code"], doc["label"]) == ("site_visit",
                                                       "site_visit:site-visit-notes.pdf")
        content = reply["reply"]["content"]
        assert "Not read for this answer: " in content and "of site-visit-notes.pdf" in content
        assert "It is being read now. Ask again in a few minutes to use all of it." in content
        planned = events(captured_audit, "run.reading_planned", run["id"])
        assert planned and planned[-1]["detail"]["cause"] == "chat"
        assert planned[-1]["detail"]["sections"] == ["_chat"]
        event = [e for e in captured_audit if e["action"] == "cam.chat_message"][-1]
        assert event["detail"]["grounding"]["not_read_in_full"] == 1
        # the reading runs; the next message carries what it took
        worker.drain()
        _ask(out, cam, "What does the visit say about revenue?", ["doc-new"], scope="document")
        nxt = chat["edits"][-1]
        assert any(f["quote"] == FACTS["financial_analysis"][:160] for f in nxt["facts"])
        assert nxt["grounding_docs"][0]["reading"]["mode"] == "parts"


def test_a_reading_of_another_extract_is_not_used(chat, analyst_headers):
    text, page_map = report(20, 3_000, facts={14: FACTS["financial_analysis"]})
    chat["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025",
                     filename="fabrikam-ar-2025.pdf")
    chat["template"] = _fin_template()
    with TestClient(orch.app) as oc, TestClient(output_main.app) as out:
        chat["state"]["orch"] = oc
        run = start_run(oc, analyst_headers, chat)
        worker.drain()
        changed, changed_map = report(20, 3_000, facts={5: FACTS["liquidity"]})
        chat["case"].change("doc-ar", changed, changed_map)
        cam = _cam(out, run["id"], chat["case"].id)
        _ask(out, cam, "Explain revenue.", ["doc-ar"])
        call = chat["edits"][-1]
        assert "facts" not in call
        assert call["grounding_docs"][0]["reading"]["mode"] == "passages"
        assert sha(changed) != sha(text)


def test_a_chat_prompt_too_long_is_planned_again_at_half_the_budget_once(chat,
                                                                         analyst_headers):
    text, page_map = report(20, 3_000, facts={14: FACTS["financial_analysis"]})
    chat["case"].add("doc-ar", "annual_report", text, page_map, label="FY2025")
    chat["template"] = _fin_template()
    chat["state"]["edit_error"] = lambda payload: sum(
        len(d["text"]) for d in payload["grounding_docs"]) > BUDGET // 2 + 2_000
    with TestClient(orch.app) as oc, TestClient(output_main.app) as out:
        chat["state"]["orch"] = oc
        run = start_run(oc, analyst_headers, chat)
        worker.drain()
        cam = _cam(out, run["id"], chat["case"].id)
        _ask(out, cam, "Explain revenue.", ["doc-ar"])
        first, second = chat["edits"][-2:]
        assert sum(len(d["text"]) for d in second["grounding_docs"]) <= BUDGET // 2 + 2_000
        assert sum(len(d["text"]) for d in first["grounding_docs"]) > sum(
            len(d["text"]) for d in second["grounding_docs"])


def test_the_chat_view_merges_every_section_a_reading_names_for_document_scope():
    jobs = [{"job_id": "j1", "doc_id": "d1", "status": "complete", "updated_at": "1",
             "grounding": {"set_id": "s1", "part": 1, "parts": 1, "part_chars": 20_000,
                           "range": [0, 100], "answered": [[0, 100, ["a", "b"]]],
                           "sections": [{"section_code": "a"},
                                                           {"section_code": "b"}],
                           "gaps": [], "page_scores": {"a": {"1": 0.5}, "b": {"1": 0.9}}},
             "facts": [{"section_code": "a", "item": "x", "value": "1", "quote": "q one"},
                       {"section_code": "b", "item": "y", "value": "2", "quote": "q two"}]}]
    extract = {"text": "x" * 100, "page_map": [], "sha256": None}
    view = output_main._chat_view(jobs, ["a", "b"], extract)
    assert view.status == "complete"
    assert {f["quote"] for f in view.facts} == {"q one", "q two"}
    assert isinstance(view, G.ReadingView)
