"""Populating the bank's own CAM template with a finalised memo.

The one thing that must never happen is the export differing in substance from the
memo that was reviewed and finalised. Section versions are stored, finalisation is
audited, the hash chain records it — so this formatter is a pure function of stored
content plus the template, and the first test here asserts exactly that: every
figure and sentence in the output came out of the memo, unchanged.

After that, the failures that would actually hurt:

  * cells filled POSITIONALLY into a template whose rows the bank reordered — the
    right cells with the wrong figures, which is worse than a visible gap;
  * a mandated pre-drawn table left empty and nobody told, so the gap arrives in a
    committee pack rather than a log;
  * the template's own fonts, styles and cover page lost in the process, which is
    the entire reason for uploading a template.
"""
from __future__ import annotations

import io
import pathlib
import re
import zipfile

import pytest
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

from cam.services.output import house

ROOT_DIR = pathlib.Path(__file__).resolve().parents[1]

def _shade(cell, hex_fill: str) -> None:
    shd = cell._tc.get_or_add_tcPr().makeelement(qn("w:shd"), {})
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:fill"), hex_fill)
    cell._tc.get_or_add_tcPr().append(shd)


GCA_ROWS = ["Funded Limit", "Unfunded Limit", "PSR Limit", "Sub-Total"]
GCA_COLS = ["Limit Type", "Existing Approved Total Limits", "Proposed Total Limit (a)"]


def bank_template(*, heading_style: str = "Heading 2", numbered: bool = True,
                  reorder_rows: bool = False, extra_table: bool = False,
                  drop_row: str = "", drop_column: str = "") -> bytes:
    """A stand-in for the bank's uploaded .docx: house font, cover page, numbered
    headings and PRE-DRAWN tables — the shape the real one has."""
    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Garamond", Pt(10)

    doc.add_heading("CREDIT APPLICATION — FULL REVIEW", 0)
    doc.add_paragraph("[Bank letterhead — confidential]")

    def heading(text):
        p = doc.add_paragraph(text)
        p.style = doc.styles[heading_style]
        return p

    heading(("2. " if numbered else "") + "Group Credit Appetite (AED'M)")
    rows = list(reversed(GCA_ROWS)) if reorder_rows else GCA_ROWS
    rows = [r for r in rows if r != drop_row]
    cols = [c for c in GCA_COLS if c != drop_column]
    t = doc.add_table(rows=1 + len(rows), cols=len(cols))
    t.style = "Table Grid"
    for j, col in enumerate(cols):
        t.cell(0, j).text = col
    for i, label in enumerate(rows, start=1):
        t.cell(i, 0).text = label
        for j in range(len(cols)):
            # per-CELL shading and width, which is what a real bank template
            # carries and what an appended row has to inherit
            _shade(t.cell(i, j), "F2F2F2" if i % 2 else "FFFFFF")
            t.cell(i, j).width = Inches(1.8)
    if extra_table:
        t2 = doc.add_table(rows=2, cols=2)
        t2.style = "Table Grid"
        t2.cell(0, 0).text = "Field"
        t2.cell(0, 1).text = "Value"
        t2.cell(1, 0).text = "Never populated"

    heading(("5. " if numbered else "") + "Relationship Strategy")
    doc.add_paragraph("")

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


GCA_CONTENT = """| Limit Type | Existing Approved Total Limits | Proposed Total Limit (a) |
|---|---|---|
| Funded Limit | 100.0 | 120.0 |
| Unfunded Limit | 50.0 | 60.0 |
| PSR Limit | 10.0 | 20.0 |
| **Sub-Total** | 160.0 | 200.0 |

Sources not provided for the settlement line.
"""

STRATEGY_CONTENT = """The relationship is expected to deliver 15% RAROC by 2026.

- Cross-sell of cash management is the primary lever.
- Trade volumes remain below the Key Account Plan.
"""


def cam(**over) -> dict:
    return {"title": "CAM — Acme Steel Ltd", "status": "final",
            "sections": [
                {"section_code": "p1_group_credit_appetite",
                 "name": "Group Credit Appetite (AED'M)", "content": GCA_CONTENT},
                {"section_code": "p1_relationship_strategy",
                 "name": "Relationship Strategy", "content": STRATEGY_CONTENT},
            ], **over}


