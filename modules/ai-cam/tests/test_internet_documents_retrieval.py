"""The one admin switch for documents from the internet (ADR-0042), as the
retrieval service and the document service enforce it.

Off — or unreadable, which is read as off — nothing is sent: GLEIF, the
registry feeds, the searches that find documents, robots.txt, terms, company
and publisher pages and files. Nothing fetched is kept in the industry library
or filed into a case, and the library's stored copies are neither filed nor
opened; they are kept, and so is every receipt. Each layer holds where the
others do not:

  the lookup routes  refuse before a row or an event is written, the
                     industry route even when the library alone would answer
  every send         a lookup already running stops at its next request, as
                     it stops for a missing operator contact: the switch's
                     reason, no analyst fallback, no review item, no barrier
  storing, filing    a lookup the switch stopped files and keeps nothing it
                     fetched, and still writes the receipts of what it sent
  the library        lists (and its validity hook writes nothing), opens,
                     approves and rejects nothing; retires what is not held
  document service   files nothing retrieved, whatever retrieval read

The memo connectors are another switch and read none of this.

Every request goes through a real PoliteFetcher over the fake web of
tests/retrieval_harness.py; conftest stubs the switch ON for every other suite.
"""
from __future__ import annotations

import dataclasses
import hashlib
import io
import json
import pathlib

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from cam.common.errors import ApiError
from cam.services.document import resolver as doc_resolver
from cam.services.retrieval import engine as E
from cam.services.retrieval import industry as I
from cam.services.retrieval import main, resolver
from cam.services.retrieval.models import (SWITCH_STOPPED, BarrierRecord, CountryStat,
                                           IndustryLookup, LibraryEntry, LibraryLink, Lookup,
                                           ReviewItem, stopped_by_switch)
from tests.conftest import make_service_headers, make_user_headers
from tests.industry_harness import STEEL, IndustryHarness
from tests.retrieval_harness import CONTACT, Harness, SecRegistrant, make_pdf, outcome

# the readers as the modules define them, before conftest stubs them per test
REAL_SWITCH = getattr(resolver, "fetch_internet_documents_enabled", None)
REAL_DOC_SWITCH = getattr(doc_resolver, "fetch_internet_documents_enabled", None)

OFF = "internet_documents_off"
OFF_MESSAGE = ("Fetching documents from the internet is switched off. A business admin can "
               "switch it on under Masters > Settings.")
ROOT = pathlib.Path(__file__).resolve().parents[1]

OWNER = "idoc-rtv-owner"
ANALYST = make_user_headers(OWNER, ["analyst"])
REVIEWER = make_user_headers("idoc-rtv-reviewer", ["reviewer"])
AUDITOR = make_user_headers("idoc-rtv-auditor", ["auditor"])
ADMIN = make_user_headers("idoc-rtv-admin", ["business_admin"])
CASES = {"case-idoc-own": OWNER, "case-idoc-b": OWNER}

NAME, REGNO, HOST = "Wendelin Armaturen AG", "HRB 271828", "www.wendelin-armaturen.example"
FERRUM, METALS, GULF = "ferrum-research.example", "metals-insight.example", \
    "gulf-industry-review.example"


def _unreadable():
    raise getattr(resolver, "SwitchUnreadable", RuntimeError)("master-config did not answer")


def _answer(state: str):
    """The master's answer: "on", "off" or "unreadable"."""
    if state == "unreadable":
        return _unreadable
    return lambda: state == "on"


def _switch(monkeypatch, state: str) -> None:
    """The retrieval service's read of the switch, for the routes."""
    monkeypatch.setattr(resolver, "fetch_internet_documents_enabled", _answer(state),
                        raising=False)


def _until(condition):
    """A switch that is on until `condition()` holds, then off: read before
    every request, it goes off at the next request after the one that made
    `condition` true."""
    return lambda: not condition()


# ================================================================ the reader

@pytest.fixture
def reader(monkeypatch):
    """The resolver's own read of the switch, against a fake gateway answer."""
    reset = getattr(resolver, "reset_internet_documents_cache", lambda: None)
    reset()
    calls: list[tuple[str, float]] = []
    state = {"body": {"enabled": True}, "now": 1000.0}

    def get(path, what, timeout=30.0):
        calls.append((path, timeout))
        body = state["body"]
        if isinstance(body, Exception):
            raise body
        return body
    monkeypatch.setattr(resolver, "_get", get)
    monkeypatch.setattr(resolver, "_clock", lambda: state["now"], raising=False)
    yield calls, state
    reset()


def test_the_reader_asks_the_lightweight_route_and_only_true_is_on(reader):
    calls, state = reader
    assert REAL_SWITCH() is True
    assert calls == [("/api/masters/settings/internet-documents", 3.0)]
    state["body"] = {"enabled": False}
    resolver.reset_internet_documents_cache()
    assert REAL_SWITCH() is False


@pytest.mark.parametrize("body", [
    {"enabled": "true"}, {"enabled": 1}, {"enabled": None}, {}, [], None, "on",
    ApiError(502, "bad_gateway", "master-config down"), httpx.ConnectError("no route")])
def test_an_outage_or_any_other_body_is_unreadable_never_on_or_off(reader, body):
    _calls, state = reader
    state["body"] = body
    with pytest.raises(resolver.SwitchUnreadable):
        REAL_SWITCH()


def test_one_read_serves_ten_seconds_success_or_failure(reader):
    """An EDINET lookup alone sends up to 400 requests, each preceded by a
    read: one round trip per request would be 400 to master-config. Ten
    seconds is also how long switching off takes to stop a running lookup."""
    calls, state = reader
    assert REAL_SWITCH() is True
    state["body"] = {"enabled": False}
    state["now"] += 9.9
    assert REAL_SWITCH() is True and len(calls) == 1
    state["now"] += 0.2
    assert REAL_SWITCH() is False and len(calls) == 2
    # a failure is cached too: a down master is not asked 400 times
    state["body"], state["now"] = httpx.ConnectError("down"), state["now"] + 10.0
    for _ in range(3):
        with pytest.raises(resolver.SwitchUnreadable):
            REAL_SWITCH()
    assert len(calls) == 3
    resolver.reset_internet_documents_cache()
    state["body"] = {"enabled": True}
    assert REAL_SWITCH() is True and len(calls) == 4


def test_the_real_collaborators_ask_the_resolver_and_tests_never_reach_the_master():
    """Only resolver.py may open a client (the boundary guard in
    tests/test_retrieval_fetcher.py), so the switch is read there; the engine
    is handed it as its last collaborator, None meaning a test fake with no
    switch to ask."""
    assert E.default_collaborators(main.settings).internet_documents is \
        resolver.fetch_internet_documents_enabled
    fields = dataclasses.fields(E.Collaborators)
    assert fields[-1].name == "internet_documents" and fields[-1].default is None
    # under test the conftest stub answers "on" without a request
    assert resolver.fetch_internet_documents_enabled() is True
    assert resolver.fetch_internet_documents_enabled is not REAL_SWITCH


# ================================================================ the routes

def _forget_the_library() -> None:
    from sqlalchemy import delete

    from cam.services.retrieval.models import PaywallRecord, Receipt
    with main.SessionLocal() as db:
        for model in (IndustryLookup, LibraryEntry, LibraryLink, PaywallRecord):
            db.execute(delete(model))
        db.execute(delete(Receipt).where(Receipt.route == "industry_library"))
        db.execute(delete(BarrierRecord).where(BarrierRecord.entity_key.like("industry:%")))
        db.commit()


