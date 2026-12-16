"""document service tests — cases + own-scoping, VAF intake (happy path,
quarantine, duplicates, rejections), tags, completeness, extraction."""
from __future__ import annotations

import hashlib
import io

import pytest
from fastapi.testclient import TestClient
from tests.conftest import make_service_headers, make_user_headers

from cam.services.document import main as doc_main
from cam.services.document import vaf

ANALYST1 = make_user_headers("analyst1", ["analyst"])
ANALYST2 = make_user_headers("analyst2", ["analyst"])
REVIEWER = make_user_headers("reviewer1", ["reviewer"])
AUDITOR = make_user_headers("auditor1", ["auditor"])
ADMIN = make_user_headers("admin1", ["business_admin"])
SERVICE = make_service_headers("orchestration")

CLASSIFY_FINANCIALS = {
    "candidates": [{"doctype_code": "financials", "confidence": 0.75}],
    "threshold": 0.55,
    "best": {"doctype_code": "financials", "confidence": 0.75, "needs_review": False},
}


@pytest.fixture()
def client():
    with TestClient(doc_main.app) as c:
        yield c


@pytest.fixture()
def no_auto_tag(monkeypatch):
    """Tagging service unavailable — intake must proceed untagged."""
    monkeypatch.setattr(vaf, "classify_document", lambda filename, text, parties=None: None)


@pytest.fixture()
def auto_tag_financials(monkeypatch):
    monkeypatch.setattr(vaf, "classify_document",
                        lambda filename, text, parties=None: dict(CLASSIFY_FINANCIALS))


