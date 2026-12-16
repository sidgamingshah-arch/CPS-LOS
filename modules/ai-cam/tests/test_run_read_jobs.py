"""The run read lists every job of the run (ADR-0045).

`sections` is one row per section: the latest job per party, regrouped under
one code, naming no job. So a section drafted for two parties is one row, a
regeneration hides the draft it replaced, and the reconcile job shows nowhere.
The run's audit check names what it finds by job id, and a reader holding only
the rows could not say which party's block, or which of two drafts, an item is
about. `jobs` lists each job once, by id, with what the run page names it by,
and nothing the job drafted, found or failed with.
"""
from __future__ import annotations

import copy
import json
import pathlib
import re
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.orchestration.main as orch
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.models import Run, SectionJob
from tests.test_deviation_agent import _with_policy
from tests.test_job_lease_heartbeat import no_run_left_running  # noqa: F401
from tests.test_orchestration import CASE, RESOLVED_TEMPLATE, _create_run, wired  # noqa: F401

ROOT = pathlib.Path(__file__).resolve().parents[1]
TYPES = ROOT / "frontend" / "src" / "api" / "types.ts"

# What an entry says about its job: the SPA's `RunJob`, and nothing more.
KEYS = {"id", "section_code", "name", "kind", "status", "subject_name"}

# The run read's other keys, which stay exactly as they were.
RUN_KEYS = {"id", "case_id", "template_key", "status", "cam_id", "created_by", "created_at",
            "correlation_id", "applied_preferences", "master_versions", "model_identity",
            "gaps", "presentation_currency", "exchange_rates", "started_at", "finished_at",
            "queued_ms", "elapsed_ms", "usage", "sections"}

T0 = datetime(2026, 11, 6, 9, 0, 0)


def _job(job_id: str, code: str, *, order_no: int, kind: str = "initial", party: str = "",
         status: str = "complete", at: datetime = T0, **values) -> SectionJob:
    job = SectionJob(id=job_id, run_id="r1", section_code=code,
                     name=code.strip("_").replace("_", " ").title(), order_no=order_no,
                     kind=kind, status=status, subject_id=party.lower().replace(" ", "-"),
                     subject_name=party, **values)
    job.updated_at = at
    return job


def _run() -> Run:
    run = Run(id="r1", case_id="c1", template_key="t", status="complete", created_by="analyst1")
    run.created_at = T0
    return run


def _db_jobs(run_id: str) -> list[SectionJob]:
    with orch.SessionLocal() as db:
        return list(db.scalars(select(SectionJob).where(SectionJob.run_id == run_id)).all())


def _two_parties(monkeypatch) -> None:
    """The financial analysis is drafted once per borrower."""
    template = copy.deepcopy(RESOLVED_TEMPLATE)
    next(s for s in template["sections"] if s["section_code"] == "financial_analysis").update(
        subject="repayment_source", commentary="per_entity")
    two_obligors = {**CASE, "parties": [
        {"id": "b1", "name": "Acme Steel Ltd", "kind": "borrower"},
        {"id": "b2", "name": "Acme Steel Trading LLC", "kind": "borrower"}]}
    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_axes: template)
    monkeypatch.setattr(resolver, "fetch_case", lambda c: two_obligors)


def _every_phase(monkeypatch) -> None:
    """A template that makes the policy job and reconciles once drafting is done,
    on a case with a checklist, so the worker adds the deviation job too."""
    template = copy.deepcopy(RESOLVED_TEMPLATE)
    template["settings"] = {"tagging_confidence_threshold": 0.55,
                            "consistency_scope": "post_generation"}
    template["sections"].append(
        {"order": 4, "section_code": worker.POLICY_SECTION_CODE, "mandatory": True,
         "include_if_doctype": None, "length_guidance": "", "fixed_format": True,
         "prompt": {"key": worker.POLICY_SECTION_CODE, "version": 1, "payload": {
             "section_code": worker.POLICY_SECTION_CODE, "section_name": "Policy Exceptions",
             "prompt_text": "", "source_doc_types": [], "uses_industry_kpis": False}}})
    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_axes: template)
    _with_policy(monkeypatch)
    monkeypatch.setattr(resolver, "genai_deviations", lambda payload: {
        "findings": [{"ref": "policy:generic:kyc", "status": "compliant", "observed": "",
                      "rationale": "pack on file"}],
        "notes": "1 assessed", "model": "mock", "usage": {}})