@pytest.fixture
def svc(tmp_path, monkeypatch):
    """The service app with the engine inline over the fake web, entity and
    industry lookups alike."""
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
                "industry_code": "steel", "exposure_countries": ["ae"]}
    monkeypatch.setattr(main.resolver, "fetch_case", fetch_case)
    monkeypatch.setattr(main.resolver, "fetch_industry",
                        lambda code: dict(STEEL) if code == "steel" else None)
    monkeypatch.setattr(main.resolver, "fetch_case_document_ids",
                        lambda case_id: {d["id"] for d in h.filed if d["case_id"] == case_id})
    with TestClient(main.app) as client:
        client.h = h
        yield client


def _entity(client, case_id="case-idoc-own", **body):
    return client.post("/api/retrieval/lookups", headers=ANALYST, json={
        "case_id": case_id, "legal_name": NAME, "country": "DE",
        "registration_number": REGNO, "kinds": ["annual_report"], **body})


def _industry(client, case_id="case-idoc-own", **body):
    return client.post("/api/retrieval/industry-lookups", headers=ANALYST,
                       json={"case_id": case_id, **body})


def _rows(model, case_id: str) -> int:
    with main.SessionLocal() as db:
        return db.scalar(select(func.count()).select_from(model).where(
            model.case_id == case_id))


ROUTES = {"entity": (_entity, Lookup), "industry": (_industry, IndustryLookup)}


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_each_lookup_route_refuses_while_off_and_writes_nothing(svc, captured_audit,
                                                                monkeypatch, route):
    start, model = ROUTES[route]
    _switch(monkeypatch, "off")
    rows = _rows(model, "case-idoc-own")
    r = start(svc)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == OFF
    assert r.json()["error"]["message"] == OFF_MESSAGE
    assert _rows(model, "case-idoc-own") == rows
    assert captured_audit == [] and svc.h.audit == []
    assert svc.h.fetchers == [] and svc.h.web.sent == []


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_an_unreadable_switch_refuses_a_lookup_as_unavailable(svc, captured_audit,
                                                              monkeypatch, route):
    start, model = ROUTES[route]
    _switch(monkeypatch, "unreadable")
    rows = _rows(model, "case-idoc-own")
    r = start(svc)
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == "upstream_unavailable"
    assert "could not be read" in r.json()["error"]["message"]
    assert "nothing was fetched" in r.json()["error"]["message"]
    assert _rows(model, "case-idoc-own") == rows and captured_audit == []
    assert svc.h.web.sent == []


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_the_switch_is_checked_before_the_country_gate_and_the_contact(svc, monkeypatch,
                                                                        route):
    """Off says off: not "on hold", not "no operator contact"."""
    start, _model = ROUTES[route]
    _switch(monkeypatch, "off")
    monkeypatch.setattr(main.settings, "retrieval_contact", "")
    monkeypatch.setattr(main.settings, "retrieval_demo_clear_all", False)
    r = start(svc, country="RU") if route == "entity" else start(svc)
    assert r.status_code == 409 and r.json()["error"]["code"] == OFF, r.text


def test_the_routes_ask_the_engines_collaborator_when_one_is_set(svc, monkeypatch):
    """Through the collaborator when it is set, else the resolver itself: a
    test fake's answer is the route's too, and production is always gated."""
    svc.h.collaborators.internet_documents = lambda: False
    assert resolver.fetch_internet_documents_enabled() is True
    assert _entity(svc).status_code == 409
    assert _industry(svc).status_code == 409


def _three(h: IndustryHarness):
    ferrum = h.publisher(FERRUM).publish()
    metals = h.publisher(METALS, title="Steel Market Report 2026 United Arab Emirates",
                         slug="uae-steel-market", name="Metals Insight",
                         country="United Arab Emirates").publish()
    gulf = h.publisher(GULF, title="Metals and Mining Sector Review 2025", year=2025,
                       slug="metals-mining-review", name="Gulf Industry Review").publish()
    h.industry_results = [ferrum.landing, metals.report, gulf.landing]
    return ferrum, metals, gulf


def test_the_industry_route_is_refused_even_when_the_library_alone_would_answer(
        svc, monkeypatch):
    """Filing from the library sends nothing to anyone, and it is serving:
    the switch covers it."""
    _three(svc.h)
    first = _industry(svc)
    assert first.status_code == 202 and first.json()["status"] == "complete", first.text
    sent, filed = len(svc.h.web.sent), len(svc.h.filed)
    opened: list[str] = []
    monkeypatch.setattr(I, "read_report",
                        lambda settings, sha, name: opened.append(sha) or None)
    _switch(monkeypatch, "off")
    r = _industry(svc, case_id="case-idoc-b")
    assert r.status_code == 409 and r.json()["error"]["code"] == OFF, r.text
    assert (len(svc.h.web.sent), len(svc.h.filed), opened) == (sent, filed, [])
    assert _rows(LibraryLink, "case-idoc-b") == 0 and _rows(IndustryLookup, "case-idoc-b") == 0


@pytest.mark.parametrize("state", ["on", "off", "unreadable"])
def test_the_status_route_says_on_off_or_unreadable(svc, monkeypatch, state):
    _switch(monkeypatch, state)
    for headers in (ANALYST, REVIEWER, AUDITOR):
        r = svc.get("/api/retrieval/status", headers=headers)
        assert r.status_code == 200, r.text
        assert r.json() == {"internet_documents": state}
    assert svc.get("/api/retrieval/status", headers=ADMIN).status_code == 403


# ================================================================ the library while off

def _entry(svc, *, status: str, year: int = 2026, held_reason: str | None = None) -> dict:
    """A library entry as an earlier lookup left it, its bytes stored."""
    title = f"Ferrum Steel Outlook {year} {status}"
    content = make_pdf([title, f"Published by Ferrum Research, October {year}"],
                       "Steel demand is forecast to grow. " * 60, 12)
    sha = hashlib.sha256(content).hexdigest()
    filename = f"ferrum-{status}-{year}.pdf"
    I.store_report(main.settings, sha, filename, content)
    url = f"https://{FERRUM}/files/{filename}"
    with main.SessionLocal() as db:
        row = LibraryEntry(industry_code="steel", country="", countries=[], title=title,
                           title_stem=I.title_stem(title), stems=[I.title_stem(title)],
                           publisher_host=FERRUM, source_url=url, final_url=url, sha256=sha,
                           size_bytes=len(content), filename=filename,
                           content_type="application/pdf", period_year=year, status=status,
                           held_reason=held_reason, held_case_id="case-idoc-own"
                           if status == "held" else None)
        db.add(row)
        db.commit()
        return {"id": row.id, "sha256": sha, "filename": filename}


def _status_of(entry_id: str) -> str:
    with main.SessionLocal() as db:
        return db.get(LibraryEntry, entry_id).status


def _kept(entry: dict) -> bool:
    return I._blob_path(main.settings, entry["sha256"], entry["filename"]).exists()


def test_the_library_lists_while_off_and_its_validity_hook_writes_nothing(
        svc, captured_audit, monkeypatch):
    """Metadata, so it lists; the hook stales, revives, holds and withdraws,
    so it does not run. A report the age setting would stale stays as it is
    until the switch is on again."""
    old = _entry(svc, status="active", year=2019)
    asked: list[str] = []
    monkeypatch.setattr(resolver, "fetch_validity_rule", lambda code: asked.append(code))
    for state in ("off", "unreadable"):
        _switch(monkeypatch, state)
        r = svc.get("/api/retrieval/library", headers=REVIEWER)
        assert r.status_code == 200, r.text
        assert r.json()["internet_documents"] == state
        assert [e["id"] for e in r.json()["items"]] == [old["id"]]
        assert r.json()["items"][0]["status"] == "active"
    assert _status_of(old["id"]) == "active" and asked == []
    assert not [e for e in captured_audit if "library_validity_applied" in e["action"]]
    # on, the hook runs as it always has
    _switch(monkeypatch, "on")
    r = svc.get("/api/retrieval/library", headers=REVIEWER)
    assert r.json()["internet_documents"] == "on"
    assert _status_of(old["id"]) == "stale" and asked