def make_case(client, headers=ANALYST1, borrower="Acme Industries Ltd"):
    resp = client.post("/api/cases", json={
        "borrower_name": borrower, "segment": "corporate",
        "relationship": "etb", "industry_code": "IND-STEEL"}, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


def upload(client, case_id, filename, content, headers=ANALYST1,
           content_type="text/plain", **form):
    data = {k: v for k, v in form.items() if v is not None}
    return client.post(f"/api/cases/{case_id}/documents",
                       files={"file": (filename, io.BytesIO(content), content_type)},
                       data=data, headers=headers)


# ------------------------------------------------------------------ cases

def test_create_case_shape_and_audit(client, captured_audit):
    case = make_case(client)
    assert case["borrower_name"] == "Acme Industries Ltd"
    assert case["segment"] == "corporate"
    assert case["relationship"] == "etb"
    assert case["industry_code"] == "IND-STEEL"
    assert case["status"] == "open"
    assert case["created_by"] == "analyst1"
    assert case["created_at"].endswith("Z")
    events = [e for e in captured_audit if e["action"] == "case.created"]
    assert events and events[0]["case_id"] == case["id"]
    assert events[0]["actor"] == "analyst1"


def test_case_own_scoping(client):
    case = make_case(client)

    # analyst2 cannot see analyst1's case
    assert client.get(f"/api/cases/{case['id']}", headers=ANALYST2).status_code == 403
    assert case["id"] not in {c["id"] for c in
                              client.get("/api/cases", headers=ANALYST2).json()["items"]}
    # owner, reviewer, auditor and service tokens can
    for headers in (ANALYST1, REVIEWER, AUDITOR, SERVICE):
        assert client.get(f"/api/cases/{case['id']}", headers=headers).status_code == 200
        assert case["id"] in {c["id"] for c in
                              client.get("/api/cases", headers=headers).json()["items"]}
    # business_admin has no case:read; unknown id is 404; no token is 401
    assert client.get(f"/api/cases/{case['id']}", headers=ADMIN).status_code == 403
    assert client.get("/api/cases/nope", headers=ANALYST1).status_code == 404
    assert client.get("/api/cases").status_code == 401


def test_case_create_requires_analyst(client):
    resp = client.post("/api/cases", json={
        "borrower_name": "X", "segment": "corporate",
        "relationship": "ntb", "industry_code": "I"}, headers=REVIEWER)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "forbidden"


# ----------------------------------------------------------------- intake

def test_upload_txt_happy_path(client, captured_audit, auto_tag_financials):
    case = make_case(client)
    content = b"Annual report FY2025 with balance sheet and P&L."
    resp = upload(client, case["id"], "annual_report_fy25.txt", content,
                  period_label="FY2025")
    assert resp.status_code == 201, resp.text
    doc = resp.json()
    assert doc["status"] == "ready"
    assert doc["extraction"] == "ok"
    assert doc["sha256"] == hashlib.sha256(content).hexdigest()
    assert doc["size_bytes"] == len(content)
    assert doc["origin"] == "upload"
    assert doc["duplicate_of"] is None
    assert doc["quarantine_reason"] is None
    assert doc["uploaded_by"] == "analyst1"

    # mocked classify result applied as an auto tag, period_label lands on it
    assert len(doc["tags"]) == 1
    tag = doc["tags"][0]
    assert tag["source"] == "auto"
    assert tag["doctype_code"] == "financials"
    assert tag["confidence"] == 0.75
    assert tag["needs_review"] is False
    assert tag["period_label"] == "FY2025"

    # text endpoint: owner and service tokens both read the extract
    for headers in (ANALYST1, SERVICE):
        text_resp = client.get(f"/api/documents/{doc['id']}/text", headers=headers)
        assert text_resp.status_code == 200
        assert text_resp.json()["text"] == content.decode()

    uploaded = [e for e in captured_audit if e["action"] == "document.uploaded"]
    assert uploaded and uploaded[-1]["entity_id"] == doc["id"]
    assert uploaded[-1]["case_id"] == case["id"]
    assert uploaded[-1]["detail"]["sha256"] == doc["sha256"]
    assert uploaded[-1]["detail"]["filename"] == "annual_report_fy25.txt"
    assert uploaded[-1]["detail"]["size_bytes"] == len(content)
    assert uploaded[-1]["detail"]["doctype"] == "financials"
    auto = [e for e in captured_audit if e["action"] == "tag.auto_applied"]
    assert auto and auto[-1]["entity_id"] == tag["id"]


def test_upload_rejects_multiple_files(client, no_auto_tag):
    case = make_case(client)
    resp = client.post(
        f"/api/cases/{case['id']}/documents",
        files=[("file", ("a.txt", io.BytesIO(b"one"), "text/plain")),
               ("file", ("b.txt", io.BytesIO(b"two"), "text/plain"))],
        headers=ANALYST1)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"
    assert client.get(f"/api/cases/{case['id']}/documents",
                      headers=ANALYST1).json() == []


def test_eicar_quarantine(client, captured_audit, monkeypatch):
    def never(filename, text, parties=None):  # quarantined files must not reach tagging
        raise AssertionError("classify_document called for a quarantined file")
    monkeypatch.setattr(vaf, "classify_document", never)

    case = make_case(client)
    resp = upload(client, case["id"], "invoice.txt", b"prefix " + vaf.EICAR_SIGNATURE)
    assert resp.status_code == 201  # record persisted so the user sees why
    doc = resp.json()
    assert doc["status"] == "quarantined"
    assert doc["quarantine_reason"]
    assert doc["tags"] == []
    # content is never stored
    assert not (doc_main.settings.blob_dir / f"{doc['id']}.txt").exists()
    assert not (doc_main.settings.extract_dir / f"{doc['id']}.txt").exists()

    text_resp = client.get(f"/api/documents/{doc['id']}/text", headers=ANALYST1)
    assert text_resp.status_code == 409
    assert text_resp.json()["error"]["code"] == "quarantined"

    actions = {e["action"] for e in captured_audit if e["entity_id"] == doc["id"]}
    assert actions == {"document.quarantined"}


def test_duplicate_detection_warns_and_proceeds(client, no_auto_tag):
    case = make_case(client)
    content = b"identical stock statement content"
    first = upload(client, case["id"], "stock_jan.txt", content).json()
    assert first["duplicate_of"] is None
    second = upload(client, case["id"], "stock_jan_copy.txt", content).json()
    assert second["duplicate_of"] == first["id"]
    assert second["status"] == "ready"  # warn-and-proceed (FR-C07)
    # a different case is unaffected
    other = make_case(client, borrower="Other Co")
    assert upload(client, other["id"], "stock_jan.txt", content).json()["duplicate_of"] is None


def test_extension_size_and_empty_rejections(client, no_auto_tag, monkeypatch):
    case = make_case(client)

    exe = upload(client, case["id"], "payload.exe", b"MZ...")
    assert exe.status_code == 201
    assert exe.json()["status"] == "quarantined"
    assert "not allowed" in exe.json()["quarantine_reason"]

    empty = upload(client, case["id"], "empty.txt", b"").json()
    assert empty["status"] == "quarantined"
    assert "empty" in empty["quarantine_reason"]

    monkeypatch.setattr(vaf.settings, "max_upload_mb", 0)
    big = upload(client, case["id"], "big.txt", b"x").json()
    assert big["status"] == "quarantined"
    assert "exceeds" in big["quarantine_reason"]


def test_whitespace_only_text_is_no_text(client, no_auto_tag):
    case = make_case(client)
    doc = upload(client, case["id"], "blank.txt", b"   \n\t  ").json()
    assert doc["status"] == "no_text"
    assert doc["extraction"] == "empty"


def test_pdf_extraction_with_real_pdf(client, no_auto_tag):
    from fpdf import FPDF
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("helvetica", size=12)
    pdf.cell(text="Audited balance sheet FY2025 for Acme Industries")
    content = bytes(pdf.output())

    case = make_case(client)
    resp = upload(client, case["id"], "audited_financials.pdf", content,
                  content_type="application/pdf")
    assert resp.status_code == 201, resp.text
    doc = resp.json()
    assert doc["status"] == "ready"
    assert doc["extraction"] == "ok"
    text = client.get(f"/api/documents/{doc['id']}/text", headers=ANALYST1).json()["text"]
    assert "Audited balance sheet FY2025" in text


def test_pull_from_repository(client, captured_audit, auto_tag_financials):
    import pathlib
    repo = pathlib.Path(doc_main.settings.data_dir) / "repository"
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "audited_fin_2025.txt").write_bytes(b"Audited financials pulled from DMS.")

    case = make_case(client)
    resp = client.post(f"/api/cases/{case['id']}/pull",
                       json={"source": "repository", "external_ref": "audited_fin_2025.txt"},
                       headers=ANALYST1)
    assert resp.status_code == 201, resp.text
    doc = resp.json()
    assert doc["origin"] == "repository"
    assert doc["status"] == "ready"
    assert doc["tags"][0]["source"] == "auto"  # same pipeline incl. auto-tag

    pulled = [e for e in captured_audit if e["action"] == "document.pulled"]
    assert pulled and pulled[-1]["detail"]["external_ref"] == "audited_fin_2025.txt"
    assert pulled[-1]["detail"]["sha256"] == doc["sha256"]

    missing = client.post(f"/api/cases/{case['id']}/pull",
                          json={"source": "repository", "external_ref": "nope.txt"},
                          headers=ANALYST1)
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "not_found"

    bad_source = client.post(f"/api/cases/{case['id']}/pull",
                             json={"source": "sharepoint", "external_ref": "x.txt"},
                             headers=ANALYST1)
    assert bad_source.status_code == 422


