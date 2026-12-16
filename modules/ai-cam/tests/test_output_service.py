"""Output/editor service tests: CAM lifecycle, versioning/autosave, optimistic
locking, conversational suggestions (human-in-the-loop), finalisation, exports.

Cross-service calls (genai edit, document text) are monkeypatched — no other
service is running.
"""
from __future__ import annotations

import io
import re
import uuid
import zipfile

from docx import Document

import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_service_headers, make_user_headers

from cam.services.output import main as output_main

WATERMARK_TEXT = "AI-ASSISTED DRAFT"


@pytest.fixture
def client():
    with TestClient(output_main.app) as c:
        yield c


@pytest.fixture
def fake_genai(monkeypatch):
    """Capture genai payloads and return a deterministic edit proposal."""
    calls: list[dict] = []

    def _edit(payload: dict) -> dict:
        calls.append(payload)
        return {
            "proposed_content": payload["current_content"] + "\n\nRevised per instruction.",
            "rationale": "Tightened the wording as instructed.",
            "model": "mock", "usage": {"input_tokens": 10, "output_tokens": 5},
        }

    monkeypatch.setattr(output_main, "genai_edit", _edit)
    # signature mirrors the real one: the case id is mandatory, so a call site that
    # forgets to pin the read cannot typecheck past this fake either
    monkeypatch.setattr(output_main, "fetch_document_text",
                        lambda doc_id, case_id: f"text of {doc_id}")
    # the chat reads an attachment with its page map and meta (D-19), pinned the
    # same way; and no run answers for readings here
    monkeypatch.setattr(output_main, "fetch_document_extract",
                        lambda doc_id, case_id: _extract(f"text of {doc_id}"))
    monkeypatch.setattr(output_main, "fetch_run_readings",
                        lambda run_id, doc_ids, section_code=None: None)
    monkeypatch.setattr(output_main, "request_run_reading", lambda *a, **k: None)
    return calls


def _extract(text: str) -> dict:
    return {"text": text, "page_map": [], "text_chars": len(text), "extract_cuts": [],
            "empty_pages": [], "sha256": None, "no_text_reason": None}


def create_cam(client, created_by: str = "analyst1", case_id: str | None = None) -> dict:
    body = {
        "case_id": case_id or str(uuid.uuid4()),
        "run_id": str(uuid.uuid4()),
        "title": "CAM — Acme Industries Ltd",
        "template_key": "corporate_etb",
        "created_by": created_by,
        "sections": [
            {"section_code": "exec_summary", "name": "Executive Summary", "order": 1,
             "content": "Acme is a **leading** manufacturer.\n\n- Strong order book\n- Diversified clients",
             "fixed_format": False, "generated": True},
            {"section_code": "financials", "name": "Financial Analysis", "order": 2,
             "content": "### Key metrics\n\n| Metric | FY25 |\n|---|---|\n| Revenue | ₹1,200 Cr |\n| EBITDA | ₹180 Cr |",
             "fixed_format": True, "generated": True},
            {"section_code": "_deviations", "name": "Policy & RAC Deviations", "order": 98,
             "content": "1 deviation(s) against the applicable checklist.", "fixed_format": True,
             "generated": True},
            {"section_code": "_gaps", "name": "Data Gaps", "order": 99,
             "content": "- Missing: sanction letter", "fixed_format": True, "generated": True},
        ],
    }
    resp = client.post("/api/cams", json=body, headers=make_service_headers("orchestration"))
    assert resp.status_code == 201, resp.text
    return resp.json()


def section_by_code(cam: dict, code: str) -> dict:
    return next(s for s in cam["sections"] if s["section_code"] == code)


ANALYST1 = make_user_headers("analyst1", ["analyst"])
ANALYST2 = make_user_headers("analyst2", ["analyst"])
REVIEWER = make_user_headers("reviewer1", ["reviewer"])
AUDITOR = make_user_headers("auditor1", ["auditor"])


class TestCreateAndScoping:
    def test_service_create_returns_full_cam(self, client, captured_audit):
        cam = create_cam(client)
        assert cam["status"] == "draft"
        assert [s["section_code"] for s in cam["sections"]] == [
            "exec_summary", "financials", "_deviations", "_gaps"]
        exec_s = section_by_code(cam, "exec_summary")
        assert exec_s["current_version_no"] == 1
        assert "leading" in exec_s["content"]
        created = [e for e in captured_audit if e["action"] == "cam.created"]
        assert created and created[0]["detail"]["section_codes"] == [
            "exec_summary", "financials", "_deviations", "_gaps"]

    def test_user_cannot_create_cam(self, client):
        resp = client.post("/api/cams", json={}, headers=ANALYST1)
        assert resp.status_code == 403

    def test_analyst_own_scoping(self, client):
        cam = create_cam(client, created_by="analyst1")
        # creator sees it
        assert client.get(f"/api/cams/{cam['id']}", headers=ANALYST1).status_code == 200
        listed = client.get(f"/api/cams?case_id={cam['case_id']}", headers=ANALYST1).json()
        assert [c["id"] for c in listed] == [cam["id"]]
        # another analyst does not
        assert client.get(f"/api/cams/{cam['id']}", headers=ANALYST2).status_code == 404
        assert client.get(f"/api/cams?case_id={cam['case_id']}", headers=ANALYST2).json() == []
        # reviewer and auditor see all
        assert client.get(f"/api/cams/{cam['id']}", headers=REVIEWER).status_code == 200
        assert client.get(f"/api/cams/{cam['id']}", headers=AUDITOR).status_code == 200

    def test_first_version_source_generated(self, client):
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        versions = client.get(f"/api/cams/{cam['id']}/sections/{sec['id']}/versions",
                              headers=ANALYST1).json()
        assert len(versions) == 1
        assert versions[0]["source"] == "generated"
        assert versions[0]["created_by"] == "analyst1"