@pytest.mark.parametrize("state, status, code", [
    ("off", 409, OFF), ("unreadable", 503, "upstream_unavailable")])
def test_a_stored_copy_is_not_opened_while_off(svc, captured_audit, monkeypatch, state, status,
                                               code):
    held = _entry(svc, status="held", held_reason="no_free_release")
    opened: list[str] = []
    monkeypatch.setattr(I, "read_report",
                        lambda settings, sha, name: opened.append(sha) or None)
    _switch(monkeypatch, state)
    r = svc.get(f"/api/retrieval/library/{held['id']}/file", headers=REVIEWER)
    assert r.status_code == status and r.json()["error"]["code"] == code, r.text
    assert opened == []
    assert not [e for e in captured_audit if e["action"] == "retrieval.library_file_downloaded"]


@pytest.mark.parametrize("state, status, code", [
    ("off", 409, OFF), ("unreadable", 503, "upstream_unavailable")])
def test_while_off_a_held_report_is_neither_approved_nor_rejected_but_another_is_retired(
        svc, captured_audit, monkeypatch, state, status, code):
    """The reviewer cannot open the held copy, so cannot judge it; and a
    reject deletes the stored bytes, which the switch keeps. Retiring an entry
    that is not held narrows what can be filed and deletes nothing: allowed."""
    held = _entry(svc, status="held", held_reason="no_free_release")
    active = _entry(svc, status="active")
    _switch(monkeypatch, state)
    for action in ("approve", "retire"):
        r = svc.post(f"/api/retrieval/library/{held['id']}/{action}", json={"note": "looked"},
                     headers=REVIEWER)
        assert r.status_code == status and r.json()["error"]["code"] == code, (action, r.text)
    assert _status_of(held["id"]) == "held" and _kept(held)
    assert not [e for e in captured_audit if e["action"].startswith("settings.retrieval_library")]
    r = svc.post(f"/api/retrieval/library/{active['id']}/retire", json={"note": "superseded"},
                 headers=REVIEWER)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "retired" and _kept(active)


# ================================================================ turned off while an entity lookup runs

def _site(h: Harness):
    h.clear("DE")
    site = h.site(HOST, NAME, REGNO).publish()
    h.searches["annual_report"] = [site.page, site.report]
    return site


def _lookup(h: Harness, kinds=("annual_report",)) -> dict:
    return h.lookup(kinds=list(kinds), legal_name=NAME, country="DE", registration_number=REGNO)


def _searched(h: Harness) -> bool:
    return any(r.url.host == "serpapi.com" for r in h.web.sent)


def _nothing_for_anyone(h: Harness, lookup: dict) -> None:
    """No analyst fallback, no review item, no barrier, and the per-country
    counts read the lookup as one that asked nothing (layer 3)."""
    assert h.fallbacks(lookup["id"]) == []
    assert h.reviews(lookup["id"]) == []
    assert h.rows(BarrierRecord, lookup_id=lookup["id"]) == []
    with h.sessions() as db:
        de = db.get(CountryStat, "DE")
        assert (de.lookups, de.automated, de.partial, de.fallback, de.blocked,
                de.fallback_items) == (1, 0, 0, 0, 1, 0)
    actions = [e["action"] for e in h.audit]
    assert "retrieval.fallback_created" not in actions and "retrieval.site_flagged" not in actions
    [done] = [e for e in h.audit if e["action"] == "retrieval.lookup_completed"]
    assert done["detail"]["fallbacks"] == 0 and done["detail"]["flagged_sites"] == 0
    assert not [n for n in lookup["notes"] if "internal error" in n], lookup["notes"]


@pytest.mark.parametrize("state, words", [("off", "switched off"),
                                          ("unreadable", "could not be read")])
def test_an_entity_lookup_turned_off_mid_run_sends_nothing_more(tmp_path, monkeypatch, state,
                                                                 words):
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    on = _until(lambda: _searched(h))
    h.collaborators.internet_documents = on if state == "off" else \
        (lambda: True if on() else _unreadable())
    lookup = _lookup(h)
    assert _searched(h)
    assert h.web.to_host(HOST) == 0, [str(r.url) for r in h.web.sent]
    assert lookup["status"] == "blocked"
    result = outcome(lookup, "annual_report")
    assert (result["status"], result["reason_code"], result["fallback_id"]) == \
        ("blocked", OFF, None)
    assert words in result["reason"]
    assert any(words in n for n in lookup["notes"]), lookup["notes"]
    assert h.filed == [] and h.receipts(lookup["id"]) == []
    _nothing_for_anyone(h, lookup)


def test_what_an_entity_lookup_fetched_before_the_switch_went_off_is_not_filed(tmp_path,
                                                                              monkeypatch):
    """The report was downloaded, and is filed nowhere; the download, a request
    made, has its receipt, which names the switch."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    h.collaborators.internet_documents = _until(lambda: h.web.count(site.report) > 0)
    lookup = _lookup(h)
    assert h.web.count(site.report) == 1
    assert h.filed == [] and h.calls["file"] == 0
    [receipt] = h.receipts(lookup["id"])
    assert (receipt["outcome"], receipt["document_id"]) == ("refused", None)
    assert receipt["checks"]["internet_documents"]["pass"] is False
    assert "switched off" in receipt["checks"]["internet_documents"]["detail"]
    result = outcome(lookup, "annual_report")
    assert (result["status"], result["reason_code"], result["receipt_id"],
            result["fallback_id"]) == ("blocked", OFF, receipt["id"], None)
    assert lookup["status"] == "blocked"
    _nothing_for_anyone(h, lookup)


def test_a_registry_feed_stopped_by_the_switch_says_the_switch_not_the_feed(tmp_path,
                                                                           monkeypatch):
    """A feed reads a FetchError as "feed unavailable", which an analyst is
    handed as a fallback; the switch's halt passes through it untouched."""
    h = Harness(tmp_path, monkeypatch)
    h.clear("US")
    SecRegistrant(h.web, 1765481, "WNDL", "Wendelin Controls Inc.").publish()
    h.collaborators.internet_documents = _until(lambda: h.web.to_host("www.sec.gov") > 0)
    lookup = h.lookup(legal_name="Wendelin Controls Inc.", country="US", stock_code="WNDL",
                      kinds=["annual_report", "interim_report"])
    assert h.web.to_host("www.sec.gov") == 1 and h.web.to_host("data.sec.gov") == 0
    for kind in ("annual_report", "interim_report"):
        result = outcome(lookup, kind)
        assert (result["status"], result["reason_code"], result["fallback_id"]) == \
            ("blocked", OFF, None), result
    assert h.fallbacks(lookup["id"]) == [] and h.filed == []
    assert lookup["status"] == "blocked"


def test_off_from_the_start_a_lookup_sends_nothing_gleif_included(tmp_path, monkeypatch):
    """With no country typed, GLEIF is asked before the country gate: the one
    request a lookup in an uncleared country could make. Off, not even that."""
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    h.collaborators.internet_documents = lambda: False
    lookup = h.lookup(kinds=["annual_report"], legal_name=NAME, registration_number=REGNO)
    assert h.web.sent == []
    assert h.calls["gleif"] == 1      # asked, and stopped before it sent anything
    assert outcome(lookup, "annual_report")["reason_code"] == OFF
    assert h.fallbacks(lookup["id"]) == [] and h.reviews(lookup["id"]) == []


