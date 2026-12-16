"""Portfolio peers, the output service's half (ADR-0050): a signed memo's
Financial Analysis read into one row per obligor, the service-only route that
hands them to orchestration, and their removal with the memo.

The document service and master-config are doubles (D-6). Every name is invented.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from cam.common.db import make_engine, make_session_factory, utcnow
from cam.services.output import main as output_main
from cam.services.output import models as opm
from cam.services.output import peers as peer_store
from cam.services.output import resolver as output_resolver
from cam.services.output import retention as out_ret
from tests.conftest import make_service_headers, make_user_headers

ORCHESTRATION = make_service_headers("orchestration")
ANALYST = make_user_headers("peer-analyst", ["analyst"])
CASES: dict[str, dict] = {}
INDUSTRIES: dict[str, dict] = {}


def fa(rev="812.0", gross="3.90x", icr="3.10x", year="FY24") -> str:
    return (f"Consolidated basis.\n\n"
            f"| USD'M | FY22 Audited | FY23 Audited | {year} Audited | FY25 Forecast | FY26 Forecast |\n"
            "|---|---|---|---|---|---|\n"
            f"| Sales Revenue | 700.0 | 760.5 | {rev} | 850.0 | 900.0 |\n"
            "| EBITDA | 90.0 | 101.0 | 115.3 | 120.0 | 125.0 |\n"
            f"| Gross Leverage (Debt/EBITDA) (x) | 4.22x | 4.16x | {gross} | 3.67x | 3.44x |\n"
            f"| Interest Cover Ratio (x) | 2.80x | 2.90x | {icr} | 3.30x | 3.50x |\n"
            "| Working Capital Days (AR Days + Inventory Days − Supplier's Credit) "
            "| 100 | 98 | 96 | 95 | 94 |\n\n"
            "**Performance drivers** — volumes rose.\n")


def case(name, industry, parties=None, case_industry=None) -> str:
    case_id = str(uuid.uuid4())
    CASES[case_id] = {"id": case_id, "borrower_name": name,
                      "industry_code": case_industry if case_industry is not None else industry,
                      "parties": parties or [{"name": name, "kind": "borrower",
                                              "is_primary": True, "industry_code": industry}]}
    return case_id


@pytest.fixture
def c(monkeypatch, captured_audit):
    calls = {"case": 0, "down": False}

    def fetch_case(case_id):
        calls["case"] += 1
        if calls["down"]:
            raise httpx.ConnectError("the document service is down")
        return CASES.get(case_id) or {"parties": [], "industry_code": "", "borrower_name": ""}

    monkeypatch.setattr(output_resolver, "fetch_case", fetch_case)
    monkeypatch.setattr(output_resolver, "fetch_industry", lambda code: INDUSTRIES.get(code, {}))
    monkeypatch.setattr(output_main, "update_case_status", lambda case_id, status: None)
    monkeypatch.setattr(output_main, "_offer_edits", lambda cam_id: None)
    # the read at sign-off runs before finalise returns, so a test can look at it
    monkeypatch.setattr(output_main, "PEER_CAPTURE_INLINE", True, raising=False)
    monkeypatch.setattr(output_main, "fetch_section_evidence",
                        lambda settings, run_id, code: None)
    monkeypatch.setattr(output_main, "fetch_standing_rules", lambda: {
        "global_rules": None, "agent_rules": None,
        "global_rules_version": None, "agent_rules_version": None})
    with TestClient(output_main.app) as client:
        client.calls = calls
        client.audit = captured_audit
        yield client


def memo(c, case_id, fa_content, *, sign=True, borrower=None) -> dict:
    borrower = borrower or CASES[case_id]["borrower_name"]
    sections = [{"section_code": "_gaps", "name": "Data Gaps", "order": 9998, "part": "",
                 "content": "None.", "fixed_format": True, "generated": True}]
    if fa_content is not None:
        sections.insert(0, {"section_code": "p2_financial_analysis",
                            "name": "Financial Analysis", "order": 17, "part": "PART II",
                            "content": fa_content, "fixed_format": True, "generated": True})
    r = c.post("/api/cams", json={
        "case_id": case_id, "run_id": str(uuid.uuid4()), "title": f"CAM — {borrower}",
        "template_key": "ca-full-review", "created_by": "peer-analyst",
        "placeholders": {"borrower_name": borrower}, "sections": sections},
        headers=ORCHESTRATION)
    assert r.status_code == 201, r.text
    cam = r.json()
    if sign:
        r = c.post(f"/api/cams/{cam['id']}/finalise", headers=ANALYST)
        assert r.status_code == 200, r.text
    return cam


def rows_of(cam_id) -> list[opm.PeerFigure]:
    with output_main.SessionLocal() as db:
        return list(db.scalars(select(opm.PeerFigure).where(
            opm.PeerFigure.cam_id == cam_id)).all())


def capture_of(cam_id) -> opm.PeerCapture | None:
    with output_main.SessionLocal() as db:
        return db.get(opm.PeerCapture, cam_id)


def ask(c, industry="", sector="", headers=ORCHESTRATION):
    return c.post("/api/cams/peer-candidates",
                  json={"industry_code": industry, "sector_code": sector}, headers=headers)


def codes():
    tag = uuid.uuid4().hex[:8]
    ind, other, sector = f"steel-{tag}", f"tubes-{tag}", f"metals-{tag}"
    INDUSTRIES[ind] = {"industry_code": ind, "sector_code": sector}
    INDUSTRIES[other] = {"industry_code": other, "sector_code": sector}
    return ind, other, sector


# ------------------------------------------------------------------- the read
def test_signing_a_memo_reads_each_obligor_into_a_peer_row(c):
    ind, _other, sector = codes()
    bank = f"bank-{uuid.uuid4().hex[:6]}"
    INDUSTRIES[bank] = {"industry_code": bank, "sector_code": "fi"}
    case_id = case("Alpha Test Steel LLC", ind, parties=[
        {"name": "Alpha Test Steel LLC", "kind": "borrower", "is_primary": True,
         "industry_code": ind},
        {"name": "Beta Test Bank PJSC", "kind": "guarantor", "industry_code": bank}])
    content = (f"### Alpha Test Steel LLC\n\n{fa()}\n\n"
               f"### Beta Test Bank PJSC\n\n{fa(rev='300.0', gross='1.10x')}")
    cam = memo(c, case_id, content)
    rows = {r.party_name: r for r in rows_of(cam["id"])}
    assert set(rows) == {"Alpha Test Steel LLC", "Beta Test Bank PJSC"}
    alpha, beta = rows["Alpha Test Steel LLC"], rows["Beta Test Bank PJSC"]
    assert (alpha.party_kind, alpha.industry_code, alpha.sector_code) == ("borrower", ind, sector)
    assert (beta.party_kind, beta.industry_code, beta.sector_code) == ("guarantor", bank, "fi")
    assert alpha.fiscal_year == 2024 and alpha.column_label == "FY24 Audited"
    assert alpha.figures["gross_leverage"] == "3.90" and beta.figures["revenue"] == "300.0"
    record = capture_of(cam["id"])
    assert (record.status, record.rows) == ("captured", 2)
    events = [e for e in c.audit if e["action"] == "cam.peers_captured"
              and e.get("entity_id") == cam["id"]]
    assert len(events) == 1 and events[0]["detail"]["rows"] == 2
    # the event carries counts and reasons, never a name or a figure
    assert "Alpha" not in str(events[0]["detail"]) and "3.90" not in str(events[0]["detail"])


def test_a_party_with_no_industry_takes_the_transactions(c):
    ind, _other, sector = codes()
    case_id = case("Gamma Test Alloys LLC", "", case_industry=ind)
    cam = memo(c, case_id, fa())
    (row,) = rows_of(cam["id"])
    assert (row.industry_code, row.sector_code) == (ind, sector)


def test_a_memo_without_a_financial_analysis_is_skipped_for_good(c):
    ind, _o, _s = codes()
    cam = memo(c, case("Delta Test Wire Co", ind), None)
    record = capture_of(cam["id"])
    assert (record.status, record.reason) == ("skipped", "no_section")
    with output_main.SessionLocal() as db:
        assert cam["id"] not in {m.id for m in peer_store.pending(db, limit=10_000)}


def test_an_unread_table_is_skipped_with_its_reason(c):
    ind, _o, _s = codes()
    unfilled = (fa().replace("FY22 Audited", "FYxx Audited")
                .replace("FY23 Audited", "FYxx Audited").replace("FY24 Audited", "FYxx Audited"))
    cam = memo(c, case("Epsilon Test Tubes LLC", ind), unfilled)
    record = capture_of(cam["id"])
    assert (record.status, record.reason) == ("skipped", "no_audited_year")
    assert rows_of(cam["id"]) == []


def test_a_draft_is_never_read(c):
    ind, _o, _s = codes()
    cam = memo(c, case("Zeta Test Coil Trading", ind), fa(), sign=False)
    assert capture_of(cam["id"]) is None
    with output_main.SessionLocal() as db:
        assert cam["id"] not in {m.id for m in peer_store.pending(db, limit=10_000)}


def test_a_lookup_that_is_down_never_stops_the_signing_and_is_tried_again(c):
    ind, _o, _s = codes()
    case_id = case("Eta Test Metals LLC", ind)
    c.calls["down"] = True
    cam = memo(c, case_id, fa())                    # signs, whatever the lookup did
    record = capture_of(cam["id"])
    assert record.status == "failed" and record.reason.startswith("lookup_failed")
    assert rows_of(cam["id"]) == []
    c.calls["down"] = False
    assert ask(c, ind).status_code == 200           # the next request reads it
    assert capture_of(cam["id"]).status == "captured"
    assert [r.party_name for r in rows_of(cam["id"])] == ["Eta Test Metals LLC"]


def test_a_read_that_keeps_failing_is_left_alone(c):
    ind, _o, _s = codes()
    c.calls["down"] = True
    cam = memo(c, case("Theta Test Fabrication", ind), fa())
    with output_main.SessionLocal() as db:
        db.get(opm.PeerCapture, cam["id"]).attempts = peer_store.MAX_ATTEMPTS
        db.commit()
        assert cam["id"] not in {m.id for m in peer_store.pending(db, limit=10_000)}


def test_memos_signed_before_this_existed_are_read_when_peers_are_asked_for(c):
    ind, _o, _s = codes()
    cam = memo(c, case("Iota Test Steel LLC", ind), fa())
    with output_main.SessionLocal() as db:   # as if signed before the store existed
        db.query(opm.PeerFigure).filter(opm.PeerFigure.cam_id == cam["id"]).delete()
        db.query(opm.PeerCapture).filter(opm.PeerCapture.cam_id == cam["id"]).delete()
        db.commit()
    body = ask(c, ind).json()
    assert [r["party_name"] for r in body["candidates"]] == ["Iota Test Steel LLC"]


# ----------------------------------------------------------------- the route
def test_candidates_are_the_latest_memo_of_each_borrower(c):
    ind, other, sector = codes()
    old_case = case("Kappa Test Mills PJSC", ind)
    memo(c, old_case, fa(gross="2.00x"))
    # the borrower's newer memo sits in another industry of the same sector
    CASES[old_case]["parties"][0]["industry_code"] = other
    newer = memo(c, old_case, fa(gross="2.50x"))
    memo(c, case("Lambda Test Steel LLC", ind), fa(gross="3.00x"))
    in_industry = ask(c, ind).json()["candidates"]
    assert [r["party_name"] for r in in_industry] == ["Lambda Test Steel LLC"]
    with_sector = {r["party_name"]: r for r in ask(c, ind, sector).json()["candidates"]}
    assert set(with_sector) == {"Kappa Test Mills PJSC", "Lambda Test Steel LLC"}
    kappa = with_sector["Kappa Test Mills PJSC"]
    assert kappa["cam_id"] == newer["id"] and kappa["figures"]["gross_leverage"] == "2.50"
    assert set(kappa) >= {"case_id", "party_key", "industry_code", "sector_code", "basis",
                          "column", "fiscal_year", "figures", "signed_at"}


def test_the_candidates_route_is_for_services_only(c):
    for role in ("analyst", "reviewer", "auditor", "business_admin", "it_admin"):
        r = ask(c, "steel", headers=make_user_headers(f"peer-{role}", [role]))
        assert r.status_code == 403, (role, r.status_code)
    assert ask(c, "steel").status_code == 200


def test_no_codes_ask_for_nothing(c):
    assert ask(c).json() == {"candidates": []}


# ------------------------------------------------------------------ retention
def test_retention_removes_a_memos_peer_rows_with_it(monkeypatch, tmp_path):
    monkeypatch.setattr(output_main.settings, "retention_enabled", True)
    monkeypatch.setattr(output_main.settings, "retention_days", 30)
    monkeypatch.setattr(output_main.settings, "retention_dry_run", False)
    monkeypatch.setattr(output_resolver, "fetch_legal_holds", lambda: {"case_ids": []})
    engine = make_engine(f"sqlite:///{tmp_path}/output-peers.db")
    opm.Base.metadata.create_all(engine)
    sf = make_session_factory(engine)
    old = utcnow() - timedelta(days=100)
    with sf() as db:
        gone = opm.Cam(case_id="c-old", run_id="r1", title="Old", template_key="t",
                       created_by="peer-analyst", created_at=old, status="final",
                       finalised_at=old)
        kept = opm.Cam(case_id="c-new", run_id="r2", title="New", template_key="t",
                       created_by="peer-analyst", status="final", finalised_at=utcnow())
        db.add_all([gone, kept])
        db.flush()
        for cam in (gone, kept):
            db.add(opm.PeerFigure(cam_id=cam.id, case_id=cam.case_id,
                                  party_name="Mu Test Steel LLC", party_key="mu test steel llc",
                                  fiscal_year=2024, figures={}, signed_at=cam.finalised_at))
            db.add(opm.PeerCapture(cam_id=cam.id, status="captured", rows=1))
        db.commit()
        gone_id, kept_id = gone.id, kept.id
    summary = out_ret.sweep(output_main.settings, sf)
    assert summary["cams"] == 1 and summary["peer_rows"] == 1
    with sf() as db:
        assert {r.cam_id for r in db.scalars(select(opm.PeerFigure)).all()} == {kept_id}
        assert db.get(opm.PeerCapture, gone_id) is None
        assert db.get(opm.PeerCapture, kept_id) is not None


# ------------------------------------- the figure checks after drafting (ADR-0050)
# The comparison's figures are other borrowers' signed figures: they trace to
# those memos, which the run's trace names, and never to this case's documents.
# The checks that trace figures to this section's facts leave them out, as the
# structure check leaves out the peer table.
from datetime import date as _date  # noqa: E402

from cam.common import peers as P  # noqa: E402
from cam.services.output import verify as V  # noqa: E402

_PEERS = [{"cam_id": f"cam-{i}", "case_id": "case-other", "party_name": name,
           "party_key": P.party_key(name), "fiscal_year": 2025, "signed_at": "2026-06-01",
           "figures": {"revenue": rev, "ebitda_margin": "11.5", "gross_leverage": lev,
                       "net_leverage": "2.95", "interest_cover": "3.45", "dscr": "1.45",
                       "gearing": "1.55", "wc_days": "88"}}
          for i, (name, rev, lev) in enumerate((("Gamma Test Metals PJSC", "790.0", "3.20"),
                                                 ("Delta Test Alloys LLC", "830.0", "2.90"),
                                                 ("Epsilon Test Rolling Co", "760.0", "4.40")))]
_FROZEN = {"name": "Alpha Test Steel LLC", "industry_code": "steel", "industry_name": "Steel",
           "sector_code": "", "sector_name": "", "level": "industry", "reason": "",
           "eligible": 3, "candidates": _PEERS}
_EVIDENCE = {"blocks": [{"structure_contract": {"structure": True, "tables": 1},
                         "facts": [{"item": "Sales Revenue FY24", "value": "812.0",
                                    "unit": "USD'M", "source": "audited_financials:FY24",
                                    "quote": "Sales revenue 812.0"}]}]}


def _with_comparison(draft: str) -> str:
    built = P.build_block("Alpha Test Steel LLC", draft, _FROZEN, as_of=_date(2026, 11, 15))
    assert built["status"] == "compared"
    return draft.rstrip() + "\n\n" + P.compose_block(built, None)


def test_the_comparison_adds_no_figure_to_the_sign_off_findings():
    draft = fa()
    alone = V.verify_revision("", draft, _EVIDENCE)
    both = V.verify_revision("", _with_comparison(draft), _EVIDENCE)
    assert both["structure"]["passed"] is True        # one table, as the contract says
    assert both["introduced_untraceable"] == alone["introduced_untraceable"]
    # peers' figures and their medians, as the check normalises them
    for figure in ("790", "4.4", "3.2", "2.95", "11.5"):
        assert figure not in both["introduced_untraceable"]


def test_an_edited_financial_analysis_is_swept_without_its_comparison():
    draft = fa()
    sections = [{"section_code": P.SECTION_CODE, "name": "Financial Analysis",
                 "source": "manual", "content": _with_comparison(draft)}]
    swept = V.sweep_memo(sections, lambda code: _EVIDENCE)
    alone = V.sweep_memo([{**sections[0], "content": draft}], lambda code: _EVIDENCE)
    assert swept["findings"] == alone["findings"] and swept["blocking"] == []
    # ...so the annexure is not told that other borrowers' figures were typed in
    assert V.build_annexure_amendment(swept) == V.build_annexure_amendment(alone)


def test_a_figure_typed_into_the_draft_is_still_found():
    draft = fa()
    edited = _with_comparison(draft).replace("volumes rose", "volumes rose by 17.3%")
    found = V.verify_revision(_with_comparison(draft), edited, _EVIDENCE)
    assert found["introduced_untraceable"] == ["17.3"]


# ------------------------------------------------ signing never waits for the read
def test_signing_does_not_wait_for_the_peer_read(c, monkeypatch):
    """Outside tests the read runs on a thread: a document service that is slow
    to answer must not hold the person signing for its timeouts. A memo whose
    read never finished is read before the next request for peers."""
    import threading
    ind, _other, _sector = codes()
    case_id = case("Theta Test Foundry LLC", ind)
    started, release = threading.Event(), threading.Event()

    def slow_case(cid):
        started.set()
        release.wait(10)
        return CASES[cid]

    monkeypatch.setattr(output_resolver, "fetch_case", slow_case)
    monkeypatch.setattr(output_main, "PEER_CAPTURE_INLINE", False)
    cam = memo(c, case_id, fa())          # finalise answered while the read waits
    assert started.wait(5), "the read was started"
    assert capture_of(cam["id"]) is None
    release.set()
    for thread in threading.enumerate():
        if thread.name.startswith("peers-"):
            thread.join(10)
    assert capture_of(cam["id"]).status == "captured"
    assert [r.party_name for r in rows_of(cam["id"])] == ["Theta Test Foundry LLC"]
