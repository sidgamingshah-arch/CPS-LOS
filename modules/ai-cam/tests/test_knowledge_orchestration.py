"""The knowledge-base block on a run (ADR-0048, D-15): read once when the run is
created, frozen on its resolution, and sent unchanged with every model call for
the memo. A block that cannot be read never holds a memo back; the memo says so.

Every cross-service call is a double (D-6). Every name here is invented."""
from __future__ import annotations

import copy
import hashlib
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.orchestration.main as orch
from cam.common.errors import ApiError
from cam.common.tokens import heuristic_count
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.models import Run, SectionJob
from cam.services.orchestration.worker import build_gap_trailer
from tests.test_job_lease_heartbeat import no_run_left_running  # noqa: F401
from tests.test_no_provenance_in_output import IDENTIFIERS, PROVENANCE, _offending
from tests.test_orchestration import (CASE, DOCS, FAKE_FACTS, FIN_TEXT,  # noqa: F401
                                      KPI_SET, RESOLVED_TEMPLATE, _create_run, wired)

# The real reader, taken before any fixture replaces it. `getattr` so this file
# still loads on a tree that does not have it yet.
REAL_FETCH = getattr(resolver, "fetch_knowledge_block", None)

# A phrase found only in the block, so a test can say where the text went.
MARKER = "Cover margins through the steel price cycle"
BLOCK_TEXT = ("# General guide\n\n## Overview\n\n"
              "- Set out the sector's main credit drivers, risks and mitigants before "
              "the detail.\n\n"
              "# Industry guide: Metals\n\n## Financial Analysis (`financial_analysis`)\n\n"
              f"- {MARKER}, not at one point in it.")
SHA = hashlib.sha256(BLOCK_TEXT.encode("utf-8")).hexdigest()
GUIDES = [{"guide_id": "general", "scope": "general", "sector_code": "",
           "name": "General guide", "version_no": 3},
          {"guide_id": "sector-metals", "scope": "sector", "sector_code": "metals",
           "name": "Metals", "version_no": 5}]

# what the run records about the block, the text apart
NONE_READ = {"sha256": "", "chars": 0, "est_tokens": 0, "guides": [],
             "sectors": ["metals", "transport"], "unmapped_industries": [],
             # the case's industries are sub-industries, whose own guides are
             # asked for too (D-24)
             "sub_industries": ["steel", "shipping"]}
USED = {"status": "used", "sha256": SHA, "chars": len(BLOCK_TEXT),
        "est_tokens": heuristic_count(BLOCK_TEXT),
        "guides": [{"guide_id": "general", "name": "General guide", "version_no": 3},
                   {"guide_id": "sector-metals", "name": "Metals", "version_no": 5}],
        "sectors": ["metals", "transport"], "unmapped_industries": [],
        "sub_industries": ["steel", "shipping"]}

USED_LINE = ("**Knowledge base:** drafted with the bank's knowledge-base guides as "
             "guidance on structure and wording (General guide, version 3; Industry guide: "
             "Construction, version 5). The guides are screened for borrower names and "
             "figures, and an admin reviews every change; nothing in this memo is evidenced "
             "by them.")
UNAVAILABLE_LINE = ("**Knowledge base not available:** the bank's knowledge base could "
                    "not be read when this memo was started, so it was drafted without "
                    "the bank's industry guides.")
NO_GAPS = "No data gaps were identified for this generation."

# The transaction's industry maps to a sector; so does the guarantor's own.
SECTOR_OF = {"steel": "metals", "shipping": "transport"}
SECTORED_CASE = {**CASE, "borrower_name": "Example Trading LLC", "parties": [
    {"id": "p-guarantor", "name": "Sample Holdings PJSC", "kind": "guarantor",
     "is_primary": False, "industry_code": "shipping"},
    # states no industry of its own, so it does what the transaction does
    {"id": "p-borrower", "name": "Example Trading LLC", "kind": "borrower",
     "is_primary": True, "industry_code": ""}]}

RAC_SHEET = ("RISK ACCEPTANCE CRITERIA\nObligor: Example Trading LLC\n\n"
             "RAC_DSCR_01  Debt Service Cover Ratio must be at least 1.25x. "
             "Classification: deviation.\n")


def _block(text: str = BLOCK_TEXT, guides: list | None = None, **override) -> dict:
    """The block route's answer for `text`, as the document service gives it."""
    body = {"text": text, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "chars": len(text), "est_tokens": heuristic_count(text),
            "guides": copy.deepcopy(GUIDES if guides is None else guides), "skipped": []}
    body.update(override)
    return body


@pytest.fixture
def block(monkeypatch):
    """The block route, answering with `state["answer"]`: a body, or an
    exception to raise. Records the sectors each read asked for."""
    asked: list[list[str]] = []
    asked_subs: list[list[str]] = []
    state: dict = {"answer": _block()}

    def fetch(sectors, industries=None):
        asked.append(list(sectors))
        asked_subs.append(list(industries or []))
        answer = state["answer"]
        if isinstance(answer, BaseException):
            raise answer
        return copy.deepcopy(answer)

    monkeypatch.setattr(resolver, "fetch_knowledge_block", fetch, raising=False)
    return {"asked": asked, "asked_subs": asked_subs, "state": state}


