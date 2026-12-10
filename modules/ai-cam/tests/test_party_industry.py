"""A party is assessed under ITS OWN industry, not the transaction's.

A steel obligor may be guaranteed by a bank and insured by an ECA. Resolving one
industry per RUN measured all three on metal spread — capacity utilisation and
EBITDA per tonne against a bank's accounts. Each party now carries its own
industry, and a per-entity block is drafted under that party's prompt, industry
name and framework, falling back to the transaction's where a party states none.
"""
from __future__ import annotations

from fastapi.testclient import TestClient

import cam.services.document.main as doc_main
from cam.services.orchestration import worker
from cam.services.orchestration.main import _party_industries
from cam.services.orchestration.models import Run, SectionJob

INDUSTRIES = {"steel", "banks", "shipping"}

CASE_PAYLOAD = {
    "borrower_name": "Emirates Steel Industries PJSC",
    "segment": "wb", "relationship": "etb", "industry_code": "steel",
    "structured_transaction": True,
    "has_guarantor": True, "guarantor_count": 1, "guarantors": ["Emirates NBD PJSC"],
    "has_insurance": True, "insurer_count": 1, "insurers": ["Etihad Credit Insurance"],
    "repayment_support_dependent": True,
    "party_industries": {"Emirates NBD PJSC": "banks"},
}


# ------------------------------------------------------------------- at intake

def test_a_party_can_state_its_own_industry(analyst_headers, monkeypatch):
    monkeypatch.setattr(doc_main, "fetch_industry_codes", lambda: INDUSTRIES)
    with TestClient(doc_main.app) as c:
        r = c.post("/api/cases", json=CASE_PAYLOAD, headers=analyst_headers)
        assert r.status_code == 201, r.text
        by_name = {p["name"]: p for p in r.json()["parties"]}
        # the guarantor is a bank and says so
        assert by_name["Emirates NBD PJSC"]["industry_code"] == "banks"
        # the others said nothing, so they carry nothing — the transaction's
        # industry stands in at the point of use rather than being copied here,
        # which keeps "stated" and "inherited" distinguishable in the record
        assert by_name["Emirates Steel Industries PJSC"]["industry_code"] == ""
        assert by_name["Etihad Credit Insurance"]["industry_code"] == ""


def test_a_transaction_that_states_no_party_industries_is_unchanged(analyst_headers,
                                                                   monkeypatch):
    monkeypatch.setattr(doc_main, "fetch_industry_codes", lambda: INDUSTRIES)
    with TestClient(doc_main.app) as c:
        payload = {k: v for k, v in CASE_PAYLOAD.items() if k != "party_industries"}
        r = c.post("/api/cases", json=payload, headers=analyst_headers)
        assert r.status_code == 201, r.text
        assert {p["industry_code"] for p in r.json()["parties"]} == {""}


def test_naming_a_party_that_is_not_on_the_transaction_is_refused(analyst_headers,
                                                                 monkeypatch):
    """A typo would silently leave the real party on the transaction's industry —
    the wrong answer, arrived at without a signal."""
    monkeypatch.setattr(doc_main, "fetch_industry_codes", lambda: INDUSTRIES)
    with TestClient(doc_main.app) as c:
        r = c.post("/api/cases",
                   json={**CASE_PAYLOAD, "party_industries": {"Emirates NDB PJSC": "banks"}},
                   headers=analyst_headers)
        assert r.status_code == 422
        assert "not on this transaction" in r.text


def test_an_industry_outside_the_taxonomy_is_refused(analyst_headers, monkeypatch):
    monkeypatch.setattr(doc_main, "fetch_industry_codes", lambda: INDUSTRIES)
    with TestClient(doc_main.app) as c:
        r = c.post("/api/cases",
                   json={**CASE_PAYLOAD, "party_industries": {"Emirates NBD PJSC": "bnaks"}},
                   headers=analyst_headers)
        assert r.status_code == 422
        assert "unknown industry code" in r.text


def test_validation_is_skipped_while_the_bank_has_no_industry_taxonomy(analyst_headers,
                                                                      monkeypatch):
    """Same warm-up rule as the segment/product checks: an unpublished taxonomy
    must not block intake."""
    monkeypatch.setattr(doc_main, "fetch_industry_codes", lambda: set())
    with TestClient(doc_main.app) as c:
        r = c.post("/api/cases",
                   json={**CASE_PAYLOAD, "party_industries": {"Emirates NBD PJSC": "anything"}},
                   headers=analyst_headers)
        assert r.status_code == 201, r.text
        by_name = {p["name"]: p for p in r.json()["parties"]}
        assert by_name["Emirates NBD PJSC"]["industry_code"] == "anything"


# --------------------------------------------------------------- at generation

def test_only_parties_that_stated_an_industry_are_mapped():
    case = {"parties": [{"id": "p1", "name": "Obligor", "kind": "borrower",
                         "industry_code": ""},
                        {"id": "p2", "name": "Bank", "kind": "guarantor",
                         "industry_code": "banks"}]}
    assert _party_industries(case, "steel") == {"p2": "banks"}