def read(blob: bytes):
    """(ordered body items, all text) from a produced document."""
    doc = Document(io.BytesIO(blob))
    order, text = [], []
    for el in doc.element.body.iterchildren():
        tag = el.tag.split("}")[-1]
        if tag == "p":
            t = "".join(n.text or "" for n in el.iter() if n.tag.endswith("}t")).strip()
            order.append(f"P:{t[:48]}")
            if t:
                text.append(t)
        elif tag == "tbl":
            order.append("TBL")
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                if cell.text.strip():
                    text.append(cell.text.strip())
    return doc, order, "\n".join(text)


def test_markdownish_emphasis_becomes_real_runs_not_literal_markers():
    """The generated body carries `**bold**` and `*italic*`, and the generic
    renderer resolves both into runs. The first version of the house path wrote
    the text raw, so the bank's letterhead went out with asterisks in it."""
    memo = cam(sections=[{"section_code": "p1_relationship_strategy",
                          "name": "Relationship Strategy",
                          "content": "The **Key Account Plan** target is 15% RAROC.\n\n"
                                     "- **Cross-sell** is the lever.\n\n"
                                     "*Trade volumes remain below plan.*"}])
    doc = Document(io.BytesIO(house.fill(bank_template(), memo)[0]))
    para = next(p for p in doc.paragraphs if "Key Account Plan" in p.text)
    assert "**" not in para.text, para.text
    assert [r.text for r in para.runs if r.bold] == ["Key Account Plan"]
    bullet = next(p for p in doc.paragraphs if "Cross-sell" in p.text)
    assert "**" not in bullet.text
    assert [r.text for r in bullet.runs if r.bold] == ["Cross-sell"]
    ital = next(p for p in doc.paragraphs if "Trade volumes" in p.text)
    assert "*" not in ital.text, ital.text
    assert [r.text for r in ital.runs if r.italic] == ["Trade volumes remain below plan."]


def test_a_section_code_in_prose_keeps_its_underscores_on_the_bank_s_paper():
    """`_italic_` is resolved too, which makes eating the underscores in
    `p2_financial_analysis` a live risk on the document that goes to committee."""
    memo = cam(sections=[{"section_code": "p1_relationship_strategy",
                          "name": "Relationship Strategy",
                          "content": "Grounded on annual_report and financial_spreads."}])
    doc = Document(io.BytesIO(house.fill(bank_template(), memo)[0]))
    para = next(p for p in doc.paragraphs if "Grounded on" in p.text)
    assert para.text == "Grounded on annual_report and financial_spreads."


def test_a_section_the_template_does_not_anchor_is_APPENDED_not_dropped():
    """No bank's CAM format declares the platform's own trailers — the data-gap
    disclosures and the policy & RAC deviations — so no uploaded template has a
    heading for them. Dropping them is the worst failure this formatter has: a
    section absent from a committee pack is the one gap nobody reading the pack can
    detect, and these two are exactly what a committee must see.
    """
    memo = cam(sections=[
        {"section_code": "p1_group_credit_appetite",
         "name": "Group Credit Appetite (AED'M)", "content": GCA_CONTENT},
        {"section_code": "_gaps", "name": "Disclosed data gaps",
         "content": "No audited statements for FY24 were provided."},
        {"section_code": "_deviations", "name": "Policy & RAC deviations",
         "content": "Gross leverage 3.4x exceeds the 3.0x policy ceiling."},
    ])
    blob, report = house.fill(bank_template(), memo)
    _doc, order, text = read(blob)

    assert "No audited statements for FY24 were provided." in text
    assert "Gross leverage 3.4x exceeds the 3.0x policy ceiling." in text
    assert "Disclosed data gaps" in text and "Policy & RAC deviations" in text
    assert set(report.sections_appended) == {"_gaps", "_deviations"}
    # ...and their absence from the template is NOT a fault, or `clean` would be
    # false on every export onto every bank template and mean nothing
    assert report.sections_without_heading == []
    assert report.as_dict()["clean"] is True


