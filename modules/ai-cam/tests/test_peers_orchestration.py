"""Portfolio peers on a run (ADR-0050): chosen once when the run is created and
frozen on it, then set after each Financial Analysis block by the platform once
the section's checks are done, with one model call for the commentary that
stands only when every figure in it is in the table.

Every cross-service call is a double (D-6). Every name here is invented.
"""
from __future__ import annotations

import copy
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.orchestration.main as orch
from cam.common import peers as P
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.models import Run, SectionJob
from tests.test_job_lease_heartbeat import no_run_left_running  # noqa: F401
from tests.test_orchestration import (KPI_SET, RESOLVED_TEMPLATE,  # noqa: F401
                                      _create_run, wired)
from tests.test_peers_pure import fa_block

FA = P.SECTION_CODE
BORROWER = "Acme Steel Ltd"          # the fixture case's borrower
DRAFT = fa_block()                   # what the drafting call writes for the FA block
# an audited year that ended inside the 24-month window on any day the suite runs
YEAR = date.today().year - 1
# true of the table the fixture prints: gross leverage 3.90x against a median of
# 3.40x, interest cover 3.10x against 3.40x (each comparison is now held to it)
MODEL_COMMENTARY = ("Gross leverage of 3.90x is above the peer median of 3.40x, while "
                    "interest cover of 3.10x is below the peer median of 3.40x.")
HEAD = f"**{P.HEADING}** — "


def _row(name: str, cam_id: str, *, case_id: str = "case-other", industry: str = "steel",
         sector: str = "", year: int = YEAR, signed: str = "2026-06-01T09:00:00",
         **figures) -> dict:
    """One candidate as the output service's route returns it."""
    base = {"revenue": "800.0", "ebitda_margin": "12.0", "gross_leverage": "3.50",
            "net_leverage": "3.00", "interest_cover": "3.40", "dscr": "1.40",
            "gearing": "1.6", "wc_days": "90"}
    return {"cam_id": cam_id, "case_id": case_id, "party_name": name,
            "party_key": P.party_key(name), "party_kind": "borrower",
            "industry_code": industry, "sector_code": sector, "basis": "consolidated",
            "column": f"FY{year % 100:02d} Audited", "fiscal_year": year,
            "figures": {**base, **figures}, "signed_at": signed}


PEERS = [_row("Gamma Test Metals PJSC", "cam-g", revenue="790.0", gross_leverage="3.20"),
         _row("Delta Test Alloys LLC", "cam-d", revenue="830.0", gross_leverage="2.90"),
         _row("Epsilon Test Rolling Co", "cam-e", revenue="760.0", gross_leverage="4.40"),
         _row("Zeta Test Wire LLC", "cam-z", revenue="900.0", gross_leverage="3.60")]
# never peers: this transaction's own memo, and a memo about this case's borrower
OWN = [_row("Eta Test Pipes LLC", "cam-own-case", case_id="case-1"),
       _row(BORROWER, "cam-borrower-before", case_id="case-older")]


def _template(*, enabled: bool | None = True, scope: str = "per_section",
              per_entity: bool = False) -> dict:
    """The fixture template with its Financial Analysis under the seed's code,
    and the switch as given (None leaves it out, as a template saved before it)."""
    tmpl = copy.deepcopy(RESOLVED_TEMPLATE)
    for section in tmpl["sections"]:
        if section["section_code"] == "financial_analysis":
            section["section_code"] = FA
            section["prompt"]["key"] = FA
            section["prompt"]["payload"]["section_code"] = FA
            # {{subject_name}} names the obligor a per-party block is about
            section["prompt"]["payload"]["prompt_text"] = (
                "Analyse {{subject_name}} with {{industry_kpis}}.")
            if per_entity:
                section["commentary"] = "per_entity"
                section["subject"] = "repayment_source"
    settings = {**tmpl["settings"], "consistency_scope": scope}
    if enabled is not None:
        settings["peer_benchmark_enabled"] = enabled
    tmpl["settings"] = settings
    return tmpl


