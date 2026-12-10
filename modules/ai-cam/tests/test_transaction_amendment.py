"""A transaction can be corrected, and two memos on one case can be told apart.

Both were frozen. The party API existed and was documented as product behaviour;
no frontend code called any of it, and there was no case-level PATCH at all — so
products, segment, relationship, industry, exposure countries and the structure
flags were permanent for the life of the transaction. A guarantee that surfaced
during diligence could not be recorded.

The prescribed workaround made the case unreadable: every run titles its CAM
`f"CAM — {borrower}"`, the list had no supersede concept and the case page
rendered the title and a status chip with no date and no run link — so after a
correction re-run two rows were both chipped `final` and "which memo did
committee approve" had no answer. The export did not settle it either: the
provenance line carried template, timestamp, run and model but never the
signer, and the filename was `CAM_<8 hex>`.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import cam.services.document.main as document
import cam.services.output.main as output
from tests.conftest import make_service_headers, make_user_headers
from tests.test_document_service import make_case
from tests.test_output_service import create_cam

ANALYST1 = make_user_headers("analyst1", ["analyst"])
ANALYST2 = make_user_headers("analyst2", ["analyst"])
AUDITOR = make_user_headers("auditor1", ["auditor"])
SERVICE = make_service_headers("orchestration")


@pytest.fixture()
def client():
    with TestClient(document.app) as c:
        yield c


# ---- amending the facts ----------------------------------------------------

def test_the_credit_facts_can_be_corrected_after_intake(client):
    case = make_case(client)
    assert case["products"] == [] or isinstance(case["products"], list)
    r = client.patch(f"/api/cases/{case['id']}", headers=ANALYST1, json={
        "segment": "institutional",
        "review_type": "annual_review",
        "products": ["term_loan", "rcf"],
        "structured_transaction": True,
        "has_guarantor": True,
    })
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["segment"] == "institutional"
    assert body["review_type"] == "annual_review"
    assert body["products"] == ["term_loan", "rcf"]
    assert body["structured_transaction"] is True and body["has_guarantor"] is True
    # and it stuck
    assert client.get(f"/api/cases/{case['id']}",
                      headers=ANALYST1).json()["segment"] == "institutional"


def test_an_amendment_cannot_smuggle_in_a_code_the_bank_never_published(
        client, monkeypatch):
    """The PATCH runs the same validation intake runs, so it is not the way
    round it — the UI is not the boundary. Like intake, each check is skipped
    when its list comes back empty, so the taxonomy has to be published for this
    to bite at all; that fail-open rule is tested in test_intake_code_validation."""
    case = make_case(client)
    # `fetch_codelist` returns `{code: parent_code}` for the published entries
    lists = {"segment": {"corporate": "", "institutional": ""},
             "relationship": {"etb": "", "ntb": ""},
             "review_type": {"annual_review": "", "enhancement": ""}}
    monkeypatch.setattr(document, "fetch_codelist", lambda key: lists.get(key, {}))
    monkeypatch.setattr(document, "fetch_industry_codes", lambda: set())

    bad = client.patch(f"/api/cases/{case['id']}", headers=ANALYST1,
                       json={"segment": "not-a-segment"})
    assert bad.status_code == 422, bad.text
    assert "segment" in bad.text
    # the new field is checked on the same rule
    assert client.patch(f"/api/cases/{case['id']}", headers=ANALYST1,
                        json={"review_type": "renewal"}).status_code == 422
    assert client.patch(f"/api/cases/{case['id']}", headers=ANALYST1,
                        json={"review_type": "annual_review"}).status_code == 200


def test_an_amendment_is_recorded_with_before_and_after(client, captured_audit):
    case = make_case(client)
    captured_audit.clear()
    client.patch(f"/api/cases/{case['id']}", headers=ANALYST1,
                 json={"review_type": "enhancement"})
    events = [e for e in captured_audit if e["action"] == "case.updated"]
    assert len(events) == 1
    assert events[0]["detail"]["before"] == {"review_type": ""}
    assert events[0]["detail"]["after"] == {"review_type": "enhancement"}
    assert events[0]["case_id"] == case["id"]


def test_an_amendment_is_own_scoped_and_needs_the_document_capability(client):
    case = make_case(client)
    # another analyst's transaction
    assert client.patch(f"/api/cases/{case['id']}", headers=ANALYST2,
                        json={"review_type": "ntb"}).status_code == 403
    # an auditor reads every case and manages no documents
    assert client.patch(f"/api/cases/{case['id']}", headers=AUDITOR,
                        json={"review_type": "ntb"}).status_code == 403


def test_a_signed_transaction_is_not_amended_in_place(client):
    """A finalised memo is immutable and its facts are what it was assessed
    against; the honest answer is a new transaction, not a quiet rewrite."""
    case = make_case(client)
    client.patch(f"/api/cases/{case['id']}/status", headers=SERVICE,
                 json={"status": "finalised"})
    r = client.patch(f"/api/cases/{case['id']}", headers=ANALYST1,
                     json={"review_type": "ntb"})
    assert r.status_code == 409
    assert "new transaction" in r.text


def test_a_declared_count_is_not_lowered_below_the_parties_already_named(client):
    """`_add_party` treats the declared count as a floor under the names on the
    file; an amendment must not be a way to assert a shortfall that is not
    real."""
    case = make_case(client)
    client.post(f"/api/cases/{case['id']}/parties", headers=ANALYST1,
                json={"name": "Gulf Holding Guarantee Co", "kind": "guarantor"})
    body = client.patch(f"/api/cases/{case['id']}", headers=ANALYST1,
                        json={"guarantor_count": 0}).json()
    assert body["guarantor_count"] == 1
    assert body["guarantors"] == ["Gulf Holding Guarantee Co"]


def test_nothing_amendable_is_an_error_rather_than_a_silent_no_op(client):
    case = make_case(client)
    assert client.patch(f"/api/cases/{case['id']}", headers=ANALYST1,
                        json={}).status_code == 422


# ---- telling two memos apart -----------------------------------------------

def test_a_new_memo_records_the_signed_one_it_replaces():
    with TestClient(output.app) as c:
        first = create_cam(c, created_by="analyst1")
        # a DRAFT is superseded by nothing: it was never issued
        second = create_cam(c, created_by="analyst1", case_id=first["case_id"])
        assert second["supersedes"] is None

        c.post(f"/api/cams/{first['id']}/finalise", headers=ANALYST1)
        third = create_cam(c, created_by="analyst1", case_id=first["case_id"])
        assert third["supersedes"] == first["id"]


def test_the_export_names_the_signer_on_the_document_itself():
    from cam.services.output.exports import _meta_line

    draft = _meta_line({"template_key": "t", "status": "draft", "model_identity": "m"})
    assert "Signed by" not in draft

    signed = _meta_line({"template_key": "t", "status": "final", "model_identity": "m",
                         "finalised_by": "reviewer1",
                         "finalised_at": "2026-09-24T10:00:00Z"})
    assert "Signed by: reviewer1" in signed
    assert "on 2026-09-24" in signed


def test_the_export_filename_says_which_memo_it_is():
    from types import SimpleNamespace
    from datetime import datetime

    from cam.services.output.main import _export_filename

    cam = SimpleNamespace(id="1a2b3c4d-0000-0000-0000-000000000000",
                          title="CAM — Acme Steel Ltd",
                          created_at=datetime(2026, 3, 1),
                          finalised_at=datetime(2026, 9, 24))
    # the SIGNING date, where there is one: that is the version a committee read
    assert _export_filename(cam, "docx") == "CAM_Acme_Steel_Ltd_20260924_1a2b3c4d.docx"

    unsigned = SimpleNamespace(id="ffffffff-0000-0000-0000-000000000000",
                               title="CAM — Gulf Cement PJSC",
                               created_at=datetime(2026, 3, 1), finalised_at=None)
    assert _export_filename(unsigned, "pdf") == "CAM_Gulf_Cement_PJSC_20260301_ffffffff.pdf"

    # a name a filesystem would refuse is reduced, not passed through
    awkward = SimpleNamespace(id="aaaaaaaa-0000-0000-0000-000000000000",
                              title='CAM — A/B "Co" <Ltd>',
                              created_at=datetime(2026, 1, 2), finalised_at=None)
    name = _export_filename(awkward, "docx")
    assert name == "CAM_A_B_Co_Ltd_20260102_aaaaaaaa.docx"


# ---- withdrawing a dead intake --------------------------------------------

def test_a_half_finished_transaction_can_be_abandoned(client):
    """There was no way to: no DELETE for a case, the status route is
    service-only and its Literal had no withdrawn state, so dead intakes sat in
    the list forever with their borrower documents retained. Retention was the
    only removal mechanism — off by default, with a seven-year window."""
    case = make_case(client, borrower="Abandoned Holdings WLL")
    r = client.patch(f"/api/cases/{case['id']}/withdraw", headers=ANALYST1)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "withdrawn"
    # idempotent, so a double-click is not an error
    assert client.patch(f"/api/cases/{case['id']}/withdraw",
                        headers=ANALYST1).status_code == 200

    # out of the working list...
    listed = client.get("/api/cases?q=abandoned+holdings", headers=ANALYST1).json()
    assert listed["total"] == 0
    # ...and still there when asked for by name, because it is a record of a
    # decision not to proceed, not a thing to destroy
    by_status = client.get("/api/cases?q=abandoned+holdings&status=withdrawn",
                           headers=ANALYST1).json()
    assert [c["id"] for c in by_status["items"]] == [case["id"]]
    assert client.get(f"/api/cases/{case['id']}",
                      headers=ANALYST1).status_code == 200


def test_a_signed_transaction_is_not_withdrawn(client):
    case = make_case(client)
    client.patch(f"/api/cases/{case['id']}/status", headers=SERVICE,
                 json={"status": "finalised"})
    r = client.patch(f"/api/cases/{case['id']}/withdraw", headers=ANALYST1)
    assert r.status_code == 409
    assert "signed" in r.text