# ------------------------------------------------------------ every job, by id
def test_a_section_drafted_for_two_parties_lists_each_partys_job_under_its_one_row(
        wired, analyst_headers, monkeypatch):
    """The audit check tells the two blocks apart by job id, and the row names
    neither. Creating the run, listing runs and reading the run each say which
    job is which party's."""
    _two_parties(monkeypatch)
    with TestClient(orch.app) as c:
        created = _create_run(c, analyst_headers).json()
        worker.drain()
        read = c.get(f"/api/runs/{created['id']}", headers=analyst_headers).json()
        (listed,) = [r for r in c.get("/api/runs", headers=analyst_headers).json()
                     if r["id"] == created["id"]]
    jobs = _db_jobs(created["id"])
    by_party = {j.subject_name: j.id for j in jobs if j.section_code == "financial_analysis"}
    assert len(by_party) == 2
    for body, status in ((created, "queued"), (read, "complete"), (listed, "complete")):
        mine = [j for j in body["jobs"] if j["section_code"] == "financial_analysis"]
        assert [(j["subject_name"], j["id"], j["kind"], j["status"]) for j in mine] == [
            ("Acme Steel Ltd", by_party["Acme Steel Ltd"], "initial", status),
            ("Acme Steel Trading LLC", by_party["Acme Steel Trading LLC"], "initial", status)]
        # ...while the rows still show the section once, naming both parties
        (row,) = [s for s in body["sections"] if s["section_code"] == "financial_analysis"]
        assert sorted(row["subjects"]) == ["Acme Steel Ltd", "Acme Steel Trading LLC"]
        # every job of the run once, the skipped section's among them
        assert sorted(j["id"] for j in body["jobs"]) == sorted(j.id for j in jobs)
        assert ("project_review", "skipped") in [(j["section_code"], j["status"])
                                                 for j in body["jobs"]]


def test_a_regenerated_section_lists_the_draft_it_replaced_and_the_regeneration(
        wired, analyst_headers):
    """The row shows the regeneration alone, as it always has; `jobs` keeps the
    draft it superseded, which the trail still has events for."""
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        assert c.post(f"/api/runs/{run['id']}/sections/financial_analysis/regenerate",
                      headers=analyst_headers).status_code == 202
        worker.drain()
        body = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
    ids = {j.kind: j.id for j in _db_jobs(run["id"]) if j.section_code == "financial_analysis"}
    mine = [j for j in body["jobs"] if j["section_code"] == "financial_analysis"]
    assert [(j["id"], j["kind"], j["status"]) for j in mine] == [
        (ids["initial"], "initial", "complete"), (ids["regeneration"], "regeneration", "complete")]
    (row,) = [s for s in body["sections"] if s["section_code"] == "financial_analysis"]
    assert row["kind"] == "regeneration"


def test_the_reconcile_job_is_listed_without_a_row_and_so_are_policy_and_deviation_jobs(
        wired, analyst_headers, monkeypatch):
    _every_phase(monkeypatch)
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        body = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
    assert [(j["section_code"], j["kind"], j["status"]) for j in body["jobs"]] == [
        ("exec_summary", "initial", "complete"),
        ("financial_analysis", "initial", "complete"),
        ("project_review", "initial", "skipped"),
        (worker.POLICY_SECTION_CODE, "policy", "complete"),
        (worker.DEVIATION_SECTION_CODE, "deviation", "complete"),
        ("_reconcile", "reconcile", "complete"),
    ]
    assert sorted(j["id"] for j in body["jobs"]) == sorted(j.id for j in _db_jobs(run["id"]))
    # the reconcile job is no section of the memo, so it has no row: its entry
    # is the only place the run read names it
    assert "_reconcile" not in [s["section_code"] for s in body["sections"]]
    reconcile = body["jobs"][-1]
    assert (reconcile["name"], reconcile["subject_name"]) == ("Cross-section consistency", "")


# ------------------------------------------------------------ what an entry says
def test_an_entry_names_its_job_and_carries_nothing_the_job_drafted_or_failed_with():
    secret = "the endpoint said: never repeat this sentence"
    failed = _job("j-1", "financial_analysis", order_no=2, status="failed", error=secret,
                  content="Revenue rose to Rs. 4,210 Cr.", facts=[{"item": "Revenue"}],
                  checks={"structure": {"passed": False}}, citations=[{"kind": "quoted"}],
                  agent_trace=[{"agent": "summarisation", "tokens_in": 100}])
    party = _job("j-2", "financial_analysis", order_no=2, party="Acme Steel Ltd")
    alone = _job("j-3", "exec_summary", order_no=1)
    body = _run().to_dict([failed, party, alone])
    assert [set(j) for j in body["jobs"]] == [KEYS, KEYS, KEYS]
    assert body["jobs"] == [
        {"id": "j-3", "section_code": "exec_summary", "name": "Exec Summary",
         "kind": "initial", "status": "complete", "subject_name": ""},
        {"id": "j-1", "section_code": "financial_analysis", "name": "Financial Analysis",
         "kind": "initial", "status": "failed", "subject_name": ""},
        {"id": "j-2", "section_code": "financial_analysis", "name": "Financial Analysis",
         "kind": "initial", "status": "complete", "subject_name": "Acme Steel Ltd"},
    ]
    # the error text stays where it was, on the section's row, and nowhere here
    assert secret not in json.dumps(body["jobs"])