def _kpi_set(code: str) -> dict:
    industry = {"industry_code": code, "industry_name": code.title()}
    if code in SECTOR_OF:
        industry.update(sector_code=SECTOR_OF[code], sector_name=SECTOR_OF[code].title())
    return {**KPI_SET, "industry": industry}


def _sectored(monkeypatch) -> None:
    monkeypatch.setattr(resolver, "fetch_case", lambda c: copy.deepcopy(SECTORED_CASE))
    monkeypatch.setattr(resolver, "fetch_kpi_set", _kpi_set)


def _template(**settings) -> dict:
    tmpl = copy.deepcopy(RESOLVED_TEMPLATE)
    tmpl["settings"] = {**tmpl["settings"], **settings}
    return tmpl


def _use_template(monkeypatch, tmpl: dict) -> None:
    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_axes: tmpl)


def _with_checklist(monkeypatch) -> None:
    monkeypatch.setattr(resolver, "fetch_checklist", lambda country, products, industry: {
        "policy_items": [{"code": "kyc", "requirement": "KYC must be complete",
                          "severity": "breach", "source": "generic", "source_key": "generic",
                          "policy_name": "Group policy", "guidance": "Get the pack",
                          "category": "onboarding", "evidence_doc_types": []}],
        "master_versions": {"policy": {"generic": 2}}, "empty": False})


def _with_rac_sheet(monkeypatch) -> None:
    docs = [*DOCS, {"id": "doc-rac", "filename": "rac.txt", "status": "ready",
                    "sha256": "rac-sha", "party_id": "",
                    "tags": [{"doctype_code": "rac_criteria", "period_label": None,
                              "seq_order": None}]}]
    monkeypatch.setattr(resolver, "fetch_case_documents", lambda c: docs)
    monkeypatch.setattr(resolver, "fetch_document_text",
                        lambda doc_id: RAC_SHEET if doc_id == "doc-rac" else FIN_TEXT)


def _run_row(run_id: str) -> Run:
    with orch.SessionLocal() as db:
        return db.get(Run, run_id)


def _jobs(run_id: str) -> list[SectionJob]:
    with orch.SessionLocal() as db:
        return list(db.scalars(select(SectionJob).where(SectionJob.run_id == run_id)
                               .order_by(SectionJob.order_no)).all())


def _trailer_of(cam: dict) -> str:
    return next(s["content"] for s in cam["sections"] if s["section_code"] == "_gaps")


# ---------------------------------------------------------------- the sectors
def test_sectors_come_from_the_primary_borrower_then_the_parties_then_the_case():
    case = {"industry_code": "steel", "parties": [
        {"id": "g", "name": "Sample Holdings PJSC", "kind": "guarantor",
         "industry_code": "shipping"},
        {"id": "b2", "name": "Demo Metals LLC", "kind": "borrower", "is_primary": False,
         "industry_code": "rolling_mills"},
        # the primary borrower states no industry: the transaction's stands in
        {"id": "b1", "name": "Example Trading LLC", "kind": "borrower", "is_primary": True,
         "industry_code": ""},
        {"id": "i", "name": "Test Cover PSC", "kind": "insurer",
         "industry_code": "export_credit"},
        # blank again: the transaction's, already counted
        {"id": "g2", "name": "Mr Test Person", "kind": "guarantor", "industry_code": ""}]}
    kpi_by_industry = {
        "steel": {"industry": {"industry_code": "steel", "sector_code": "metals"}},
        "shipping": {"industry": {"industry_code": "shipping", "sector_code": "transport"}},
        # a second industry of a sector already named adds no sector
        "rolling_mills": {"industry": {"industry_code": "rolling_mills",
                                       "sector_code": "metals"}},
        # published with no sector
        "export_credit": {"industry": {"industry_code": "export_credit"}}}

    sectors, unmapped = orch._knowledge_sectors(case, "steel", kpi_by_industry)

    assert sectors == ["metals", "transport"]
    assert unmapped == ["export_credit"]


def test_without_a_primary_flag_the_first_borrower_leads():
    case = {"industry_code": "steel", "parties": [
        {"id": "g", "name": "Sample Holdings PJSC", "kind": "guarantor",
         "industry_code": "shipping"},
        {"id": "b", "name": "Example Trading LLC", "kind": "borrower",
         "industry_code": "rolling_mills"}]}
    kpi_by_industry = {
        "steel": {"industry": {"sector_code": "metals"}},
        "shipping": {"industry": {"sector_code": "transport"}},
        "rolling_mills": {"industry": {"sector_code": "mills"}}}

    sectors, unmapped = orch._knowledge_sectors(case, "steel", kpi_by_industry)

    assert sectors == ["mills", "transport", "metals"]
    assert unmapped == []


def test_a_case_with_no_parties_and_no_industry_asks_for_no_sector():
    assert orch._knowledge_sectors({"parties": []}, "", {}) == ([], [])
    # an industry the run could not resolve to a sector is reported, not guessed
    assert orch._knowledge_sectors({}, "steel", {"steel": {"industry": None}}) == (
        [], ["steel"])


@pytest.mark.parametrize("code", ["oil-gas", "Renewable-Energy", "Energy", "solar power",
                                  "s" * 65])
