"""Transaction intake: the booking-country / group-proposal / multi-borrower /
product inputs, per-borrower document attribution, and the server-side
template-coverage guarantee for a segment + product combination.
"""
from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient

from cam.services.document import main as doc_main
from cam.services.document import vaf
from tests.conftest import make_user_headers

ANALYST = make_user_headers("analyst1", ["analyst"])

BASE = {"borrower_name": "Acme Steel Ltd", "segment": "corporate", "relationship": "etb",
        "industry_code": "steel", "exposure_countries": ["in"], "products": ["term_loan"]}


@pytest.fixture()
def client(monkeypatch):
    # intake must not reach the tagging service or doctype constraints in tests
    monkeypatch.setattr(vaf, "classify_document", lambda filename, text, parties=None: None)
    monkeypatch.setattr(doc_main, "fetch_doctype_constraints", lambda code: None)
    with TestClient(doc_main.app) as c:
        yield c


def _create(client, **overrides):
    r = client.post("/api/cases", json={**BASE, **overrides}, headers=ANALYST)
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, case_id, name="fin.txt", borrower_id=None):
    data = {"origin": "upload"}
    if borrower_id is not None:
        data["party_id"] = borrower_id
    return client.post(f"/api/cases/{case_id}/documents",
                       files={"file": (name, io.BytesIO(b"Revenue was 120 crore in FY2025."), "text/plain")},
                       data=data, headers=ANALYST)


# ---- the transaction inputs ----------------------------------------------

def test_single_borrower_transaction_records_every_input(client):
    case = _create(client)
    assert case["group_proposal"] is False
    assert case["products"] == ["term_loan"]
    # the primary borrower always exists as a row, so attribution is uniform
    assert [(b["name"], b["is_primary"]) for b in case["borrowers"]] == [("Acme Steel Ltd", True)]


def test_group_proposal_creates_one_borrower_per_entity(client):
    case = _create(client, group_proposal=True,
                   borrowers=["Acme Steel Ltd", "Acme Logistics Pvt Ltd", "Acme Power Ltd"])
    assert case["group_proposal"] is True
    names = [b["name"] for b in case["borrowers"]]
    primary = [b["name"] for b in case["borrowers"] if b["is_primary"]]
    # the primary is not duplicated even though it was repeated in the list
    assert names == ["Acme Steel Ltd", "Acme Logistics Pvt Ltd", "Acme Power Ltd"]
    assert primary == ["Acme Steel Ltd"]


def test_group_flag_and_borrowers_must_agree(client):
    r = client.post("/api/cases", json={**BASE, "group_proposal": True}, headers=ANALYST)
    assert r.status_code == 422 and "group proposal" in r.json()["error"]["message"]
    r = client.post("/api/cases", json={**BASE, "borrowers": ["Other Co"]}, headers=ANALYST)
    assert r.status_code == 422 and "group_proposal=true" in r.json()["error"]["message"]


def test_duplicate_borrower_names_rejected(client):
    r = client.post("/api/cases", json={**BASE, "group_proposal": True,
                                        "borrowers": ["Dup Co", "Dup Co"]}, headers=ANALYST)
    assert r.status_code == 422


def test_products_are_deduplicated(client):
    case = _create(client, products=["term_loan", "term_loan", "working_capital"])
    assert case["products"] == ["term_loan", "working_capital"]


# ---- borrowers managed after creation ------------------------------------

def test_add_and_remove_borrowers(client):
    case = _create(client)
    r = client.post(f"/api/cases/{case['id']}/borrowers", json={"name": "Acme Power Ltd"},
                    headers=ANALYST)
    assert r.status_code == 201
    added = r.json()
    listed = client.get(f"/api/cases/{case['id']}/borrowers", headers=ANALYST).json()
    assert {b["name"] for b in listed} == {"Acme Steel Ltd", "Acme Power Ltd"}
    # a second entity makes it a group proposal
    assert client.get(f"/api/cases/{case['id']}", headers=ANALYST).json()["group_proposal"] is True
    # duplicates are rejected
    assert client.post(f"/api/cases/{case['id']}/borrowers", json={"name": "Acme Power Ltd"},
                       headers=ANALYST).status_code == 409
    # removing the last extra returns it to a single-borrower transaction
    assert client.delete(f"/api/cases/{case['id']}/borrowers/{added['id']}",
                         headers=ANALYST).status_code == 204
    assert client.get(f"/api/cases/{case['id']}", headers=ANALYST).json()["group_proposal"] is False


def test_primary_borrower_cannot_be_removed(client):
    case = _create(client)
    primary = case["borrowers"][0]
    r = client.delete(f"/api/cases/{case['id']}/borrowers/{primary['id']}", headers=ANALYST)
    assert r.status_code == 422 and "primary" in r.json()["error"]["message"]


def test_borrower_with_attributed_documents_cannot_be_removed(client):
    case = _create(client, group_proposal=True, borrowers=["Acme Steel Ltd", "Acme Power Ltd"])
    other = next(b for b in case["borrowers"] if not b["is_primary"])
    assert _upload(client, case["id"], borrower_id=other["id"]).status_code == 201
    r = client.delete(f"/api/cases/{case['id']}/borrowers/{other['id']}", headers=ANALYST)
    assert r.status_code == 409 and "attributed" in r.json()["error"]["message"]