def test_a_filing_the_document_service_refuses_for_the_switch_is_the_switchs(tmp_path,
                                                                            monkeypatch):
    """The document service reads the switch itself (R5). Its refusal is the
    switch's, not "fetched but could not be filed" for an analyst to fetch by
    hand."""
    h = Harness(tmp_path, monkeypatch)
    _site(h)

    def refused(case_id, **kw):
        raise ApiError(409, OFF, f"filing a retrieved document: {OFF_MESSAGE}")
    h.collaborators.file_document = refused
    lookup = _lookup(h)
    result = outcome(lookup, "annual_report")
    assert (result["status"], result["reason_code"], result["fallback_id"]) == \
        ("blocked", OFF, None), result
    [receipt] = h.receipts(lookup["id"])
    assert receipt["outcome"] == "refused"
    assert receipt["checks"]["internet_documents"]["pass"] is False
    _nothing_for_anyone(h, lookup)


# ================================================================ turned off while an industry lookup runs

@pytest.fixture
def ih(tmp_path, monkeypatch) -> IndustryHarness:
    return IndustryHarness(tmp_path, monkeypatch, demo=True)


def _stored(h: IndustryHarness) -> list[str]:
    where = I.library_dir(h.settings)
    return sorted(p.name for p in where.iterdir()) if where.exists() else []


def _no_internal_error(lookup: dict) -> None:
    assert not [n for n in lookup["notes"] if "internal error" in n], lookup["notes"]
    assert lookup["status"] == "blocked", lookup


def test_the_industry_search_turned_off_mid_run_sends_stores_and_files_nothing(ih):
    ferrum = ih.publisher(FERRUM).publish()
    ih.industry_results = [ferrum.landing]
    ih.collaborators.internet_documents = _until(lambda: ih.queries)
    lookup = ih.industry_lookup()
    assert len(ih.queries) == 1, ih.queries
    assert ih.web.to_host(FERRUM) == 0, [str(r.url) for r in ih.web.sent]
    assert ih.library() == [] and _stored(ih) == [] and ih.filed == []
    assert ih.rows(BarrierRecord) == [] and ih.industry_receipts(lookup["id"]) == []
    assert any("switched off" in n for n in lookup["notes"]), lookup["notes"]
    _no_internal_error(lookup)


def test_a_landing_check_the_switch_stops_names_the_switch_and_keeps_nothing(ih):
    """The report was linked directly, downloaded, and its own page searched
    for; the switch went off before that page was read. The landing check
    catches every exception, and said "stopped on an internal error"; and the
    report, held for want of the check, is kept in no library and filed into
    no case, its download's receipt naming the switch."""
    metals = ih.publisher(METALS, title="Steel Market Report 2026 United Arab Emirates",
                          slug="uae-steel-market", name="Metals Insight",
                          country="United Arab Emirates").publish()
    ih.industry_results = [metals.report]
    ih.collaborators.internet_documents = _until(lambda: ih.site_queries)
    lookup = ih.industry_lookup()
    assert ih.web.count(metals.report) == 1 and len(ih.site_queries) == 1
    assert ih.web.count(metals.landing) == 0
    assert ih.library() == [] and _stored(ih) == [] and ih.filed == []
    [row] = [s for s in lookup["skipped"] if s["url"] == metals.report]
    assert row["reason_code"] == OFF and row["receipt_id"], lookup["skipped"]
    [receipt] = ih.industry_receipts(lookup["id"])
    assert receipt["id"] == row["receipt_id"]
    assert (receipt["outcome"], receipt["document_id"]) == ("refused", None)
    assert receipt["checks"]["internet_documents"]["pass"] is False
    assert "switched off" in receipt["checks"]["no_barrier"]["detail"]
    assert "internal error" not in receipt["checks"]["no_barrier"]["detail"]
    assert ih.rows(BarrierRecord) == []
    _no_internal_error(lookup)


def test_a_library_only_lookup_turned_off_opens_and_files_no_stored_copy(ih, monkeypatch):
    _three(ih)
    first = ih.industry_lookup(case_id="case-ind-a")
    assert first["status"] == "complete" and len(ih.library(status="active")) == 3
    sent, fetchers = len(ih.web.sent), len(ih.fetchers)
    opened: list[str] = []
    real_read = I.read_report
    monkeypatch.setattr(I, "read_report",
                        lambda settings, sha, name: opened.append(sha) or real_read(
                            settings, sha, name))
    ih.collaborators.internet_documents = lambda: False
    b = ih.industry_lookup(case_id="case-ind-b")
    assert (len(ih.web.sent), len(ih.fetchers)) == (sent, fetchers)
    assert opened == [] and ih.filed_into("case-ind-b") == []
    assert ih.links(case_id="case-ind-b") == [] and b["filed"] == []
    assert [s["reason_code"] for s in b["skipped"]] == [OFF] * 3, b["skipped"]
    assert len(_stored(ih)) == 3 and len(ih.library(status="active")) == 3
    _no_internal_error(b)


def test_a_filing_the_document_service_refuses_for_the_switch_is_skipped_as_the_switchs(ih):
    ferrum = ih.publisher(FERRUM).publish()
    ih.industry_results = [ferrum.landing]

    def refused(case_id, **kw):
        raise ApiError(409, OFF, f"filing a retrieved document: {OFF_MESSAGE}")
    ih.collaborators.file_document = refused
    lookup = ih.industry_lookup()
    codes = [s["reason_code"] for s in lookup["skipped"]]
    assert OFF in codes and "filing_refused" not in codes, lookup["skipped"]
    [receipt] = ih.industry_receipts(lookup["id"])
    assert receipt["outcome"] == "refused"
    assert receipt["checks"]["internet_documents"]["pass"] is False
    assert ih.library() == []
    _no_internal_error(lookup)


@pytest.mark.parametrize("code, error", [
    (OFF, ApiError(409, OFF, f"filing a retrieved document: {OFF_MESSAGE}")),
    ("filing_refused", RuntimeError("the document service did not answer"))])
def test_a_switch_refusal_at_filing_makes_no_entry_and_leaves_the_bytes_as_a_refusal_does(
        ih, code, error):
    """Retrieval's cached read said on, the document service's own read said
    off. The bytes are kept BEFORE the filing, so a filing that succeeds
    always has them to be filed from again; refused, they are named by no
    entry and stay in the store, as a `filing_refused` refusal leaves them.
    Not deleted: no delete the library has is for bytes no entry names, and
    another lookup filing the same report may be about to name them
    (ADR-0042, a residual)."""
    ferrum = ih.publisher(FERRUM).publish()
    ih.industry_results = [ferrum.landing]

    def refused(case_id, **kw):
        raise error
    ih.collaborators.file_document = refused
    ih.collaborators.internet_documents = lambda: True
    lookup = ih.industry_lookup()
    [row] = [s for s in lookup["skipped"] if s["reason_code"] == code]
    [receipt] = ih.industry_receipts(lookup["id"])
    assert receipt["id"] == row["receipt_id"]
    assert (receipt["outcome"], receipt["document_id"]) == ("refused", None)
    assert ("internet_documents" in receipt["checks"]) is (code == OFF)
    assert ih.library() == [] and ih.filed == []
    assert len(_stored(ih)) == 1, _stored(ih)


# ================================================================ read off inside a request
# A request is each hop of it: a redirect hop is a request of its own, asked
# about before it is sent. A halt raised INSIDE a hop's screen — that
# question, or the robots.txt of a redirect hop's host, read through the
# screen — leaves the fetcher as a refused URL (`PoliteFetcher._ask`). Read as
# one, the switch's halt failed a site's terms as "could not be read" and put
# it to a reviewer, or said "could not be read (_Halt)" on an industry row.
# While the switch reads on, a hop refused in its screen is refused as it was.

LEGAL = "legal.wendelin-armaturen.example"
CDN = "cdn.ferrum-research.example"


