"""The industry library's HTTP surface, and the chain from a fetched report to
the memo section that reads it.

THE JOIN. A library table that says a report was filed proves nothing about
the memo. So the report is filed here through the REAL document service — the
route a service token posts to, the VAF pipeline, the tag — read back from the
case as the orchestration service reads it, and followed into the shipped
configuration's own resolution of `p2_business_assessment`: the section's
grounding documents, computed by the functions a run is built with, must
include it.

The routes run against the engine inline over tests/industry_harness.py's fake
web; the service's calls to the document service and the master are
monkeypatched where the JOIN does not need the real ones.
"""
from __future__ import annotations

import io
import json
import pathlib

import pytest
from fastapi.testclient import TestClient

from cam.common.errors import ApiError
from cam.services.retrieval import main
from tests.conftest import make_service_headers, make_user_headers
from tests.industry_harness import STEEL, IndustryHarness
from tests.retrieval_harness import CONTACT

OWNER, OTHER = "ind-svc-owner", "ind-svc-other"
ANALYST = make_user_headers(OWNER, ["analyst"])
OTHER_ANALYST = make_user_headers(OTHER, ["analyst"])
REVIEWER = make_user_headers("ind-svc-reviewer", ["reviewer"])
AUDITOR = make_user_headers("ind-svc-auditor", ["auditor"])
ADMIN = make_user_headers("ind-svc-admin", ["business_admin"])
ROOT = pathlib.Path(__file__).resolve().parents[1]
CASES = {"case-ind-own": OWNER, "case-ind-other": OTHER, "case-ind-noindustry": OWNER}
FERRUM = "ferrum-research.example"


def _forget_the_library() -> None:
    """The service database is the session's, shared with every other route
    test. The library is shared across cases by design, so a report another
    test left in it would be filed here instead of fetched: each test starts
    from an empty library."""
    from sqlalchemy import delete

    from cam.services.retrieval.models import (BarrierRecord, IndustryLookup, LibraryEntry,
                                               LibraryLink, PaywallRecord, Receipt)
    with main.SessionLocal() as db:
        for model in (IndustryLookup, LibraryEntry, LibraryLink, PaywallRecord):
            db.execute(delete(model))
        db.execute(delete(Receipt).where(Receipt.route == "industry_library"))
        db.execute(delete(BarrierRecord).where(BarrierRecord.entity_key.like("industry:%")))
        db.commit()


@pytest.fixture
def svc(tmp_path, monkeypatch):
    main.startup()
    _forget_the_library()
    h = IndustryHarness(tmp_path, monkeypatch, demo=True, sessions=main.SessionLocal)
    monkeypatch.setattr(main, "COLLABORATORS", h.collaborators)
    monkeypatch.setattr(main.settings, "retrieval_run_inline", True)
    monkeypatch.setattr(main.settings, "retrieval_contact", CONTACT)
    monkeypatch.setattr(main.settings, "retrieval_demo_clear_all", True)
    monkeypatch.setattr(main.settings, "data_dir", h.settings.data_dir)

    def fetch_case(case_id):
        if case_id not in CASES:
            raise ApiError.not_found("case")
        return {"id": case_id, "created_by": CASES[case_id], "parties": [],
                "industry_code": "" if case_id.endswith("noindustry") else "steel",
                "exposure_countries": ["ae", "sa"]}
    monkeypatch.setattr(main.resolver, "fetch_case", fetch_case)
    monkeypatch.setattr(main.resolver, "fetch_industry",
                        lambda code: dict(STEEL) if code == "steel" else None)
    with TestClient(main.app) as client:
        client.h = h
        yield client


def _publish(h: IndustryHarness, **kw):
    ferrum = h.publisher(FERRUM, **kw).publish()
    h.industry_results = [ferrum.landing]
    return ferrum


def _start(client, case_id="case-ind-own", headers=ANALYST, **body):
    return client.post("/api/retrieval/industry-lookups", json={"case_id": case_id, **body},
                       headers=headers)


# ================================================================ the lookup routes

def test_an_analyst_asks_for_their_cases_industry_reports(svc, captured_audit):
    _publish(svc.h)
    r = _start(svc)
    assert r.status_code == 202, r.text
    lookup = r.json()
    assert lookup["status"] == "partial" and lookup["fetched"] == 1
    # the case's industry, named from the master; its first country of exposure
    assert (lookup["industry_code"], lookup["industry_name"], lookup["country"]) == \
        ("steel", "Steel and Metals", "AE")
    assert lookup["requested_by"] == OWNER
    assert set(lookup) >= {"id", "case_id", "industry_code", "industry_name", "country",
                           "requested_by", "created_at", "finished_at", "status",
                           "from_library", "fetched", "filed", "skipped", "notes"}
    assert set(lookup["filed"][0]) == {"library_entry_id", "document_id", "title",
                                       "publisher_host", "period", "licence_notes",
                                       "receipt_id"}
    requested = [e for e in captured_audit if e["action"] == "retrieval.industry_lookup"]
    assert requested and requested[0]["case_id"] == "case-ind-own"
    assert requested[0]["actor"] == OWNER and requested[0]["detail"]["phase"] == "requested"
    engine_events = [e["action"] for e in svc.h.audit]
    assert engine_events == ["retrieval.industry_report_filed", "retrieval.industry_lookup"]
    filed = svc.h.audit[0]
    assert filed["case_id"] == "case-ind-own" and filed["principal"].username == OWNER
    assert filed["detail"]["document_id"] == lookup["filed"][0]["document_id"]


def test_the_country_and_industry_given_override_the_cases(svc):
    _publish(svc.h)
    lookup = _start(svc, country="sa", industry_code="steel").json()
    assert lookup["country"] == "SA"
    # one report found by the first search, so the second, the market in the
    # country given, is asked too
    assert any("market report Saudi Arabia" in q for q in svc.h.queries), svc.h.queries


@pytest.mark.parametrize("headers, status", [
    (OTHER_ANALYST, 403), (ADMIN, 403), (AUDITOR, 403)])
def test_who_may_not_ask_for_industry_reports(svc, headers, status):
    assert _start(svc, headers=headers).status_code == status
    assert svc.h.fetchers == []


@pytest.mark.parametrize("body, status, fragment", [
    ({"case_id": "case-ind-missing"}, 404, None),
    ({"case_id": "case-ind-noindustry"}, 422, "no industry"),
    ({"industry_code": "not_an_industry"}, 422, "not a published industry"),
    ({"max_reports": 0}, 422, None),
    ({"country": "Emirate"}, 422, "two-letter"),
    ({"case_id": "../../api/audit/events"}, 422, None),
])
def test_an_industry_request_is_validated_before_anything_runs(svc, body, status, fragment):
    payload = {"case_id": "case-ind-own", **body}
    r = svc.post("/api/retrieval/industry-lookups", json=payload, headers=ANALYST)
    assert r.status_code == status, r.text
    if fragment:
        assert fragment in r.text
    assert svc.h.fetchers == [] and svc.h.web.sent == []


def test_an_unreadable_industry_master_refuses_rather_than_searching_a_slug(svc, monkeypatch):
    def down(code):
        raise RuntimeError("masters unreachable")
    monkeypatch.setattr(main.resolver, "fetch_industry", down)
    r = _start(svc)
    assert r.status_code == 502 and "industry master" in r.text
    assert svc.h.web.sent == []


def test_industry_lookups_are_scoped_to_the_case_owner(svc):
    _publish(svc.h)
    mine = _start(svc).json()
    theirs = _start(svc, case_id="case-ind-other", headers=OTHER_ANALYST).json()
    listed = {i["id"] for i in svc.get("/api/retrieval/industry-lookups",
                                       headers=ANALYST).json()["items"]}
    assert mine["id"] in listed and theirs["id"] not in listed
    by_case = svc.get("/api/retrieval/industry-lookups?case_id=case-ind-own",
                      headers=ANALYST).json()["items"]
    assert [i["id"] for i in by_case] == [mine["id"]]
    assert svc.get(f"/api/retrieval/industry-lookups/{theirs['id']}",
                   headers=ANALYST).status_code == 403
    assert svc.get("/api/retrieval/industry-lookups?case_id=case-ind-other",
                   headers=ANALYST).status_code == 403
    for reader in (REVIEWER, AUDITOR):
        everything = {i["id"] for i in svc.get("/api/retrieval/industry-lookups",
                                               headers=reader).json()["items"]}
        assert {mine["id"], theirs["id"]} <= everything
    assert svc.get("/api/retrieval/industry-lookups", headers=ADMIN).status_code == 403
    assert svc.get("/api/retrieval/industry-lookups/nope", headers=REVIEWER).status_code == 404


# ================================================================ the library routes

def test_the_library_is_listed_with_its_filters_and_how_many_cases_hold_each(svc):
    _publish(svc.h)
    _start(svc)
    _start(svc, case_id="case-ind-other", headers=OTHER_ANALYST)
    for headers in (ANALYST, REVIEWER, AUDITOR):
        r = svc.get("/api/retrieval/library?industry_code=steel", headers=headers)
        assert r.status_code == 200, (headers, r.text)
    [entry] = svc.get("/api/retrieval/library?industry_code=steel&country=AE&status=active",
                      headers=ANALYST).json()["items"]
    assert entry["cases_filed"] == 2 and entry["publisher_host"] == FERRUM
    assert svc.get("/api/retrieval/library?industry_code=cement",
                   headers=ANALYST).json()["items"] == []
    assert svc.get("/api/retrieval/library?status=retired", headers=ANALYST).json()["items"] == []
    assert svc.get("/api/retrieval/library?status=gone", headers=ANALYST).status_code == 422
    assert svc.get("/api/retrieval/library", headers=ADMIN).status_code == 403