@pytest.fixture
def peers(wired, monkeypatch):
    """The shared doubles, with a Financial Analysis that drafts a real table,
    a peers route answering with `state["rows"]` (or raising `state["error"]`)
    and a commentary call answering with `state["commentary"]`."""
    state = {"rows": PEERS + OWN, "error": None,
             "commentary": {"content": MODEL_COMMENTARY, "model": "m",
                            "usage": {"input_tokens": 30, "output_tokens": 20},
                            "untraceable_numbers": []},
             "redraft": None, "drafts": {}}
    asked: list[tuple[str, str]] = []
    commentary_calls: list[dict] = []

    def fetch(industry_code, sector_code):
        asked.append((industry_code, sector_code))
        if state["error"] is not None:
            raise state["error"]
        return copy.deepcopy([r for r in state["rows"]
                              if (industry_code and r["industry_code"] == industry_code)
                              or (sector_code and r["sector_code"] == sector_code)])

    def generate(payload):
        wired["genai"].append(payload)
        prompt = payload["layers"]["section_prompt"]
        if prompt == P.COMMENTARY_PROMPT:
            commentary_calls.append(payload)
            answer = state["commentary"]
            if isinstance(answer, BaseException):
                raise answer
            return copy.deepcopy(answer)
        if "Analyse " in prompt:
            if payload.get("feedback") and state["redraft"] is not None:
                content = state["redraft"]
            else:
                content = next((text for name, text in state["drafts"].items()
                                if f"Analyse {name} " in prompt), DRAFT)
        else:
            content = f"Draft for {prompt[:40]} — Rs. 4,210 Cr."
        return {"content": content, "model": "m",
                "usage": {"input_tokens": 100, "output_tokens": 50},
                "untraceable_numbers": []}

    monkeypatch.setattr(resolver, "fetch_peer_candidates", fetch, raising=False)
    monkeypatch.setattr(resolver, "genai_generate", generate)
    return {"state": state, "asked": asked, "commentary": commentary_calls, **wired}


def _use(monkeypatch, tmpl: dict) -> None:
    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_axes: tmpl)


def _run(c, headers) -> dict:
    r = _create_run(c, headers)
    assert r.status_code == 202, r.text
    return r.json()


def _jobs(run_id: str) -> dict[tuple[str, str], SectionJob]:
    with orch.SessionLocal() as db:
        rows = db.scalars(select(SectionJob).where(SectionJob.run_id == run_id)).all()
        for row in rows:
            db.expunge(row)
    return {(j.section_code, j.subject_name or ""): j for j in rows}


def _resolution(run_id: str) -> dict:
    with orch.SessionLocal() as db:
        return copy.deepcopy(db.get(Run, run_id).resolution)


def _memo_section(cams: list[dict], code: str) -> str:
    return next(s["content"] for s in cams[-1]["sections"] if s["section_code"] == code)


# ------------------------------------------------------------------- the switch
@pytest.mark.parametrize("enabled", [None, False])
def test_with_the_switch_off_nothing_is_read_frozen_or_added(peers, analyst_headers,
                                                            captured_audit, monkeypatch,
                                                            enabled):
    _use(monkeypatch, _template(enabled=enabled))
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
        worker.drain()
    assert "peers" not in _resolution(run["id"])
    assert peers["asked"] == [] and peers["commentary"] == []
    assert HEAD not in _memo_section(peers["cams"], FA)
    assert _memo_section(peers["cams"], FA).strip() == DRAFT.strip()
    assert "run.peers_selected" not in [e["action"] for e in captured_audit]
    trace = [t["agent"] for t in _jobs(run["id"])[(FA, "")].agent_trace]
    assert "peers" not in trace and "peers:commentary" not in trace


def test_a_template_without_the_financial_analysis_reads_no_peers(peers, analyst_headers,
                                                                 monkeypatch):
    tmpl = _template()
    tmpl["sections"] = [s for s in tmpl["sections"] if s["section_code"] != FA]
    _use(monkeypatch, tmpl)
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
    assert "peers" not in _resolution(run["id"]) and peers["asked"] == []