class TestEditingAndVersions:
    def test_edit_appends_version_over_generated_head(self, client, captured_audit):
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        resp = client.put(f"/api/cams/{cam['id']}/sections/{sec['id']}",
                          json={"content": "Edited body.", "base_version_no": 1},
                          headers=ANALYST1)
        assert resp.status_code == 200, resp.text
        version = resp.json()
        assert version["version_no"] == 2
        assert version["source"] == "manual"
        assert version["name"] is None
        assert version["content"] == "Edited body."
        got = client.get(f"/api/cams/{cam['id']}", headers=ANALYST1).json()
        assert section_by_code(got, "exec_summary")["content"] == "Edited body."
        edited = [e for e in captured_audit if e["action"] == "cam.section_edited"]
        assert edited[-1]["detail"] == {"section_code": "exec_summary", "version_no": 2, "named": False}

    def test_autosave_extends_the_open_session_then_a_named_save_appends(self, client):
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        # first unnamed save appends v2 (head is 'generated')
        v2 = client.put(url, json={"content": "draft one", "base_version_no": 1},
                        headers=ANALYST1).json()
        assert v2["version_no"] == 2
        # second unnamed save by the same user coalesces into v2
        again = client.put(url, json={"content": "draft two", "base_version_no": 2},
                           headers=ANALYST1)
        assert again.status_code == 200
        assert again.json()["version_no"] == 2
        assert again.json()["content"] == "draft two"
        versions = client.get(f"{url}/versions", headers=ANALYST1).json()
        assert [v["version_no"] for v in versions] == [2, 1]  # newest first
        v2_full = client.get(f"{url}/versions/2", headers=ANALYST1).json()
        assert v2_full["content"] == "draft two"
        # a named save appends a fresh version
        named = client.put(url, json={"content": "checkpoint", "version_name": "pre-review",
                                      "base_version_no": 2}, headers=ANALYST1).json()
        assert named["version_no"] == 3
        assert named["name"] == "pre-review"
        versions = client.get(f"{url}/versions", headers=ANALYST1).json()
        assert [v["version_no"] for v in versions] == [3, 2, 1]

    # ---------------------------------------------------------------- sessions
    #
    # Coalescing used to be unbounded: while the head was the same author's
    # unnamed manual version it stayed writable forever, so an analyst who edited
    # a section on Monday and came back on Tuesday wrote into Monday's row and
    # Monday's text was gone — with nothing in the history saying there had been
    # an earlier text at all. These pin the boundary from both sides.

    @staticmethod
    def _age_the_head(section_id: str, minutes: int) -> None:
        """Backdate the head version's last write, so the boundary is tested by
        moving the data rather than by waiting half an hour."""
        from datetime import timedelta

        from sqlalchemy import select

        from cam.common.db import utcnow
        from cam.services.output.models import CamSection, SectionVersion

        with output_main.SessionLocal() as db:
            section = db.get(CamSection, section_id)
            head = db.scalar(select(SectionVersion).where(
                SectionVersion.section_id == section_id,
                SectionVersion.version_no == section.current_version_no))
            stamp = utcnow().replace(tzinfo=None) - timedelta(minutes=minutes)
            head.updated_at = stamp
            head.created_at = stamp
            db.commit()

    def test_a_second_sitting_becomes_its_own_version(self, client):
        """The defect this fixes. Two sittings, two versions, and the first
        sitting's text is still readable."""
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        client.put(url, json={"content": "monday's text", "base_version_no": 1},
                   headers=ANALYST1)
        self._age_the_head(sec["id"], output_main.VERSION_SESSION_MINUTES + 1)

        tuesday = client.put(url, json={"content": "tuesday's text", "base_version_no": 2},
                             headers=ANALYST1).json()
        assert tuesday["version_no"] == 3
        assert client.get(f"{url}/versions/2", headers=ANALYST1).json()["content"] \
            == "monday's text"
        assert client.get(f"{url}/versions/3", headers=ANALYST1).json()["content"] \
            == "tuesday's text"

    def test_a_pause_inside_the_session_does_not_mint_a_version(self, client):
        """The other side of the boundary: a sitting is not fragmented by reading
        a document or taking a call."""
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        client.put(url, json={"content": "first", "base_version_no": 1}, headers=ANALYST1)
        self._age_the_head(sec["id"], output_main.VERSION_SESSION_MINUTES - 1)
        again = client.put(url, json={"content": "second", "base_version_no": 2},
                           headers=ANALYST1).json()
        assert again["version_no"] == 2
        assert [v["version_no"] for v in
                client.get(f"{url}/versions", headers=ANALYST1).json()] == [2, 1]

    def test_the_session_carries_its_span_not_one_timestamp(self, client):
        """`created_at` is when the sitting started and never moves; `updated_at`
        is its last write. The drawer reads the pair, so "edited over 40 minutes"
        is answerable."""
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        client.put(url, json={"content": "one", "base_version_no": 1}, headers=ANALYST1)
        self._age_the_head(sec["id"], 5)
        client.put(url, json={"content": "two", "base_version_no": 2}, headers=ANALYST1)
        head = next(v for v in client.get(f"{url}/versions", headers=ANALYST1).json()
                    if v["version_no"] == 2)
        assert head["updated_at"] > head["created_at"]

    def test_a_reviewer_editing_the_same_section_gets_their_own_version(self, client):
        """A session belongs to its author, so the trail says who wrote what even
        when two people work on one section minutes apart. The second editor is a
        reviewer rather than a second analyst because a CAM is own-scoped: another
        analyst cannot read it, let alone type into it."""
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        client.put(url, json={"content": "the analyst's text", "base_version_no": 1},
                   headers=ANALYST1)
        theirs = client.put(url, json={"content": "the reviewer's text", "base_version_no": 2},
                            headers=REVIEWER)
        assert theirs.status_code == 200, theirs.text
        assert theirs.json()["version_no"] == 3
        by_no = {v["version_no"]: v["created_by"]
                 for v in client.get(f"{url}/versions", headers=ANALYST1).json()}
        assert by_no[2] == "analyst1" and by_no[3] == "reviewer1"
        # ...and the analyst's text is still there to go back to
        assert client.get(f"{url}/versions/2", headers=ANALYST1).json()["content"] \
            == "the analyst's text"

    def test_a_named_version_is_never_written_over(self, client):
        """Naming a version is how an analyst marks a point to come back to, so
        the next keystroke must not consume it."""
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        client.put(url, json={"content": "checkpoint", "version_name": "pre-review",
                              "base_version_no": 1}, headers=ANALYST1)
        after = client.put(url, json={"content": "kept typing", "base_version_no": 2},
                           headers=ANALYST1).json()
        assert after["version_no"] == 3
        assert client.get(f"{url}/versions/2", headers=ANALYST1).json()["content"] \
            == "checkpoint"

    # ---------------------------------------------------------------- restore
    def test_restore_appends_and_keeps_what_it_restored_away_from(self, client):
        """Restoring is not rewinding. The version restored away from stays in
        the history: rewinding would delete a state a reviewer may already have
        read, from a record the audit trail says is complete."""
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        client.put(url, json={"content": "the good text", "base_version_no": 1},
                   headers=ANALYST1)
        self._age_the_head(sec["id"], output_main.VERSION_SESSION_MINUTES + 1)
        client.put(url, json={"content": "the regrettable text", "base_version_no": 2},
                   headers=ANALYST1)

        restored = client.post(f"{url}/versions/2/restore", headers=ANALYST1)
        assert restored.status_code == 200, restored.text
        body = restored.json()
        assert body["version_no"] == 4
        assert body["content"] == "the good text"
        assert body["name"] == "Restored from v2"
        # ...and v3 is still there, with its text
        assert client.get(f"{url}/versions/3", headers=ANALYST1).json()["content"] \
            == "the regrettable text"
        assert [v["version_no"] for v in
                client.get(f"{url}/versions", headers=ANALYST1).json()] == [4, 3, 2, 1]
        # the section now reads as the restored text
        got = client.get(f"/api/cams/{cam['id']}", headers=ANALYST1).json()
        assert section_by_code(got, "exec_summary")["content"] == "the good text"

    def test_a_restored_version_is_not_joined_by_the_next_keystroke(self, client):
        """It is named, so the save after it appends rather than overwriting the
        thing just recovered."""
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        client.put(url, json={"content": "v2 text", "base_version_no": 1}, headers=ANALYST1)
        restored = client.post(f"{url}/versions/1/restore", headers=ANALYST1).json()
        after = client.put(url, json={"content": "typing on", "base_version_no": restored["version_no"]},
                           headers=ANALYST1).json()
        assert after["version_no"] == restored["version_no"] + 1

    def test_restoring_the_current_version_is_refused(self, client):
        """Otherwise it appends a duplicate of the head and calls it a restore,
        which puts a row in the history that records nothing."""
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        resp = client.post(f"{url}/versions/1/restore", headers=ANALYST1)
        assert resp.status_code == 422, resp.text
        assert "already the current version" in resp.text
        # once there is something to go back FROM, the same call works
        client.put(url, json={"content": "newer", "base_version_no": 1}, headers=ANALYST1)
        assert client.post(f"{url}/versions/1/restore", headers=ANALYST1).status_code == 200

    def test_restore_is_refused_on_a_finalised_memo(self, client):
        """A signed memo is immutable and there is no reopen, so recovering an
        earlier text into one would put content in front of a committee that the
        finalisation event does not cover."""
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        client.put(url, json={"content": "before signing", "base_version_no": 1},
                   headers=ANALYST1)
        assert client.post(f"/api/cams/{cam['id']}/finalise",
                           headers=ANALYST1).status_code == 200
        resp = client.post(f"{url}/versions/1/restore", headers=ANALYST1)
        assert resp.status_code == 409, resp.text

    def test_restore_is_refused_on_a_generated_section(self, client):
        """`_gaps` and `_deviations` are rendered by the pipeline and refused by
        every edit path. Restore is an edit path."""
        cam = create_cam(client)
        gaps = section_by_code(cam, "_gaps")
        resp = client.post(
            f"/api/cams/{cam['id']}/sections/{gaps['id']}/versions/1/restore",
            headers=ANALYST1)
        assert resp.status_code == 422, resp.text

    def test_restore_is_audited_with_what_it_came_from(self, client, captured_audit):
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        client.put(url, json={"content": "later", "base_version_no": 1}, headers=ANALYST1)
        client.post(f"{url}/versions/1/restore", headers=ANALYST1)
        event = [e for e in captured_audit if e["action"] == "cam.section_restored"][-1]
        assert event["detail"]["restored_from"] == 1
        assert event["detail"]["section_code"] == "exec_summary"
        assert event["actor"] == "analyst1"

    def test_stale_base_version_conflicts(self, client):
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        client.put(url, json={"content": "newer", "base_version_no": 1}, headers=ANALYST1)
        resp = client.put(url, json={"content": "stale write", "base_version_no": 1},
                          headers=ANALYST1)
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "conflict"

    def test_gap_trailer_never_editable(self, client):
        cam = create_cam(client)
        gaps = section_by_code(cam, "_gaps")
        resp = client.put(f"/api/cams/{cam['id']}/sections/{gaps['id']}",
                          json={"content": "sneaky", "base_version_no": 1}, headers=ANALYST1)
        assert resp.status_code == 422

    def test_deviations_section_never_editable(self, client):
        cam = create_cam(client)
        dev = section_by_code(cam, "_deviations")
        resp = client.put(f"/api/cams/{cam['id']}/sections/{dev['id']}",
                          json={"content": "sneaky", "base_version_no": 1}, headers=ANALYST1)
        assert resp.status_code == 422
        assert "never editable" in resp.json()["error"]["message"]

    def test_diff_endpoint(self, client):
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"
        client.put(url, json={"content": "New body line.", "base_version_no": 1},
                   headers=ANALYST1)
        diff = client.get(f"{url}/diff?from=1&to=2", headers=ANALYST1).json()["diff"]
        assert "--- v1" in diff and "+++ v2" in diff
        assert any(line.startswith("-") for line in diff.splitlines()[2:])
        assert "+New body line." in diff

    def test_regeneration_version_service_only(self, client, captured_audit):
        cam = create_cam(client)
        sec = section_by_code(cam, "financials")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}/versions"
        # user tokens may not post regenerated content
        assert client.post(url, json={"content": "x", "source": "regeneration"},
                           headers=ANALYST1).status_code == 403
        resp = client.post(url, json={"content": "Regenerated table.", "source": "regeneration"},
                           headers=make_service_headers("orchestration"))
        assert resp.status_code == 201, resp.text
        version = resp.json()
        assert version["version_no"] == 2
        assert version["source"] == "regeneration"
        assert version["created_by"] == "svc:orchestration"
        got = client.get(f"/api/cams/{cam['id']}", headers=ANALYST1).json()
        assert section_by_code(got, "financials")["content"] == "Regenerated table."
        edited = [e for e in captured_audit if e["action"] == "cam.section_edited"]
        assert edited[-1]["detail"]["source"] == "regeneration"