def _run(**resolution) -> Run:
    base = {
        "template": {"template_instructions": ""},
        "settings": {},
        "kpis": [], "industry_name": "Steel and Metals",
        "sections": [{"section_code": "p2_financial_analysis", "order": 1,
                      "prompt": {"key": "p2_financial_analysis__steel__any", "version": 2,
                                 "payload": {"section_code": "p2_financial_analysis",
                                             "section_name": "Financial Analysis",
                                             "prompt_text": "Assess {{subject_name}} in "
                                                            "{{industry_name}}. STEEL WORDING.",
                                             "source_doc_types": []}},
                      "prompt_by_industry": {
                          "banks": {"key": "p2_financial_analysis__banks__any", "version": 1,
                                    "payload": {"section_code": "p2_financial_analysis",
                                                "section_name": "Financial Analysis",
                                                "prompt_text": "Assess {{subject_name}} in "
                                                               "{{industry_name}}. BANK WORDING.",
                                                "source_doc_types": []}}}}],
    }
    base.update(resolution)
    return Run(id="r1", case_id="c1", borrower_name="Emirates Steel Industries PJSC",
               template_key="t", status="running", created_by="analyst1", resolution=base)


def _job(**kw) -> SectionJob:
    return SectionJob(run_id="r1", section_code="p2_financial_analysis",
                      name="Financial Analysis", order_no=1, input_docs=[], depends_on=[], **kw)


def test_a_party_s_block_is_drafted_from_its_own_industry_s_prompt():
    run = _run(industry_names={"steel": "Steel and Metals", "banks": "Banks"})
    payload = worker._section_payload(
        run, _job(subject_name="Emirates NBD PJSC", subject_kind="guarantor",
                  subject_industry="banks"))
    assert "BANK WORDING" in payload["layers"]["section_prompt"]
    # and the industry it names is the party's, not the transaction's — this is
    # the bug in plain sight: a bank assessed as "Steel and Metals"
    assert payload["placeholders"]["industry_name"] == "Banks"
    assert "Steel and Metals" not in payload["layers"]["section_prompt"]


def test_a_party_with_no_stated_industry_falls_back_to_the_transaction_s():
    run = _run(industry_names={"steel": "Steel and Metals"})
    payload = worker._section_payload(
        run, _job(subject_name="Emirates Steel Industries PJSC", subject_kind="borrower"))
    assert "STEEL WORDING" in payload["layers"]["section_prompt"]
    assert payload["placeholders"]["industry_name"] == "Steel and Metals"


def test_an_industry_with_no_variant_still_gets_the_section_s_prompt():
    """A party in a sector the bank has not written wording for is assessed with
    the section's prompt — but under its OWN industry's name, which is the part
    that must not silently become the transaction's."""
    run = _run(industry_names={"steel": "Steel and Metals", "shipping": "Shipping and Ports"})
    payload = worker._section_payload(
        run, _job(subject_name="Gulf Marine Ltd", subject_kind="guarantor",
                  subject_industry="shipping"))
    assert "STEEL WORDING" in payload["layers"]["section_prompt"]   # no shipping variant
    assert payload["placeholders"]["industry_name"] == "Shipping and Ports"


def test_the_kpi_framework_follows_the_party_when_injection_is_on():
    """The retained injection path is per-party too — otherwise switching it back
    on would reintroduce exactly the defect this change fixes."""
    steel = [{"code": "spread", "name": "Metal Spread per Tonne", "unit": "USD/t",
              "definition": "", "polarity": "higher_better", "benchmark": None,
              "sections": ["p2_financial_analysis"]}]
    banks = [{"code": "car", "name": "Capital Adequacy Ratio", "unit": "%",
              "definition": "", "polarity": "higher_better", "benchmark": ">= 13%",
              "sections": ["p2_financial_analysis"]}]
    run = _run(settings={"kpi_injection_enabled": True},
               kpis=steel,
               industry_names={"steel": "Steel and Metals", "banks": "Banks"},
               kpis_by_industry={"steel": steel, "banks": banks})
    run.resolution["sections"][0]["prompt"]["payload"]["uses_industry_kpis"] = True
    run.resolution["sections"][0]["prompt_by_industry"]["banks"]["payload"][
        "uses_industry_kpis"] = True

    bank_block = worker._section_payload(
        run, _job(subject_name="Emirates NBD PJSC", subject_kind="guarantor",
                  subject_industry="banks"))["placeholders"]["industry_kpis"]
    assert "Capital Adequacy Ratio" in bank_block
    assert "Metal Spread" not in bank_block

    obligor_block = worker._section_payload(
        run, _job(subject_name="Emirates Steel Industries PJSC",
                  subject_kind="borrower"))["placeholders"]["industry_kpis"]
    assert "Metal Spread" in obligor_block
