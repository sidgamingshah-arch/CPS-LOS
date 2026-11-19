"""Document validity on the document service (ADR-0041): what reaches the wire.

Every tag on the two document reads carries a validity computed NOW, from the
published rule and today; completeness carries the readiness warnings. Nothing
is stored, so a new rule re-dates every document on the next read, and nothing
is blocked: an expired required document still counts as present, because the
user's rule is "record, don't block".

The masters read is monkeypatched (`fetch_validity_rules`) and so is the day
(`_today`): a test that read the clock would change its answer at midnight.
"""
from __future__ import annotations

import io
import re
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient

from cam.common import validity as V
from cam.services.document import main as doc_main
from cam.services.document import vaf
from cam.services.document.models import Document, DocumentTag
from tests.conftest import make_user_headers
from tests.test_document_validity import TYPES, ts_keys
from tests.test_orchestration import wired  # noqa: F401  (run creation's fakes)

ANALYST = make_user_headers("analyst1", ["analyst"])
TODAY = date(2026, 10, 30)
# captured at import, before conftest's autouse stub replaces it for each test
REAL_FETCH = doc_main.fetch_validity_rules

INDUSTRY = V.Rule("industry_report", 1, "years", "period_end", version=1,
                  doctype_name="Industry Report")
ANNUAL = V.Rule("annual_report", 18, "months", "period_end", version=2,
                doctype_name="Annual Report")
AECB = V.Rule("aecb_report", 3, "months", "received", version=1, doctype_name="AECB Report")
RULES = {r.doctype_code: r for r in (INDUSTRY, ANNUAL, AECB)}


@pytest.fixture()
def client(monkeypatch):
    # off the network: every other masters read this flow makes, fail-open or not
    monkeypatch.setattr(vaf, "classify_document", lambda filename, text, parties=None: None)
    monkeypatch.setattr(vaf, "fetch_rag_mode", lambda: "off")
    monkeypatch.setattr(doc_main, "fetch_industry_codes", lambda: set())
    monkeypatch.setattr(doc_main, "fetch_codelist", lambda key: {})
    monkeypatch.setattr(doc_main, "fetch_doctype_constraints", lambda code: None)
    monkeypatch.setattr(doc_main, "_today", lambda: TODAY)
    monkeypatch.setattr(doc_main, "fetch_validity_rules", lambda: dict(RULES))
    with TestClient(doc_main.app) as c:
        yield c


def make_case(c):
    r = c.post("/api/cases", json={"borrower_name": "Ferrum Steel LLC", "segment": "corporate",
                                   "relationship": "etb", "industry_code": "IND-STEEL"},
               headers=ANALYST)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def upload(c, case_id, filename, content=None, received: datetime | None = None):
    r = c.post(f"/api/cases/{case_id}/documents",
               files={"file": (filename, io.BytesIO(content or f"text of {filename}".encode()),
                               "text/plain")}, headers=ANALYST)
    assert r.status_code == 201, r.text
    doc = r.json()
    if received is not None:
        with doc_main.SessionLocal() as db:
            db.get(Document, doc["id"]).uploaded_at = received
            db.commit()
    return doc


def tag(c, doc_id, code, label=None, page_range=None):
    r = c.post(f"/api/documents/{doc_id}/tags",
               json={"doctype_code": code, "period_label": label, "page_range": page_range},
               headers=ANALYST)
    assert r.status_code == 201, r.text
    return r.json()


def listed(c, case_id):
    r = c.get(f"/api/cases/{case_id}/documents", headers=ANALYST)
    assert r.status_code == 200, r.text
    return {d["filename"]: d for d in r.json()}


def completeness(c, case_id, monkeypatch, required=()):
    monkeypatch.setattr(doc_main, "fetch_resolved_template",
                        lambda key: {"template_key": key,
                                     "template": {"required_doc_types": list(required)}})
    r = c.get(f"/api/cases/{case_id}/completeness", params={"template_key": "full"},
              headers=ANALYST)
    assert r.status_code == 200, r.text
    return r.json()


# -------------------------------------------------------- the tag carries it
def test_a_tag_with_a_rule_carries_validity_and_one_without_carries_null(client):
    c = client
    case = make_case(c)
    report = upload(c, case, "steel-outlook.txt")
    tag(c, report["id"], "industry_report", "FY2024")
    letter = upload(c, case, "offer.txt")
    tag(c, letter["id"], "offer_letter", "FY2024")
    docs = listed(c, case)
    v = docs["steel-outlook.txt"]["tags"][0]["validity"]
    assert v["status"] == "expired" and v["valid_until"] == "2025-12-31"
    assert v["days_left"] == -303
    assert "taken as 31 December 2024" in v["basis"] and "assumed" in v["basis"]
    assert v["rule"] == INDUSTRY.as_dict()
    assert docs["offer.txt"]["tags"][0]["validity"] is None, "a type with no rule never expires"