def test_a_reviewer_retires_a_report_and_no_new_case_is_filed_it(svc, captured_audit):
    ferrum = _publish(svc.h)
    _start(svc)
    [entry] = svc.get("/api/retrieval/library", headers=REVIEWER).json()["items"]
    path = f"/api/retrieval/library/{entry['id']}/retire"
    assert svc.post(path, json={"note": "a paid study"}, headers=ANALYST).status_code == 403
    assert svc.post(path, json={"note": "  "}, headers=REVIEWER).status_code == 422
    r = svc.post(path, json={"note": "the publisher withdrew this edition"}, headers=REVIEWER)
    assert r.status_code == 200, r.text
    retired = r.json()
    assert retired["status"] == "retired" and retired["note"] == \
        "the publisher withdrew this edition"
    assert svc.post(path, json={"note": "again"}, headers=REVIEWER).status_code == 409
    [event] = [e for e in captured_audit
               if e["action"] == "settings.retrieval_library_entry_retired"]
    assert event["case_id"] is None and event["entity_id"] == entry["id"]
    assert event["detail"]["previous_status"] == "active"

    # the case that holds it keeps its copy; a new case is not filed it, and a
    # search that finds it again does not put it back or download it
    before = svc.h.web.count(ferrum.report)
    later = _start(svc, case_id="case-ind-other", headers=OTHER_ANALYST).json()
    assert later["filed"] == [] and [s["reason_code"] for s in later["skipped"]] == ["retired"]
    assert svc.h.web.count(ferrum.report) == before
    assert svc.h.filed_into("case-ind-other") == []


# ================================================================ receipts

def test_the_receipt_route_serves_an_industry_receipt_to_each_case_it_reached(svc):
    """A later case's copy rests on the download that brought the report into
    the library. Its analyst opens that receipt — and is not shown the other
    case, lookup or document it was written for."""
    _publish(svc.h)
    a = _start(svc).json()
    b = _start(svc, case_id="case-ind-other", headers=OTHER_ANALYST).json()
    receipt_id = a["filed"][0]["receipt_id"]
    assert b["filed"][0]["receipt_id"] == receipt_id

    own = svc.get(f"/api/retrieval/receipts/{receipt_id}", headers=ANALYST).json()
    assert own["route"] == "industry_library" and own["case_id"] == "case-ind-own"
    assert own["publisher_host"] == FERRUM and own["document_id"] == a["filed"][0]["document_id"]

    seen = svc.get(f"/api/retrieval/receipts/{receipt_id}", headers=OTHER_ANALYST)
    assert seen.status_code == 200, seen.text
    seen = seen.json()
    assert (seen["case_id"], seen["lookup_id"], seen["document_id"]) == (None, None, None)
    assert seen["source_url"] == own["source_url"] and seen["terms_text"] == own["terms_text"]

    # reached from the case's own copy, as the case card reaches a receipt
    by_doc = svc.get(f"/api/retrieval/receipts?document_id={b['filed'][0]['document_id']}",
                     headers=OTHER_ANALYST).json()["items"]
    assert [r["id"] for r in by_doc] == [receipt_id]
    assert svc.get(f"/api/retrieval/receipts?document_id={b['filed'][0]['document_id']}",
                   headers=ANALYST).json()["items"] == []


def test_an_analyst_with_no_case_holding_the_report_cannot_open_its_receipt(svc):
    _publish(svc.h)
    a = _start(svc).json()
    stranger = make_user_headers("ind-svc-stranger", ["analyst"])
    r = svc.get(f"/api/retrieval/receipts/{a['filed'][0]['receipt_id']}", headers=stranger)
    assert r.status_code == 403


# ================================================================ audit families

def test_the_industry_events_are_case_family_and_retiring_is_configuration():
    import cam.services.audit.main as audit_main
    svc_headers = make_service_headers("retrieval")
    auditor = make_user_headers("ind-svc-auditor", ["auditor"])
    rows = [("retrieval.industry_lookup", "retrieval_industry_lookup", "ilk-1", "case-ind-a"),
            ("retrieval.industry_report_filed", "retrieval_library_entry", "lib-1", "case-ind-a"),
            ("settings.retrieval_library_entry_retired", "retrieval_library_entry", "lib-1",
             None),
            # round 4: a reviewer's release of a held report, configuration too
            ("settings.retrieval_library_entry_approved", "retrieval_library_entry", "lib-1",
             None),
            # round 5: a reviewer reading a held copy, on the case that held it
            ("retrieval.library_file_downloaded", "retrieval_library_entry", "lib-1",
             "case-ind-a")]
    with TestClient(audit_main.app) as c:
        for action, etype, eid, case_id in rows:
            r = c.post("/api/audit/events", headers=svc_headers, json={
                "action": action, "entity_type": etype, "entity_id": eid,
                "case_id": case_id, "detail": {}})
            assert r.status_code == 201, r.text

        def actions(scope: str) -> set[str]:
            got = c.get(f"/api/audit/events?scope={scope}&limit=500", headers=auditor)
            return {e["action"] for e in got.json()["events"]}

        case_family, configuration = actions("case"), actions("configuration")
    assert {"retrieval.industry_lookup", "retrieval.industry_report_filed",
            "retrieval.library_file_downloaded"} <= case_family
    assert "settings.retrieval_library_entry_retired" in configuration
    assert "settings.retrieval_library_entry_retired" not in case_family
    assert "settings.retrieval_library_entry_approved" in configuration
    assert "settings.retrieval_library_entry_approved" not in case_family


# ================================================================ THE JOIN

RETRIEVAL_SVC = make_service_headers("retrieval")


@pytest.fixture
def docs(monkeypatch):
    """The real document service. The classifier guesses something else
    entirely, so the type the case shows is provably the one the library
    filed, not a guess; the published types include the industry report, as
    the shipped configuration publishes it."""
    from cam.services.document import main as doc_main
    from cam.services.document import vaf
    monkeypatch.setattr(vaf, "classify_document", lambda filename, text, parties=None: {
        "candidates": [], "threshold": 0.55,
        "best": {"doctype_code": "rm_email", "confidence": 0.6, "needs_review": False}})
    monkeypatch.setattr(vaf, "fetch_rag_mode", lambda: "off")
    monkeypatch.setattr(doc_main, "fetch_published_doctype_codes",
                        lambda: {"industry_report", "rm_email", "annual_report"})
    with TestClient(doc_main.app) as client:
        yield client


@pytest.fixture
def shipped_resolution(tmp_path, monkeypatch):
    """The shipped CAM format, installed into a masters store of its own and
    resolved through master-config's own route, as a run resolves it."""
    from cam.baseline.install import install_baseline
    from cam.common.db import make_engine, make_session_factory
    from cam.services.master_config import main as mc_main
    from cam.services.master_config.models import Base as MCBase
    engine = make_engine(f"sqlite:///{tmp_path / 'masters.db'}")
    MCBase.metadata.create_all(engine)
    factory = make_session_factory(engine)
    install_baseline(factory, mc_main._validate)
    monkeypatch.setattr(mc_main, "SessionLocal", factory)

    def resolve(industry: str) -> dict:
        template = json.loads((ROOT / "seed" / "template.json").read_text())
        with TestClient(mc_main.app) as c:
            r = c.get(f"/api/masters/resolve/template/{template['key']}?industry={industry}",
                      headers=make_user_headers("ind-join-admin", ["business_admin"]))
        assert r.status_code == 200, r.text
        return r.json()
    return resolve


def test_a_fetched_industry_report_reaches_the_memo_section_that_reads_it(
        tmp_path, monkeypatch, docs, shipped_resolution, captured_audit):
    from cam.services.orchestration import main as orch
    from cam.services.orchestration.models import SectionJob

    owner = make_user_headers("ind-join-analyst", ["analyst"])
    r = docs.post("/api/cases", json={
        "borrower_name": "Rasheed Steel Fabrication LLC", "segment": "corporate",
        "relationship": "ntb", "industry_code": "steel", "exposure_countries": ["ae"]},
        headers=owner)
    assert r.status_code == 201, r.text
    case = r.json()

    # One report meets this test's minimum, so the second case below is the
    # library's alone; the default of three is pinned in test_retrieval_industry.
    h = IndustryHarness(tmp_path, monkeypatch, demo=True, retrieval_industry_min_reports=1)
    licensed = ("Terms of Use. These terms of use govern your use of this website, which is "
                "operated by {name}. By accessing this website you agree to these terms. "
                "All content is protected by copyright and other intellectual property "
                "rights. You may view and download the materials for information. We make no "
                "warranty as to the accuracy of the information and accept no liability for "
                "any loss arising from its use. These terms are governed by English law and "
                "the courts of London have exclusive jurisdiction. The reports may not be "
                "used for commercial purposes without a licence.")
    ferrum = h.publisher(FERRUM, terms=licensed).publish()
    h.industry_results = [ferrum.landing]

    def file_document(case_id, *, filename, content, content_type, meta):
        resp = docs.post(f"/api/cases/{case_id}/documents/retrieved",
                         files={"file": (filename, io.BytesIO(content), content_type)},
                         data={"meta": json.dumps(meta)}, headers=RETRIEVAL_SVC)
        assert resp.status_code == 201, resp.text
        return resp.json()

    def case_document_ids(case_id):
        listed = docs.get(f"/api/cases/{case_id}/documents", headers=owner)
        return {d["id"] for d in listed.json()} if listed.status_code == 200 else None

    h.collaborators.file_document = file_document
    h.collaborators.case_document_ids = case_document_ids
    lookup = h.industry_lookup(case_id=case["id"], case_owner="ind-join-analyst")
    assert lookup["fetched"] == 1, lookup
    [filed] = lookup["filed"]

    # 1. the document is on the case, as the document service holds it
    documents = docs.get(f"/api/cases/{case['id']}/documents", headers=owner).json()
    [doc] = [d for d in documents if d["id"] == filed["document_id"]]
    assert doc["origin"] == "retrieved" and doc["status"] == "ready"
    assert doc["party_id"] is None
    # labelled with its period, its publisher, its title and its hash, so the
    # drafter, the figure tracer and the Sources appendix can tell it from
    # another report of the same year, even another edition of it (L6)
    digest = doc["sha256"][:6]
    assert [(t["doctype_code"], t["needs_review"], t["period_label"]) for t in doc["tags"]] == \
        [("industry_report", False, f"2026 ferrum-research.example global-steel-outlook-{digest}")]
    assert doc["filename"] == f"ferrum-research.example_global-steel-outlook_2026-{digest}.pdf"
    text = docs.get(f"/api/documents/{doc['id']}/text", headers=owner).json()["text"]
    assert "Global Steel Outlook 2026" in text
    # its provenance record carries the licence clause (R6)
    [retrieved] = [e for e in captured_audit
                   if e["action"] == "document.retrieved" and e["entity_id"] == doc["id"]]
    assert retrieved["detail"]["kind"] == "industry_report"
    assert any("commercial purposes" in n for n in retrieved["detail"]["licence_notes"])

    # 2. the memo's chain: the shipped format resolved for the case's industry,
    # the case's documents grouped by type as a run groups them, and the
    # section's grounding documents as a run computes them
    resolution = shipped_resolution("steel")
    tags = orch._case_tags(documents)
    assert [d["doc_id"] for d in tags["industry_report"]] == [doc["id"]]
    for section_code in ("p2_business_assessment", "p2_key_risks_mitigants",
                         "p2_financial_analysis"):
        job = SectionJob(section_code=section_code, subject_id="")
        grounded = orch._docs_for_job(job, tags, resolution)
        assert doc["id"] in [d["doc_id"] for d in grounded], section_code
    # and a section the ruling did not name does not read it
    job = SectionJob(section_code="p1_glcms_facts", subject_id="")
    assert doc["id"] not in [d["doc_id"] for d in orch._docs_for_job(job, tags, resolution)]

    # 3. a second case of the industry is filed the library's copy through the
    # same route, with no request to anyone, and its own document
    r = docs.post("/api/cases", json={
        "borrower_name": "Al Noor Rebar Trading LLC", "segment": "corporate",
        "relationship": "ntb", "industry_code": "steel", "exposure_countries": ["ae"]},
        headers=owner)
    second = r.json()
    sent = len(h.web.sent)
    again = h.industry_lookup(case_id=second["id"], case_owner="ind-join-analyst")
    assert len(h.web.sent) == sent and again["from_library"] == 1
    [copy] = docs.get(f"/api/cases/{second['id']}/documents", headers=owner).json()
    assert copy["id"] != doc["id"] and copy["sha256"] == doc["sha256"]
    assert [t["doctype_code"] for t in copy["tags"]] == ["industry_report"]