def test_a_sector_code_no_guide_can_be_named_by_is_not_asked_for(code):
    """The block route takes only codes a guide can be named by, and one it
    refuses costs the memo every guide, the general one included (KB-B5, M2).
    Such a sector is left out, and its industry is listed as mapping to none."""
    case = {"industry_code": "steel", "parties": [
        {"id": "b", "name": "Example Trading LLC", "kind": "borrower", "is_primary": True,
         "industry_code": "solar_power"}]}
    kpi_by_industry = {"steel": {"industry": {"sector_code": "metals"}},
                       "solar_power": {"industry": {"sector_code": code}}}

    assert orch._knowledge_sectors(case, "steel", kpi_by_industry) == (
        ["metals"], ["solar_power"])


def test_a_run_whose_sector_no_guide_can_be_named_by_still_reads_the_others(
        wired, block, analyst_headers, monkeypatch):
    monkeypatch.setattr(resolver, "fetch_case", lambda c: copy.deepcopy(SECTORED_CASE))

    def kpi_set(code):
        kpi = _kpi_set(code)
        if code == "shipping":  # published under a code the block route refuses
            kpi["industry"]["sector_code"] = "Transport-Logistics"
        return kpi

    monkeypatch.setattr(resolver, "fetch_kpi_set", kpi_set)
    with TestClient(orch.app) as c:
        created = _create_run(c, analyst_headers)

    assert created.status_code == 202, created.text
    assert block["asked"] == [["metals"]]
    # what the run froze; no section has been drafted with it yet
    knowledge = _run_row(created.json()["id"]).master_versions["knowledge"]
    assert knowledge["status"] == "used"
    assert (knowledge["sectors"], knowledge["unmapped_industries"]) == (["metals"], ["shipping"])


# ---------------------------------------------------------------- the outcomes
def test_a_used_block_is_frozen_on_the_resolution_and_nowhere_else(
        wired, block, analyst_headers, captured_audit, monkeypatch):
    _sectored(monkeypatch)
    with TestClient(orch.app) as c:
        created = _create_run(c, analyst_headers)
        assert created.status_code == 202, created.text
        run = created.json()
        read = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
        listed = c.get("/api/runs", headers=analyst_headers).json()
        worker.drain()
        drafted = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()

    # read once, for the memo's sectors in their order
    assert block["asked"] == [["metals", "transport"]]
    stored = _run_row(run["id"])
    assert stored.resolution["knowledge"] == {**USED, "text": BLOCK_TEXT}
    # the versions name the guides; the text stays in the resolution
    assert stored.master_versions["knowledge"] == USED
    started = next(e for e in captured_audit if e["action"] == "run.started")
    assert started["detail"]["master_versions"]["knowledge"] == USED
    # the run record claims the guides once a section was drafted with them
    # (VF-01), and not before
    assert run["master_versions"]["knowledge"] == {**USED, "status": "not_sent", "guides": []}
    assert drafted["master_versions"]["knowledge"] == USED
    for shown in (run, read, listed, drafted, captured_audit):
        assert MARKER not in json.dumps(shown)


@pytest.mark.parametrize("answer, reason, http_status", [
    (httpx.ReadTimeout("slow"), "timeout", None),
    (httpx.ConnectError("refused"), "connection", None),
    (ApiError(503, "upstream_error", "knowledge block: down"), "http_error", 503),
    (ApiError(404, "not_found", "knowledge block: no such route"), "http_error", 404),
    (ValueError("the body is not JSON"), "unreadable", None),
    (["not", "a", "block"], "unreadable", None),
    ({"text": None, "sha256": "", "guides": []}, "unreadable", None),
    (_block(guides=[{"guide_id": "general", "name": "General guide",
                     "version_no": "3"}]), "unreadable", None),
    # text that names no guide cannot be attributed in the memo
    (_block(guides=[]), "unreadable", None),
    (_block(sha256="0" * 64), "sha_mismatch", None),
], ids=["timeout", "connection", "http-503", "http-404", "not-json", "a-list",
        "text-not-a-string", "version-not-a-number", "no-guides", "sha-mismatch"])
def test_a_block_that_cannot_be_read_starts_the_run_without_one(
        wired, block, analyst_headers, monkeypatch, answer, reason, http_status):
    _sectored(monkeypatch)
    block["state"]["answer"] = answer
    with TestClient(orch.app) as c:
        created = _create_run(c, analyst_headers)

    assert created.status_code == 202, created.text
    expected = {**NONE_READ, "status": "unavailable", "reason": reason,
                **({"http_status": http_status} if http_status else {})}
    assert created.json()["master_versions"]["knowledge"] == expected
    assert _run_row(created.json()["id"]).resolution["knowledge"] == {**expected, "text": ""}


def test_an_unavailable_block_is_sent_nowhere_and_the_memo_says_so(
        wired, block, analyst_headers, monkeypatch):
    _sectored(monkeypatch)
    block["state"]["answer"] = httpx.ConnectError("refused")
    with TestClient(orch.app) as c:
        created = _create_run(c, analyst_headers)
        assert created.status_code == 202, created.text
        worker.drain()

    payloads = [p for _, p in wired["agents"]] + wired["genai"] + wired["cams"]
    assert payloads and not any("knowledge_block" in p for p in payloads)
    trailer = _trailer_of(wired["cams"][-1])
    assert trailer.endswith(UNAVAILABLE_LINE)


