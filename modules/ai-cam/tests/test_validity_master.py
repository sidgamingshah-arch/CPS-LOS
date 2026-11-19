"""The document validity master (ADR-0041): one more type on the generic engine.

A rule says how long a document of one TYPE stays current, keyed by the doctype
code. It is a master because it is the bank's credit policy, binding on people
other than the analyst who reads it, which is what maker-checker over a master
is for. Everything a master gets for free (draft, review, publish, history,
diff, rollback, effective-dating, retire, `master.*` audit) is exercised here
once, because a type that misses one of them fails silently: an Excel button that
404s, a bundle import that reports "unknown master type".
"""
from __future__ import annotations

import io
import pathlib
import re
from datetime import timedelta

import openpyxl
import pytest
from fastapi.testclient import TestClient

import cam.services.master_config.main as mc
from cam.common.db import make_engine, make_session_factory, utcnow
from cam.services.master_config import engine as eng
from cam.services.master_config import xlsx_io
from cam.services.master_config.models import MTYPES, Base
from cam.services.master_config.schemas import KEY_FIELD, PAYLOAD_MODELS
from tests.conftest import make_service_headers, make_user_headers
from tests.test_master_config import publish

A1 = make_user_headers("admin1", ["business_admin"])
A2 = make_user_headers("admin2", ["business_admin"])
SERVICE = make_service_headers("document")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TYPES = pathlib.Path(__file__).resolve().parents[1] / "frontend" / "src" / "api" / "types.ts"


@pytest.fixture
def client(tmp_path, monkeypatch):
    engine = make_engine(f"sqlite:///{tmp_path}/mc.db")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(mc, "engine", engine)
    monkeypatch.setattr(mc, "SessionLocal", make_session_factory(engine))
    with TestClient(mc.app) as c:
        yield c


def _doctype(code, name):
    return {"code": code, "name": name, "description": name, "synonyms": [],
            "keywords": ["report"], "active": True}


def _rule(code="industry_report", valid_for=1, unit="years", measured_from="period_end",
          note="Illustrative default — set to the bank's credit policy."):
    return {"doctype_code": code, "valid_for": valid_for, "unit": unit,
            "measured_from": measured_from, "note": note}


def _create(c, seg, key, payload, headers=A1, **extra):
    return c.post(f"/api/masters/{seg}", json={"key": key, "payload": payload,
                                               "change_note": "init", **extra},
                  headers=headers)


def _published_doctype(c, code="industry_report", name="Industry Report"):
    assert _create(c, "doctypes", code, _doctype(code, name)).status_code == 201
    publish(c, "doctypes", code, A1, A2)


def _published(c):
    r = c.get("/api/masters/published/validities", headers=A1)
    assert r.status_code == 200, r.text
    return r.json()


# --------------------------------------------------------- the registry
def test_the_type_is_registered_on_the_generic_engine():
    assert MTYPES["validities"] == "validity"
    assert KEY_FIELD["validity"] == "doctype_code"
    assert PAYLOAD_MODELS["validity"].__name__ == "ValidityPayload"
    assert mc._IMPORT_ORDER["validity"] > mc._IMPORT_ORDER["doctype"], \
        "a rule is validated against its doctype, so the doctype must import first"