# ---- per-borrower document attribution -----------------------------------

def test_document_attributed_to_a_borrower_on_upload(client):
    case = _create(client, group_proposal=True, borrowers=["Acme Steel Ltd", "Acme Power Ltd"])
    target = next(b for b in case["borrowers"] if not b["is_primary"])
    doc = _upload(client, case["id"], borrower_id=target["id"]).json()
    assert doc["party_id"] == target["id"]
    # unattributed uploads belong to the transaction as a whole
    assert _upload(client, case["id"], name="other.txt").json()["party_id"] is None


def test_unknown_borrower_id_rejected(client):
    case = _create(client)
    r = _upload(client, case["id"], borrower_id="not-a-borrower")
    assert r.status_code == 422 and "not a party" in r.json()["error"]["message"]


def test_document_can_be_reattributed_and_cleared(client):
    case = _create(client, group_proposal=True, borrowers=["Acme Steel Ltd", "Acme Power Ltd"])
    target = next(b for b in case["borrowers"] if not b["is_primary"])
    doc = _upload(client, case["id"]).json()
    assert doc["party_id"] is None
    r = client.patch(f"/api/documents/{doc['id']}", json={"party_id": target["id"]},
                     headers=ANALYST)
    assert r.status_code == 200 and r.json()["party_id"] == target["id"]
    r = client.patch(f"/api/documents/{doc['id']}", json={"party_id": ""}, headers=ANALYST)
    assert r.status_code == 200 and r.json()["party_id"] is None


# ---- template coverage guarantee -----------------------------------------

def test_template_coverage_gate():
    from cam.common.errors import ApiError
    from cam.services.orchestration.main import _assert_template_covers

    corporate_tl = {"segment": "corporate", "products": ["term_loan"]}
    # serves the combination -> no error
    _assert_template_covers(corporate_tl, {"segment": "corporate", "products": ["term_loan"]})
    # a template with no products serves every product in its segment
    _assert_template_covers({"segment": "corporate", "products": []},
                            {"segment": "corporate", "products": ["anything"]})
    # wrong segment
    with pytest.raises(ApiError) as ei:
        _assert_template_covers(corporate_tl, {"segment": "sme", "products": ["term_loan"]})
    assert ei.value.status == 409 and "segment" in ei.value.message
    # product the template does not serve
    with pytest.raises(ApiError) as ei:
        _assert_template_covers(corporate_tl, {"segment": "corporate",
                                               "products": ["term_loan", "trade_finance"]})
    assert ei.value.status == 409 and "trade_finance" in ei.value.message


# ------------------------------------------------- exposure (risk) country
def test_exposure_countries_are_captured_and_capped(client):
    """Country of RISK, as opposed to booking location. Drawn from the same
    governed country list — two lists would let a country be bookable and not
    exposable — and held as a list because the risk can sit in more than one
    place."""
    case = _create(client, exposure_countries=["ae", "in"])
    assert case["exposure_countries"] == ["ae", "in"]
    # order is the analyst's, and is preserved: the first is the primary risk
    assert _create(client, exposure_countries=["in", "ae"])["exposure_countries"] == ["in", "ae"]

    # at the cap
    assert len(_create(client, exposure_countries=["ae", "in", "sg"])
               ["exposure_countries"]) == doc_main.MAX_EXPOSURE_COUNTRIES

    # past it: REFUSED, not silently truncated — dropping the fourth country
    # would lose a declared credit fact
    r = client.post("/api/cases",
                    json={**BASE, "exposure_countries": ["ae", "in", "sg", "gb"]},
                    headers=ANALYST)
    assert r.status_code == 422, r.text
    assert "at most 3 exposure countries" in r.text

def test_the_cap_survives_a_comma_inside_one_code(client):
    """The cap was defeated by one string. `["in,sg,ae,gb"]` was a single entry, so
    the length check passed — and the checklist resolver joins the list with commas
    and splits on them, so all four countries then applied while
    `{{exposure_countries}}` printed `IN,SG,AE,GB` as though it were one code."""
    r = client.post("/api/cases",
                    json={**BASE, "exposure_countries": ["in,sg,ae,gb"]},
                    headers=ANALYST)
    assert r.status_code == 422, r.text
    assert "at most 3 exposure countries" in r.text
    # ...and a comma-separated string within the cap is SPLIT, not stored whole
    assert _create(client, exposure_countries=["in,sg"])["exposure_countries"] == ["in", "sg"]
    assert _create(client, exposure_countries=["in;sg"])["exposure_countries"] == ["in", "sg"]


def test_two_spellings_of_one_country_are_one_country(client):
    """Case and invisible characters both defeated de-duplication, so a paste could
    fill the cap with a single country."""
    zero_width = "a​e"
    assert _create(client, exposure_countries=["AE", " ae ", zero_width])[
        "exposure_countries"] == ["ae"]