def test_a_NUMBERED_section_the_template_lacks_is_appended_AND_reported():
    """Different case, same rescue: a section of the bank's own published format
    with no heading in the bank's own template means the two disagree. The content
    still goes out — but this one fails `clean`, because someone should fix it."""
    memo = cam(sections=[{"section_code": "p2_security", "name": "Security Package",
                          "content": "First-ranking charge over the plant."}])
    blob, report = house.fill(bank_template(), memo)
    assert "First-ranking charge over the plant." in read(blob)[2]
    assert report.sections_appended == ["p2_security"]
    assert report.sections_without_heading == ["p2_security"]
    assert report.as_dict()["clean"] is False


def test_an_appended_heading_uses_the_template_s_own_heading_style():
    """A heading in python-docx's default style, in the middle of the bank's
    document, reads as a defect in the pack rather than as a section."""
    memo = cam(sections=[{"section_code": "_gaps", "name": "Disclosed data gaps",
                          "content": "Nothing material."}])
    doc = Document(io.BytesIO(house.fill(bank_template(), memo)[0]))
    heading = next(p for p in doc.paragraphs if p.text.strip() == "Disclosed data gaps")
    assert heading.style.name == "Heading 2", heading.style.name


def test_a_row_the_template_did_not_draw_is_APPENDED_not_dropped():
    """The memo can legitimately produce a mandated row the template lacks — one
    more borrower in a per-entity table, or a Sub-Total the bank left out of its
    own grid. The first version of this dropped the row and named it in the report,
    which is data loss into a committee pack: the report is read by whoever
    exported, and the missing line is read by the credit committee.
    """
    blob, report = house.fill(bank_template(drop_row="Sub-Total"), cam())
    _doc, _order, text = read(blob)
    assert "Sub-Total" in text, "the mandated row vanished"
    assert "160.0" in text and "200.0" in text, "its figures vanished with it"
    assert any("Sub-Total" in r for r in report.rows_added), report.rows_added
    assert report.tables_populated_by_label == 1
    assert report.tables_populated_by_position == 0
    # nothing was dropped, so nothing needs a human's eye
    assert report.cells_unmatched == []
    assert report.as_dict()["clean"] is True


def test_an_appended_row_is_a_clone_so_it_keeps_the_bank_s_table_formatting():
    """`add_row()` would give a python-docx default row inside the bank's grid,
    visibly different from the four above it. The row is cloned instead."""
    doc = Document(io.BytesIO(house.fill(bank_template(drop_row="Sub-Total"), cam())[0]))
    table = doc.tables[0]
    labels = [r.cells[0].text.strip() for r in table.rows]
    assert labels[-1] == "Sub-Total", labels
    body = table.rows[1]._tr.xml
    appended = table.rows[-1]._tr.xml
    def borders(xml):
        return xml.count("tcBorders"), xml.count("tcW"), xml.count("shd")
    assert borders(appended) == borders(body), "the appended row lost its formatting"


def test_a_column_the_template_has_no_place_for_is_reported_as_dropped():
    """A column CANNOT be appended the way a row can: adding one redistributes
    every width in the bank's table. So it is dropped — and dropping content is
    exactly what `clean` exists to refuse."""
    blob, report = house.fill(bank_template(drop_column="Proposed Total Limit (a)"),
                              cam())
    assert report.cells_unmatched, "a dropped column said nothing"
    assert report.as_dict()["clean"] is False
    # the column that DID fit is still populated correctly
    assert "100.0" in read(blob)[2]


# ------------------------------------------------- the export IS the memo
def test_every_figure_in_the_output_came_from_the_memo():
    """The governance rule. A formatter that reworded or re-flowed content would
    hand a committee a document that differs from the one that was approved, with
    nothing in the audit trail saying so."""
    blob, report = house.fill(bank_template(), cam())
    _doc, _order, text = read(blob)
    for figure in ("100.0", "120.0", "50.0", "60.0", "10.0", "20.0", "160.0", "200.0"):
        assert figure in text, figure
    assert "expected to deliver 15% RAROC by 2026" in text
    assert "Cross-sell of cash management is the primary lever." in text
    assert report.as_dict()["clean"] is True, report.as_dict()