# --------------------------------------------------------------- run creation
def test_the_peers_are_chosen_once_and_frozen_on_the_run(peers, analyst_headers,
                                                        captured_audit, monkeypatch):
    _use(monkeypatch, _template())
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
    frozen = _resolution(run["id"])["peers"]
    assert frozen["as_of"] == orch.utcnow().date().isoformat()
    assert (frozen["window_months"], frozen["min_peers"], frozen["max_listed"]) == (
        P.WINDOW_MONTHS, P.MIN_PEERS, P.MAX_LISTED)
    assert "unavailable" not in frozen
    # one subject: a single obligor's block has no named subject
    assert list(frozen["subjects"]) == [""]
    subject = frozen["subjects"][""]
    assert subject["name"] == BORROWER and subject["industry_code"] == "steel"
    assert subject["level"] == "industry" and subject["eligible"] == 4
    # this case's own memo and the memo about its own borrower are never peers
    assert sorted(r["cam_id"] for r in subject["candidates"]) == [
        "cam-d", "cam-e", "cam-g", "cam-z"]
    assert peers["asked"] == [("steel", "")]   # read once, for the one industry

    event = next(e for e in captured_audit if e["action"] == "run.peers_selected")
    assert event["run_id"] == run["id"] and event["case_id"] == "case-1"
    detail = event["detail"]
    assert detail["unavailable"] is False
    assert detail["subjects"] == [{"subject_id": "", "level": "industry",
                                   "industry_code": "steel", "sector_code": "",
                                   "candidates": 4,
                                   "cam_ids": ["cam-d", "cam-e", "cam-g", "cam-z"]}]
    # counts and memo ids only: no borrower's name or figure is in the event
    flat = repr(detail)
    for row in PEERS:
        assert row["party_name"] not in flat
    assert "3.20" not in flat and "790.0" not in flat


def test_the_sector_is_used_when_the_industry_has_too_few(peers, analyst_headers,
                                                         monkeypatch):
    kpi = copy.deepcopy(KPI_SET)
    kpi["industry"].update(sector_code="metals", sector_name="Metals and Mining")
    monkeypatch.setattr(resolver, "fetch_kpi_set", lambda code: kpi)
    peers["state"]["rows"] = [
        _row("Gamma Test Metals PJSC", "cam-g", sector="metals"),
        _row("Delta Test Alloys LLC", "cam-d", sector="metals"),
        _row("Theta Test Aluminium LLC", "cam-t", industry="aluminium", sector="metals"),
        _row("Iota Test Copper PJSC", "cam-i", industry="copper", sector="metals")]
    _use(monkeypatch, _template())
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
        worker.drain()
    subject = _resolution(run["id"])["peers"]["subjects"][""]
    assert subject["level"] == "sector" and subject["eligible"] == 4
    assert peers["asked"] == [("steel", "metals")]
    block = _memo_section(peers["cams"], FA)
    assert ("the same industry (Metals and Mining), as fewer than 3 were in its sub-industry"
            in block)


def test_peers_that_cannot_be_read_never_hold_the_run_back(peers, analyst_headers,
                                                          captured_audit, monkeypatch):
    peers["state"]["error"] = RuntimeError("output service down")
    _use(monkeypatch, _template())
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
        worker.drain()
        status = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()["status"]
    assert status == "complete"
    frozen = _resolution(run["id"])["peers"]
    assert frozen["unavailable"] is True and frozen["error_type"] == "RuntimeError"
    assert frozen["subjects"] == {}
    event = next(e for e in captured_audit if e["action"] == "run.peers_selected")
    assert event["detail"]["unavailable"] is True and event["detail"]["subjects"] == []
    content = _memo_section(peers["cams"], FA)
    assert content.startswith(DRAFT.strip())
    assert content.endswith(HEAD + "Portfolio peers could not be read when this memo's run "
                                   "started, so no comparison is shown.")
    assert peers["commentary"] == []   # nothing to comment on


def test_too_few_peers_print_one_line_and_call_no_model(peers, analyst_headers, monkeypatch):
    peers["state"]["rows"] = PEERS[:2]
    _use(monkeypatch, _template())
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
        worker.drain()
    assert _resolution(run["id"])["peers"]["subjects"][""]["level"] == ""
    content = _memo_section(peers["cams"], FA)
    tail = content[content.index(HEAD):]
    assert tail.startswith(HEAD + "Fewer than 3 borrowers with a signed memo in "
                                  f"{BORROWER}'s sub-industry (Steel)")
    assert "|" not in tail and peers["commentary"] == []
    step = next(t for t in _jobs(run["id"])[(FA, "")].agent_trace if t["agent"] == "peers")
    assert step["status"] == "few_peers" and step["listed"] == 0


