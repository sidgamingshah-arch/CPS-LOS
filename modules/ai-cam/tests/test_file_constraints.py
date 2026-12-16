"""Per-doctype file_constraints enforcement at tag time (FR-C02).

The doctype is unknown at upload, so constraints (formats / max_mb / max_count)
are enforced when a doctype is assigned. fetch_doctype_constraints is
monkeypatched because the real call goes to master-config via the gateway
(absent in unit tests) and fails open.
"""
from __future__ import annotations

import cam.services.document.main as document
from fastapi.testclient import TestClient

from cam.services.document import models as dm
from tests.conftest import make_user_headers

ANALYST = make_user_headers("analyst1", ["analyst"])


def _seed(case_id, docs):
    """docs: list of (doc_id, filename, size_bytes, [pretagged_doctypes])."""
    document.Base.metadata.create_all(document.engine)
    with document.SessionLocal() as db:
        if not db.get(dm.Case, case_id):
            db.add(dm.Case(id=case_id, borrower_name="Acme", segment="mid",
                           relationship="new", industry_code="C10", created_by="analyst1"))
        for doc_id, filename, size, pretags in docs:
            db.add(dm.Document(id=doc_id, case_id=case_id, filename=filename, sha256="a" * 64,
                               size_bytes=size, uploaded_by="analyst1"))
            for dtc in pretags:
                db.add(dm.DocumentTag(document_id=doc_id, doctype_code=dtc, source="user"))
        db.commit()


def test_add_tag_rejects_wrong_format(monkeypatch):
    monkeypatch.setattr(document, "fetch_doctype_constraints",
                        lambda code: {"formats": ["pdf"], "max_mb": 25, "max_count": 5})
    _seed("fc-fmt", [("fc-fmt-d1", "sheet.xlsx", 1000, [])])
    with TestClient(document.app) as c:
        r = c.post("/api/documents/fc-fmt-d1/tags",
                   json={"doctype_code": "audited_financials"}, headers=ANALYST)
    assert r.status_code == 422 and "accepts only" in r.json()["error"]["message"]


def test_add_tag_rejects_oversize(monkeypatch):
    monkeypatch.setattr(document, "fetch_doctype_constraints",
                        lambda code: {"formats": [], "max_mb": 25, "max_count": 5})
    _seed("fc-size", [("fc-size-d1", "big.pdf", 26 * 1024 * 1024, [])])
    with TestClient(document.app) as c:
        r = c.post("/api/documents/fc-size-d1/tags",
                   json={"doctype_code": "audited_financials"}, headers=ANALYST)
    assert r.status_code == 422 and "size limit" in r.json()["error"]["message"]


def test_add_tag_rejects_over_max_count(monkeypatch):
    monkeypatch.setattr(document, "fetch_doctype_constraints",
                        lambda code: {"formats": [], "max_mb": 25, "max_count": 2})
    _seed("fc-count", [
        ("fc-count-d1", "a.pdf", 100, ["bank_statements"]),
        ("fc-count-d2", "b.pdf", 100, ["bank_statements"]),
        ("fc-count-d3", "c.pdf", 100, []),
    ])
    with TestClient(document.app) as c:
        r = c.post("/api/documents/fc-count-d3/tags",
                   json={"doctype_code": "bank_statements"}, headers=ANALYST)
    assert r.status_code == 422 and "at most 2" in r.json()["error"]["message"]


def test_add_tag_allows_within_constraints(monkeypatch):
    monkeypatch.setattr(document, "fetch_doctype_constraints",
                        lambda code: {"formats": ["pdf", "docx"], "max_mb": 25, "max_count": 3})
    _seed("fc-ok", [("fc-ok-d1", "report.pdf", 5000, [])])
    with TestClient(document.app) as c:
        r = c.post("/api/documents/fc-ok-d1/tags",
                   json={"doctype_code": "audited_financials"}, headers=ANALYST)
    assert r.status_code == 201, r.text


def test_fail_open_when_no_constraints(monkeypatch):
    monkeypatch.setattr(document, "fetch_doctype_constraints", lambda code: None)
    _seed("fc-open", [("fc-open-d1", "anything.xlsx", 99 * 1024 * 1024, [])])
    with TestClient(document.app) as c:
        r = c.post("/api/documents/fc-open-d1/tags",
                   json={"doctype_code": "audited_financials"}, headers=ANALYST)
    assert r.status_code == 201, r.text  # no constraints -> not enforced