# ================================================================ the review's fixes: the country

def test_the_lookup_country_must_be_one_of_the_cases_exposure_countries(svc):
    """A case exposed only to the UAE and Saudi Arabia could be given any
    cleared country's reports, so a case whose markets were uncleared could
    be filed another country's under that country's clearance."""
    _publish(svc.h)
    r = _start(svc, country="US")
    assert r.status_code == 422, r.text
    assert "exposure" in r.text
    assert svc.h.fetchers == [] and svc.h.web.sent == []
    assert _start(svc, country="sa").status_code == 202


def test_global_is_its_own_choice_gated_on_the_first_exposure_country(svc):
    """"Global — reports not specific to one country" was sent as "" and run
    as the case's first country, country-specific reports included. "global"
    is gated on the case's first country of exposure, searches with no
    country in it, and files only global reports."""
    from cam.services.retrieval.industry import IndustryEngine  # noqa: F401
    h = svc.h
    ferrum = h.publisher(FERRUM).publish()
    metals = h.publisher("metals-insight.example",
                         title="Steel Market Report 2026 United Arab Emirates",
                         slug="uae-steel-market", name="Metals Insight",
                         country="United Arab Emirates").publish()
    h.industry_results = [ferrum.landing, metals.landing]
    lookup = _start(svc, country="global")
    assert lookup.status_code == 202, lookup.text
    lookup = lookup.json()
    assert (lookup["country"], lookup["gate_country"]) == ("global", "AE")
    assert lookup["clearance"] == "demo_default"
    assert [f["publisher_host"] for f in lookup["filed"]] == [FERRUM]
    assert [s["reason_code"] for s in lookup["skipped"]] == ["out_of_scope"]
    assert h.queries and not any("United Arab Emirates" in q for q in h.queries), h.queries
    # the library's own "global" filter is the global reports alone
    listed = svc.get("/api/retrieval/library?country=global", headers=ANALYST).json()["items"]
    assert [e["publisher_host"] for e in listed] == [FERRUM]


def test_the_librarys_country_filter_reads_every_market_a_report_names(svc):
    from sqlalchemy import update

    from cam.services.retrieval.models import LibraryEntry
    _publish(svc.h)
    _start(svc)
    with main.SessionLocal() as db:
        db.execute(update(LibraryEntry).values(country="AE", countries=["AE", "SA"]))
        db.commit()
    for country, hosts in (("SA", [FERRUM]), ("AE", [FERRUM]), ("US", []), ("global", [])):
        listed = svc.get(f"/api/retrieval/library?country={country}",
                         headers=ANALYST).json()["items"]
        assert [e["publisher_host"] for e in listed] == hosts, country
        if hosts:
            assert listed[0]["countries"] == ["AE", "SA"]


# ================================================================ the review's fixes: no party

@pytest.fixture
def real_tagging(monkeypatch):
    """The document service as it runs: its own classify call, reaching the
    REAL tagging route and the real party scorer. Only the tagging service's
    reads of the masters are fixed (no published types, keyword scoring, no
    model), because those are master-config's and the gateway's, not the
    attribution under test."""
    from cam.services.document import main as doc_main
    from cam.services.document import vaf
    from cam.services.tagging import main as tag_main
    monkeypatch.setattr(tag_main, "fetch_published_doctypes", lambda: [])
    monkeypatch.setattr(tag_main, "fetch_threshold", lambda: 0.55)
    monkeypatch.setattr(tag_main, "fetch_mode", lambda: "keyword_only")
    tag_main._cache.clear()
    monkeypatch.setattr(vaf, "gateway_client",
                        lambda settings, timeout=30.0: TestClient(tag_main.app))
    monkeypatch.setattr(vaf, "fetch_rag_mode", lambda: "off")
    monkeypatch.setattr(doc_main, "fetch_published_doctype_codes",
                        lambda: {"industry_report", "annual_report"})
    with TestClient(doc_main.app) as client:
        yield client
    tag_main._cache.clear()


def test_an_industry_report_naming_one_obligor_reaches_every_obligors_sections(
        tmp_path, monkeypatch, real_tagging, shipped_resolution):
    """R3: an industry report has no party, ever. Filed with party_id null, a
    report that names one obligor in its first pages was given that obligor
    by the document service's party inference, and left the other obligors'
    blocks of the per-entity sections — its market figures read as one
    company's facts."""
    from cam.services.orchestration import main as orch
    from cam.services.orchestration.models import SectionJob
    docs = real_tagging
    owner = make_user_headers("ind-f8-analyst", ["analyst"])
    r = docs.post("/api/cases", json={
        "borrower_name": "Emirates Steel Industries PJSC", "segment": "corporate",
        "relationship": "ntb", "industry_code": "steel", "exposure_countries": ["ae"],
        "group_proposal": True, "borrowers": ["Rasheed Steel Fabrication LLC"]},
        headers=owner)
    assert r.status_code == 201, r.text
    case = r.json()
    parties = {p["name"]: p["id"] for p in case["parties"]}
    assert len(parties) == 2, case["parties"]

    from tests.retrieval_harness import make_pdf
    h = IndustryHarness(tmp_path, monkeypatch, demo=True, retrieval_industry_min_reports=1)
    report = make_pdf(["UAE Steel Market Report 2026", "Published by Metals Insight, October 2026"],
                      ("The United Arab Emirates steel market is led by Emirates Steel Industries "
                       "PJSC, which holds the largest share of rebar capacity. Steel demand is "
                       "forecast to grow as construction recovers. ") * 4, 12)
    pub = h.publisher("metals-insight.example", title="UAE Steel Market Report 2026",
                      slug="uae-steel-market", name="Metals Insight").publish(report=report)
    h.industry_results = [pub.landing]

    def file_document(case_id, *, filename, content, content_type, meta):
        resp = docs.post(f"/api/cases/{case_id}/documents/retrieved",
                         files={"file": (filename, io.BytesIO(content), content_type)},
                         data={"meta": json.dumps(meta)}, headers=RETRIEVAL_SVC)
        assert resp.status_code == 201, resp.text
        return resp.json()
    h.collaborators.file_document = file_document
    h.collaborators.case_document_ids = lambda cid: {
        d["id"] for d in docs.get(f"/api/cases/{cid}/documents", headers=owner).json()}

    # the real scorer does name the obligor, so the test is of the route
    from cam.services.tagging.party_scorer import score_parties
    named = score_parties("uae-steel-market-2026.pdf", "Emirates Steel Industries PJSC leads.",
                          [{"id": i, "name": n, "kind": "obligor"} for n, i in parties.items()])
    assert (named.get("best") or {}).get("party_id") == parties["Emirates Steel Industries PJSC"]

    lookup = h.industry_lookup(case_id=case["id"], case_owner="ind-f8-analyst")
    [filed] = lookup["filed"]
    documents = docs.get(f"/api/cases/{case['id']}/documents", headers=owner).json()
    [doc] = [d for d in documents if d["id"] == filed["document_id"]]
    assert doc["party_id"] is None

    resolution = shipped_resolution("steel")
    tags = orch._case_tags(documents)
    for code in ("p2_business_assessment", "p2_financial_analysis"):
        for name, party_id in parties.items():
            job = SectionJob(section_code=code, subject_id=party_id)
            grounded = [d["doc_id"] for d in orch._docs_for_job(job, tags, resolution)]
            assert doc["id"] in grounded, (code, name)


def test_an_entity_document_filed_with_no_party_is_still_attributed(real_tagging):
    """The entity path is unchanged: a retrieved annual report filed with no
    party is attributed by the same inference as before."""
    docs = real_tagging
    owner = make_user_headers("ind-f8-entity", ["analyst"])
    case = docs.post("/api/cases", json={
        "borrower_name": "Emirates Steel Industries PJSC", "segment": "corporate",
        "relationship": "ntb", "industry_code": "steel", "exposure_countries": ["ae"],
        "group_proposal": True, "borrowers": ["Rasheed Steel Fabrication LLC"]},
        headers=owner).json()
    parties = {p["name"]: p["id"] for p in case["parties"]}
    from tests.retrieval_harness import annual_report_pdf
    content = annual_report_pdf("Emirates Steel Industries PJSC", "CN-1000001")
    meta = {"party_id": None, "doctype_code": "annual_report", "period_label": "FY2025",
            "source_url": "https://www.emiratessteel.example/ir/annual-report-2025.pdf",
            "lookup_id": "lk-entity", "kind": "annual_report"}
    resp = docs.post(f"/api/cases/{case['id']}/documents/retrieved",
                     files={"file": ("annual-report-2025.pdf", io.BytesIO(content),
                                     "application/pdf")},
                     data={"meta": json.dumps(meta)}, headers=RETRIEVAL_SVC)
    assert resp.status_code == 201, resp.text
    assert resp.json()["party_id"] == parties["Emirates Steel Industries PJSC"]


# ================================================================ the review's fixes: the prompts

