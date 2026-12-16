"""The portfolio peer comparison's open items, closed (ADR-0050), through the
services: the customer identifier a party carries from intake to its peer row,
the year-end and currency a signed memo's row records, rows found by the
industries a sector holds now, a hand edit inside a comparison named at sign-off,
and a model's comparison the table does not bear out refused with its reason.

The other services are doubles (D-6). Every name is invented.
"""
from __future__ import annotations

import copy
import uuid

from fastapi.testclient import TestClient

import cam.services.document.main as doc_main
from cam.common import peers as P
from cam.services.orchestration import main as orch
from cam.services.orchestration import resolver, worker
from cam.services.output import main as output_main
from cam.services.output import peers as peer_store
from cam.services.output import resolver as output_resolver
from tests.test_orchestration import CASE
from tests.test_peers_orchestration import (FA, PEERS as ORCH_PEERS, _jobs, _resolution,
                                            _row, _run, _template, _use, peers, wired)  # noqa: F401
from tests.test_peers_output import (ANALYST, CASES, INDUSTRIES, _FROZEN, ask, c, capture_of,  # noqa: F401
                                     case, codes, fa, memo, rows_of)

INDUSTRY_CODES = {"steel", "banks"}
BORROWER = "Omega Test Rolling Mills LLC"
GUARANTOR = "Sigma Test Bank PJSC"
INTAKE = {"borrower_name": BORROWER, "segment": "wb", "relationship": "etb",
          "industry_code": "steel", "has_guarantor": True, "guarantor_count": 1,
          "guarantors": [GUARANTOR]}


# ================================================ the customer identifier, intake
def _doc(monkeypatch):
    monkeypatch.setattr(doc_main, "fetch_industry_codes", lambda: INDUSTRY_CODES)
    return TestClient(doc_main.app)


def test_each_party_may_carry_the_banks_customer_identifier(analyst_headers, monkeypatch,
                                                           captured_audit):
    with _doc(monkeypatch) as client:
        r = client.post("/api/cases", json={**INTAKE, "party_refs": {
            BORROWER: "  CIF 0042  ", GUARANTOR: "FI/889-2"}}, headers=analyst_headers)
        assert r.status_code == 201, r.text
    refs = {p["name"]: p["customer_ref"] for p in r.json()["parties"]}
    assert refs == {BORROWER: "CIF 0042", GUARANTOR: "FI/889-2"}
    created = next(e for e in captured_audit if e["action"] == "case.created")
    assert created["detail"]["party_refs"] == {BORROWER: "CIF 0042", GUARANTOR: "FI/889-2"}


def test_a_case_without_identifiers_is_as_before(analyst_headers, monkeypatch, captured_audit):
    with _doc(monkeypatch) as client:
        r = client.post("/api/cases", json=INTAKE, headers=analyst_headers)
        assert r.status_code == 201, r.text
    assert {p["customer_ref"] for p in r.json()["parties"]} == {""}
    created = next(e for e in captured_audit if e["action"] == "case.created")
    assert "party_refs" not in created["detail"]


def test_an_identifier_for_no_party_or_of_another_shape_is_refused(analyst_headers,
                                                                  monkeypatch):
    with _doc(monkeypatch) as client:
        typo = client.post("/api/cases", json={**INTAKE, "party_refs": {
            "Omega Test Roling Mills LLC": "CIF1"}}, headers=analyst_headers)
        shape = client.post("/api/cases", json={**INTAKE, "party_refs": {
            BORROWER: "CIF<1>"}}, headers=analyst_headers)
        long = client.post("/api/cases", json={**INTAKE, "party_refs": {
            BORROWER: "C" * 65}}, headers=analyst_headers)
    assert typo.status_code == 422 and "names no party of this transaction" in typo.text
    assert shape.status_code == 422 and "customer_ref must be" in shape.text
    assert long.status_code == 422