# ------------------------------------------------------------------ the block
def test_the_block_follows_the_draft_with_the_models_commentary(peers, analyst_headers,
                                                               monkeypatch):
    _use(monkeypatch, _template())
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
        worker.drain()
        fetched = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
    jobs = _jobs(run["id"])
    content = jobs[(FA, "")].content
    assert content.startswith(DRAFT.strip())
    block = content[len(DRAFT.strip()):]
    assert block.startswith("\n\n" + HEAD + f"{BORROWER} against 4 borrowers with a signed "
                                            "memo in the same sub-industry (Steel)")
    assert f"| {P.TABLE_HEAD} | FY |" in block
    lines = [ln for ln in block.splitlines() if ln.startswith("| ")]
    # header, the obligor, its four peers nearest in revenue, then the median
    assert lines[1].startswith(f"| {BORROWER} (this memo) |")
    assert lines[-1].startswith(f"| {P.MEDIAN_ROW} |")
    assert {ln.split("|")[1].strip() for ln in lines[2:-1]} == {r["party_name"] for r in PEERS}
    assert block.endswith("\n\n" + MODEL_COMMENTARY)
    assert content.count(HEAD) == 1

    # the memo handed to the output service carries it
    assert _memo_section(peers["cams"], FA) == content
    # and no other section has one
    assert HEAD not in jobs[("exec_summary", "")].content

    # the commentary call: the fixed instruction, the table its only source
    (call,) = peers["commentary"]
    assert call["layers"]["section_prompt"] == P.COMMENTARY_PROMPT
    assert call["layers"]["global_rules"] == "Never speculate."
    assert call["placeholders"] == {} and call["fixed_format"] is True
    (doc,) = call["grounding_docs"]
    assert doc["doctype_code"] == "portfolio_peers"
    assert f"| {P.TABLE_HEAD} |" in doc["text"] and "Where the obligor sits" in doc["text"]

    # the trace: one step without a model, one call with one
    trace = jobs[(FA, "")].agent_trace
    step = next(t for t in trace if t["agent"] == "peers")
    assert step["status"] == "compared" and step["level"] == "industry"
    assert step["listed"] == 4 and step["eligible"] == 4
    assert sorted(step["cam_ids"]) == ["cam-d", "cam-e", "cam-g", "cam-z"]
    assert step["tokens_in"] == 0 and step["token_method"] == "deterministic"
    said = next(t for t in trace if t["agent"] == "peers:commentary")
    assert said["kept"] is True and said["tokens_in"] == 30 and said["tokens_out"] == 20
    assert [t["agent"] for t in trace][-2:] == ["peers", "peers:commentary"]

    # the step that calls no model is not counted as an agent call; the commentary is
    steps = [t for j in jobs.values() for t in (j.agent_trace or [])]
    assert fetched["usage"]["agent_calls"] == sum(
        1 for t in steps if t["agent"] not in ("knowledge", "peers"))


@pytest.mark.parametrize("answer,error_type", [
    ({"content": MODEL_COMMENTARY, "offline": True, "untraceable_numbers": []}, None),
    ({"content": "Gross leverage of 5.10x is far above the median.",
      "untraceable_numbers": ["5.10x"]}, None),
    ({"content": "- Leverage is high.\n- Cover is fine.", "untraceable_numbers": []}, None),
    ({"content": "", "untraceable_numbers": []}, None),
    (RuntimeError("genai down"), "RuntimeError"),
])
def test_commentary_the_table_does_not_bear_out_is_replaced(peers, analyst_headers,
                                                           monkeypatch, answer, error_type):
    if isinstance(answer, dict):
        answer = {"model": "m", "usage": {"input_tokens": 3, "output_tokens": 2}, **answer}
    peers["state"]["commentary"] = answer
    _use(monkeypatch, _template())
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
        worker.drain()
    job = _jobs(run["id"])[(FA, "")]
    frozen = _resolution(run["id"])["peers"]["subjects"][""]
    built = P.build_block(BORROWER, DRAFT, frozen, as_of=orch.utcnow().date())
    assert job.content.endswith("\n\n" + built["fallback"])
    assert built["fallback"].startswith("Against the 4 portfolio peers listed")
    assert "5.10x" not in job.content and "- Leverage is high." not in job.content
    said = next(t for t in job.agent_trace if t["agent"] == "peers:commentary")
    assert said["kept"] is False
    assert said.get("error_type") == error_type