def test_the_sections_that_ground_on_industry_reports_ask_for_them_as_benchmarks(
        shipped_resolution):
    """Decision 2: an industry report's figures are citable. Attached to the
    three sections, the report was never asked for by their prompts, and
    p2_financial_analysis told the drafter to use only blocks it did not list
    — never any other figure. Asked for now, and scoped in each prompt's own
    words: benchmarks and context, never the borrower's own figures."""
    from cam.common.placeholders import find_placeholders
    resolution = shipped_resolution("steel")
    sections = {s["section_code"]: s for s in resolution["sections"]}
    for code in ("p2_business_assessment", "p2_key_risks_mitigants", "p2_financial_analysis"):
        payload = sections[code]["prompt"]["payload"]
        text = "\n".join(str(v) for v in payload.values() if isinstance(v, str))
        assert "industry_report" in payload["source_doc_types"], code
        assert "doc:industry_report" in find_placeholders(text), code
        lowered = " ".join(text.lower().split())
        assert "benchmark" in lowered and "own documents" in lowered, code
    fa = "\n".join(str(v) for v in sections["p2_financial_analysis"]["prompt"]["payload"].values()
                   if isinstance(v, str))
    grounding = next(line for line in fa.splitlines() if line.startswith("GROUNDING"))
    assert "{{doc:industry_report}}" in grounding


# ================================================================ the review's fixes, round 2

def test_retiring_a_withdrawn_entry_keeps_its_withdrawal_note(svc):
    """J-N8. Retired over its withdrawal, the entry's note said only "tidy up",
    and why it had been withdrawn — a paid report filed as a free release —
    was gone from the library."""
    from tests.retrieval_harness import html_page
    ferrum = _publish(svc.h)
    _start(svc)
    svc.h.web.serve(ferrum.landing, html_page(
        "Global Steel Outlook 2026 — Ferrum Research", "Purchase the full report now for $2,400.",
        links=[(ferrum.report, "Global Steel Outlook 2026"), ("/legal/terms", "Terms of use")]))
    _start(svc, refresh=True)
    [entry] = svc.get("/api/retrieval/library", headers=REVIEWER).json()["items"]
    assert entry["status"] == "withdrawn" and "paid report" in entry["note"]
    withdrawn_note = entry["note"]
    r = svc.post(f"/api/retrieval/library/{entry['id']}/retire", json={"note": "tidy up"},
                 headers=REVIEWER)
    assert r.status_code == 200 and r.json()["status"] == "retired"
    assert r.json()["note"] == f"{withdrawn_note} | then retired: tidy up"


def test_retiring_an_active_entry_records_its_note_alone(svc):
    _publish(svc.h)
    _start(svc)
    [entry] = svc.get("/api/retrieval/library", headers=REVIEWER).json()["items"]
    assert entry["note"] in (None, "")
    r = svc.post(f"/api/retrieval/library/{entry['id']}/retire", json={"note": "tidy up"},
                 headers=REVIEWER)
    assert r.json()["note"] == "tidy up"


def test_the_librarys_status_filter_lists_withdrawn_reports(svc):
    """J-S2: the SPA's status filter offers "withdrawn"; the route takes it."""
    from tests.retrieval_harness import html_page
    ferrum = _publish(svc.h)
    _start(svc)
    svc.h.web.serve(ferrum.landing, html_page(
        "Global Steel Outlook 2026 — Ferrum Research", "Purchase the full report now for $2,400.",
        links=[(ferrum.report, "Global Steel Outlook 2026"), ("/legal/terms", "Terms of use")]))
    _start(svc, refresh=True)
    r = svc.get("/api/retrieval/library?status=withdrawn", headers=ANALYST)
    assert r.status_code == 200, r.text
    assert [e["status"] for e in r.json()["items"]] == ["withdrawn"]
    assert svc.get("/api/retrieval/library?status=active",
                   headers=ANALYST).json()["items"] == []


def _seed_doctypes(*codes):
    data = json.loads((ROOT / "seed" / "doctypes.json").read_text())
    items = data.get("doctypes", data) if isinstance(data, dict) else data
    return [dict(d, active=True) for d in items if d["code"] in codes]


@pytest.fixture
def classifying(monkeypatch, real_tagging):
    """The real tagging route with the shipped industry and annual report
    types published, so VAF classifies an analyst's upload as one."""
    from cam.services.tagging import main as tag_main
    monkeypatch.setattr(tag_main, "fetch_published_doctypes",
                        lambda: _seed_doctypes("industry_report", "annual_report"))
    tag_main._cache.clear()
    return real_tagging


_INDUSTRY_TEXT = ("UAE Steel Market Outlook 2026. Industry overview and sector outlook: the "
                  "market outlook for steel, industry trends, capacity utilisation and demand "
                  "drivers. Emirates Steel Industries PJSC holds the largest share of rebar "
                  "capacity. ")


def _group_case(docs, owner):
    r = docs.post("/api/cases", json={
        "borrower_name": "Emirates Steel Industries PJSC", "segment": "corporate",
        "relationship": "ntb", "industry_code": "steel", "exposure_countries": ["ae"],
        "group_proposal": True, "borrowers": ["Rasheed Steel Fabrication LLC"]},
        headers=owner)
    assert r.status_code == 201, r.text
    return r.json(), {p["name"]: p["id"] for p in r.json()["parties"]}


def _upload(docs, case_id, owner, content, name, party_id=None):
    data = {"origin": "upload"}
    if party_id:
        data["party_id"] = party_id
    r = docs.post(f"/api/cases/{case_id}/documents",
                  files={"file": (name, io.BytesIO(content), "application/pdf")},
                  data=data, headers=owner)
    assert r.status_code == 201, r.text
    return r.json()


def test_an_analysts_upload_classified_an_industry_report_is_given_no_party(
        classifying, shipped_resolution):
    """J-P. An analyst's own upload of an industry report that names one
    obligor, with no party chosen, was given that obligor by party inference,
    and left the other obligor's per-entity blocks."""
    from cam.services.orchestration import main as orch
    from cam.services.orchestration.models import SectionJob
    from tests.retrieval_harness import make_pdf
    docs = classifying
    owner = make_user_headers("ind-jp-analyst", ["analyst"])
    case, parties = _group_case(docs, owner)
    content = make_pdf(["UAE Steel Market Outlook 2026", "Published by Metals Insight"],
                       _INDUSTRY_TEXT * 6, 12)
    doc = _upload(docs, case["id"], owner, content, "uae-steel-market-outlook-2026.pdf")
    assert [t["doctype_code"] for t in doc["tags"]] == ["industry_report"], doc["tags"]
    assert doc["party_id"] is None
    documents = docs.get(f"/api/cases/{case['id']}/documents", headers=owner).json()
    tags = orch._case_tags(documents)
    resolution = shipped_resolution("steel")
    for code in ("p2_business_assessment", "p2_financial_analysis"):
        for name, party_id in parties.items():
            job = SectionJob(section_code=code, subject_id=party_id)
            assert doc["id"] in [d["doc_id"] for d in orch._docs_for_job(job, tags, resolution)], \
                (code, name)


def test_a_party_the_analyst_chose_for_an_industry_report_is_kept(classifying):
    from tests.retrieval_harness import make_pdf
    docs = classifying
    owner = make_user_headers("ind-jp-chosen", ["analyst"])
    case, parties = _group_case(docs, owner)
    content = make_pdf(["UAE Steel Market Outlook 2026", "Published by Metals Insight"],
                       _INDUSTRY_TEXT * 6, 12)
    chosen = parties["Rasheed Steel Fabrication LLC"]
    doc = _upload(docs, case["id"], owner, content, "uae-steel-market-outlook-2026.pdf",
                  party_id=chosen)
    assert doc["party_id"] == chosen


def test_tagging_a_document_an_industry_report_takes_back_an_inferred_party(classifying):
    """By the analyst's choice: a file first read as an annual report and
    given the obligor it names, then tagged an industry report, has no party
    inferred for it; a party the analyst chose stays."""
    from tests.retrieval_harness import annual_report_pdf
    docs = classifying
    owner = make_user_headers("ind-jp-retag", ["analyst"])
    case, parties = _group_case(docs, owner)
    content = annual_report_pdf("Emirates Steel Industries PJSC", "CN-1000001")
    doc = _upload(docs, case["id"], owner, content, "annual-report-2025.pdf")
    assert doc["party_id"] == parties["Emirates Steel Industries PJSC"]
    [tag] = doc["tags"]
    r = docs.patch(f"/api/documents/{doc['id']}/tags/{tag['id']}",
                   json={"doctype_code": "industry_report"}, headers=owner)
    assert r.status_code == 200, r.text
    after = docs.get(f"/api/documents/{doc['id']}", headers=owner).json()
    assert after["party_id"] is None
    # chosen by the analyst, the party is the analyst's word, and is kept
    other = _upload(docs, case["id"], owner, content, "annual-report-2025-copy.pdf",
                    party_id=parties["Rasheed Steel Fabrication LLC"])
    r = docs.post(f"/api/documents/{other['id']}/tags",
                  json={"doctype_code": "industry_report"}, headers=owner)
    assert r.status_code == 201, r.text
    assert docs.get(f"/api/documents/{other['id']}", headers=owner).json()["party_id"] == \
        parties["Rasheed Steel Fabrication LLC"]


# ================================================================ the review's fixes, round 4
#
# The held queue: a report no page vouched for is HELD, filed into no case; a
# reviewer approves it (it becomes active, and the case that held it gets it
# on its next lookup) or retires it (rejected: its held bytes are deleted).

def _hold_one(svc):
    """A report linked directly whose own page no search finds: held."""
    ferrum = svc.h.publisher(FERRUM).publish()
    svc.h.industry_results = [ferrum.report]
    svc.h.site_results = []
    lookup = _start(svc).json()
    [entry] = svc.get("/api/retrieval/library?status=held", headers=REVIEWER).json()["items"]
    return ferrum, lookup, entry