def test_each_redirect_hop_is_a_request_the_switch_is_asked_about(tmp_path, monkeypatch):
    """Asked once per request, every hop after the first (up to five, each
    paced up to a second and waited on up to the timeout) went on the wire
    with nobody asking: the redirect target was requested after the switch
    had read off."""
    from tests.retrieval_harness import annual_report_pdf
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    target = f"https://{HOST}/files/annual-report-2025.pdf"
    h.web.serve(target, annual_report_pdf(NAME, REGNO, 2025), content_type="application/pdf")
    h.web.serve(site.report, b"", status=302, headers={"location": target})
    h.collaborators.internet_documents = _until(lambda: h.web.count(site.report) > 0)
    lookup = _lookup(h)
    assert h.web.count(site.report) == 1
    assert h.web.count(target) == 0, [str(r.url) for r in h.web.sent]
    result = outcome(lookup, "annual_report")
    assert (result["status"], result["reason_code"], result["fallback_id"]) == \
        ("blocked", OFF, None), result
    assert "switched off" in result["reason"]
    assert h.filed == [] and lookup["status"] == "blocked"
    _nothing_for_anyone(h, lookup)


def test_the_switch_read_off_inside_a_redirects_screen_opens_no_review_item(tmp_path,
                                                                            monkeypatch):
    """The terms link answers 302 to another host of the same site; that
    host's robots.txt is read inside the terms request's own-site screen. The
    switch read off there was "the screen could not decide (_Halt)": the
    terms "could not be fetched", the site failed check 1 as terms_unclear,
    and a review item and `retrieval.site_flagged` were written for a lookup
    the switch had stopped."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    h.web.serve(site.terms_url, b"", status=302,
                headers={"location": f"https://{LEGAL}/terms-of-use"})
    h.web.serve(f"https://{LEGAL}/robots.txt", "User-agent: *\nAllow: /\n",
                content_type="text/plain")
    h.collaborators.internet_documents = _until(lambda: h.web.count(site.terms_url) > 0)
    lookup = _lookup(h)
    assert h.web.count(site.terms_url) == 1
    assert h.web.to_host(LEGAL) == 0 and h.web.count(site.report) == 0
    result = outcome(lookup, "annual_report")
    assert (result["status"], result["reason_code"], result["fallback_id"]) == \
        ("blocked", OFF, None), result
    assert h.filed == [] and h.register() == []
    assert not [n for n in lookup["notes"] if "_Halt" in n or "could not decide" in n]
    _nothing_for_anyone(h, lookup)


def test_while_on_a_hop_its_screen_refuses_is_refused_as_it_was(tmp_path, monkeypatch):
    """The same redirect with the switch on throughout, the other host's
    robots.txt unreadable: the hop is refused in its screen, the terms could
    not be read, and the site goes to a reviewer, as before the switch."""
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    h.web.serve(site.terms_url, b"", status=302,
                headers={"location": f"https://{LEGAL}/terms-of-use"})
    h.web.serve(f"https://{LEGAL}/robots.txt", "unavailable", status=503,
                content_type="text/plain")
    asked: list[int] = []
    h.collaborators.internet_documents = lambda: asked.append(1) is None
    lookup = _lookup(h)
    assert asked and h.web.count(f"https://{LEGAL}/terms-of-use") == 0
    result = outcome(lookup, "annual_report")
    assert result["reason_code"] == "terms_unclear", result
    [item] = h.reviews(lookup["id"])
    assert item["reason_code"] == "terms_unclear"
    assert "robots.txt" in item["reason"] and "_Halt" not in item["reason"], item
    assert "retrieval.site_flagged" in [e["action"] for e in h.audit]
    assert not [n for n in lookup["notes"] if "switched off" in n]


def test_an_industry_report_redirect_the_switch_stops_says_the_switch(ih):
    """The report file answers 302 to the publisher's CDN host, whose
    robots.txt is read inside the report request's screen: the switch read
    off there made the report's row `fetch_failed`, "could not be read
    (... _Halt)", instead of the switch."""
    ferrum = ih.publisher(FERRUM).publish()
    moved = f"https://{CDN}/files/global-steel-outlook-2026.pdf"
    ih.web.serve(ferrum.report, b"", status=302, headers={"location": moved})
    ih.web.serve(f"https://{CDN}/robots.txt", "User-agent: *\nAllow: /\n",
                 content_type="text/plain")
    ih.web.serve(moved, ferrum.pdf(), content_type="application/pdf")
    ih.industry_results = [ferrum.landing]
    ih.collaborators.internet_documents = _until(lambda: ih.web.count(ferrum.report) > 0)
    lookup = ih.industry_lookup()
    assert ih.web.count(ferrum.report) == 1 and ih.web.to_host(CDN) == 0
    assert ih.library() == [] and _stored(ih) == [] and ih.filed == []
    rows = [s for s in lookup["skipped"] if s["url"] in (ferrum.landing, ferrum.report, moved)]
    assert all(s["reason_code"] == OFF for s in rows), rows
    assert not [s for s in lookup["skipped"]
                if s["reason_code"] == "fetch_failed" or "_Halt" in s["reason"]], \
        lookup["skipped"]
    assert any("switched off" in n for n in lookup["notes"]), lookup["notes"]
    assert ih.rows(BarrierRecord) == []
    _no_internal_error(lookup)


def _scoped(h: IndustryHarness, entry_id: str, countries: list[str], **urls) -> None:
    """An entry as an older build scoped it, by its first case's country."""
    with h.sessions() as db:
        row = db.get(LibraryEntry, entry_id)
        row.country, row.countries = (countries[0] if countries else ""), list(countries)
        for name, value in urls.items():
            setattr(row, name, value)
        db.commit()


def _uae(h: IndustryHarness):
    return h.publisher(METALS, title="Steel Market Report 2026 United Arab Emirates",
                       slug="uae-steel-market", name="Metals Insight",
                       country="United Arab Emirates").publish()


def test_after_the_switch_read_off_an_entry_found_again_is_not_rescoped_from_its_copy(
        ih, monkeypatch):
    """Found again by its address, an active entry scoped to another market is
    decided in the `finally` block, after the switch stopped the lookup:
    `_rescope` opened the stored copy and rewrote the entry's scope with the
    switch already read off."""
    metals = _uae(ih)
    ih.industry_results = [metals.landing]
    ih.industry_lookup(case_id="case-ind-a", country="AE")
    [entry] = ih.library(status="active")
    ferrum = ih.publisher(FERRUM).publish()
    ih.industry_results = [metals.landing, ferrum.landing]   # pages are read first
    opened: list[str] = []
    real_read = I.read_report
    monkeypatch.setattr(I, "read_report",
                        lambda settings, sha, name: opened.append(sha) or real_read(
                            settings, sha, name))
    asked = len(ih.queries)
    ih.collaborators.internet_documents = _until(lambda: len(ih.queries) > asked)
    second = ih.industry_lookup(case_id="case-ind-b", country="SA")
    assert len(ih.queries) == asked + 1
    assert opened == [] and ih.web.to_host(FERRUM) == 0
    assert ih.filed_into("case-ind-b") == []
    [after] = ih.library(status="active")
    assert (after["country"], after["countries"]) == (entry["country"], entry["countries"])
    [row] = [s for s in second["skipped"] if s["url"] == metals.landing]
    assert row["reason_code"] == OFF, second["skipped"]
    _no_internal_error(second)