def test_a_block_without_an_audited_year_is_not_compared(peers, analyst_headers,
                                                         monkeypatch):
    unfilled = fa_block(header="| USD'M | FYxx Audited | FYxx Audited | FYxx Audited "
                               "| FYxx Forecast | FYxx Forecast |")
    peers["state"]["drafts"] = {BORROWER: unfilled}
    _use(monkeypatch, _template())
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
        worker.drain()
    content = _jobs(run["id"])[(FA, "")].content
    assert content.endswith(HEAD + f"{BORROWER}'s table above gives no audited year with "
                                   "figures, so it is not compared with portfolio peers.")
    assert peers["commentary"] == []


# --------------------------------------------------------------- reconcile
def _flag_fa_once(monkeypatch, seen: list[dict]) -> None:
    """A reconcile that flags the Financial Analysis, and records what it read."""
    def reconcile(payload):
        seen.append(copy.deepcopy(payload))
        out = [{"section_code": s["section_code"], "consistent": s["section_code"] != FA,
                "issues": ["revenue differs from the summary"] if s["section_code"] == FA
                else [], "guidance": "Align revenue." if s["section_code"] == FA else ""}
               for s in payload["sections"]]
        return {"sections": out, "parse_ok": True, "notes": "one conflict", "model": "m",
                "usage": {"input_tokens": 5, "output_tokens": 2}}
    monkeypatch.setattr(resolver, "genai_reconcile", reconcile)


def test_a_reconcile_redraft_gets_its_own_comparison(peers, analyst_headers, monkeypatch):
    seen: list[dict] = []
    _flag_fa_once(monkeypatch, seen)
    redraft = fa_block(rev="820.0", ebitda="117.0")
    peers["state"]["redraft"] = redraft
    _use(monkeypatch, _template(scope="post_generation"))
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
        worker.drain()
    job = _jobs(run["id"])[(FA, "")]
    # the re-draft, then ONE comparison built from it: the table shows its revenue
    assert job.content.startswith(redraft.strip())
    assert job.content.count(HEAD) == 1
    obligor = next(ln for ln in job.content.splitlines()
                   if ln.startswith(f"| {BORROWER} (this memo) |"))
    assert "| 820.0 |" in obligor
    assert job.checks["consistency"]["revisions"] == 1
    # the reconcile read each section's own text: other borrowers' figures are not
    # this memo's figures, and the comparison is not the drafter's to reconcile
    (read,) = seen
    fa_text = next(s["content"] for s in read["sections"] if s["section_code"] == FA)
    assert HEAD not in fa_text and fa_text.strip() == DRAFT.strip()
    # the second comparison is in the trace, marked as the reconcile's
    agents = [(t["agent"], t.get("trigger")) for t in job.agent_trace]
    assert agents[-3:] == [("summarisation:reconcile", "reconcile"),
                           ("peers", "reconcile"), ("peers:commentary", "reconcile")]
    assert len(peers["commentary"]) == 2
    assert _memo_section(peers["cams"], FA) == job.content


def test_a_reconcile_redraft_that_changes_nothing_leaves_the_block(peers, analyst_headers,
                                                                  monkeypatch):
    _flag_fa_once(monkeypatch, [])
    peers["state"]["redraft"] = DRAFT        # word for word what was drafted
    _use(monkeypatch, _template(scope="post_generation"))
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
        worker.drain()
    job = _jobs(run["id"])[(FA, "")]
    assert job.content.count(HEAD) == 1 and job.content.startswith(DRAFT.strip())
    assert job.checks["consistency"]["revisions"] == 0
    assert len(peers["commentary"]) == 1     # no second comparison was written
    assert [t["agent"] for t in job.agent_trace].count("peers") == 1