def test_a_held_report_is_listed_by_the_held_filter_with_its_reason(svc):
    _ferrum, lookup, entry = _hold_one(svc)
    assert lookup["filed"] == [] and lookup["held"] == [entry["id"]]
    assert entry["held"] == {"reason": "no_free_release", "detail": entry["held"]["detail"],
                             "case_id": "case-ind-own", "lookup_id": lookup["id"]}
    assert entry["cases_filed"] == 0 and entry["approved_by"] is None
    assert svc.get("/api/retrieval/library?status=active", headers=ANALYST).json()["items"] == []
    [row] = lookup["skipped"]
    assert (row["reason_code"], row["library_entry_id"]) == ("held_for_review", entry["id"])
    receipt = svc.get(f"/api/retrieval/receipts/{row['receipt_id']}", headers=ANALYST).json()
    assert receipt["outcome"] == "held" and receipt["document_id"] is None
    assert receipt["checks"]["free_release"]["pass"] is None


def test_a_reviewer_approves_a_held_report_and_the_case_that_held_it_gets_it_next(
        svc, captured_audit):
    ferrum, _lookup, entry = _hold_one(svc)
    path = f"/api/retrieval/library/{entry['id']}/approve"
    assert svc.post(path, json={"note": "free on the publisher's site"},
                    headers=ANALYST).status_code == 403
    assert svc.post(path, json={"note": "   "}, headers=REVIEWER).status_code == 422
    assert svc.post(path, json={}, headers=REVIEWER).status_code == 422
    assert svc.post(path, json={"note": "x" * 2001}, headers=REVIEWER).status_code == 422
    assert svc.post("/api/retrieval/library/00000000-0000-0000-0000-000000000000/approve",
                    json={"note": "ok"}, headers=REVIEWER).status_code == 404
    r = svc.post(path, json={"note": "  the publisher's   page offers it free  "},
                 headers=REVIEWER)
    assert r.status_code == 200, r.text
    approved = r.json()
    assert approved["status"] == "active" and approved["held"] is None
    assert approved["note"] == "approved: the publisher's page offers it free"
    assert approved["approved_by"] == "ind-svc-reviewer" and approved["approved_at"]
    # filed nothing itself
    assert svc.h.filed_into("case-ind-own") == []
    [event] = [e for e in captured_audit
               if e["action"] == "settings.retrieval_library_entry_approved"]
    assert event["case_id"] is None and event["entity_id"] == entry["id"]
    assert event["entity_type"] == "retrieval_library_entry"
    # round 5 (N-L3): the detail says what the approval did — re-run, the
    # supersession found no other edition here
    assert {k: v for k, v in event["detail"].items() if k != "entity_label"} == {
        "note": "the publisher's page offers it free", "held_reason": "no_free_release",
        "industry_code": "steel", "country": entry["country"], "publisher_host": FERRUM,
        "sha256": entry["sha256"], "case_id": "case-ind-own", "status": "active",
        "superseded_by": "", "supersedes": []}
    # not held any more: approved once
    again = svc.post(path, json={"note": "again"}, headers=REVIEWER)
    assert again.status_code == 409 and "not held" in again.text
    # the case that held it gets it on its next lookup, from the library
    before = svc.h.web.count(ferrum.report)
    next_lookup = _start(svc).json()
    assert [f["library_entry_id"] for f in next_lookup["filed"]] == [entry["id"]]
    assert next_lookup["from_library"] == 1 and svc.h.web.count(ferrum.report) == before
    assert len(svc.h.filed_into("case-ind-own")) == 1


def test_approving_a_held_report_keeps_the_note_already_there(svc):
    """As a retirement keeps it: why the entry was held is the record the
    approval answers."""
    from cam.services.retrieval.models import LibraryEntry
    _ferrum, _lookup, entry = _hold_one(svc)
    with main.SessionLocal() as db:
        db.get(LibraryEntry, entry["id"]).note = "held on 2026-10-27 by industry lookup x"
        db.commit()
    r = svc.post(f"/api/retrieval/library/{entry['id']}/approve", json={"note": "checked"},
                 headers=REVIEWER)
    assert r.json()["note"] == "held on 2026-10-27 by industry lookup x | approved: checked"


def test_a_held_report_a_stored_paywall_now_covers_is_not_approved(svc):
    """409: a wall met since the report was held is what its review waited
    on. Approved over it, a sold report went into every later case."""
    from cam.services.retrieval.models import LibraryEntry, PaywallRecord
    ferrum, _lookup, entry = _hold_one(svc)
    with main.SessionLocal() as db:
        db.add(PaywallRecord(site_key=FERRUM, url=ferrum.landing, quote="Buy now",
                             urls=[ferrum.landing], stems=["global steel outlook"],
                             lookup_id="another-lookup"))
        db.commit()
    r = svc.post(f"/api/retrieval/library/{entry['id']}/approve", json={"note": "free"},
                 headers=REVIEWER)
    assert r.status_code == 409 and "paywall now covers" in r.text
    with main.SessionLocal() as db:
        assert db.get(LibraryEntry, entry["id"]).status == "held"


def test_retiring_a_held_report_rejects_it_and_deletes_its_bytes(svc, captured_audit):
    """The reviewer's reject is the existing retire. The bytes kept only for
    the review are deleted (no case holds a copy); the row, its sha256 and its
    addresses stay, so a later search neither files nor holds it again."""
    from cam.services.retrieval import industry as I
    from cam.services.retrieval.models import LibraryEntry
    ferrum, _lookup, entry = _hold_one(svc)
    with main.SessionLocal() as db:
        row = db.get(LibraryEntry, entry["id"])
        blob = I._blob_path(main.settings, row.sha256, row.filename)
    assert blob.exists()
    r = svc.post(f"/api/retrieval/library/{entry['id']}/retire",
                 json={"note": "a paid study"}, headers=REVIEWER)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "retired" and r.json()["sha256"] == entry["sha256"]
    assert not blob.exists()
    [event] = [e for e in captured_audit
               if e["action"] == "settings.retrieval_library_entry_retired"]
    assert event["detail"]["bytes_deleted"] is True
    assert event["detail"]["previous_status"] == "held"
    before = svc.h.web.count(ferrum.report)
    later = _start(svc, case_id="case-ind-other", headers=OTHER_ANALYST).json()
    assert later["filed"] == [] and later["held"] == []
    # round 5 (N-M4): a reviewer's REJECTION is a skip code of its own, in
    # every industry, apart from a retirement of a report that was active
    assert [s["reason_code"] for s in later["skipped"]] == ["rejected_by_reviewer"]
    assert svc.h.web.count(ferrum.report) == before


def test_retiring_an_active_report_deletes_no_bytes(svc, captured_audit):
    from cam.services.retrieval import industry as I
    from cam.services.retrieval.models import LibraryEntry
    _publish(svc.h)
    _start(svc)
    [entry] = svc.get("/api/retrieval/library", headers=REVIEWER).json()["items"]
    svc.post(f"/api/retrieval/library/{entry['id']}/retire", json={"note": "tidy up"},
             headers=REVIEWER)
    with main.SessionLocal() as db:
        row = db.get(LibraryEntry, entry["id"])
        assert I._blob_path(main.settings, row.sha256, row.filename).exists()
    [event] = [e for e in captured_audit
               if e["action"] == "settings.retrieval_library_entry_retired"]
    assert event["detail"]["bytes_deleted"] is False


# ================================================================ the review's fixes, round 5
#
# The held queue made usable (N-L3): the reviewer opens the held copy; an entry
# says whether its bytes are still kept; approval re-runs supersession; an
# entry counts every case holding a copy; and at startup the active entries
# filed before free-release evidence was required are held for a reviewer.
# And a report is its bytes across the library (N-M4, N-M6): the approve route
# refuses bytes a lookup refused, wherever they were met.

DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
METALS_IND = {"industry_code": "metals_mining_ind", "industry_name": "Steel and Metals Producers",
              "sector_code": "metals_mining", "sector_name": "Metals and Mining"}


def _filename(entry_id: str) -> str:
    from cam.services.retrieval.models import LibraryEntry
    with main.SessionLocal() as db:
        return db.get(LibraryEntry, entry_id).filename


def test_a_reviewer_opens_a_held_copy_and_the_download_is_audited(svc, captured_audit):
    """GET .../file serves the held bytes to a reviewer, as an attachment the
    browser does not sniff, and the trail records who read them. With only
    the reason and the source address to go on, a reviewer could not see
    what was held."""
    ferrum, _lookup, entry = _hold_one(svc)
    assert (entry["has_file"], entry["bytes_deleted"]) == (True, False)
    path = f"/api/retrieval/library/{entry['id']}/file"
    for headers in (ANALYST, AUDITOR, ADMIN):
        assert svc.get(path, headers=headers).status_code == 403
    assert svc.get("/api/retrieval/library/00000000-0000-0000-0000-000000000000/file",
                   headers=REVIEWER).status_code == 404
    r = svc.get(path, headers=REVIEWER)
    assert r.status_code == 200, r.text
    assert r.content == ferrum.pdf()
    assert r.headers["content-type"] == "application/pdf"
    assert r.headers["content-disposition"] == f'attachment; filename="{_filename(entry["id"])}"'
    assert r.headers["x-content-type-options"] == "nosniff"
    [event] = [e for e in captured_audit if e["action"] == "retrieval.library_file_downloaded"]
    assert (event["entity_type"], event["entity_id"]) == ("retrieval_library_entry", entry["id"])
    assert event["case_id"] == "case-ind-own" and event["actor"] == "ind-svc-reviewer"
    assert event["detail"]["sha256"] == entry["sha256"] and event["detail"]["status"] == "held"


@pytest.mark.parametrize("stored, served", [
    ("application/pdf", "application/pdf"), (DOCX_TYPE, DOCX_TYPE),
    ("text/html; charset=utf-8", "application/octet-stream"),
    ("image/svg+xml", "application/octet-stream")])
def test_the_held_copy_is_served_only_as_a_type_the_library_files(svc, stored, served):
    """Only a report format is served as itself: bytes a publisher answered
    with a page type are an attachment of no type, never rendered from the
    platform's own origin."""
    from cam.services.retrieval.models import LibraryEntry
    _ferrum, _lookup, entry = _hold_one(svc)
    with main.SessionLocal() as db:
        db.get(LibraryEntry, entry["id"]).content_type = stored
        db.commit()
    r = svc.get(f"/api/retrieval/library/{entry['id']}/file", headers=REVIEWER)
    assert r.status_code == 200 and r.headers["content-type"] == served


