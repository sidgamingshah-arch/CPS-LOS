"""CPS Theme A (credit memo and AI drafting): the module changes CPS's memo studio,
traceability, redline and export rest on.

  A1  the request types (review_type gains renewal, renewal with enhancement,
      concession and short note); a template names the request types it serves;
      `resolve/template-select` picks by request type and falls back to the
      general format; the one-page short note ships; an install still on the
      shipped code list gains a release's new entries, a bank's own list never.
  A2  each fact is anchored to the document, page and paragraph its quote was
      located at, and the evidence route serves the anchors on the citations.
  A3  a manual edit carries its reason on its own version, and a reasoned edit
      always appends (never joins an editing session).
  A4  the refusal for missing required documents names them.
  A6  the export's provenance line names the memo version and template version.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

import cam.services.master_config.main as mc
import cam.services.output.main as output
from cam.baseline import content as fm
from cam.baseline.install import BASELINE_PRINCIPAL, install_baseline
from cam.baseline.prompts import SECTIONS, TEMPLATES
from cam.common.citations import anchor_citations, anchor_facts
from cam.common.db import make_engine, make_session_factory
from cam.services.master_config import engine as eng
from cam.services.master_config.main import _validate
from cam.services.master_config.models import Base, MasterVersion
from cam.services.master_config.schemas import validate_payload
from cam.services.output import exports
from tests.conftest import make_service_headers, make_user_headers
from tests.test_orchestration import wired  # noqa: F401  (fixture)

NEW_TYPES = {"renewal", "renewal_with_enhancement", "concession", "short_note"}
READER = make_user_headers("analyst1", ["analyst"])


# ---------------------------------------------------------------------- A1 seed

def test_review_type_carries_the_request_types_and_keeps_the_old_ones():
    lists = {c["name"]: [e[0] for e in c["entries"]] for c in fm.CODELISTS}
    codes = lists["review_type"]
    assert NEW_TYPES <= set(codes)
    assert {"ntb", "full_review", "annual_review", "enhancement", "ad_hoc"} <= set(codes)
    # the old entries keep their order ahead of the new ones
    assert codes[:5] == ["ntb", "full_review", "annual_review", "enhancement", "ad_hoc"]


def test_the_short_note_ships_as_a_request_type_template_that_validates():
    by_key = {t["key"]: t["payload"] for t in TEMPLATES}
    note = by_key["ca-short-note"]
    assert note["review_types"] == ["short_note"]
    assert by_key["ca-full-review"]["review_types"] == []
    assert len(note["sections"]) <= 6, "a one-page note carries a handful of sections"
    lists = {c["name"]: {e[0] for e in c["entries"]} for c in fm.CODELISTS}
    _, errors = validate_payload(
        "template", "ca-short-note", note, doctype_codes=set(fm.DOCTYPES),
        prompt_keys={s["section_code"] for s in SECTIONS},
        industry_codes={i[2] for i in fm.INDUSTRIES}, segment_codes=lists["segment"],
        relationship_codes=lists["relationship"], codelist_codes=lists)
    assert not errors, errors


def test_a_template_naming_an_unknown_request_type_is_refused():
    lists = {c["name"]: {e[0] for e in c["entries"]} for c in fm.CODELISTS}
    bad = dict(next(t["payload"] for t in TEMPLATES if t["key"] == "ca-short-note"))
    bad["review_types"] = ["short_note", "not_a_type", "short_note"]
    _, errors = validate_payload(
        "template", "ca-short-note", bad, doctype_codes=set(fm.DOCTYPES),
        prompt_keys={s["section_code"] for s in SECTIONS},
        industry_codes={i[2] for i in fm.INDUSTRIES}, segment_codes=lists["segment"],
        relationship_codes=lists["relationship"], codelist_codes=lists)
    assert any("not_a_type" in e for e in errors), errors
    assert any("unique" in e for e in errors), errors


# ---------------------------------------------------------------------- A1 install upgrade

@pytest.fixture
def factory(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'mc.db'}")
    Base.metadata.create_all(engine)
    return make_session_factory(engine)


def _published_codes(factory, key):
    with factory() as db:
        v = eng.published_version(db, eng.get_item(db, "codelist", key))
        return [e["code"] for e in v.payload["entries"]], v


def _shrink_to_old_release(factory):
    """Make review_type look as an earlier release shipped it: v1, baseline, no new codes."""
    with factory() as db:
        item = eng.get_item(db, "codelist", "review_type")
        v = eng.published_version(db, item)
        v.payload = {**v.payload, "entries": [e for e in v.payload["entries"]
                                               if e["code"] not in NEW_TYPES]}
        db.commit()


def test_a_shipped_code_list_nobody_edited_gains_the_new_entries(factory):
    install_baseline(factory, _validate)
    _shrink_to_old_release(factory)
    tally = install_baseline(factory, _validate)
    assert tally.get("upgraded", 0) >= 1, tally
    codes, v = _published_codes(factory, "review_type")
    assert NEW_TYPES <= set(codes)
    assert codes[:5] == ["ntb", "full_review", "annual_review", "enhancement", "ad_hoc"]
    assert v.version_no == 2 and v.created_by == BASELINE_PRINCIPAL and v.approved_by is None
    assert v.provenance["baseline"]["added"] == sorted(NEW_TYPES, key=codes.index)
    with factory() as db:
        old = eng.get_version(db, eng.get_item(db, "codelist", "review_type"), 1)
        assert old.status == "retired"
    # and a further start changes nothing
    again = install_baseline(factory, _validate)
    assert "upgraded" not in again
    assert _published_codes(factory, "review_type")[1].version_no == 2


def test_a_code_list_the_bank_made_its_own_is_never_upgraded(factory):
    install_baseline(factory, _validate)
    _shrink_to_old_release(factory)
    with factory() as db:
        item = eng.get_item(db, "codelist", "review_type")
        v1 = eng.published_version(db, item)
        v1.status = "retired"
        db.add(MasterVersion(item_id=item.id, version_no=2, status="published",
                             payload=dict(v1.payload), change_note="the bank's own",
                             created_by="admin1", approved_by="admin2", provenance={}))
        db.commit()
    install_baseline(factory, _validate)
    codes, v = _published_codes(factory, "review_type")
    assert v.version_no == 2 and v.created_by == "admin1"
    assert not (NEW_TYPES & set(codes))


# ---------------------------------------------------------------------- A1 selection

@pytest.fixture
def masters(tmp_path, monkeypatch):
    engine = make_engine(f"sqlite:///{tmp_path / 'mc2.db'}")
    Base.metadata.create_all(engine)
    f = make_session_factory(engine)
    install_baseline(f, _validate)
    monkeypatch.setattr(mc, "engine", engine)
    monkeypatch.setattr(mc, "SessionLocal", f)
    with TestClient(mc.app) as c:
        yield c


def test_selection_prefers_the_template_naming_the_request_type(masters):
    r = masters.get("/api/masters/resolve/template-select",
                    params={"review_type": "short_note", "default": "ca-full-review"}, headers=READER)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["key"] == "ca-short-note" and body["basis"] == "REQUEST_TYPE"
    assert body["review_type_label"].startswith("Short note")
    taken = [c for c in body["considered"] if c["taken"]]
    assert [c["key"] for c in taken] == ["ca-short-note"]


def test_a_request_type_with_no_format_of_its_own_falls_back_to_the_general_one(masters):
    r = masters.get("/api/masters/resolve/template-select",
                    params={"review_type": "renewal", "default": "ca-full-review"}, headers=READER)
    assert r.status_code == 200, r.text
    assert r.json()["key"] == "ca-full-review"
    assert r.json()["basis"] == "GENERAL_FALLBACK_DEFAULT"
    r = masters.get("/api/masters/resolve/template-select", params={"default": "ca-full-review"},
                    headers=READER)
    assert r.json()["key"] == "ca-full-review" and r.json()["basis"] == "GENERAL_DEFAULT"
    note = next(c for c in r.json()["considered"] if c["key"] == "ca-short-note")
    assert note["taken"] is False and "short_note" in note["why"]


def test_an_unknown_request_type_is_refused(masters):
    r = masters.get("/api/masters/resolve/template-select", params={"review_type": "nope"},
                    headers=READER)
    assert r.status_code == 422, r.text


def test_published_templates_list_the_request_types_they_serve(masters):
    r = masters.get("/api/masters/published/templates", headers=READER)
    by_key = {t["key"]: t for t in r.json()}
    assert by_key["ca-short-note"]["review_types"] == ["short_note"]
    assert by_key["ca-full-review"]["review_types"] == []


def test_the_short_note_resolves_for_generation(masters):
    r = masters.get("/api/masters/resolve/template/ca-short-note", headers=READER)
    assert r.status_code == 200, r.text
    codes = [s["section_code"] for s in r.json()["sections"]]
    assert codes[0] == "p1_proposal_request" and "p1_credit_summary" in codes


# ---------------------------------------------------------------------- A2 anchors

PAGE1 = "Annual report 2025 of Acme Steel.\n\nThe group sells steel products in three countries.\n"
PAGE2 = ("Financial review.\n\nRevenue for the year was INR 6,840 million, up 9 per cent.\n\n"
         "Net debt closed at INR 2,180 million after the capex programme.\n")
TEXT = PAGE1 + PAGE2
PAGE_MAP = [{"n": 1, "char_start": 0, "label": ""}, {"n": 2, "char_start": len(PAGE1), "label": ""}]
DOCS = [{"doc_id": "d-1", "label": "annual_report:FY2025", "filename": "acme-ar-2025.pdf", "kind": "document",
         "text": TEXT, "page_map": PAGE_MAP},
        {"doc_id": "", "label": "CPS figures of record", "filename": "", "kind": "cps",
         "text": "Revenue INR 6,840,000,000.\nEBITDA INR 1,340,000,000.\n", "page_map": []}]


def test_a_quote_is_anchored_to_its_page_and_paragraph():
    facts = [{"item": "Revenue", "value": "6,840", "source": "annual_report:FY2025",
              "quote": "Revenue for the year was INR 6,840 million, up 9 per cent."},
             {"item": "Net debt", "value": "2,180", "source": "annual_report:FY2025",
              "quote": "Net debt  closed at INR 2,180\nmillion after the capex programme"}]
    out = anchor_facts(facts, DOCS)
    a0, a1 = out[0]["anchor"], out[1]["anchor"]
    assert (a0["doc_id"], a0["page"], a0["paragraph"]) == ("d-1", 2, 2)
    assert (a1["page"], a1["paragraph"]) == (2, 3), "whitespace in the quote is not a mismatch"
    assert TEXT[a0["char_start"]:a0["char_end"]].startswith("Revenue for the year")
    assert a0["filename"] == "acme-ar-2025.pdf" and a0["basis"] == "quote_located"
    assert "anchor" not in facts[0], "facts are copied, never mutated"


def test_a_figure_of_record_is_anchored_to_the_package_not_a_page():
    out = anchor_facts([{"item": "Revenue", "value": "6,840,000,000",
                         "quote": "Revenue INR 6,840,000,000."}], DOCS)
    a = out[0]["anchor"]
    assert a["kind"] == "cps" and a["page"] is None


def test_an_unlocatable_or_short_quote_gets_no_anchor():
    out = anchor_facts([{"quote": "a sentence that appears in no document at all"},
                        {"quote": "INR"}, {"quote": None}], DOCS)
    assert all("anchor" not in f for f in out)


def test_a_document_without_pages_gets_a_paragraph_but_no_page():
    out = anchor_facts([{"quote": "second paragraph of a page-less memo"}],
                       [{"doc_id": "d-2", "label": "rm_email", "text": "first one.\n\nsecond paragraph of a "
                         "page-less memo.", "page_map": []}])
    assert out[0]["anchor"]["page"] is None and out[0]["anchor"]["paragraph"] == 2


def test_citations_carry_the_anchors_of_their_facts():
    facts = anchor_facts([{"quote": "Revenue for the year was INR 6,840 million, up 9 per cent."},
                          {"quote": "nothing like this anywhere in the file"}], DOCS)
    cits = anchor_citations([{"figure": "6840", "kind": "quoted", "fact_indexes": [0, 1, 7]},
                             {"figure": "1", "kind": "unattributed"}], facts)
    assert [a["page"] for a in cits[0]["anchors"]] == [2]
    assert cits[0]["anchors"][0]["quote"].startswith("Revenue for the year")
    assert cits[1]["anchors"] == []


def test_the_offline_extractor_reads_the_deals_documents_beside_the_cps_package():
    """A CPS run sends the figures package ahead of the documents; under one shared cap the
    offline stand-in took every fact from the package and none from the deal's pages."""
    from cam.services.genai.agents import CPS_DOCTYPE, MOCK_FACTS, mock_extract
    cps_text = "\n".join(f"Figure line {i} is INR {i},000." for i in range(1, 20))
    doc_text = "Revenue for FY2025 was INR 6,840 million.\nThe order book stood at INR 9,150 million."
    out = mock_extract({"grounding_docs": [
        {"doctype_code": CPS_DOCTYPE, "label": "CPS figures of record", "text": cps_text},
        {"doctype_code": "annual_report", "label": "annual_report:FY2025", "text": doc_text}]})["facts"]
    by_source = {}
    for f in out:
        by_source.setdefault(f["source"], []).append(f)
    assert len(by_source["CPS figures of record"]) == MOCK_FACTS
    assert [f["value"] for f in by_source["annual_report:FY2025"]] == ["6840", "9150"]
    # without a CPS item the extractor is unchanged: one cap over the call
    plain = mock_extract({"grounding_docs": [{"doctype_code": "annual_report", "label": "a", "text": cps_text},
                                             {"doctype_code": "annual_report", "label": "b", "text": doc_text}]})
    assert len(plain["facts"]) == MOCK_FACTS and {f["source"] for f in plain["facts"]} == {"a"}