def test_after_the_switch_read_off_the_same_bytes_found_again_leave_the_entrys_scope(ih):
    """Downloaded again at an address the library does not hold, the same
    bytes are the entry's report (`_library_says`), and its scope is brought
    up to what they read now (`_scoped_as`) before the filing: written with
    the switch already read off, and the filing refused for it."""
    metals = _uae(ih)
    ih.industry_results = [metals.landing]
    ih.industry_lookup(case_id="case-ind-a", country="AE")
    [entry] = ih.library(status="active")
    assert entry["countries"] == ["AE"], entry
    elsewhere = f"https://{METALS}/archive/uae-steel-market"
    _scoped(ih, entry["id"], ["QA"], source_url=elsewhere, final_url=elsewhere,
            page_url=elsewhere)
    ih.collaborators.internet_documents = _until(lambda: ih.web.count(metals.report) > 1)
    second = ih.industry_lookup(case_id="case-ind-b", country="AE")
    assert ih.web.count(metals.report) == 2
    assert ih.filed_into("case-ind-b") == []
    [after] = ih.library(status="active")
    assert (after["country"], after["countries"]) == ("QA", ["QA"]), after
    [row] = [s for s in second["skipped"] if s["url"] == metals.landing]
    assert row["reason_code"] == OFF and row["receipt_id"], second["skipped"]
    [receipt] = [r for r in ih.industry_receipts(second["id"]) if r["id"] == row["receipt_id"]]
    assert receipt["outcome"] == "refused"
    assert receipt["checks"]["internet_documents"]["pass"] is False
    _no_internal_error(second)


def test_a_lookup_that_reads_the_switch_off_runs_no_validity_hook(ih, monkeypatch):
    """The library list skips the hook while off, because it writes: it
    stales, revives, holds and withdraws, and reads stored copies to do it. A
    lookup the route admitted inside the switch's cache window ran its own
    hook with the switch already off, before its first send halted it."""
    title = "Ferrum Steel Outlook 2019"
    content = make_pdf([title, "Published by Ferrum Research, October 2019"],
                       "Steel demand is forecast to grow. " * 60, 12)
    sha = hashlib.sha256(content).hexdigest()
    I.store_report(ih.settings, sha, "ferrum-2019.pdf", content)
    url = f"https://{FERRUM}/files/ferrum-2019.pdf"
    with ih.sessions() as db:
        row = LibraryEntry(industry_code="steel", country="", countries=[], title=title,
                           title_stem=I.title_stem(title), stems=[I.title_stem(title)],
                           publisher_host=FERRUM, source_url=url, final_url=url, sha256=sha,
                           size_bytes=len(content), filename="ferrum-2019.pdf",
                           content_type="application/pdf", period_year=2019, status="active")
        db.add(row)
        db.commit()
        entry_id = row.id
    asked: list[str] = []
    ih.collaborators.validity_rule = lambda code: asked.append(code)
    for state in ("off", "unreadable"):
        ih.collaborators.internet_documents = _answer(state)
        lookup = ih.industry_lookup(case_id=f"case-ind-{state}")
        assert ih.web.sent == [] and ih.filed == []
        assert lookup["status"] == "blocked"
        assert not [n for n in lookup["notes"] if "stale" in n], lookup["notes"]
        with ih.sessions() as db:
            assert db.get(LibraryEntry, entry_id).status == "active"
    assert asked == []
    assert not [e for e in ih.audit if "library_validity_applied" in e["action"]]
    # on, the hook runs as it always has
    ih.collaborators.internet_documents = _answer("on")
    ih.industry_lookup(case_id="case-ind-on")
    with ih.sessions() as db:
        assert db.get(LibraryEntry, entry_id).status == "stale"
    assert asked


# ================================================================ the document service

@pytest.fixture
def docs(monkeypatch):
    from cam.services.document import main as doc_main
    from cam.services.document import vaf
    monkeypatch.setattr(vaf, "classify_document", lambda filename, text, parties=None: {
        "candidates": [], "threshold": 0.55,
        "best": {"doctype_code": "rm_email", "confidence": 0.6, "needs_review": False}})
    monkeypatch.setattr(vaf, "fetch_rag_mode", lambda: "off")
    monkeypatch.setattr(doc_main, "fetch_published_doctype_codes", lambda: {"annual_report"})
    with TestClient(doc_main.app) as c:
        r = c.post("/api/cases", json={"borrower_name": "Wendelin Retrieval Holdings AG",
                                       "segment": "corporate", "relationship": "ntb",
                                       "industry_code": "IND-STEEL"},
                   headers=make_user_headers("idoc-doc-analyst", ["analyst"]))
        assert r.status_code == 201, r.text
        c.case_id = r.json()["id"]
        yield c


def _post_retrieved(client):
    meta = {"source_url": f"https://{HOST}/investors/annual-report-2025.pdf",
            "lookup_id": "lkp-idoc-1", "kind": "annual_report", "doctype_code": "annual_report",
            "period_label": "FY2025"}
    return client.post(f"/api/cases/{client.case_id}/documents/retrieved",
                       files={"file": ("ar-2025.txt", io.BytesIO(b"Annual report 2025"),
                                       "text/plain")},
                       data={"meta": json.dumps(meta)},
                       headers=make_service_headers("retrieval"))


def _documents(client) -> list:
    return client.get(f"/api/cases/{client.case_id}/documents",
                      headers=make_user_headers("idoc-doc-analyst", ["analyst"])).json()


@pytest.mark.parametrize("answer", [False, None])
def test_the_document_service_files_nothing_retrieved_while_off_or_unreadable(
        docs, monkeypatch, captured_audit, answer):
    monkeypatch.setattr(doc_resolver, "fetch_internet_documents_enabled", lambda: answer,
                        raising=False)
    r = _post_retrieved(docs)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == OFF
    assert _documents(docs) == []
    assert not [e for e in captured_audit if e["action"] == "document.retrieved"]
    monkeypatch.setattr(doc_resolver, "fetch_internet_documents_enabled", lambda: True)
    assert _post_retrieved(docs).status_code == 201


@pytest.fixture
def doc_reader(monkeypatch):
    """The document service's own read of the switch, against a fake gateway."""
    reset = getattr(doc_resolver, "reset_internet_documents_cache", lambda: None)
    reset()
    state = {"answer": httpx.Response(200, json={"enabled": True}), "now": 50.0, "calls": 0}

    class Client:
        def __init__(self, *a, **kw):
            state["timeout"] = kw.get("timeout")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, path, headers=None):
            state["calls"] += 1
            state["path"] = path
            if isinstance(state["answer"], Exception):
                raise state["answer"]
            return state["answer"]
    monkeypatch.setattr(doc_resolver, "gateway_client", Client)
    monkeypatch.setattr(doc_resolver, "_clock", lambda: state["now"], raising=False)
    yield state
    reset()


def test_the_document_services_reader_fails_closed_and_caches(doc_reader):
    state = doc_reader
    assert REAL_DOC_SWITCH() is True
    assert (state["path"], state["timeout"]) == ("/api/masters/settings/internet-documents", 3.0)
    for answer in (httpx.Response(200, json={"enabled": False}),):
        state["answer"], state["now"] = answer, state["now"] + 10.0
        assert REAL_DOC_SWITCH() is False
    for answer in (httpx.Response(200, json={"enabled": "true"}), httpx.Response(200, json=[]),
                   httpx.Response(502, json={"error": {"code": "bad_gateway"}}),
                   httpx.ConnectError("down")):
        state["answer"], state["now"] = answer, state["now"] + 10.0
        assert REAL_DOC_SWITCH() is None, answer
    calls = state["calls"]
    state["answer"] = httpx.Response(200, json={"enabled": True})
    state["now"] += 5.0
    assert REAL_DOC_SWITCH() is None and state["calls"] == calls


# ================================================================ the memo connectors are another switch