def test_a_rejected_entry_has_no_file_and_says_its_held_copy_was_deleted(svc):
    """`has_file` and `bytes_deleted`: a rejected held entry's bytes are gone,
    so its file is a 404 and the library says why; an active entry retired
    keeps its bytes."""
    _ferrum, _lookup, entry = _hold_one(svc)
    rejected = svc.post(f"/api/retrieval/library/{entry['id']}/retire",
                        json={"note": "a paid study"}, headers=REVIEWER).json()
    assert (rejected["has_file"], rejected["bytes_deleted"]) == (False, True)
    [listed] = svc.get("/api/retrieval/library?status=retired", headers=REVIEWER).json()["items"]
    assert (listed["has_file"], listed["bytes_deleted"]) == (False, True)
    assert svc.get(f"/api/retrieval/library/{entry['id']}/file",
                   headers=REVIEWER).status_code == 404
    _forget_the_library()
    _publish(svc.h)
    _start(svc)
    [active] = svc.get("/api/retrieval/library", headers=REVIEWER).json()["items"]
    assert (active["has_file"], active["bytes_deleted"]) == (True, False)
    retired = svc.post(f"/api/retrieval/library/{active['id']}/retire",
                       json={"note": "tidy up"}, headers=REVIEWER).json()
    assert (retired["has_file"], retired["bytes_deleted"]) == (True, False)
    assert svc.get(f"/api/retrieval/library/{active['id']}/file",
                   headers=REVIEWER).status_code == 200


def _two_editions(svc, held: str, edition: str):
    """Ferrum's outlook in two editions: `held` ("older" or "newer") is held
    for review, the other filed active on E1. `edition` "year": 2025 and
    2026; "reissue": two printings of 2026, the held one met first when it is
    the older."""
    if edition == "year":
        older = svc.h.publisher(FERRUM, title="Global Steel Outlook 2025", year=2025, slug="gso-a")
        newer = svc.h.publisher(FERRUM, title="Global Steel Outlook 2026", year=2026, slug="gso-b")
    else:
        older = svc.h.publisher(FERRUM, slug="gso-a")
        newer = svc.h.publisher(FERRUM, slug="gso-b", pages=13)
    entries = {}
    for name, pub, case_id, headers in (("older", older, "case-ind-own", ANALYST),
                                        ("newer", newer, "case-ind-other", OTHER_ANALYST)):
        pub.publish()
        if name == held:
            svc.h.industry_results, svc.h.site_results = [pub.report], []
        else:
            svc.h.industry_results, svc.h.site_results = [pub.landing], None
        lookup = _start(svc, case_id=case_id, headers=headers).json()
        [entries[name]] = [e for e in svc.get("/api/retrieval/library", headers=REVIEWER)
                           .json()["items"] if e["source_url"] == pub.report]
        assert entries[name]["status"] == ("held" if name == held else "active"), lookup
    return entries


@pytest.mark.parametrize("edition", ["year", "reissue"])
def test_approving_an_older_edition_beside_a_newer_active_one_keeps_it_superseded(
        svc, captured_audit, edition):
    """Approve re-runs supersession, by the lookup's own rule: approved as
    "active" beside the newer edition already in the library (or the later
    printing of its year), the older one was filed into every new case next
    to it. Approval still succeeds, and says what happened."""
    entries = _two_editions(svc, "older", edition)
    r = svc.post(f"/api/retrieval/library/{entries['older']['id']}/approve",
                 json={"note": "free on the publisher's site"}, headers=REVIEWER)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "superseded" and out["superseded_by"] == entries["newer"]["id"]
    assert out["note"].startswith("approved: free on the publisher's site | superseded by "
                                  "'Global Steel Outlook 2026'")
    assert out["approved_by"] == "ind-svc-reviewer"
    [event] = [e for e in captured_audit
               if e["action"] == "settings.retrieval_library_entry_approved"]
    assert event["detail"]["status"] == "superseded"
    assert event["detail"]["superseded_by"] == entries["newer"]["id"]
    statuses = {e["id"]: e["status"] for e in svc.get("/api/retrieval/library",
                                                      headers=REVIEWER).json()["items"]}
    assert statuses == {entries["older"]["id"]: "superseded", entries["newer"]["id"]: "active"}


@pytest.mark.parametrize("edition", ["year", "reissue"])
def test_approving_a_newer_edition_supersedes_the_older_active_one(svc, captured_audit, edition):
    entries = _two_editions(svc, "newer", edition)
    r = svc.post(f"/api/retrieval/library/{entries['newer']['id']}/approve",
                 json={"note": "free on the publisher's site"}, headers=REVIEWER)
    assert r.status_code == 200 and r.json()["status"] == "active", r.text
    [older] = [e for e in svc.get("/api/retrieval/library", headers=REVIEWER).json()["items"]
               if e["id"] == entries["older"]["id"]]
    assert older["status"] == "superseded" and older["superseded_by"] == entries["newer"]["id"]
    assert "superseded by 'Global Steel Outlook 2026'" in older["note"]
    [event] = [e for e in captured_audit
               if e["action"] == "settings.retrieval_library_entry_approved"]
    assert event["detail"]["supersedes"] == [entries["older"]["id"]]


def test_an_entry_counts_the_cases_holding_a_copy_whatever_its_status(svc):
    """`cases_filed` is how many cases hold a copy. Read as 0 once an entry
    filed into a case was moved to held, the reviewer deciding it was not
    told that cases already hold it."""
    from cam.services.retrieval.models import LibraryEntry
    _publish(svc.h)
    _start(svc)
    [entry] = svc.get("/api/retrieval/library", headers=REVIEWER).json()["items"]
    assert entry["cases_filed"] == 1
    with main.SessionLocal() as db:           # as a doubt met later moves it
        db.get(LibraryEntry, entry["id"]).status = "held"
        db.commit()
    [held] = svc.get("/api/retrieval/library?status=held", headers=REVIEWER).json()["items"]
    assert held["cases_filed"] == 1


def _seed_entry(db, *, status="active", checks=None, approved_by=None, receipt=True):
    from cam.services.retrieval.models import LibraryEntry, Receipt
    receipt_id = ""
    if receipt:
        row = Receipt(lookup_id="lk-old", case_id="case-ind-own", kind="industry_report",
                      route="industry_library", source_url=f"https://{FERRUM}/r.pdf",
                      sha256="0" * 64, original_sha256="0" * 64, checks=checks or {},
                      outcome="filed")
        db.add(row)
        db.flush()
        receipt_id = row.id
    entry = LibraryEntry(industry_code="steel", publisher_host=FERRUM, title="An outlook",
                         source_url=f"https://{FERRUM}/r.pdf", final_url=f"https://{FERRUM}/r.pdf",
                         sha256="0" * 64, filename="r.pdf", status=status, receipt_id=receipt_id,
                         approved_by=approved_by, period_year=2026)
    db.add(entry)
    db.flush()
    return entry.id


def test_startup_holds_an_active_entry_filed_without_evidence_of_a_free_release(svc, caplog):
    """The startup sweep (N-L3): an entry filed ACTIVE before a free release
    had to be shown — no approval, and no `free_release` check passing on its
    receipt — is held for a reviewer, once, and the count is logged. Left
    active, the library went on filing into every new case the reports round
    4 would have held."""
    import logging

    from cam.services.retrieval.models import LibraryEntry
    shown = {"free_release": {"pass": True, "detail": "a clean page links it (E1)"}}
    with main.SessionLocal() as db:
        ids = {"bare": _seed_entry(db),
               "no_receipt": _seed_entry(db, receipt=False),
               "not_shown": _seed_entry(db, checks={"free_release": {"pass": None,
                                                                      "detail": "held"}}),
               "shown": _seed_entry(db, checks=shown),
               "approved": _seed_entry(db, approved_by="ind-svc-reviewer"),
               "retired": _seed_entry(db, status="retired")}
        db.commit()
    with caplog.at_level(logging.INFO, logger="cam.retrieval"):
        main.startup()
    swept = [r.getMessage() for r in caplog.records if "free-release evidence" in r.getMessage()]
    assert swept and "3 " in swept[0], swept
    with main.SessionLocal() as db:
        rows = {k: db.get(LibraryEntry, v) for k, v in ids.items()}
        assert {k: r.status for k, r in rows.items()} == {
            "bare": "held", "no_receipt": "held", "not_shown": "held", "shown": "active",
            "approved": "active", "retired": "retired"}
        bare = rows["bare"]
        assert bare.held_reason == "no_free_release"
        assert "filed before free-release evidence was required; held for a reviewer" in \
            bare.held_detail
        assert (bare.held_case_id, bare.held_lookup_id) == (None, None)
        note = bare.note
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="cam.retrieval"):
        main.startup()                     # idempotent: nothing more is held
    assert not [r for r in caplog.records if "free-release evidence" in r.getMessage()]
    with main.SessionLocal() as db:
        assert db.get(LibraryEntry, ids["bare"]).note == note
        assert db.get(LibraryEntry, ids["shown"]).status == "active"
    [listed] = [e for e in svc.get("/api/retrieval/library?status=held", headers=REVIEWER)
                .json()["items"] if e["id"] == ids["bare"]]
    assert listed["held"] == {"reason": "no_free_release", "detail": listed["held"]["detail"],
                              "case_id": None, "lookup_id": None}


@pytest.mark.parametrize("line, kept", [
    ("This report is free of charge.", "held"),
    # round 6, P-O6: a purchaser's stamp and a subscriber's line read as a
    # licensed copy today, which the sweep withdraws, as a wall withdraws one
    ("Licensed to: You", "withdrawn"),
    ("This report is free of charge as part of your Ferrum Pro subscription.", "withdrawn"),
    ("This report is licensed under CC BY 4.0.", "active"),
])
def test_startup_holds_an_entry_filed_on_a_line_that_is_no_longer_e2(svc, line, kept):
    """An entry round 4 filed on its own line (E2) — "free of charge", a
    purchaser's "Licensed to: You", a subscriber's line — passed
    `free_release` by the rule it was read under, and the sweep left it
    active, so the library went on filing it into every new case. Read
    again from the library's own copy by today's rules, the free line is
    held (N-M2: E2 is a named open licence), the licensed copies are
    withdrawn, and the one that names a licence stays active."""
    import hashlib

    from cam.services.retrieval import industry as I
    from cam.services.retrieval.models import LibraryEntry
    from tests.retrieval_harness import make_pdf
    content = make_pdf(["Global Steel Outlook 2026", "Published by Ferrum Research, October 2026",
                        line], "Steel demand is forecast to grow. " * 60, 12)
    sha = hashlib.sha256(content).hexdigest()
    I.store_report(main.settings, sha, "r.pdf", content)
    e2 = {"free_release": {"pass": True, "detail": "the report's own first pages state its "
                                                   f"open release: '{line}' (E2)"}}
    with main.SessionLocal() as db:
        entry_id = _seed_entry(db, checks=e2)
        row = db.get(LibraryEntry, entry_id)
        row.sha256, row.content_type = sha, "application/pdf"
        db.commit()
    main.startup()
    with main.SessionLocal() as db:
        row = db.get(LibraryEntry, entry_id)
        assert row.status == kept, line
        if kept == "held":
            assert row.held_reason == "no_free_release"
            assert "no longer evidence of a free release" in row.held_detail


