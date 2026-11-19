"""Retiring a master ITEM, not just superseding its version (ADR-0010).

Publishing a new version leaves something resolvable. Retiring leaves nothing —
which is the point for a document type the bank no longer accepts or a template it
has replaced, and the reason it is a governed change rather than a delete: a
proposer, a reason, and a different approver.

There is deliberately no DELETE. The versions stay readable so a memo generated
last year can still be explained.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import cam.services.master_config.main as mc
from cam.common.db import make_engine, make_session_factory
from cam.services.master_config.models import Base
from tests.conftest import make_user_headers
from tests.test_master_config import publish

A1 = make_user_headers("admin1", ["business_admin"])
A2 = make_user_headers("admin2", ["business_admin"])
ANALYST = make_user_headers("analyst1", ["analyst"])


@pytest.fixture
def client(tmp_path, monkeypatch):
    eng = make_engine(f"sqlite:///{tmp_path}/mc.db")
    Base.metadata.create_all(eng)
    monkeypatch.setattr(mc, "engine", eng)
    monkeypatch.setattr(mc, "SessionLocal", make_session_factory(eng))
    with TestClient(mc.app) as c:
        yield c


def _publish(c, seg, key, payload):
    r = c.post(f"/api/masters/{seg}", json={"key": key, "payload": payload,
                                            "change_note": "init"}, headers=A1)
    assert r.status_code == 201, r.text
    publish(c, seg, key, A1, A2)


def _doctype(code, name="A document"):
    return {"code": code, "name": name, "description": name, "synonyms": [],
            "keywords": ["thing"], "active": True}


def _prompt(code, sources=()):
    return {"section_code": code, "section_name": code.replace("_", " ").title(),
            "scope": "section", "prompt_text": f"Draft the {code} section.",
            "source_doc_types": list(sources), "uses_industry_kpis": False}


def _template(key, sections, required=(), segment="any", relationship="any"):
    return {"name": f"Template {key}", "segment": segment, "relationship": relationship,
            "products": [], "template_instructions": "", "generated_sections_part": "",
            "sections": [{"order": i + 1, "section_code": s, "mandatory": True,
                          "include_if_doctype": None, "length_guidance": "",
                          "fixed_format": False, "depends_on": [], "depends_on_all": False}
                         for i, s in enumerate(sections)],
            "required_doc_types": list(required)}


# ---- the governance rule -------------------------------------------------

def test_retiring_needs_a_proposer_and_a_different_approver(client):
    c = client
    _publish(c, "doctypes", "old_form", _doctype("old_form"))

    r = c.post("/api/masters/doctypes/old_form/retire",
               json={"reason": "the bank stopped accepting this form"}, headers=A1)
    assert r.status_code == 200, r.text
    assert r.json()["retire_requested_by"] == "admin1"
    assert r.json()["status"] == "published"  # proposed, not yet withdrawn
    assert r.json()["retire_reason"] == "the bank stopped accepting this form"

    # the proposer cannot approve their own withdrawal — one admin must not be
    # able to remove a control on their own
    r = c.post("/api/masters/doctypes/old_form/retire/approve", headers=A1)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "maker_checker_violation"

    r = c.post("/api/masters/doctypes/old_form/retire/approve", headers=A2)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "retired"


def test_a_retired_master_stops_resolving_but_stays_readable(client):
    """The withdrawal has to be visible to runtime resolution and invisible to
    nothing else: an auditor reading last year's memo still needs the payload."""
    c = client
    _publish(c, "doctypes", "gone", _doctype("gone", "Withdrawn form"))
    assert any(d["code"] == "gone"
               for d in c.get("/api/masters/published/doctypes", headers=A1).json())

    c.post("/api/masters/doctypes/gone/retire", json={"reason": "withdrawn"}, headers=A1)
    c.post("/api/masters/doctypes/gone/retire/approve", headers=A2)

    # gone from what a transaction can use...
    assert not any(d["code"] == "gone"
                   for d in c.get("/api/masters/published/doctypes", headers=A1).json())
    # ...and still fully readable, with the reason and both admins on the record
    detail = c.get("/api/masters/doctypes/gone", headers=A1).json()
    assert [v["status"] for v in detail["versions"]] == ["retired"]
    assert detail["published_version"] is None
    assert detail["versions"][0]["retire_requested_by"] == "admin1"
    assert detail["versions"][0]["approved_by"] == "admin2"
    # the payload itself is still fetchable, which is what an auditor needs
    v1 = c.get("/api/masters/doctypes/gone/versions/1", headers=A1).json()
    assert v1["payload"]["name"] == "Withdrawn form"


def test_a_retired_master_can_be_brought_back(client):
    """Rollback already clones an old payload into a fresh draft, so reinstating
    is the normal maker-checker path rather than a special case."""
    c = client
    _publish(c, "doctypes", "seasonal", _doctype("seasonal"))
    c.post("/api/masters/doctypes/seasonal/retire", json={"reason": "off season"}, headers=A1)
    c.post("/api/masters/doctypes/seasonal/retire/approve", headers=A2)

    r = c.post("/api/masters/doctypes/seasonal/versions/1/rollback", headers=A1)
    assert r.status_code == 201, r.text
    publish(c, "doctypes", "seasonal", A1, A2, version_no=r.json()["version_no"])
    assert any(d["code"] == "seasonal"
               for d in c.get("/api/masters/published/doctypes", headers=A1).json())