def test_a_library_label_reads_by_its_year(client):
    c = client
    case = make_case(c)
    doc = upload(c, case, "outlook.txt")
    tag(c, doc["id"], "industry_report", "2026 ferrum-research.example global-steel-outlook-a1b2c3")
    v = listed(c, case)["outlook.txt"]["tags"][0]["validity"]
    assert (v["status"], v["valid_until"], v["anchor"]) == ("valid", "2027-12-31", "2026-12-31")


def test_a_quarantined_documents_tag_has_no_validity(client):
    c = client
    case = make_case(c)
    bad = upload(c, case, "bad.txt", vaf.EICAR_SIGNATURE)
    assert bad["status"] == "quarantined"
    tag(c, bad["id"], "industry_report", "FY2020")
    assert listed(c, case)["bad.txt"]["tags"][0]["validity"] is None


def test_relabelling_a_tag_re_dates_it_on_the_next_read(client):
    c = client
    case = make_case(c)
    doc = upload(c, case, "outlook.txt")
    t = tag(c, doc["id"], "industry_report", "FY2024")
    assert listed(c, case)["outlook.txt"]["tags"][0]["validity"]["status"] == "expired"
    r = c.patch(f"/api/documents/{doc['id']}/tags/{t['id']}", json={"period_label": "FY2026"},
                headers=ANALYST)
    assert r.status_code == 200, r.text
    assert listed(c, case)["outlook.txt"]["tags"][0]["validity"]["status"] == "valid"


def test_publishing_a_new_rule_re_dates_every_document_at_once(client, monkeypatch):
    """Computed on read, never stored: there is no column to go stale."""
    c = client
    case = make_case(c)
    doc = upload(c, case, "outlook.txt")
    tag(c, doc["id"], "industry_report", "FY2024")
    assert listed(c, case)["outlook.txt"]["tags"][0]["validity"]["status"] == "expired"
    two_years = V.Rule("industry_report", 2, "years", "period_end", version=2,
                       doctype_name="Industry Report")
    monkeypatch.setattr(doc_main, "fetch_validity_rules", lambda: {"industry_report": two_years})
    v = listed(c, case)["outlook.txt"]["tags"][0]["validity"]
    assert (v["status"], v["valid_until"], v["rule"]["version"]) == ("valid", "2026-12-31", 2)
    assert "validity" not in Document.__table__.columns
    assert "validity" not in DocumentTag.__table__.columns


def test_a_received_rule_uses_the_upload_date_and_a_missing_label_falls_back(client):
    c = client
    case = make_case(c)
    bureau = upload(c, case, "aecb.txt", received=datetime(2026, 8, 29, 7, 30))
    tag(c, bureau["id"], "aecb_report", "31 Dec 2020")
    accounts = upload(c, case, "accounts.txt", received=datetime(2026, 3, 2, 11, 0))
    tag(c, accounts["id"], "annual_report")
    docs = listed(c, case)
    v = docs["aecb.txt"]["tags"][0]["validity"]
    assert (v["status"], v["anchor"], v["valid_until"], v["days_left"]) == (
        "expiring_soon", "2026-08-29", "2026-11-29", 30)
    assert v["basis"] == "Valid for 3 months from receipt on 29 August 2026"
    v = docs["accounts.txt"]["tags"][0]["validity"]
    assert v["fallback"] is True and v["measured_from"] == "received"
    assert v["anchor"] == "2026-03-02"
    assert "it has no period label" in v["basis"]


def test_the_warning_window_is_a_setting(client, monkeypatch):
    c = client
    case = make_case(c)
    bureau = upload(c, case, "aecb.txt", received=datetime(2026, 8, 29, 7, 30))
    tag(c, bureau["id"], "aecb_report")
    assert listed(c, case)["aecb.txt"]["tags"][0]["validity"]["status"] == "expiring_soon"
    monkeypatch.setattr(doc_main.settings, "document_validity_warning_days", 10)
    assert listed(c, case)["aecb.txt"]["tags"][0]["validity"]["status"] == "valid"
    monkeypatch.setattr(doc_main.settings, "document_validity_warning_days", -4)
    assert listed(c, case)["aecb.txt"]["tags"][0]["validity"]["status"] == "valid"