def test_the_jobs_are_listed_in_one_order_whatever_order_they_are_read_in():
    """By the section's place in the memo, then the party, the initial draft
    before anything that followed it, then when each last changed, and the id
    where nothing else tells two jobs apart."""
    jobs = [
        _job("j-1", "exec_summary", order_no=1),
        # the initial draft first, though its regenerations changed before it did
        _job("j-2", "financial_analysis", order_no=2, party="Acme Steel Ltd",
             at=T0 + timedelta(minutes=9)),
        _job("j-3", "financial_analysis", order_no=2, kind="regeneration",
             party="Acme Steel Ltd", at=T0 + timedelta(minutes=2)),
        # regenerations of one block, by when each last changed, then by id
        _job("j-4", "financial_analysis", order_no=2, kind="regeneration",
             party="Acme Steel Ltd", at=T0 + timedelta(minutes=5)),
        _job("j-5", "financial_analysis", order_no=2, kind="regeneration",
             party="Acme Steel Ltd", at=T0 + timedelta(minutes=5)),
        # the party before the kind or the time
        _job("j-6", "financial_analysis", order_no=2, party="Acme Steel Trading LLC",
             at=T0 - timedelta(minutes=1)),
        _job("j-7", worker.POLICY_SECTION_CODE, order_no=3, kind="policy"),
        _job("j-8", worker.DEVIATION_SECTION_CODE, order_no=9997, kind="deviation"),
        _job("j-9", "_reconcile", order_no=9998, kind="reconcile"),
    ]
    expected = [f"j-{n}" for n in range(1, 10)]
    for given in (jobs, jobs[::-1], jobs[5:] + jobs[:5]):
        assert [j["id"] for j in _run().to_dict(given)["jobs"]] == expected


def test_the_rows_and_every_other_key_of_the_run_read_are_as_they_were():
    jobs = [_job("j-1", "financial_analysis", order_no=2, party="Acme Steel Ltd"),
            _job("j-2", "financial_analysis", order_no=2, party="Acme Steel Trading LLC",
                 status="running", at=T0 + timedelta(minutes=1)),
            _job("j-3", "_reconcile", order_no=9998, kind="reconcile", status="queued")]
    body = _run().to_dict(jobs)
    assert set(body) == RUN_KEYS | {"jobs"}
    # one row for the section, its least advanced party's status, no reconcile row
    (row,) = body["sections"]
    assert (row["section_code"], row["status"], row["subjects"]) == (
        "financial_analysis", "running", ["Acme Steel Ltd", "Acme Steel Trading LLC"])
    assert body["usage"]["section_jobs"] == 3
    assert [j["id"] for j in body["jobs"]] == ["j-1", "j-2", "j-3"]


# ------------------------------------------------------------ the SPA's half
def _ts_interface(name: str) -> str:
    """A TS interface's body in types.ts, comments removed."""
    m = re.search(rf"export interface {name} \{{(.*?)\n\}}", TYPES.read_text(), re.S)
    assert m, f"interface {name} not found in types.ts"
    return re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", m.group(1), flags=re.S))


def test_the_spa_reads_each_job_by_the_keys_the_run_read_sends():
    """The run page names an audit item by the entry `jobs` has for its job id,
    through `RunJob`. A key renamed on either side would leave every item named
    by its section alone, with nothing failing to say so."""
    fields = re.findall(r"^\s*(\w+)(\??):", _ts_interface("RunJob"), re.M)
    sent = _run().to_dict([_job("j-1", "financial_analysis", order_no=2)])["jobs"][0]
    assert sorted(name for name, _ in fields) == sorted(sent) == sorted(KEYS)
    # the run read sends every key of every entry, so none is optional
    assert [name for name, optional in fields if optional] == []
    # ...but a server older than the list sends none at all
    assert re.search(r"^\s*jobs\?: RunJob\[\];", _ts_interface("Run"), re.M)