def test_a_repeated_exposure_country_is_a_slip_not_a_contradiction(client):
    """Picking the same country twice has one obvious correct reading, so it is
    de-duplicated rather than rejected — and de-duplication happens BEFORE the
    cap, so three distinct countries stated four times is still valid."""
    assert _create(client, exposure_countries=["ae", "AE", " ae "])["exposure_countries"] == ["ae"]
    assert _create(client, exposure_countries=["ae", "in", "sg", "ae"])[
        "exposure_countries"] == ["ae", "in", "sg"]


def test_exposure_countries_is_the_only_country_field(client):
    """There is no primary country field — not entered, not derived, not stored.

    There used to be one: `booking_country`, derived as `exposure_countries[0]`
    and carried beside the list. Derived or not, it was a second place the same
    fact lived, and it kept a word the bank had stopped using alive in the schema,
    the API, the masters workbench and the audit trail. The first entry is the
    primary because the analyst put it first.
    """
    from cam.services.document.models import Case

    case = _create(client, exposure_countries=["sg", "ae"])
    assert case["exposure_countries"] == ["sg", "ae"]
    # order is the whole of the primary: sg is primary because it is first
    assert case["exposure_countries"][0] == "sg"

    # nothing stated stays nothing stated, rather than defaulting to a country
    assert _create(client, exposure_countries=[])["exposure_countries"] == []

    # no response field, no column, and no request field to send
    for field in ("booking_country", "primary_country"):
        assert field not in case, field
        assert field not in Case.__table__.columns, field
    from cam.services.document.main import CaseCreate
    assert "booking_country" not in CaseCreate.model_fields

    # A caller that sends the retired field is TOLD, not quietly obeyed. Pydantic
    # ignores unknown keys, so the default would be a 201 with the declared
    # country discarded — indistinguishable from stating none, which is also
    # valid, so nothing would surface the loss. The transaction would then resolve
    # no country credit policy and every prompt would read "none stated".
    for extra in ({"booking_country": "in"},
                  {"exposure_countries": ["ae"], "booking_country": "in"}):
        r = client.post("/api/cases", json={**BASE, **extra}, headers=ANALYST)
        assert r.status_code == 422, (extra, r.text)
        message = r.json()["error"]["details"][0]["msg"]
        assert "no longer accepted" in message
        assert "exposure_countries" in message, "the reply must name the replacement"


def test_the_country_of_risk_reaches_the_memo_and_the_assessment():
    """An intake field the prompts cannot see is inert, and one that only reaches
    the database cannot be assessed against a country policy."""
    from cam.common.placeholders import ALLOWED_SCALARS, validate_placeholders
    from cam.services.orchestration.worker import render_country_codes

    assert "exposure_countries" in ALLOWED_SCALARS
    assert validate_placeholders("Exposure: {{exposure_countries}}.") == []

    # upper-case codes, which is the register a credit memo uses
    assert render_country_codes(["ae", "in"]) == "AE, IN"
    assert render_country_codes("ae") == "AE"          # a single code still works
    assert render_country_codes(["ae", " AE "]) == "AE"
    # ...and never a guess where the analyst declared none
    assert render_country_codes([]) == "none stated"

def test_the_agent_rule_layer_resolves_the_placeholders_it_validates(client):
    """master-config validates placeholders in EVERY prompt master, agent rules
    included — so an author writing {{exposure_countries}} in the deviation rules is
    told it is a legal token. Three call sites then passed `prompt_text` straight
    through and the agent received the literal `{{exposure_countries}}`."""
    from types import SimpleNamespace

    from cam.common.placeholders import validate_placeholders
    from cam.services.orchestration.worker import resolve_agent_rules

    rule = ("Assess {{borrower_name}} ({{case_type}}) with exposure in "
            "{{exposure_countries}}, stated in {{presentation_currency}}, as at "
            "{{today}}.")
    assert validate_placeholders(rule) == [], "the author is told this is valid"

    run = SimpleNamespace(
        borrower_name="Acme Steel Ltd",
        # `case_type` is the KIND of application — the `review_type` code list,
        # worded as the bank words it. It used to resolve from `segment`, which
        # can only be corporate/institutional/privileged, so a rule branching on
        # "annual review" could never match.
        resolution={"case": {"segment": "corporate", "exposure_countries": ["ae", "sa"],
                             "review_type": "annual_review",
                             "review_type_label": "Annual Review — unchanged basis"},
                    "presentation": {"currency": "aed"},
                    "industry_name": "Steel"})
    out = resolve_agent_rules(run, {"deviation": rule})["deviation"]
    assert "{{" not in out, out
    assert "Acme Steel Ltd" in out and "AE, SA" in out
    assert "Annual Review — unchanged basis" in out

    # a case with no country stated says so, rather than guessing one
    bare = SimpleNamespace(borrower_name="Acme", resolution={
        "case": {"exposure_countries": []}, "presentation": {}})
    assert "none stated" in resolve_agent_rules(bare, {"deviation": rule})["deviation"]

    # an empty rule set and a rule with no tokens are both untouched
    assert resolve_agent_rules(run, {}) == {}
    assert resolve_agent_rules(run, {"x": "plain text"})["x"] == "plain text"