# ---------------------------------------------------------------------- A3 / A6 output

SVC = make_service_headers("orchestration")
ANALYST = make_user_headers("analyst1", ["analyst"])
REVIEWER = make_user_headers("reviewer1", ["reviewer"])


@pytest.fixture
def out_client():
    with TestClient(output.app) as c:
        yield c


def _cam(c, template_version=3):
    body = {"case_id": str(uuid.uuid4()), "run_id": str(uuid.uuid4()), "title": "CAM — Theme A Ltd",
            "template_key": "ca-short-note", "created_by": "analyst1",
            "sections": [{"section_code": "p1_credit_summary", "name": "Credit Summary", "order": 1,
                          "content": "The borrower is a steel maker.", "fixed_format": False,
                          "generated": True}]}
    if template_version is not None:
        body["template_version"] = template_version
    r = c.post("/api/cams", json=body, headers=SVC)
    assert r.status_code == 201, r.text
    return r.json()


def test_a_reasoned_edit_appends_a_manual_version_carrying_its_reason(out_client):
    cam = _cam(out_client)
    sec = cam["sections"][0]
    r = out_client.put(f"/api/cams/{cam['id']}/sections/{sec['id']}", headers=REVIEWER,
                       json={"content": "The borrower is a steel maker in three countries.",
                             "base_version_no": 1, "reason": "add the geography from the annual report"})
    assert r.status_code == 200, r.text
    assert r.json()["version_no"] == 2 and r.json()["reason"].startswith("add the geography")
    # the same author again, inside what would be an editing session: a reason still appends
    r = out_client.put(f"/api/cams/{cam['id']}/sections/{sec['id']}", headers=REVIEWER,
                       json={"content": "The borrower is a steel maker in three Gulf countries.",
                             "base_version_no": 2, "reason": "name the region"})
    assert r.status_code == 200 and r.json()["version_no"] == 3, r.text
    vs = out_client.get(f"/api/cams/{cam['id']}/sections/{sec['id']}/versions", headers=REVIEWER).json()
    assert [(v["version_no"], v["source"], v["reason"]) for v in vs] == [
        (3, "manual", "name the region"), (2, "manual", "add the geography from the annual report"),
        (1, "generated", "")]