def _mirror(h):
    """One file at two addresses, and a shop that sells the second as its one
    file and names no report."""
    from tests.retrieval_harness import TERMS_PERMITTED, html_page
    root = f"https://{FERRUM}"
    h.web.serve(f"{root}/robots.txt", "User-agent: *\nAllow: /\n", content_type="text/plain")
    h.web.serve(f"{root}/", html_page("Ferrum Research", "Independent research.",
                                      links=[("/legal/terms", "Terms of use")]))
    h.web.serve(f"{root}/legal/terms", html_page("Terms of use",
                                                 TERMS_PERMITTED.format(name="Ferrum Research")))
    pdf = h.publisher(FERRUM).pdf()
    u1, u2 = f"{root}/files/global-steel-outlook-2026.pdf", f"{root}/dl/4471.pdf"
    for url in (u1, u2):
        h.web.serve(url, pdf, content_type="application/pdf")
    shop = f"{root}/shop/item-4711/"
    h.web.serve(shop, html_page("Item 4711 — Ferrum Research",
                                "Buy now for USD 4,950. Instant download after payment.",
                                links=[("/dl/4471.pdf", "Your download"),
                                       ("/legal/terms", "Terms of use")]))
    return u1, u2, shop


def test_the_approve_route_refuses_bytes_a_lookup_refused_at_another_address(svc):
    """N-M6, end to end: held at one address, the same bytes refused by
    another analyst's lookup at another are not a free release to approve."""
    u1, u2, shop = _mirror(svc.h)
    svc.h.industry_results, svc.h.site_results = [u1], []
    [entry_id] = _start(svc).json()["held"]
    svc.h.industry_results, svc.h.site_results = [u2], [shop]
    second = _start(svc, case_id="case-ind-other", headers=OTHER_ANALYST).json()
    assert "paywalled" in [s["reason_code"] for s in second["skipped"]]
    r = svc.post(f"/api/retrieval/library/{entry_id}/approve",
                 json={"note": "the publisher's page says it is free"}, headers=REVIEWER)
    assert r.status_code == 409, r.text


def test_a_stored_wall_that_refused_the_bytes_refuses_their_approval(svc):
    """N-M6: `paywall_covering` reads a wall's refused bytes for every kind of
    wall: a page wall that names nothing of the entry, and links none of its
    addresses, still refused these very bytes."""
    from cam.services.retrieval.models import PaywallRecord
    _ferrum, _lookup, entry = _hold_one(svc)
    with main.SessionLocal() as db:
        db.add(PaywallRecord(site_key=FERRUM, url=f"https://{FERRUM}/shop/item-4711/",
                             quote="Buy now", urls=[f"https://{FERRUM}/shop/item-4711/"],
                             stems=[], refused_sha256=[entry["sha256"]],
                             lookup_id="another-lookup"))
        db.commit()
    r = svc.post(f"/api/retrieval/library/{entry['id']}/approve", json={"note": "free"},
                 headers=REVIEWER)
    assert r.status_code == 409 and "paywall now covers" in r.text, r.text


def test_approving_bytes_withdrawn_for_another_industry_is_refused(svc):
    """Withdrawn in any industry, bytes are walled everywhere (N-M4): the
    reviewer's approval of the same bytes held here would file what a wall
    took out of the library for another industry. Fails closed."""
    from cam.services.retrieval.models import LibraryEntry
    _ferrum, _lookup, entry = _hold_one(svc)
    with main.SessionLocal() as db:
        db.add(LibraryEntry(industry_code="cement", publisher_host=FERRUM, title="Same bytes",
                            source_url=f"https://{FERRUM}/other.pdf", sha256=entry["sha256"],
                            filename="other.pdf", status="withdrawn",
                            note="withdrawn: a paywall"))
        db.commit()
    r = svc.post(f"/api/retrieval/library/{entry['id']}/approve", json={"note": "free"},
                 headers=REVIEWER)
    assert r.status_code == 409 and "withdrawn" in r.text, r.text


def test_approving_one_industrys_entry_approves_only_that_entry(svc, monkeypatch):
    """N-M4: bytes held for Steel and reached by Metals are held for Metals
    too, in an entry of its own; the reviewer's approval of one industry's
    entry releases that entry alone."""
    known = {"steel": dict(STEEL), METALS_IND["industry_code"]: dict(METALS_IND)}
    monkeypatch.setattr(main.resolver, "fetch_industry", lambda code: known.get(code))
    ferrum = svc.h.publisher(FERRUM).publish(
        landing_extra='<p><a href="/contact/sample-request">Request a sample</a></p>')
    svc.h.industry_results = [ferrum.landing]
    [steel_id] = _start(svc).json()["held"]
    svc.h.web.serve(f"{ferrum.root}/research/metals/gso/",
                    "<!doctype html><html><head><title>Global Steel Outlook 2026</title></head>"
                    f"<body><h1>Global Steel Outlook 2026</h1><p>Free to download.</p><ul><li>"
                    f'<a href="{ferrum.report}">Download (PDF)</a></li><li><a href="/legal/terms">'
                    "Terms of use</a></li></ul></body></html>")
    svc.h.industry_results = [f"{ferrum.root}/research/metals/gso/"]
    metals = _start(svc, industry_code=METALS_IND["industry_code"]).json()
    assert metals["filed"] == [], metals
    [metals_id] = metals["held"]
    assert metals_id != steel_id
    r = svc.post(f"/api/retrieval/library/{metals_id}/approve", json={"note": "checked"},
                 headers=REVIEWER)
    assert r.status_code == 200 and r.json()["status"] == "active", r.text
    statuses = {e["id"]: e["status"] for e in svc.get("/api/retrieval/library",
                                                      headers=REVIEWER).json()["items"]}
    assert statuses == {steel_id: "held", metals_id: "active"}



# ================================================================ the review's fixes, round 6
#
# The sweep and approve read the bytes with today's rules (P-O6), and the file
# route never serves a withdrawn paid copy (P-O7).

ROUND4_GSO = ["Global Steel Outlook 2026", "Published by Ferrum Research, October 2026"]


def _round4_entry(*, cover, status="active", e2_line="", approved_by=None,
                  url=f"https://{FERRUM}/files/global-steel-outlook-2026.pdf"):
    """What an earlier build's lookup left: an entry, its stored bytes and the
    receipt it rests on — E2 on `e2_line` when given, else E1."""
    import hashlib

    from cam.services.retrieval import industry as I
    from cam.services.retrieval.models import ROUTE_INDUSTRY, LibraryEntry, Receipt
    from tests.retrieval_harness import make_pdf
    content = make_pdf(list(cover), "Steel demand is forecast to grow. " * 60, 12)
    sha = hashlib.sha256(content).hexdigest()
    I.store_report(main.settings, sha, "global-steel-outlook-2026.pdf", content)
    detail = (f"the report's own first pages state its open release: '{e2_line}' (E2)"
              if e2_line else f"https://{FERRUM}/insights/gso/, a page of {FERRUM}'s own that "
                              "sells nothing and carries no doubt, links this exact file (E1)")
    with main.SessionLocal() as db:
        receipt = Receipt(route=ROUTE_INDUSTRY, source_url=url, final_url=url, sha256=sha,
                          original_sha256=sha, lookup_id="lookup-earlier", kind="industry_report",
                          size_bytes=len(content), outcome="filed", case_id="case-ind-own",
                          checks={"free_release": {"pass": True, "detail": detail}})
        db.add(receipt)
        db.flush()
        row = LibraryEntry(industry_code="steel", country="", countries=[],
                           title="Global Steel Outlook 2026", title_stem="global steel outlook",
                           stems=["global steel outlook"], publisher_host=FERRUM, source_url=url,
                           final_url=url, sha256=sha, size_bytes=len(content),
                           filename="global-steel-outlook-2026.pdf",
                           content_type="application/pdf", period_year=2026,
                           receipt_id=receipt.id, status=status, approved_by=approved_by,
                           held_reason="no_free_release" if status == "held" else None)
        db.add(row)
        db.commit()
        return row.id, sha


@pytest.mark.parametrize("status", ["active", "held"])
def test_the_sweep_withdraws_a_purchasers_copy_and_walls_its_bytes(svc, status):
    """P-O6, the review's probe inverted: an entry filed on "Licensed to: You"
    (E2 by the rule it was read under) is a licensed copy by today's. The
    sweep held it for want of E2, no wall was stored, and a reviewer's
    approval filed the purchaser's copy into every later case. Withdrawn
    now, its bytes are recorded on a copy wall: refused everywhere."""
    from cam.services.retrieval.models import LibraryEntry, PaywallRecord
    entry_id, sha = _round4_entry(cover=[*ROUND4_GSO, "Licensed to: You"], status=status,
                                  e2_line="Licensed to: You")
    main.startup()
    with main.SessionLocal() as db:
        row = db.get(LibraryEntry, entry_id)
        assert row.status == "withdrawn", (row.status, row.held_detail)
        assert "a licensed copy ('Licensed to:')" in row.note
        [wall] = db.query(PaywallRecord).all()
        assert wall.sha256 == sha and sha in (wall.refused_sha256 or [])
    r = svc.post(f"/api/retrieval/library/{entry_id}/approve", json={"note": "looks fine"},
                 headers=REVIEWER)
    assert r.status_code == 409, r.text
    # the wall covers those bytes wherever the library holds them
    from cam.services.retrieval import industry as I
    from cam.common.db import utcnow
    with main.SessionLocal() as db:
        db.add(LibraryEntry(industry_code="cement", publisher_host="metals-insight.example",
                            title="Same bytes", source_url="https://metals-insight.example/x.pdf",
                            sha256=sha, filename="x.pdf", status="held"))
        db.commit()
        other = db.query(LibraryEntry).filter_by(industry_code="cement").one()
        assert I.paywall_covering(db, other, now=utcnow()) is not None