class TestTheThreeWaysChatCouldSilentlyBeWrong:
    """Three defects found by reading the chat path end to end, each a SILENT
    wrong answer on a credit file rather than an error.

    All three shared a shape: the endpoint trusted something it had not checked —
    the client's document ids, the model's output, and the section's version — and
    every one of them was checked somewhere else in the same file.
    """

    # ----------------------------------------- 1. accepting over a hand edit
    def test_accepting_a_stale_proposal_is_refused_rather_than_overwriting(
            self, client, fake_genai):
        """The worst of the three. Ask for a proposal, improve the section by hand
        while thinking about it, accept — and the analyst's own text was gone,
        replaced by the model's rewrite of the text as it stood BEFORE the edit.
        No conflict, no warning. `edit_section` has refused a stale base since
        FR-E09; this path had no equivalent."""
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        url = f"/api/cams/{cam['id']}/sections/{sec['id']}"

        chat = client.post(f"/api/cams/{cam['id']}/chat",
                           json={"scope": "section", "section_id": sec["id"],
                                 "message": "tighten this"}, headers=ANALYST1)
        assert chat.status_code == 200, chat.text
        suggestion = chat.json()["suggestion"]
        assert suggestion["base_version_no"] == 1

        # ...and now the analyst types something better themselves
        client.put(url, json={"content": "THE ANALYST'S OWN BETTER TEXT",
                              "base_version_no": 1}, headers=ANALYST1)

        resp = client.post(
            f"/api/cams/{cam['id']}/suggestions/{suggestion['id']}/accept",
            headers=ANALYST1)
        assert resp.status_code == 409, resp.text
        assert "revises v1" in resp.text and "now at v2" in resp.text

        # the hand edit survived, which is the whole point
        got = client.get(f"/api/cams/{cam['id']}", headers=ANALYST1).json()
        assert section_by_code(got, "exec_summary")["content"] \
            == "THE ANALYST'S OWN BETTER TEXT"

    def test_a_fresh_proposal_still_accepts(self, client, fake_genai):
        """The guard must not make the feature unusable: with nothing changed in
        between, accept works exactly as before."""
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        chat = client.post(f"/api/cams/{cam['id']}/chat",
                           json={"scope": "section", "section_id": sec["id"],
                                 "message": "tighten this"}, headers=ANALYST1).json()
        resp = client.post(
            f"/api/cams/{cam['id']}/suggestions/{chat['suggestion']['id']}/accept",
            headers=ANALYST1)
        assert resp.status_code == 200, resp.text
        assert resp.json()["new_version"]["source"] == "chat_suggestion"

    def test_a_stale_proposal_can_still_be_rejected(self, client, fake_genai):
        """Refusing to accept must leave a way out, or a stale proposal blocks
        finalisation forever — `finalise` refuses over anything still pending."""
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        chat = client.post(f"/api/cams/{cam['id']}/chat",
                           json={"scope": "section", "section_id": sec["id"],
                                 "message": "tighten this"}, headers=ANALYST1).json()
        client.put(f"/api/cams/{cam['id']}/sections/{sec['id']}",
                   json={"content": "moved on", "base_version_no": 1}, headers=ANALYST1)
        sid = chat["suggestion"]["id"]
        assert client.post(f"/api/cams/{cam['id']}/suggestions/{sid}/reject",
                           json={"reason": "superseded by my own edit"},
                           headers=ANALYST1).status_code == 200
        assert client.post(f"/api/cams/{cam['id']}/finalise",
                           headers=ANALYST1).status_code == 200

    # ------------------------------- 2. reading another borrower's document
    def test_an_attachment_read_is_pinned_to_this_memos_transaction(
            self, client, fake_genai, monkeypatch):
        """The ids arrive from the CLIENT and are read with a SERVICE token, and
        the document service waives analyst own-scoping for service principals —
        so an unpinned read was as wide as the whole corpus. The UI cannot do it
        (it uploads to the case first); the API is the boundary, not the UI."""
        seen: list[tuple[str, str]] = []
        monkeypatch.setattr(output_main, "fetch_document_text",
                            lambda doc_id, case_id: seen.append((doc_id, case_id)) or "text")
        monkeypatch.setattr(output_main, "fetch_document_extract",
                            lambda doc_id, case_id: seen.append((doc_id, case_id))
                            or _extract("text"))
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        client.post(f"/api/cams/{cam['id']}/chat",
                    json={"scope": "section", "section_id": sec["id"],
                          "message": "use this", "attached_document_ids": ["doc-a", "doc-b"]},
                    headers=ANALYST1)
        assert seen == [("doc-a", cam["case_id"]), ("doc-b", cam["case_id"])]

    def test_the_pin_is_mandatory_in_the_helpers_signature(self):
        """A boundary a call site can forget is a boundary that gets forgotten, so
        `case_id` is positional and required rather than an optional keyword."""
        import inspect

        for helper in (output_main.fetch_document_text, output_main.fetch_document_extract):
            sig = inspect.signature(helper)
            assert list(sig.parameters) == ["doc_id", "case_id"]
            assert all(p.default is inspect.Parameter.empty
                       for p in sig.parameters.values())

    # --------------------------------------- 3. one click from a blank section
    def test_an_empty_proposal_becomes_a_message_not_a_deletion(
            self, client, monkeypatch):
        """With no guard, an empty model reply produced a suggestion whose diff
        deleted the whole section, described to the analyst as "Proposed revision
        attached as a tracked suggestion" — and it blocked finalise until somebody
        decided on it."""
        monkeypatch.setattr(output_main, "genai_edit", lambda payload: {
            "proposed_content": "   \n  ", "rationale": "", "model": "mock", "usage": {}})
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        before = section_by_code(cam, "exec_summary")["content"]
        resp = client.post(f"/api/cams/{cam['id']}/chat",
                           json={"scope": "section", "section_id": sec["id"],
                                 "message": "rewrite this"}, headers=ANALYST1)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["suggestion"] is None
        assert "nothing to propose" in body["reply"]["content"]
        # nothing pending, so the memo can still be signed
        assert client.get(f"/api/cams/{cam['id']}/suggestions?status=pending",
                          headers=ANALYST1).json() == []
        # ...and the section is untouched
        got = client.get(f"/api/cams/{cam['id']}", headers=ANALYST1).json()
        assert section_by_code(got, "exec_summary")["content"] == before

    def test_an_empty_proposal_already_in_the_store_cannot_be_accepted(
            self, client, fake_genai):
        """Defence in depth: rows written before the guard above existed."""
        from cam.services.output.models import Suggestion

        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        with output_main.SessionLocal() as db:
            s = Suggestion(cam_id=cam["id"], section_id=sec["id"],
                           instruction="legacy", proposed_content="", diff="",
                           base_version_no=1)
            db.add(s)
            db.commit()
            sid = s.id
        resp = client.post(f"/api/cams/{cam['id']}/suggestions/{sid}/accept",
                           headers=ANALYST1)
        assert resp.status_code == 422, resp.text
        assert "no replacement text" in resp.text


