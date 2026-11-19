"""Code-list masters (segment/relationship/etc. as governed code-value masters),
the dropdown-source endpoints, template referential validation, and per-master
Excel download/upload."""
from __future__ import annotations

import io

import openpyxl
from fastapi.testclient import TestClient

import cam.services.master_config.main as mc
from cam.services.master_config import xlsx_io
from cam.services.master_config.schemas import validate_payload
from tests.test_master_config import publish

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _create_publish(c, admin, admin2, seg, key, payload):
    assert c.post(f"/api/masters/{seg}", json={"key": key, "payload": payload},
                  headers=admin).status_code == 201, key
    publish(c, seg, key, admin, admin2)


def test_codelist_master_and_dropdown_endpoint(admin_headers, admin2_headers):
    # 'risk_grade' is inert w.r.t. template validation (only segment/relationship
    # feed that), so this stays isolated from the shared test DB.
    with TestClient(mc.app) as c:
        _create_publish(c, admin_headers, admin2_headers, "codelists", "risk_grade", {
            "name": "risk_grade", "description": "Internal risk grade",
            "entries": [{"code": "aaa", "label": "AAA", "active": True, "order": 2},
                        {"code": "bbb", "label": "BBB", "active": True, "order": 1},
                        {"code": "old", "label": "Retired", "active": False, "order": 3}]})
        r = c.get("/api/masters/published/codelist/risk_grade", headers=admin_headers)
        assert r.status_code == 200
        entries = r.json()["entries"]
        # active only, sorted by order
        assert [e["code"] for e in entries] == ["bbb", "aaa"]
        assert entries[0]["label"] == "BBB"


def test_template_segment_relationship_validated_against_codelists():
    # unit-level (no shared DB): the referential check fires only once the code
    # list is populated, and rejects codes outside it.
    base = {"name": "Corp CAM", "template_instructions": "",
            "sections": [{"order": 1, "section_code": "s1"}], "required_doc_types": []}
    cat = {"doctype_codes": set(), "prompt_keys": {"s1"}, "industry_codes": set()}

    # no code lists yet -> lenient (any value accepted)
    _, errs = validate_payload("template", "t1", {**base, "segment": "x", "relationship": "y"}, **cat)
    assert errs == []

    # populated lists -> enforced
    strict = {**cat, "segment_codes": {"corporate"}, "relationship_codes": {"etb"}}
    _, errs = validate_payload("template", "t1", {**base, "segment": "corporate", "relationship": "etb"}, **strict)
    assert errs == []
    _, errs = validate_payload("template", "t1", {**base, "segment": "bogus", "relationship": "etb"}, **strict)
    assert any("segment" in e for e in errs)


def test_published_sections_endpoint(admin_headers, admin2_headers):
    with TestClient(mc.app) as c:
        _create_publish(c, admin_headers, admin2_headers, "prompts", "cl_section", {
            "section_code": "cl_section", "section_name": "CL Section", "scope": "section",
            "prompt_text": "Assess {{borrower_name}}.", "source_doc_types": [],
            "uses_industry_kpis": False})
        out = c.get("/api/masters/published/sections", headers=admin_headers).json()
        codes = [s["code"] for s in out]
        assert "cl_section" in codes
        assert "global_standing_rules" not in codes  # scope filter
        assert next(s for s in out if s["code"] == "cl_section")["name"] == "CL Section"


def test_per_type_excel_template_download(admin_headers):
    with TestClient(mc.app) as c:
        for seg in ("codelists", "doctypes", "templates"):
            r = c.get(f"/api/masters/{seg}/xlsx-template", headers=admin_headers)
            assert r.status_code == 200 and r.headers["content-type"] == XLSX
            wb = openpyxl.load_workbook(io.BytesIO(r.content))
            if seg == "templates":  # spans two linked sheets
                assert {"templates", "template_sections"} <= set(wb.sheetnames)
            else:
                assert seg in wb.sheetnames


def _codelist_sheet(rows: list[dict]) -> bytes:
    """A codelists workbook built by column NAME, the way the parser reads it.

    Written positionally at first, so adding `parent_list`/`parent_code` to the
    column list silently shifted every value one place and the test failed on a
    slug error rather than on anything it was checking.
    """
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "codelists"
    ws.append(xlsx_io.CODELIST_COLS)
    for row in rows:
        ws.append([row.get(col, "") for col in xlsx_io.CODELIST_COLS])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_per_type_excel_upload_creates_drafts(admin_headers):
    blob = _codelist_sheet([
        {"list_key": "tenor_band", "list_name": "Tenor band", "description": "Loan tenor",
         "code": "short", "label": "Short (<1y)", "active": True, "order": 1},
        {"list_key": "tenor_band", "list_name": "Tenor band", "description": "Loan tenor",
         "code": "long", "label": "Long (>3y)", "active": True, "order": 2},
    ])
    with TestClient(mc.app) as c:
        r = c.post("/api/masters/codelists/xlsx-upload",
                   files={"file": ("cl.xlsx", blob, XLSX)}, headers=admin_headers)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["errors"] == []
        assert any("tenor_band" in str(x) for x in body["created"])
        # landed as a draft (maker-checker unchanged)
        v = c.get("/api/masters/codelists/tenor_band/versions/1", headers=admin_headers).json()
        assert v["status"] == "draft"
        assert {e["code"] for e in v["payload"]["entries"]} == {"short", "long"}