# ------------------------------------------------------------- lifecycle
def test_a_rule_is_published_under_maker_checker_and_read_by_name(client, captured_audit):
    c = client
    _published_doctype(c)
    r = _create(c, "validities", "industry_report", _rule())
    assert r.status_code == 201, r.text
    assert r.json()["versions"][0]["status"] == "draft"
    assert _published(c) == [], "a draft is not a rule"

    # the maker cannot approve their own rule
    assert c.post("/api/masters/validities/industry_report/versions/1/submit",
                  headers=A1).status_code == 200
    r = c.post("/api/masters/validities/industry_report/versions/1/approve", headers=A1)
    assert r.status_code == 409 and r.json()["error"]["code"] == "maker_checker_violation"
    r = c.post("/api/masters/validities/industry_report/versions/1/approve", headers=A2)
    assert r.status_code == 200, r.text

    assert _published(c) == [{
        "doctype_code": "industry_report", "doctype_name": "Industry Report",
        "valid_for": 1, "unit": "years", "measured_from": "period_end",
        "note": "Illustrative default — set to the bank's credit policy.", "version": 1}]
    # the services read it with their own token
    assert c.get("/api/masters/published/validities", headers=SERVICE).status_code == 200

    actions = [(e["action"], e["entity_type"], e["entity_label"]) for e in captured_audit
               if e["entity_type"] == "master:validity"]
    assert actions == [("master.created", "master:validity", "industry_report"),
                       ("master.submitted", "master:validity", "industry_report"),
                       ("master.approved", "master:validity", "industry_report")]


def test_the_published_read_is_sorted_and_carries_only_the_five_fields(client):
    c = client
    for code, name in (("web_search", "Web Search"), ("aecb_report", "AECB Report")):
        _published_doctype(c, code, name)
        assert _create(c, "validities", code,
                       _rule(code, 3, "months", "received", note="")).status_code == 201
        publish(c, "validities", code, A1, A2)
    rows = _published(c)
    assert [r["doctype_code"] for r in rows] == ["aecb_report", "web_search"]
    assert rows[0]["doctype_name"] == "AECB Report" and rows[0]["note"] == ""
    stored = c.get("/api/masters/validities/aecb_report/versions/1", headers=A1).json()
    assert set(stored["payload"]) == {"doctype_code", "valid_for", "unit",
                                      "measured_from", "note"}


@pytest.mark.parametrize("key,change,message", [
    ("industry_report", {"doctype_code": "industry_report", "valid_for": 0},
     "valid_for: Input should be greater than or equal to 1"),
    ("industry_report", {"valid_for": -3}, "valid_for: Input should be greater than or equal to 1"),
    ("industry_report", {"valid_for": 121, "unit": "months"},
     "valid_for: Input should be less than or equal to 120"),
    ("industry_report", {"valid_for": 1.5}, "valid_for: Input should be a valid integer"),
    ("industry_report", {"valid_for": "3"}, "valid_for: Input should be a valid integer"),
    ("industry_report", {"valid_for": True}, "valid_for: Input should be a valid integer"),
    ("industry_report", {"valid_for": 1.0}, "valid_for: Input should be a valid integer"),
    ("industry_report", {"valid_for": 11, "unit": "years"},
     "valid_for: 11 years is longer than the 10-year maximum"),
    ("industry_report", {"unit": "days"}, "unit: Input should be 'months' or 'years'"),
    ("industry_report", {"measured_from": "issued"},
     "measured_from: Input should be 'period_end' or 'received'"),
    ("industry_report", {"note": "x" * 501}, "note: String should have at most 500 characters"),
    ("no_such_type", {"doctype_code": "no_such_type"},
     "doctype_code: unknown document type 'no_such_type'"),
    ("annual_report", {}, "payload.doctype_code must equal the item key 'annual_report'"),
    ("Industry Report", {"doctype_code": "Industry Report"}, "key must be a lowercase slug"),
])
def test_the_validator_refuses_what_is_not_a_document_lifetime(client, key, change, message):
    c = client
    _published_doctype(c)
    _published_doctype(c, "annual_report", "Annual Report")
    r = _create(c, "validities", key, {**_rule(), **change})
    assert r.status_code == 422, r.text
    assert any(message in d for d in r.json()["error"]["details"]), r.json()["error"]["details"]


def test_the_bounds_themselves_are_accepted(client):
    c = client
    _published_doctype(c)
    for code, rule in (("industry_report", _rule(valid_for=10)),):
        assert _create(c, "validities", code, rule).status_code == 201
    _published_doctype(c, "aecb_report", "AECB Report")
    assert _create(c, "validities", "aecb_report",
                   _rule("aecb_report", 120, "months")).status_code == 201
    _published_doctype(c, "web_search", "Web Search")
    assert _create(c, "validities", "web_search",
                   _rule("web_search", 1, "months")).status_code == 201