def test_the_memo_connectors_run_with_the_switch_off_and_never_read_it(monkeypatch):
    """The web-search and news connectors return titles and snippets and fetch
    no document: their own switches, independent of this one. A run's
    settings snapshot carries the switch, off by default, and orchestration
    reads none of it."""
    import copy

    from cam.services.master_config.models import DEFAULT_SETTINGS
    from cam.services.orchestration import main as orch_main
    from tests.test_orchestration import RESOLVED_TEMPLATE

    source = ROOT / "src" / "cam" / "services" / "orchestration"
    assert [p.name for p in source.rglob("*.py") if "internet_documents" in p.read_text()] == []

    def never():
        raise AssertionError("the memo connectors read the internet documents switch")
    monkeypatch.setattr(resolver, "fetch_internet_documents_enabled", never, raising=False)
    monkeypatch.setattr(doc_resolver, "fetch_internet_documents_enabled", never,
                        raising=False)
    resolved = copy.deepcopy(RESOLVED_TEMPLATE)
    resolved["sections"][0]["prompt"]["payload"]["uses_external_context"] = True
    resolved["sections"][0]["prompt"]["payload"]["external_queries"] = []
    searched: list[str] = []

    def counting(kind, borrower, industry, max_items=None, query="", recency_days=None):
        searched.append(kind)
        return [{"source": "vendor", "date": "", "text": f"{kind} result"}]
    monkeypatch.setattr(orch_main.resolver, "fetch_connector_context", counting)
    snapshot = {**DEFAULT_SETTINGS, "connectors_search_enabled": True,
                "connectors_news_enabled": True}
    assert snapshot["internet_documents_enabled"] is False
    context = orch_main._fetch_external_context(
        resolved, {"borrower_name": "Wendelin Armaturen AG"}, "Steel", snapshot)
    assert sorted(searched) == ["news", "search"] and len(context) == 2


# ================================================================ an industry report the switch stopped mid-request
# A halt where the report's own request is made — its robots.txt on another
# host of the publisher's, the request itself, or a hop of its redirect —
# left no row for a report already chosen: the lookup's chip read "blocked —
# nothing fetched", and only the notes named the switch.

@pytest.mark.parametrize("stop", ["robots", "request", "redirect"])
def test_an_industry_report_the_switch_stopped_at_its_request_has_a_row_naming_the_switch(
        ih, stop):
    from tests.retrieval_harness import html_page
    ferrum = ih.publisher(FERRUM).publish()
    report = ferrum.report
    off_after = lambda: ih.web.count(ferrum.terms_url) > 0  # noqa: E731
    if stop == "robots":
        report = f"https://{CDN}/files/global-steel-outlook-2026.pdf"
        ih.web.serve(ferrum.landing, html_page(
            f"{ferrum.title} — {ferrum.name}", f"Our {ferrum.title} is free to download.",
            links=[(report, f"Download the {ferrum.title} (PDF)"),
                   ("/legal/terms", "Terms of use")]))
        ih.web.serve(f"https://{CDN}/robots.txt", "User-agent: *\nAllow: /\n",
                     content_type="text/plain")
        ih.web.serve(report, ferrum.pdf(), content_type="application/pdf")
    if stop == "redirect":
        moved = f"https://{CDN}/files/global-steel-outlook-2026.pdf"
        ih.web.serve(ferrum.report, b"", status=302, headers={"location": moved})
        ih.web.serve(f"https://{CDN}/robots.txt", "User-agent: *\nAllow: /\n",
                     content_type="text/plain")
        ih.web.serve(moved, ferrum.pdf(), content_type="application/pdf")
        off_after = lambda: ih.web.count(ferrum.report) > 0  # noqa: E731
    ih.industry_results = [ferrum.landing]
    ih.collaborators.internet_documents = _until(off_after)
    lookup = ih.industry_lookup()
    assert ih.web.count(ferrum.landing) == 1 and ih.web.to_host(CDN) == 0
    assert ih.web.count(report) == (1 if stop == "redirect" else 0)
    [row] = [s for s in lookup["skipped"] if s["reason_code"] == OFF]
    assert (row["url"], row["reason"], row["receipt_id"]) == (report, E.SWITCHED_OFF, None), row
    assert lookup["skipped"] == [row], lookup["skipped"]
    assert ih.library() == [] and ih.filed == [] and ih.industry_receipts(lookup["id"]) == []
    _no_internal_error(lookup)


def test_while_on_a_report_whose_request_fails_has_its_row_as_before(ih):
    """The switch on throughout: a report that cannot be fetched is the
    `fetch_failed` row it was, and no row names the switch."""
    ferrum = ih.publisher(FERRUM).publish()
    ih.web.serve(ferrum.report, "gone", status=503, content_type="text/plain")
    ih.industry_results = [ferrum.landing]
    ih.collaborators.internet_documents = lambda: True
    lookup = ih.industry_lookup()
    codes = [s["reason_code"] for s in lookup["skipped"]]
    assert "fetch_failed" in codes and OFF not in codes, lookup["skipped"]
    assert not [n for n in lookup["notes"] if "switched off" in n]


# ================================================================ off, or unreadable: which read stopped it
# Marked apart in what the SPA reads, from the reason the lookup latched: the
# receipt's `checks.internet_documents.state`, each row's `switch` and the
# lookup's `stopped_by_switch` — "off" or "unreadable". A read that failed
# was told as "switched off" by every chip and headline, and an admin sent to
# Settings found the switch on.

STATES = [("off", "SWITCHED_OFF"), ("unreadable", "SWITCH_UNREADABLE")]


def _off_after(condition, state: str):
    """On until `condition()` holds, then off, or unreadable."""
    on = _until(condition)
    return on if state == "off" else (lambda: True if on() else _unreadable())


@pytest.mark.parametrize("state, why", STATES)
def test_an_entity_lookup_says_which_read_stopped_it(tmp_path, monkeypatch, state, why):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    h.collaborators.internet_documents = _off_after(lambda: h.web.count(site.report) > 0, state)
    lookup = _lookup(h)
    why = getattr(E, why)
    [receipt] = h.receipts(lookup["id"])
    assert receipt["checks"]["internet_documents"] == {"pass": False, "detail": why,
                                                       "state": state}
    result = outcome(lookup, "annual_report")
    assert (result["reason_code"], result["reason"], result.get("switch")) == (OFF, why, state)
    assert lookup.get("stopped_by_switch") == state


@pytest.mark.parametrize("state, why", STATES)
def test_an_entity_lookup_stopped_before_it_sent_anything_says_which(tmp_path, monkeypatch,
                                                                    state, why):
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    h.collaborators.internet_documents = _answer(state)
    lookup = _lookup(h, kinds=("annual_report", "interim_report"))
    assert h.web.sent == [] and h.receipts(lookup["id"]) == []
    assert [(o["kind"], o.get("switch")) for o in lookup["outcomes"]] == [
        ("annual_report", state), ("interim_report", state)]
    assert lookup.get("stopped_by_switch") == state


@pytest.mark.parametrize("details, state, why", [
    ({"switch": "off"}, "off", "FILING_SWITCHED_OFF"),
    ({"switch": "unreadable"}, "unreadable", "FILING_SWITCH_UNREADABLE"),
    # a refusal that does not say which: the words that hedge, and off
    (None, "off", "FILING_SWITCHED_OFF")])
def test_a_filing_the_document_service_refused_says_which_read_refused_it(
        tmp_path, monkeypatch, details, state, why):
    h = Harness(tmp_path, monkeypatch)
    _site(h)

    def refused(case_id, **kw):
        raise ApiError(409, OFF, f"filing a retrieved document: {OFF_MESSAGE}", details)
    h.collaborators.file_document = refused
    lookup = _lookup(h)
    why = getattr(E, why)
    [receipt] = h.receipts(lookup["id"])
    assert receipt["checks"]["internet_documents"] == {"pass": False, "detail": why,
                                                       "state": state}
    result = outcome(lookup, "annual_report")
    assert (result["reason"], result.get("switch")) == (why, state)
    assert lookup.get("stopped_by_switch") == state