def test_nothing_is_invented():
    """The other half: no sentence appears that the memo did not contain. Only the
    template's own furniture may be there besides."""
    blob, _report = house.fill(bank_template(), cam())
    _doc, _order, text = read(blob)
    allowed = (GCA_CONTENT + STRATEGY_CONTENT).replace("**", "")
    template_furniture = {"CREDIT APPLICATION — FULL REVIEW",
                          "[Bank letterhead — confidential]",
                          "2. Group Credit Appetite (AED'M)", "5. Relationship Strategy",
                          *GCA_COLS, *GCA_ROWS}
    for line in text.split("\n"):
        if line in template_furniture:
            continue
        assert line.replace("**", "") in allowed, f"invented: {line!r}"


# ------------------------------------------------------- the template survives
def test_the_templates_own_styling_survives():
    blob, _r = house.fill(bank_template(), cam())
    doc, order, _text = read(blob)
    assert doc.styles["Normal"].font.name == "Garamond"
    assert doc.styles["Normal"].font.size.pt == 10
    # the cover page is still first, and still first
    assert order[0].startswith("P:CREDIT APPLICATION")
    assert "P:[Bank letterhead — confidential]" in order[:3]
    # the pre-drawn table was populated IN PLACE, not appended at the end
    assert order.index("TBL") < order.index("P:5. Relationship Strategy")


def test_a_pre_drawn_table_is_populated_not_replaced():
    """Populating in place keeps the bank's borders, banding and widths. Replacing
    the table would keep the figures and lose the format, which is the whole point
    of uploading a template."""
    blob, report = house.fill(bank_template(), cam())
    doc, order, _text = read(blob)
    assert order.count("TBL") == 1, "a second table means it was appended, not filled"
    assert report.tables_populated_by_label == 1
    assert report.tables_appended == 0
    assert doc.tables[0].style.name == "Table Grid"


def test_prose_after_a_table_lands_after_it():
    """Block order within a section is preserved around the pre-drawn table: the
    'Sources not provided' line follows the grid in the memo and must follow it
    here."""
    _blob, report = house.fill(bank_template(), cam())
    assert report.as_dict()["clean"]
    blob, _r = house.fill(bank_template(), cam())
    _doc, order, _t = read(blob)
    tbl = order.index("TBL")
    note = next(i for i, o in enumerate(order) if "Sources not provided" in o)
    assert note > tbl, order


# --------------------------------------------------- keyed on labels, not position
def test_cells_are_keyed_on_row_labels_so_a_reordered_template_is_still_right():
    """The worst failure a memo formatter can have is the right cells with the
    wrong figures. The bank reversed its own row order here; every figure must
    still land against its own label."""
    blob, report = house.fill(bank_template(reorder_rows=True), cam())
    doc, _order, _text = read(blob)
    assert report.tables_populated_by_label == 1
    assert report.tables_populated_by_position == 0
    got = {row.cells[0].text.strip(): [c.text.strip() for c in row.cells[1:]]
           for row in doc.tables[0].rows[1:]}
    assert got["Funded Limit"] == ["100.0", "120.0"], got
    assert got["Sub-Total"] == ["160.0", "200.0"], got
    assert got["PSR Limit"] == ["10.0", "20.0"], got


def test_a_column_the_template_reorders_still_gets_its_own_figures():
    doc = Document(io.BytesIO(bank_template()))
    # swap the two data columns in the template
    doc.tables[0].cell(0, 1).text = GCA_COLS[2]
    doc.tables[0].cell(0, 2).text = GCA_COLS[1]
    buf = io.BytesIO(); doc.save(buf)
    blob, report = house.fill(buf.getvalue(), cam())
    out, _o, _t = read(blob)
    assert report.tables_populated_by_label == 1
    row = next(r for r in out.tables[0].rows if r.cells[0].text.strip() == "Funded Limit")
    # column 1 is now "Proposed", so it must carry 120.0 — not 100.0
    assert row.cells[1].text.strip() == "120.0", [c.text for c in row.cells]
    assert row.cells[2].text.strip() == "100.0"


