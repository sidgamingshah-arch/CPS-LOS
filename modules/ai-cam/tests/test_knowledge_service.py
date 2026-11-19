"""The knowledge base in the document service (spec §1, §2, §5 to §8).

An admin uploads a file or names a finalised memo; the model writes generic
notes from its text; the platform screens them, merges them into the sector's
guide, screens again, and shows the admin the guide before and after. On
acceptance a new version is saved, and the text and the notes are gone.

Offline throughout (D-6): the published industries, the knowledge template,
the memo and the two genai routes are scripted doubles in `knowledge.clients`,
and the background work runs inline. Every name here is invented.
"""
from __future__ import annotations

import copy
import hashlib
import io
import json
import logging
import os
import pathlib
import types
import uuid

import docx
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from cam.common.errors import ApiError
from cam.services.document import main as doc_main
from cam.services.document import storage
from cam.services.document.knowledge import block, clients, extract, screen, service
from cam.services.document.knowledge.models import (KnowledgeGuide, KnowledgeGuideVersion,
                                                    KnowledgeUpload)
from cam.services.document.models import Case, Party
from cam.services.document.vaf import EICAR_SIGNATURE
from tests.conftest import make_service_headers, make_user_headers

ADMIN = make_user_headers("kb-admin", ["business_admin"])
ANALYST = make_user_headers("analyst1", ["analyst"])
REVIEWER = make_user_headers("reviewer1", ["reviewer"])
AUDITOR = make_user_headers("auditor1", ["auditor"])
IT_ADMIN = make_user_headers("itadmin1", ["it_admin"])
SERVICE = make_service_headers("orchestration")

NAME = screen.PLACEHOLDERS["name"]
SECTIONS = [
    {"code": "financial_analysis", "name": "Financial Analysis",
     "purpose": "How the borrower's accounts are read."},
    {"code": "industry_overview", "name": "Industry Overview",
     "purpose": "The market the borrower trades in."},
]
UPLOAD_KEYS = {"id", "reference", "kind", "source", "scope", "sector_code", "industry_code",
               "guide_id", "guide_name", "product", "country", "year", "status", "stage",
               "failure_code", "failure_detail", "sha256", "size_bytes", "extension", "chunks",
               "chars", "base_version_no", "accepted_version_no", "source_cam_id", "created_by",
               "created_at", "updated_at", "decided_by", "decided_at", "decision_note",
               "notes_available", "edit_summary"}


# ================================================================ doubles
def _notes_double(bench, request):
    """The model's notes, scripted by the source text: a line `code: words`
    becomes the note `- words` for that section, and `overview: words` an
    overview note. Lines naming no requested section are left out."""
    bench.notes_calls.append(copy.deepcopy(request))
    if bench.notes_reply is not None:
        return bench.notes_reply(request)
    codes = {s["code"] for s in request["sections"]}
    notes = {"overview": "", "sections": {}}
    for line in request["text"].splitlines():
        key, sep, value = line.partition(":")
        key, value = key.strip(), value.strip()
        if not sep or not value:
            continue
        if key == "overview":
            notes["overview"] += f"- {value}\n"
        elif key in codes:
            notes["sections"][key] = notes["sections"].get(key, "") + f"- {value}\n"
    return {"notes": notes, "dropped_codes": [], "parse_ok": True, "model": "mock",
            "usage": {}, "offline": True}


def _merge_double(bench, request):
    """Keeps every current line and adds the new ones, as the mock does."""
    bench.merge_calls.append(copy.deepcopy(request))
    if bench.merge_reply is not None:
        return bench.merge_reply(request)
    current, notes = request["current"], request["notes"]
    have = {line.strip() for line in current.splitlines()}
    extra = [line for line in notes.splitlines() if line.strip() and line.strip() not in have]
    text = current + ("\n" + "\n".join(extra) if extra else "")
    return {"text": text, "parse_ok": True, "model": "mock", "usage": {}, "offline": True}


@pytest.fixture
def kb(monkeypatch):
    """A sector of its own for each test, so guides and versions start empty,
    with the master reads, the memo read and the model calls scripted."""
    sector = f"s{uuid.uuid4().hex[:12]}"
    bench = types.SimpleNamespace(
        sector=sector, industry=f"i{uuid.uuid4().hex[:12]}", guide_id=f"sector-{sector}",
        published=None, template=None, known=[], memos={},
        notes_calls=[], merge_calls=[], notes_reply=None, merge_reply=None)
    bench.published = [{"sector_code": sector, "sector_name": "Example Sector",
                        "industry_code": bench.industry, "industry_name": "Example Industry"}]
    bench.template = {"template_key": "kb-template", "template_version": 1,
                      "sections": copy.deepcopy(SECTIONS)}

    def published_industries():
        if isinstance(bench.published, Exception):
            raise bench.published
        return copy.deepcopy(bench.published)

    def knowledge_template():
        if isinstance(bench.template, Exception):
            raise bench.template
        return copy.deepcopy(bench.template)

    def fetch_memo(cam_id):
        if cam_id not in bench.memos:
            raise ApiError(404, "not_found", "cam not found")
        return copy.deepcopy(bench.memos[cam_id])

    monkeypatch.setattr(clients, "published_industries", published_industries)
    monkeypatch.setattr(clients, "knowledge_template", knowledge_template)
    monkeypatch.setattr(clients, "knowledge_notes", lambda r: _notes_double(bench, r))
    monkeypatch.setattr(clients, "knowledge_merge", lambda r: _merge_double(bench, r))
    monkeypatch.setattr(clients, "fetch_memo", fetch_memo)
    monkeypatch.setattr(service, "known_names", lambda: list(bench.known))
    monkeypatch.setattr(service.settings, "knowledge_run_inline", True)
    return bench


@pytest.fixture
def c():
    with TestClient(doc_main.app) as client:
        yield client


def _source(*lines: str) -> str:
    """A source file: a line of its own makes the bytes unique to the test."""
    return "\n".join([f"Reference {uuid.uuid4().hex}",
                      "overview: Read the order book before the accounts.",
                      "financial_analysis: Test cover of at least 1.25x against the policy.",
                      *lines]) + "\n"


def upload(c, bench, text=None, *, content=None, filename="knowledge.txt",
           ctype="text/plain", headers=ADMIN, **form):
    if content is None:
        content = (text if text is not None else _source()).encode()
    data = {"kind": "sector_study", "scope": bench.sector, **form}
    data = {k: v for k, v in data.items() if v is not None}
    return c.post("/api/knowledge/uploads", files={"file": (filename, content, ctype)},
                  data=data, headers=headers)


def _ready(c, bench, *lines, **form) -> dict:
    r = upload(c, bench, _source(*lines), **form)
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "ready", r.json()
    return r.json()