class TestChatAndSuggestions:
    def test_section_chat_creates_pending_suggestion(self, client, fake_genai, captured_audit):
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        resp = client.post(f"/api/cams/{cam['id']}/chat",
                           json={"scope": "section", "section_id": sec["id"],
                                 "message": "Make it crisper",
                                 "attached_document_ids": ["doc-77"]},
                           headers=ANALYST1)
        assert resp.status_code == 200, resp.text
        out = resp.json()
        # genai payload per contracts.md §6 /edit
        payload = fake_genai[0]
        assert payload["instruction"] == "Make it crisper"
        assert payload["scope"] == "section"
        assert payload["current_content"] == sec["content"]
        assert payload["preferences"] is None
        assert payload["grounding_docs"] == [
            {"doctype_code": "chat_attachment", "label": "doc-77", "text": "text of doc-77"}]
        # transcript persisted
        assert out["message"]["role"] == "user"
        assert out["message"]["attached_document_ids"] == ["doc-77"]
        assert out["reply"]["role"] == "assistant"
        assert out["reply"]["content"] == "Tightened the wording as instructed."
        history = client.get(f"/api/cams/{cam['id']}/chat?section_id={sec['id']}",
                             headers=ANALYST1).json()
        assert [m["role"] for m in history] == ["user", "assistant"]
        # suggestion pending with a real diff; document untouched (FR-E06)
        sug = out["suggestion"]
        assert sug["status"] == "pending"
        assert "+Revised per instruction." in sug["diff"]
        got = client.get(f"/api/cams/{cam['id']}", headers=ANALYST1).json()
        assert section_by_code(got, "exec_summary")["content"] == sec["content"]
        pending = client.get(f"/api/cams/{cam['id']}/suggestions?status=pending",
                             headers=ANALYST1).json()
        assert [s["id"] for s in pending] == [sug["id"]]
        actions = [e["action"] for e in captured_audit]
        assert "cam.chat_message" in actions and "cam.suggestion_created" in actions

    def test_accept_applies_as_new_version(self, client, fake_genai):
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        sug = client.post(f"/api/cams/{cam['id']}/chat",
                          json={"scope": "section", "section_id": sec["id"],
                                "message": "Sharpen"},
                          headers=ANALYST1).json()["suggestion"]
        resp = client.post(f"/api/cams/{cam['id']}/suggestions/{sug['id']}/accept",
                           headers=ANALYST1)
        assert resp.status_code == 200, resp.text
        out = resp.json()
        assert out["suggestion"]["status"] == "accepted"
        assert out["suggestion"]["decided_by"] == "analyst1"
        assert out["new_version"]["version_no"] == 2
        assert out["new_version"]["source"] == "chat_suggestion"
        got = client.get(f"/api/cams/{cam['id']}", headers=ANALYST1).json()
        assert section_by_code(got, "exec_summary")["content"] == sug["proposed_content"]
        # cannot double-decide
        assert client.post(f"/api/cams/{cam['id']}/suggestions/{sug['id']}/accept",
                           headers=ANALYST1).status_code == 409

    def test_reject_leaves_content_untouched(self, client, fake_genai):
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        sug = client.post(f"/api/cams/{cam['id']}/chat",
                          json={"scope": "section", "section_id": sec["id"],
                                "message": "Rewrite"},
                          headers=ANALYST1).json()["suggestion"]
        resp = client.post(f"/api/cams/{cam['id']}/suggestions/{sug['id']}/reject",
                           json={"reason": "hallucinated figures"}, headers=ANALYST1)
        assert resp.status_code == 200
        assert resp.json()["suggestion"]["status"] == "rejected"
        got = client.get(f"/api/cams/{cam['id']}", headers=ANALYST1).json()
        assert section_by_code(got, "exec_summary")["content"] == sec["content"]
        rejected = client.get(f"/api/cams/{cam['id']}/suggestions?status=rejected",
                              headers=ANALYST1).json()
        assert [s["id"] for s in rejected] == [sug["id"]]

    def test_document_scope_chat_is_advisory_only(self, client, fake_genai):
        cam = create_cam(client)
        resp = client.post(f"/api/cams/{cam['id']}/chat",
                           json={"scope": "document", "message": "What risks stand out?"},
                           headers=ANALYST1)
        assert resp.status_code == 200
        out = resp.json()
        assert out["suggestion"] is None
        assert out["reply"]["role"] == "assistant"
        # whole document (sections joined with markdown headers) went to genai
        payload = fake_genai[0]
        assert "## Executive Summary" in payload["current_content"]
        assert "## Financial Analysis" in payload["current_content"]
        assert client.get(f"/api/cams/{cam['id']}/suggestions?status=pending",
                          headers=ANALYST1).json() == []
        # ...and it is asked for an ANSWER, not a revision. A document-scoped
        # message creates no suggestion, so a revision could never be applied —
        # and the reply is printed to the analyst, so asking for one meant "what
        # are the key risks?" came back as a rewritten memo dressed as an answer.
        assert payload["scope"] == "document"