def test_an_empty_block_is_recorded_and_sent_nowhere(wired, analyst_headers, monkeypatch):
    # conftest's block: no guide has text yet
    _sectored(monkeypatch)
    with TestClient(orch.app) as c:
        created = _create_run(c, analyst_headers)
        assert created.status_code == 202, created.text
        worker.drain()

    run = created.json()
    assert run["master_versions"]["knowledge"] == {**NONE_READ, "status": "empty"}
    assert _run_row(run["id"]).resolution["knowledge"]["text"] == ""
    payloads = [p for _, p in wired["agents"]] + wired["genai"] + wired["cams"]
    assert payloads and not any("knowledge_block" in p for p in payloads)
    assert "Knowledge base" not in _trailer_of(wired["cams"][-1])


def test_switched_off_reads_no_block(wired, block, analyst_headers, monkeypatch):
    _sectored(monkeypatch)
    monkeypatch.setattr(orch.settings, "knowledge_block_enabled", False)
    with TestClient(orch.app) as c:
        created = _create_run(c, analyst_headers)
        assert created.status_code == 202, created.text
        worker.drain()

    assert block["asked"] == []
    assert created.json()["master_versions"]["knowledge"] == {**NONE_READ, "status": "off"}
    payloads = [p for _, p in wired["agents"]] + wired["genai"] + wired["cams"]
    assert payloads and not any("knowledge_block" in p for p in payloads)
    assert "Knowledge base" not in _trailer_of(wired["cams"][-1])


# ---------------------------------------------------------------- every call
def _spied_run(monkeypatch, wired) -> list[tuple[str, dict]]:
    """A run that makes every kind of model call a memo makes: extraction, a
    draft, a re-draft after each check fails once, both checks and their
    rechecks, the deviation assessment, the RAC reading, and the hand-off."""
    _sectored(monkeypatch)
    _with_checklist(monkeypatch)
    _with_rac_sheet(monkeypatch)
    seen: list[tuple[str, dict]] = []
    calls = {"materiality": 0, "consistency": 0}

    def materiality(payload):
        seen.append(("materiality", payload))
        calls["materiality"] += 1
        first = calls["materiality"] == 1
        return {"passed": not first, "omissions": ["Interest cover"] if first else [],
                "flags": [], "notes": "", "model": "m", "usage": {}}

    def consistency(payload):
        seen.append(("consistency", payload))
        calls["consistency"] += 1
        first = calls["consistency"] == 1
        return {"passed": not first, "inconsistencies": ["revenue differs"] if first else [],
                "notes": "", "model": "m", "usage": {}}

    def deviations(payload):
        seen.append(("deviations", payload))
        return {"findings": [{"ref": "policy:generic:kyc", "status": "compliant",
                              "observed": "", "rationale": "pack on file"}],
                "notes": "", "model": "m", "usage": {"input_tokens": 3, "output_tokens": 2}}

    def rac_criteria(payload):
        seen.append(("rac_criteria", payload))
        return {"criteria": [{"code": "RAC_DSCR_01", "metric": "Debt Service Cover Ratio",
                              "operator": "gte", "threshold": "1.25", "unit": "x",
                              "severity": "deviation",
                              "quote": "Debt Service Cover Ratio must be at least 1.25x."}]}

    monkeypatch.setattr(resolver, "genai_materiality", materiality)
    monkeypatch.setattr(resolver, "genai_consistency", consistency)
    monkeypatch.setattr(resolver, "genai_deviations", deviations)
    monkeypatch.setattr(resolver, "genai_rac_criteria", rac_criteria)
    return seen


def _every_payload(seen, wired) -> list[tuple[str, dict]]:
    return (seen
            + [(agent, p) for agent, p in wired["agents"]]
            + [("generate", p) for p in wired["genai"]]
            + [("hand-off", cam) for cam in wired["cams"]])


def test_every_model_call_of_the_memo_carries_the_same_block(
        wired, block, analyst_headers, monkeypatch):
    seen = _spied_run(monkeypatch, wired)
    with TestClient(orch.app) as c:
        created = _create_run(c, analyst_headers)
        assert created.status_code == 202, created.text
        worker.drain()

    payloads = _every_payload(seen, wired)
    assert {"extraction", "generate", "materiality", "consistency", "deviations",
            "rac_criteria", "hand-off"} <= {name for name, _ in payloads}
    # the revision loop ran, and each check was asked again
    assert any(p.get("feedback") for p in wired["genai"])
    assert sum(1 for n, _ in seen if n == "materiality") >= 2
    assert sum(1 for n, _ in seen if n == "consistency") >= 2
    for name, payload in payloads:
        assert payload.get("knowledge_block") == BLOCK_TEXT, name


def test_the_reconcile_pass_and_its_redraft_carry_the_block(
        wired, block, analyst_headers, monkeypatch):
    _sectored(monkeypatch)
    _use_template(monkeypatch, _template(consistency_scope="post_generation"))
    reconciled: list[dict] = []

    def flagging(payload):
        reconciled.append(payload)
        return {"sections": [{"section_code": s["section_code"],
                              "consistent": s["section_code"] != "financial_analysis",
                              "issues": ["revenue differs"], "guidance": "Align revenue."}
                             for s in payload["sections"]],
                "parse_ok": True, "notes": "", "model": "m", "usage": {}}

    monkeypatch.setattr(resolver, "genai_reconcile", flagging)
    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers)
        worker.drain()

    assert reconciled and all(p.get("knowledge_block") == BLOCK_TEXT for p in reconciled)
    redrafts = [p for p in wired["genai"] if (p.get("feedback") or {}).get("guidance")]
    assert redrafts and all(p.get("knowledge_block") == BLOCK_TEXT for p in redrafts)