def test_a_party_added_later_or_one_without_an_identifier_gets_one(analyst_headers,
                                                                   monkeypatch,
                                                                   captured_audit):
    with _doc(monkeypatch) as client:
        made = client.post("/api/cases", json=INTAKE, headers=analyst_headers).json()
        case_id = made["id"]
        added = client.post(f"/api/cases/{case_id}/parties", json={
            "name": "Tau Test Insurance PJSC", "kind": "insurer",
            "customer_ref": "INS-77"}, headers=analyst_headers)
        assert added.status_code == 201, added.text
        assert added.json()["customer_ref"] == "INS-77"

        borrower = next(p for p in made["parties"] if p["name"] == BORROWER)
        url = f"/api/cases/{case_id}/parties/{borrower['id']}"
        set_ = client.patch(url, json={"customer_ref": "CIF-0042"}, headers=analyst_headers)
        same = client.patch(url, json={"customer_ref": " CIF-0042 "}, headers=analyst_headers)
        cleared = client.patch(url, json={"customer_ref": ""}, headers=analyst_headers)
        missing = client.patch(f"/api/cases/{case_id}/parties/{uuid.uuid4()}",
                               json={"customer_ref": "X1"}, headers=analyst_headers)
        bad = client.patch(url, json={"customer_ref": "CIF;0042"}, headers=analyst_headers)
    assert set_.status_code == 200 and set_.json()["customer_ref"] == "CIF-0042"
    assert same.status_code == 200 and cleared.json()["customer_ref"] == ""
    assert missing.status_code == 404 and bad.status_code == 422
    updates = [e for e in captured_audit if e["action"] == "case.party_updated"]
    # one event per change; saving the same identifier again records nothing
    assert [e["detail"]["customer_ref"] for e in updates] == [
        {"from": "", "to": "CIF-0042"}, {"from": "CIF-0042", "to": ""}]
    assert updates[0]["detail"]["party"] == BORROWER
    assert updates[0]["detail"]["kind"] == "borrower"
    assert updates[0]["case_id"] == case_id


def test_only_those_who_open_cases_may_set_an_identifier(monkeypatch, analyst_headers):
    from tests.conftest import make_user_headers
    with _doc(monkeypatch) as client:
        made = client.post("/api/cases", json=INTAKE, headers=analyst_headers).json()
        party = made["parties"][0]
        r = client.patch(f"/api/cases/{made['id']}/parties/{party['id']}",
                         json={"customer_ref": "CIF1"},
                         headers=make_user_headers("peer-auditor", ["auditor"]))
    assert r.status_code == 403


# ================================================ what a signed memo's row records
def test_a_signed_memo_records_the_identifier_year_end_and_currency(c, monkeypatch):
    ind, _other, _sector = codes()
    case_id = case("Upsilon Test Steel LLC", ind, parties=[
        {"name": "Upsilon Test Steel LLC", "kind": "borrower", "is_primary": True,
         "industry_code": ind, "customer_ref": "CIF-4410"}])
    asked = []

    def periods(run_id, code):
        asked.append(code)
        return {P.party_key("Upsilon Test Steel LLC"): ["year ended 31 March 2024",
                                                        "31/03/2024"]}

    monkeypatch.setattr(output_resolver, "fetch_section_periods", periods)
    content = fa().replace("| USD'M |", "| AED'M |")
    cam = memo(c, case_id, content)
    (row,) = rows_of(cam["id"])
    assert asked == [P.SECTION_CODE]
    assert row.customer_ref == "CIF-4410" and row.currency == "AED"
    assert (row.year_end_month, row.year_end_basis) == (3, "stated")
    assert row.to_dict()["customer_ref"] == "CIF-4410"
    assert {"customer_ref", "currency", "year_end_month", "year_end_basis"} <= set(row.to_dict())