def test_history_diff_rollback_and_effective_dating(client, monkeypatch):
    c = client
    _published_doctype(c)
    _create(c, "validities", "industry_report", _rule())
    publish(c, "validities", "industry_report", A1, A2)

    # v2 dated forward: approved now, in force on the day
    future = (utcnow() + timedelta(days=30)).isoformat()
    r = c.post("/api/masters/validities/industry_report/versions",
               json={"payload": _rule(valid_for=2), "change_note": "two years",
                     "effective_from": future}, headers=A1)
    assert r.status_code == 201, r.text
    publish(c, "validities", "industry_report", A1, A2, version_no=2)
    assert [(x["valid_for"], x["version"]) for x in _published(c)] == [(1, 1)], \
        "a rule dated forward is not in force before its day"
    later = utcnow() + timedelta(days=31)
    monkeypatch.setattr(eng, "utcnow", lambda: later)
    assert [(x["valid_for"], x["version"]) for x in _published(c)] == [(2, 2)]
    monkeypatch.setattr(eng, "utcnow", utcnow)

    diff = c.get("/api/masters/validities/industry_report/diff",
                 params={"from": 1, "to": 2}, headers=A1).json()["diff"]
    assert '-  "valid_for": 1' in diff and '+  "valid_for": 2' in diff

    r = c.post("/api/masters/validities/industry_report/versions/1/rollback", headers=A1)
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "draft" and r.json()["payload"]["valid_for"] == 1


def test_retiring_the_rule_means_the_type_no_longer_expires(client):
    c = client
    _published_doctype(c)
    _create(c, "validities", "industry_report", _rule())
    publish(c, "validities", "industry_report", A1, A2)
    assert c.post("/api/masters/validities/industry_report/retire",
                  json={"reason": "the bank no longer dates these"}, headers=A1).status_code == 200
    assert c.post("/api/masters/validities/industry_report/retire/approve",
                  headers=A2).status_code == 200
    assert _published(c) == []


def test_retiring_a_doctype_is_not_blocked_by_its_rule(client):
    """Decided D6: retiring a doctype means "no longer accepted for NEW
    documents"; the documents already on file keep their rule and keep being
    dated. A rule cannot make generation fail later, which is what a retire
    blocker exists to prevent."""
    c = client
    _published_doctype(c)
    _create(c, "validities", "industry_report", _rule())
    publish(c, "validities", "industry_report", A1, A2)
    r = c.post("/api/masters/doctypes/industry_report/retire",
               json={"reason": "folded into marketing reports"}, headers=A1)
    assert r.status_code == 200, r.text
    assert c.post("/api/masters/doctypes/industry_report/retire/approve",
                  headers=A2).status_code == 200
    rows = _published(c)
    assert [(x["doctype_code"], x["doctype_name"]) for x in rows] == [
        ("industry_report", "industry_report")], "the name falls back to the code"
    # and a retired doctype still validates a new rule version, as every reference does
    r = c.post("/api/masters/validities/industry_report/versions",
               json={"payload": _rule(valid_for=2), "change_note": "x"}, headers=A1)
    assert r.status_code == 201, r.text


# ------------------------------------------------------ bundle and Excel
def test_a_bundle_imports_the_doctype_before_the_rule(client, admin_headers):
    c = client
    body = {"masters": [
        {"mtype": "validity", "key": "valuation_report",
         "payload": _rule("valuation_report", 12, "months")},
        {"mtype": "doctype", "key": "valuation_report",
         "payload": _doctype("valuation_report", "Valuation Report")}]}
    r = c.post("/api/masters/import-bundle", json=body, headers=A1)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["errors"] == [], out["errors"]
    assert [x["entry"] for x in out["created"]] == ["doctype:valuation_report",
                                                    "validity:valuation_report"]
    publish(c, "doctypes", "valuation_report", A1, A2)
    publish(c, "validities", "valuation_report", A1, A2)
    exported = c.get("/api/masters/export-bundle", headers=A1).json()["masters"]
    assert {"mtype": "validity", "key": "valuation_report", "version": 1,
            "payload": _rule("valuation_report", 12, "months")} in exported