def test_upload_permissions(client, no_auto_tag):
    case = make_case(client)
    # reviewer lacks docs:manage
    assert upload(client, case["id"], "a.txt", b"x", headers=REVIEWER).status_code == 403
    # analyst2 cannot upload into analyst1's case
    assert upload(client, case["id"], "a.txt", b"x", headers=ANALYST2).status_code == 403


def test_delete_document_removes_files_and_audits(client, captured_audit, no_auto_tag):
    case = make_case(client)
    doc = upload(client, case["id"], "temp.txt", b"to be deleted").json()
    blob = doc_main.settings.blob_dir / f"{doc['id']}.txt"
    extract = doc_main.settings.extract_dir / f"{doc['id']}.txt"
    assert blob.exists() and extract.exists()

    resp = client.delete(f"/api/documents/{doc['id']}", headers=ANALYST1)
    assert resp.status_code == 204
    assert not blob.exists() and not extract.exists()
    assert client.get(f"/api/documents/{doc['id']}", headers=ANALYST1).status_code == 404

    deleted = [e for e in captured_audit if e["action"] == "document.deleted"]
    assert deleted and deleted[-1]["entity_id"] == doc["id"]
    assert deleted[-1]["detail"]["sha256"] == doc["sha256"]


# ------------------------------------------------------------------- tags