class TestFinaliseAndExport:
    def test_finalise_blocked_by_pending_suggestion_then_locks_cam(
            self, client, fake_genai, captured_audit):
        cam = create_cam(client)
        sec = section_by_code(cam, "exec_summary")
        sug = client.post(f"/api/cams/{cam['id']}/chat",
                          json={"scope": "section", "section_id": sec["id"],
                                "message": "Polish"},
                          headers=ANALYST1).json()["suggestion"]
        blocked = client.post(f"/api/cams/{cam['id']}/finalise", headers=ANALYST1)
        assert blocked.status_code == 409
        client.post(f"/api/cams/{cam['id']}/suggestions/{sug['id']}/reject",
                    json={"reason": "not needed"}, headers=ANALYST1)
        done = client.post(f"/api/cams/{cam['id']}/finalise", headers=ANALYST1)
        assert done.status_code == 200, done.text
        assert done.json()["status"] == "final"
        assert done.json()["finalised_by"] == "analyst1"
        assert done.json()["finalised_at"]
        assert any(e["action"] == "cam.finalised" for e in captured_audit)
        # already final
        assert client.post(f"/api/cams/{cam['id']}/finalise",
                           headers=ANALYST1).status_code == 409
        # editing and chat are locked
        edit = client.put(f"/api/cams/{cam['id']}/sections/{sec['id']}",
                          json={"content": "late edit", "base_version_no": 2},
                          headers=ANALYST1)
        assert edit.status_code == 409
        chat = client.post(f"/api/cams/{cam['id']}/chat",
                           json={"scope": "document", "message": "hi"}, headers=ANALYST1)
        assert chat.status_code == 409

    def test_docx_export_with_watermark_lifecycle(self, client, captured_audit):
        cam = create_cam(client)
        resp = client.get(f"/api/cams/{cam['id']}/export.docx", headers=ANALYST1)
        assert resp.status_code == 200
        assert resp.content[:4] == b"PK\x03\x04"  # zip magic
        # The name says WHICH memo: it was `CAM_<8 hex>.docx`, so two exports
        # of one case — one signed, one a later draft — arrived in an inbox
        # indistinguishable from each other. The id stays on the end because it
        # is what makes the name unique.
        disposition = resp.headers["content-disposition"]
        assert f"_{cam['id'][:8]}.docx" in disposition
        assert "Acme_Industries_Ltd" in disposition
        assert "attachment" in resp.headers["content-disposition"]
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            document_xml = zf.read("word/document.xml").decode("utf-8")
            header_xml = "".join(zf.read(n).decode("utf-8") for n in zf.namelist()
                                 if n.startswith("word/header"))
        assert WATERMARK_TEXT in document_xml  # draft banner (FR-E08)
        assert WATERMARK_TEXT in header_xml  # page-header watermark
        assert "Executive Summary" in document_xml
        assert "Disclosed data gaps" in document_xml  # gap trailer always rendered
        assert any(e["action"] == "cam.exported" and e["detail"]["format"] == "docx"
                   and e["detail"]["house_template"] is None
                   for e in captured_audit)
        # finalise -> watermark drops from a fresh export
        assert client.post(f"/api/cams/{cam['id']}/finalise",
                           headers=ANALYST1).status_code == 200
        final = client.get(f"/api/cams/{cam['id']}/export.docx", headers=ANALYST1)
        with zipfile.ZipFile(io.BytesIO(final.content)) as zf:
            final_xml = zf.read("word/document.xml").decode("utf-8")
            final_headers = "".join(zf.read(n).decode("utf-8") for n in zf.namelist()
                                    if n.startswith("word/header"))
        assert WATERMARK_TEXT not in final_xml
        assert WATERMARK_TEXT not in final_headers

    def test_the_generic_render_resolves_emphasis_rather_than_printing_markers(self, client):
        """The worker's own trailers carry `*italic*` and `_italic_`, and both
        renderers used to write the markers out literally — asterisks in a document
        going to a credit committee. A section code in the same prose must keep its
        underscores, which is the failure the other direction."""
        cam = create_cam(client)
        section = section_by_code(cam, "exec_summary")
        client.put(
            f"/api/cams/{cam['id']}/sections/{section['id']}",
            json={"content": "The **Key Account Plan** holds.\n\n"
                             "*Trade volumes remain below plan.*\n\n"
                             "Grounded on annual_report and financial_spreads.",
                  "base_version_no": section["current_version_no"]},
            headers=ANALYST1)
        resp = client.get(f"/api/cams/{cam['id']}/export.docx", headers=ANALYST1)
        doc = Document(io.BytesIO(resp.content))

        bold = next(p for p in doc.paragraphs if "Key Account Plan" in p.text)
        assert "**" not in bold.text
        assert [r.text for r in bold.runs if r.bold] == ["Key Account Plan"]

        ital = next(p for p in doc.paragraphs if "Trade volumes" in p.text)
        assert "*" not in ital.text, ital.text
        assert [r.text for r in ital.runs if r.italic] == ["Trade volumes remain below plan."]

        codes = next(p for p in doc.paragraphs if "Grounded on" in p.text)
        assert codes.text == "Grounded on annual_report and financial_spreads."

    def test_pdf_export(self, client, captured_audit):
        cam = create_cam(client)
        resp = client.get(f"/api/cams/{cam['id']}/export.pdf", headers=ANALYST1)
        assert resp.status_code == 200
        assert resp.content[:5] == b"%PDF-"
        # The name says WHICH memo: it was `CAM_<8 hex>.pdf`, so two exports
        # of one case — one signed, one a later draft — arrived in an inbox
        # indistinguishable from each other. The id stays on the end because it
        # is what makes the name unique.
        disposition = resp.headers["content-disposition"]
        assert f"_{cam['id'][:8]}.pdf" in disposition
        assert "Acme_Industries_Ltd" in disposition
        assert any(e["action"] == "cam.exported" and e["detail"]["format"] == "pdf"
                   and e["detail"]["house_template"] is None
                   for e in captured_audit)

    def test_export_requires_download_capability(self, client):
        cam = create_cam(client)
        # auditor has no cam:download
        assert client.get(f"/api/cams/{cam['id']}/export.pdf",
                          headers=AUDITOR).status_code == 403