def test_a_proposal_can_be_withdrawn_leaving_the_master_in_service(client):
    c = client
    _publish(c, "doctypes", "kept", _doctype("kept"))
    c.post("/api/masters/doctypes/kept/retire", json={"reason": "mistake"}, headers=A1)
    r = c.post("/api/masters/doctypes/kept/retire/cancel", headers=A2)
    assert r.status_code == 200 and r.json()["retire_requested_by"] is None
    assert r.json()["status"] == "published"
    # ...and a second proposal is then possible again
    assert c.post("/api/masters/doctypes/kept/retire", json={"reason": "really"},
                  headers=A1).status_code == 200


def test_only_a_business_admin_can_retire(client):
    c = client
    _publish(c, "doctypes", "form", _doctype("form"))
    assert c.post("/api/masters/doctypes/form/retire", json={"reason": "not needed"},
                  headers=ANALYST).status_code == 403
    c.post("/api/masters/doctypes/form/retire", json={"reason": "yes"}, headers=A1)
    assert c.post("/api/masters/doctypes/form/retire/approve",
                  headers=ANALYST).status_code == 403


def test_nothing_published_cannot_be_retired(client):
    c = client
    r = c.post("/api/masters/doctypes",
               json={"key": "draft_only", "payload": _doctype("draft_only"),
                     "change_note": "x"}, headers=A1)
    assert r.status_code == 201
    r = c.post("/api/masters/doctypes/draft_only/retire", json={"reason": "not needed"}, headers=A1)
    assert r.status_code == 409 and "no published version" in r.text


# ---- the dependency guard, which is the substance ------------------------

def test_a_doctype_a_published_prompt_grounds_on_cannot_be_retired(client):
    """Retiring it does not fail loudly — the run fails later with `not_published`
    on a section nobody touched. So the dependency is checked before the
    withdrawal rather than discovered by a failed generation."""
    c = client
    _publish(c, "doctypes", "spreads", _doctype("spreads"))
    _publish(c, "prompts", "financials", _prompt("financials", ["spreads"]))

    r = c.post("/api/masters/doctypes/spreads/retire", json={"reason": "tidy up"},
               headers=A1)
    assert r.status_code == 409, r.text
    assert "prompt 'financials' grounds a section on it" in r.json()["error"]["message"]


def test_a_doctype_only_a_retired_prompt_names_is_free_to_go(client):
    """Only PUBLISHED dependents count — otherwise an obsolete set could never be
    retired at all. Retire the prompts, then the doctypes they named."""
    c = client
    _publish(c, "doctypes", "spreads", _doctype("spreads"))
    _publish(c, "prompts", "financials", _prompt("financials", ["spreads"]))

    c.post("/api/masters/prompts/financials/retire", json={"reason": "section dropped"},
           headers=A1)
    assert c.post("/api/masters/prompts/financials/retire/approve",
                  headers=A2).status_code == 200
    r = c.post("/api/masters/doctypes/spreads/retire", json={"reason": "tidy up"},
               headers=A1)
    assert r.status_code == 200, r.text


def test_a_prompt_a_published_template_uses_cannot_be_retired(client):
    c = client
    _publish(c, "prompts", "summary", _prompt("summary"))
    _publish(c, "templates", "memo", _template("memo", ["summary"]))

    r = c.post("/api/masters/prompts/summary/retire", json={"reason": "not needed"}, headers=A1)
    assert r.status_code == 409
    assert "template 'memo' has it as a section" in r.json()["error"]["message"]


def test_a_base_prompt_a_variant_falls_back_to_cannot_be_retired(client):
    """A variant may only exist where its base does (ADR-0008). Retiring the base
    first leaves a transaction the variant does not match with no prompt at all."""
    c = client
    _publish(c, "doctypes", "accounts", _doctype("accounts"))
    _publish(c, "prompts", "analysis", _prompt("analysis"))
    variant = {**_prompt("analysis"), "industry_code": "steel"}
    _publish(c, "prompts", "analysis__steel__any", variant)

    r = c.post("/api/masters/prompts/analysis/retire", json={"reason": "not needed"}, headers=A1)
    assert r.status_code == 409
    assert "variant 'analysis__steel__any' falls back to it" in r.json()["error"]["message"]
    # the variant itself has nothing depending on it
    assert c.post("/api/masters/prompts/analysis__steel__any/retire",
                  json={"reason": "sector wording withdrawn"}, headers=A1).status_code == 200


def test_a_code_list_published_templates_are_validated_against_is_held(client):
    """Withdrawing the segment list turns every future template save into a save
    that cannot be checked."""
    c = client
    _publish(c, "codelists", "segment",
             {"name": "segment", "description": "segments",
              "entries": [{"code": "corporate", "label": "Corporate", "active": True,
                           "order": 1}]})
    _publish(c, "prompts", "summary", _prompt("summary"))
    _publish(c, "templates", "memo", _template("memo", ["summary"], segment="corporate"))

    r = c.post("/api/masters/codelists/segment/retire", json={"reason": "not needed"}, headers=A1)
    assert r.status_code == 409
    assert "validated against this list" in r.json()["error"]["message"]


def test_the_dependency_check_runs_again_at_approval(client):
    """An approval can sit for a week. A template published in the meantime would
    otherwise be broken by an approval that was safe when it was proposed."""
    c = client
    _publish(c, "prompts", "summary", _prompt("summary"))
    assert c.post("/api/masters/prompts/summary/retire", json={"reason": "unused"},
                  headers=A1).status_code == 200

    # ...and now someone publishes a template that uses it
    _publish(c, "templates", "memo", _template("memo", ["summary"]))

    r = c.post("/api/masters/prompts/summary/retire/approve", headers=A2)
    assert r.status_code == 409, r.text
    assert "now in use again" in r.json()["error"]["message"]
