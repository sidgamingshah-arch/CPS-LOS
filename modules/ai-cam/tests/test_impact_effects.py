"""What a retirement weakens, and what a version brings back, said in the report
(ADR-0047).

The review found retirements the report called harmless: a country policy whose
checks then vanish from every run exposed to the country, a prompt variant whose
transactions are then drafted from the base prompt, a document type the platform
itself reads by its code, and a shadowed version that comes back into force
needing a master that is gone. Each is now an affected entry, never a blocking
one, so the guard and the 409 are what they were. A first version lists no
field changes, and the report calls the conversational assistant, and a
policy's country, what the screens call them.
"""
from __future__ import annotations

import inspect
import pathlib
import re
from datetime import timedelta

from cam.common.db import utcnow
import cam.services.master_config.main as mc
from cam.services.master_config import impact
from tests.test_master_impact import (A1, A2, _create, _doctype, _future, _impact,  # noqa: F401
                                      _industry, _new_version, _prompt, _publish,
                                      _publish_version, _refs, _template, client)
from tests.test_master_config import publish

FIELDS = ("mtype", "key", "version", "via", "effect", "message")
ROOT = pathlib.Path(__file__).resolve().parents[1]


def _retire(c, seg: str, key: str) -> None:
    assert c.post(f"/api/masters/{seg}/{key}/retire", json={"reason": "obsolete"},
                  headers=A1).status_code == 200
    assert c.post(f"/api/masters/{seg}/{key}/retire/approve", headers=A2).status_code == 200


# ---- a policy ---------------------------------------------------------------

def test_retiring_a_country_policy_says_its_checks_stop_for_every_run_exposed_to_it(client):
    """An absent check reads as a satisfied one (resolve_checklist): the checks
    of a retired country policy drop out of every new run for a case exposed to
    the country, and the report said nothing was affected."""
    c = client
    _publish(c, "policies", "generic", {"country_code": "generic", "name": "Group policy",
                                        "items": [{"code": "kyc",
                                                   "requirement": "KYC must be complete"}]})
    _publish(c, "policies", "gb", {"country_code": "gb", "name": "UK policy", "items": [
        {"code": "ltv", "requirement": "LTV below seventy"},
        {"code": "dscr", "requirement": "DSCR above one point two"}]})

    report = _impact(c, "policies", "gb")
    assert report["blocking"] == []
    assert _refs(report["affected"], *FIELDS) == [
        ("policy", "gb", 1, "items", "degrades",
         "every new run for a case exposed to country GB stops checking its 2 items")]
    # which cases are exposed is recorded on each case, which this report does not read
    assert [n["what"] for n in report["not_assessed"]] == ["cases", "runs in flight"]
    assert report["not_assessed"][0]["why"] == (
        "the document service keeps the countries each case is exposed to, and this "
        "report names no case")
    # the bank-wide policy is every case's
    report = _impact(c, "policies", "generic")
    assert _refs(report["affected"], "via", "effect", "message") == [
        ("items", "degrades", "every new run, for any case, stops checking its 1 item")]
    # said, not refused
    _retire(c, "policies", "gb")
    after = c.get("/api/masters/resolve/checklist?country=gb", headers=A1).json()
    assert {i["code"] for i in after["policy_items"]} == {"kyc"}