def test_the_single_document_read_carries_validity_and_writes_do_not(client):
    """Decided D21: on the two reads only. A write response with a validity
    computed half-way through the write would be a second, divergent answer."""
    c = client
    case = make_case(c)
    doc = upload(c, case, "outlook.txt")
    added = tag(c, doc["id"], "industry_report", "FY2024")
    assert "validity" not in added
    r = c.get(f"/api/documents/{doc['id']}", headers=ANALYST)
    assert r.status_code == 200
    assert r.json()["tags"][0]["validity"]["status"] == "expired"
    patched = c.patch(f"/api/documents/{doc['id']}/tags/{added['id']}",
                      json={"period_label": "FY2025"}, headers=ANALYST).json()
    assert "validity" not in patched
    # the document PATCH returns the whole document, tags included
    moved = c.patch(f"/api/documents/{doc['id']}", json={"party_id": None}, headers=ANALYST)
    assert moved.status_code == 200, moved.text
    assert moved.json()["tags"] and all("validity" not in t for t in moved.json()["tags"])
    again = upload(c, case, "second.txt")
    assert again["tags"] == []


def test_a_case_with_no_tags_makes_no_masters_call(client, monkeypatch):
    calls = []
    monkeypatch.setattr(doc_main, "fetch_validity_rules",
                        lambda: calls.append(1) or dict(RULES))
    c = client
    case = make_case(c)
    assert listed(c, case) == {}
    upload(c, case, "untagged.txt")
    assert listed(c, case)["untagged.txt"]["tags"] == []
    assert calls == []


# ------------------------------------------------------------- an outage
def test_an_unreadable_master_is_unassessed_never_valid(client, monkeypatch):
    monkeypatch.setattr(doc_main, "fetch_validity_rules", lambda: None)
    c = client
    case = make_case(c)
    doc = upload(c, case, "outlook.txt")
    tag(c, doc["id"], "industry_report", "FY2024")
    letter = upload(c, case, "offer.txt")
    tag(c, letter["id"], "offer_letter")
    docs = listed(c, case)
    assert docs["outlook.txt"]["tags"][0]["validity"] == V.unassessed()
    # whether a type has a rule is exactly what cannot be known
    assert docs["offer.txt"]["tags"][0]["validity"] == V.unassessed()
    body = completeness(c, case, monkeypatch, required=["industry_report"])
    assert body["validity_assessed"] is False
    assert [w["code"] for w in body["warnings"]] == ["validity_unassessed"]
    assert body["warnings"][0]["text"] == V.UNASSESSED_TEXT
    assert body["can_proceed"] is True and "industry_report" in body["present"]


# --------------------------------------------------------------- readiness
def test_an_expired_required_document_is_present_and_warned_not_blocked(client, monkeypatch):
    c = client
    case = make_case(c)
    accounts = upload(c, case, "ar-2023.txt")
    tag(c, accounts["id"], "annual_report", "FY2023")
    bureau = upload(c, case, "aecb.txt", received=datetime(2026, 8, 29, 7, 30))
    tag(c, bureau["id"], "aecb_report")
    outlook = upload(c, case, "outlook.txt")
    tag(c, outlook["id"], "industry_report", "FY2024")

    body = completeness(c, case, monkeypatch, required=["annual_report", "aecb_report"])
    assert body["present"] == ["aecb_report", "annual_report", "industry_report"]
    assert body["missing"] == [] and body["can_proceed"] is True
    assert body["validity_assessed"] is True
    first = body["warnings"][0]
    assert (first["code"], first["severity"], first["document_id"], first["doctype_name"]) == (
        "document_expired", "warning", accounts["id"], "Annual Report")
    assert first["text"].endswith("the memo is not blocked.")
    assert [(w["filename"], w["code"]) for w in body["warnings"]] == [
        ("ar-2023.txt", "document_expired"),
        ("outlook.txt", "document_expired"),          # not required, still warned
        ("aecb.txt", "document_expiring_soon")]