def test_tag_crud_with_audit(client, captured_audit, no_auto_tag):
    case = make_case(client)
    doc = upload(client, case["id"], "kyc_pack.txt", b"KYC documents").json()
    assert doc["tags"] == []  # classify returned None -> no auto tag

    created = client.post(f"/api/documents/{doc['id']}/tags",
                          json={"doctype_code": "kyc", "period_label": "FY2024",
                                "seq_order": 1},
                          headers=ANALYST1)
    assert created.status_code == 201, created.text
    tag = created.json()
    assert tag["source"] == "user"
    assert tag["needs_review"] is False
    assert tag["confidence"] is None
    assert tag["period_label"] == "FY2024"
    assert tag["seq_order"] == 1
    assert tag["page_range"] is None
    added = [e for e in captured_audit if e["action"] == "tag.added"]
    assert added and added[-1]["detail"]["after"]["doctype_code"] == "kyc"
    assert added[-1]["case_id"] == case["id"]

    patched = client.patch(f"/api/documents/{doc['id']}/tags/{tag['id']}",
                           json={"doctype_code": "financials", "seq_order": 2},
                           headers=ANALYST1)
    assert patched.status_code == 200
    assert patched.json()["doctype_code"] == "financials"
    assert patched.json()["seq_order"] == 2
    changed = [e for e in captured_audit if e["action"] == "tag.changed"]
    assert changed[-1]["detail"]["before"]["doctype_code"] == "kyc"
    assert changed[-1]["detail"]["after"]["doctype_code"] == "financials"

    # tag now visible on the document
    doc_now = client.get(f"/api/documents/{doc['id']}", headers=ANALYST1).json()
    assert [t["doctype_code"] for t in doc_now["tags"]] == ["financials"]

    deleted = client.delete(f"/api/documents/{doc['id']}/tags/{tag['id']}",
                            headers=ANALYST1)
    assert deleted.status_code == 204
    removed = [e for e in captured_audit if e["action"] == "tag.removed"]
    assert removed and removed[-1]["detail"]["before"]["id"] == tag["id"]
    assert client.get(f"/api/documents/{doc['id']}",
                      headers=ANALYST1).json()["tags"] == []

    assert client.patch(f"/api/documents/{doc['id']}/tags/{tag['id']}",
                        json={"confirmed": True}, headers=ANALYST1).status_code == 404