def test_a_policy_retirement_names_its_country_as_the_screens_show_it():
    """A country policy is keyed on a code from the code list, stored in lower
    case, and the screens show it in capitals: the policy's "Applies to", and
    the case's exposure chips. The report said a case "exposed to 'in'", which
    reads as the word. The bank-wide policy's sentence is unchanged, and the
    reason the report leaves cases unassessed says where a case's countries
    are kept, as the reasons beside it do, naming no service by its code name."""
    items = [{"code": "ltv", "requirement": "LTV below seventy"},
             {"code": "dscr", "requirement": "DSCR above one point two"}]
    rows = [impact.VersionRow("policy", "in", 1, "published", None,
                              {"country_code": "in", "name": "India policy", "items": items}),
            impact.VersionRow("policy", "generic", 1, "published", None,
                              {"country_code": "generic", "name": "Group policy",
                               "items": items[:1]})]
    catalogue = impact.Catalogue(rows, now=utcnow(), governs={})
    country = catalogue.retire_impact("policy", "in")
    assert [r.message for r in country.affected] == [
        "every new run for a case exposed to country IN stops checking its 2 items"]
    assert [r.message for r in catalogue.retire_impact("policy", "generic").affected] == [
        "every new run, for any case, stops checking its 1 item"]
    # as the policy's own screen shows the code it is keyed on
    view = (ROOT / "frontend" / "src" / "pages" / "masters" / "PayloadView.tsx").read_text()
    assert "p.country_code.toUpperCase()" in view

    assert [n for n in country.not_assessed if n["what"] == "cases"] == [{
        "what": "cases",
        "why": "the document service keeps the countries each case is exposed to, and this "
               "report names no case"}]
    # no reason, in any report, names a service as the code does
    for mtype in impact.LABEL:
        for change in ("retire", "publish"):
            for note in impact._not_assessed(mtype, "k", change):
                assert not re.search(r"\w[-_]\w", note["why"]), (mtype, change, note)


def test_the_bank_wide_policy_leaves_cases_unassessed_for_the_plain_reason():
    """The bank-wide policy reaches every case, whatever its countries, so the
    reason it leaves cases unassessed is the one every other master gives: the
    document service keeps them, and the report names none. A country
    policy's reason is about the countries each case is exposed to."""
    items = [{"code": "kyc", "requirement": "KYC must be complete"}]
    rows = [impact.VersionRow("policy", key, 1, "published", None,
                              {"country_code": key, "name": key, "items": items})
            for key in ("generic", "in")]
    catalogue = impact.Catalogue(rows, now=utcnow(), governs={})
    assert catalogue.retire_impact("policy", "generic").not_assessed == [
        {"what": "cases", "why": "the document service keeps them, and this report names none"},
        {"what": "runs in flight", "why": "each keeps the master versions it was created with"}]
    assert catalogue.retire_impact("policy", "in").not_assessed == [
        {"what": "cases",
         "why": "the document service keeps the countries each case is exposed to, and this "
                "report names no case"},
        {"what": "runs in flight", "why": "each keeps the master versions it was created with"}]


# ---- a prompt variant ---------------------------------------------------------

def test_retiring_a_prompt_variant_says_its_transactions_get_the_base_prompt(client):
    """Read by key like the global and agent rules, which the report already
    names: retired, the transactions a variant matched are drafted from the
    base prompt instead."""
    c = client
    _publish(c, "industries", "steel", _industry("steel"))
    _publish(c, "prompts", "sec", _prompt("sec"))
    _publish(c, "prompts", "sec__steel__any", {**_prompt("sec"), "industry_code": "steel"})

    report = _impact(c, "prompts", "sec__steel__any")
    assert report["blocking"] == []
    assert _refs(report["affected"], *FIELDS) == [
        ("prompt", "sec__steel__any", 1, "section_code", "degrades",
         "new runs for transactions it matches are drafted from the base prompt 'sec' "
         "instead")]
    _retire(c, "prompts", "sec__steel__any")


def test_a_retired_variant_names_only_the_variants_that_can_take_its_transactions():
    """A transaction takes the most specific variant it matches. Retired, an
    industry variant's transactions can fall to a variant for a product alone,
    never to another of its own industry, which already took those it matches."""
    keys = ["sec", "sec__steel__any", "sec__steel__loan", "sec__any__loan", "sec__oil__any"]
    rows = [impact.VersionRow("prompt", k, 1, "published", None, {"prompt_text": "Write."})
            for k in keys]
    catalogue = impact.Catalogue(rows, now=utcnow(), governs={})

    def said(key):
        return [r.message for r in catalogue.retire_impact("prompt", key).affected]
    base = "new runs for transactions it matches are drafted from the base prompt 'sec' instead"
    assert said("sec__steel__any") == [
        f"{base}, or from another variant of it that matches them ('sec__any__loan')"]
    assert said("sec__steel__loan") == [
        f"{base}, or from another variant of it that matches them ('sec__any__loan', "
        "'sec__steel__any')"]
    assert said("sec__any__loan") == [base]


