"""Structure and third-party support at intake (FR-C01a).

Four transaction facts that change what the memo is: whether the deal is
structured, whether a guarantor or a credit insurer stands behind it, who they
are, and whether repayment depends on them wholly rather than partially. The
last one is the sharp end — if repayment rests on the guarantor, the obligor's
own DSCR is not the repayment test, and a memo that presents it as though it
were has answered the wrong question.

These tests hold the capture, the integrity rules, and — because a captured
field that reaches nothing is decoration — the path through to the run snapshot,
the prompt placeholders and the gap trailer.
"""
from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from cam.services.document import main as doc_main
from cam.services.document import vaf
from cam.services.orchestration import worker
from tests.conftest import make_user_headers

ANALYST = make_user_headers("analyst1", ["analyst"])

BASE = {"borrower_name": "Acme Steel Ltd", "segment": "corporate", "relationship": "etb",
        "industry_code": "steel", "exposure_countries": ["in"], "products": ["term_loan"]}


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setattr(vaf, "classify_document", lambda filename, text, parties=None: None)
    monkeypatch.setattr(doc_main, "fetch_doctype_constraints", lambda code: None)
    with TestClient(doc_main.app) as c:
        yield c


def _create(client, **overrides):
    return client.post("/api/cases", json={**BASE, **overrides}, headers=ANALYST)


def _ok(client, **overrides):
    r = _create(client, **overrides)
    assert r.status_code == 201, r.text
    return r.json()


# ---- capture --------------------------------------------------------------

def test_a_transaction_with_no_support_records_the_negative(client):
    """"Not asked" and "answered no" must not be indistinguishable downstream."""
    case = _ok(client)
    assert case["structured_transaction"] is False
    assert case["has_guarantor"] is False and case["has_insurance"] is False
    assert case["guarantor_count"] == 0 and case["insurer_count"] == 0
    assert case["guarantors"] == [] and case["insurers"] == []
    assert case["repayment_support_dependent"] is False


def test_guarantors_and_insurers_are_recorded_with_their_names(client):
    case = _ok(client, structured_transaction=True,
               has_guarantor=True, guarantor_count=2,
               guarantors=["Al Futtaim Holding LLC", "Emirates NBD PJSC"],
               has_insurance=True, insurer_count=1, insurers=["Euler Hermes"],
               repayment_support_dependent=True)
    assert case["structured_transaction"] is True
    assert case["guarantor_count"] == 2
    assert case["guarantors"] == ["Al Futtaim Holding LLC", "Emirates NBD PJSC"]
    assert case["insurer_count"] == 1 and case["insurers"] == ["Euler Hermes"]
    assert case["repayment_support_dependent"] is True


def test_more_parties_may_be_declared_than_are_named(client):
    """An analyst can know there are three guarantors and be able to name two.
    That is incomplete information, not an error — the difference is disclosed."""
    case = _ok(client, has_guarantor=True, guarantor_count=3,
               guarantors=["Al Futtaim Holding LLC", "Emirates NBD PJSC"])
    assert case["guarantor_count"] == 3
    assert len(case["guarantors"]) == 2


def test_the_count_defaults_to_the_names_supplied(client):
    case = _ok(client, has_guarantor=True, guarantors=["Al Futtaim Holding LLC"])
    assert case["guarantor_count"] == 1


# ---- the integrity rules -------------------------------------------------

def test_naming_more_parties_than_declared_is_rejected(client):
    """The opposite direction is not incomplete information, it is a
    contradiction: three named guarantors means there are at least three."""
    r = _create(client, has_guarantor=True, guarantor_count=2,
                guarantors=["A Holding LLC", "B Bank PJSC", "C Investments LLC"])
    assert r.status_code == 422
    assert "only 2 declared" in r.text


def test_support_parties_without_the_flag_are_rejected(client):
    r = _create(client, guarantors=["Al Futtaim Holding LLC"])
    assert r.status_code == 422
    assert "not marked as having a guarantor" in r.text
    r = _create(client, has_insurance=False, insurer_count=2)
    assert r.status_code == 422


def test_a_support_flag_with_nothing_behind_it_is_rejected(client):
    r = _create(client, has_guarantor=True, guarantor_count=0, guarantors=[])
    assert r.status_code == 422
    assert "at least one guarantor" in r.text