def test_confirm_auto_tag_clears_needs_review_keeps_source(client, monkeypatch):
    low_conf = {"candidates": [{"doctype_code": "financials", "confidence": 0.3}],
                "threshold": 0.55,
                "best": {"doctype_code": "financials", "confidence": 0.3,
                         "needs_review": True}}
    monkeypatch.setattr(vaf, "classify_document", lambda filename, text, parties=None: low_conf)
    case = make_case(client)
    doc = upload(client, case["id"], "maybe_financials.txt", b"some text").json()
    tag = doc["tags"][0]
    assert tag["needs_review"] is True and tag["source"] == "auto"

    confirmed = client.patch(f"/api/documents/{doc['id']}/tags/{tag['id']}",
                             json={"confirmed": True}, headers=ANALYST1).json()
    assert confirmed["needs_review"] is False
    assert confirmed["source"] == "auto"  # confirmation does not rewrite provenance


# ----------------------------------------------------------- completeness

def test_completeness_with_mocked_template(client, monkeypatch, auto_tag_financials):
    def fake_resolve(template_key):
        assert template_key == "corp-standard"
        return {"template_key": template_key,
                "template": {"required_doc_types": ["financials", "kyc", "projections"]}}
    monkeypatch.setattr(doc_main, "fetch_resolved_template", fake_resolve)

    case = make_case(client)
    doc = upload(client, case["id"], "annual_report.txt", b"financial text").json()
    assert doc["tags"][0]["doctype_code"] == "financials"  # auto
    client.post(f"/api/documents/{doc['id']}/tags", json={"doctype_code": "kyc"},
                headers=ANALYST1)

    # a tag on a quarantined document must NOT count as present
    quarantined = upload(client, case["id"], "bad.txt",
                         vaf.EICAR_SIGNATURE).json()
    client.post(f"/api/documents/{quarantined['id']}/tags",
                json={"doctype_code": "projections"}, headers=ANALYST1)

    resp = client.get(f"/api/cases/{case['id']}/completeness",
                      params={"template_key": "corp-standard"}, headers=ANALYST1)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["required"] == ["financials", "kyc", "projections"]
    assert body["present"] == ["financials", "kyc"]
    assert body["missing"] == ["projections"]
    assert body["unreadable"] == {}
    assert body["can_proceed"] is True


def test_a_document_with_no_extractable_text_is_not_a_present_required_document(
        client, monkeypatch, auto_tag_financials):
    """The defect this pins: a scanned PDF is stored `no_text` and auto-tagged
    from its filename anyway (fail-open, by design — the filename still carries
    signal). Counting that tag as present told the analyst "all present" at the
    one moment they could have acted, and told a credit committee nothing was
    unusable while the audited financials were an empty string.

    OCR being a documented v1 gap is why the text is missing. It is not a reason
    to report the document as read.
    """
    def fake_resolve(template_key):
        return {"template_key": template_key,
                "template": {"required_doc_types": ["financials"]}}
    monkeypatch.setattr(doc_main, "fetch_resolved_template", fake_resolve)

    case = make_case(client)
    # a PDF with no text layer: accepted, stored, tagged from its name, empty
    doc = upload(client, case["id"], "Acme_Audited_Financials_FY2025.pdf",
                 b"%PDF-1.4 no text layer here").json()
    assert doc["status"] == "no_text"
    assert doc["tags"] and doc["tags"][0]["doctype_code"] == "financials"

    body = client.get(f"/api/cases/{case['id']}/completeness",
                      params={"template_key": "corp-standard"},
                      headers=ANALYST1).json()
    assert body["present"] == []
    assert body["missing"] == ["financials"]
    # and it is reported as the more actionable kind of gap, with the filename,
    # because "we have it and cannot read it" is fixable by re-uploading
    assert body["unreadable"] == {"financials": ["Acme_Audited_Financials_FY2025.pdf"]}


# ------------------------------------------------- the text read is pinnable
#
# A service token is EXEMPT from analyst own-scoping here (`_scoped_case`), because
# the generation pipeline reads documents across cases. That exemption is what made
# the CAM chat's attachment path as wide as the whole corpus: it forwarded
# client-supplied `attached_document_ids` under a service token, so a hand-crafted
# request named another borrower's document and read its extracted text back
# through the model's reply. `case_id` lets a caller acting for a user PIN the read,
# and this service enforces it — the boundary belongs to the side that owns the
# data, not to the discipline of every caller.