@pytest.mark.parametrize("state, why", STATES)
def test_an_industry_lookup_says_which_read_stopped_it_on_its_rows_and_receipt(ih, state, why):
    """The landing check stopped: the report's row, its receipt and the
    lookup each say which read it was."""
    metals = _uae(ih)
    ih.industry_results = [metals.report]
    ih.collaborators.internet_documents = _off_after(lambda: ih.site_queries, state)
    lookup = ih.industry_lookup()
    why = getattr(E, why)
    [row] = [s for s in lookup["skipped"] if s["url"] == metals.report]
    assert (row["reason_code"], row["reason"], row.get("switch")) == (OFF, why, state), row
    [receipt] = ih.industry_receipts(lookup["id"])
    assert receipt["checks"]["internet_documents"] == {"pass": False, "detail": why,
                                                       "state": state}
    assert lookup.get("stopped_by_switch") == state


@pytest.mark.parametrize("state, why", STATES)
def test_an_industry_lookup_stopped_before_any_row_still_says_which(ih, state, why):
    """Turned off after its search, before anything was chosen: no row, and the
    lookup itself says the switch stopped it, and which read."""
    ferrum = ih.publisher(FERRUM).publish()
    ih.industry_results = [ferrum.landing]
    ih.collaborators.internet_documents = _off_after(lambda: ih.queries, state)
    lookup = ih.industry_lookup()
    assert ih.web.to_host(FERRUM) == 0 and lookup["skipped"] == []
    assert lookup.get("stopped_by_switch") == state
    assert f"the lookup stopped: {getattr(E, why)}" in lookup["notes"]


@pytest.mark.parametrize("state, why", STATES)
def test_library_copies_the_switch_kept_out_say_which_read(ih, state, why):
    _three(ih)
    assert ih.industry_lookup(case_id="case-ind-a")["status"] == "complete"
    ih.collaborators.internet_documents = _answer(state)
    b = ih.industry_lookup(case_id="case-ind-b")
    assert [(s["reason_code"], s.get("switch")) for s in b["skipped"]] == [(OFF, state)] * 3
    assert b.get("stopped_by_switch") == state


def test_while_on_no_entity_row_or_receipt_carries_a_switch_mark(tmp_path, monkeypatch):
    """Nothing the SPA reads changes while the switch is on: no row has a
    `switch`, no receipt an `internet_documents` check, and the lookup's
    `stopped_by_switch` is null."""
    h = Harness(tmp_path, monkeypatch)
    _site(h)
    h.collaborators.internet_documents = lambda: True
    lookup = _lookup(h)
    assert outcome(lookup, "annual_report")["status"] == "retrieved"
    assert "stopped_by_switch" in lookup and lookup["stopped_by_switch"] is None
    assert not [o for o in lookup["outcomes"] if "switch" in o]
    assert not [r for r in h.receipts(lookup["id"]) if "internet_documents" in r["checks"]]


def test_while_on_no_industry_row_or_receipt_carries_a_switch_mark(ih):
    ferrum = ih.publisher(FERRUM).publish()
    ih.industry_results = [ferrum.landing]
    ih.collaborators.internet_documents = lambda: True
    found = ih.industry_lookup()
    assert found["filed"] and found["stopped_by_switch"] is None
    assert not [s for s in found["skipped"] if "switch" in s]
    assert not [r for r in ih.industry_receipts(found["id"]) if "internet_documents" in r["checks"]]


@pytest.mark.parametrize("answer, state", [(False, "off"), (None, "unreadable")])
def test_the_document_service_says_which_read_refused_the_filing(docs, monkeypatch, answer,
                                                                 state):
    monkeypatch.setattr(doc_resolver, "fetch_internet_documents_enabled", lambda: answer,
                        raising=False)
    r = _post_retrieved(docs)
    assert r.status_code == 409 and r.json()["error"]["code"] == OFF, r.text
    assert r.json()["error"]["details"] == {"switch": state}


# ================================================================ nothing held, so not "held"

@pytest.mark.parametrize("state", ["off", "unreadable"])
def test_a_report_the_switch_stopped_before_it_was_kept_is_not_said_to_be_held(ih, state):
    """The landing check stopped, so the report was to be held for want of
    it; the switch then kept it out of the library. Its receipt's free-release
    check said "Held for an analyst's review", with no entry held and nothing
    filed."""
    metals = _uae(ih)
    ih.industry_results = [metals.report]
    ih.collaborators.internet_documents = _off_after(lambda: ih.site_queries, state)
    lookup = ih.industry_lookup()
    assert ih.library() == [] and ih.filed == [] and lookup["held"] == []
    [receipt] = ih.industry_receipts(lookup["id"])
    check = receipt["checks"]["free_release"]
    assert check["pass"] is None
    assert "Held for an analyst's review" not in check["detail"], check
    assert check["detail"].startswith("Not held for an analyst's review, and not filed"), check
    assert I.UNCHECKED in check["detail"]
    if state == "unreadable":
        assert "switched off" not in check["detail"], check


def test_while_on_a_report_held_for_its_landing_check_is_still_said_to_be_held(ih):
    metals = _uae(ih)
    ih.industry_results = [metals.report]
    ih.site_status = 503
    ih.collaborators.internet_documents = lambda: True
    lookup = ih.industry_lookup()
    [entry] = ih.library(status="held")
    [receipt] = ih.industry_receipts(lookup["id"])
    assert receipt["checks"]["free_release"]["detail"].startswith(
        "Held for an analyst's review"), receipt["checks"]["free_release"]
    assert entry["held"]["reason"] == "unchecked_paywall"


# ================================================================ unreadable, never "read as off"
# A read that failed stops the lookup as off does, and is said as that: its
# reason was "…could not be read, so it was read as off", the one place an
# unreadable stop was called off, under every row, in the note and quoted in
# the receipts. A lookup stored with those words still says which read it was.

UNREADABLE_OPENING = ("whether fetching documents from the internet is switched on could not "
                      "be read")
ROUND_2_UNREADABLE = ("whether fetching documents from the internet is switched on could not be "
                      "read, so it was read as off: nothing more was sent, stored or filed")


def test_an_entity_lookup_an_unreadable_read_stopped_never_says_read_as_off(tmp_path,
                                                                             monkeypatch):
    h = Harness(tmp_path, monkeypatch)
    site = _site(h)
    h.collaborators.internet_documents = _off_after(lambda: h.web.count(site.report) > 0,
                                                    "unreadable")
    lookup = _lookup(h)
    receipts = h.receipts(lookup["id"])
    assert lookup["stopped_by_switch"] == "unreadable" and receipts
    assert outcome(lookup, "annual_report")["reason"] == E.SWITCH_UNREADABLE
    assert "read as off" not in json.dumps([lookup, receipts])
    assert E.SWITCH_UNREADABLE.startswith(UNREADABLE_OPENING)
    assert "switched off" not in E.SWITCH_UNREADABLE


def test_an_industry_lookup_an_unreadable_read_stopped_never_says_read_as_off(ih):
    metals = _uae(ih)
    ih.industry_results = [metals.report]
    ih.collaborators.internet_documents = _off_after(lambda: ih.site_queries, "unreadable")
    lookup = ih.industry_lookup()
    receipts = ih.industry_receipts(lookup["id"])
    assert lookup["stopped_by_switch"] == "unreadable" and receipts
    assert E.SWITCH_UNREADABLE in json.dumps(receipts)
    assert "read as off" not in json.dumps([lookup, receipts])


def test_a_lookup_stored_with_the_earlier_words_still_says_which_read_stopped_it():
    for reason in (ROUND_2_UNREADABLE, E.SWITCH_UNREADABLE):
        assert stopped_by_switch([SWITCH_STOPPED + reason]) == "unreadable", reason
    assert stopped_by_switch([SWITCH_STOPPED + E.SWITCHED_OFF]) == "off"
    assert stopped_by_switch([f"the lookup stopped: {ROUND_2_UNREADABLE[:40]}"]) is None