def test_a_memo_whose_facts_cannot_be_read_is_read_again_later(c, monkeypatch):
    ind, _other, _sector = codes()
    case_id = case("Phi Test Steel LLC", ind)

    def down(run_id, code):
        raise RuntimeError("orchestration down")

    monkeypatch.setattr(output_resolver, "fetch_section_periods", down)
    cam = memo(c, case_id, fa())
    assert capture_of(cam["id"]).status == "failed" and rows_of(cam["id"]) == []


def test_a_memo_already_read_is_not_read_again(c):
    ind, _other, _sector = codes()
    cam = memo(c, case("Chi Test Steel LLC", ind), fa())
    calls = []
    with output_main.SessionLocal() as db:
        signed = db.get(output_main.Cam, cam["id"])
        result = peer_store.capture(db, signed, fetch_case=lambda cid: calls.append(cid),
                                    fetch_industry=lambda code: {})
    assert result["status"] == "already_read" and result["reason"] == "captured"
    assert result["rows"] == 1 and calls == []        # nothing was looked up again
    assert len(rows_of(cam["id"])) == 1


# ================================================== rows found by today's mapping
def _ask(client, industry="", sector="", industry_codes=None):
    return client.post("/api/cams/peer-candidates",
                       json={"industry_code": industry, "sector_code": sector,
                             "industry_codes": industry_codes or []},
                       headers=output_main_headers())


def output_main_headers():
    from tests.test_peers_output import ORCHESTRATION
    return ORCHESTRATION


def test_a_sectors_rows_are_those_of_the_industries_it_holds_now(c):
    ind, other, sector = codes()            # both filed under `sector` when read
    memo(c, case("Psi Test Steel LLC", ind), fa())
    memo(c, case("Omega Test Tubes LLC", other), fa())
    by_record = {r["party_name"] for r in _ask(c, ind, sector).json()["candidates"]}
    assert by_record == {"Psi Test Steel LLC", "Omega Test Tubes LLC"}
    # `other` has since left the sector: asked by what the sector holds now
    now = {r["party_name"] for r in _ask(c, ind, sector, [ind]).json()["candidates"]}
    assert now == {"Psi Test Steel LLC"}
    # an industry that has joined is found, whatever sector its memos were read under
    joined = f"wire-{uuid.uuid4().hex[:8]}"
    INDUSTRIES[joined] = {"industry_code": joined, "sector_code": "elsewhere"}
    memo(c, case("Alpha Test Wire LLC", joined), fa())
    found = {r["party_name"] for r in _ask(c, ind, sector, [ind, joined]).json()["candidates"]}
    assert found == {"Psi Test Steel LLC", "Alpha Test Wire LLC"}


def test_a_borrower_renamed_between_memos_is_one_borrower_by_its_identifier(c):
    ind, other, _sector = codes()
    old = case("Beta Test Strip Mills LLC", ind, parties=[
        {"name": "Beta Test Strip Mills LLC", "kind": "borrower", "is_primary": True,
         "industry_code": ind, "customer_ref": "CIF-5150"}])
    memo(c, old, fa())
    newer = case("Beta Test Steel Holdings LLC", other, parties=[
        {"name": "Beta Test Steel Holdings LLC", "kind": "borrower", "is_primary": True,
         "industry_code": other, "customer_ref": "CIF-5150"}])
    memo(c, newer, fa())
    # the borrower's newest memo sits in another industry: not a peer here on its old one
    assert _ask(c, ind).json()["candidates"] == []


def test_the_route_takes_the_industries_as_a_list_of_codes(c):
    r = c.post("/api/cams/peer-candidates", json={"industry_codes": "steel"},
               headers=output_main_headers())
    assert r.status_code == 422


# ============================================ a hand edit at sign-off, end to end
def _comparison_memo(c, case_id) -> tuple[dict, dict]:
    from tests.test_peers_output import _with_comparison
    cam = memo(c, case_id, _with_comparison(fa()), sign=False)
    full = c.get(f"/api/cams/{cam['id']}", headers=ANALYST).json()
    section = next(s for s in full["sections"] if s["section_code"] == P.SECTION_CODE)
    return cam, section