def test_positional_fallback_is_reported_when_no_label_matches():
    doc = Document(io.BytesIO(bank_template()))
    for i, row in enumerate(doc.tables[0].rows[1:], start=1):
        row.cells[0].text = f"Unrecognised row {i}"
    buf = io.BytesIO(); doc.save(buf)
    _blob, report = house.fill(buf.getvalue(), cam())
    assert report.tables_populated_by_position == 1
    assert report.tables_populated_by_label == 0
    assert report.as_dict()["clean"] is False, "a positional fill must not read as clean"


# ----------------------------------------------------------- nothing goes quiet
def test_a_section_with_no_heading_in_the_template_is_named_not_dropped():
    memo = cam()
    memo["sections"].append({"section_code": "p3_attachments", "name": "Attachments",
                             "content": "| Attachments | Comments |\n|---|---|\n| CA Face | Attached |\n"})
    _blob, report = house.fill(bank_template(), memo)
    assert report.sections_without_heading == ["p3_attachments"]
    assert report.as_dict()["clean"] is False


def test_a_pre_drawn_table_the_memo_did_not_fill_is_reported():
    _blob, report = house.fill(bank_template(extra_table=True), cam())
    assert report.tables_left_empty, report.as_dict()
    assert "p1_group_credit_appetite" in report.tables_left_empty[0]
    assert report.as_dict()["clean"] is False


def test_headings_the_template_carries_that_no_section_claimed_are_listed():
    doc = Document(io.BytesIO(bank_template()))
    p = doc.add_paragraph("9. Appendix — Internal Use Only")
    p.style = doc.styles["Heading 2"]
    buf = io.BytesIO(); doc.save(buf)
    _blob, report = house.fill(buf.getvalue(), cam())
    assert any("Appendix" in h for h in report.headings_unclaimed), report.headings_unclaimed


def test_an_extra_table_is_appended_with_the_templates_own_style():
    """The memo may carry more tables than the template drew — allowed, and it must
    still look like the bank's table rather than a python-docx default."""
    memo = cam()
    memo["sections"][0]["content"] = GCA_CONTENT + """
| Metric | Value |
|---|---|
| Settlement Limit | 5.0 |
"""
    blob, report = house.fill(bank_template(), memo)
    doc, order, text = read(blob)
    assert report.tables_appended == 1
    assert order.count("TBL") == 2
    assert "Settlement Limit" in text
    assert all(t.style.name == "Table Grid" for t in doc.tables)


# ------------------------------------------------------------------- matching
@pytest.mark.parametrize("numbered", [True, False])
def test_a_templates_numbering_does_not_stop_it_matching(numbered):
    mapping, report = house.match(bank_template(numbered=numbered), cam()["sections"])
    assert set(mapping) == {"p1_group_credit_appetite", "p1_relationship_strategy"}
    assert report.sections_without_heading == []


def test_a_bold_paragraph_used_as_a_heading_is_seen():
    """Real templates do this. Refusing to see it would fail a usable template."""
    doc = Document()
    p = doc.add_paragraph()
    p.add_run("Group Credit Appetite (AED'M)").bold = True
    buf = io.BytesIO(); doc.save(buf)
    assert "Group Credit Appetite (AED'M)" in house.headings(buf.getvalue())


def test_one_heading_is_never_claimed_by_two_sections():
    """Two sections whose names reduce to overlapping keys must not both anchor to
    the same heading — that would silently concatenate two sections into one."""
    memo = cam()
    memo["sections"].append({"section_code": "p2_relationship_strategy_review",
                             "name": "Relationship Strategy", "content": "text"})
    mapping, report = house.match(bank_template(), memo["sections"])
    assert len(set(mapping.values())) == len(mapping), mapping
    assert "p2_relationship_strategy_review" in report.sections_without_heading


def test_the_formatter_is_deterministic():
    first, r1 = house.fill(bank_template(), cam())
    for _ in range(3):
        again, r2 = house.fill(bank_template(), cam())
        assert r1.as_dict() == r2.as_dict()
        # the bytes differ (zip timestamps), so compare what the document SAYS
        assert read(again)[1:] == read(first)[1:]