def test_the_memo_version_counts_every_version_after_the_draft(out_client):
    cam = _cam(out_client)
    assert cam["memo_version"] == 1 and cam["template_version"] == 3
    sec = cam["sections"][0]
    out_client.put(f"/api/cams/{cam['id']}/sections/{sec['id']}", headers=REVIEWER,
                   json={"content": "Edited.", "base_version_no": 1, "reason": "tighten"})
    got = out_client.get(f"/api/cams/{cam['id']}", headers=REVIEWER).json()
    assert got["memo_version"] == 2


def test_the_export_provenance_line_names_the_memo_and_template_versions(out_client):
    cam = _cam(out_client)
    got = out_client.get(f"/api/cams/{cam['id']}", headers=REVIEWER).json()
    line = exports._meta_line(got)
    assert "Template: ca-short-note v3" in line and "Memo version: v1" in line
    assert "Status: draft" in line
    legacy = exports._meta_line({**got, "template_version": None})
    assert "[template version not recorded]" in legacy
    r = out_client.get(f"/api/cams/{cam['id']}/export.docx", headers=REVIEWER)
    assert r.status_code == 200, r.text
    import io
    from docx import Document
    text = "\n".join(p.text for p in Document(io.BytesIO(r.content)).paragraphs)
    assert exports.WATERMARK in text, "the draft banner stays until the memo is signed"
    assert "Memo version: v1" in text and "ca-short-note v3" in text


def test_a_memo_handed_over_without_a_template_version_says_so(out_client):
    cam = _cam(out_client, template_version=None)
    assert cam["template_version"] is None
    assert "[template version not recorded]" in exports._meta_line(cam)


# ---------------------------------------------------------------------- A4 missing documents named

def test_the_refusal_for_missing_documents_names_them(wired, analyst_headers, monkeypatch):
    import cam.services.orchestration.main as orch
    from cam.services.orchestration import resolver
    from tests.test_orchestration import DOCS
    monkeypatch.setattr(resolver, "fetch_case_documents",
                        lambda c: [d for d in DOCS if d["id"] != "doc-2"])
    with TestClient(orch.app) as c:
        r = c.post("/api/runs", json={"case_id": "case-1", "template_key": "corp-etb"},
                   headers=analyst_headers)
        assert r.status_code == 409, r.text
        err = r.json()["error"]
        assert "required documents are missing" in err["message"]
        assert err["details"] == {"missing": ["sanction_letter"], "unreadable": []}