# ------------------------------------------------- the hierarchy survives Excel
def test_a_dependent_list_keeps_its_hierarchy_through_the_workbook():
    """`product` is a child of `segment`, and all 50 seeded product entries carry a
    parent_code. The sheet had no column for either, so a bulk upload published the
    list FLAT — every product offering under every segment — with nothing said.

    Parsed directly rather than through the API: this is about the workbook format,
    and the referential check against a published `segment` list is a different
    concern tested below.
    """
    blob = _codelist_sheet([
        {"list_key": "facility_kind", "list_name": "Facility kind",
         "description": "Facility by segment", "parent_list": "segment",
         "code": "term_loan", "label": "Term Loan", "parent_code": "corporate",
         "active": True, "order": 1},
        # the parent list named only on the FIRST row, which is what an admin does
        {"list_key": "facility_kind", "list_name": "Facility kind",
         "description": "Facility by segment",
         "code": "overdraft_tod", "label": "Temporary Overdraft", "parent_code": "sme",
         "active": True, "order": 2},
        # blank parent_code = valid under every parent, and must stay blank
        {"list_key": "facility_kind", "list_name": "Facility kind",
         "description": "Facility by segment",
         "code": "fx_line", "label": "FX Line", "active": True, "order": 3},
    ])
    entries, errors = xlsx_io.parse_type_workbook("codelists", blob)
    assert errors == [], errors
    (item,) = entries
    payload = item["payload"]
    assert payload["parent_list"] == "segment", "the list lost its parent list"
    assert {e["code"]: e["parent_code"] for e in payload["entries"]} == {
        "term_loan": "corporate", "overdraft_tod": "sme", "fx_line": ""}


def test_a_workbook_from_before_the_columns_existed_still_imports():
    """Sheets map by header name, so an old download must not become a 422 — it
    simply carries no hierarchy, which is the behaviour the README warns about."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "codelists"
    ws.append(["list_key", "list_name", "description", "code", "label", "active", "order"])
    ws.append(["legacy_band", "Legacy band", "Old sheet", "a", "A", True, 1])
    buf = io.BytesIO()
    wb.save(buf)
    entries, errors = xlsx_io.parse_type_workbook("codelists", buf.getvalue())
    assert errors == [], errors
    (item,) = entries
    assert item["payload"]["parent_list"] == ""
    assert item["payload"]["entries"] == [
        {"code": "a", "label": "A", "parent_code": "", "active": True, "order": 1}]


def test_the_downloaded_template_offers_both_hierarchy_columns():
    """An admin can only fill in a column the template gives them."""
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_io.build_type_workbook("codelists")))
    header = [c.value for c in wb["codelists"][1]]
    assert "parent_list" in header and "parent_code" in header, header
    # ...and the example rows show how, since a bare column teaches nothing
    rows = [[c.value for c in r] for r in wb["codelists"].iter_rows(min_row=2)]
    child = [r for r in rows if r[header.index("parent_code")]]
    assert child, f"no example row demonstrates parent_code: {rows}"


def test_a_parent_code_the_parent_list_does_not_have_is_refused():
    """The workbook can now express the hierarchy, so it can also express a broken
    one. The payload validator is what catches it — asserted here so the Excel path
    is known to reach that check rather than bypass it."""
    payload = {"name": "facility_kind", "description": "x", "parent_list": "segment",
               "entries": [{"code": "term_loan", "label": "Term Loan",
                            "parent_code": "not_a_segment"}]}
    _p, errors = validate_payload(
        "codelist", "facility_kind", payload,
        doctype_codes=set(), prompt_keys=set(), industry_codes=set(),
        codelist_codes={"segment": {"corporate", "sme"}})
    assert any("not_a_segment" in e for e in errors), errors

    # ...and a parent_code with no parent_list is refused too, which is what a
    # half-filled workbook produces
    flat = {**payload, "parent_list": ""}
    _p, errors = validate_payload(
        "codelist", "facility_kind", flat,
        doctype_codes=set(), prompt_keys=set(), industry_codes=set(),
        codelist_codes={"segment": {"corporate", "sme"}})
    assert any("no parent_list" in e for e in errors), errors