def test_the_formatter_calls_no_model():
    """The claim in the module docstring, asserted rather than trusted."""
    source = (house.__file__ and open(house.__file__).read()) or ""
    for forbidden in ("genai", "resolver", "httpx", "requests", "gateway_client",
                      "agent"):
        assert forbidden not in source.replace("not an agent", "").replace(
            "a formatter, not an", ""), forbidden


# =========================================================== through the API
#
# The formatter above is a pure function; these exercise the service around it:
# who may configure the bank's template, what an export records, and the route
# hazard that cost a live 404.

from fastapi.testclient import TestClient  # noqa: E402

import cam.services.output.main as output  # noqa: E402
from cam.services.output.exports import WATERMARK  # noqa: E402
from cam.services.output.models import HouseTemplate  # noqa: E402
from tests.conftest import make_service_headers, make_user_headers  # noqa: E402
from tests.test_output_service import create_cam, section_by_code  # noqa: E402

ADMIN = make_user_headers("admin1", ["business_admin"])
ANALYST = make_user_headers("analyst1", ["analyst"])
AUDITOR = make_user_headers("auditor1", ["auditor"])
REVIEWER = make_user_headers("reviewer1", ["reviewer"])


@pytest.fixture
def client():
    with TestClient(output.app) as c:
        yield c


@pytest.fixture(autouse=True)
def no_inherited_template(client):
    """Every test in this module declares its own template state.

    The service DB is process-wide, so an active template uploaded by one test
    is still active in the next one, and "a generic export records no template"
    silently became "an export records the template the previous test left
    behind". Retired here rather than in each test, so adding a test cannot
    reintroduce the coupling.
    """
    def clear():
        with output.SessionLocal() as db:
            db.query(HouseTemplate).delete()
            db.commit()

    clear()
    yield
    # ...and afterwards, because the DB outlives the module: a template left
    # active here made test_output_service's export land on bank letterhead,
    # where it correctly found no generic draft banner and failed.
    clear()


def _put_template(client, blob: bytes = None, name: str = "house.docx", headers=ADMIN):
    return client.post("/api/cams/house-template",
                       files={"file": (name, blob if blob is not None else bank_template(),
                                       "application/vnd.openxmlformats-officedocument."
                                       "wordprocessingml.document")},
                       headers=headers)


def test_a_literal_route_is_not_shadowed_by_the_cam_id_path():
    """FastAPI matches in DECLARATION order, so `/api/cams/house-template` declared
    after `/api/cams/{cam_id}` is unreachable — it answered "cam not found", a 404
    that reads like a missing record rather than a shadowed route. Asserted on the
    route table so the next literal path added here cannot repeat it."""
    paths = [r.path for r in output.app.routes if getattr(r, "path", "").startswith("/api/cams")]
    first_param = next(i for i, p in enumerate(paths) if p == "/api/cams/{cam_id}")
    literals = [i for i, p in enumerate(paths)
                if p.startswith("/api/cams/") and "{" not in p]
    assert literals, paths
    assert max(literals) < first_param, (
        f"literal /api/cams routes at {literals} are declared after "
        f"/api/cams/{{cam_id}} at {first_param} and are unreachable: {paths}")


def test_upload_then_export_uses_the_bank_template(client, captured_audit):
    cam_row = create_cam(client)
    assert _put_template(client).status_code == 201

    plain = client.get(f"/api/cams/{cam_row['id']}/export.docx?house=false",
                       headers=ANALYST)
    housed = client.get(f"/api/cams/{cam_row['id']}/export.docx", headers=ANALYST)
    assert plain.status_code == housed.status_code == 200
    assert plain.content != housed.content

    doc = Document(io.BytesIO(housed.content))
    assert doc.styles["Normal"].font.name == "Garamond", "the house font was lost"
    assert any("letterhead" in p.text for p in doc.paragraphs), "the cover page was lost"
    # ...and the generic render has neither
    assert Document(io.BytesIO(plain.content)).styles["Normal"].font.name != "Garamond"