# ------------------------------------------------------------ several obligors
SHIPPER = "Kappa Test Shipping LLC"
TWO_OBLIGORS = {"id": "case-1", "borrower_name": BORROWER, "segment": "corporate",
                "relationship": "etb", "industry_code": "steel", "created_by": "analyst1",
                "status": "open",
                "parties": [{"id": "p-steel", "name": BORROWER, "kind": "borrower",
                             "is_primary": True, "industry_code": "steel"},
                            {"id": "p-ship", "name": SHIPPER, "kind": "borrower",
                             "is_primary": False, "industry_code": "shipping"}]}


def test_each_obligor_is_compared_with_its_own_industry(peers, analyst_headers,
                                                       monkeypatch):
    def kpi_set(code):
        names = {"steel": ("Steel", "metals", "Metals"),
                 "shipping": ("Shipping", "transport", "Transport")}.get(
                     code, (code.title(), "", ""))
        return {**KPI_SET, "industry": {"industry_code": code, "industry_name": names[0],
                                        "sector_code": names[1], "sector_name": names[2]}}

    monkeypatch.setattr(resolver, "fetch_case", lambda c: copy.deepcopy(TWO_OBLIGORS))
    monkeypatch.setattr(resolver, "fetch_kpi_set", kpi_set)
    ships = [_row(f"{n} Test Tankers LLC", f"cam-s{i}", industry="shipping",
                  sector="transport", revenue=str(400 + 10 * i))
             for i, n in enumerate(("Lambda", "Mu", "Nu"))]
    # the shipper's own earlier memo: one of this case's parties, so never a peer
    ships.append(_row(SHIPPER, "cam-shipper-before", industry="shipping",
                      sector="transport", case_id="case-older"))
    peers["state"]["rows"] = PEERS + ships
    ship_draft = fa_block(rev="410.0", ebitda="61.5")
    peers["state"]["drafts"] = {SHIPPER: ship_draft}
    _use(monkeypatch, _template(per_entity=True))
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
        worker.drain()

    frozen = _resolution(run["id"])["peers"]["subjects"]
    assert set(frozen) == {"p-steel", "p-ship"}
    assert sorted(r["cam_id"] for r in frozen["p-steel"]["candidates"]) == [
        "cam-d", "cam-e", "cam-g", "cam-z"]
    assert sorted(r["cam_id"] for r in frozen["p-ship"]["candidates"]) == [
        "cam-s0", "cam-s1", "cam-s2"]
    assert sorted(peers["asked"]) == [("shipping", "transport"), ("steel", "metals")]

    jobs = _jobs(run["id"])
    steel, ship = jobs[(FA, BORROWER)].content, jobs[(FA, SHIPPER)].content
    assert "Gamma Test Metals PJSC" in steel and "Lambda Test Tankers LLC" not in steel
    assert "Lambda Test Tankers LLC" in ship and "Gamma Test Metals PJSC" not in ship
    assert ship.startswith(ship_draft.strip())

    # one memo section, each party's block under its heading with its own comparison
    merged = _memo_section(peers["cams"], FA)
    assert merged.count(HEAD) == 2
    assert f"### {BORROWER}\n\n" in merged and f"### {SHIPPER}\n\n" in merged
    # ...and taking the comparisons out leaves each party's draft under its heading
    assert P.without_blocks(merged) == (f"### {BORROWER}\n\n{DRAFT.strip()}\n\n"
                                        f"### {SHIPPER}\n\n{ship_draft.strip()}")


# ------------------------------------------------------------------ the setting
import cam.services.master_config.main as mc  # noqa: E402
from cam.services.master_config.models import DEFAULT_SETTINGS, Setting  # noqa: E402
from tests.conftest import make_user_headers  # noqa: E402

SWITCH = "peer_benchmark_enabled"
BUSINESS_ADMIN = make_user_headers("peer-admin", ["business_admin"])
ANALYST = make_user_headers("peer-analyst", ["analyst"])


@pytest.fixture
def settings_client():
    def forget():
        with mc.SessionLocal() as db:
            row = db.get(Setting, SWITCH)
            if row is not None:
                db.delete(row)
                db.commit()

    with TestClient(mc.app) as client:      # its startup makes the tables
        forget()
        yield client
        forget()