def test_without_a_block_no_payload_gains_a_key(wired, analyst_headers, monkeypatch):
    seen = _spied_run(monkeypatch, wired)
    with TestClient(orch.app) as c:
        created = _create_run(c, analyst_headers)
        assert created.status_code == 202, created.text
        worker.drain()

    payloads = _every_payload(seen, wired)
    assert {"extraction", "generate", "materiality", "consistency", "deviations",
            "rac_criteria", "hand-off"} <= {name for name, _ in payloads}
    for name, payload in payloads:
        assert "knowledge_block" not in payload, name


def test_the_rac_payload_takes_the_block_only_when_there_is_one(monkeypatch):
    sent: list[dict] = []
    monkeypatch.setattr(resolver, "fetch_document_text", lambda doc_id: RAC_SHEET)
    monkeypatch.setattr(resolver, "genai_rac_criteria",
                        lambda payload: sent.append(payload) or {"criteria": []})
    documents = [{"id": "doc-rac", "sha256": "s"}]
    tags = {"rac_criteria": [{"doc_id": "doc-rac", "label": "rac_criteria:rac.txt",
                              "party_id": ""}]}

    for given in ("", "  \n"):
        orch._uploaded_rac_criteria(documents, tags, [], {}, knowledge_block=given)
    orch._uploaded_rac_criteria(documents, tags, [], {})
    orch._uploaded_rac_criteria(documents, tags, [], {}, knowledge_block=BLOCK_TEXT)

    assert ["knowledge_block" in p for p in sent] == [False, False, False, True]
    assert sent[-1]["knowledge_block"] == BLOCK_TEXT


def test_regenerating_keeps_the_block_the_run_froze(wired, block, analyst_headers,
                                                     monkeypatch):
    _sectored(monkeypatch)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        # the guide moves on after the memo was started
        block["state"]["answer"] = _block(text="# General guide\n\n## Overview\n\n- Newer.")
        before = len(wired["genai"])
        r = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/regenerate",
                   headers=analyst_headers)
        assert r.status_code == 202, r.text
        worker.drain()

    redrafted = wired["genai"][before:]
    assert redrafted and all(p["knowledge_block"] == BLOCK_TEXT for p in redrafted)
    assert wired["pushed"], "the regenerated section reached the memo"
    # read once, when the run was created
    assert block["asked"] == [["metals", "transport"]]


def test_switched_off_after_the_run_began_sends_the_frozen_block_no_more(
        wired, block, analyst_headers, monkeypatch):
    """CAM_KNOWLEDGE_BLOCK_ENABLED=false sends none (KB-B8): an operator who
    turns it off, for example after a name was found in a guide, stops the
    block a run already froze too, as the chat does at chat time."""
    _sectored(monkeypatch)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        monkeypatch.setattr(worker.settings, "knowledge_block_enabled", False)
        before = len(wired["genai"])
        r = c.post(f"/api/runs/{run['id']}/sections/financial_analysis/regenerate",
                   headers=analyst_headers)
        assert r.status_code == 202, r.text
        worker.drain()

    redrafted = wired["genai"][before:]
    assert redrafted and not any("knowledge_block" in p for p in redrafted)
    job = max((j for j in _jobs(run["id"]) if j.section_code == "financial_analysis"),
              key=lambda j: j.updated_at)
    assert all(t["agent"] != "knowledge" for t in job.agent_trace or [])


def test_the_run_list_and_the_portfolio_view_leave_the_frozen_block_unread(
        wired, block, analyst_headers, auditor_headers, monkeypatch):
    """The block lives in the run's resolution, with no cap (D-15). Neither
    route shows anything from that column, so neither reads it (KB-B9)."""
    from sqlalchemy import event
    _sectored(monkeypatch)
    statements: list[str] = []

    def seen(conn, cursor, statement, params, context, executemany):
        statements.append(statement)

    with TestClient(orch.app) as c:
        assert _create_run(c, analyst_headers).status_code == 202
        event.listen(orch.engine, "before_cursor_execute", seen)
        try:
            listed = c.get("/api/runs", headers=analyst_headers)
            portfolio = c.get("/api/analytics/runs", headers=auditor_headers)
        finally:
            event.remove(orch.engine, "before_cursor_execute", seen)

    assert listed.status_code == 200 and listed.json()
    assert portfolio.status_code == 200, portfolio.text
    reads = [s for s in statements if "FROM runs" in s]
    assert reads and not any("runs.resolution" in s for s in reads), reads