def test_the_export_event_records_which_template_produced_the_file(client, captured_audit):
    cam_row = create_cam(client)
    _put_template(client)
    client.get(f"/api/cams/{cam_row['id']}/export.docx", headers=ANALYST)
    event = [e for e in captured_audit if e["action"] == "cam.exported"][-1]
    tpl = event["detail"]["house_template"]
    assert tpl["filename"] == "house.docx"
    assert len(tpl["sha256"]) == 64
    assert "sections_placed" in tpl and "tables_left_empty" in tpl


def test_a_generic_export_records_that_no_template_was_used(client, captured_audit):
    """The absence has to be recorded too, or "which template produced this" has no
    answer for the exports that used none."""
    cam_row = create_cam(client)
    client.get(f"/api/cams/{cam_row['id']}/export.docx", headers=ANALYST)
    event = [e for e in captured_audit if e["action"] == "cam.exported"][-1]
    assert event["detail"]["house_template"] is None


def test_the_draft_marking_survives_the_bank_template(client):
    """FR-E08 is the one marking that must not be lost to formatting, and bank
    letterhead is where losing it is most dangerous: the document looks issued.
    The generic renderer stamps it; the house path does not run the generic
    renderer, so it stamps it itself."""
    cam_row = create_cam(client)          # created as a draft
    _put_template(client)
    out = client.get(f"/api/cams/{cam_row['id']}/export.docx", headers=ANALYST)
    with zipfile.ZipFile(io.BytesIO(out.content)) as zf:
        body = zf.read("word/document.xml").decode()
        header = "".join(zf.read(n).decode() for n in zf.namelist()
                         if n.startswith("word/header"))
    assert WATERMARK in body, "no draft banner in the body"
    assert WATERMARK in header, "no draft marking in the page header"
    # the letterhead the template put in that header is still there
    assert "letterhead" in header or "letterhead" in body


def test_a_finalised_memo_is_not_stamped_as_a_draft(client):
    """The marking says "not for credit decision". Leaving it on the finalised
    memo would contradict the finalisation it is attached to."""
    cam_row = create_cam(client)
    _put_template(client)
    client.post(f"/api/cams/{cam_row['id']}/finalise", headers=REVIEWER)
    out = client.get(f"/api/cams/{cam_row['id']}/export.docx", headers=ANALYST)
    assert WATERMARK not in zipfile.ZipFile(io.BytesIO(out.content)).read(
        "word/document.xml").decode()


def test_uploading_supersedes_rather_than_overwrites(client):
    first = _put_template(client, name="v1.docx").json()
    second = _put_template(client, name="v2.docx").json()
    assert first["sha256"] and second["id"] != first["id"]
    active = client.get("/api/cams/house-template", headers=ADMIN).json()
    assert active["filename"] == "v2.docx"


def test_retiring_falls_back_to_the_generic_render(client):
    cam_row = create_cam(client)
    _put_template(client)
    assert client.delete("/api/cams/house-template", headers=ADMIN).status_code == 200
    assert client.get("/api/cams/house-template", headers=ADMIN).json() is None
    out = client.get(f"/api/cams/{cam_row['id']}/export.docx", headers=ANALYST)
    assert out.status_code == 200
    assert Document(io.BytesIO(out.content)).styles["Normal"].font.name != "Garamond"


@pytest.mark.parametrize("blob,name,expect", [
    (b"", "house.docx", "empty"),
    (b"not a docx at all", "house.docx", "could not read"),
    (None, "house.pdf", "must be a .docx"),
])
def test_an_unusable_template_is_refused_at_upload(client, blob, name, expect):
    r = _put_template(client, blob, name)
    assert r.status_code == 422, r.text
    assert expect in r.text


def test_a_docx_with_no_headings_is_refused():
    """Sections anchor to headings, so a template with none has nowhere to put a
    memo. Better refused at upload than discovered in a committee pack."""
    doc = Document()
    doc.add_paragraph("Just prose, no headings at all.")
    buf = io.BytesIO(); doc.save(buf)
    with TestClient(output.app) as c:
        r = _put_template(c, buf.getvalue())
    assert r.status_code == 422 and "no headings" in r.text