def test_repayment_cannot_depend_on_support_that_does_not_exist(client):
    """The flag that changes what the memo tests cannot be set in the air."""
    r = _create(client, repayment_support_dependent=True)
    assert r.status_code == 422
    assert "has neither" in r.text


def test_duplicate_party_names_are_rejected(client):
    r = _create(client, has_guarantor=True, guarantor_count=2,
                guarantors=["Al Futtaim Holding LLC", "Al Futtaim Holding LLC"])
    assert r.status_code == 422
    assert "unique" in r.text


def test_blank_names_do_not_count_as_parties(client):
    """The form seeds an empty row when the analyst switches the leg on."""
    case = _ok(client, has_guarantor=True, guarantor_count=1,
               guarantors=["Al Futtaim Holding LLC", "  ", ""])
    assert case["guarantors"] == ["Al Futtaim Holding LLC"]


# ---- what the memo is told ----------------------------------------------

@pytest.mark.parametrize("count,names,expected", [
    (0, [], "none"),
    (1, ["Al Futtaim Holding LLC"], "1: Al Futtaim Holding LLC"),
    (2, ["A LLC", "B PJSC"], "2: A LLC, B PJSC"),
    (3, ["A LLC", "B PJSC"], "3 declared, 2 named: A LLC, B PJSC (1 guarantor not yet named)"),
    (3, ["A LLC"], "3 declared, 1 named: A LLC (2 guarantors not yet named)"),
    (2, [], "2 declared, none named"),
])
def test_the_support_line_the_memo_prints(count, names, expected):
    assert worker.render_support_parties(count, names, "guarantor") == expected


def test_a_declared_but_unnamed_party_is_disclosed_in_the_gap_trailer():
    """An unnamed guarantor is an open item. Silence would let the memo read as
    though the support were in place."""
    class _Run:
        gaps: list = []
        resolution = {"case": {"guarantor_count": 3, "guarantors": ["A LLC", "B PJSC"],
                               "insurer_count": 2, "insurers": []}}
    trailer = worker.build_gap_trailer(_Run(), [])
    assert "Support parties declared but not named" in trailer
    assert "1 of 3 guarantors were not named" in trailer
    assert "2 of 2 insurers were not named" in trailer


def test_a_fully_named_support_leg_produces_no_gap():
    class _Run:
        gaps: list = []
        resolution = {"case": {"guarantor_count": 2, "guarantors": ["A LLC", "B PJSC"],
                               "insurer_count": 0, "insurers": []}}
    assert "declared but not named" not in worker.build_gap_trailer(_Run(), [])


def test_the_support_facts_are_available_to_prompts_as_placeholders():
    from cam.common.placeholders import ALLOWED_SCALARS, validate_placeholders
    for token in ("structured_transaction", "guarantors", "insurers",
                  "repayment_support_dependent"):
        assert token in ALLOWED_SCALARS
    assert validate_placeholders(
        "Support: {{guarantors}} / {{insurers}} / {{repayment_support_dependent}} "
        "/ {{structured_transaction}}", set()) == []


def test_the_standing_rules_tell_the_model_not_to_use_obligor_cover_when_support_driven():
    """The rule that connects this to the DSCR work: where repayment rests on the
    guarantor, the obligor's own cover ratios do not answer the question."""
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.content import GENERIC_POLICY, GLOBAL_RULES
    finally:
        sys.path.pop(0)

    clause = next(line for line in GLOBAL_RULES.split("\n") if line.startswith("2c."))
    assert "{{repayment_support_dependent}}" in clause
    assert "do NOT evidence repayment capacity" in clause
    assert "support-driven" in clause
    # and a letter of comfort must not be promoted to a guarantee
    assert "letter of comfort" in clause

    codes = {i["code"] for i in GENERIC_POLICY["items"]}
    assert {"support_provider_assessment", "guarantee_documentation",
            "insurance_cover_terms", "structured_transaction_controls"} <= codes
    support = next(i for i in GENERIC_POLICY["items"]
                   if i["code"] == "support_provider_assessment")
    assert support["severity"] == "breach"


# ---- parties: obligors, guarantors and insurers as one kind of thing --------

