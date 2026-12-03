"""The knowledge-base block on a memo (ADR-0048, D-15): orchestration hands the
run's frozen block over with the memo, the output service keeps it on the memo's
row, and the memo's chat sends the same block as its drafting calls did. No memo
response carries it.

Every cross-service call is a double (D-6). Every name here is invented."""
from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from cam.services.output import main as output_main
from cam.services.output.models import Cam
from tests.conftest import make_service_headers, make_user_headers

MARKER = "Cover margins through the steel price cycle"
BLOCK = ("# General guide\n\n## Overview\n\n- Set out the sector's main credit drivers "
         "before the detail.\n\n# Industry guide: Metals\n\n"
         f"## Financial Analysis (`financial_analysis`)\n\n- {MARKER}.")
ANALYST = make_user_headers("analyst1", ["analyst"])
# what a memo response has always carried, and still does
CAM_KEYS = {"id", "case_id", "run_id", "title", "template_key", "status",
            "model_identity", "created_by", "created_at", "finalised_by",
            "finalised_at", "supersedes", "verification",
            # CPS Theme A6: the template version, printed on every export
            "template_version"}


@pytest.fixture
def client(monkeypatch):
    """The output service, with the hops a unit test cannot make stood in for:
    the standing rules, the evidence behind a section, and genai's edit route,
    which records what the chat sent."""
    sent: list[dict] = []

    def edit(payload):
        sent.append(payload)
        return {"proposed_content": payload["current_content"] + "\n\nTightened.",
                "rationale": "Tightened the wording.", "model": "capture", "usage": {}}

    monkeypatch.setattr(output_main, "genai_edit", edit)
    monkeypatch.setattr(output_main, "fetch_standing_rules", lambda: {
        "global_rules": None, "agent_rules": None,
        "global_rules_version": None, "agent_rules_version": None})
    monkeypatch.setattr(output_main, "fetch_section_evidence",
                        lambda settings, run_id, code: None)
    with TestClient(output_main.app) as c:
        c.sent = sent
        yield c


def _create(client, **extra) -> dict:
    body = {"case_id": str(uuid.uuid4()), "run_id": str(uuid.uuid4()),
            "title": "CAM — Example Trading LLC", "template_key": "corporate_etb",
            "created_by": "analyst1",
            "placeholders": {"borrower_name": "Example Trading LLC"},
            "sections": [
                {"section_code": "financial_analysis", "name": "Financial Analysis",
                 "order": 1, "content": "Revenue grew on volume.", "fixed_format": False,
                 "generated": True},
                {"section_code": "_gaps", "name": "Data Gaps & Disclosures", "order": 99,
                 "content": "No data gaps were identified for this generation.",
                 "fixed_format": True, "generated": True}],
            **extra}
    resp = client.post("/api/cams", json=body, headers=make_service_headers("orchestration"))
    assert resp.status_code == 201, resp.text
    return resp.json()


def _stored(cam_id: str) -> str | None:
    with output_main.SessionLocal() as db:
        return db.get(Cam, cam_id).knowledge_block


def _chat(client, cam: dict, scope: str) -> dict:
    body = {"scope": scope, "message": "Make it crisper"}
    if scope == "section":
        body["section_id"] = next(s["id"] for s in cam["sections"]
                                  if s["section_code"] == "financial_analysis")
    resp = client.post(f"/api/cams/{cam['id']}/chat", json=body, headers=ANALYST)
    assert resp.status_code == 200, resp.text
    return client.sent[-1]


def test_the_hand_off_stores_the_block_on_the_memo(client, captured_audit):
    cam = _create(client, knowledge_block=BLOCK)
    assert _stored(cam["id"]) == BLOCK
    # nothing the memo answers with, and nothing it records, carries the text
    assert MARKER not in json.dumps(cam)
    assert MARKER not in json.dumps(client.get(f"/api/cams/{cam['id']}",
                                               headers=ANALYST).json())
    assert MARKER not in json.dumps(captured_audit)


@pytest.mark.parametrize("extra", [{}, {"knowledge_block": ""}], ids=["absent", "blank"])
def test_a_memo_handed_over_without_a_block_stores_none(client, extra):
    cam = _create(client, **extra)
    assert _stored(cam["id"]) is None


@pytest.mark.parametrize("scope", ["document", "section"])
def test_the_chat_sends_the_memo_block_when_switched_on(client, monkeypatch, scope):
    monkeypatch.setattr(output_main.settings, "knowledge_block_enabled", True)
    cam = _create(client, knowledge_block=BLOCK)
    assert _chat(client, cam, scope)["knowledge_block"] == BLOCK


@pytest.mark.parametrize("scope", ["document", "section"])
def test_the_chat_sends_no_block_when_switched_off(client, monkeypatch, scope):
    monkeypatch.setattr(output_main.settings, "knowledge_block_enabled", False)
    cam = _create(client, knowledge_block=BLOCK)
    assert "knowledge_block" not in _chat(client, cam, scope)


@pytest.mark.parametrize("scope", ["document", "section"])
def test_a_memo_written_before_the_block_existed_sends_none(client, monkeypatch, scope):
    monkeypatch.setattr(output_main.settings, "knowledge_block_enabled", True)
    cam = _create(client)
    assert _stored(cam["id"]) is None
    assert "knowledge_block" not in _chat(client, cam, scope)


def test_to_dict_is_unchanged(client):
    cam = _create(client, knowledge_block=BLOCK)
    with output_main.SessionLocal() as db:
        row = db.get(Cam, cam["id"])
        assert set(row.to_dict()) == CAM_KEYS
        assert MARKER not in json.dumps(row.to_dict())


def test_an_existing_database_gains_the_column(monkeypatch):
    added: list[tuple[str, dict]] = []
    monkeypatch.setattr(output_main, "ensure_columns",
                        lambda engine, table, columns: added.append((table, columns)))
    output_main.startup()
    cams = [columns for table, columns in added if table == "cams"]
    assert cams and cams[0].get("knowledge_block") == "TEXT"