def _accept(c, upload_id, body=None) -> dict:
    r = c.post(f"/api/knowledge/uploads/{upload_id}/accept", json=body or {"note": ""},
               headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def _row(upload_id: str) -> KnowledgeUpload:
    with doc_main.SessionLocal() as db:
        return db.get(KnowledgeUpload, upload_id)


def _error(r) -> dict:
    return r.json()["error"]


def _events(captured, action):
    return [e for e in captured if e["action"] == action]


# ======================================================== reading in memory
def test_a_multipart_body_is_read_in_memory_byte_for_byte():
    """The standard library reads the parts; nothing is spooled. CR and LF
    runs inside a binary file come back exactly."""
    data = os.urandom(3 * 1024 * 1024) + b"\r\n\r\n--\r\n" + b"\r" * 7 + b"\n" * 5 + b"\r\n"
    request = httpx.Request("POST", "http://testserver/x",
                            files={"file": ("knowledge.pdf", data, "application/pdf")},
                            data={"kind": "note", "scope": "general"})
    parts = extract.parse_multipart(request.read(), request.headers["content-type"])
    by_name = {p.name: p for p in parts}
    assert by_name["file"].filename == "knowledge.pdf"
    assert by_name["file"].payload == data
    assert by_name["kind"].payload == b"note" and by_name["kind"].filename is None
    assert extract.parse_multipart(b"{}", "application/json") is None


def test_a_docx_is_read_in_document_order():
    """A table stays under the paragraph it follows; the case-document reader
    puts every table after every paragraph."""
    document = docx.Document()
    document.add_paragraph("Before the table")
    table = document.add_table(rows=2, cols=2)
    for (row, col), value in {(0, 0): "Metric", (0, 1): "Norm", (1, 0): "Cover",
                              (1, 1): "1.25x"}.items():
        table.cell(row, col).text = value
    document.add_paragraph("After the table")
    buffer = io.BytesIO()
    document.save(buffer)
    assert extract.docx_text(buffer.getvalue(), 10_000) == \
        "Before the table\nMetric | Norm\nCover | 1.25x\nAfter the table"
    assert extract.docx_text(buffer.getvalue(), 10) == "Before the"
    assert extract.docx_text(b"not a document", 100) is None


def test_chunks_split_at_blank_lines_then_lines_then_whitespace():
    text = ("alpha beta\r\n\r\ngamma delta\n\n\n"
            "one two three four five six seven\neight nine\n\n" + "x" * 50)
    assert extract.chunks(text, 30) == ["alpha beta\n\ngamma delta",
                                        "one two three four five six", "seven\neight nine",
                                        "x" * 30, "x" * 20]
    assert all(len(piece) <= 30 for piece in extract.chunks(text * 20, 30))
    assert extract.chunks(" \n\n \n", 30) == []


# ======================================================== the gateway calls
def _gateway(monkeypatch, handler):
    monkeypatch.setattr(clients, "gateway_client", lambda settings, timeout=120.0: httpx.Client(
        base_url="http://gateway", transport=httpx.MockTransport(handler)))


def test_the_knowledge_template_is_the_first_published_by_key(monkeypatch):
    def handler(request):
        if request.url.path == "/api/masters/published/templates":
            return httpx.Response(200, json=[{"key": "zeta"}, {"key": "alpha"}])
        if request.url.path == "/api/masters/resolve/template/alpha":
            return httpx.Response(200, json={"template_version": 3, "sections": [
                {"section_code": "financial_analysis",
                 "prompt": {"payload": {"section_name": "Financial Analysis",
                                        "prompt_text": "  Read the\n  accounts. " + "x" * 500}}},
                {"section_code": "plain", "prompt": {"payload": {}}}]})
        return httpx.Response(404, json={"error": {"code": "not_found", "message": "no"}})
    _gateway(monkeypatch, handler)
    monkeypatch.setattr(clients.settings, "knowledge_template_key", "")
    out = clients.knowledge_template()
    assert (out["template_key"], out["template_version"]) == ("alpha", 3)
    assert out["sections"] == [
        {"code": "financial_analysis", "name": "Financial Analysis",
         "purpose": ("Read the accounts. " + "x" * 500)[:400]},
        {"code": "plain", "name": "plain", "purpose": ""}]
    # a key that is set names the template, and one that cannot be resolved raises
    monkeypatch.setattr(clients.settings, "knowledge_template_key", "zeta")
    with pytest.raises(ApiError):
        clients.knowledge_template()


def test_the_reads_never_fail_open_and_the_model_calls_name_their_routes(monkeypatch):
    sent = []

    def handler(request):
        sent.append((request.method, request.url.path, request.content))
        if request.url.path == "/api/masters/published/industries":
            return httpx.Response(200, json={"not": "a list"})
        return httpx.Response(200, json={"parse_ok": True})
    _gateway(monkeypatch, handler)
    with pytest.raises(ValueError):
        clients.published_industries()
    assert clients.knowledge_notes({"text": "t"}) == {"parse_ok": True}
    assert clients.knowledge_merge({"notes": "n"}) == {"parse_ok": True}
    assert [(m, p) for m, p, _b in sent[1:]] == [("POST", "/api/genai/knowledge-notes"),
                                                 ("POST", "/api/genai/knowledge-merge")]
    assert json.loads(sent[1][2]) == {"text": "t"}


# ========================================================== upload refusals
def test_a_body_that_is_not_a_form_is_refused(c, kb):
    r = c.post("/api/knowledge/uploads", json={"kind": "note"}, headers=ADMIN)
    assert r.status_code == 422
    assert _error(r)["code"] == "invalid_upload"
    assert _error(r)["details"]["reason"] == "not_multipart"


@pytest.mark.parametrize("field", ["file", "kind", "scope"])
def test_a_missing_field_is_named(c, kb, field):
    data = {"kind": "sector_study", "scope": kb.sector}
    files = {"file": ("knowledge.txt", _source().encode(), "text/plain")}
    if field == "file":
        files = {"other": ("", b"", "text/plain")}
    else:
        data.pop(field)
    r = c.post("/api/knowledge/uploads", files=files, data=data, headers=ADMIN)
    assert r.status_code == 422, r.text
    assert _error(r)["details"] == {"reason": "missing_field", "field": field}


@pytest.mark.parametrize("field,value", [
    ("kind", "finalised_memo"), ("kind", "brochure"), ("product", "trade<finance>"),
    ("product", "x" * 65), ("country", "uae"), ("country", "ARE"), ("year", "1949"),
    ("year", "2101"), ("year", "twenty"), ("names_to_remove", "\n".join(["Name"] * 201)),
    ("names_to_remove", "N" * 201)])
def test_a_field_that_breaks_its_rule_is_named(c, kb, field, value):
    r = upload(c, kb, **{field: value})
    assert r.status_code == 422, (field, value, r.text)
    assert _error(r)["details"] == {"reason": "bad_field", "field": field}


def test_two_files_in_one_upload_are_refused(c, kb):
    r = c.post("/api/knowledge/uploads",
               files=[("file", ("a.txt", b"one", "text/plain")),
                      ("file", ("b.txt", b"two", "text/plain"))],
               data={"kind": "note", "scope": kb.sector}, headers=ADMIN)
    assert r.status_code == 422
    assert _error(r)["details"] == {"reason": "bad_field", "field": "file"}


def test_the_file_type_and_size_are_checked_as_case_documents_are(c, kb, monkeypatch):
    r = upload(c, kb, content=b"MZ", filename="knowledge.exe")
    assert _error(r)["details"]["reason"] == "extension_not_allowed"
    r = upload(c, kb, content=b"")
    assert _error(r)["details"]["reason"] == "empty_file"
    monkeypatch.setattr(service.settings, "knowledge_max_upload_mb", 1)
    r = upload(c, kb, content=b"a" * (1024 * 1024 + 10))
    assert r.status_code == 422
    assert _error(r)["details"]["reason"] == "too_large"
    with doc_main.SessionLocal() as db:
        assert db.scalar(select(KnowledgeUpload).where(
            KnowledgeUpload.guide_id == kb.guide_id)) is None


def test_a_body_over_the_cap_is_refused_before_it_is_parsed(c, kb, monkeypatch):
    monkeypatch.setattr(service.settings, "knowledge_max_upload_mb", 1)
    big = b"b" * (2 * 1024 * 1024 + 200)
    r = upload(c, kb, content=big)
    assert r.status_code == 422 and _error(r)["details"]["reason"] == "too_large"
    # and when no length is declared, the stream is counted as it is read
    request = httpx.Request("POST", "http://testserver/x",
                            files={"file": ("knowledge.txt", big, "text/plain")},
                            data={"kind": "note", "scope": kb.sector})
    body = request.read()
    r = c.post("/api/knowledge/uploads", content=iter([body[:1000], body[1000:]]),
               headers={**ADMIN, "content-type": request.headers["content-type"]})
    assert r.status_code == 422 and _error(r)["details"]["reason"] == "too_large"


def test_a_caller_without_the_capability_is_refused_before_the_body_is_read(c, kb,
                                                                            monkeypatch):
    monkeypatch.setattr(service.settings, "knowledge_max_upload_mb", 1)
    for headers in (ANALYST, REVIEWER, AUDITOR, IT_ADMIN, SERVICE):
        r = upload(c, kb, content=b"c" * (3 * 1024 * 1024), headers=headers)
        assert r.status_code == 403, r.text
    assert c.post("/api/knowledge/uploads", content=b"x").status_code == 401


def test_an_unknown_scope_is_refused(c, kb):
    r = upload(c, kb, scope="no_such_sector")
    assert r.status_code == 422 and _error(r)["code"] == "unknown_scope"


def test_an_unreadable_industry_master_stores_nothing(c, kb, captured_audit):
    kb.published = ApiError(502, "bad_gateway", "upstream service unavailable")
    with doc_main.SessionLocal() as db:
        before = len(db.scalars(select(KnowledgeUpload.id)).all())
    r = upload(c, kb)
    assert r.status_code == 503 and _error(r)["code"] == "industry_master_unavailable"
    with doc_main.SessionLocal() as db:
        assert len(db.scalars(select(KnowledgeUpload.id)).all()) == before
    assert not [e for e in captured_audit if e["action"].startswith("settings.knowledge")]


def test_the_same_file_twice_is_refused_while_the_first_is_live(c, kb):
    text = _source()
    first = upload(c, kb, text).json()
    r = upload(c, kb, text)
    assert r.status_code == 409 and _error(r)["code"] == "duplicate_upload"
    assert _error(r)["details"] == {"reference": first["reference"]}
    # once discarded, the same file may come in again
    c.post(f"/api/knowledge/uploads/{first['id']}/discard", json={"note": ""}, headers=ADMIN)
    assert upload(c, kb, text).status_code == 202


def _live(guide_id: str) -> list[KnowledgeUpload]:
    with doc_main.SessionLocal() as db:
        return db.scalars(select(KnowledgeUpload).where(
            KnowledgeUpload.guide_id == guide_id,
            KnowledgeUpload.status.in_(service.LIVE))).all()


def test_the_same_file_sent_twice_at_once_gets_in_once(c, kb, monkeypatch):
    """A double click, or two admins (KB-B7): both requests pass the first
    check while the virus check runs, and only the write can tell them apart."""
    import threading
    import time
    real_scan = service.av.scan

    def slow_scan(content, filename):
        time.sleep(0.3)  # a real scan, or a large file's text, takes this long or more
        return real_scan(content, filename)

    monkeypatch.setattr(service.av, "scan", slow_scan)
    text = _source()
    answers: list = []
    threads = [threading.Thread(target=lambda: answers.append(upload(c, kb, text)))
               for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert sorted(r.status_code for r in answers) == [202, 409]
    (admitted,) = [r.json() for r in answers if r.status_code == 202]
    (refused,) = [r for r in answers if r.status_code == 409]
    assert _error(refused)["code"] == "duplicate_upload"
    assert _error(refused)["details"] == {"reference": admitted["reference"]}
    assert [u.reference for u in _live(kb.guide_id)] == [admitted["reference"]]


def test_merge_again_is_refused_while_the_same_file_is_live_again(c, kb):
    """A failed upload is not live, so the same file may come in again; merging
    the failed one again would then make two live copies of it (KB-B7)."""
    _accept(c, _ready(c, kb)["id"])
    text = _source("financial_analysis: Read receivable days.")
    kb.merge_reply = lambda request: {"text": "", "parse_ok": False}
    failed = upload(c, kb, text).json()
    assert failed["status"] == "failed"
    kb.merge_reply = None
    again = upload(c, kb, text).json()
    assert again["status"] == "ready"
    r = c.post(f"/api/knowledge/uploads/{failed['id']}/remerge", headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "duplicate_upload"
    assert _error(r)["details"] == {"reference": again["reference"]}
    assert _row(failed["id"]).status == "failed"
    live = {u.reference for u in _live(kb.guide_id)}
    assert again["reference"] in live and failed["reference"] not in live


# =========================================================== upload outcomes
def test_a_file_the_virus_check_refuses_is_recorded_and_never_read(c, kb, captured_audit):
    r = upload(c, kb, content=b"prefix " + EICAR_SIGNATURE + b" suffix")
    assert r.status_code == 201, r.text
    body = r.json()
    assert set(body) == UPLOAD_KEYS
    assert (body["status"], body["failure_code"]) == ("quarantined", "malware_signature")
    assert body["chars"] == 0 and body["chunks"] == 0
    assert kb.notes_calls == []
    (event,) = _events(captured_audit, "settings.knowledge_upload_quarantined")
    assert event["detail"]["failure_code"] == "malware_signature"


def test_a_file_with_no_text_fails_at_once(c, kb, captured_audit):
    r = upload(c, kb, content=b"   \n\t\n  ")
    assert r.status_code == 201
    assert (r.json()["status"], r.json()["failure_code"]) == ("failed", "no_text")
    assert kb.notes_calls == []
    (event,) = _events(captured_audit, "settings.knowledge_upload_failed")
    assert event["detail"]["failure_code"] == "no_text"


def test_an_upload_is_read_screened_and_merged_into_a_proposal(c, kb, captured_audit):
    kb.known = ["Fabrikam"]
    body = _ready(c, kb, "financial_analysis: Fabrikam and Northwind Example LLC kept 1.25x.",
                  "industry_overview: Order books turn over within two years.",
                  product="trade finance", country="AE", year="2025")
    assert set(body) == UPLOAD_KEYS
    assert body["reference"].startswith("KB-") and body["guide_name"] == "Example Sector"
    assert (body["scope"], body["sector_code"], body["industry_code"]) == \
        ("sector", kb.sector, "")
    assert (body["stage"], body["base_version_no"], body["chunks"]) == ("done", 0, 1)
    assert (body["product"], body["country"], body["year"]) == ("trade finance", "AE", 2025)
    (call,) = kb.notes_calls
    assert call["sections"] == SECTIONS and call["kind"] == "sector_study"
    assert call["sector_label"] == "Example Sector" and call["industry_label"] == ""
    assert (call["product"], call["country"], call["year"]) == ("trade finance", "AE", 2025)
    # an empty guide takes the notes as they are: no merge call
    assert kb.merge_calls == []
    detail = c.get(f"/api/knowledge/uploads/{body['id']}", headers=ADMIN).json()
    assert detail["current_version_no"] == 0 and detail["guide_changed"] is False
    assert detail["notes_available"] is True
    after = {s["code"]: s["after"] for s in detail["sections"]}
    assert after["financial_analysis"] == (
        "- Test cover of at least 1.25x against the policy.\n"
        f"- {NAME} and {NAME} kept 1.25x.")
    assert after["_overview"] == "- Read the order book before the accounts."
    assert [s["code"] for s in detail["sections"]] == ["_overview", "financial_analysis",
                                                       "industry_overview"]
    first = detail["sections"][1]
    assert first["name"] == "Financial Analysis" and first["before"] == ""
    assert first["changed"] is True
    assert first["diff"].startswith("--- version 0\n+++ proposal\n@@")
    assert detail["removal_counts"] == {"name": 2, "identifier": 0, "figure": 0}
    for mark in detail["removals"]:
        assert after[mark["field"]][mark["start"]:mark["end"]] == NAME
    (ready,) = _events(captured_audit, "settings.knowledge_upload_ready")
    assert ready["detail"]["notes_calls"] == 1 and ready["detail"]["merge_calls"] == 0
    assert sorted(ready["detail"]["sections_changed"]) == ["_overview", "financial_analysis",
                                                           "industry_overview"]


def test_the_product_is_screened_before_it_is_stored_listed_or_sent(c, kb, captured_audit):
    """The product is free text an admin types, like a note (KB-B6): what the
    screen removes from it never reaches the row, the list or the model."""
    kb.known = ["Fabrikam"]
    cases = [("Contoso Bayview LLC term loan", {}),           # a legal name
             ("Fabrikam supply chain", {}),                    # a known name
             ("Tailspin export credit", {"names_to_remove": "Tailspin"})]  # a listed one
    for typed, extra in cases:
        body = _ready(c, kb, product=typed, **extra)
        assert body["product"].startswith(NAME), (typed, body["product"])
        assert kb.notes_calls[-1]["product"] == body["product"]
    listed = json.dumps(c.get("/api/knowledge/uploads", headers=ADMIN).json())
    for word in ("Contoso", "Fabrikam", "Tailspin"):
        assert word not in listed and word not in json.dumps(captured_audit), word
    with doc_main.SessionLocal() as db:
        stored = db.scalars(select(KnowledgeUpload.product).where(
            KnowledgeUpload.guide_id == kb.guide_id)).all()
    assert stored and not any(w in p for p in stored for w in ("Contoso", "Fabrikam", "Tailspin"))
    # a product of many names still fits its column once each is a placeholder
    many = " ".join(f"Ex{i} LLC" for i in range(8))
    assert len(many) <= 64
    assert len(_ready(c, kb, product=many)["product"]) <= 64


def test_a_sub_industry_scope_files_under_its_own_guide(c, kb):
    """Two levels (D-24): on screen the sector is the Industry and the industry
    the Sub-industry. A sub-industry an admin chose has a guide of its own,
    filed under its industry."""
    body = _ready(c, kb, scope=kb.industry)
    assert (body["guide_id"], body["scope"], body["sector_code"], body["industry_code"]) == \
        (f"sub-{kb.industry}", "sub_industry", kb.sector, kb.industry)
    assert kb.notes_calls[0]["industry_label"] == "Example Industry"


def test_an_industry_scope_files_under_its_sectors_guide(c, kb):
    body = _ready(c, kb, scope=kb.sector)
    assert (body["guide_id"], body["sector_code"]) == (kb.guide_id, kb.sector)


def test_the_general_scope_files_under_the_general_guide(c, kb):
    body = _ready(c, kb, scope="general")
    assert (body["guide_id"], body["scope"], body["guide_name"]) == \
        ("general", "general", "General guide")


def test_a_long_file_is_read_in_chunks_and_repeated_lines_are_kept_once(c, kb, monkeypatch):
    monkeypatch.setattr(service.settings, "knowledge_chunk_chars", 2000)
    filler = "\n".join(f"filler line {i} about stock days" for i in range(200))
    body = _ready(c, kb, filler, "financial_analysis: Test cover of at least 1.25x "
                                 "against the policy.", filler)
    assert body["chunks"] == len(kb.notes_calls) > 2
    assert all(len(call["text"]) <= 2000 for call in kb.notes_calls)
    detail = c.get(f"/api/knowledge/uploads/{body['id']}", headers=ADMIN).json()
    after = {s["code"]: s["after"] for s in detail["sections"]}
    assert after["financial_analysis"] == "- Test cover of at least 1.25x against the policy."


def test_a_model_failure_records_codes_and_never_the_message(c, kb):
    def refuse(request):
        raise ApiError(502, "genai_upstream_error", "provider said: Contoso Person refused",
                       {"attempts": 3, "reason": "status", "status": 529,
                        "code": "overloaded_error", "request_id": "req_0123"})
    kb.notes_reply = refuse
    r = upload(c, kb)
    assert r.status_code == 202
    body = r.json()
    assert (body["status"], body["stage"], body["failure_code"]) == \
        ("failed", "notes", "model_error")
    assert body["failure_detail"] == {
        "http_status": 502, "error_code": "genai_upstream_error",
        "upstream": {"reason": "status", "status": 529, "code": "overloaded_error",
                     "attempts": 3, "request_id": "req_0123"}}
    assert "Contoso" not in json.dumps(body)


def test_an_unreadable_reply_changes_nothing(c, kb):
    kb.notes_reply = lambda request: {"notes": {"overview": "", "sections": {}},
                                      "dropped_codes": [], "parse_ok": False}
    assert upload(c, kb).json()["failure_code"] == "model_reply_unusable"


def test_notes_that_say_nothing_fail(c, kb):
    kb.notes_reply = lambda request: {"notes": {"overview": " ", "sections": {}},
                                      "dropped_codes": [], "parse_ok": True}
    body = upload(c, kb).json()
    assert (body["status"], body["failure_code"]) == ("failed", "notes_empty")
    assert _row(body["id"]).notes is None


def test_a_template_that_cannot_be_read_or_is_too_large_fails(c, kb):
    kb.template = ApiError(409, "not_published", "template has no published version")
    assert upload(c, kb).json()["failure_code"] == "template_unavailable"
    kb.template = {"template_key": "big", "template_version": 1,
                   "sections": [{"code": f"s{i}", "name": f"S{i}", "purpose": ""}
                                for i in range(101)]}
    assert upload(c, kb).json()["failure_code"] == "template_too_large"
    assert kb.notes_calls == []


# ================================================================== review
def test_the_list_is_newest_first_and_carries_no_text(c, kb):
    first = _ready(c, kb)
    second = _ready(c, kb)
    listed = c.get("/api/knowledge/uploads?status=ready", headers=ADMIN).json()
    ids = [u["id"] for u in listed]
    assert ids.index(second["id"]) < ids.index(first["id"])
    assert all(set(u) == UPLOAD_KEYS for u in listed)
    assert all(u["status"] == "ready" for u in listed)
    c.post(f"/api/knowledge/uploads/{first['id']}/discard", json={"note": ""}, headers=ADMIN)
    ready = [u["id"] for u in c.get("/api/knowledge/uploads?status=ready",
                                    headers=ADMIN).json()]
    assert first["id"] not in ready and second["id"] in ready
    assert c.get("/api/knowledge/uploads/nope", headers=ADMIN).status_code == 404


def test_accept_saves_a_version_and_forgets_the_notes(c, kb, captured_audit):
    body = _ready(c, kb)
    out = _accept(c, body["id"], {"content": None, "note": "first guide"})
    assert out["version_no"] == 1 and out["unchanged"] is False
    assert out["upload"]["status"] == "accepted" and out["upload"]["accepted_version_no"] == 1
    assert out["upload"]["decision_note"] == "first guide"
    guide = out["guide"]
    assert (guide["guide_id"], guide["version_no"], guide["upload_refs"]) == \
        (kb.guide_id, 1, [body["reference"]])
    assert guide["sections_meta"] == [{"code": "financial_analysis",
                                       "name": "Financial Analysis"},
                                      {"code": "industry_overview",
                                       "name": "Industry Overview"}]
    assert guide["content"]["sections"]["financial_analysis"] == \
        "- Test cover of at least 1.25x against the policy."
    rendered = block.render_guide("# Industry guide: Example Sector", guide["content"],
                                  guide["sections_meta"])
    assert (guide["chars"], guide["est_tokens"]) == (len(rendered),
                                                     block.heuristic_count(rendered))
    row = _row(body["id"])
    assert row.notes is None and row.proposal is None
    with doc_main.SessionLocal() as db:
        version = db.scalar(select(KnowledgeGuideVersion).where(
            KnowledgeGuideVersion.guide_id == kb.guide_id))
        assert (version.source, version.upload_id, version.base_version_no) == \
            ("upload", body["id"], 0)
        assert version.sha256 == block.content_sha256(version.content)
        assert version.change_note == "first guide"
    (event,) = _events(captured_audit, "settings.knowledge_upload_accepted")
    assert event["detail"]["version_no"] == 1 and event["detail"]["edited"] is False
    # accepted once is accepted
    r = c.post(f"/api/knowledge/uploads/{body['id']}/accept", json={"note": ""},
               headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "not_ready"


def test_a_proposal_against_an_older_version_is_merged_again(c, kb):
    one = _ready(c, kb)
    two = _ready(c, kb, "industry_overview: Ask how long the order book runs.")
    assert _accept(c, one["id"])["version_no"] == 1
    detail = c.get(f"/api/knowledge/uploads/{two['id']}", headers=ADMIN).json()
    assert detail["guide_changed"] is True and detail["current_version_no"] == 1
    r = c.post(f"/api/knowledge/uploads/{two['id']}/accept", json={"note": ""},
               headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "guide_changed"
    assert _error(r)["details"] == {"base_version_no": 0, "current_version_no": 1}
    r = c.post(f"/api/knowledge/uploads/{two['id']}/remerge", headers=ADMIN)
    assert r.status_code == 202, r.text
    assert (r.json()["status"], r.json()["base_version_no"]) == ("ready", 1)
    # the overview and the financial analysis now have current text: merged
    assert {m["section"]["code"] for m in kb.merge_calls} == {"_overview", "financial_analysis"}
    assert all(m["sector_label"] == "Example Sector" for m in kb.merge_calls)
    out = _accept(c, two["id"])
    assert out["version_no"] == 2
    assert out["guide"]["upload_refs"] == [one["reference"], two["reference"]]
    assert out["guide"]["content"]["sections"]["industry_overview"] == \
        "- Ask how long the order book runs."


def test_a_proposal_that_changes_nothing_is_accepted_without_a_version(c, kb, captured_audit):
    first = _ready(c, kb)
    _accept(c, first["id"])
    same = _ready(c, kb)   # the same notes as the guide already holds
    out = _accept(c, same["id"])
    assert out["unchanged"] is True and out["version_no"] == 1
    assert out["upload"]["accepted_version_no"] == 1
    assert out["guide"]["upload_refs"] == [first["reference"]]
    assert _events(captured_audit, "settings.knowledge_upload_accepted")[-1]["detail"][
        "unchanged"] is True


def test_an_edited_proposal_is_screened_again_and_the_saved_text_returned(c, kb):
    body = _ready(c, kb)
    kb.known = ["Contoso Bayview"]
    out = _accept(c, body["id"], {"content": {
        "overview": "- Mr Test Person runs it.",
        "sections": {"financial_analysis": "- contoso bayview pays AED 4m."}},
        "note": "edited by hand for Contoso Bayview"})
    content = out["guide"]["content"]
    assert content["overview"] == f"- {NAME} runs it."
    assert content["sections"] == {"financial_analysis": f"- {NAME} pays "
                                                         f"{screen.PLACEHOLDERS['figure']}."}
    assert out["upload"]["decision_note"] == f"edited by hand for {NAME}"
    assert [m["kind"] for m in out["removals"]] == ["name", "name", "figure"]


ZERO = {"name": 0, "identifier": 0, "figure": 0}


def test_the_counts_say_what_the_screen_removed_from_this_upload_only(c, kb, captured_audit):
    """A placeholder the guide already holds was removed from an earlier file,
    not from this one (KB-B4, M1): the review, its event, the accept and the
    version it writes say what the screen removed at that write."""
    one = _ready(c, kb, "financial_analysis: Northwind Example LLC pays late.")
    detail = c.get(f"/api/knowledge/uploads/{one['id']}", headers=ADMIN).json()
    assert detail["removal_counts"] == {"name": 1, "identifier": 0, "figure": 0}
    out = _accept(c, one["id"])
    # accepted as it was proposed: nothing was screened at the accept
    assert out["removals"] == []
    two = _ready(c, kb, "industry_overview: Ask how long the order book runs.")
    detail = c.get(f"/api/knowledge/uploads/{two['id']}", headers=ADMIN).json()
    after = {s["code"]: s["after"] for s in detail["sections"]}
    assert NAME in after["financial_analysis"]  # carried over from version 1
    assert (detail["removal_counts"], detail["removals"]) == (ZERO, [])
    out = _accept(c, two["id"])
    assert out["removals"] == []
    ready = _events(captured_audit, "settings.knowledge_upload_ready")
    assert [e["detail"]["removal_counts"] for e in ready] == [
        {"name": 1, "identifier": 0, "figure": 0}, ZERO]
    accepted = _events(captured_audit, "settings.knowledge_upload_accepted")
    assert [e["detail"]["removal_counts"] for e in accepted] == [ZERO, ZERO]
    for number in (1, 2):
        version = c.get(f"/api/knowledge/guides/{kb.guide_id}/versions/{number}",
                        headers=ADMIN).json()
        assert version["removals"] == [], number


def test_a_name_the_merge_writes_is_removed_and_counted(c, kb, captured_audit):
    _accept(c, _ready(c, kb)["id"])
    kb.merge_reply = lambda r: {"text": r["current"] + "\n- Example Trading LLC is a peer.",
                                "parse_ok": True, "model": "mock", "usage": {},
                                "offline": True}
    two = _ready(c, kb, "industry_overview: Ask how long the order book runs.")
    detail = c.get(f"/api/knowledge/uploads/{two['id']}", headers=ADMIN).json()
    # the overview and the financial analysis were merged, and each reply named a company
    assert detail["removal_counts"] == {"name": 2, "identifier": 0, "figure": 0}
    after = {s["code"]: s["after"] for s in detail["sections"]}
    for mark in detail["removals"]:
        assert after[mark["field"]][mark["start"]:mark["end"]] == NAME
    assert _events(captured_audit, "settings.knowledge_upload_ready")[-1]["detail"][
        "removal_counts"] == {"name": 2, "identifier": 0, "figure": 0}


def test_a_hand_edit_counts_only_what_the_screen_removed_from_the_edit(c, kb, captured_audit):
    _accept(c, _ready(c, kb, "financial_analysis: Northwind Example LLC pays late.")["id"])
    content = c.get(f"/api/knowledge/guides/{kb.guide_id}", headers=ADMIN).json()["content"]
    content["overview"] += "\n- A plain point."
    r = c.put(f"/api/knowledge/guides/{kb.guide_id}",
              json={"content": content, "note": "", "base_version_no": 1}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["removals"] == []
    # one name added by hand is the one name removed at that write
    content["overview"] += "\n- Mr Test Person signs."
    out = c.put(f"/api/knowledge/guides/{kb.guide_id}",
                json={"content": content, "note": "", "base_version_no": 2},
                headers=ADMIN).json()
    (removal,) = out["removals"]
    saved = out["guide"]["content"]["overview"]
    assert (removal["kind"], removal["field"]) == ("name", "_overview")
    assert saved[removal["start"]:removal["end"]] == NAME
    edited = _events(captured_audit, "settings.knowledge_guide_edited")
    assert [e["detail"]["removal_counts"] for e in edited] == [
        ZERO, {"name": 1, "identifier": 0, "figure": 0}]
    versions = [c.get(f"/api/knowledge/guides/{kb.guide_id}/versions/{n}",
                      headers=ADMIN).json()["removals"] for n in (2, 3)]
    assert versions == [[], out["removals"]]


def test_two_accepts_racing_for_one_number_are_caught_by_the_constraint(c, kb):
    """Another accept has written version 1 but this one read the guide
    before it moved: the unique (guide, number) constraint refuses the second."""
    body = _ready(c, kb)
    with doc_main.SessionLocal() as db:
        db.add(KnowledgeGuideVersion(guide_id=kb.guide_id, version_no=1,
                                     content={"overview": "- elsewhere", "sections": {}},
                                     source="upload", sha256="1" * 64, created_by="kb-admin"))
        db.commit()
    r = c.post(f"/api/knowledge/uploads/{body['id']}/accept", json={"note": ""},
               headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "guide_changed"
    assert _row(body["id"]).status == "ready"


def test_an_edit_naming_an_unknown_section_is_refused(c, kb):
    body = _ready(c, kb)
    r = c.post(f"/api/knowledge/uploads/{body['id']}/accept",
               json={"content": {"overview": "", "sections": {"no_such": "- x"}}},
               headers=ADMIN)
    assert r.status_code == 422 and _error(r)["code"] == "unknown_section"


def test_discard_forgets_the_notes_and_wins_over_the_running_job(c, kb, monkeypatch,
                                                                captured_audit):
    jobs = []
    kb.known = ["Contoso Bayview"]
    monkeypatch.setattr(service.settings, "knowledge_run_inline", False)
    monkeypatch.setattr(service, "_spawn", lambda target, upload_id, job:
                        jobs.append((target, upload_id, job)))
    r = upload(c, kb)
    assert r.status_code == 202 and r.json()["status"] == "processing"
    assert r.json()["stage"] == "received"
    r = c.post(f"/api/knowledge/uploads/{r.json()['id']}/discard",
               json={"note": "wrong file for Contoso Bayview"}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["status"] == "discarded"
    (target, upload_id, job), = jobs
    target(upload_id, job)            # the job runs on, and writes nothing
    row = _row(upload_id)
    assert (row.status, row.notes, row.proposal) == ("discarded", None, None)
    assert job == {}                  # the text and the names left with the job
    assert not _events(captured_audit, "settings.knowledge_upload_ready")
    (event,) = _events(captured_audit, "settings.knowledge_upload_discarded")
    assert event["detail"]["previous_status"] == "processing"
    assert "Contoso" not in event["detail"]["note"]
    r = c.post(f"/api/knowledge/uploads/{upload_id}/discard", json={"note": ""},
               headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "not_discardable"


def test_a_discard_while_the_notes_are_written_stops_the_merge(c, kb):
    def notes_then_discard(request):
        with doc_main.SessionLocal() as db:
            row = db.scalar(select(KnowledgeUpload).where(
                KnowledgeUpload.guide_id == kb.guide_id,
                KnowledgeUpload.status == "processing"))
            row.status = "discarded"
            db.commit()
        kb.notes_reply = None
        return _notes_double(kb, request)
    kb.notes_reply = notes_then_discard
    body = upload(c, kb).json()
    row = _row(body["id"])
    assert (row.status, row.notes, row.proposal) == ("discarded", None, None)


def test_merge_again_is_offered_only_with_notes(c, kb):
    body = _ready(c, kb)
    _accept(c, body["id"])
    r = c.post(f"/api/knowledge/uploads/{body['id']}/remerge", headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "not_remergeable"
    kb.notes_reply = lambda request: {"notes": {"overview": "", "sections": {}},
                                      "parse_ok": True}
    empty = upload(c, kb).json()
    r = c.post(f"/api/knowledge/uploads/{empty['id']}/remerge", headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "not_remergeable"


def test_a_failed_merge_can_be_merged_again(c, kb):
    _accept(c, _ready(c, kb)["id"])
    kb.merge_reply = lambda request: {"text": "", "parse_ok": False}
    body = upload(c, kb, _source("financial_analysis: Read receivable days.")).json()
    assert (body["status"], body["stage"], body["failure_code"]) == \
        ("failed", "merging", "model_reply_unusable")
    kb.merge_reply = None
    r = c.post(f"/api/knowledge/uploads/{body['id']}/remerge", headers=ADMIN)
    assert r.json()["status"] == "ready" and r.json()["failure_code"] == ""


def test_an_upload_running_when_the_service_stopped_fails_at_startup(c, captured_audit):
    with doc_main.SessionLocal() as db:
        seq = (db.scalar(select(func.max(KnowledgeUpload.seq))) or 0) + 1
        row = KnowledgeUpload(seq=seq, kind="note",
                              source="upload", scope="general", guide_id="general",
                              status="processing", stage="notes", sha256="0" * 64,
                              created_by="kb-admin")
        row.reference = f"KB-{row.seq:04d}"
        db.add(row)
        db.commit()
        upload_id = row.id
    with TestClient(doc_main.app):
        pass
    row = _row(upload_id)
    assert (row.status, row.failure_code) == ("failed", "interrupted")
    event = [e for e in _events(captured_audit, "settings.knowledge_upload_failed")
             if e["entity_id"] == upload_id]
    assert event and event[0]["detail"]["failure_code"] == "interrupted"


# ======================================================= from a finalised memo
def _memo_case(bench, borrower="Contoso Bayview", guarantor="Tailspin Ridge") -> str:
    with doc_main.SessionLocal() as db:
        case = Case(borrower_name=borrower, segment="corporate", relationship="etb",
                    industry_code=bench.industry, created_by=f"kb-{uuid.uuid4().hex[:8]}")
        case.parties.append(Party(name=borrower, kind="borrower", is_primary=True))
        case.parties.append(Party(name=guarantor, kind="guarantor"))
        db.add(case)
        db.commit()
        return case.id


def _memo(bench, case_id, status="final") -> str:
    cam_id = str(uuid.uuid4())
    bench.memos[cam_id] = {
        "id": cam_id, "case_id": case_id, "status": status,
        "title": "Credit memo: Contoso Bayview",
        "sections": [
            {"section_code": "industry_overview", "name": "Industry Overview", "order": 2,
             "part": "PART I", "content": "industry_overview: Tailspin Ridge sells to "
                                          "contractors on 60 days."},
            {"section_code": "financial_analysis", "name": "Financial Analysis", "order": 1,
             "part": "PART I", "content": f"financial_analysis: contoso bayview kept cover "
                                          f"above 1.3x. {uuid.uuid4().hex}"},
            {"section_code": "_gaps", "name": "Data gaps", "order": 9, "part": "",
             "content": "financial_analysis: this trailer is never read"}]}
    return cam_id


def test_a_finalised_memo_is_read_without_its_title_and_its_names_screened(c, kb,
                                                                          captured_audit):
    cam_id = _memo(kb, _memo_case(kb))
    r = c.post("/api/knowledge/uploads/from-memo", json={"cam_id": cam_id}, headers=ADMIN)
    assert r.status_code == 202, r.text
    body = r.json()
    assert (body["kind"], body["source"], body["source_cam_id"]) == \
        ("finalised_memo", "finalised_memo", cam_id)
    assert (body["guide_id"], body["industry_code"], body["extension"]) == \
        (kb.guide_id, kb.industry, "")
    (call,) = kb.notes_calls
    assert call["kind"] == "finalised_memo"
    text = call["text"]
    assert text.startswith("# PART I\n\n## Financial Analysis\n\nfinancial_analysis:")
    assert text.index("Financial Analysis") < text.index("Industry Overview")
    assert "Credit memo" not in text and "trailer" not in text
    assert body["sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert body["size_bytes"] == len(text.encode())
    detail = c.get(f"/api/knowledge/uploads/{body['id']}", headers=ADMIN).json()
    after = {s["code"]: s["after"] for s in detail["sections"]}
    assert after["financial_analysis"].startswith(f"- {NAME} kept cover above 1.3x.")
    assert after["industry_overview"] == \
        f"- {NAME} sells to contractors on 60 days."
    (event,) = _events(captured_audit, "settings.knowledge_upload_received")
    assert event["detail"]["names_listed"] == 2
    assert event["case_id"] is None and event["cam_id"] is None
    # the same memo again is a duplicate while the first is live
    r = c.post("/api/knowledge/uploads/from-memo", json={"cam_id": cam_id}, headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "duplicate_upload"
    accepted = _accept(c, body["id"])
    assert accepted["guide"]["upload_refs"] == [body["reference"]]
    with doc_main.SessionLocal() as db:
        assert db.scalar(select(KnowledgeGuideVersion.source).where(
            KnowledgeGuideVersion.guide_id == kb.guide_id)) == "finalised_memo"


def test_a_memo_that_is_not_final_or_not_there_is_refused(c, kb):
    draft = _memo(kb, _memo_case(kb), status="draft")
    r = c.post("/api/knowledge/uploads/from-memo", json={"cam_id": draft}, headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "memo_not_final"
    r = c.post("/api/knowledge/uploads/from-memo", json={"cam_id": str(uuid.uuid4())},
               headers=ADMIN)
    assert r.status_code == 404
    r = c.post("/api/knowledge/uploads/from-memo", json={"cam_id": "../../etc"},
               headers=ADMIN)
    assert r.status_code == 422
    assert _error(r)["details"] == {"reason": "bad_field", "field": "cam_id"}


@pytest.mark.parametrize("failure", [ApiError(502, "upstream_unavailable", "output down"),
                                     httpx.ConnectError("refused")])
def test_a_memo_that_cannot_be_read_stores_nothing(c, kb, monkeypatch, failure):
    def fetch_memo(cam_id):
        raise failure

    monkeypatch.setattr(clients, "fetch_memo", fetch_memo)
    with doc_main.SessionLocal() as db:
        before = len(db.scalars(select(KnowledgeUpload.id)).all())
    r = c.post("/api/knowledge/uploads/from-memo", json={"cam_id": str(uuid.uuid4())},
               headers=ADMIN)
    assert r.status_code == 503 and _error(r)["code"] == "memo_unavailable"
    with doc_main.SessionLocal() as db:
        assert len(db.scalars(select(KnowledgeUpload.id)).all()) == before


def test_a_memo_scope_is_given_or_read_from_its_case(c, kb):
    cam_id = _memo(kb, None)
    r = c.post("/api/knowledge/uploads/from-memo", json={"cam_id": cam_id}, headers=ADMIN)
    assert r.status_code == 422 and _error(r)["code"] == "unknown_scope"
    r = c.post("/api/knowledge/uploads/from-memo",
               json={"cam_id": cam_id, "scope": "general"}, headers=ADMIN)
    assert r.status_code == 202 and r.json()["guide_id"] == "general"


# ================================================================== guides
def test_the_guide_list_holds_general_then_published_then_stored(c, kb):
    other = f"a{uuid.uuid4().hex[:10]}"
    kb.published = kb.published + [{"sector_code": other, "sector_name": "Another Sector",
                                    "industry_code": f"j{other}", "industry_name": "X"}]
    _accept(c, _ready(c, kb)["id"])
    listed = c.get("/api/knowledge/guides", headers=ANALYST).json()
    ids = [g["guide_id"] for g in listed["guides"]]
    assert listed["sectors_unavailable"] is False
    assert ids[0] == "general"
    assert ids.index(f"sector-{other}") < ids.index(kb.guide_id)  # sector_code order
    mine = next(g for g in listed["guides"] if g["guide_id"] == kb.guide_id)
    assert set(mine) == {"guide_id", "scope", "sector_code", "name", "version_no", "chars",
                         "est_tokens", "updated_at"}
    assert (mine["version_no"], mine["name"]) == (1, "Example Sector") and mine["chars"] > 0
    fresh = next(g for g in listed["guides"] if g["guide_id"] == f"sector-{other}")
    assert (fresh["version_no"], fresh["chars"], fresh["name"]) == (0, 0, "Another Sector")
    # unpublished, a stored guide is still listed, after the published ones
    kb.published = []
    ids = [g["guide_id"] for g in
           c.get("/api/knowledge/guides", headers=ANALYST).json()["guides"]]
    assert ids[0] == "general" and kb.guide_id in ids
    kb.published = ApiError(502, "bad_gateway", "down")
    listed = c.get("/api/knowledge/guides", headers=ANALYST).json()
    assert listed["sectors_unavailable"] is True and kb.guide_id in \
        [g["guide_id"] for g in listed["guides"]]


def test_a_sub_industrys_guide_is_listed_under_its_industry_once_filed(c, kb):
    """D-24: an Industry's guide is always listed; a Sub-industry's once a file
    has gone into it, right after its Industry's."""
    other = f"a{uuid.uuid4().hex[:10]}"
    kb.published = kb.published + [{"sector_code": other, "sector_name": "Another Sector",
                                    "industry_code": f"j{other}", "industry_name": "X"}]
    ids = [g["guide_id"] for g in c.get("/api/knowledge/guides", headers=ANALYST).json()["guides"]]
    assert f"sub-{kb.industry}" not in ids
    _accept(c, _ready(c, kb, scope=kb.industry)["id"])
    listed = c.get("/api/knowledge/guides", headers=ANALYST).json()["guides"]
    ids = [g["guide_id"] for g in listed]
    assert ids.index(f"sub-{kb.industry}") == ids.index(kb.guide_id) + 1
    sub = listed[ids.index(f"sub-{kb.industry}")]
    assert (sub["scope"], sub["sector_code"], sub["name"], sub["version_no"]) == \
        ("sub_industry", kb.sector, "Example Industry", 1)


def test_a_guide_its_history_and_a_diff_are_read(c, kb):
    one = _ready(c, kb)
    _accept(c, one["id"])
    two = _ready(c, kb, "industry_overview: Ask how long the order book runs.")
    _accept(c, two["id"])
    guide = c.get(f"/api/knowledge/guides/{kb.guide_id}", headers=AUDITOR).json()
    assert set(guide) == {"guide_id", "scope", "sector_code", "name", "version_no", "content",
                          "sections_meta", "upload_refs", "chars", "est_tokens",
                          "updated_at", "updated_by"}
    assert (guide["version_no"], guide["updated_by"]) == (2, "kb-admin")
    versions = c.get(f"/api/knowledge/guides/{kb.guide_id}/versions", headers=AUDITOR).json()
    assert [v["version_no"] for v in versions] == [2, 1]
    assert set(versions[0]) == {"version_no", "source", "change_note", "upload_refs", "sha256",
                                "chars", "est_tokens", "created_by", "created_at"}
    first = c.get(f"/api/knowledge/guides/{kb.guide_id}/versions/1", headers=AUDITOR).json()
    assert first["version_no"] == 1 and "content" in first
    diff = c.get(f"/api/knowledge/guides/{kb.guide_id}/diff", headers=AUDITOR).json()
    assert (diff["from_version"], diff["to_version"]) == (1, 2)
    assert [s["code"] for s in diff["sections"]] == ["industry_overview"]
    assert diff["sections"][0]["name"] == "Industry Overview"
    assert diff["sections"][0]["diff"].startswith("--- version 1\n+++ version 2\n@@")
    for path in (f"/api/knowledge/guides/{kb.guide_id}/versions/9",
                 f"/api/knowledge/guides/{kb.guide_id}/diff?from_version=1&to_version=9",
                 "/api/knowledge/guides/sector-no_such_sector", "/api/knowledge/guides/BAD"):
        assert c.get(path, headers=AUDITOR).status_code == 404, path


def test_an_unwritten_guide_reads_as_version_nought_with_the_templates_sections(c, kb):
    guide = c.get(f"/api/knowledge/guides/{kb.guide_id}", headers=ANALYST).json()
    assert (guide["version_no"], guide["content"]) == (0, {"overview": "", "sections": {}})
    assert guide["sections_meta"] == [{"code": s["code"], "name": s["name"]} for s in SECTIONS]
    assert c.get(f"/api/knowledge/guides/{kb.guide_id}/versions",
                 headers=ANALYST).json() == []


def test_a_guide_is_edited_by_hand_against_the_version_it_was_read_at(c, kb, captured_audit):
    edit = {"content": {"overview": "- Start with the order book.",
                        "sections": {"financial_analysis": "- Contoso Person signs; "
                                                           "test cover first."}},
            "note": "first draft", "base_version_no": 0,
            "names_to_remove": "Contoso Person"}
    r = c.put(f"/api/knowledge/guides/{kb.guide_id}", json=edit, headers=ADMIN)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["version_no"] == 1 and out["unchanged"] is False
    assert out["guide"]["content"]["sections"]["financial_analysis"] == \
        f"- {NAME} signs; test cover first."
    assert out["guide"]["name"] == "Example Sector"
    # the same text again writes nothing
    same = dict(edit, base_version_no=1)
    out = c.put(f"/api/knowledge/guides/{kb.guide_id}", json=same, headers=ADMIN).json()
    assert out["unchanged"] is True and out["version_no"] == 1
    # an edit against an older version is refused
    r = c.put(f"/api/knowledge/guides/{kb.guide_id}", json=edit, headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "guide_changed"
    assert _error(r)["details"] == {"base_version_no": 0, "current_version_no": 1}
    with doc_main.SessionLocal() as db:
        version = db.scalar(select(KnowledgeGuideVersion).where(
            KnowledgeGuideVersion.guide_id == kb.guide_id))
        assert (version.source, version.change_note) == ("manual_edit", "first draft")
    events = _events(captured_audit, "settings.knowledge_guide_edited")
    assert [e["detail"]["unchanged"] for e in events] == [False, True]
    assert events[0]["entity_label"] == "Example Sector"


def test_a_first_edit_needs_a_published_sector(c, kb):
    edit = {"content": {"overview": "- x", "sections": {}}, "note": "", "base_version_no": 0}
    r = c.put("/api/knowledge/guides/sector-no_such_sector", json=edit, headers=ADMIN)
    assert r.status_code == 422 and _error(r)["code"] == "unknown_scope"
    r = c.put("/api/knowledge/guides/Not-A-Guide", json=edit, headers=ADMIN)
    assert r.status_code == 422 and _error(r)["code"] == "unknown_scope"
    kb.published = ApiError(502, "bad_gateway", "down")
    r = c.put(f"/api/knowledge/guides/{kb.guide_id}", json=edit, headers=ADMIN)
    assert r.status_code == 503 and _error(r)["code"] == "industry_master_unavailable"
    edit["content"]["sections"] = {"no_such": "- y"}
    kb.published = [{"sector_code": kb.sector, "sector_name": "Example Sector",
                     "industry_code": kb.industry, "industry_name": "Example Industry"}]
    r = c.put(f"/api/knowledge/guides/{kb.guide_id}", json=edit, headers=ADMIN)
    assert r.status_code == 422 and _error(r)["code"] == "unknown_section"


def test_a_rollback_copies_an_older_version_into_a_new_one(c, kb, captured_audit):
    _accept(c, _ready(c, kb)["id"])
    _accept(c, _ready(c, kb, "industry_overview: Ask how long the order book runs.")["id"])
    r = c.post(f"/api/knowledge/guides/{kb.guide_id}/rollback",
               json={"version_no": 1, "note": "back to the first", "base_version_no": 2},
               headers=ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()["version_no"] == 3 and r.json()["from_version_no"] == 1
    with doc_main.SessionLocal() as db:
        rows = {v.version_no: v for v in db.scalars(select(KnowledgeGuideVersion).where(
            KnowledgeGuideVersion.guide_id == kb.guide_id)).all()}
    assert rows[3].content == rows[1].content and rows[3].sha256 == rows[1].sha256
    assert rows[3].source == "rollback" and rows[2].content != rows[1].content
    # the block reads byte for byte as it did at version 1
    (event,) = _events(captured_audit, "settings.knowledge_guide_rolled_back")
    assert (event["detail"]["version_no"], event["detail"]["from_version_no"]) == (3, 1)
    r = c.post(f"/api/knowledge/guides/{kb.guide_id}/rollback",
               json={"version_no": 1, "note": "", "base_version_no": 2}, headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "guide_changed"
    r = c.post(f"/api/knowledge/guides/{kb.guide_id}/rollback",
               json={"version_no": 7, "note": "", "base_version_no": 3}, headers=ADMIN)
    assert r.status_code == 404


def test_a_section_that_leaves_the_template_keeps_its_text_and_name(c, kb):
    _accept(c, _ready(c, kb, "industry_overview: Ask how long the order book runs.")["id"])
    kb.template = {"template_key": "kb-template", "template_version": 2,
                   "sections": [copy.deepcopy(SECTIONS[0])]}
    out = _accept(c, _ready(c, kb, "financial_analysis: Read receivable days.")["id"])
    assert out["guide"]["sections_meta"] == [
        {"code": "financial_analysis", "name": "Financial Analysis"},
        {"code": "industry_overview", "name": "Industry Overview"}]
    assert out["guide"]["content"]["sections"]["industry_overview"] == \
        "- Ask how long the order book runs."


# =================================================================== block
def test_the_block_is_the_canonical_text_of_the_guides_asked_for(c, kb):
    _accept(c, _ready(c, kb)["id"])
    r = c.get(f"/api/knowledge/block?sectors={kb.sector},{kb.sector},empty_one",
              headers=SERVICE)
    assert r.status_code == 200, r.text
    out = r.json()
    with doc_main.SessionLocal() as db:
        entries = []
        for guide_id in ("general", kb.guide_id):
            guide = db.get(KnowledgeGuide, guide_id)
            if guide is None or not guide.current_version_no:
                continue
            version = db.scalar(select(KnowledgeGuideVersion).where(
                KnowledgeGuideVersion.guide_id == guide_id,
                KnowledgeGuideVersion.version_no == guide.current_version_no))
            entries.append((block.name_line(guide.scope, guide.name), version.content,
                            version.sections_meta))
    assert out["text"] == block.render_block(entries)
    assert out["sha256"] == hashlib.sha256(out["text"].encode()).hexdigest()
    assert out["chars"] == len(out["text"])
    assert kb.guide_id in [g["guide_id"] for g in out["guides"]]
    assert {"guide_id": "sector-empty_one", "reason": "empty"} in out["skipped"]
    assert [g["guide_id"] for g in out["guides"]].count(kb.guide_id) == 1


def test_the_block_adds_a_sub_industrys_own_guide_after_its_industrys(c, kb):
    """D-24: the run asks for each sub-industry's guide as well, named as such."""
    _accept(c, _ready(c, kb)["id"])
    _accept(c, _ready(c, kb, scope=kb.industry)["id"])
    out = c.get(f"/api/knowledge/block?sectors={kb.sector}&industries={kb.industry}",
                headers=SERVICE).json()
    ids = [g["guide_id"] for g in out["guides"]]
    assert ids.index(kb.guide_id) < ids.index(f"sub-{kb.industry}")
    sub = out["guides"][ids.index(f"sub-{kb.industry}")]
    assert (sub["scope"], sub["sector_code"]) == ("sub_industry", kb.sector)
    assert "# Sub-industry guide: Example Industry" in out["text"]
    assert "# Industry guide: Example Sector" in out["text"]


def test_the_block_refuses_user_tokens_and_bad_codes(c, kb):
    for headers in (ADMIN, ANALYST, REVIEWER, AUDITOR, IT_ADMIN):
        assert c.get("/api/knowledge/block?sectors=", headers=headers).status_code == 403
    assert c.get("/api/knowledge/block?sectors=Bad-Code", headers=SERVICE).status_code == 422
    many = ",".join(f"s{i}" for i in range(21))
    assert c.get(f"/api/knowledge/block?sectors={many}", headers=SERVICE).status_code == 422
    empty = c.get("/api/knowledge/block", headers=SERVICE)
    assert empty.status_code == 200
    out = empty.json()
    # the general guide is always asked for, written or not
    assert [g["guide_id"] for g in out["guides"] + out["skipped"]] == ["general"]


# ============================================================ capabilities
MANAGE_ROUTES = [
    ("get", "/api/knowledge/uploads", None),
    ("get", "/api/knowledge/uploads/x", None),
    ("post", "/api/knowledge/uploads/from-memo", {"cam_id": "x"}),
    ("post", "/api/knowledge/uploads/x/accept", {"note": ""}),
    ("post", "/api/knowledge/uploads/x/remerge", None),
    ("post", "/api/knowledge/uploads/x/discard", {"note": ""}),
    ("put", "/api/knowledge/guides/general",
     {"content": {"overview": "", "sections": {}}, "note": "", "base_version_no": 0}),
    ("post", "/api/knowledge/guides/general/rollback",
     {"version_no": 1, "note": "", "base_version_no": 0}),
]
READ_ROUTES = [
    ("get", "/api/knowledge/guides", None),
    ("get", "/api/knowledge/guides/general", None),
    ("get", "/api/knowledge/guides/general/versions", None),
    ("get", "/api/knowledge/guides/general/versions/1", None),
    ("get", "/api/knowledge/guides/general/diff", None),
]


def _call(c, method, path, body, headers):
    if body is None:
        return getattr(c, method)(path, headers=headers)
    return getattr(c, method)(path, json=body, headers=headers)


@pytest.mark.parametrize("method,path,body", MANAGE_ROUTES)
def test_every_manage_route_refuses_a_role_without_the_capability(c, kb, method, path, body):
    for headers in (ANALYST, REVIEWER, AUDITOR, IT_ADMIN, SERVICE):
        r = _call(c, method, path, body, headers)
        assert r.status_code == 403, (path, r.status_code, r.text)
        assert "knowledge:manage" in r.text


@pytest.mark.parametrize("method,path,body", READ_ROUTES)
def test_every_read_route_refuses_a_role_without_the_capability(c, kb, method, path, body):
    for headers in (IT_ADMIN, SERVICE):
        r = _call(c, method, path, body, headers)
        assert r.status_code == 403, (path, r.status_code, r.text)
        assert "knowledge:read" in r.text
    for headers in (ADMIN, ANALYST, REVIEWER, AUDITOR):
        assert _call(c, method, path, body, headers).status_code != 403, (path, headers)


# ================================================================== events
EVENT_KEYS = {
    "settings.knowledge_upload_received": {
        "reference", "kind", "source", "scope", "sector_code", "industry_code", "guide_id",
        "guide_name", "sha256", "size_bytes", "extension", "chars", "chunks", "names_listed",
        "source_cam_id"},
    "settings.knowledge_upload_quarantined": {"reference", "sha256", "size_bytes",
                                              "extension", "failure_code"},
    "settings.knowledge_upload_failed": {"reference", "stage", "failure_code",
                                         "failure_detail", "source", "notes_available"},
    "settings.knowledge_upload_ready": {"reference", "guide_id", "guide_name",
                                        "base_version_no", "sections_changed",
                                        "removal_counts", "notes_calls", "merge_calls"},
    "settings.knowledge_upload_accepted": {"reference", "guide_id", "guide_name", "version_no",
                                           "base_version_no", "sha256", "unchanged", "edited",
                                           "removal_counts"},
    "settings.knowledge_upload_discarded": {"reference", "previous_status", "failure_code",
                                            "note"},
    "settings.knowledge_guide_edited": {"guide_id", "version_no", "base_version_no", "sha256",
                                        "unchanged", "removal_counts", "note"},
    "settings.knowledge_guide_rolled_back": {"guide_id", "version_no", "from_version_no",
                                             "base_version_no", "sha256", "note"},
}


def test_the_eight_events_each_with_its_label_and_detail(c, kb, captured_audit):
    accepted = _ready(c, kb)
    _accept(c, accepted["id"])
    upload(c, kb, content=EICAR_SIGNATURE)
    upload(c, kb, content=b" \n ")
    discarded = _ready(c, kb, "industry_overview: Ask about retention money.")
    c.post(f"/api/knowledge/uploads/{discarded['id']}/discard", json={"note": "no"},
           headers=ADMIN)
    current = c.get(f"/api/knowledge/guides/{kb.guide_id}", headers=ADMIN).json()
    c.put(f"/api/knowledge/guides/{kb.guide_id}",
          json={"content": {"overview": "- Edited.", "sections": {}}, "note": "edit",
                "base_version_no": current["version_no"]}, headers=ADMIN)
    c.post(f"/api/knowledge/guides/{kb.guide_id}/rollback",
           json={"version_no": 1, "note": "back", "base_version_no": 2}, headers=ADMIN)
    mine = [e for e in captured_audit if e["action"].startswith("settings.knowledge_")]
    assert {e["action"] for e in mine} == set(EVENT_KEYS)
    for event in mine:
        wanted = EVENT_KEYS[event["action"]]
        assert set(event["detail"]) == wanted | {"entity_label"}, event["action"]
        assert (event["case_id"], event["run_id"], event["cam_id"]) == (None, None, None)
        if event["entity_type"] == "knowledge_upload":
            assert event["entity_label"] == event["detail"]["reference"]
            assert event["entity_label"].startswith("KB-")
            # an upload's headline names its guide as a person reads it (L2)
            if "guide_name" in wanted:
                assert event["detail"]["guide_name"] == "Example Sector", event["action"]
        else:
            assert event["entity_type"] == "knowledge_guide"
            assert (event["entity_id"], event["entity_label"]) == \
                (kb.guide_id, "Example Sector")
    ready = _events(mine, "settings.knowledge_upload_ready")
    # the background runner acts as the service, not as the admin
    assert {e["actor"] for e in ready} == {"svc"}
    assert {e["actor"] for e in _events(mine, "settings.knowledge_upload_received")} == \
        {"kb-admin"}


# ================================================================= privacy
def _listing(root: pathlib.Path) -> set[str]:
    return {str(p.relative_to(root)) for p in root.rglob("*")}


def test_nothing_from_an_upload_reaches_the_disk(c, kb, monkeypatch):
    import tempfile

    def refuse(*args, **kwargs):
        raise AssertionError("an upload touched the disk")
    for name in ("SpooledTemporaryFile", "TemporaryFile", "NamedTemporaryFile", "mkstemp"):
        monkeypatch.setattr(tempfile, name, refuse)
    monkeypatch.setattr("starlette.formparsers.SpooledTemporaryFile", refuse)
    monkeypatch.setattr(storage, "write_blob", refuse)
    monkeypatch.setattr(storage, "write_extract", refuse)
    data_dir = pathlib.Path(doc_main.settings.data_dir)
    before = _listing(data_dir)
    # over a megabyte, the size Starlette's own parser would have spooled to disk
    big = _source(*["financial_analysis: Read stock days with receivable days."] * 30_000)
    assert len(big) > 1024 * 1024
    assert upload(c, kb, big).json()["status"] == "ready"
    document = docx.Document()
    document.add_paragraph("financial_analysis: Read retention money with the order book.")
    document.add_paragraph(uuid.uuid4().hex)
    buffer = io.BytesIO()
    document.save(buffer)
    r = upload(c, kb, content=buffer.getvalue(), filename="knowledge.docx",
               ctype="application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    assert r.status_code == 202 and r.json()["status"] == "ready", r.text
    assert _listing(data_dir) == before


def _stored_rows(upload_id: str, guide_id: str) -> str:
    """Every column of this upload's row, its guide's row and the guide's
    versions."""
    with doc_main.SessionLocal() as db:
        rows = [db.get(KnowledgeUpload, upload_id), db.get(KnowledgeGuide, guide_id)]
        rows += db.scalars(select(KnowledgeGuideVersion).where(
            KnowledgeGuideVersion.guide_id == guide_id)).all()
        out = [{col.key: getattr(row, col.key) for col in type(row).__table__.columns}
               for row in rows]
    return json.dumps(out, default=str, ensure_ascii=False)


def test_the_filename_and_the_names_to_remove_are_nowhere(c, kb, captured_audit, caplog):
    caplog.set_level(logging.DEBUG)
    filename = "Northwind-Ridge-credit-proposal-for-Contoso-Bayview.txt"
    names = ["Contoso Bayview", "Tailspin Ridge"]
    text = _source("financial_analysis: Contoso Bayview and Tailspin Ridge share a yard.")
    r = upload(c, kb, text, filename=filename, names_to_remove="\n".join(names))
    assert r.status_code == 202 and r.json()["status"] == "ready", r.text
    _accept(c, r.json()["id"])
    secrets = [filename, "Northwind-Ridge", "credit-proposal", *names]
    stored = _stored_rows(r.json()["id"], kb.guide_id).lower()
    events = json.dumps(captured_audit).lower()
    logged = "\n".join(record.getMessage() for record in caplog.records).lower()
    for secret in secrets:
        assert secret.lower() not in stored, secret
        assert secret.lower() not in events, secret
        assert secret.lower() not in logged, secret
    # the names were never sent to the model either: only the file's text was
    assert all("names_to_remove" not in call for call in kb.notes_calls)


def test_the_known_names_are_every_party_and_borrower_on_the_platform(c):
    """The real reader, against the service's own database: no `kb` here."""
    borrower, guarantor = f"Contoso{uuid.uuid4().hex[:6]} Bayview", "Tailspin Ridge Works"
    with doc_main.SessionLocal() as db:
        case = Case(borrower_name=borrower, segment="corporate", relationship="etb",
                    industry_code="x", created_by=f"kb-{uuid.uuid4().hex[:8]}")
        case.parties.append(Party(name=guarantor, kind="guarantor"))
        db.add(case)
        db.commit()
    known = service.known_names()
    assert borrower in known and guarantor in known


# ======================================= what is screened again, and when (VS-9, VS-16)
WORKING_GROUP = "- The Working Group on Infrastructure Financing proposed longer tenors."
WORKING_CAPITAL = "- Working Capital limits are reviewed every 12 months."


def _stored(bench, content: dict) -> int:
    """A version written straight to the database, the way an earlier release
    or an earlier screen left it: its text is not what today's screen would
    write. Returns its number."""
    service._ensure_guide(service._guide_target(bench.guide_id))
    content = block.normalise_content(content)
    with doc_main.SessionLocal() as db:
        guide = db.get(KnowledgeGuide, bench.guide_id)
        version = service._write_version(
            db, guide, content=content, meta=service._sections_meta(SECTIONS, [[]], content),
            source="manual_edit", template_key="kb-template", template_version=1,
            upload_id=None, upload_refs=[], note="", removals=[],
            base_version_no=guide.current_version_no,
            principal=types.SimpleNamespace(username="kb-admin"))
        db.commit()
        return version.version_no


def _put(c, bench, content: dict, base: int, names: str | None = None) -> dict:
    body = {"content": content, "note": "", "base_version_no": base}
    if names is not None:
        body["names_to_remove"] = names
    r = c.put(f"/api/knowledge/guides/{bench.guide_id}", json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_hand_edit_screens_only_the_fields_it_changes(c, kb, captured_audit):
    """VS-9: the SPA sends every field on a save. The fields whose text the
    admin did not change are stored as they were, and the changed ones are
    screened together, learning nothing from the rest: a phrase in a field
    nobody touched cannot take words out of the one that was edited."""
    kept = "- Read the dealer network before the accounts."
    base = _stored(kb, {"overview": WORKING_GROUP, "sections": {
        "industry_overview": kept, "financial_analysis": "- Read the order book."}})
    edited = f"{WORKING_CAPITAL}\n- Contoso Steels Limited pays its suppliers late."
    out = _put(c, kb, {"overview": WORKING_GROUP, "sections": {
        "industry_overview": kept, "financial_analysis": edited}}, base)
    saved = out["guide"]["content"]
    assert saved["overview"] == WORKING_GROUP
    assert saved["sections"]["industry_overview"] == kept
    assert saved["sections"]["financial_analysis"] == \
        f"{WORKING_CAPITAL}\n- {NAME} pays its suppliers late."
    # what the screen took out, and the counts, are the edited field's only
    assert [(r["field"], r["kind"]) for r in out["removals"]] == [("financial_analysis", "name")]
    event = _events(captured_audit, "settings.knowledge_guide_edited")[-1]
    assert event["detail"]["removal_counts"] == {"name": 1, "identifier": 0, "figure": 0}
    version = c.get(f"/api/knowledge/guides/{kb.guide_id}/versions/{out['version_no']}",
                    headers=ADMIN).json()
    assert version["removals"] == out["removals"]


def test_a_field_left_as_it_was_is_not_screened_again_even_if_the_screen_would_change_it(
        c, kb):
    """Text an earlier screen kept stays as it was stored until someone edits
    that field: saving another field is not a reason to rewrite it."""
    earlier = "- Fabrikam Traders Limited was the example this guide was written from."
    base = _stored(kb, {"overview": "- Read the order book.",
                        "sections": {"industry_overview": earlier}})
    out = _put(c, kb, {"overview": "- Read the order book first.",
                       "sections": {"industry_overview": earlier}}, base)
    assert out["guide"]["content"]["sections"]["industry_overview"] == earlier
    assert out["removals"] == []
    # once the admin edits that field, it is screened
    out = _put(c, kb, {"overview": "- Read the order book first.",
                       "sections": {"industry_overview": earlier + "\n- Ask about retention."}},
               out["version_no"])
    assert "Fabrikam" not in out["guide"]["content"]["sections"]["industry_overview"]
    assert {r["field"] for r in out["removals"]} == {"industry_overview"}


def test_the_names_the_admin_lists_are_taken_from_the_fields_the_edit_changed(c, kb):
    """The changed fields are screened with the names the admin listed, and
    the name goes from each of them."""
    base = _stored(kb, {"overview": "- Read the order book.",
                        "sections": {"financial_analysis": "- Test cover first."}})
    out = _put(c, kb, {"overview": "- Read the order book. Northwind Example asked why.",
                       "sections": {"financial_analysis": "- Test cover first.",
                                    "industry_overview": "- Northwind Example sells steel."}},
               base, names="Northwind Example")
    saved = out["guide"]["content"]
    assert saved["overview"] == f"- Read the order book. {NAME} asked why."
    assert saved["sections"]["industry_overview"] == f"- {NAME} sells steel."
    assert saved["sections"]["financial_analysis"] == "- Test cover first."
    assert sorted(r["field"] for r in out["removals"]) == ["_overview", "industry_overview"]


def test_an_accept_with_edits_screens_only_the_fields_the_admin_changed(c, kb, captured_audit):
    """VS-9, the accept: the proposal was screened when it was written. A field
    the admin left as proposed is saved as proposed; the edited ones are
    screened together, and only their removals are returned and counted."""
    body = _ready(c, kb, f"industry_overview: {WORKING_CAPITAL[2:]}")
    detail = c.get(f"/api/knowledge/uploads/{body['id']}", headers=ADMIN).json()
    after = {s["code"]: s["after"] for s in detail["sections"]}
    assert after["industry_overview"] == WORKING_CAPITAL
    content = {"overview": after["_overview"], "sections": {
        "financial_analysis": after["financial_analysis"] + "\n" + WORKING_GROUP
        + "\n- Contoso Steels Limited pays its suppliers late.",
        "industry_overview": after["industry_overview"]}}
    out = _accept(c, body["id"], {"content": content, "note": ""})
    saved = out["guide"]["content"]
    assert saved["overview"] == after["_overview"]
    assert saved["sections"]["industry_overview"] == WORKING_CAPITAL
    assert "Contoso" not in saved["sections"]["financial_analysis"]
    assert {r["field"] for r in out["removals"]} == {"financial_analysis"}
    event = _events(captured_audit, "settings.knowledge_upload_accepted")[-1]
    assert event["detail"]["edited"] is True
    assert event["detail"]["removal_counts"] == screen.counts(out["removals"])


def test_an_accept_whose_content_is_the_proposal_screens_nothing(c, kb, captured_audit):
    body = _ready(c, kb)
    detail = c.get(f"/api/knowledge/uploads/{body['id']}", headers=ADMIN).json()
    after = {s["code"]: s["after"] for s in detail["sections"]}
    content = {"overview": after["_overview"],
               "sections": {k: v for k, v in after.items() if k != "_overview"}}
    out = _accept(c, body["id"], {"content": content, "note": ""})
    assert out["removals"] == []
    event = _events(captured_audit, "settings.knowledge_upload_accepted")[-1]
    assert event["detail"]["edited"] is False


def test_the_merge_screens_every_field_it_wrote_together(c, kb, captured_audit):
    """VS-16: a name the merge writes with its suffix in one section is learnt
    for every section the merge wrote, so its bare mention in another goes
    too. Each removal still names its own field."""
    _accept(c, _ready(c, kb, "industry_overview: Ask how long the order book runs.")["id"])

    def merge(request):
        extra = {"financial_analysis": "\n- Northwind Traders Limited funds its dealers.",
                 "industry_overview": "\n- Northwind Traders leads the region on price."}
        return {"text": request["current"] + extra.get(request["section"]["code"], ""),
                "parse_ok": True, "model": "mock", "usage": {}, "offline": True}

    kb.merge_reply = merge
    two = _ready(c, kb, "industry_overview: Read the dealer network.",
                 "financial_analysis: Read the dealer finance book.")
    detail = c.get(f"/api/knowledge/uploads/{two['id']}", headers=ADMIN).json()
    after = {s["code"]: s["after"] for s in detail["sections"]}
    assert f"- {NAME} funds its dealers." in after["financial_analysis"]
    assert f"- {NAME} leads the region on price." in after["industry_overview"]
    assert "Northwind" not in json.dumps(after)
    merged = [r for r in detail["removals"] if r["field"] in ("financial_analysis",
                                                              "industry_overview")]
    assert sorted(r["field"] for r in merged) == ["financial_analysis", "industry_overview"]
    for removal in merged:
        text = after[removal["field"]]
        assert text[removal["start"]:removal["end"]] == NAME
    ready = _events(captured_audit, "settings.knowledge_upload_ready")[-1]
    assert ready["detail"]["removal_counts"]["name"] >= 2


# ============================================================== the words (VD-11)
def test_a_read_while_the_industry_list_is_down_does_not_speak_of_saving(c, kb):
    kb.published = ApiError(503, "upstream_unavailable", "master down")
    for path in (f"/api/knowledge/guides/{kb.guide_id}",
                 f"/api/knowledge/guides/{kb.guide_id}/versions"):
        r = c.get(path, headers=ADMIN)
        assert r.status_code == 503 and _error(r)["code"] == "industry_master_unavailable"
        assert _error(r)["message"] == "The industry list could not be read. Try again later."
    # a write still says that nothing was saved
    r = c.put(f"/api/knowledge/guides/{kb.guide_id}",
              json={"content": {"overview": "- x", "sections": {}}, "note": "",
                    "base_version_no": 0}, headers=ADMIN)
    assert r.status_code == 503
    assert _error(r)["message"] == \
        "The industry list could not be read, so nothing was saved. Try again later."


def test_a_memo_link_sent_as_the_id_is_told_what_an_id_is(c, kb):
    r = c.post("/api/knowledge/uploads/from-memo",
               json={"cam_id": "https://cam.example.test/cams/0b6d-cam"}, headers=ADMIN)
    assert r.status_code == 422
    assert _error(r)["message"] == "Give the memo's id: letters, digits and hyphens, at most 64."
    assert _error(r)["details"] == {"reason": "bad_field", "field": "cam_id"}


def test_a_discard_that_loses_both_races_says_the_upload_changed_meanwhile(c, kb, monkeypatch):
    from sqlalchemy import false
    body = _ready(c, kb)
    real = service.update
    monkeypatch.setattr(service, "update", lambda table: real(table).where(false()))
    r = c.post(f"/api/knowledge/uploads/{body['id']}/discard", json={"note": ""},
               headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "not_discardable"
    assert _error(r)["message"] == \
        "This upload changed while it was being discarded. Reload it and try again."


# ============================================= whether a failed upload kept its notes
def test_an_upload_says_whether_its_notes_are_kept_and_what_it_was(c, kb, captured_audit):
    """VD-03, VD-13: the words for a failure depend on whether the notes were
    kept (then it can be merged again) and on whether it was a file or a memo.
    The summary and the failed event say both; neither says any text."""
    def refuse(request):
        raise ApiError(502, "genai_upstream_error", "down")

    def failed_event(upload_id):
        (event,) = [e for e in _events(captured_audit, "settings.knowledge_upload_failed")
                    if e["entity_id"] == upload_id]
        return event["detail"]

    kb.notes_reply = refuse
    at_notes = upload(c, kb).json()
    assert (at_notes["stage"], at_notes["failure_code"]) == ("notes", "model_error")
    assert at_notes["notes_available"] is False
    assert (failed_event(at_notes["id"])["source"],
            failed_event(at_notes["id"])["notes_available"]) == ("upload", False)
    kb.notes_reply = None
    ready = _ready(c, kb)
    assert ready["notes_available"] is True
    accepted = _accept(c, ready["id"])
    assert accepted["upload"]["notes_available"] is False  # cleared on accept
    kb.merge_reply = lambda request: {"text": "", "parse_ok": False}
    at_merge = upload(c, kb, _source("financial_analysis: Read receivable days.")).json()
    assert (at_merge["stage"], at_merge["notes_available"]) == ("merging", True)
    assert failed_event(at_merge["id"])["notes_available"] is True
    listed = {u["id"]: u for u in service.list_uploads(None)}
    assert listed[at_merge["id"]]["notes_available"] is True
    assert listed[at_notes["id"]]["notes_available"] is False
    # a memo with nothing to read fails as a memo
    cam_id = str(uuid.uuid4())
    kb.memos[cam_id] = {"id": cam_id, "case_id": _memo_case(kb), "status": "final",
                        "title": "Credit memo", "sections": [
                            {"section_code": "_gaps", "name": "Data gaps", "order": 9,
                             "part": "", "content": "generated"}]}
    r = c.post("/api/knowledge/uploads/from-memo", json={"cam_id": cam_id}, headers=ADMIN)
    assert r.status_code == 201, r.text
    memo = r.json()
    assert (memo["status"], memo["failure_code"], memo["source"]) == \
        ("failed", "no_text", "finalised_memo")
    assert (failed_event(memo["id"])["source"],
            failed_event(memo["id"])["notes_available"]) == ("finalised_memo", False)


# ================================== the third verification (V3B-1, V3B-4, V3B-7)
def test_a_listed_name_left_in_a_section_the_edit_did_not_change_is_named(c, kb,
                                                                          captured_audit):
    """V3B-1: a field the edit left as it was is stored as it was (VS-9), even
    when it holds a name listed now. The answer names each such field, so the
    admin is told where a listed name still stands; nothing in it is changed,
    and the event carries no name."""
    leaked = "- Fabrikam Example supplies the region."
    content = {"overview": "- Read the order book.",
               "sections": {"industry_overview": leaked,
                            "financial_analysis": "- Test cover first."}}
    base = _stored(kb, content)
    # the names alone, in another case: nothing changed, so no version, but the
    # field that still holds the name is named
    out = _put(c, kb, content, base, names="fabrikam example")
    assert (out["unchanged"], out["version_no"], out["removals"]) == (True, base, [])
    assert out["listed_names_left_in"] == ["industry_overview"]
    assert out["guide"]["content"]["sections"]["industry_overview"] == leaked
    # another field changed and holding the name too: it goes there, and stays,
    # named, in the field the edit did not touch
    edited = {"overview": "- Read the order book. Fabrikam Example asked why.",
              "sections": {"industry_overview": leaked,
                           "financial_analysis": "- Test cover first."}}
    out = _put(c, kb, edited, base, names="Fabrikam Example")
    saved = out["guide"]["content"]
    assert out["unchanged"] is False
    assert saved["overview"] == f"- Read the order book. {NAME} asked why."
    assert saved["sections"]["industry_overview"] == leaked
    assert [(r["field"], r["kind"]) for r in out["removals"]] == [("_overview", "name")]
    assert out["listed_names_left_in"] == ["industry_overview"]
    event = _events(captured_audit, "settings.knowledge_guide_edited")[-1]
    assert "Fabrikam" not in json.dumps(event)
    # the overview is named as the removals name it
    moved = {"overview": "- Fabrikam Example reads the order book.",
             "sections": {"industry_overview": "- A dealer supplies the region.",
                          "financial_analysis": "- Test cover first."}}
    out = _put(c, kb, moved, out["version_no"])
    assert out["listed_names_left_in"] == []          # no name was listed
    out = _put(c, kb, {**moved, "sections": {**moved["sections"],
                                             "financial_analysis": "- Test cover twice."}},
               out["version_no"], names="Fabrikam Example")
    assert out["listed_names_left_in"] == ["_overview"]
    # a listed name that stands nowhere: an empty list
    out = _put(c, kb, {**moved, "overview": "- Read the order book."}, out["version_no"],
               names="Fabrikam Example\nNorthwind Example")
    assert out["listed_names_left_in"] == []


def test_a_rollback_answers_no_listed_names(c, kb):
    base = _stored(kb, {"overview": "- Read the order book.", "sections": {}})
    _put(c, kb, {"overview": "- Read the order book first.", "sections": {}}, base)
    r = c.post(f"/api/knowledge/guides/{kb.guide_id}/rollback",
               json={"version_no": base, "note": "", "base_version_no": base + 1},
               headers=ADMIN)
    assert r.status_code == 200, r.text
    assert "listed_names_left_in" not in r.json()


def test_a_discard_records_why_a_stopped_upload_had_stopped(c, kb, monkeypatch,
                                                            captured_audit):
    """V3B-4: the discard event says what code the upload had stopped on, so
    the trail can tell a file the virus check refused from one it never read
    because the check could not be reached."""
    real_scan, outage = service.av.scan, [True]
    monkeypatch.setattr(service.av, "scan", lambda content, name: "scanner unreachable"
                        if outage[0] else real_scan(content, name))
    down = upload(c, kb).json()
    assert (down["status"], down["failure_code"]) == ("quarantined", "av_unavailable")
    outage[0] = False
    refused = upload(c, kb, content=b"prefix " + EICAR_SIGNATURE + b" suffix").json()
    ready = _ready(c, kb, "industry_overview: Ask about retention money.")
    for body in (down, refused, ready):
        r = c.post(f"/api/knowledge/uploads/{body['id']}/discard", json={"note": ""},
                   headers=ADMIN)
        assert r.status_code == 200, r.text
    said = {e["entity_id"]: e["detail"]
            for e in _events(captured_audit, "settings.knowledge_upload_discarded")}
    assert (said[down["id"]]["previous_status"], said[down["id"]]["failure_code"]) == \
        ("quarantined", "av_unavailable")
    assert said[refused["id"]]["failure_code"] == "malware_signature"
    assert (said[ready["id"]]["previous_status"], said[ready["id"]]["failure_code"]) == \
        ("ready", "")


def test_a_discard_refused_says_which_of_the_two_reasons_it_was(c, kb, monkeypatch):
    """V3B-7: an upload already decided, and one that moved while it was
    being discarded, are both `not_discardable`; `details.reason` tells them
    apart, so the screen can say which."""
    from sqlalchemy import false
    body = _ready(c, kb)
    _accept(c, body["id"])
    r = c.post(f"/api/knowledge/uploads/{body['id']}/discard", json={"note": ""},
               headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "not_discardable"
    assert _error(r)["details"] == {"reason": "decided", "status": "accepted"}
    other = _ready(c, kb, "industry_overview: Ask about retention money.")
    real = service.update
    monkeypatch.setattr(service, "update", lambda table: real(table).where(false()))
    r = c.post(f"/api/knowledge/uploads/{other['id']}/discard", json={"note": ""},
               headers=ADMIN)
    assert r.status_code == 409 and _error(r)["code"] == "not_discardable"
    assert _error(r)["details"] == {"reason": "changed"}