def test_switched_off_before_any_section_ran_the_memo_claims_no_guide(
        wired, block, analyst_headers, monkeypatch):
    """VF-01: a run froze its block, then the operator switched the block off
    before any of its sections ran. No call sent the block, so neither the
    memo's trailer nor the run record says the guides drafted it."""
    _sectored(monkeypatch)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        monkeypatch.setattr(worker.settings, "knowledge_block_enabled", False)
        worker.drain()
        got = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()

    assert wired["genai"] and not any("knowledge_block" in p for p in wired["genai"])
    for job in _jobs(run["id"]):
        assert all(t["agent"] != "knowledge" for t in job.agent_trace or [])
    trailer = _trailer_of(wired["cams"][-1])
    assert "Knowledge base" not in trailer and "knowledge-base guides" not in trailer
    knowledge = got["master_versions"]["knowledge"]
    assert knowledge["status"] == "not_sent" and knowledge["guides"] == [], knowledge
    # what the run froze is kept as it was
    assert _run_row(run["id"]).master_versions["knowledge"] == USED


def test_the_worker_claims_and_sweeps_without_reading_any_frozen_block(
        wired, block, analyst_headers, monkeypatch):
    """VF-03: every claim admits queued runs, and the reaper's sweep looks for
    blocked ones. Both read run rows, and neither reads a run's resolution,
    which holds its frozen block with no cap (D-15)."""
    from sqlalchemy import event, update
    _sectored(monkeypatch)
    statements: list[str] = []

    def seen(conn, cursor, statement, params, context, executemany):
        statements.append(statement)

    # a free slot, so the claim path reads the queued runs too
    monkeypatch.setattr(worker, "_max_concurrent_runs", lambda: 1000)
    with TestClient(orch.app) as c:
        ids = [_create_run(c, analyst_headers).json()["id"] for _ in range(3)]
    with orch.SessionLocal() as db:
        # one running, two still waiting for a slot
        db.execute(update(Run).where(Run.id == ids[0]).values(status="running"))
        db.execute(update(Run).where(Run.id.in_(ids[1:])).values(status="queued"))
        db.commit()
    event.listen(orch.engine, "before_cursor_execute", seen)
    try:
        with orch.SessionLocal() as db:
            worker._admit_pending_runs(db)
            db.rollback()
        worker.fail_blocked_runs(grace_seconds=10 ** 6)
    finally:
        event.remove(orch.engine, "before_cursor_execute", seen)
        with orch.SessionLocal() as db:
            db.execute(update(Run).where(Run.id.in_(ids)).values(status="cancelled"))
            db.commit()

    reads = [s for s in statements if "FROM runs" in s]
    assert len(reads) >= 3, reads
    assert not any("runs.resolution" in s for s in reads), reads


# ---------------------------------------------------------------- the trace
def test_each_section_records_the_block_it_was_drafted_with(wired, block, analyst_headers,
                                                             monkeypatch):
    _sectored(monkeypatch)
    # retrieval on, so the order against its entry is shown too
    _use_template(monkeypatch, _template(rag_mode="embedding"))
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()

    drafted = [j for j in _jobs(run["id"]) if j.kind == "initial" and j.status == "complete"]
    assert len(drafted) == 2
    for job in drafted:
        agents = [t["agent"] for t in job.agent_trace]
        # no retrieval step: the documents' grounding is recorded on the
        # extraction step (D-19)
        assert agents[:2] == ["knowledge", "extraction"], agents
        entry = job.agent_trace[0]
        # no tokens of its own, so it is no evidence about how tokens were counted;
        # it names the guides the calls below sent, which is what the memo's
        # trailer and the run record then name (VF-01)
        assert entry == {"agent": "knowledge", "model": "", "tokens_in": 0, "tokens_out": 0,
                         "sha256": SHA, "chars": len(BLOCK_TEXT),
                         "est_tokens": heuristic_count(BLOCK_TEXT),
                         "guides": USED["guides"]}


def test_the_knowledge_step_is_not_counted_as_an_agent_call():
    """The step records which block the calls below sent; it calls no model
    itself (L3), so a memo drafted with a block counts the calls it did without."""
    from datetime import datetime
    trace = [{"agent": "knowledge", "model": "", "tokens_in": 0, "tokens_out": 0},
             {"agent": "extraction", "tokens_in": 40, "tokens_out": 20},
             {"agent": "summarisation", "tokens_in": 90, "tokens_out": 60}]
    jobs = []
    for code in ("financial_analysis", "industry_overview"):
        job = SectionJob(section_code=code, name=code, order_no=1, status="complete",
                         kind="initial", tokens_in=130, tokens_out=80, agent_trace=trace)
        job.updated_at = datetime(2026, 11, 9, 9, 0, 0)
        jobs.append(job)
    run = Run(id="r1", case_id="c1", template_key="t", created_by="analyst1",
              status="complete")
    run.created_at = datetime(2026, 11, 9, 9, 0, 0)
    assert run.to_dict(jobs)["usage"]["agent_calls"] == 4


def test_a_section_without_a_block_records_no_entry(wired, analyst_headers, monkeypatch):
    _sectored(monkeypatch)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    for job in _jobs(run["id"]):
        assert all(t["agent"] != "knowledge" for t in job.agent_trace or [])


def test_the_call_record_passes_the_cache_figures():
    call = {"attempts": 1, "request_id": "req-1", "reported_model": "served",
            "requested_model": "asked", "cache_read_input_tokens": 3100,
            "cache_creation_input_tokens": 120, "something_else": "dropped"}
    assert worker._call_fields({"call": call}) == {"call": {
        k: v for k, v in call.items() if k != "something_else"}}
    # a live call without caching keeps exactly the keys it had
    plain = {k: call[k] for k in ("attempts", "request_id", "reported_model",
                                  "requested_model")}
    assert worker._call_fields({"call": plain}) == {"call": plain}