class TestDocumentScopeAnswers:
    """A document-scoped message is a QUESTION about the draft, not an edit to it."""

    def test_the_model_is_asked_to_answer_and_not_to_rewrite(self):
        from cam.services.genai.assembly import build_edit_user
        doc = build_edit_user("## A\nbody", "What are the key risks?", "document", [])
        assert "ANSWER the analyst in prose" in doc
        assert "Do NOT rewrite the draft" in doc
        # section scope is unchanged: its output lands as a tracked suggestion, so a
        # revision is exactly what it should return
        sec = build_edit_user("## A\nbody", "Shorten it", "section", [])
        assert "Return ONLY the full revised markdown content" in sec
        assert "ANSWER the analyst" not in sec

    def test_the_offline_model_answers_without_returning_the_draft(self):
        """Found live on the showcase CAM. The offline provider fell through to its
        reformat branch and returned the whole memo, which the endpoint then printed
        as the assistant's reply — the entire document in the chat panel dressed as
        an answer to 'what are the key risks?'."""
        from cam.common.config import get_settings
        from cam.services.genai.providers import MockProvider

        draft = ("## Key Risks and Mitigants\n"
                 "Concentration risk: 62% of revenue comes from two Gulf carriers.\n"
                 "## Financial Analysis\n"
                 "Gross leverage of 3.05x against a covenant of 3.5x.\n")
        provider = MockProvider(get_settings("tests"))
        out = provider.edit({"current_content": draft, "scope": "document",
                             "instruction": "What are the key risks?"}, "s", "u").content
        assert draft.strip() not in out                      # the draft is not echoed
        assert "Key Risks and Mitigants" in out              # the section is located
        assert "Offline model" in out                        # and the reply says so

        # a question the draft does not settle is answered as such, not filled in
        miss = provider.edit({"current_content": draft, "scope": "document",
                              "instruction": "What is the pilot roster headcount?"},
                             "s", "u").content
        assert "does not appear to address that" in miss
        assert "Nothing here has been inferred" in miss

    def test_the_answer_quotes_content_and_not_the_section_scaffolding(self):
        """Found live, twice. My own section parser joined body lines with a space
        before filtering, which destroyed the line structure the provenance filter
        needs — so the quote came back as the section's source list."""
        from cam.common.config import get_settings
        from cam.services.genai.providers import MockProvider
        draft = ("## Key Risks and Mitigants\n"
                 "### GAS Ground Handling LLC\n"
                 "Assessment of GAS Ground Handling LLC (Aviation), grounded on the following "
                 "sources: Section output · Financial Analysis (Historical and Interim "
                 "Accounts; required at least annually) — X.\n"
                 "Concentration risk: 62% of revenue comes from two Gulf carriers.\n")
        out = MockProvider(get_settings("tests")).edit(
            {"current_content": draft, "scope": "document",
             "instruction": "What are the key risks?"}, "s", "u").content
        assert "Concentration risk: 62% of revenue comes from two Gulf carriers." in out
        assert "grounded on the following sources" not in out
        assert "### GAS Ground Handling LLC" not in out

    def test_the_quote_is_the_answer_and_not_the_grounding_preamble(self):
        """Every offline section opens "Assessment of X, grounded on …". Quoted
        back, that says which documents were read, not what the section says — so
        the first live answer cited the source list instead of the finding."""
        from cam.services.genai.providers import _substantive_sentence
        body = ("Assessment of Acme (Steel), grounded on the following sources: a, b.\n"
                "Gross leverage of 3.05x against a covenant of 3.5x. EBITDA margin 16.9%.")
        assert _substantive_sentence(body) == (
            "Gross leverage of 3.05x against a covenant of 3.5x.")

        # Found live on the second try. The provenance line names SECTIONS, and one
        # of the bank's section names contains a semicolon — so splitting into
        # sentences first cut the source list into fragments that no longer looked
        # like a preamble, and the quote became the tail of the source list. The
        # line is discarded whole, before any splitting.
        with_semicolon = (
            "Assessment of Gulf Aviation (Aviation), grounded on the following sources: "
            "Section output · Financial Analysis (Historical and Interim Accounts; "
            "required at least annually) — Gulf Aviation, Section output · Group Strategy.\n"
            "Concentration risk: 62% of revenue comes from two Gulf carriers.")
        assert _substantive_sentence(with_semicolon) == (
            "Concentration risk: 62% of revenue comes from two Gulf carriers.")

        # A per-entity section opens with the party's sub-heading. It is structure,
        # not content, and glued to the front of the quote it read as part of it.
        assert _substantive_sentence(
            "### GAS Ground Handling LLC\n"
            "Assessment of GAS Ground Handling LLC, grounded on the following sources: a.\n"
            "Concentration risk: 62% of revenue comes from two Gulf carriers.") == (
            "Concentration risk: 62% of revenue comes from two Gulf carriers.")

        # the length floor is a PREFERENCE: applied as a filter it dropped a short
        # sentence that WAS the answer and fell back to the whole body
        assert _substantive_sentence("Assessment of Acme, grounded on x.\n"
                                     "Leverage 3.05x versus 3.5x.") == (
            "Leverage 3.05x versus 3.5x.")
        # a figure is preferred, but prose is returned where there is none
        assert _substantive_sentence(
            "Assessment of Acme, grounded on a.\n"
            "No adverse findings were recorded in the period under review.") == (
            "No adverse findings were recorded in the period under review.")
        # nothing but preamble: it is returned rather than invented around
        assert _substantive_sentence("Assessment of Acme, grounded on a.") == (
            "Assessment of Acme, grounded on a.")
        assert _substantive_sentence("") == "(no content)"

    def test_section_scope_still_proposes_a_revision(self):
        from cam.common.config import get_settings
        from cam.services.genai.providers import MockProvider
        provider = MockProvider(get_settings("tests"))
        out = provider.edit({"current_content": "One. Two. Three. Four.",
                             "scope": "section", "instruction": "Shorten this"},
                            "s", "u")
        assert "Shortened the content" in out.rationale
        assert "Offline model" not in out.content


def test_the_warning_before_the_click_moved_with_the_review(client):
    """This pinned the suggestion card in the chat rail. The card is gone — a
    proposal is now reviewed in the document column (ADR-0028) — and the
    guarantee moved with it rather than lapsing: staleness and arithmetic still
    disable accept BEFORE the click.

    The detail lives in tests/test_revision_review.py, which pins both links of
    the composition. What has to stay HERE is that nothing put the old surface
    back: a diff in the 372px rail, or an accept offered without the change on
    screen.
    """
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1] / "frontend" / "src" / "pages" / "cams"
    assert not (root / "SuggestionCard.tsx").exists()
    panel = (root / "ChatPanel.tsx").read_text()
    assert "DiffView" not in panel, "the unified diff is back in the assistant rail"
    assert "/accept" not in panel, "accept is offered without the change on screen"
