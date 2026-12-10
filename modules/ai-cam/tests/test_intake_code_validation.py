"""Every code a transaction states must be one the bank has published.

The API accepted any string for segment, relationship, industry, product and
exposure country. Only the front end constrained them — so the UI was the control,
and the UI is not the boundary: a script, an integration or a stale client could
open a transaction on a segment that does not exist.

Nothing downstream FAILS on an unknown code, which is why this went unnoticed. It
resolves to nothing instead: an unpublished segment matches no CAM template, an
unknown exposure country applies no country credit policy, and the memo is drafted
as though the bank had no rule. A silent wrong answer on a credit file is worse
than a 422 at intake.

The other half of the design is the fail-open rule, tested here too: a masters
outage, or a taxonomy published in stages, must degrade to the old behaviour
rather than close intake.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import cam.services.document.main as doc_main

SEGMENTS = {"corporate": "", "institutional": "", "privileged": ""}
RELATIONSHIPS = {"etb": "", "ntb": ""}
COUNTRIES = {"ae": "", "in": "", "gb": ""}
# `product` is a CHILD of `segment`: each entry names the segment it belongs to,
# and an entry with no parent is offerable under every segment. Shaped like the
# seeded list, where the sets are disjoint — a product code belongs to exactly one
# segment, because codes are unique within a list.
PRODUCTS = {"term_loan": "corporate", "working_capital": "corporate",
            "fi_line": "institutional", "fx_line": ""}
INDUSTRIES = {"civil_contracting", "asset_management"}

LISTS = {"segment": SEGMENTS, "relationship": RELATIONSHIPS,
         "exposure_country": COUNTRIES, "product": PRODUCTS}


def payload(**over) -> dict:
    body = {"borrower_name": "Al Barari Contracting LLC", "segment": "corporate",
            "relationship": "etb", "industry_code": "civil_contracting",
            "exposure_countries": ["ae"], "products": ["term_loan"]}
    body.update(over)
    return body


@pytest.fixture
def published(monkeypatch):
    """The masters as the bank has published them."""
    monkeypatch.setattr(doc_main, "fetch_codelist", lambda key: LISTS.get(key, {}))
    monkeypatch.setattr(doc_main, "fetch_industry_codes", lambda: INDUSTRIES)


@pytest.fixture
def client():
    with TestClient(doc_main.app) as c:
        yield c


def post(client, headers, **over):
    return client.post("/api/cases", json=payload(**over), headers=headers)


# ------------------------------------------------------------- what is refused
def test_a_transaction_on_a_published_segment_is_accepted(client, analyst_headers,
                                                          published):
    assert post(client, analyst_headers).status_code == 201


@pytest.mark.parametrize("field,value,expect", [
    ("segment", "wholesale_banking", "'segment' code list"),
    ("relationship", "prospect", "'relationship' code list"),
    ("industry_code", "widget_making", "not a published industry"),
])
def test_an_unpublished_code_is_refused_at_intake(client, analyst_headers, published,
                                                 field, value, expect):
    r = post(client, analyst_headers, **{field: value})
    assert r.status_code == 422, r.text
    assert value in r.text and expect in r.text, r.text


def test_an_unpublished_exposure_country_is_refused(client, analyst_headers, published):
    """A country the bank has no policy for applies no country policy at all, so
    the memo reads as though none were required — the quietest of these failures."""
    r = post(client, analyst_headers, exposure_countries=["ae", "zz"])
    assert r.status_code == 422, r.text
    assert "zz" in r.text and "exposure_country" in r.text, r.text


def test_an_unpublished_product_is_refused(client, analyst_headers, published):
    r = post(client, analyst_headers, products=["term_loan", "crypto_line"])
    assert r.status_code == 422, r.text
    assert "crypto_line" in r.text


# --------------------------------------------- the hierarchy, not just the list
def test_a_product_the_segment_does_not_offer_is_refused(client, analyst_headers,
                                                         published):
    """Membership is not enough. `fi_line` is a real product, published under
    Institutional — offering it on a Corporate transaction is a facility the bank
    does not have, and the dependent dropdown already refuses it."""
    r = post(client, analyst_headers, products=["term_loan", "fi_line"])
    assert r.status_code == 422, r.text
    assert "fi_line" in r.text and "corporate" in r.text, r.text


def test_a_product_with_no_parent_is_offerable_under_every_segment(client,
                                                                   analyst_headers,
                                                                   published):
    """A blank parent_code means "valid under every parent", so it must not be
    read as "valid under none"."""
    assert post(client, analyst_headers,
                products=["term_loan", "fx_line"]).status_code == 201


def test_the_hierarchy_check_names_every_offending_product_at_once(client,
                                                                  analyst_headers,
                                                                  published):
    r = post(client, analyst_headers, segment="institutional",
             products=["term_loan", "working_capital", "fi_line"])
    assert r.status_code == 422, r.text
    assert "term_loan" in r.text and "working_capital" in r.text
    assert "'fi_line'" not in r.text, "fi_line IS offered under institutional"


# ------------------------------------------------------------------- fail open
def test_a_masters_outage_does_not_close_intake(client, analyst_headers, monkeypatch):
    """The check degrades to the behaviour it replaced. Refusing a transaction
    because a configuration service is unreachable would make intake depend on
    masters being up, which it never did."""
    monkeypatch.setattr(doc_main, "fetch_codelist", lambda key: {})
    monkeypatch.setattr(doc_main, "fetch_industry_codes", lambda: set())
    assert post(client, analyst_headers, segment="anything_at_all",
                products=["not_a_product"]).status_code == 201


def test_a_list_published_later_than_the_others_is_not_enforced_early(client,
                                                                      analyst_headers,
                                                                      monkeypatch):
    """Each list is checked independently, so a bank that publishes segments before
    products is not blocked from opening a transaction meanwhile."""
    monkeypatch.setattr(doc_main, "fetch_codelist",
                        lambda key: SEGMENTS if key == "segment" else {})
    monkeypatch.setattr(doc_main, "fetch_industry_codes", lambda: set())
    assert post(client, analyst_headers, products=["nothing_published_yet"]).status_code == 201
    r = post(client, analyst_headers, segment="not_a_segment")
    assert r.status_code == 422, "the list that IS published must still be enforced"


def test_a_field_left_empty_is_not_treated_as_an_unknown_code(client, analyst_headers,
                                                              published):
    """`industry_code` and the lists are optional on the model, and an empty value
    is 'not stated' rather than 'stated wrongly'."""
    assert post(client, analyst_headers, industry_code="", products=[],
                exposure_countries=[]).status_code == 201