def test_older_annual_reports_reach_the_wire_as_superseded(client, monkeypatch):
    c = client
    case = make_case(c)
    ids = {}
    for year in (2023, 2024, 2025):
        d = upload(c, case, f"ar-{year}.txt")
        tag(c, d["id"], "annual_report", f"FY{year}")
        ids[year] = d["id"]
    warnings = completeness(c, case, monkeypatch)["warnings"]
    assert [(w["filename"], w["superseded"]) for w in warnings] == [
        ("ar-2023.txt", True), ("ar-2024.txt", True)]
    assert all(w["superseded_by"] == {"document_id": ids[2025], "filename": "ar-2025.txt",
                                      "period_label": "FY2025", "valid_until": "2027-06-30",
                                      "status": "valid"} for w in warnings)


def test_an_unlabelled_document_does_not_supersede_on_the_wire(client, monkeypatch):
    """Review F3 on the wire: a document tagged with no period label is dated
    from the day it arrived, which is no evidence that it covers a later
    period. The labelled, expired FY2024 accounts stay the headline warning
    instead of being folded under "a newer one is on the file"."""
    c = client
    case = make_case(c)
    dated = upload(c, case, "ar-fy2024.txt", received=datetime(2025, 5, 1))
    tag(c, dated["id"], "annual_report", "FY2024")
    undated = upload(c, case, "ar-scan.txt", received=datetime(2026, 10, 1))
    tag(c, undated["id"], "annual_report")
    warnings = completeness(c, case, monkeypatch)["warnings"]
    assert [(w["filename"], w["superseded"], w["superseded_by"]) for w in warnings] == [
        ("ar-fy2024.txt", False, None)], [w["text"] for w in warnings]


def test_no_rules_published_is_assessed_with_nothing_to_say(client, monkeypatch):
    monkeypatch.setattr(doc_main, "fetch_validity_rules", lambda: {})
    c = client
    case = make_case(c)
    doc = upload(c, case, "outlook.txt")
    tag(c, doc["id"], "industry_report", "FY2001")
    body = completeness(c, case, monkeypatch)
    assert body["validity_assessed"] is True and body["warnings"] == []


def test_an_expired_required_document_does_not_hold_up_run_creation(wired, analyst_headers,
                                                                    monkeypatch):
    """DESIGN 6.4: run creation reads the same documents list, which now carries a
    validity on every tag. An expired required document is still on the case, so
    the run starts WITHOUT proceed_with_gaps and records no gap for it; and the
    tag's validity is not copied into the run, whose record must not carry a date
    computed on one day as if it were evidence."""
    import json

    import cam.services.orchestration.main as orch
    from cam.services.orchestration import resolver, worker
    from tests.test_orchestration import DOCS

    old = V.Rule("audited_financials", 1, "years", "period_end", version=1,
                 doctype_name="Audited Financials")
    docs = [{**d, "tags": [{**t, "validity": V.assess(old, period_label="FY2020",
                                                       received="2021-03-01T00:00:00Z",
                                                       today=TODAY)}
                           for t in d["tags"]]} for d in DOCS]
    assert docs[0]["tags"][0]["validity"]["status"] == "expired"
    monkeypatch.setattr(resolver, "fetch_case_documents", lambda c: docs)
    with TestClient(orch.app) as c:
        r = c.post("/api/runs", json={"case_id": "case-1", "template_key": "corp-etb"},
                   headers=analyst_headers)
        # Drained here, not left queued: the orchestration database outlives the
        # test, and the next suite's drain would otherwise run this one too.
        worker.drain()
    assert r.status_code == 202, r.text
    assert r.json()["gaps"] == []
    assert "validity" not in json.dumps(r.json()) and "Valid for" not in json.dumps(r.json())
    memo = json.dumps(wired["cams"][-1])
    assert "Valid for" not in memo and "expired" not in memo


# ------------------------------------------------- the helper, without a session
def test_with_validity_works_on_plain_dicts(monkeypatch):
    """It takes dicts, so it cannot be handed a live session: the gateway call it
    makes can never sit inside an open database transaction."""
    monkeypatch.setattr(doc_main, "_today", lambda: TODAY)
    monkeypatch.setattr(doc_main, "fetch_validity_rules", lambda: dict(RULES))
    docs = [{"status": "ready", "uploaded_at": "2026-08-29T07:30:00Z",
             "tags": [{"doctype_code": "aecb_report", "period_label": None},
                      {"doctype_code": "offer_letter", "period_label": None}]},
            {"status": "quarantined", "uploaded_at": "2026-08-29T07:30:00Z",
             "tags": [{"doctype_code": "aecb_report", "period_label": None}]},
            {"status": "ready", "uploaded_at": "2026-08-29T07:30:00Z", "tags": []}]
    assert doc_main._with_validity(docs) is True
    assert docs[0]["tags"][0]["validity"]["status"] == "expiring_soon"
    assert docs[0]["tags"][1]["validity"] is None
    assert docs[1]["tags"][0]["validity"] is None
    monkeypatch.setattr(doc_main, "fetch_validity_rules", lambda: None)
    assert doc_main._with_validity(docs) is False
    assert docs[0]["tags"][0]["validity"]["status"] == "unassessed"
    assert docs[1]["tags"][0]["validity"] is None
    # nothing to date: no call, and "assessed"
    monkeypatch.setattr(doc_main, "fetch_validity_rules", lambda: pytest.fail("called"))
    assert doc_main._with_validity([{"status": "ready", "tags": []}]) is True