def test_a_text_read_pinned_to_the_wrong_transaction_is_refused(client, no_auto_tag):
    case_a = make_case(client, borrower="Acme Industries Ltd")
    case_b = make_case(client, borrower="Northline Trading FZE")
    doc = upload(client, case_a["id"], "financials.txt",
                 b"Revenue for the year was 4,210.0 million.").json()

    # a service token can read it unpinned, as the pipeline does
    unpinned = client.get(f"/api/documents/{doc['id']}/text", headers=SERVICE)
    assert unpinned.status_code == 200
    assert "4,210.0" in unpinned.json()["text"]

    # ...and is refused the moment it claims to be acting on the other case
    wrong = client.get(f"/api/documents/{doc['id']}/text?case_id={case_b['id']}",
                       headers=SERVICE)
    assert wrong.status_code == 403, wrong.text
    assert "different transaction" in wrong.text

    # the right case still reads
    right = client.get(f"/api/documents/{doc['id']}/text?case_id={case_a['id']}",
                       headers=SERVICE)
    assert right.status_code == 200
    assert "4,210.0" in right.json()["text"]


def test_the_pin_binds_a_user_token_too(client, no_auto_tag):
    """Not a service-only guard: a reviewer sees every case, so the same
    cross-transaction read is available to them without it."""
    case_a = make_case(client, borrower="Acme Industries Ltd")
    case_b = make_case(client, borrower="Northline Trading FZE")
    doc = upload(client, case_a["id"], "notes.txt", b"Some extracted content here.").json()
    assert client.get(f"/api/documents/{doc['id']}/text", headers=REVIEWER).status_code == 200
    assert client.get(f"/api/documents/{doc['id']}/text?case_id={case_b['id']}",
                      headers=REVIEWER).status_code == 403


def test_an_unpinned_read_is_still_allowed_for_the_pipeline(client, no_auto_tag):
    """Generation reads a case's documents through the same endpoint and supplies
    no case id. Making `case_id` mandatory HERE would have broken that; it is
    mandatory in the caller that forwards user input instead."""
    import inspect

    sig = inspect.signature(doc_main.get_document_text)
    assert sig.parameters["case_id"].default is None


def test_the_transactions_list_can_be_searched_filtered_and_paged(client):
    """The list used to return every visible case with no filter, limit or
    offset, and the screen above it had no search box — so finding a transaction
    meant scrolling. ADR-0029 argues the opposite principle for the audit trail
    ("the one thing a person arrives holding — a borrower's name") and built the
    search there."""
    first = make_case(client, borrower="Zenith Speciality Steel FZE")
    second = make_case(client, borrower="Zenith Cement PJSC")

    body = client.get("/api/cases?q=speciality", headers=ANALYST1).json()
    assert [c["id"] for c in body["items"]] == [first["id"]]
    assert body["total"] == 1

    # case-insensitive, and a partial word is enough
    assert client.get("/api/cases?q=CEMENT+PJSC", headers=ANALYST1).json()["total"] == 1

    # a status filter, and it composes with the search
    both = client.get("/api/cases?q=zenith", headers=ANALYST1).json()
    assert both["total"] == 2
    assert client.get("/api/cases?q=zenith&status=open",
                      headers=ANALYST1).json()["total"] == 2
    assert client.get("/api/cases?q=zenith&status=finalised",
                      headers=ANALYST1).json()["total"] == 0

    # paging reports the WHOLE count, so a reader is never told a page is all
    page = client.get("/api/cases?q=zenith&limit=1", headers=ANALYST1).json()
    assert len(page["items"]) == 1 and page["total"] == 2 and page["limit"] == 1
    rest = client.get("/api/cases?q=zenith&limit=1&offset=1", headers=ANALYST1).json()
    assert rest["items"][0]["id"] != page["items"][0]["id"]

    # and a limit nobody should be able to ask for is clamped rather than obeyed
    assert client.get("/api/cases?limit=99999", headers=ANALYST1).json()["limit"] == 500
    assert second["id"] in {c["id"] for c in
                            client.get("/api/cases", headers=ANALYST1).json()["items"]}