def _edit(c, cam, section, content):
    r = c.put(f"/api/cams/{cam['id']}/sections/{section['id']}",
              json={"content": content, "base_version_no": section["current_version_no"]},
              headers=ANALYST)
    assert r.status_code == 200, r.text


def test_signing_names_a_figure_changed_inside_the_comparison(c):
    ind, _other, _sector = codes()
    case_id = case("Alpha Test Steel LLC", ind)
    cam, section = _comparison_memo(c, case_id)
    platform = section["content"]
    peer_figure = "| 3.20x |"
    assert platform.count(peer_figure) == 1
    _edit(c, cam, section, platform.replace(peer_figure, "| 2.20x |").replace(
        "| 3.90x | 3.67x |", "| 4.40x | 3.67x |"))
    r = c.post(f"/api/cams/{cam['id']}/finalise", headers=ANALYST)
    assert r.status_code == 200, r.text           # reported, never refused
    signed = c.get(f"/api/cams/{cam['id']}", headers=ANALYST).json()
    finding = next(f for f in signed["verification"]["findings"]
                   if f["section_code"] == P.SECTION_CODE)
    assert finding["peer_changed"] == ["2.2"]
    assert finding["peer_stale"] == [{"party_name": "Alpha Test Steel LLC",
                                      "measures": ["gross leverage"]}]
    text = "\n".join(s["content"] for s in signed["sections"])
    assert "**Figures changed by hand in a portfolio peer comparison:**" in text
    assert ("**Portfolio peer comparisons the obligor's own table no longer matches:**"
            in text)


def test_signing_a_memo_whose_comparison_was_left_alone_names_nothing(c):
    ind, _other, _sector = codes()
    cam, section = _comparison_memo(c, case("Alpha Test Steel LLC", ind))
    _edit(c, cam, section, section["content"].replace("volumes rose", "volumes rose again"))
    assert c.post(f"/api/cams/{cam['id']}/finalise", headers=ANALYST).status_code == 200
    signed = c.get(f"/api/cams/{cam['id']}", headers=ANALYST).json()
    for finding in signed["verification"].get("findings") or []:
        assert not finding.get("peer_changed") and not finding.get("peer_stale")
    text = "\n".join(s["content"] for s in signed["sections"])
    assert "portfolio peer comparison:**" not in text


# ======================================================= orchestration, end to end
def _fetch_recorder(state_rows):
    asked = []

    def fetch(industry_code, sector_code, industry_codes=None):
        asked.append((industry_code, sector_code, tuple(industry_codes or ())))
        return copy.deepcopy([r for r in state_rows
                              if r["industry_code"] in (industry_codes or [industry_code])
                              or (sector_code and r["sector_code"] == sector_code)])

    return fetch, asked


def test_a_runs_sector_is_what_master_config_says_now(peers, analyst_headers, monkeypatch):
    rows = [_row("Gamma Test Metals PJSC", "cam-g", sector="old-metals"),
            _row("Delta Test Alloys LLC", "cam-d", sector="old-metals"),
            _row("Theta Test Aluminium LLC", "cam-t", industry="aluminium",
                 sector="old-metals"),
            # recorded under metals when read; its industry has since moved to mining
            _row("Iota Test Copper PJSC", "cam-i", industry="copper", sector="metals")]
    fetch, asked = _fetch_recorder(rows)
    monkeypatch.setattr(resolver, "fetch_peer_candidates", fetch)
    monkeypatch.setattr(resolver, "fetch_published_industries", lambda: [
        {"industry_code": "steel", "sector_code": "metals"},
        {"industry_code": "aluminium", "sector_code": "metals"},
        {"industry_code": "copper", "sector_code": "mining"},
        {"industry_code": "", "sector_code": "metals"}])
    _use(monkeypatch, _template())
    with TestClient(orch.app) as client:
        run = _run(client, analyst_headers)
    assert asked == [("steel", "metals", ("aluminium", "steel"))]
    subject = _resolution(run["id"])["peers"]["subjects"][""]
    assert subject["sector_code"] == "metals" and subject["level"] == "sector"
    assert sorted(r["cam_id"] for r in subject["candidates"]) == ["cam-d", "cam-g", "cam-t"]
    assert {r["sector_code"] for r in subject["candidates"]} == {"metals"}