def test_cached_tokens_reach_the_trace_and_the_section_event(
        wired, block, analyst_headers, captured_audit, monkeypatch):
    _sectored(monkeypatch)

    def generate(payload):
        wired["genai"].append(payload)
        return {"content": "Draft — Rs. 4,210 Cr.", "model": "served",
                "usage": {"input_tokens": 3200, "output_tokens": 50},
                "untraceable_numbers": [],
                "call": {"attempts": 1, "request_id": "req-g", "reported_model": "served",
                         "requested_model": "asked", "cache_read_input_tokens": 3100}}

    monkeypatch.setattr(resolver, "genai_generate", generate)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()

    for job in [j for j in _jobs(run["id"]) if j.kind == "initial" and j.status == "complete"]:
        drafted = next(t for t in job.agent_trace if t["agent"] == "summarisation")
        assert drafted["call"]["cache_read_input_tokens"] == 3100
    events = [e for e in captured_audit if e["action"] == "run.section_completed"
              and e["run_id"] == run["id"]]
    assert events
    for event in events:
        usage = next(u for u in event["detail"]["token_usage"]
                     if u["agent"] == "summarisation")
        assert usage["call"]["cache_read_input_tokens"] == 3100


def test_facts_the_genai_guard_dropped_are_counted_on_the_extraction_entry(
        wired, block, analyst_headers, monkeypatch):
    _sectored(monkeypatch)

    def extract(payload):
        return {"facts": FAKE_FACTS, "parse_ok": True, "model": "m",
                "usage": {"input_tokens": 40, "output_tokens": 20}, "facts_dropped": 2}

    monkeypatch.setattr(resolver, "genai_extract", extract)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()

    for job in [j for j in _jobs(run["id"]) if j.kind == "initial" and j.status == "complete"]:
        entry = next(t for t in job.agent_trace if t["agent"] == "extraction")
        assert entry["facts_dropped"] == 2


def test_no_fact_dropped_adds_no_key(wired, analyst_headers):
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
    for job in [j for j in _jobs(run["id"]) if j.kind == "initial" and j.status == "complete"]:
        entry = next(t for t in job.agent_trace if t["agent"] == "extraction")
        assert "facts_dropped" not in entry


# ---------------------------------------------------------------- the trailer
CLEAN = SimpleNamespace(name="Financial Analysis", status="complete", skip_reason=None,
                        error=None, untraceable=[], facts=[], citations=[], checks={},
                        grounding_empty=False, subject_name="")
SKIPPED = SimpleNamespace(name="Project Review", status="skipped",
                          skip_reason="conditional section: no 'project_report' document",
                          error=None, untraceable=[], facts=[], citations=[], checks={},
                          grounding_empty=False, subject_name="")
USED_RECORD = {"status": "used", "text": "# General guide", "sha256": "x", "chars": 15,
               "est_tokens": 4, "sectors": ["construction"], "unmapped_industries": [],
               "guides": [{"guide_id": "general", "name": "General guide", "version_no": 3},
                          {"guide_id": "sector-construction", "name": "Construction",
                           "version_no": 5}]}


def _step(guides=None) -> dict:
    """A section's trace entry for the block its calls sent (VF-01)."""
    step = {"agent": "knowledge", "model": "", "tokens_in": 0, "tokens_out": 0,
            "sha256": "x", "chars": 15, "est_tokens": 4}
    if guides is not False:
        step["guides"] = copy.deepcopy(USED_RECORD["guides"] if guides is None else guides)
    return step


# a section drafted with the block: its trace names the guides it was sent
DRAFTED = SimpleNamespace(**{**vars(CLEAN), "agent_trace": [_step()]})


def _trailer(resolution: dict, sections=None) -> str:
    run = SimpleNamespace(gaps=[], resolution=resolution)
    return build_gap_trailer(run, [CLEAN] if sections is None else sections)


def test_the_trailer_names_the_guides_a_memo_was_drafted_with():
    trailer = _trailer({"knowledge": USED_RECORD}, [DRAFTED])
    # "no data gaps" is decided first, as before, and the line follows it
    assert NO_GAPS in trailer
    assert trailer.endswith(USED_LINE)
    assert trailer.index(NO_GAPS) < trailer.index(USED_LINE)


def test_the_knowledge_line_is_not_a_gap():
    trailer = _trailer({"knowledge": USED_RECORD}, [DRAFTED, SKIPPED])
    assert NO_GAPS not in trailer and "Sections skipped" in trailer
    assert trailer.endswith(USED_LINE)


def test_no_section_sent_the_block_so_the_trailer_claims_no_guide():
    """VF-01: the run froze a block, but no section's trace records sending
    it (switched off before any section ran, or none was drafted)."""
    for sections in ([CLEAN], [CLEAN, SKIPPED], [SKIPPED], []):
        trailer = _trailer({"knowledge": USED_RECORD}, sections)
        assert "Knowledge base" not in trailer, sections
        assert trailer == _trailer({}, sections)