# ---- a version that comes back ---------------------------------------------------

def test_a_shadowed_version_that_comes_back_broken_is_reported_not_refused(client):
    """Template memo v1 requires old_doc; v2, approved for a later date, is now
    in force, and v1 stays published behind it. old_doc is retired, which
    nothing in force or scheduled names. Retiring memo brings v1 back, and every
    run of it would fail on a type with no published version. Retiring
    withdraws only the version in force, so refusing here would leave memo
    impossible to retire: the report says it instead, with what to do."""
    c = client
    _publish(c, "doctypes", "old_doc", _doctype("old_doc"))
    _publish(c, "doctypes", "new_doc", _doctype("new_doc"))
    _publish(c, "prompts", "sec", _prompt("sec"))
    _publish(c, "templates", "memo", _template("memo", ["sec"], required=["old_doc"]))
    v2 = _publish_version(c, "templates", "memo",
                          _template("memo", ["sec"], required=["new_doc"]), _future())
    with mc.SessionLocal() as db:  # v2's day comes
        item = mc.eng.get_item(db, "template", "memo")
        mc.eng.get_version(db, item, v2).effective_from = (
            utcnow() - timedelta(days=1)).replace(tzinfo=None)
        db.commit()
    _retire(c, "doctypes", "old_doc")

    report = _impact(c, "templates", "memo")
    assert report["blocking"] == []
    assert ("doctype", "old_doc", None, "required_doc_types", "blocks_runs",
            "its v1, which retiring brings back into force, requires document type "
            "'old_doc', which has no published version: publish that document type, or "
            "retire v1 too") in _refs(report["affected"], *FIELDS)
    # what it names that is in force is not said
    assert not any(r["key"] == "sec" for r in report["affected"])
    # the retirement is still allowed, and the report said what follows it
    _retire(c, "templates", "memo")
    r = c.get("/api/masters/resolve/template/memo", headers=A1)
    assert r.status_code == 409 and "old_doc" in r.json()["error"]["message"], r.text


def test_a_scheduled_version_that_comes_into_force_broken_is_reported(client):
    """A version scheduled to come into force on its day names a type that will
    not be in force by then: retiring the version in force leaves the item to
    that version, so the report says what it needs."""
    c = client
    _publish(c, "prompts", "sec", _prompt("sec"))
    _publish(c, "templates", "memo", _template("memo", ["sec"]))
    later = _future(60)
    _create(c, "doctypes", "later_doc", _doctype("later_doc"), effective_from=later)
    publish(c, "doctypes", "later_doc", A1, A2)
    when = _future(40)
    v2 = _publish_version(c, "templates", "memo",
                          _template("memo", ["sec"], required=["later_doc"]), when)

    report = _impact(c, "templates", "memo")
    assert report["blocking"] == []
    day, ready = when.date().isoformat(), later.date().isoformat()
    assert ("doctype", "later_doc", 1, "required_doc_types", "blocks_runs",
            f"its v{v2}, which comes into force on {day}, requires document type "
            f"'later_doc', which is not in force until {ready}: publish that document type "
            f"before then, or retire v{v2} too once it is in force") \
        in _refs(report["affected"], *FIELDS)
    _retire(c, "templates", "memo")


# ---- a type the platform reads by its code -----------------------------------------