# ---------------------------------------------------------- the fetch itself
class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def _gateway(monkeypatch, *, resp=None, raises=False):
    seen = {}

    class Client:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def get(self, path, headers=None):
            seen["path"] = path
            if raises:
                raise OSError("connection refused")
            return resp

    def factory(settings, timeout=None):
        seen["timeout"] = timeout
        return Client()

    monkeypatch.setattr(doc_main, "gateway_client", factory)
    return seen


AECB_ROW = {"doctype_code": "aecb_report", "doctype_name": "AECB Report", "valid_for": 3,
            "unit": "months", "measured_from": "received", "note": "", "version": 4}


def test_fetch_validity_rules_reads_the_published_route_with_a_short_timeout(monkeypatch):
    # every row well formed: a row that cannot be parsed is an outage (below)
    seen = _gateway(monkeypatch, resp=_Resp(200, [
        AECB_ROW,
        {"doctype_code": "industry_report", "doctype_name": "Industry Report", "valid_for": 1,
         "unit": "years", "measured_from": "period_end", "note": "", "version": 2}]))
    rules = REAL_FETCH()
    assert seen == {"timeout": 3.0, "path": "/api/masters/published/validities"}
    assert list(rules) == ["aecb_report", "industry_report"]
    assert rules["aecb_report"].version == 4 and rules["industry_report"].version == 2


def test_fetch_validity_rules_reads_nothing_published_as_no_rules(monkeypatch):
    """The control: an empty published list is "no rules", assessed with
    nothing to say, never an outage."""
    _gateway(monkeypatch, resp=_Resp(200, []))
    assert REAL_FETCH() == {}


# --------------------------------------------- a published row it cannot parse
# A published row the pure module cannot parse — an unknown unit or basis, a
# length out of range, a field of the wrong type, no doctype at all — was
# dropped (`V.rules_by_doctype`), so its documents read "no rule", and the
# case page and readiness said nothing of an expiry the bank had published a
# rule for: the guess an outage is kept from making. Read as the master the
# service could not read, as the retrieval service reads such a row (V2-5).
_UNPARSEABLE = {
    "weeks": {"doctype_code": "industry_report", "valid_for": 1, "unit": "weeks",
              "measured_from": "period_end", "version": 3},
    "a_string": {"doctype_code": "industry_report", "valid_for": "1", "unit": "years",
                 "measured_from": "period_end", "version": 3},
    "issued": {"doctype_code": "industry_report", "valid_for": 1, "unit": "years",
               "measured_from": "issued", "version": 3},
    "zero_months": {"doctype_code": "industry_report", "valid_for": 0, "unit": "months",
                    "measured_from": "period_end", "version": 3},
    "a_bool": {"doctype_code": "industry_report", "valid_for": True, "unit": "years",
               "measured_from": "period_end", "version": 3},
    "no_doctype": {"valid_for": 1, "unit": "years", "measured_from": "period_end",
                   "version": 3},
    "not_a_row": "industry_report",
}


@pytest.mark.parametrize("shape", sorted(_UNPARSEABLE))
def test_a_published_row_that_cannot_be_parsed_is_an_outage_never_no_rule(monkeypatch, caplog,
                                                                          shape):
    _gateway(monkeypatch, resp=_Resp(200, [AECB_ROW, _UNPARSEABLE[shape]]))
    with caplog.at_level("WARNING", logger="cam.document"):
        assert REAL_FETCH() is None
    said = [r.getMessage() for r in caplog.records if "cannot be parsed" in r.getMessage()]
    assert len(said) == 1, said
    if shape not in ("no_doctype", "not_a_row"):
        assert said[0].startswith("the published document validity rule industry_report v3 "
                                  "cannot be parsed"), said