def test_the_trailer_names_only_the_guides_the_sections_were_sent():
    general = [USED_RECORD["guides"][0]]
    only_general = SimpleNamespace(**{**vars(CLEAN), "agent_trace": [_step(general)]})
    trailer = _trailer({"knowledge": USED_RECORD}, [only_general, CLEAN])
    assert "(General guide, version 3)." in trailer
    assert "Construction" not in trailer
    # a section traced before the steps named their guides sent the frozen block
    legacy = SimpleNamespace(**{**vars(CLEAN), "agent_trace": [_step(False)]})
    assert _trailer({"knowledge": USED_RECORD}, [legacy]).endswith(USED_LINE)


def test_the_run_record_claims_only_the_guides_its_sections_were_sent():
    """VF-01, the run record and so the run page: `used` and the guides only
    once a section's trace holds the step; `not_sent`, naming none, before."""
    from datetime import datetime

    def job(trace):
        j = SectionJob(section_code="financial_analysis", name="Financial Analysis",
                       order_no=1, status="complete", kind="initial", agent_trace=trace)
        j.updated_at = datetime(2026, 11, 9, 9, 0, 0)
        return j

    frozen = {k: v for k, v in USED_RECORD.items() if k != "text"}
    run = Run(id="r1", case_id="c1", template_key="t", created_by="analyst1",
              status="complete", master_versions={"knowledge": frozen})
    run.created_at = datetime(2026, 11, 9, 9, 0, 0)
    assert run.to_dict([job([_step()])])["master_versions"]["knowledge"] == frozen
    general = [USED_RECORD["guides"][0]]
    assert run.to_dict([job([_step(general)])])["master_versions"]["knowledge"] == \
        {**frozen, "guides": general}
    for jobs in ([], [job([])], [job([{"agent": "extraction", "tokens_in": 1}])]):
        assert run.to_dict(jobs)["master_versions"]["knowledge"] == \
            {**frozen, "status": "not_sent", "guides": []}
    # the stored record is what the run froze, whatever the record shows
    assert run.master_versions["knowledge"] == frozen
    # the other outcomes claim no guide, and are shown as they were recorded
    for status in ("empty", "unavailable", "off"):
        other = Run(id="r2", case_id="c1", template_key="t", created_by="analyst1",
                    status="complete", master_versions={"knowledge": {**frozen,
                                                                      "status": status}})
        other.created_at = datetime(2026, 11, 9, 9, 0, 0)
        assert other.to_dict([job([])])["master_versions"]["knowledge"]["status"] == status
    legacy = Run(id="r3", case_id="c1", template_key="t", created_by="analyst1",
                 status="complete", master_versions={"template": 2})
    legacy.created_at = datetime(2026, 11, 9, 9, 0, 0)
    assert legacy.to_dict([job([])])["master_versions"] == {"template": 2}


def test_the_trailer_says_when_the_knowledge_base_could_not_be_read():
    trailer = _trailer({"knowledge": {"status": "unavailable", "reason": "timeout",
                                      "text": "", "guides": []}})
    assert NO_GAPS in trailer
    assert trailer.endswith(UNAVAILABLE_LINE)


@pytest.mark.parametrize("resolution", [
    {"knowledge": {"status": "empty", "text": "", "guides": []}},
    {"knowledge": {"status": "off", "text": "", "guides": []}},
    {},
], ids=["empty", "off", "legacy"])
def test_no_line_for_an_empty_block_a_switched_off_one_or_a_legacy_run(resolution):
    trailer = _trailer(resolution)
    assert "Knowledge base" not in trailer
    assert trailer == _trailer({})


@pytest.mark.parametrize("line", [USED_LINE, UNAVAILABLE_LINE], ids=["used", "unavailable"])
def test_the_knowledge_lines_describe_the_credit_paper_not_the_platform(line):
    for word in ("agent", "offline", "stand-in", "model"):
        assert word not in line.lower(), word
    assert not _offending(line, PROVENANCE)
    assert not _offending(line, IDENTIFIERS)


# ---------------------------------------------------------------- the reader
def _gateway(monkeypatch, handler) -> dict:
    seen: dict = {}

    def client(settings, timeout=120.0):
        seen["timeout"] = timeout
        return httpx.Client(base_url="http://gateway.test", timeout=timeout,
                            transport=httpx.MockTransport(handler))

    monkeypatch.setattr(resolver, "gateway_client", client)
    return seen


def test_the_block_is_read_through_the_gateway_on_its_own_timeout(monkeypatch):
    assert REAL_FETCH is not None, "resolver.fetch_knowledge_block is missing"
    requests: list[httpx.Request] = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json=_block())

    seen = _gateway(monkeypatch, handler)
    body = REAL_FETCH(["metals", "transport"])

    assert body == _block()
    (request,) = requests
    assert request.method == "GET" and request.url.path == "/api/knowledge/block"
    assert request.url.params["sectors"] == "metals,transport"
    assert request.headers["authorization"].startswith("Bearer ")
    assert seen["timeout"] == resolver.settings.knowledge_block_timeout_seconds


def test_a_refused_block_read_raises_with_its_status(monkeypatch):
    assert REAL_FETCH is not None, "resolver.fetch_knowledge_block is missing"
    _gateway(monkeypatch, lambda request: httpx.Response(
        503, json={"error": {"code": "upstream_error", "message": "down"}}))

    with pytest.raises(ApiError) as raised:
        REAL_FETCH([])
    assert raised.value.status == 503