def test_deciding_what_every_memo_looks_like_is_not_a_download_right(client):
    """`masters:settings`, not `cam:download`. Reading a memo and setting the house
    template for every memo are different powers."""
    assert _put_template(client, headers=ANALYST).status_code == 403
    assert _put_template(client, headers=AUDITOR).status_code == 403
    assert client.delete("/api/cams/house-template", headers=ANALYST).status_code == 403
    assert client.get("/api/cams/house-template/download",
                      headers=ANALYST).status_code == 403


def test_the_dry_run_answers_would_this_export_be_clean(client):
    cam_row = create_cam(client)
    _put_template(client)
    r = client.get(f"/api/cams/{cam_row['id']}/house-template/check", headers=ANALYST)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["template"]["filename"] == "house.docx"
    # this fixture's cam has sections the stand-in template has no headings for,
    # so the check must SAY so rather than reporting clean
    assert body["report"]["clean"] is False
    assert body["report"]["sections_without_heading"]


def test_the_dry_run_writes_nothing(client):
    cam_row = create_cam(client)
    _put_template(client)
    before = client.get(f"/api/cams/{cam_row['id']}", headers=ANALYST).json()
    client.get(f"/api/cams/{cam_row['id']}/house-template/check", headers=ANALYST)
    after = client.get(f"/api/cams/{cam_row['id']}", headers=ANALYST).json()
    assert before == after


# ------------------------------------------------ the UI calls the real routes
FRONTEND = ROOT_DIR / "frontend" / "src"


def test_every_house_template_path_the_ui_calls_exists_on_the_service():
    """The route hazard that cost a live 404 was invisible from the front-end, which
    was calling a path the service had shadowed. Asserted here rather than trusted:
    every `/api/cams/house-template...` literal in the SPA has to resolve to a
    declared route, with the method the UI uses.
    """
    calls: set[tuple[str, str]] = set()
    verbs = {"get": "GET", "post": "POST", "postForm": "POST", "del": "DELETE",
             "download": "GET"}
    pattern = re.compile(r"api\s*\n?\s*\.?(get|post|postForm|del|download)"
                         r"(?:<[^>]*>)?\(\s*[`'\"]([^`'\"]*house-template[^`'\"]*)")
    for path in FRONTEND.rglob("*.ts*"):
        for verb, url in pattern.findall(path.read_text()):
            calls.add((verbs[verb], url))
    assert calls, "no house-template calls found in the SPA — did the paths move?"

    declared = {(m, r.path) for r in output.app.routes
                for m in getattr(r, "methods", set()) or set()}
    for method, url in sorted(calls):
        # the SPA interpolates the id; normalise to the declared parameter name
        route = re.sub(r"\$\{[^}]*camId[^}]*\}", "{cam_id}", url).split("?")[0]
        assert (method, route) in declared, (
            f"the SPA calls {method} {url} and the output service declares no such "
            f"route. Declared: {sorted(p for _m, p in declared if 'house' in p)}")


def test_the_report_the_wire_carries_matches_the_type_the_SPA_declares():
    """`sections_placed` is a COUNT in `as_dict()` and was typed as an array in the
    SPA, so the UI called `.length` on a number and silently rendered nothing.
    Every field's kind is pinned against the TypeScript interface here, because the
    failure is invisible: no error, no crash, just a blank value in a report an
    administrator is reading to decide whether a pack is safe to send.
    """
    block = re.search(r"export interface HouseReport \{(.*?)\n\}",
                      (FRONTEND / "api" / "types.ts").read_text(), re.S)
    assert block, "HouseReport not found in types.ts"
    declared = dict(re.findall(r"^\s*(\w+):\s*([\w\[\]]+);", block.group(1), re.M))

    wire = house.fill(bank_template(), cam())[1].as_dict()
    assert set(declared) == set(wire), (
        f"missing from types.ts: {sorted(set(wire) - set(declared))}; "
        f"declared but never sent: {sorted(set(declared) - set(wire))}")
    kinds = {"string": str, "number": (int, float), "boolean": bool,
             "string[]": list, "number[]": list}
    for field, ts in declared.items():
        assert ts in kinds, f"{field}: unhandled TS type {ts}"
        assert isinstance(wire[field], kinds[ts]), (
            f"{field}: the SPA declares {ts}, the wire carries "
            f"{type(wire[field]).__name__} ({wire[field]!r})")