# --------------------------------------------------------------- legal hold
#
# Retention swept on row age and nothing else: a signed memo on a file under
# dispute was destroyed on its seventh birthday, and the only lever was turning
# retention off for the entire bank. The hold lives on the Case — one place —
# and the other two services read it from here, because a hold that covers the
# memo and not the documents grounding it is not a hold.

def test_a_legal_hold_needs_a_reason_and_records_who_placed_it(client):
    case = make_case(client)
    # a credit role cannot place one: this is a records action, not a credit one
    assert client.patch(f"/api/cases/{case['id']}/legal-hold",
                        json={"hold": True, "reason": "x"},
                        headers=ANALYST1).status_code == 403
    # and an unexplained hold is indistinguishable from a bug
    assert client.patch(f"/api/cases/{case['id']}/legal-hold", json={"hold": True},
                        headers=AUDITOR).status_code == 422

    held = client.patch(f"/api/cases/{case['id']}/legal-hold",
                        json={"hold": True, "reason": "litigation hold, matter 2026-14"},
                        headers=AUDITOR)
    assert held.status_code == 200, held.text
    body = held.json()
    assert body["legal_hold"] is True
    assert body["legal_hold_reason"] == "litigation hold, matter 2026-14"
    assert body["legal_hold_by"] == "auditor1" and body["legal_hold_at"]

    # the sweeps in the other two services read it from here
    holds = client.get("/api/cases/holds", headers=SERVICE).json()
    assert case["id"] in holds["case_ids"]
    entry = next(h for h in holds["holds"] if h["case_id"] == case["id"])
    assert entry["borrower_name"] == body["borrower_name"]
    assert entry["reason"] == "litigation hold, matter 2026-14"

    lifted = client.patch(f"/api/cases/{case['id']}/legal-hold", json={"hold": False},
                          headers=REVIEWER).json()
    assert lifted["legal_hold"] is False and lifted["legal_hold_reason"] == ""
    assert case["id"] not in client.get("/api/cases/holds",
                                        headers=SERVICE).json()["case_ids"]


# ------------------------------------------------------- reading it back
#
# No endpoint returned the original bytes — `storage` had write_blob,
# write_extract, read_extract and delete_doc, and nothing that read a document
# back — and `GET /api/documents/{id}/text`, documented for "any user with
# access to the case", was called from nowhere in the SPA. So an analyst asked
# to confirm a `61% · needs review` machine tag had to decide blind, and a
# reviewer could not check a quoted figure against its source.

def test_an_uploaded_document_can_be_opened_again(client):
    case = make_case(client)
    doc = upload(client, case["id"], "board_pack.txt", b"page one of the pack").json()

    r = client.get(f"/api/documents/{doc['id']}/file", headers=ANALYST1)
    assert r.status_code == 200, r.text
    assert r.content == b"page one of the pack"
    # inline, so a PDF opens in the browser beside the tag being confirmed
    assert r.headers["content-disposition"].startswith("inline")
    assert "board_pack.txt" in r.headers["content-disposition"]

    # own-scoped like every other read of a document
    assert client.get(f"/api/documents/{doc['id']}/file",
                      headers=ANALYST2).status_code == 403


def test_a_quarantined_document_is_never_served_back(client):
    case = make_case(client)
    bad = upload(client, case["id"], "bad.txt", vaf.EICAR_SIGNATURE).json()
    assert bad["status"] == "quarantined"
    r = client.get(f"/api/documents/{bad['id']}/file", headers=ANALYST1)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "quarantined"
