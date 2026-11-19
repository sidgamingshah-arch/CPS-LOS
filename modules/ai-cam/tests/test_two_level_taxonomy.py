"""The taxonomy's two levels (D-24): an Industry (the master's sector) and an
optional Sub-industry (the master's industry). A case filed with no
Sub-industry carries its Industry's code, and every reader of that code
answers it at the Industry level. Invented codes and names only (D-6)."""
from __future__ import annotations

from cam.services.retrieval import resolver

ROWS = [
    {"sector_code": "metals", "sector_name": "Metals and Mining",
     "industry_code": "steel", "industry_name": "Steel"},
    {"sector_code": "metals", "sector_name": "Metals and Mining",
     "industry_code": "aluminium", "industry_name": "Aluminium"},
]


def test_the_industry_report_lookup_reads_a_sub_industry_as_before(monkeypatch):
    monkeypatch.setattr(resolver, "_get", lambda path, what, timeout=30.0: ROWS)
    assert resolver.fetch_industry("steel") == ROWS[0]


def test_the_industry_report_lookup_reads_an_industry_level_code(monkeypatch):
    """A case with no Sub-industry asks for its Industry's reports by the
    Industry's own name, never a slug."""
    monkeypatch.setattr(resolver, "_get", lambda path, what, timeout=30.0: ROWS)
    assert resolver.fetch_industry("metals") == {
        "sector_code": "metals", "sector_name": "Metals and Mining",
        "industry_code": "metals", "industry_name": "Metals and Mining"}


def test_an_unknown_code_is_still_refused(monkeypatch):
    monkeypatch.setattr(resolver, "_get", lambda path, what, timeout=30.0: ROWS)
    assert resolver.fetch_industry("shipping") is None
    assert resolver.fetch_industry("") is None


def test_the_dashboard_names_a_case_filed_at_either_level(monkeypatch):
    from cam.services.orchestration import main as orch_main
    monkeypatch.setattr(orch_main.resolver, "_get", lambda path, what, timeout=30.0: ROWS)
    labels = orch_main._industry_labels()
    assert labels["steel"] == "Steel" and labels["metals"] == "Metals and Mining"


def _catalogue(rows):
    from datetime import datetime, timezone

    from cam.services.master_config import impact
    now = datetime(2026, 11, 16, tzinfo=timezone.utc)
    return impact.Catalogue([impact.VersionRow(m, k, 1, "published", None, p) for m, k, p in rows],
                            now=now, governs={})


def _industry(sector, code):
    return ("industry", code, {"sector_code": sector, "sector_name": sector.title(),
                               "industry_code": code, "industry_name": code.title()})


def test_retiring_the_last_sub_industry_names_what_its_industry_loses():
    """A KPI set keyed on an Industry exists while one of its sub-industries
    does; the report on retiring the last one says so, and does not block."""
    kpi = ("kpi_set", "metals", {"industry_code": "metals", "kpis": []})
    last = _catalogue([_industry("metals", "steel"), kpi]).retire_impact("industry", "steel")
    assert not last.blocking
    assert any(r.key == "metals" and "last sub-industry of industry 'metals'" in r.message
               for r in last.affected)
    # with a second sub-industry still in force, the industry stays
    two = _catalogue([_industry("metals", "steel"), _industry("metals", "aluminium"), kpi])
    assert not any(r.key == "metals" for r in two.retire_impact("industry", "steel").affected)


# ----------------------------------------------------- the masters at both levels
import types  # noqa: E402
import uuid  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import cam.services.master_config.main as mc  # noqa: E402
from cam.services.master_config.variants import candidate_keys, compose_key  # noqa: E402
from tests.test_prompt_variants import BASE, DOCTYPE, PRODUCTS, _publish, _variant  # noqa: E402

KPIS = [{"code": "util", "name": "Capacity utilisation", "definition": "Output over capacity",
         "unit": "%", "polarity": "higher_better"}]


def test_the_ladder_tries_the_sub_industry_then_its_industry():
    assert candidate_keys("s", "steel", ["term_loan"], parent_code="mfg") == [
        "s__steel__term_loan", "s__steel__any",
        "s__mfg__term_loan", "s__mfg__any",
        "s__any__term_loan", "s"]
    # a case filed at the industry level has one rung, its own
    assert candidate_keys("s", "mfg", []) == ["s__mfg__any", "s"]