@pytest.mark.parametrize("body", [{"items": [AECB_ROW]}, "industry_report", None])
def test_a_published_read_that_is_no_list_is_an_outage_never_no_rules(monkeypatch, body):
    """Iterated as it came, a body that is no list of rows read as "no rules"
    published, every type's documents "no rule"."""
    _gateway(monkeypatch, resp=_Resp(200, body))
    assert REAL_FETCH() is None


def test_an_unparseable_rule_row_reaches_the_case_as_unassessed_with_the_outage_warning(
        client, monkeypatch):
    """On the wire, through the real read: every tag is unassessed — the
    well-formed AECB rule's too, since what the master publishes cannot be
    known whole — and readiness gives the outage warning, never silence."""
    monkeypatch.setattr(doc_main, "fetch_validity_rules", REAL_FETCH)
    _gateway(monkeypatch, resp=_Resp(200, [AECB_ROW, _UNPARSEABLE["weeks"]]))
    c = client
    case = make_case(c)
    outlook = upload(c, case, "outlook.txt")
    tag(c, outlook["id"], "industry_report", "FY2024")
    aecb = upload(c, case, "aecb.txt")
    tag(c, aecb["id"], "aecb_report")
    docs = listed(c, case)
    assert docs["outlook.txt"]["tags"][0]["validity"] == V.unassessed()
    assert docs["aecb.txt"]["tags"][0]["validity"] == V.unassessed()
    body = completeness(c, case, monkeypatch, required=["industry_report"])
    assert body["validity_assessed"] is False
    assert [w["code"] for w in body["warnings"]] == ["validity_unassessed"]
    assert body["warnings"][0]["text"] == V.UNASSESSED_TEXT
    assert body["can_proceed"] is True and "industry_report" in body["present"]


def test_the_same_rule_row_well_formed_reaches_the_case_assessed(client, monkeypatch):
    """The control: the same read with the row well formed dates both tags."""
    monkeypatch.setattr(doc_main, "fetch_validity_rules", REAL_FETCH)
    good = {**_UNPARSEABLE["weeks"], "unit": "years"}
    _gateway(monkeypatch, resp=_Resp(200, [AECB_ROW, good]))
    c = client
    case = make_case(c)
    outlook = upload(c, case, "outlook.txt")
    tag(c, outlook["id"], "industry_report", "FY2024")
    docs = listed(c, case)
    assert docs["outlook.txt"]["tags"][0]["validity"]["status"] == "expired"
    body = completeness(c, case, monkeypatch, required=["industry_report"])
    assert body["validity_assessed"] is True
    assert [w["code"] for w in body["warnings"]] != ["validity_unassessed"]


@pytest.mark.parametrize("kwargs", [{"raises": True}, {"resp": _Resp(503, {})},
                                    {"resp": _Resp(403, {})}])
def test_fetch_validity_rules_fails_open_to_unknown_not_to_no_rules(monkeypatch, kwargs):
    """None is "unknown". An outage reported as {} would read as "nothing
    expires", which is the one wrong answer this must never give."""
    _gateway(monkeypatch, **kwargs)
    assert REAL_FETCH() is None


# ------------------------------------------------------------ cross-half
def test_warning_keys_match_the_ts_interface():
    """Cross-half (DESIGN 13.4): the SPA's `ReadinessWarning` is what the banner
    renders from."""
    docs = [{"id": "d1", "filename": "a.pdf", "party_id": None, "status": "ready",
             "sha256": "1", "uploaded_at": "2026-01-01T00:00:00Z",
             "tags": [{"id": "t1", "doctype_code": "annual_report", "period_label": "FY2022",
                       "page_range": None}]},
            {"id": "d2", "filename": "b.pdf", "party_id": None, "status": "ready",
             "sha256": "2", "uploaded_at": "2026-01-02T00:00:00Z",
             "tags": [{"id": "t2", "doctype_code": "annual_report", "period_label": "FY2023",
                       "page_range": None}]}]
    for d in docs:
        for t in d["tags"]:
            t["validity"] = V.assess(ANNUAL, period_label=t["period_label"],
                                     received=d["uploaded_at"], today=TODAY)
    warning = next(w for w in V.readiness_warnings(docs, assessed=True) if w["superseded"])
    assert ts_keys("ReadinessWarning") == set(warning)
    assert ts_keys("ReadinessWarning", "superseded_by") == set(warning["superseded_by"])
    # and the shape `severity` is documented as: one constant value
    block = TYPES.read_text().split("interface ReadinessWarning", 1)[1]
    assert re.search(r"severity\??:\s*'warning'", block)