def test_intake_creates_a_party_row_for_every_named_entity(client):
    case = _ok(client, group_proposal=True,
               borrowers=["Acme Steel Ltd", "Acme Logistics Pvt Ltd"],
               structured_transaction=True,
               has_guarantor=True, guarantor_count=2,
               guarantors=["Al Futtaim Holding LLC", "Emirates NBD PJSC"],
               has_insurance=True, insurer_count=1, insurers=["Etihad Credit Insurance"])
    by_kind: dict[str, list[str]] = {}
    for p in case["parties"]:
        by_kind.setdefault(p["kind"], []).append(p["name"])
    assert by_kind["borrower"] == ["Acme Steel Ltd", "Acme Logistics Pvt Ltd"]
    assert by_kind["guarantor"] == ["Al Futtaim Holding LLC", "Emirates NBD PJSC"]
    assert by_kind["insurer"] == ["Etihad Credit Insurance"]
    # the borrowers view is unchanged for existing callers
    assert [b["name"] for b in case["borrowers"]] == ["Acme Steel Ltd", "Acme Logistics Pvt Ltd"]
    # and the case's guarantor/insurer names are DERIVED from the rows, so a name
    # lives in exactly one place
    assert case["guarantors"] == ["Al Futtaim Holding LLC", "Emirates NBD PJSC"]


def test_a_document_can_be_attributed_to_a_guarantor(client):
    """The correctness case: a guarantor's audited accounts filed against the
    obligor become the obligor's financials in the memo's own analysis."""
    case = _ok(client, has_guarantor=True, guarantor_count=1,
               guarantors=["Al Futtaim Holding LLC"])
    guarantor = next(p for p in case["parties"] if p["kind"] == "guarantor")
    r = client.post(f"/api/cases/{case['id']}/documents",
                    files={"file": ("g.txt", io.BytesIO(b"Independent auditor's report."), "text/plain")},
                    data={"origin": "upload", "party_id": guarantor["id"]}, headers=ANALYST)
    assert r.status_code == 201, r.text
    assert r.json()["party_id"] == guarantor["id"]


def test_a_party_holding_documents_cannot_be_removed(client):
    case = _ok(client, has_insurance=True, insurer_count=1, insurers=["Euler Hermes"])
    insurer = next(p for p in case["parties"] if p["kind"] == "insurer")
    client.post(f"/api/cases/{case['id']}/documents",
                files={"file": ("p.txt", io.BytesIO(b"policy number 1"), "text/plain")},
                data={"origin": "upload", "party_id": insurer["id"]}, headers=ANALYST)
    r = client.delete(f"/api/cases/{case['id']}/parties/{insurer['id']}", headers=ANALYST)
    assert r.status_code == 409
    assert "attributed to this party" in r.text


def test_adding_a_guarantor_later_raises_the_declared_count(client):
    """Naming a party asserts it exists, so the declared count is a floor."""
    case = _ok(client)
    r = client.post(f"/api/cases/{case['id']}/parties", headers=ANALYST,
                    json={"name": "Al Futtaim Holding LLC", "kind": "guarantor"})
    assert r.status_code == 201, r.text
    after = client.get(f"/api/cases/{case['id']}", headers=ANALYST).json()
    assert after["has_guarantor"] is True and after["guarantor_count"] == 1


def test_two_parties_cannot_share_a_name(client):
    """Segregation matches on the party's name, so a shared name would make both
    of them unattributable."""
    case = _ok(client, has_guarantor=True, guarantor_count=1,
               guarantors=["Acme Holding LLC"])
    r = client.post(f"/api/cases/{case['id']}/parties", headers=ANALYST,
                    json={"name": "Acme Holding LLC", "kind": "insurer"})
    assert r.status_code == 409
    assert "already a party" in r.text


def test_an_unknown_kind_is_rejected(client):
    case = _ok(client)
    r = client.post(f"/api/cases/{case['id']}/parties", headers=ANALYST,
                    json={"name": "Someone Ltd", "kind": "trustee"})
    assert r.status_code == 422


# ---- full dependence belongs to structured transactions --------------------

def test_full_dependence_requires_a_structured_transaction(client):
    r = _create(client, has_guarantor=True, guarantor_count=1,
                guarantors=["Al Futtaim Holding LLC"],
                repayment_support_dependent=True)
    assert r.status_code == 422
    assert "only to a structured transaction" in r.text
    # with the structure declared it is accepted
    case = _ok(client, structured_transaction=True, has_guarantor=True, guarantor_count=1,
               guarantors=["Al Futtaim Holding LLC"], repayment_support_dependent=True)
    assert case["repayment_support_dependent"] is True
