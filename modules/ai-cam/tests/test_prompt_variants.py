"""Industry / product specific section prompts.

A section is served by its base prompt, or — where the bank has authored one — by
the most specific variant the transaction matches. The tests here fix three
things: the key is derived from the payload and cannot disagree with it, the
specificity ladder is walked in the stated order, and the run records WHICH
prompt wrote each section.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import cam.services.master_config.main as mc
from cam.services.master_config.variants import (candidate_keys, compose_key, is_variant,
                                                 parse_key)

DOCTYPE = {"code": "audited_financials", "name": "Audited financials",
           "description": "Audited annual accounts", "synonyms": [],
           "keywords": ["balance sheet"], "active": True}
INDUSTRY = {"sector_code": "mfg", "sector_name": "Manufacturing",
            "industry_code": "steel", "industry_name": "Steel and Metals"}
PRODUCTS = {"name": "product", "description": "Credit product",
            "entries": [{"code": "term_loan", "label": "Term Loan", "active": True, "order": 1},
                        {"code": "rcf", "label": "Revolving Credit", "active": True, "order": 2}]}
BASE = {"section_code": "financial_analysis", "section_name": "Financial Analysis",
        "scope": "section",
        "prompt_text": "Analyse {{borrower_name}} from {{doc:audited_financials}}. BASE.",
        "source_doc_types": ["audited_financials"]}


def _publish(c, mtype, key, payload, maker, checker):
    r = c.post(f"/api/masters/{mtype}", json={"key": key, "payload": payload}, headers=maker)
    if r.status_code == 409:
        r = c.post(f"/api/masters/{mtype}/{key}/versions", json={"payload": payload},
                   headers=maker)
    assert r.status_code == 201, r.text
    version = (r.json().get("version_no")
               or r.json()["versions"][-1]["version_no"])
    c.post(f"/api/masters/{mtype}/{key}/versions/{version}/submit", headers=maker)
    r = c.post(f"/api/masters/{mtype}/{key}/versions/{version}/approve", headers=checker)
    assert r.status_code == 200, r.text
    return version


def _variant(text: str, industry: str = "", product: str = "") -> dict:
    return {**BASE, "prompt_text": text, "industry_code": industry, "product_code": product}


# --------------------------------------------------------------- key vocabulary

def test_a_key_is_composed_from_the_axes_and_parses_back():
    assert compose_key("p2_financial_analysis") == "p2_financial_analysis"
    assert compose_key("p2_financial_analysis", "steel") == "p2_financial_analysis__steel__any"
    assert compose_key("p2_financial_analysis", "", "term_loan") == \
        "p2_financial_analysis__any__term_loan"
    assert compose_key("p2_financial_analysis", "steel", "term_loan") == \
        "p2_financial_analysis__steel__term_loan"

    for section, industry, product in [("p2_x", "", ""), ("p2_x", "steel", ""),
                                       ("p2_x", "", "term_loan"),
                                       ("p2_oilfield_x", "oilfield_services", "loan_syndication")]:
        key = compose_key(section, industry, product)
        assert parse_key(key) == (section, industry, product), key

    # a base prompt is not a variant, whatever underscores its section code holds
    assert not is_variant("p2_security_collateral_summary")
    assert is_variant("p2_security_collateral_summary__steel__any")


def test_the_ladder_runs_most_specific_first_and_ends_at_the_base():
    assert candidate_keys("s", "steel", ["term_loan", "rcf"]) == [
        "s__steel__term_loan",   # both axes
        "s__steel__rcf",         # both axes, second product in the order given
        "s__steel__any",         # industry
        "s__any__term_loan",     # product
        "s__any__rcf",
        "s",                     # base
    ]
    # no industry on the transaction: the industry rungs are absent, not guessed
    assert candidate_keys("s", "", ["rcf"]) == ["s__any__rcf", "s"]
    assert candidate_keys("s") == ["s"]


# ------------------------------------------------------------------- validation

def test_a_variant_key_must_follow_from_the_payload(admin_headers, admin2_headers):
    with TestClient(mc.app) as c:
        _publish(c, "doctypes", "audited_financials", DOCTYPE, admin_headers, admin2_headers)
        _publish(c, "industries", "steel", INDUSTRY, admin_headers, admin2_headers)
        _publish(c, "codelists", "product", PRODUCTS, admin_headers, admin2_headers)
        _publish(c, "prompts", "financial_analysis", BASE, admin_headers, admin2_headers)

        # the axes say steel; the key does not
        r = c.post("/api/masters/prompts",
                   json={"key": "financial_analysis__any__any",
                         "payload": _variant("Steel wording. {{doc:audited_financials}}", "steel")},
                   headers=admin_headers)
        assert r.status_code == 422
        assert any("financial_analysis__steel__any" in e for e in r.json()["error"]["details"])

        # an industry the bank has not defined
        r = c.post("/api/masters/prompts",
                   json={"key": "financial_analysis__tulips__any",
                         "payload": _variant("x {{doc:audited_financials}}", "tulips")},
                   headers=admin_headers)
        assert r.status_code == 422
        assert any("unknown code 'tulips'" in e for e in r.json()["error"]["details"])

        # a product outside the published code list
        r = c.post("/api/masters/prompts",
                   json={"key": "financial_analysis__any__barter",
                         "payload": _variant("x {{doc:audited_financials}}", "", "barter")},
                   headers=admin_headers)
        assert r.status_code == 422

        # 'any' means "not dimensioned"; it cannot also be a code
        r = c.post("/api/masters/prompts",
                   json={"key": "financial_analysis__any__any",
                         "payload": _variant("x {{doc:audited_financials}}", "any", "any")},
                   headers=admin_headers)
        assert r.status_code == 422
        assert any("reserved" in e for e in r.json()["error"]["details"])


def test_a_variant_needs_a_base_to_fall_back_to(admin_headers, admin2_headers):
    """Without the base, a transaction the variant does not match has no prompt at
    all — and that surfaces as a failed RUN unless it is caught at save time."""
    with TestClient(mc.app) as c:
        _publish(c, "doctypes", "audited_financials", DOCTYPE, admin_headers, admin2_headers)
        _publish(c, "industries", "steel", INDUSTRY, admin_headers, admin2_headers)

        r = c.post("/api/masters/prompts",
                   json={"key": "orphan_section__steel__any",
                         "payload": {**_variant("x {{doc:audited_financials}}", "steel"),
                                     "section_code": "orphan_section"}},
                   headers=admin_headers)
        assert r.status_code == 422
        assert any("no base prompt" in e for e in r.json()["error"]["details"])


def test_a_template_names_the_section_not_a_variant(admin_headers, admin2_headers):
    with TestClient(mc.app) as c:
        _publish(c, "doctypes", "audited_financials", DOCTYPE, admin_headers, admin2_headers)
        _publish(c, "industries", "steel", INDUSTRY, admin_headers, admin2_headers)
        _publish(c, "prompts", "financial_analysis", BASE, admin_headers, admin2_headers)
        _publish(c, "prompts", "financial_analysis__steel__any",
                 _variant("Steel. {{doc:audited_financials}}", "steel"),
                 admin_headers, admin2_headers)

        template = {"name": "Variant test template", "segment": "corporate", "relationship": "etb",
                    "sections": [{"order": 1, "section_code": "financial_analysis__steel__any"}],
                    "required_doc_types": []}
        r = c.post("/api/masters/templates", json={"key": "t-variant", "payload": template},
                   headers=admin_headers)
        assert r.status_code == 422
        assert any("variant" in e for e in r.json()["error"]["details"])

        # the section dropdown offers sections, not variants
        sections = c.get("/api/masters/published/sections", headers=admin_headers).json()
        codes = [s["code"] for s in sections]
        assert "financial_analysis" in codes
        assert not any(is_variant(code) for code in codes)


# ------------------------------------------------------------------- resolution

@pytest.fixture()
def resolved(admin_headers, admin2_headers):
    """A template whose one section has a base prompt, an industry variant, a
    product variant and a both-axes variant published."""
    with TestClient(mc.app) as c:
        _publish(c, "doctypes", "audited_financials", DOCTYPE, admin_headers, admin2_headers)
        _publish(c, "industries", "steel", INDUSTRY, admin_headers, admin2_headers)
        _publish(c, "codelists", "product", PRODUCTS, admin_headers, admin2_headers)
        _publish(c, "prompts", "financial_analysis", BASE, admin_headers, admin2_headers)
        for industry, product, marker in [("steel", "", "STEEL"),
                                          ("", "term_loan", "TERM LOAN"),
                                          ("steel", "term_loan", "STEEL TERM LOAN")]:
            _publish(c, "prompts", compose_key("financial_analysis", industry, product),
                     _variant(f"{{{{doc:audited_financials}}}} {marker}.", industry, product),
                     admin_headers, admin2_headers)
        template = {"name": "Variant test template", "segment": "corporate", "relationship": "etb",
                    "sections": [{"order": 1, "section_code": "financial_analysis"}],
                    "required_doc_types": []}
        _publish(c, "templates", "t-var", template, admin_headers, admin2_headers)

        def resolve(industry="", products=""):
            r = c.get(f"/api/masters/resolve/template/t-var?industry={industry}"
                      f"&products={products}", headers=admin_headers)
            assert r.status_code == 200, r.text
            return r.json()["sections"][0]["prompt"]

        yield resolve


@pytest.mark.parametrize("industry,products,expected_marker,expected_key", [
    ("", "", "BASE.", "financial_analysis"),
    ("steel", "", "STEEL.", "financial_analysis__steel__any"),
    ("", "term_loan", "TERM LOAN.", "financial_analysis__any__term_loan"),
    ("steel", "term_loan", "STEEL TERM LOAN.", "financial_analysis__steel__term_loan"),
    # no variant for this industry, so the product variant is the next rung down
    ("tulips", "term_loan", "TERM LOAN.", "financial_analysis__any__term_loan"),
    # neither axis has a variant: the base serves it
    ("tulips", "rcf", "BASE.", "financial_analysis"),
])
def test_the_most_specific_published_variant_serves_the_transaction(
        resolved, industry, products, expected_marker, expected_key):
    prompt = resolved(industry, products)
    assert prompt["key"] == expected_key
    assert prompt["payload"]["prompt_text"].endswith(expected_marker)
    # the section code is unchanged: the memo's section is the same section
    assert prompt["section_code"] == "financial_analysis"


def test_the_resolution_says_why_that_prompt_won(resolved):
    """The run records not just which prompt served a section but which more
    specific ones were looked for and did not exist — the difference between
    "the bank chose this wording" and "the bank has not written that wording
    yet"."""
    prompt = resolved("steel", "rcf,term_loan")
    # rcf is listed first so it is asked for first; steel+term_loan wins only
    # because no steel+rcf variant exists. The walk stops at the first hit, so
    # the lower rungs (industry, product, base) never appear.
    assert prompt["selected"] == {
        "industry": "steel", "product": "term_loan", "variant": True,
        "considered": ["financial_analysis__steel__rcf",
                       "financial_analysis__steel__term_loan"]}
    assert prompt["key"] == "financial_analysis__steel__term_loan"