def test_the_sweep_withdraws_an_approved_licensed_copy_but_holds_no_approved_conflict(svc):
    """P-O6 beside P-O2: a licensed copy is a wall, which withdraws an entry a
    reviewer approved; a licence conflict is a doubt, which never moves an
    approved entry back to held. Unapproved, the conflict is held as one."""
    from cam.services.retrieval.models import LibraryEntry
    copy_id, _ = _round4_entry(cover=[*ROUND4_GSO, "Licensed to: Gulf Commercial Bank PJSC"],
                               approved_by="ind-svc-reviewer")
    conflict = [*ROUND4_GSO, "Single-user licence, published free of charge."]
    approved_id, _ = _round4_entry(cover=conflict, approved_by="ind-svc-reviewer",
                                   url=f"https://{FERRUM}/files/a.pdf")
    with main.SessionLocal() as db:            # one file, two entries: another industry's
        src = db.get(LibraryEntry, approved_id)
        db.add(LibraryEntry(industry_code="cement", publisher_host=FERRUM, title=src.title,
                            source_url=src.source_url, final_url=src.final_url,
                            sha256=src.sha256, filename=src.filename,
                            content_type=src.content_type, receipt_id=src.receipt_id,
                            period_year=2026, status="active"))
        db.commit()
    main.startup()
    with main.SessionLocal() as db:
        assert db.get(LibraryEntry, copy_id).status == "withdrawn"
        assert db.get(LibraryEntry, approved_id).status == "active"
        cement = db.query(LibraryEntry).filter_by(industry_code="cement").one()
        assert (cement.status, cement.held_reason) == ("held", "licence_conflict")
        assert "Single-user licence" in cement.held_detail


def test_the_sweep_holds_a_held_entrys_conflict_as_one_and_is_idempotent(svc):
    from cam.services.retrieval.models import LibraryEntry
    entry_id, _ = _round4_entry(cover=[*ROUND4_GSO, "Single-user licence, published free of "
                                                    "charge."], status="held")
    main.startup()
    with main.SessionLocal() as db:
        row = db.get(LibraryEntry, entry_id)
        assert (row.status, row.held_reason) == ("held", "licence_conflict")
        note, detail = row.note, row.held_detail
    main.startup()
    with main.SessionLocal() as db:
        row = db.get(LibraryEntry, entry_id)
        assert (row.note, row.held_detail) == (note, detail)


def test_approve_refuses_bytes_that_read_today_as_a_licensed_copy(svc):
    """P-O6: approve's 409 reads the bytes too, and quotes the marker. With
    no wall stored for them, a held purchaser's copy was approved."""
    from cam.services.retrieval.models import LibraryEntry
    entry_id, _ = _round4_entry(cover=[*ROUND4_GSO, "Prepared for the sole use of Gulf "
                                                    "Commercial Bank PJSC"], status="held")
    # as the approve route meets it: held, and no sweep has run since
    r = svc.post(f"/api/retrieval/library/{entry_id}/approve", json={"note": "fine"},
                 headers=REVIEWER)
    assert r.status_code == 409 and "sole use of" in r.text, r.text
    with main.SessionLocal() as db:
        assert db.get(LibraryEntry, entry_id).status == "held"


def test_the_file_route_never_serves_a_withdrawn_paid_copy(svc):
    """P-O7, the review's probe inverted: a WITHDRAWN entry is a paid report;
    it has no file to the library, and its route says so with a 410. Served,
    the purchaser's copy stayed one click away for any reviewer."""
    from tests.retrieval_harness import html_page
    ferrum = svc.h.publisher(FERRUM).publish()
    svc.h.web.serve(f"{ferrum.root}/insights/gso/", html_page(
        "Global Steel Outlook 2026 — Ferrum Research", "Free to download.",
        links=[(ferrum.report, "Download (PDF)")]))
    svc.h.industry_results = [f"{ferrum.root}/insights/gso/"]
    [filed] = _start(svc).json()["filed"]
    shop = f"{ferrum.root}/shop/item-4711/"
    svc.h.web.serve(shop, "<!doctype html><html><head><title>Global Steel Outlook 2026 — Shop"
                          "</title></head><body><h1>Global Steel Outlook 2026</h1><p>Buy now for "
                          "USD 4,950.</p></body></html>")
    svc.h.industry_results = [shop]
    _start(svc, case_id="case-ind-other", headers=OTHER_ANALYST, refresh=True)
    entry_id = filed["library_entry_id"]
    [listed] = [e for e in svc.get("/api/retrieval/library", headers=REVIEWER).json()["items"]
                if e["id"] == entry_id]
    assert listed["status"] == "withdrawn" and listed["has_file"] is False
    assert listed["bytes_deleted"] is False
    r = svc.get(f"/api/retrieval/library/{entry_id}/file", headers=REVIEWER)
    assert r.status_code == 410, r.text
    assert r.json()["error"]["message"] == \
        "Withdrawn as a paid report; the library does not serve it."
    # retired since, it is still the paid copy a wall took out
    retired = svc.post(f"/api/retrieval/library/{entry_id}/retire", json={"note": "tidy up"},
                       headers=REVIEWER).json()
    assert (retired["status"], retired["has_file"]) == ("retired", False)
    assert svc.get(f"/api/retrieval/library/{entry_id}/file",
                   headers=REVIEWER).status_code == 410


@pytest.mark.parametrize("status", ["held", "active", "stale", "superseded"])
def test_the_file_route_still_serves_every_other_kept_entry(svc, status):
    """P-O7's control: held, active, stale and superseded entries are served."""
    from cam.services.retrieval.models import LibraryEntry
    _ferrum, _lookup, entry = _hold_one(svc)
    with main.SessionLocal() as db:
        db.get(LibraryEntry, entry["id"]).status = status
        db.commit()
    r = svc.get(f"/api/retrieval/library/{entry['id']}/file", headers=REVIEWER)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- round 7

def test_the_sweep_leaves_an_approved_free_report_whose_prose_uses_a_stamps_words(svc):
    """Q-C2, the review's sweep probe inverted: a reviewer approved the free
    report; its foreword says last year's edition "was downloaded by more
    than 20,000 readers". Read as a buyer's stamp at startup, it was
    WITHDRAWN and its bytes walled — and approve, the file route and every
    lookup then refused it, with no way back."""
    from cam.services.retrieval.models import LibraryEntry, PaywallRecord
    entry_id, _ = _round4_entry(cover=[*ROUND4_GSO, "Last year's edition was downloaded by "
                                                    "more than 20,000 readers."],
                                approved_by="ind-svc-reviewer")
    main.startup()
    with main.SessionLocal() as db:
        assert db.get(LibraryEntry, entry_id).status == "active"
        assert db.query(PaywallRecord).count() == 0


def _wall_record(sha: str, *, copy: bool) -> None:
    """A paywall recording `sha`: a copy wall's own bytes, or a page wall
    that refused them (`refused_sha256`), its time long run out."""
    from datetime import timedelta

    from cam.common.db import utcnow
    from cam.services.retrieval.models import PaywallRecord
    with main.SessionLocal() as db:
        db.add(PaywallRecord(site_key=FERRUM, url=f"https://{FERRUM}/shop/gso/", quote="Buy now",
                             urls=[f"https://{FERRUM}/shop/gso/"], stems=[], sold=[], files=[],
                             sha256=sha if copy else None, refused_sha256=[sha],
                             lookup_id="lookup-earlier", met_at=utcnow() - timedelta(days=800),
                             until=utcnow() - timedelta(days=435)))
        db.commit()


@pytest.mark.parametrize("copy", [True, False])
@pytest.mark.parametrize("status", ["retired", "stale", "superseded", "held", "active"])
def test_the_file_route_never_serves_bytes_a_wall_records_whatever_the_entrys_status(svc, status,
                                                                                     copy):
    """Q-O6: bytes a wall refused are a paid report's. Read by the entry's
    status alone, a retired, stale or superseded entry of them was served."""
    entry_id, sha = _round4_entry(cover=ROUND4_GSO, status=status)
    _wall_record(sha, copy=copy)
    r = svc.get(f"/api/retrieval/library/{entry_id}/file", headers=REVIEWER)
    assert r.status_code == 410, r.text
    [listed] = [e for e in svc.get("/api/retrieval/library", headers=REVIEWER).json()["items"]
                if e["id"] == entry_id]
    assert listed["has_file"] is False


def test_the_file_route_never_serves_a_copy_retired_after_withdrawal_before_retired_from(svc):
    """Q-O6, the review's probe inverted: an entry withdrawn and then retired
    before `retired_from` was kept (the column is added empty). Read by the
    column alone, the route served the paid copy."""
    from cam.services.retrieval.models import LibraryEntry
    entry_id, _ = _round4_entry(cover=ROUND4_GSO, status="retired")
    with main.SessionLocal() as db:
        db.get(LibraryEntry, entry_id).note = (
            "withdrawn on 2026-05-02 by industry lookup x: a paywall ('Buy now'), so it is a paid "
            "report and not a free release (R1 check 4) | then retired: sold")
        db.commit()
    assert svc.get(f"/api/retrieval/library/{entry_id}/file",
                   headers=REVIEWER).status_code == 410


@pytest.mark.parametrize("status", ["stale", "superseded"])
def test_the_sweep_withdraws_and_walls_a_stale_or_superseded_purchasers_copy(svc, status):
    """Q-O6, the review's probe inverted: the sweep read only active and held
    entries, so a purchaser's copy since superseded was neither withdrawn nor
    walled, and the file route served it."""
    from cam.services.retrieval.models import LibraryEntry, PaywallRecord
    entry_id, sha = _round4_entry(cover=[*ROUND4_GSO, "Licensed to: Gulf Commercial Bank PJSC"],
                                  status=status)
    free_id, _ = _round4_entry(cover=[*ROUND4_GSO, "Steel prices by region."], status=status,
                               url=f"https://{FERRUM}/files/free.pdf")
    main.startup()
    with main.SessionLocal() as db:
        assert db.get(LibraryEntry, entry_id).status == "withdrawn"
        assert db.get(LibraryEntry, free_id).status == status
        [wall] = db.query(PaywallRecord).all()
        assert sha in (wall.refused_sha256 or [])
    assert svc.get(f"/api/retrieval/library/{entry_id}/file",
                   headers=REVIEWER).status_code == 410
    assert svc.get(f"/api/retrieval/library/{free_id}/file", headers=REVIEWER).status_code == 200