def test_retiring_a_type_the_platform_reads_by_its_code_says_what_stops(client):
    """Nothing names rac_criteria in a master: the orchestration service reads
    risk-acceptance sheets by that code. The report found nothing, and the
    panel said no effect was found."""
    c = client
    _publish(c, "doctypes", "rac_criteria", _doctype("rac_criteria"))
    report = _impact(c, "doctypes", "rac_criteria")
    assert report["blocking"] == []
    assert _refs(report["affected"], *FIELDS) == [
        ("doctype", "rac_criteria", 1, "read_by_code", "degrades",
         "the platform's own code names this type, so risk-acceptance criteria sheets are "
         "no longer read for new runs")]
    # the panel says "No effect was found" only when all three are empty
    assert report["blocking"] + report["affected"] + report["changes"]
    _publish(c, "doctypes", "industry_report", _doctype("industry_report"))
    assert _refs(_impact(c, "doctypes", "industry_report")["affected"], "message") == [
        ("the platform's own code names this type, so industry reports are no longer filed "
         "or read",)]
    # said, not refused: the guard is unchanged
    _retire(c, "doctypes", "rac_criteria")


def test_every_type_retirement_says_the_platform_may_read_a_type_by_its_code(client):
    c = client
    _publish(c, "doctypes", "lonely", _doctype("lonely"))
    platform = {"what": "the platform's own code",
                "why": "it may read a document type by its code beyond the ones this report "
                       "names"}
    assert platform in _impact(c, "doctypes", "lonely")["not_assessed"]
    # a retirement only: publishing a version leaves the type in service
    assert platform not in _impact(c, "doctypes", "lonely", version=1)["not_assessed"]


def test_the_types_read_by_code_are_held_to_their_readers():
    """Each reader's own constant, so the list cannot drift from the code."""
    from cam.common import validity
    from cam.services.document import vaf
    from cam.services.orchestration import main as orchestration
    from cam.services.retrieval import engine, industry
    readers = {orchestration.RAC_DOCTYPE, orchestration.INDUSTRY_REPORT,
               vaf.INDUSTRY_REPORT_DOCTYPE, industry.INDUSTRY_DOCTYPE,
               validity.INDUSTRY_REPORT, *engine.KIND_DOCTYPE.values()}
    assert set(mc.READ_BY_CODE) == readers
    for code, stops in mc.READ_BY_CODE.items():
        # each says what stops, as the end of a sentence
        assert stops and stops[0].islower() and not stops.endswith("."), code


# ---- what a publish says -------------------------------------------------------------

def test_a_first_version_lists_no_field_changes(client):
    """With nothing before it, every value is new: a first prompt listed
    "uses_external_context: none -> no". Its summary already says it becomes
    the first published version."""
    c = client
    _create(c, "prompts", "fresh", _prompt("fresh"))
    report = _impact(c, "prompts", "fresh", version=1)
    assert (report["replaces"], report["changes"]) == (None, [])
    _create(c, "templates", "memo", _template("memo", ["fresh"]))
    assert _impact(c, "templates", "memo", version=1)["changes"] == []
    # a version after it still says what it changes
    publish(c, "prompts", "fresh", A1, A2)
    v2 = _new_version(c, "prompts", "fresh", {**_prompt("fresh"), "uses_external_context": True})
    report = _impact(c, "prompts", "fresh", version=v2)
    assert report["replaces"] == 1
    assert report["changes"] == [{"field": "uses_external_context", "before": False,
                                  "after": True}]


def test_the_report_calls_the_assistant_the_assistant():
    rows = [impact.VersionRow("prompt", "agent_copilot_rules", 1, "published", None,
                              {"prompt_text": "Advise; never edit unasked."})]
    report = impact.Catalogue(rows, now=utcnow(), governs={}).retire_impact(
        "prompt", "agent_copilot_rules")
    assert [r.message for r in report.affected] == [
        "the assistant falls back to its house defaults on every memo"]
    assert "co-pilot" not in inspect.getsource(impact)
