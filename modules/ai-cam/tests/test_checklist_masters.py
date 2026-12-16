"""Deviation-checklist masters: hierarchical code lists (product -> segment),
template product coverage, the policy + RAC master types, and the merged
checklist resolution a transaction is assessed against.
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


@pytest.fixture
def client(tmp_path, monkeypatch):
    """master-config on an isolated database: these tests publish code lists,
    policies and RACs, which would otherwise collide with each other and leak
    into the shared masters DB other suites read."""
    eng = make_engine(f"sqlite:///{tmp_path}/mc.db")
    Base.metadata.create_all(eng)
    monkeypatch.setattr(mc, "engine", eng)
    monkeypatch.setattr(mc, "SessionLocal", make_session_factory(eng))
    with TestClient(mc.app) as c:
        yield c


def _create_and_publish(c, seg, key, payload):
    r = c.post(f"/api/masters/{seg}", json={"key": key, "payload": payload,
                                            "change_note": "init"}, headers=A1)
    assert r.status_code == 201, r.text
    publish(c, seg, key, A1, A2)


def _seed_lists(c):
    _create_and_publish(c, "codelists", "segment", {
        "name": "segment", "entries": [{"code": "corporate", "label": "Corporate"},
                                       {"code": "sme", "label": "SME"}]})
    _create_and_publish(c, "codelists", "exposure_country", {
        "name": "exposure_country", "entries": [{"code": "in", "label": "India"},
                                               {"code": "sg", "label": "Singapore"}]})
    _create_and_publish(c, "codelists", "product", {
        "name": "product", "parent_list": "segment", "entries": [
            {"code": "term_loan", "label": "Term Loan", "parent_code": "corporate"},
            {"code": "sme_od", "label": "SME Overdraft", "parent_code": "sme"}]})
    _create_and_publish(c, "industries", "steel", {
        "sector_code": "mfg", "sector_name": "Manufacturing",
        "industry_code": "steel", "industry_name": "Steel"})


# ---- hierarchical code lists ---------------------------------------------

def test_dependent_codelist_exposes_parent_code(client):
    c = client
    if True:
        _seed_lists(c)
        r = c.get("/api/masters/published/codelist/product", headers=A1).json()
        assert r["parent_list"] == "segment"
        by_code = {e["code"]: e["parent_code"] for e in r["entries"]}
        assert by_code == {"term_loan": "corporate", "sme_od": "sme"}


def test_unknown_parent_code_rejected(client):
    c = client
    if True:
        _seed_lists(c)
        r = c.post("/api/masters/codelists", json={
            "key": "bad_product", "change_note": "x",
            "payload": {"name": "bad_product", "parent_list": "segment",
                        "entries": [{"code": "x", "label": "X", "parent_code": "nope"}]}},
            headers=A1)
        assert r.status_code == 422
        assert any("parent_code 'nope'" in d for d in r.json()["error"]["details"])


def test_parent_code_without_parent_list_rejected(client):
    c = client
    if True:
        r = c.post("/api/masters/codelists", json={
            "key": "orphan_list", "change_note": "x",
            "payload": {"name": "orphan_list",
                        "entries": [{"code": "x", "label": "X", "parent_code": "corporate"}]}},
            headers=A1)
        assert r.status_code == 422


# ---- policy + RAC masters -------------------------------------------------

def test_policy_key_must_be_a_country_or_generic(client):
    c = client
    if True:
        _seed_lists(c)
        good = {"country_code": "in", "name": "India policy",
                "items": [{"code": "cap", "requirement": "Exposure must not exceed 15% of capital"}]}
        assert c.post("/api/masters/policies", json={"key": "in", "payload": good,
                                                     "change_note": "x"}, headers=A1).status_code == 201
        bad = {**good, "country_code": "zz"}
        r = c.post("/api/masters/policies", json={"key": "zz", "payload": bad,
                                                  "change_note": "x"}, headers=A1)
        assert r.status_code == 422
        assert any("exposure_country" in d for d in r.json()["error"]["details"])


def test_the_rac_master_type_is_gone(client):
    """RAC stopped being a master (ADR-0010): risk-acceptance criteria are
    negotiated per obligor, so they arrive as a party-attributed upload and the
    deviation phase reads them from that document.

    The route is asserted absent rather than the payload rejected, because the
    generic master routes are reachable purely by the MTYPES entry — leaving it in
    place would keep the whole CRUD and maker-checker surface alive for a master
    nothing resolves any more.
    """
    r = c_post = client.post("/api/masters/racs", json={
        "key": "term_loan", "change_note": "x",
        "payload": {"scope": "product", "scope_code": "term_loan", "name": "Term loan RAC",
                    "criteria": [{"code": "dscr", "metric": "DSCR"}]}}, headers=A1)
    assert r.status_code == 404, r.text
    assert client.get("/api/masters/racs", headers=A1).status_code == 404
    # ...and credit POLICY is untouched: it is bank-wide, changed rarely, and
    # binds people other than the memo's author, which is what a master is for.
    assert client.get("/api/masters/policies", headers=A1).status_code == 200


# ---- merged checklist resolution -----------------------------------------

def test_resolve_checklist_returns_the_policy_half(client):
    """Policy resolution is unchanged: the bank-wide 'generic' entry then the
    exposure country's, each item carrying the master it came from so a deviation
    can be attributed, and each contributing version captured for the run's
    lineage.

    `rac_criteria` is no longer part of this response — the criteria come from an
    uploaded sheet, and orchestration is the side that holds the case documents.
    """
    c = client
    _seed_lists(c)
    _create_and_publish(c, "policies", "generic", {
        "country_code": "generic", "name": "Group policy",
        "items": [{"code": "kyc", "requirement": "KYC must be complete", "severity": "breach"}]})
    _create_and_publish(c, "policies", "in", {
        "country_code": "in", "name": "India policy",
        "items": [{"code": "cap", "requirement": "Exposure must not exceed 15% of capital"}]})

    ck = c.get("/api/masters/resolve/checklist"
               "?country=in&products=term_loan,sme_od&industry=steel", headers=A1).json()
    assert [(i["code"], i["source"]) for i in ck["policy_items"]] == [
        ("kyc", "generic"), ("cap", "country:in")]
    assert ck["master_versions"]["policy"] == {"generic": 1, "in": 1}
    assert "rac" not in ck["master_versions"]
    assert "rac_criteria" not in ck
    assert ck["empty"] is False
    # products and industry are still accepted, so a future policy dimensioned on
    # either needs no contract change
    assert ck["resolved_for"] == {"country": "in", "countries": ["in"],
                                  "products": ["term_loan", "sme_od"],
                                  "industry": "steel"}


def test_every_country_of_exposure_contributes_its_policy(client):
    """A transaction can declare up to three countries of exposure and each one's
    country policy applies to it. Resolving only the first would report its checks
    as the whole checklist, and an absent check reads as a satisfied one."""
    c = client
    _seed_lists(c)
    _create_and_publish(c, "policies", "generic", {
        "country_code": "generic", "name": "Bank-wide",
        "items": [{"code": "kyc", "requirement": "KYC must be complete"}]})
    for code in ("in", "sg"):
        _create_and_publish(c, "policies", code, {
            "country_code": code, "name": f"{code} policy",
            "items": [{"code": f"{code}_cap", "requirement": f"{code} exposure cap"}]})

    ck = c.get("/api/masters/resolve/checklist?country=in,sg", headers=A1).json()
    assert [(i["code"], i["source"]) for i in ck["policy_items"]] == [
        ("kyc", "generic"), ("in_cap", "country:in"), ("sg_cap", "country:sg")]
    assert ck["master_versions"]["policy"] == {"generic": 1, "in": 1, "sg": 1}
    # declared order is preserved, and a repeat contributes once
    assert c.get("/api/masters/resolve/checklist?country=sg,in,sg",
                 headers=A1).json()["resolved_for"]["countries"] == ["sg", "in"]
    # a country with no published policy simply contributes nothing
    ck = c.get("/api/masters/resolve/checklist?country=in,zz", headers=A1).json()
    assert [i["code"] for i in ck["policy_items"]] == ["kyc", "in_cap"]

def test_the_bank_wide_policy_is_not_applied_twice(client):
    """`generic` is prepended, so passing it as a country assessed and counted the
    bank-wide policy twice — one breach reported as two deviations."""
    c = client
    _seed_lists(c)
    _create_and_publish(c, "policies", "generic", {
        "country_code": "generic", "name": "Bank-wide",
        "items": [{"code": "kyc", "requirement": "KYC must be complete"}]})
    _create_and_publish(c, "policies", "in", {
        "country_code": "in", "name": "India",
        "items": [{"code": "cap", "requirement": "Exposure cap"}]})

    ck = c.get("/api/masters/resolve/checklist?country=generic,in", headers=A1).json()
    assert [(i["code"], i["source"]) for i in ck["policy_items"]] == [
        ("kyc", "generic"), ("cap", "country:in")]
    assert ck["resolved_for"]["countries"] == ["in"]


def test_the_country_lookup_is_not_case_sensitive(client):
    """Policy keys are lower-case code-list codes, so `country=IN` resolved the
    bank-wide policy ONLY and India's was silently absent — and an absent check
    reads as a satisfied one."""
    c = client
    _seed_lists(c)
    _create_and_publish(c, "policies", "generic", {
        "country_code": "generic", "name": "Bank-wide",
        "items": [{"code": "kyc", "requirement": "KYC must be complete"}]})
    _create_and_publish(c, "policies", "in", {
        "country_code": "in", "name": "India",
        "items": [{"code": "cap", "requirement": "Exposure cap"}]})

    for spelling in ("IN", " in ", "In"):
        ck = c.get(f"/api/masters/resolve/checklist?country={spelling.strip()}",
                   headers=A1).json()
        assert [i["code"] for i in ck["policy_items"]] == ["kyc", "cap"], spelling


def test_resolve_checklist_degrades_when_nothing_published(client):
    """`empty` now describes the MASTER half only. A transaction with no policy
    published can still be assessed against an uploaded RAC sheet, so a caller
    must not read this as 'nothing to assess'."""
    ck = client.get("/api/masters/resolve/checklist?country=zz&products=nope",
                    headers=A1).json()
    assert ck["policy_items"] == [] and ck["empty"] is True


# ---- template product coverage -------------------------------------------

def test_published_templates_filtered_by_segment_and_product(client):
    c = client
    if True:
        _seed_lists(c)
        _create_and_publish(c, "prompts", "exec_summary", {
            "section_code": "exec_summary", "section_name": "Executive Summary",
            "prompt_text": "Summarise the credit ask for the borrower in context."})
        tmpl = {"name": "Corporate TL", "segment": "corporate", "relationship": "etb",
                "products": ["term_loan"], "sections": [
                    {"order": 1, "section_code": "exec_summary"}], "required_doc_types": []}
        _create_and_publish(c, "templates", "corp-tl", tmpl)
        _create_and_publish(c, "templates", "corp-any", {**tmpl, "name": "Corporate any",
                                                         "products": []})

        served = c.get("/api/masters/published/templates?segment=corporate&product=term_loan",
                       headers=A1).json()
        assert {t["key"] for t in served} == {"corp-tl", "corp-any"}
        # a product no template names is served only by the serves-all template
        other = c.get("/api/masters/published/templates?segment=corporate&product=trade_finance",
                      headers=A1).json()
        assert {t["key"] for t in other} == {"corp-any"}
        assert next(t for t in other if t["key"] == "corp-any")["serves_all_products"] is True
        # a different segment is not offered at all
        assert c.get("/api/masters/published/templates?segment=sme", headers=A1).json() == []


def test_template_products_validated_against_the_product_list(client):
    c = client
    if True:
        _seed_lists(c)
        _create_and_publish(c, "prompts", "exec_summary", {
            "section_code": "exec_summary", "section_name": "Executive Summary",
            "prompt_text": "Summarise the credit ask for the borrower in context."})
        r = c.post("/api/masters/templates", json={
            "key": "bad-tmpl", "change_note": "x",
            "payload": {"name": "Bad", "segment": "corporate", "relationship": "etb",
                        "products": ["not_a_product"],
                        "sections": [{"order": 1, "section_code": "exec_summary"}],
                        "required_doc_types": []}}, headers=A1)
        assert r.status_code == 422
        assert any("not_a_product" in d for d in r.json()["error"]["details"])