def test_the_base_prompt_reports_itself_as_undimensioned(resolved):
    prompt = resolved()
    assert prompt["selected"]["variant"] is False
    assert prompt["selected"]["industry"] == "" and prompt["selected"]["product"] == ""


def test_a_bundle_imports_the_base_before_its_variants(admin_headers, admin2_headers):
    """The base must land first — a variant is rejected without it. Ordering is
    explicit rather than left to whatever order the bundle happens to serialise in:
    the entries below are deliberately variant-first."""
    with TestClient(mc.app) as c:
        _publish(c, "doctypes", "audited_financials", DOCTYPE, admin_headers, admin2_headers)
        _publish(c, "industries", "steel", INDUSTRY, admin_headers, admin2_headers)
        bundle = {"masters": [
            {"mtype": "prompt", "key": "imported_section__steel__any",
             "payload": {**_variant("Steel. {{doc:audited_financials}}", "steel"),
                         "section_code": "imported_section"}},
            {"mtype": "prompt", "key": "imported_section",
             "payload": {**BASE, "section_code": "imported_section"}},
        ]}
        r = c.post("/api/masters/import-bundle", json=bundle, headers=admin_headers)
        assert r.status_code == 200, r.text
        report = r.json()
        assert report["errors"] == [], report["errors"]
        assert {e["entry"] for e in report["created"]} == {
            "prompt:imported_section", "prompt:imported_section__steel__any"}
