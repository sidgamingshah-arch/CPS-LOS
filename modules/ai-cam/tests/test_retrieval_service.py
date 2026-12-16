"""The retrieval service's HTTP surface: who may call each route, whose records
they see, and the countries table of human decisions.

Lookups, fallbacks and receipts are case records, scoped the way the document
service scopes cases: an analyst sees their own cases' and no one else's; a
reviewer and an auditor see every case. The register and the review queue name
the companies the bank is examining, so only the roles that read every case
read them. Country changes demand a sign-off reference and record who and when.

The engine runs inline against the fake web of tests/retrieval_harness.py; the
case lookups the service makes to the document service are monkeypatched.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from cam.common.errors import ApiError
from cam.services.retrieval import main
from cam.services.retrieval.models import Country, Lookup
from tests.conftest import make_user_headers
from tests.retrieval_harness import CONTACT, TERMS_SOFT_UNCLEAR, Harness, outcome

OWNER, OTHER = "svc-rtv-owner", "svc-rtv-other"
ANALYST = make_user_headers(OWNER, ["analyst"])
OTHER_ANALYST = make_user_headers(OTHER, ["analyst"])
REVIEWER = make_user_headers("svc-rtv-reviewer", ["reviewer"])
AUDITOR = make_user_headers("svc-rtv-auditor", ["auditor"])
ADMIN = make_user_headers("svc-rtv-admin", ["business_admin"])
IT_ADMIN = make_user_headers("svc-rtv-it", ["it_admin"])

NAME, REGNO, HOST = "Ostwald Ventiltechnik AG", "HRB 314159", "www.ostwald-ventil.example"
CASES = {"case-svc-own": OWNER, "case-svc-other": OTHER}


@pytest.fixture
def svc(tmp_path, monkeypatch):
    """The service app with the engine inline over the fake web."""
    main.startup()
    h = Harness(tmp_path, monkeypatch, sessions=main.SessionLocal)
    monkeypatch.setattr(main, "COLLABORATORS", h.collaborators)
    monkeypatch.setattr(main.settings, "retrieval_run_inline", True)
    # the service's own settings drive its engine: no request leaves unless
    # they name an operator
    monkeypatch.setattr(main.settings, "retrieval_contact", CONTACT)

    def fetch_case(case_id):
        if case_id not in CASES:
            raise ApiError.not_found("case")
        return {"id": case_id, "created_by": CASES[case_id],
                "parties": [{"id": "party-svc-1", "name": NAME, "kind": "borrower"}]}
    monkeypatch.setattr(main.resolver, "fetch_case", fetch_case)
    monkeypatch.setattr(main.resolver, "fetch_case_document_ids",
                        lambda case_id: {d["id"] for d in h.filed if d["case_id"] == case_id}
                        | {"doc-by-hand"})
    with TestClient(main.app) as client:
        client.h = h
        yield client


def _publish(h: Harness, terms: str | None = None, name: str = NAME, regno: str = REGNO,
             host: str = HOST):
    kw = {"terms": terms} if terms else {}
    site = h.site(host, name, regno, **kw).publish()
    h.searches["annual_report"] = [site.page, site.report]
    return site


def _start(client, case_id="case-svc-own", headers=ANALYST, **body):
    payload = {"case_id": case_id, "legal_name": NAME, "country": "DE",
               "registration_number": REGNO, "kinds": ["annual_report"], **body}
    return client.post("/api/retrieval/lookups", json=payload, headers=headers)


# ---------------------------------------------------------------- lookups

def test_an_analyst_runs_a_lookup_on_their_own_case(svc, captured_audit):
    _publish(svc.h)
    resp = _start(svc, party_id="party-svc-1")
    assert resp.status_code == 202, resp.text
    lookup = resp.json()
    assert lookup["status"] == "complete" and lookup["requested_by"] == OWNER
    assert outcome(lookup, "annual_report")["status"] == "retrieved"
    assert svc.h.filed[-1]["meta"]["party_id"] == "party-svc-1"
    assert "retrieval.lookup_started" in [e["action"] for e in captured_audit]
    # the engine's own events go through its audit collaborator
    assert [e["action"] for e in svc.h.audit][-1] == "retrieval.lookup_completed"
    assert svc.h.audit[-1]["case_id"] == "case-svc-own"
    assert svc.h.audit[-1]["principal"].username == OWNER
    started = next(e for e in captured_audit if e["action"] == "retrieval.lookup_started")
    assert started["case_id"] == "case-svc-own" and started["actor"] == OWNER


@pytest.mark.parametrize("headers, status", [
    (OTHER_ANALYST, 403),     # someone else's case
    (ADMIN, 403),             # no retrieval:run
    (AUDITOR, 403),           # reads, never runs
    (IT_ADMIN, 403),
])
def test_who_may_not_start_a_lookup(svc, headers, status):
    assert _start(svc, headers=headers).status_code == status


def test_a_reviewer_may_run_a_lookup_on_any_case(svc):
    _publish(svc.h)
    assert _start(svc, headers=REVIEWER).status_code == 202


@pytest.mark.parametrize("body, fragment", [
    ({"case_id": "case-svc-missing"}, None),
    ({"kinds": ["annual_reports"]}, "unknown kind"),
    ({"lei": "5493001234567890ABCD"}, "LEI"),
    ({"party_id": "party-of-another-case"}, "party"),
    ({"legal_name": "   "}, None),
])
def test_a_lookup_request_is_validated_before_anything_runs(svc, body, fragment):
    resp = _start(svc, **body)
    assert resp.status_code in (404, 422), resp.text
    if fragment:
        assert fragment in resp.text
    assert svc.h.fetchers == []


def test_lookups_are_scoped_to_the_case_owner(svc):
    _publish(svc.h)
    mine = _start(svc).json()
    theirs = _start(svc, case_id="case-svc-other", headers=OTHER_ANALYST).json()

    listed = svc.get("/api/retrieval/lookups", headers=ANALYST).json()["items"]
    ids = {i["id"] for i in listed}
    assert mine["id"] in ids and theirs["id"] not in ids
    assert svc.get(f"/api/retrieval/lookups/{theirs['id']}", headers=ANALYST).status_code == 403
    assert svc.get("/api/retrieval/lookups?case_id=case-svc-other",
                   headers=ANALYST).status_code == 403
    for reader in (REVIEWER, AUDITOR):
        everything = {i["id"] for i in svc.get("/api/retrieval/lookups",
                                               headers=reader).json()["items"]}
        assert {mine["id"], theirs["id"]} <= everything
    assert svc.get("/api/retrieval/lookups", headers=ADMIN).status_code == 403
    assert svc.get("/api/retrieval/lookups/nope", headers=REVIEWER).status_code == 404


# ---------------------------------------------------------------- fallbacks

def test_fallbacks_are_scoped_and_resolved_against_a_document_on_the_case(svc, captured_audit):
    # an entity of its own: the register is shared by every test in this module
    entity = {"legal_name": "Wendland Armaturen AG", "registration_number": "HRB 271828"}
    lookup = _start(svc, kinds=["esg_report", "earnings_call"], **entity).json()
    other = _start(svc, case_id="case-svc-other", headers=OTHER_ANALYST,
                   kinds=["esg_report"], **entity).json()
    mine = svc.get("/api/retrieval/fallbacks?case_id=case-svc-own&status=open",
                   headers=ANALYST).json()["items"]
    mine = [f for f in mine if f["lookup_id"] == lookup["id"]]
    assert len(mine) == 2, mine
    assert all(f["reason_code"] == "no_candidate" for f in mine), mine
    listed = {f["id"] for f in svc.get("/api/retrieval/fallbacks",
                                       headers=ANALYST).json()["items"]}
    assert not any(f["lookup_id"] == other["id"] for f in
                   svc.get("/api/retrieval/fallbacks", headers=ANALYST).json()["items"])
    assert {f["id"] for f in mine} <= listed

    esg, call = mine
    path = f"/api/retrieval/fallbacks/{esg['id']}/resolve"
    assert svc.post(path, json={"document_id": "doc-not-on-case"},
                    headers=ANALYST).status_code == 422
    assert svc.post(path, json={}, headers=ANALYST).status_code == 422
    assert svc.post(path, json={"dismiss": True}, headers=OTHER_ANALYST).status_code == 403
    assert svc.post(path, json={"dismiss": True}, headers=AUDITOR).status_code == 403
    done = svc.post(path, json={"document_id": "doc-by-hand", "note": "fetched by hand"},
                    headers=ANALYST)
    assert done.status_code == 200 and done.json()["status"] == "resolved"
    assert done.json()["resolved_by"] == OWNER
    assert svc.post(path, json={"dismiss": True}, headers=ANALYST).status_code == 409
    dismissed = svc.post(f"/api/retrieval/fallbacks/{call['id']}/resolve",
                         json={"dismiss": True}, headers=REVIEWER)
    assert dismissed.json()["status"] == "dismissed"
    actions = [e["action"] for e in captured_audit]
    assert "retrieval.fallback_resolved" in actions and "retrieval.fallback_dismissed" in actions
    created = [e for e in svc.h.audit if e["action"] == "retrieval.fallback_created"]
    assert created and all(e["case_id"] for e in created)


# ---------------------------------------------------------------- the queue and the register

def test_the_queue_and_the_register_are_for_the_roles_that_read_every_case(svc):
    for path in ("/api/retrieval/review-queue", "/api/retrieval/register"):
        for reader in (REVIEWER, AUDITOR):
            assert svc.get(path, headers=reader).status_code == 200, path
        for outsider in (ANALYST, ADMIN, IT_ADMIN):
            assert svc.get(path, headers=outsider).status_code == 403, path


def test_only_a_reviewer_decides_and_an_exchange_cannot_be_allowed(svc, captured_audit):
    entity = {"legal_name": "Lindqvist Hydraulik AG", "registration_number": "HRB 161803"}
    host = "www.lindqvist-hydraulik.example"
    _publish(svc.h, terms=TERMS_SOFT_UNCLEAR, name=entity["legal_name"],
             regno=entity["registration_number"], host=host)
    lookup = _start(svc, **entity).json()
    [item] = [i for i in svc.get("/api/retrieval/review-queue",
                                 headers=AUDITOR).json()["items"]
              if i["lookup_id"] == lookup["id"]]
    decide = "/api/retrieval/review-queue/decide"
    ok = {"decisions": [{"id": item["id"], "verdict": "allowed"}]}
    assert svc.post(decide, json=ok, headers=AUDITOR).status_code == 403
    assert svc.post(decide, json=ok, headers=ANALYST).status_code == 403
    assert svc.post(decide, json=ok, headers=ADMIN).status_code == 403
    exchange = {"decisions": [{"id": item["id"], "verdict": "allowed",
                               "allowed_hosts": ["www.bseindia.com"]}]}
    refused = svc.post(decide, json=exchange, headers=REVIEWER)
    assert refused.status_code == 422 and "bseindia" in refused.text
    bad = {"decisions": [{"id": item["id"], "verdict": "probably fine"}]}
    assert svc.post(decide, json=bad, headers=REVIEWER).status_code == 422

    resp = svc.post(decide, json={"decisions": [{"id": item["id"], "verdict": "allowed",
                                                 "allowed_hosts": ["cdn.ostwald-files.example"],
                                                 "note": "read the German terms"}]},
                    headers=REVIEWER)
    assert resp.status_code == 200, resp.text
    [decided] = resp.json()["items"]
    assert decided["verdict"] == "allowed" and decided["decided_by"] == "svc-rtv-reviewer"
    assert svc.post(decide, json=ok, headers=REVIEWER).status_code == 409
    entries = svc.get("/api/retrieval/register", headers=AUDITOR).json()["items"]
    [entry] = [e for e in entries if e["site_host"] == host]
    assert entry["allowed_hosts"] == ["cdn.ostwald-files.example"]
    assert entry["verdict_source"] == "reviewer"
    reviewed = [e for e in captured_audit if e["action"] == "retrieval.site_reviewed"]
    assert reviewed and reviewed[-1]["case_id"] == "case-svc-own"


# ---------------------------------------------------------------- receipts

def test_receipts_are_scoped_to_the_case_owner(svc):
    _publish(svc.h)
    lookup = _start(svc).json()
    receipt_id = outcome(lookup, "annual_report")["receipt_id"]
    document_id = outcome(lookup, "annual_report")["document_id"]
    assert svc.get(f"/api/retrieval/receipts/{receipt_id}", headers=ANALYST).status_code == 200
    assert svc.get(f"/api/retrieval/receipts/{receipt_id}",
                   headers=OTHER_ANALYST).status_code == 403
    assert svc.get(f"/api/retrieval/receipts/{receipt_id}", headers=AUDITOR).status_code == 200
    assert svc.get(f"/api/retrieval/receipts/{receipt_id}", headers=ADMIN).status_code == 403
    by_doc = svc.get(f"/api/retrieval/receipts?document_id={document_id}",
                     headers=ANALYST).json()["items"]
    assert receipt_id in {r["id"] for r in by_doc}
    assert svc.get(f"/api/retrieval/receipts?document_id={document_id}",
                   headers=OTHER_ANALYST).json()["items"] == []
    assert svc.get("/api/retrieval/receipts", headers=AUDITOR).status_code == 422


# ---------------------------------------------------------------- countries

def test_the_countries_table_shows_the_overlay_without_writing_it(svc, monkeypatch):
    for who in (ANALYST, REVIEWER, ADMIN):
        assert svc.get("/api/retrieval/countries", headers=who).status_code == 200
    assert svc.get("/api/retrieval/countries", headers=AUDITOR).status_code == 403
    body = svc.get("/api/retrieval/countries", headers=ADMIN).json()
    assert body["edition"].startswith("IMF World Economic Outlook, 2026")
    assert set(body["questions"]) == {"q1", "q2", "q3", "q4", "q5", "q6"}
    assert len(body["countries"]) == 50
    # tests run in dev mode, so the overlay is on: effective, never stored
    assert body["demo_clear_all"] is True
    peru = next(c for c in body["countries"] if c["iso2"] == "PE")
    assert peru["effective_cleared"] is True and peru["cleared"] is False
    assert peru["clearance"] == "demo_default"
    monkeypatch.setattr(main.settings, "retrieval_demo_clear_all", False)
    body = svc.get("/api/retrieval/countries", headers=ADMIN).json()
    peru = next(c for c in body["countries"] if c["iso2"] == "PE")
    assert body["demo_clear_all"] is False and peru["clearance"] == "none"


@pytest.mark.parametrize("change", [{"group": "no_free_feed"}, {"cleared": True},
                                    {"feed_confirmed": True},
                                    {"classification": {"q1": "no"}}])
def test_a_country_change_without_a_sign_off_is_refused(svc, change):
    resp = svc.patch("/api/retrieval/countries/CL", json=change, headers=ADMIN)
    assert resp.status_code == 422 and "signoff_ref" in resp.text
    blank = svc.patch("/api/retrieval/countries/CL", json={**change, "signoff_ref": "  "},
                      headers=ADMIN)
    assert blank.status_code == 422


def test_a_country_change_records_who_when_and_on_whose_word_and_survives_a_restart(
        svc, captured_audit):
    for who in (ANALYST, REVIEWER, AUDITOR):
        assert svc.patch("/api/retrieval/countries/CL", json={
            "cleared": True, "signoff_ref": "LEGAL-CL-1"}, headers=who).status_code == 403
    resp = svc.patch("/api/retrieval/countries/CL", json={
        "cleared": True, "group": "no_free_feed",
        "classification": {"q1": "No free official feed.", "q6": "None."},
        "signoff_ref": "LEGAL-CL-2026-014"}, headers=ADMIN)
    assert resp.status_code == 200, resp.text
    chile = resp.json()
    assert chile["cleared"] is True and chile["group"] == "no_free_feed"
    assert chile["cleared_by"] == "svc-rtv-admin" and chile["cleared_at"]
    assert chile["signoff_ref"] == "LEGAL-CL-2026-014"
    assert chile["classification"]["q1"] == "No free official feed."
    [history] = chile["history"][-1:]
    assert history["by"] == "svc-rtv-admin" and history["signoff_ref"] == "LEGAL-CL-2026-014"
    assert history["changes"]["cleared"] == [False, True]
    [event] = [e for e in captured_audit if e["action"] == "settings.retrieval_country_updated"]
    assert event["entity_id"] == "CL" and event["case_id"] is None
    assert event["detail"]["signoff_ref"] == "LEGAL-CL-2026-014"

    # a restart seeds missing rows only: the decision stands
    main.startup()
    with TestClient(main.app):
        pass
    with main.SessionLocal() as db:
        row = db.get(Country, "CL")
        assert row.cleared is True and row.group == "no_free_feed"


def test_a_country_change_is_validated(svc):
    sign = {"signoff_ref": "LEGAL-X"}
    assert svc.patch("/api/retrieval/countries/XX", json={"cleared": True, **sign},
                     headers=ADMIN).status_code == 404
    assert svc.patch("/api/retrieval/countries/CO", json={"group": "official_feed", **sign},
                     headers=ADMIN).status_code == 422
    assert svc.patch("/api/retrieval/countries/CO", json={"feed_confirmed": True, **sign},
                     headers=ADMIN).status_code == 422
    assert svc.patch("/api/retrieval/countries/CO", json={"group": "elsewhere", **sign},
                     headers=ADMIN).status_code == 422
    assert svc.patch("/api/retrieval/countries/CO", json={"classification": {"q7": "?"}, **sign},
                     headers=ADMIN).status_code == 422
    # "UK" finds the United Kingdom
    resp = svc.patch("/api/retrieval/countries/uk", json={"classification": {
        "q2": "Companies House terms allow API access."}, **sign}, headers=ADMIN)
    assert resp.status_code == 200 and resp.json()["iso2"] == "GB"


# ---------------------------------------------------------------- stats

def test_the_stats_are_business_admins_and_count_each_outcome(svc):
    _publish(svc.h)
    before = {r["iso2"]: r for r in svc.get("/api/retrieval/stats",
                                            headers=ADMIN).json()["by_country"]}["DE"]
    _start(svc)                                            # automated
    _start(svc, kinds=["annual_report", "esg_report"])     # partial
    body = svc.get("/api/retrieval/stats", headers=ADMIN).json()
    de = {r["iso2"]: r for r in body["by_country"]}["DE"]
    assert de["lookups"] == before["lookups"] + 2
    assert de["automated"] == before["automated"] + 1
    assert de["partial"] == before["partial"] + 1
    assert 0 < de["fallback_share"] <= 1 and len(body["by_country"]) == 50
    for outsider in (ANALYST, REVIEWER, AUDITOR):
        assert svc.get("/api/retrieval/stats", headers=outsider).status_code == 403


# ---------------------------------------------------------------- restarts

def test_a_lookup_interrupted_by_a_restart_is_marked_failed(svc):
    with main.SessionLocal() as db:
        db.add(Lookup(id="lookup-svc-interrupted", case_id="case-svc-own",
                      requested_by=OWNER, case_owner=OWNER, status="running", kinds=[],
                      request={}, entity={}))
        db.commit()
    main.startup()
    row = svc.get("/api/retrieval/lookups/lookup-svc-interrupted", headers=ANALYST).json()
    assert row["status"] == "failed" and "restarted" in row["notes"][-1]



# ---------------------------------------------------------------- the real filer

class _Borrowed:
    """A client lent to `with gateway_client(...) as c:` and not closed by it."""

    def __init__(self, client):
        self.client = client

    def __enter__(self):
        return self.client

    def __exit__(self, *exc):
        return False


def test_a_lookup_files_through_the_document_services_own_route(tmp_path, monkeypatch,
                                                                captured_audit):
    """The engine's real filer (resolver.file_document) against the document
    service's real filing route, the gateway hop replaced by the app itself: the
    multipart shape and the meta the engine sends are the ones the route takes,
    and a second lookup of the same bytes finds them already on the case."""
    from cam.services.document import main as doc_main
    from cam.services.document import vaf
    from cam.services.retrieval import resolver

    monkeypatch.setattr(vaf, "classify_document", lambda *a, **kw: None)
    monkeypatch.setattr(vaf, "fetch_rag_mode", lambda: "off")
    monkeypatch.setattr(doc_main, "fetch_published_doctype_codes", lambda: None)
    owner = make_user_headers("svc-rtv-filer", ["analyst"])
    with TestClient(doc_main.app) as docs:
        case = docs.post("/api/cases", json={
            "borrower_name": "Rasmussen Kranbau AG", "segment": "corporate",
            "relationship": "ntb", "industry_code": "IND-ENGINEERING"}, headers=owner)
        assert case.status_code == 201, case.text
        case_id = case.json()["id"]
        monkeypatch.setattr(resolver, "gateway_client",
                            lambda settings, timeout=None: _Borrowed(docs))
        h = Harness(tmp_path, monkeypatch)
        h.engine.c.file_document = resolver.file_document
        h.engine.c.case_document_ids = resolver.fetch_case_document_ids
        h.clear("DE")
        name, regno = "Rasmussen Kranbau AG", "HRB 662607"
        site = h.site("www.rasmussen-kranbau.example", name, regno).publish()
        h.searches["annual_report"] = [site.page, site.report]
        request = {"legal_name": name, "country": "DE", "registration_number": regno}

        lookup = h.lookup(case_id=case_id, kinds=["annual_report", "audited_financials"],
                          **request)
        assert lookup["status"] == "complete", lookup
        document_id = outcome(lookup, "annual_report")["document_id"]
        listed = docs.get(f"/api/cases/{case_id}/documents", headers=owner).json()
        [document] = [d for d in listed if d["id"] == document_id]
        assert document["origin"] == "retrieved" and document["status"] == "ready"
        assert [(t["doctype_code"], t["period_label"]) for t in document["tags"]] == \
            [("annual_report", "FY2025")]
        filed = [e for e in captured_audit if e["action"] == "document.retrieved"]
        assert filed[-1]["detail"]["source_url"] == site.report
        assert filed[-1]["detail"]["lookup_id"] == lookup["id"]

        again = h.lookup(case_id=case_id, kinds=["annual_report"], **request)
        assert outcome(again, "annual_report")["document_id"] == document_id
        assert len([d for d in docs.get(f"/api/cases/{case_id}/documents",
                                        headers=owner).json()
                    if d["origin"] == "retrieved"]) == 1


# ---------------------------------------------------------------- ids stay ids
# The service calls the gateway under its OWN token, so an id that is not an id
# is a path the service walks for the caller: "../../api/genai/read-terms#" as
# a case_id sent a service-token GET to the read-terms route, and the filer a
# service-token POST to the audit trail.

TRAVERSALS = ["../../api/genai/read-terms#", "..", "case/../../x", "case id", "a" * 65]


@pytest.mark.parametrize("case_id", TRAVERSALS)
def test_a_case_id_that_is_not_an_id_is_refused_before_the_gateway_is_asked(svc, monkeypatch,
                                                                            case_id):
    asked: list[str] = []
    monkeypatch.setattr(main.resolver, "fetch_case",
                        lambda cid: asked.append(cid) or {"id": cid, "created_by": OWNER,
                                                          "parties": []})
    assert _start(svc, case_id=case_id).status_code == 422
    for path, who in (("/api/retrieval/lookups", ANALYST), ("/api/retrieval/fallbacks", ANALYST),
                      ("/api/retrieval/receipts", AUDITOR)):
        resp = svc.get(path, params={"case_id": case_id}, headers=who)
        assert resp.status_code == 422, (path, resp.status_code, resp.text)
    resp = svc.get("/api/retrieval/receipts", params={"document_id": case_id}, headers=AUDITOR)
    assert resp.status_code == 422
    assert asked == [] and svc.h.fetchers == []


def test_the_resolver_never_lets_an_id_out_of_its_path_segment(monkeypatch):
    import httpx

    from cam.services.retrieval import resolver
    seen: list[tuple[str, str]] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.raw_path.decode("ascii")))
        return httpx.Response(200, json={"id": "x", "created_by": OWNER, "parties": []})

    monkeypatch.setattr(resolver, "gateway_client", lambda s, timeout=30.0: httpx.Client(
        base_url=s.gateway_url, transport=httpx.MockTransport(record)))
    for bad in TRAVERSALS:
        with pytest.raises(ValueError):
            resolver.file_document(bad, filename="x.txt", content=b"x",
                                   content_type="text/plain", meta={})
        with pytest.raises(ValueError):
            resolver.fetch_case(bad)
        assert resolver.fetch_case_document_ids(bad) is None
    assert seen == []
    resolver.fetch_case("1b4e28ba-2fa1-11d2-883f-0016d3cca427")
    assert seen == [("GET", "/api/cases/1b4e28ba-2fa1-11d2-883f-0016d3cca427")]


# ---------------------------------------------------------------- an existing database
OLD_RECEIPTS = """CREATE TABLE receipts (
    id VARCHAR(36) NOT NULL, lookup_id VARCHAR(36) NOT NULL, case_id VARCHAR(36) NOT NULL,
    case_owner VARCHAR(64) NOT NULL, document_id VARCHAR(36) NOT NULL,
    country VARCHAR(2) NOT NULL, kind VARCHAR(32) NOT NULL, kinds JSON NOT NULL,
    route VARCHAR(16) NOT NULL, feed VARCHAR(32), source_url VARCHAR(2048) NOT NULL,
    final_url VARCHAR(2048) NOT NULL, sha256 VARCHAR(64) NOT NULL,
    original_sha256 VARCHAR(64) NOT NULL, size_bytes INTEGER NOT NULL,
    filed_as VARCHAR(16) NOT NULL, terms_url VARCHAR(2048), terms_text TEXT,
    terms_sha256 VARCHAR(64), terms_verdict VARCHAR(16), robots_url VARCHAR(2048),
    robots_text TEXT, robots_sha256 VARCHAR(64), robots_status VARCHAR(16), policy_text TEXT,
    checks JSON NOT NULL, clearance VARCHAR(16), fetched_at DATETIME NOT NULL,
    created_at DATETIME NOT NULL, PRIMARY KEY (id))"""


def test_a_receipts_table_from_an_earlier_build_takes_a_receipt_that_filed_nothing(
        tmp_path, monkeypatch):
    """`create_all` never alters a table. On a database an earlier build made,
    `document_id` is NOT NULL and `outcome` / `terms_read_at` do not exist, so
    the first unfiled download's receipt failed to write and took the lookup's
    record down with it. The tests build tables fresh and could not see it."""
    from sqlalchemy import inspect, text

    from cam.common.db import make_engine, make_session_factory
    from cam.services.retrieval.models import Receipt

    engine = make_engine(f"sqlite:///{tmp_path}/earlier-build.db")
    with engine.begin() as conn:
        conn.execute(text(OLD_RECEIPTS))
        for column in ("lookup_id", "case_id", "case_owner", "sha256", "document_id"):
            conn.execute(text(f"CREATE INDEX ix_receipts_{column} ON receipts ({column})"))
        conn.execute(text(
            "INSERT INTO receipts VALUES ('r-old', 'l-old', 'c-old', 'owner', 'd-old', 'DE', "
            "'annual_report', '[\"annual_report\"]', 'company_site', NULL, "
            "'https://x.example/a.pdf', 'https://x.example/a.pdf', 'aa', 'aa', 1, 'original', "
            "NULL, NULL, NULL, NULL, NULL, "
            "NULL, NULL, NULL, NULL, '{}', 'signoff', '2026-01-02 03:04:05', "
            "'2026-01-02 03:04:05')"))
    monkeypatch.setattr(main, "db_engine", engine)
    monkeypatch.setattr(main, "SessionLocal", make_session_factory(engine))

    main.startup()
    main.startup()          # and again: every startup runs it

    columns = {c["name"]: c for c in inspect(engine).get_columns("receipts")}
    assert {"outcome", "terms_read_at"} <= set(columns)
    assert columns["document_id"]["nullable"] is True
    with main.SessionLocal() as db:
        db.add(Receipt(lookup_id="l-new", case_id="c-new", document_id=None, kind="esg_report",
                       route="company_site", source_url="https://x.example/b.pdf", sha256="bb",
                       original_sha256="bb", outcome="unconfirmed"))
        db.commit()
        old = db.get(Receipt, "r-old").to_dict()
        assert old["document_id"] == "d-old" and old["source_url"] == "https://x.example/a.pdf"
        assert db.query(Receipt).count() == 2
    indexes = {ix["name"] for ix in inspect(engine).get_indexes("receipts")}
    assert "ix_receipts_case_id" in indexes and "ix_receipts_document_id" in indexes


# The barrier_records table as the build before the cool-down made it.
OLD_BARRIER_RECORDS = """CREATE TABLE barrier_records (
    id VARCHAR(36) NOT NULL, host VARCHAR(253) NOT NULL, site_host VARCHAR(253) NOT NULL,
    kind VARCHAR(16) NOT NULL, reason_code VARCHAR(32) NOT NULL, url VARCHAR(2048) NOT NULL,
    status INTEGER, detail TEXT NOT NULL, lookup_id VARCHAR(36) NOT NULL,
    case_id VARCHAR(36) NOT NULL, entity_key VARCHAR(160) NOT NULL,
    review_item_id VARCHAR(36), met_at DATETIME NOT NULL, PRIMARY KEY (id))"""


def test_a_barrier_records_table_from_an_earlier_build_takes_a_cool_down(tmp_path, monkeypatch):
    """The cool-down is two new columns on a table the build before made. Not
    added at startup, the barrier memory could not be read, so every request
    was refused unsent — GLEIF "could not be asked", SerpApi "could not be
    searched" — and every lookup fell back with nothing tried, a 429 never
    even met to be remembered."""
    import httpx
    from sqlalchemy import inspect, text

    from cam.common.db import make_engine, make_session_factory
    from cam.services.retrieval.models import BarrierRecord

    engine = make_engine(f"sqlite:///{tmp_path}/earlier-build.db")
    with engine.begin() as conn:
        conn.execute(text(OLD_BARRIER_RECORDS))
    monkeypatch.setattr(main, "db_engine", engine)
    monkeypatch.setattr(main, "SessionLocal", make_session_factory(engine))
    main.startup()
    main.startup()          # and again: every startup runs it

    columns = {c["name"] for c in inspect(engine).get_columns("barrier_records")}
    assert {"cool_until", "cool_basis"} <= columns
    h = Harness(tmp_path, monkeypatch, sessions=main.SessionLocal)
    h.clear("DE")
    h.web.handle("https://api.gleif.org/api/v1/lei-records",
                 lambda request: httpx.Response(429, text="slow down"))
    lookup = h.lookup(legal_name=NAME, country="DE", registration_number=REGNO,
                      kinds=["annual_report"])
    # GLEIF's refusal stops nothing (ruling R5-6): the lookup went on without
    # it, and GLEIF's cool-down is kept in the migrated columns.
    assert any("GLEIF refused the request" in n for n in lookup["notes"]), lookup["notes"]
    [record] = h.rows(BarrierRecord)
    assert record["host"] == "api.gleif.org" and record["cool_until"], record


# ---------------------------------------------------------------- a receipt that filed nothing
def test_a_receipt_for_a_download_that_filed_nothing_opens_from_the_case_cards_lookup(svc):
    """The case card reads the case's lookups and opens a receipt by the id its
    outcome names; the documents list opens receipts by document. A download
    that was not filed has no document, so unless the kind's outcome names its
    receipt, the record of that request is unreachable from the SPA."""
    from tests.retrieval_harness import make_pdf
    name, regno, host = "Kranichfeld Leitwerk AG", "HRB 577215", "www.kranichfeld-leitwerk.example"
    site = _publish(svc.h, name=name, regno=regno, host=host)
    svc.h.web.serve(site.report, make_pdf([name, "Annual Report 2025 - Highlights",
                                           f"Registered number {regno}"],
                                          f"{name} highlights of the year.", 2),
                    content_type="application/pdf")
    started = _start(svc, legal_name=name, registration_number=regno).json()

    listed = svc.get("/api/retrieval/lookups?case_id=case-svc-own", headers=ANALYST).json()
    [lookup] = [i for i in listed["items"] if i["id"] == started["id"]]
    result = outcome(lookup, "annual_report")
    assert result["reason_code"] == "document_unconfirmed" and result["receipt_id"], result
    receipt = svc.get(f"/api/retrieval/receipts/{result['receipt_id']}", headers=ANALYST)
    assert receipt.status_code == 200, receipt.text
    body = receipt.json()
    assert body["outcome"] == "unconfirmed" and body["document_id"] is None
    assert body["source_url"] == site.report and body["lookup_id"] == lookup["id"]
    assert svc.get(f"/api/retrieval/receipts/{result['receipt_id']}",
                   headers=OTHER_ANALYST).status_code == 403


# ---------------------------------------------------------------- a reviewer cannot lower the bar
def _queued(svc, lookup_id: str) -> dict:
    [item] = [i for i in svc.get("/api/retrieval/review-queue?status=all",
                                 headers=REVIEWER).json()["items"] if i["lookup_id"] == lookup_id]
    return item


def test_allowed_is_refused_on_an_item_whose_terms_forbid_robots(svc):
    """G7: a reviewer's "allowed" never covers terms that forbid robots. The
    route accepted it anyway, the next lookup ended terms_forbidden and opened
    the item again, and the queue the reviewer had cleared never stayed clear;
    the register showed "allowed (reviewer)" beside terms "forbidden"."""
    from tests.retrieval_harness import TERMS_FORBIDDEN
    forbidden = {"legal_name": "Sperrklinke Antriebe AG", "registration_number": "HRB 707070"}
    unclear = {"legal_name": "Zaunkoenig Antriebe AG", "registration_number": "HRB 717171"}
    _publish(svc.h, terms=TERMS_FORBIDDEN, name=forbidden["legal_name"],
             regno=forbidden["registration_number"], host="www.sperrklinke-antriebe.example")
    no = _start(svc, **forbidden).json()
    assert outcome(no, "annual_report")["reason_code"] == "terms_forbidden"
    _publish(svc.h, terms=TERMS_SOFT_UNCLEAR, name=unclear["legal_name"],
             regno=unclear["registration_number"], host="www.zaunkoenig-antriebe.example")
    maybe = _start(svc, **unclear).json()
    no_item, maybe_item = _queued(svc, no["id"]), _queued(svc, maybe["id"])
    decide = "/api/retrieval/review-queue/decide"

    # a batch carrying one such verdict is refused whole: nothing is recorded
    both = {"decisions": [{"id": maybe_item["id"], "verdict": "allowed"},
                          {"id": no_item["id"], "verdict": "allowed"}]}
    refused = svc.post(decide, json=both, headers=REVIEWER)
    assert refused.status_code == 422, refused.text
    assert "forbid" in refused.text and "www.sperrklinke-antriebe.example" in refused.text
    assert _queued(svc, no["id"])["status"] == _queued(svc, maybe["id"])["status"] == "open"
    assert not [e for e in svc.get("/api/retrieval/register", headers=REVIEWER).json()["items"]
                if e.get("site_host") == "www.sperrklinke-antriebe.example"]

    # unclear terms are exactly what a reviewer may settle
    ok = svc.post(decide, json={"decisions": [{"id": maybe_item["id"], "verdict": "allowed"}]},
                  headers=REVIEWER)
    assert ok.status_code == 200, ok.text


@pytest.mark.parametrize("verdict", ["manual", "not_entity"])
def test_manual_and_not_entity_remain_open_to_an_item_whose_terms_forbid_robots(svc, verdict):
    from tests.retrieval_harness import TERMS_FORBIDDEN
    name = f"Riegel {verdict.replace('_', ' ').title().replace(' ', '')} Antriebe AG"
    regno = "HRB 727272" if verdict == "manual" else "HRB 737373"
    host = f"www.riegel-{verdict.replace('_', '-')}.example"
    _publish(svc.h, terms=TERMS_FORBIDDEN, name=name, regno=regno, host=host)
    lookup = _start(svc, legal_name=name, registration_number=regno).json()
    item = _queued(svc, lookup["id"])
    resp = svc.post("/api/retrieval/review-queue/decide", headers=REVIEWER,
                    json={"decisions": [{"id": item["id"], "verdict": verdict}]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["items"][0]["verdict"] == verdict


# ---------------------------------------------------------------- a barrier is remembered, end to end
def test_a_429_is_remembered_until_a_reviewer_decides_and_met_again_reopens_review(svc):
    """§5 and §6 layer 2 through the routes the SPA uses: a site that answered
    429 is not asked again because the analyst pressed the button again —
    neither its robots.txt nor its page — while its review item is open. A
    reviewer's decision lets fetching resume; the same 429 stops it again and
    puts the site back in the queue, where it is remembered again."""
    name, regno, host = "Drosselgasse Fluidtechnik AG", "HRB 747474", "www.drosselgasse-fluid.example"
    site = _publish(svc.h, name=name, regno=regno, host=host)
    svc.h.web.serve(site.page, "slow down", status=429, headers={"retry-after": "120"})
    web = svc.h.web

    def run() -> tuple[dict, list[str]]:
        before = len(web.sent)
        started = _start(svc, legal_name=name, registration_number=regno,
                         kinds=["annual_report", "audited_financials"]).json()
        return started, [str(r.url) for r in web.sent[before:] if r.url.host == host]

    def open_items() -> list[dict]:
        return [i for i in svc.get("/api/retrieval/review-queue", headers=REVIEWER).json()["items"]
                if i["site_host"] == host]

    first, sent = run()
    assert first["status"] == "blocked" and site.page in sent
    [item] = open_items()
    assert item["reason_code"] == "barrier_rate_limited"

    second, sent = run()
    assert sent == []
    assert second["status"] == "blocked"
    result = outcome(second, "annual_report")
    assert result["reason_code"] == "barrier_rate_limited", result
    assert "awaiting a reviewer" in result["reason"] and host in result["reason"], result
    assert [i["id"] for i in open_items()] == [item["id"]]
    # the analyst's pile still says what to fetch by hand, and why
    fallbacks = svc.get("/api/retrieval/fallbacks?case_id=case-svc-own&status=open",
                        headers=ANALYST).json()["items"]
    assert {f["reason_code"] for f in fallbacks if f["lookup_id"] == second["id"]} == \
        {"barrier_rate_limited"}

    decided = svc.post("/api/retrieval/review-queue/decide", headers=REVIEWER,
                       json={"decisions": [{"id": item["id"], "verdict": "allowed"}]})
    assert decided.status_code == 200, decided.text
    assert open_items() == []

    third, sent = run()
    assert sent, "a decided item lets automated fetching resume"
    assert third["status"] == "blocked"
    [reopened] = open_items()
    assert reopened["id"] != item["id"] and reopened["lookup_id"] == third["id"]

    _fourth, sent = run()
    assert sent == []
