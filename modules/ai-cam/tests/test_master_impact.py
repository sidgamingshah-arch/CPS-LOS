"""What a master change affects, said before it lands (ADR-0047).

An approver used to see a JSON diff and, on a retirement only, a 409 naming at
most five blockers, all of them read from the version in force today. The
report behind `GET /api/masters/{type}/{key}/impact[?version=N]` reads every
published version — the one in force and every one scheduled to come into
force — and says what retiring the item, or publishing one version of it, would
block, weaken and change, and what it did not look at.

Each test names the misreading it prevents.
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import cam.services.master_config.main as mc
from cam.common.db import make_engine, make_session_factory, utcnow
from cam.services.master_config.models import Base, MasterItem, MasterVersion, Setting
from tests.conftest import make_service_headers, make_user_headers
from tests.test_master_config import publish

A1 = make_user_headers("admin1", ["business_admin"])
A2 = make_user_headers("admin2", ["business_admin"])
ANALYST = make_user_headers("analyst1", ["analyst"])
REVIEWER = make_user_headers("reviewer1", ["reviewer"])
IT_ADMIN = make_user_headers("itadmin1", ["it_admin"])
SERVICE = make_service_headers()

REPORT_KEYS = {"mtype", "key", "change", "version", "replaces", "effective_from",
               "blocking", "affected", "changes", "not_assessed"}
REF_KEYS = {"mtype", "key", "version", "via", "effect", "message"}
EFFECTS = {"blocks_runs", "degrades", "informational"}
CHANGE_KEYS = {"field", "added", "removed", "before", "after"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    eng = make_engine(f"sqlite:///{tmp_path}/mc.db")
    Base.metadata.create_all(eng)
    monkeypatch.setattr(mc, "engine", eng)
    monkeypatch.setattr(mc, "SessionLocal", make_session_factory(eng))
    with TestClient(mc.app) as c:
        yield c


# ---- payloads and lifecycle steps ------------------------------------------

def _doctype(code, active=True):
    return {"code": code, "name": code.replace("_", " ").title(), "description": code,
            "synonyms": [], "keywords": ["thing"], "active": active}


def _prompt(code, sources=(), text=None, product=""):
    return {"section_code": code, "section_name": code.replace("_", " ").title(),
            "scope": "section", "prompt_text": text or f"Draft the {code} section.",
            "source_doc_types": list(sources), "uses_industry_kpis": False,
            "product_code": product}


def _template(key, sections, required=(), segment="any", products=(), instructions=""):
    return {"name": f"Template {key}", "segment": segment, "relationship": "any",
            "products": list(products), "template_instructions": instructions,
            "generated_sections_part": "",
            "sections": [{"order": i + 1, "section_code": s, "mandatory": True,
                          "include_if_doctype": None, "length_guidance": "",
                          "fixed_format": False, "depends_on": [], "depends_on_all": False}
                         for i, s in enumerate(sections)],
            "required_doc_types": list(required)}


def _industry(code):
    return {"sector_code": "mfg", "sector_name": "Manufacturing",
            "industry_code": code, "industry_name": code.title()}


def _future(days=40):
    return (utcnow() + timedelta(days=days)).replace(microsecond=0)


def _create(c, seg, key, payload, effective_from=None):
    body = {"key": key, "payload": payload, "change_note": "init"}
    if effective_from:
        body["effective_from"] = effective_from.isoformat()
    r = c.post(f"/api/masters/{seg}", json=body, headers=A1)
    assert r.status_code == 201, r.text


def _publish(c, seg, key, payload):
    _create(c, seg, key, payload)
    publish(c, seg, key, A1, A2)


def _new_version(c, seg, key, payload, effective_from=None) -> int:
    body = {"payload": payload, "change_note": "next"}
    if effective_from:
        body["effective_from"] = effective_from.isoformat()
    r = c.post(f"/api/masters/{seg}/{key}/versions", json=body, headers=A1)
    assert r.status_code == 201, r.text
    return r.json()["version_no"]


def _publish_version(c, seg, key, payload, effective_from=None) -> int:
    version_no = _new_version(c, seg, key, payload, effective_from)
    publish(c, seg, key, A1, A2, version_no=version_no)
    return version_no


def _impact(c, seg, key, version=None, headers=A1) -> dict:
    path = f"/api/masters/{seg}/{key}/impact" + (f"?version={version}" if version else "")
    r = c.get(path, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _refs(entries, *fields):
    return [tuple(e[f] for f in fields) for e in entries]


# ---- the retire check is the report ----------------------------------------

def test_the_retire_blockers_are_the_reports_blocking_entries(client):
    """The 409 and the report cannot disagree: the refusal is the report's
    blocking entries, the first five of them, in the report's order and in its
    words. The report lists every one, where the refusal stops at five."""
    c = client
    _publish(c, "doctypes", "spreads", _doctype("spreads"))
    for n in range(6):
        _publish(c, "prompts", f"sec{n}", _prompt(f"sec{n}", ["spreads"]))
    _publish(c, "templates", "memo", _template("memo", ["sec0"], required=["spreads"]))

    report = _impact(c, "doctypes", "spreads")
    assert set(report) == REPORT_KEYS
    assert (report["mtype"], report["key"], report["change"]) == ("doctype", "spreads", "retire")
    assert (report["version"], report["replaces"], report["effective_from"]) == (None, None, None)
    messages = [r["message"] for r in report["blocking"]]
    assert messages == ([f"prompt 'sec{n}' grounds a section on it" for n in range(6)]
                        + ["template 'memo' requires it"])
    assert all(set(r) == REF_KEYS for r in report["blocking"])
    assert _refs(report["blocking"], "mtype", "key", "version", "via", "effect")[-2:] == [
        ("prompt", "sec5", 1, "source_doc_types", "blocks_runs"),
        ("template", "memo", 1, "required_doc_types", "blocks_runs")]

    r = c.post("/api/masters/doctypes/spreads/retire", json={"reason": "tidy up"}, headers=A1)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["message"] == (
        "doctype 'spreads' is still in use: " + "; ".join(messages[:5]))

    # the same words at approval, for a dependent published while the proposal waited
    _publish(c, "doctypes", "rates", _doctype("rates"))
    assert c.post("/api/masters/doctypes/rates/retire", json={"reason": "unused"},
                  headers=A1).status_code == 200
    _publish(c, "prompts", "pricing", _prompt("pricing", ["rates"]))
    waiting = _impact(c, "doctypes", "rates")
    r = c.post("/api/masters/doctypes/rates/retire/approve", headers=A2)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["message"] == (
        "doctype 'rates' is now in use again: "
        + "; ".join(x["message"] for x in waiting["blocking"][:5]))
    assert [x["message"] for x in waiting["blocking"]] == [
        "prompt 'pricing' grounds a section on it"]


def test_a_dependent_in_a_scheduled_version_blocks_retirement(client):
    """The gap the map's probe confirmed: a template v2 published to come into
    force next month requires a type v1 does not. Checked against the version
    in force alone, the type retired cleanly — and on v2's day every run of the
    template failed on a type with no published version. Refused on proposal,
    and on approval of a proposal that was safe when it was made."""
    c = client
    _publish(c, "doctypes", "later_doc", _doctype("later_doc"))
    _publish(c, "prompts", "sec_a", _prompt("sec_a"))
    _publish(c, "templates", "tmpl", _template("tmpl", ["sec_a"]))
    when = _future()
    v2 = _publish_version(c, "templates", "tmpl",
                          _template("tmpl", ["sec_a"], required=["later_doc"]), when)
    says = f"template 'tmpl' (v{v2}, in force from {when.date().isoformat()}) requires it"

    report = _impact(c, "doctypes", "later_doc")
    assert _refs(report["blocking"], "mtype", "key", "version", "via", "effect", "message") == [
        ("template", "tmpl", v2, "required_doc_types", "blocks_runs", says)]
    r = c.post("/api/masters/doctypes/later_doc/retire", json={"reason": "withdrawn"},
               headers=A1)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["message"] == f"doctype 'later_doc' is still in use: {says}"

    # proposed while nothing depended on it; then a scheduled version came to
    _publish(c, "doctypes", "other_doc", _doctype("other_doc"))
    assert c.post("/api/masters/doctypes/other_doc/retire", json={"reason": "unused"},
                  headers=A1).status_code == 200
    later = _future(60)
    v3 = _publish_version(c, "templates", "tmpl",
                          _template("tmpl", ["sec_a"], required=["later_doc", "other_doc"]),
                          later)
    r = c.post("/api/masters/doctypes/other_doc/retire/approve", headers=A2)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["message"] == (
        "doctype 'other_doc' is now in use again: template 'tmpl' "
        f"(v{v3}, in force from {later.date().isoformat()}) requires it")
    # one entry per dependent: v3 requires later_doc too, but v2 already said so
    assert [x["message"] for x in _impact(c, "doctypes", "later_doc")["blocking"]] == [says]


def test_a_retirement_proposed_before_a_scheduled_dependent_is_refused_at_approval(client):
    """A proposal made under the old rule, which looked only at the version in
    force, may be waiting while a scheduled version depends on the item. The
    approval checks again with scheduled versions included, so it is refused —
    and nothing is withdrawn."""
    c = client
    _publish(c, "doctypes", "later_doc", _doctype("later_doc"))
    _publish(c, "prompts", "sec_a", _prompt("sec_a"))
    _publish(c, "templates", "tmpl", _template("tmpl", ["sec_a"]))
    when = _future()
    v2 = _publish_version(c, "templates", "tmpl",
                          _template("tmpl", ["sec_a"], required=["later_doc"]), when)
    # the proposal as the old check let it through, written as that route wrote it
    with mc.SessionLocal() as db:
        item = mc.eng.get_item(db, "doctype", "later_doc")
        mc.eng.request_retire(db, item, mc.eng.published_version(db, item), "admin1",
                              "no longer accepted")
        db.commit()

    r = c.post("/api/masters/doctypes/later_doc/retire/approve", headers=A2)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["message"] == (
        "doctype 'later_doc' is now in use again: template 'tmpl' "
        f"(v{v2}, in force from {when.date().isoformat()}) requires it")
    detail = c.get("/api/masters/doctypes/later_doc", headers=A1).json()
    assert detail["published_version"] == 1
    assert [v["status"] for v in detail["versions"]] == ["published"]


# ---- reported, never blocking ----------------------------------------------

def test_policy_evidence_is_reported_but_does_not_block(client):
    """A policy item evidenced by a retired type becomes "cannot assess" — a
    weakening the approver should see, not a run that fails."""
    c = client
    _publish(c, "doctypes", "valuation", _doctype("valuation"))
    _publish(c, "policies", "generic", {
        "country_code": "generic", "name": "Group policy", "items": [
            {"code": "cover", "requirement": "Security cover of at least 1.25x",
             "evidence_doc_types": ["valuation"]},
            {"code": "ltv", "requirement": "Loan to value of at most 70 percent",
             "evidence_doc_types": ["valuation"]}]})

    report = _impact(c, "doctypes", "valuation")
    assert report["blocking"] == []
    assert _refs(report["affected"], "mtype", "key", "version", "via", "effect", "message") == [
        ("policy", "generic", 1, "items.evidence_doc_types", "degrades",
         "policy 'generic' uses it as evidence for items 'cover', 'ltv'")]
    assert c.post("/api/masters/doctypes/valuation/retire", json={"reason": "not accepted"},
                  headers=A1).status_code == 200


def test_a_validity_rule_is_reported_and_still_does_not_block(client):
    """Decided D6 (ADR-0041), and pinned by test_validity_master: a rule never
    blocks retiring its type. It is reported, because the documents already
    filed under the type keep being dated."""
    c = client
    _publish(c, "doctypes", "industry_report", _doctype("industry_report"))
    _publish(c, "validities", "industry_report", {
        "doctype_code": "industry_report", "valid_for": 1, "unit": "years",
        "measured_from": "period_end", "note": ""})

    report = _impact(c, "doctypes", "industry_report")
    assert report["blocking"] == []
    assert _refs(report["affected"], "mtype", "key", "via", "effect") == [
        ("validity", "industry_report", "doctype_code", "informational"),
        # and the platform's own code files and reads industry reports by it
        ("doctype", "industry_report", "read_by_code", "degrades")]
    assert report["affected"][0]["message"] == (
        "validity rule 'industry_report' dates documents of this type, and keeps "
        "dating those already filed")
    assert c.post("/api/masters/doctypes/industry_report/retire",
                  json={"reason": "folded into another type"}, headers=A1).status_code == 200


def test_a_placeholder_reference_is_reported(client):
    """`{{doc:x}}` renders as a marker pointing at a document of that type. Once
    the type is gone it points at nothing: nothing fails, the prompt weakens."""
    c = client
    _publish(c, "doctypes", "rating_letter", _doctype("rating_letter"))
    _publish(c, "prompts", "rating", _prompt(
        "rating", text="Summarise the rating, citing {{doc:rating_letter}} where it applies."))
    _publish(c, "templates", "memo", _template(
        "memo", ["rating"], instructions="Read {{doc:rating_letter}} before drafting."))

    report = _impact(c, "doctypes", "rating_letter")
    assert report["blocking"] == []
    assert _refs(report["affected"], "mtype", "key", "via", "effect", "message") == [
        ("prompt", "rating", "prompt_text", "degrades",
         "prompt 'rating' names it in a {{doc:rating_letter}} placeholder"),
        ("template", "memo", "template_instructions", "degrades",
         "template 'memo' names it in a {{doc:rating_letter}} placeholder")]
    assert c.post("/api/masters/doctypes/rating_letter/retire", json={"reason": "unused"},
                  headers=A1).status_code == 200


def test_kpi_sections_are_reported_with_the_injection_setting(client):
    """A metric assigned to a section only reaches a memo while KPI injection is
    on, which it ships off. The report says which, from the setting as stored."""
    c = client
    _publish(c, "industries", "steel", _industry("steel"))
    _publish(c, "prompts", "financials", _prompt("financials"))
    _publish(c, "kpi-sets", "steel", {"industry_code": "steel", "kpis": [
        {"code": "gearing", "name": "Gearing", "polarity": "lower_better",
         "sections": ["financials"]},
        {"code": "margin", "name": "EBITDA margin", "polarity": "higher_better"}]})

    off = _impact(c, "prompts", "financials")
    assert off["blocking"] == []
    assert _refs([r for r in off["affected"] if r["mtype"] == "kpi_set"],
                 "key", "version", "via", "effect", "message") == [
        ("steel", 1, "kpis.sections", "informational",
         "KPI set 'steel' assigns metric 'gearing' to this section (KPI injection is off)")]

    with mc.SessionLocal() as db:
        db.add(Setting(key="kpi_injection_enabled", value={"value": True}, updated_by="admin1"))
        db.commit()
    on = _impact(c, "prompts", "financials")
    assert _refs([r for r in on["affected"] if r["mtype"] == "kpi_set"],
                 "key", "via", "effect", "message") == [
        ("steel", "kpis.sections", "degrades",
         "KPI set 'steel' assigns metric 'gearing' to this section (KPI injection is on)")]


# ---- what publishing a version changes ---------------------------------------

def test_deactivating_a_required_doctype_is_reported_on_the_draft(client):
    """A deactivated type drops out of tagging while a template still requires
    it, so every case for that template stops at "required documents are
    missing". Run creation does not fail on it, so it weakens rather than
    blocks — and it is said on the draft, before anyone approves it."""
    c = client
    _publish(c, "doctypes", "spreads", _doctype("spreads"))
    _publish(c, "prompts", "financials", _prompt("financials", ["spreads"]))
    _publish(c, "templates", "memo", _template("memo", ["financials"], required=["spreads"]))
    v2 = _new_version(c, "doctypes", "spreads", _doctype("spreads", active=False))

    report = _impact(c, "doctypes", "spreads", version=v2)
    assert set(report) == REPORT_KEYS
    assert (report["change"], report["version"], report["replaces"],
            report["effective_from"]) == ("publish", v2, 1, None)
    assert report["changes"] == [{"field": "active", "before": True, "after": False}]
    assert report["blocking"] == []
    assert _refs(report["affected"], "mtype", "key", "version", "via", "effect") == [
        ("prompt", "financials", 1, "source_doc_types", "degrades"),
        ("template", "memo", 1, "required_doc_types", "degrades")]
    assert report["affected"][1]["message"] == (
        "template 'memo' requires it, and once it is deactivated no new document "
        "is tagged as this type")


def test_removing_a_code_list_entry_reports_its_users(client):
    """Intake and the dropdowns offer only a list's active entries, so a code
    taken out of the list leaves every master that names it serving nothing."""
    c = client
    _publish(c, "codelists", "segment", {"name": "segment", "entries": [
        {"code": "corporate", "label": "Corporate"}]})
    product = {"name": "product", "parent_list": "segment", "entries": [
        {"code": "term_loan", "label": "Term Loan", "parent_code": "corporate"},
        {"code": "trade", "label": "Trade", "parent_code": "corporate"}]}
    _publish(c, "codelists", "product", product)
    _publish(c, "prompts", "structure", _prompt("structure"))
    _publish(c, "prompts", "structure__any__term_loan",
             _prompt("structure", product="term_loan"))
    _publish(c, "templates", "memo", _template("memo", ["structure"], segment="corporate",
                                               products=["term_loan", "trade"]))

    removed = _new_version(c, "codelists", "product", {**product, "entries": [
        product["entries"][1]]})
    report = _impact(c, "codelists", "product", version=removed)
    assert report["changes"] == [{"field": "entries", "removed": ["term_loan"]}]
    assert report["blocking"] == []
    assert _refs(report["affected"], "mtype", "key", "via", "effect", "message") == [
        ("template", "memo", "products", "degrades",
         "template 'memo' offers product 'term_loan', which this version removes"),
        ("prompt", "structure__any__term_loan", "product_code", "degrades",
         "prompt variant 'structure__any__term_loan' is written for product 'term_loan', "
         "which this version removes")]

    deactivated = _new_version(c, "codelists", "product", {**product, "entries": [
        product["entries"][0], {**product["entries"][1], "active": False}]})
    report = _impact(c, "codelists", "product", version=deactivated)
    assert report["changes"] == [{"field": "entries.active", "removed": ["trade"]}]
    assert _refs(report["affected"], "key", "message") == [
        ("memo", "template 'memo' offers product 'trade', which this version deactivates")]

    # a version that only adds an entry takes nothing out of use, so it reaches
    # no master that names one
    added = _new_version(c, "codelists", "product", {**product, "entries": [
        *product["entries"], {"code": "overdraft", "label": "Overdraft",
                              "parent_code": "corporate"}]})
    report = _impact(c, "codelists", "product", version=added)
    assert report["changes"] == [{"field": "entries", "added": ["overdraft"]}]
    assert (report["blocking"], report["affected"]) == ([], [])

    # and a parent's code taken out leaves the child list's entries under nothing
    segment = _new_version(c, "codelists", "segment", {"name": "segment", "entries": [
        {"code": "sme", "label": "SME"}]})
    report = _impact(c, "codelists", "segment", version=segment)
    assert {"field": "entries", "added": ["sme"], "removed": ["corporate"]} in report["changes"]
    assert _refs(report["affected"], "mtype", "key", "via", "message") == [
        ("template", "memo", "segment",
         "template 'memo' serves segment 'corporate', which this version removes"),
        ("codelist", "product", "entries.parent_code",
         "code list 'product' files 2 entries under 'corporate', which this version removes")]


def test_a_template_version_reports_sections_added_and_removed(client):
    """A template's sections are what the house heading mapping is keyed on, and
    the output service keeps that mapping: the report says which sections
    change, and that it did not look at the mapping. A section whose prompt has
    no published version would fail every run of the template, so it blocks."""
    c = client
    for code in ("intro", "risks"):
        _publish(c, "prompts", code, _prompt(code))
    _create(c, "prompts", "outlook", _prompt("outlook"))  # a draft: nothing resolves it
    _publish(c, "templates", "memo", _template("memo", ["intro", "risks"]))
    v2 = _new_version(c, "templates", "memo", _template("memo", ["intro", "outlook"]))

    report = _impact(c, "templates", "memo", version=v2)
    assert (report["change"], report["replaces"]) == ("publish", 1)
    assert report["changes"] == [{"field": "sections", "added": ["outlook"],
                                  "removed": ["risks"]}]
    assert "the house heading mapping" in [n["what"] for n in report["not_assessed"]]
    assert _refs(report["blocking"], "mtype", "key", "version", "via", "effect", "message") == [
        ("prompt", "outlook", None, "sections.section_code", "blocks_runs",
         "this version has prompt 'outlook' as a section, which has no published version")]


def test_a_scheduled_version_of_the_item_itself_is_reported(client):
    """Retiring withdraws the version in force and nothing else, so a version of
    the item scheduled for next month brings it back on its day. Approving a
    version in force at once retires every other published version, the
    scheduled one included, and a later number dated earlier shadows it for
    good. Each was silent; each is said."""
    c = client
    _publish(c, "doctypes", "spreads", _doctype("spreads"))
    when = _future()
    v2 = _publish_version(c, "doctypes", "spreads", _doctype("spreads"), when)
    day = when.date().isoformat()

    retire = _impact(c, "doctypes", "spreads")
    assert _refs(retire["affected"], "mtype", "key", "version", "via", "effect", "message") == [
        ("doctype", "spreads", v2, "effective_from", "informational",
         f"its v{v2} comes into force on {day}, and retiring the version in force does "
         "not withdraw it")]

    lost = ("doctype", "spreads", v2, "effective_from", "informational",
            f"its v{v2}, scheduled to come into force on {day}, would no longer come into force")
    fields = ("mtype", "key", "version", "via", "effect", "message")
    at_once = _new_version(c, "doctypes", "spreads", _doctype("spreads", active=False))
    report = _impact(c, "doctypes", "spreads", version=at_once)
    assert report["replaces"] == 1
    assert lost in _refs(report["affected"], *fields)
    earlier = _new_version(c, "doctypes", "spreads", _doctype("spreads"), _future(20))
    report = _impact(c, "doctypes", "spreads", version=earlier)
    assert report["replaces"] == 1
    assert lost in _refs(report["affected"], *fields)
    # dated after it, a version takes over from the scheduled one instead
    later = _new_version(c, "doctypes", "spreads", _doctype("spreads"), _future(90))
    report = _impact(c, "doctypes", "spreads", version=later)
    assert report["replaces"] == v2
    assert [r for r in report["affected"] if r["via"] == "effective_from"] == []


def test_an_older_version_still_published_comes_back_when_the_one_in_force_is_retired(client):
    """A version approved for a later date leaves the one before it published,
    so there is never a day with none, and nothing retires that one when the
    day comes. Retiring then withdraws the version in force alone, and the
    older one is back in force at once: the item stays in service. That was
    silent; it is said."""
    c = client
    _publish(c, "doctypes", "spreads", _doctype("spreads"))
    v2 = _publish_version(c, "doctypes", "spreads", _doctype("spreads"), _future())
    with mc.SessionLocal() as db:  # v2's day comes
        item = mc.eng.get_item(db, "doctype", "spreads")
        mc.eng.get_version(db, item, v2).effective_from = (
            utcnow() - timedelta(days=1)).replace(tzinfo=None)
        db.commit()
    assert c.get("/api/masters/doctypes/spreads", headers=A1).json()["published_version"] == v2

    report = _impact(c, "doctypes", "spreads")
    assert report["blocking"] == []
    assert _refs(report["affected"], "mtype", "key", "version", "via", "effect", "message") == [
        ("doctype", "spreads", 1, "status", "informational",
         "its v1 is still published, so retiring the version in force brings v1 back "
         "into force")]
    assert c.post("/api/masters/doctypes/spreads/retire", json={"reason": "withdrawn"},
                  headers=A1).status_code == 200
    assert c.post("/api/masters/doctypes/spreads/retire/approve", headers=A2).status_code == 200
    assert c.get("/api/masters/doctypes/spreads", headers=A1).json()["published_version"] == 1


def test_the_report_never_says_nothing_is_affected_when_it_assessed_nothing(client):
    """ADR-0033: finding nothing in what was looked at is not the claim that
    nothing is affected. For every type, retiring or publishing, the report names
    what it did not look at — so a report that found nothing still says so."""
    c = client
    _publish(c, "doctypes", "lonely", _doctype("lonely"))
    _publish(c, "prompts", "alone", _prompt("alone"))
    _publish(c, "templates", "solo", _template("solo", ["alone"]))
    _publish(c, "industries", "steel", _industry("steel"))
    _publish(c, "kpi-sets", "steel", {"industry_code": "steel", "kpis": [
        {"code": "gearing", "name": "Gearing", "polarity": "lower_better"}]})
    _publish(c, "codelists", "currency", {"name": "currency", "entries": [
        {"code": "aed", "label": "UAE Dirham"}]})
    _publish(c, "policies", "generic", {"country_code": "generic", "name": "Group policy",
                                        "items": [{"code": "kyc",
                                                   "requirement": "KYC must be complete"}]})
    _publish(c, "validities", "lonely", {"doctype_code": "lonely", "valid_for": 12,
                                         "unit": "months", "measured_from": "received",
                                         "note": ""})
    items = [("doctypes", "lonely"), ("prompts", "alone"), ("templates", "solo"),
             ("industries", "steel"), ("kpi-sets", "steel"), ("codelists", "currency"),
             ("policies", "generic"), ("validities", "lonely")]

    nothing_found = _impact(c, "codelists", "currency")
    assert (nothing_found["blocking"], nothing_found["affected"]) == ([], [])
    for seg, key in items:
        for version in (None, 1):
            report = _impact(c, seg, key, version=version)
            assert report["not_assessed"], (seg, key, version)
            for n in report["not_assessed"]:
                assert set(n) == {"what", "why"} and n["what"] and n["why"], n
            for ref in report["blocking"] + report["affected"]:
                assert set(ref) == REF_KEYS and ref["effect"] in EFFECTS, ref
            for change in report["changes"]:
                assert "field" in change and set(change) <= CHANGE_KEYS, change


# ---- who may read it, and that reading it changes nothing -------------------

def test_a_draft_impact_needs_the_draft_capability(client):
    """A draft's content is its maker's until it is published, as
    `GET .../versions/{n}` rules: the report on publishing it says what it
    changes, so it is held to the same rule. The retirement report and a
    published version's report read only published versions."""
    c = client
    _publish(c, "doctypes", "spreads", _doctype("spreads"))
    v2 = _new_version(c, "doctypes", "spreads", _doctype("spreads", active=False))
    path = "/api/masters/doctypes/spreads/impact"

    r = c.get(f"{path}?version={v2}", headers=ANALYST)
    assert r.status_code == 403, r.text
    assert "only published versions are visible to this role" in r.json()["error"]["message"]
    for headers in (A1, SERVICE):
        assert c.get(f"{path}?version={v2}", headers=headers).status_code == 200
    assert c.post(f"/api/masters/doctypes/spreads/versions/{v2}/submit",
                  headers=A1).status_code == 200
    assert c.get(f"{path}?version={v2}", headers=REVIEWER).status_code == 403

    for headers in (ANALYST, REVIEWER, A1, SERVICE):
        assert c.get(f"{path}?version=1", headers=headers).status_code == 200
        assert c.get(path, headers=headers).status_code == 200
    # the platform administrator holds no masters capability at all
    assert c.get(path, headers=IT_ADMIN).status_code == 403
    assert c.get(f"{path}?version=9", headers=A1).status_code == 404
    assert c.get("/api/masters/doctypes/nope/impact", headers=A1).status_code == 404


def test_the_impact_route_writes_nothing(client, captured_audit):
    """A read: no row changes and no audit event, because nothing happened."""
    c = client
    _publish(c, "doctypes", "spreads", _doctype("spreads"))
    _publish(c, "prompts", "financials", _prompt("financials", ["spreads"]))
    _publish(c, "templates", "memo", _template("memo", ["financials"], required=["spreads"]))
    v2 = _new_version(c, "doctypes", "spreads", _doctype("spreads", active=False))

    def rows():
        with mc.SessionLocal() as db:
            return {model.__tablename__: sorted(
                (tuple(str(getattr(row, col.name)) for col in model.__table__.columns)
                 for row in db.scalars(select(model)).all()))
                for model in (MasterItem, MasterVersion, Setting)}

    before, emitted = rows(), len(captured_audit)
    for path in ("/api/masters/doctypes/spreads/impact",
                 f"/api/masters/doctypes/spreads/impact?version={v2}",
                 "/api/masters/doctypes/spreads/impact?version=1",
                 "/api/masters/templates/memo/impact"):
        assert c.get(path, headers=A1).status_code == 200, path
    assert rows() == before
    assert captured_audit[emitted:] == []