def test_the_switch_ships_on(settings_client):
    """On by the owner's decision (D-22): with no row saved, the settings say on,
    and so does every template a run resolves."""
    assert DEFAULT_SETTINGS[SWITCH] is True
    assert settings_client.get("/api/masters/settings",
                               headers=BUSINESS_ADMIN).json()[SWITCH] is True


@pytest.mark.parametrize("value", ["yes", 1, "true"])
def test_the_switch_takes_only_a_real_true_or_false(settings_client, value):
    r = settings_client.put("/api/masters/settings", json={SWITCH: value},
                            headers=BUSINESS_ADMIN)
    assert r.status_code == 422, r.text
    assert settings_client.get("/api/masters/settings",
                               headers=BUSINESS_ADMIN).json()[SWITCH] is True


def test_a_business_admin_turns_it_off_and_on_and_each_change_is_recorded(settings_client,
                                                                         captured_audit):
    assert settings_client.put("/api/masters/settings", json={SWITCH: False},
                               headers=ANALYST).status_code == 403
    r = settings_client.put("/api/masters/settings", json={SWITCH: False},
                            headers=BUSINESS_ADMIN)
    assert r.status_code == 200, r.text
    assert r.json()[SWITCH] is False
    assert settings_client.get("/api/masters/settings",
                               headers=BUSINESS_ADMIN).json()[SWITCH] is False
    r = settings_client.put("/api/masters/settings", json={SWITCH: True},
                            headers=BUSINESS_ADMIN)
    assert r.status_code == 200 and r.json()[SWITCH] is True
    updated = [e for e in captured_audit if e["action"] == "settings.updated"]
    assert [e["detail"]["after"] for e in updated[-2:]] == [{SWITCH: False}, {SWITCH: True}]
    assert {e["actor"] for e in updated[-2:]} == {"peer-admin"}


def test_a_run_started_with_the_switch_off_reads_no_peers(peers, analyst_headers,
                                                          monkeypatch):
    """Turned off, a run reads, freezes and adds nothing; the setting a run was
    started with decides, as before."""
    _use(monkeypatch, _template(enabled=False))
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
        worker.drain()
    assert "peers" not in _resolution(run["id"])
    assert peers["asked"] == [] and peers["commentary"] == []
    assert HEAD not in _memo_section(peers["cams"], FA)


# ------------------------------------------------- the gateway takes the request
def test_the_commentary_request_is_one_the_model_gateway_accepts(peers, analyst_headers,
                                                                monkeypatch):
    """The stand-in model above takes any payload; the gateway does not. The
    request the worker built is sent to the real route, with its offline model:
    accepted, its figures checked against the table, and marked offline, which
    is why the platform's own sentences stand in on a run with no model."""
    import cam.services.genai.main as genai
    from tests.conftest import make_service_headers
    _use(monkeypatch, _template())
    with TestClient(orch.app) as c:
        _run(c, analyst_headers)
        worker.drain()
    (sent,) = peers["commentary"]
    with TestClient(genai.app) as g:
        r = g.post("/api/genai/generate", json=sent,
                   headers=make_service_headers("orchestration"))
    assert r.status_code == 200, r.text
    reply = r.json()
    assert reply["offline"] is True and isinstance(reply["untraceable_numbers"], list)
    assert P.commentary_ok(reply["content"], offline=bool(reply.get("offline")),
                           untraceable=reply["untraceable_numbers"]) is False


def test_a_fault_in_the_comparison_never_costs_the_section(peers, analyst_headers,
                                                          monkeypatch):
    """The comparison is the platform's addition to a block the bank's prompt
    drafted. If building it fails, the block stands as drafted, the section
    completes, and the trace says the comparison failed and why (codes only)."""
    def broken(*_a, **_k):
        raise ValueError("unexpected table")

    monkeypatch.setattr(P, "build_block", broken)
    _use(monkeypatch, _template())
    with TestClient(orch.app) as c:
        run = _run(c, analyst_headers)
        worker.drain()
        status = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()["status"]
    assert status == "complete"
    job = _jobs(run["id"])[(FA, "")]
    assert job.status == "complete" and job.content.strip() == DRAFT.strip()
    step = next(t for t in job.agent_trace if t["agent"] == "peers")
    assert step["status"] == "failed" and step["error_type"] == "ValueError"
    assert "unexpected table" not in repr(step)
    assert peers["commentary"] == []