def _validity_workbook(rows: list[list]) -> bytes:
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_io.build_type_workbook("validities")))
    for row in rows:
        wb["validities"].append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_the_excel_template_and_upload(client):
    c = client
    r = c.get("/api/masters/validities/xlsx-template", headers=A1)
    assert r.status_code == 200 and r.headers["content-type"] == XLSX
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert "validities" in wb.sheetnames
    header = [cell.value for cell in wb["validities"][1]]
    assert header == ["doctype_code", "valid_for", "unit", "measured_from", "note"]
    assert wb["validities"].cell(row=2, column=1).value.startswith("example")

    assert _create(c, "doctypes", "trade_license",
                   _doctype("trade_license", "Trade License")).status_code == 201
    blob = _validity_workbook([["trade_license", 12, "Months", "received",
                                "renewed annually"]])
    r = c.post("/api/masters/validities/xlsx-upload",
               files={"file": ("v.xlsx", blob, XLSX)}, headers=A1)
    assert r.status_code == 200, r.text
    assert r.json()["errors"] == [], r.json()["errors"]
    assert [x["entry"] for x in r.json()["created"]] == ["validity:trade_license"]
    v = c.get("/api/masters/validities/trade_license/versions/1", headers=A1).json()
    assert v["status"] == "draft"
    assert v["payload"] == {"doctype_code": "trade_license", "valid_for": 12,
                            "unit": "months", "measured_from": "received",
                            "note": "renewed annually"}


@pytest.mark.parametrize("value,message", [
    (1.5, "valid_for: a whole number of months or years, not '1.5'"),
    # one plain sentence for every way of not being a whole number: the generic
    # helper's "is not a valid float" names a type the admin never chose
    ("abc", "valid_for: a whole number of months or years, not 'abc'"),
    (True, "valid_for: a whole number of months or years, not 'True'"),
    ("1e400", "valid_for: a whole number of months or years, not '1e400'"),
])
def test_an_excel_row_that_is_not_a_whole_number_is_a_row_error(value, message):
    """`_num(v, "int")` is int(float(v)): it would import 1.5 years as 1 year,
    silently shortening the bank's rule."""
    entries, errors = xlsx_io.parse_type_workbook(
        "validities", _validity_workbook([["trade_license", value, "months", "received", ""]]))
    assert entries == []
    assert len(errors) == 1 and errors[0]["sheet"] == "validities", errors
    assert message in errors[0]["message"], errors


def test_the_combined_workbook_carries_the_sheet():
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_io.build_template_workbook()))
    assert "validities" in wb.sheetnames
    readme = " ".join(str(c.value) for c in wb["README"]["A"] if c.value)
    assert "validities" in readme and "document validity last" in readme
    entries, errors = xlsx_io.parse_workbook(xlsx_io.build_template_workbook())
    assert errors == [] and not [e for e in entries if e["mtype"] == "validity"], \
        "the shipped example row must be skipped"


# ------------------------------------------------------------ cross-half
def test_payload_fields_match_the_ts_interface():
    """Cross-half (DESIGN 13.4): the workbench form builds `ValidityPayload`. A
    field the TS type lacks is one the form cannot set, and the master then
    publishes its default without anyone having chosen it."""
    from cam.services.master_config.schemas import ValidityPayload

    text = TYPES.read_text()
    start = text.index("export interface ValidityPayload {")
    block = text[start:text.index("}", start)]
    declared = set(re.findall(r"^\s*(\w+)\??:", block, re.M))
    assert set(ValidityPayload.model_fields) == declared, {
        "python": sorted(set(ValidityPayload.model_fields) - declared),
        "typescript": sorted(declared - set(ValidityPayload.model_fields))}