def test_without_a_published_mapping_rows_are_found_as_before(peers, analyst_headers,
                                                             monkeypatch):
    _use(monkeypatch, _template())
    with TestClient(orch.app) as client:
        run = _run(client, analyst_headers)
    assert peers["asked"] == [("steel", "")]
    assert _resolution(run["id"])["peers"]["subjects"][""]["eligible"] == 4


def test_a_mapping_that_cannot_be_read_leaves_the_peers_unavailable(peers, analyst_headers,
                                                                   monkeypatch):
    def down():
        raise RuntimeError("master-config down")

    monkeypatch.setattr(resolver, "fetch_published_industries", down)
    _use(monkeypatch, _template())
    with TestClient(orch.app) as client:
        run = _run(client, analyst_headers)
    frozen = _resolution(run["id"])["peers"]
    assert frozen["unavailable"] is True and frozen["error_type"] == "RuntimeError"


def test_a_peer_under_another_name_with_this_borrowers_identifier_is_this_borrower(
        peers, analyst_headers, monkeypatch):
    case_ = copy.deepcopy(CASE)
    case_["parties"] = [{"id": "p-1", "name": CASE["borrower_name"], "kind": "borrower",
                         "is_primary": True, "industry_code": "steel",
                         "customer_ref": "CIF-1001"}]
    monkeypatch.setattr(resolver, "fetch_case", lambda cid: copy.deepcopy(case_))
    renamed = {**_row("Acme Holdco Test Steel", "cam-renamed"), "customer_ref": "CIF-1001"}
    namesake = {**_row(CASE["borrower_name"], "cam-namesake"), "customer_ref": "CIF-2002"}
    peers["state"]["rows"] = ORCH_PEERS + [renamed, namesake]
    _use(monkeypatch, _template())
    with TestClient(orch.app) as client:
        run = _run(client, analyst_headers)
    ids = {r["cam_id"] for r in _resolution(run["id"])["peers"]["subjects"][""]["candidates"]}
    # the same identifier under another name is this borrower; the same name
    # under another identifier is another borrower
    assert "cam-renamed" not in ids and "cam-namesake" in ids


def test_a_models_comparison_the_table_does_not_bear_out_is_refused_with_its_reason(
        peers, analyst_headers, monkeypatch):
    peers["state"]["commentary"] = {
        "content": "Gross leverage of 3.90x is stronger than the peer median of 3.40x.",
        "model": "m", "usage": {"input_tokens": 3, "output_tokens": 2},
        "untraceable_numbers": []}
    _use(monkeypatch, _template())
    with TestClient(orch.app) as client:
        run = _run(client, analyst_headers)
        worker.drain()
    job = _jobs(run["id"])[(FA, "")]
    said = next(t for t in job.agent_trace if t["agent"] == "peers:commentary")
    assert said["kept"] is False and said["refused"] == "claim_contradicts_table"
    assert "Gross leverage of 3.90x is stronger" not in job.content
    frozen = _resolution(run["id"])["peers"]["subjects"][""]
    built = P.build_block(CASE["borrower_name"], job.content.split("\n\n**")[0], frozen,
                          as_of=orch.utcnow().date())
    assert built["fallback"] in job.content


def test_a_kept_commentary_records_no_refusal(peers, analyst_headers, monkeypatch):
    _use(monkeypatch, _template())
    with TestClient(orch.app) as client:
        run = _run(client, analyst_headers)
        worker.drain()
    said = next(t for t in _jobs(run["id"])[(FA, "")].agent_trace
                if t["agent"] == "peers:commentary")
    assert said["kept"] is True and "refused" not in said