@pytest.fixture()
def masters(admin_headers, admin2_headers):
    """An industry and one sub-industry of its own for each test, so nothing
    another test publishes is in the way and nothing here is in another's."""
    tag = uuid.uuid4().hex[:10]
    codes = types.SimpleNamespace(ind=f"ind{tag}", sub=f"sub{tag}", template=f"t-two-{tag}")
    sub = {"sector_code": codes.ind, "sector_name": "Example Industry",
           "industry_code": codes.sub, "industry_name": "Example Sub-industry"}
    with TestClient(mc.app) as c:
        _publish(c, "doctypes", "audited_financials", DOCTYPE, admin_headers, admin2_headers)
        _publish(c, "industries", codes.sub, sub, admin_headers, admin2_headers)
        _publish(c, "codelists", "product", PRODUCTS, admin_headers, admin2_headers)
        _publish(c, "prompts", "financial_analysis", BASE, admin_headers, admin2_headers)
        template = {"name": "Two levels", "segment": "corporate", "relationship": "etb",
                    "sections": [{"order": 1, "section_code": "financial_analysis"}],
                    "required_doc_types": []}
        _publish(c, "templates", codes.template, template, admin_headers, admin2_headers)

        def publish(mtype, key, payload):
            return _publish(c, mtype, key, payload, admin_headers, admin2_headers)

        def prompt_for(industry):
            r = c.get(f"/api/masters/resolve/template/{codes.template}?industry={industry}",
                      headers=admin_headers)
            assert r.status_code == 200, r.text
            return r.json()["sections"][0]["prompt"]["key"]

        yield c, publish, prompt_for, codes


def test_a_prompt_written_for_an_industry_serves_its_sub_industries(masters, admin_headers):
    c, publish, prompt_for, k = masters
    publish("prompts", compose_key("financial_analysis", k.ind),
            _variant("{{doc:audited_financials}} IND.", k.ind))
    # a sub-industry with no wording of its own uses its industry's
    assert prompt_for(k.sub) == f"financial_analysis__{k.ind}__any"
    # a case filed at the industry level uses it too
    assert prompt_for(k.ind) == f"financial_analysis__{k.ind}__any"
    # the sub-industry's own wording wins once it exists
    publish("prompts", compose_key("financial_analysis", k.sub),
            _variant("{{doc:audited_financials}} SUB.", k.sub))
    assert prompt_for(k.sub) == f"financial_analysis__{k.sub}__any"
    assert prompt_for(k.ind) == f"financial_analysis__{k.ind}__any"


def test_a_kpi_set_resolves_at_the_sub_industry_else_its_industry(masters, admin_headers):
    c, publish, _, k = masters
    publish("kpi-sets", k.ind, {"industry_code": k.ind, "kpis": KPIS})
    got = c.get(f"/api/masters/resolve/kpi-set/{k.sub}", headers=admin_headers).json()
    assert got["kpi_set_code"] == k.ind and got["kpis"][0]["code"] == "util"
    assert got["industry"]["industry_name"] == "Example Sub-industry"
    assert got["industry"]["level"] == "sub_industry"
    at_first = c.get(f"/api/masters/resolve/kpi-set/{k.ind}", headers=admin_headers).json()
    assert at_first["kpi_set_code"] == k.ind
    assert (at_first["industry"]["industry_code"], at_first["industry"]["industry_name"],
            at_first["industry"]["level"]) == (k.ind, "Example Industry", "industry")
    # a sub-industry's own set wins once it exists
    publish("kpi-sets", k.sub, {"industry_code": k.sub, "kpis": KPIS})
    own = c.get(f"/api/masters/resolve/kpi-set/{k.sub}", headers=admin_headers).json()
    assert own["kpi_set_code"] == k.sub
    # no set at either level, and no such code: none
    none = c.get("/api/masters/resolve/kpi-set/no_such_code_here", headers=admin_headers).json()
    assert none["kpi_set_code"] is None and none["industry"] is None


def test_the_two_levels_may_not_share_a_code(masters, admin_headers):
    c, _, _, k = masters
    # an industry named like an existing sub-industry
    clash = {"sector_code": k.sub, "sector_name": "Clash", "industry_code": f"x{k.sub}",
             "industry_name": "Clash"}
    r = c.post("/api/masters/industries", json={"key": f"x{k.sub}", "payload": clash},
               headers=admin_headers)
    assert r.status_code == 422
    assert any("already a sub-industry code" in e for e in r.json()["error"]["details"])
    # a sub-industry named like an existing industry
    clash = {"sector_code": f"y{k.ind}", "sector_name": "Clash", "industry_code": k.ind,
             "industry_name": "Clash"}
    r = c.post("/api/masters/industries", json={"key": k.ind, "payload": clash},
               headers=admin_headers)
    assert r.status_code == 422
    assert any("already an industry code" in e for e in r.json()["error"]["details"])
