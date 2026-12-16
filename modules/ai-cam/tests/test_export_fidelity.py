"""What leaves the platform must say what the memo says.

Three defects, all of them discovered by the recipient rather than the author:

1. The PDF ran through fpdf's latin-1 core fonts, so "DSCR ≥ 1.25x" exported as
   "DSCR ? 1.25x" and an Arabic obligor name as a row of question marks — while
   the DOCX of the same memo carried both correctly. Two exports of one memo
   disagreed about a covenant, and nothing counted the substitution.
2. The mandated 3x3 sign-off grid is authored `**RCO**<br>Name:` and no renderer
   handled it, so every committee pack carried a signature block reading
   `RCO<br>Name:`. The SPA parses with `marked`, whose allowlist keeps `<br>`,
   which is why the analyst on screen saw it correctly.
3. A mandated total row the bank's template does not pre-draw was appended at
   the bottom, so `Grand Total` printed below the `Sub-Total` it totals — in a
   format whose prompt master says "Add no rows, remove no rows, reorder
   nothing" — and `clean` stayed true because the content was kept.
"""
from __future__ import annotations

import io

from docx import Document

from cam.common.markdownish import cell_lines, flatten_breaks
from cam.services.output import exports, house

SIGNOFF = (
    "| | | |\n|---|---|---|\n"
    "| **RCO**<br>Name: | **GRM / NRM**<br>Name: | **Unit Head of Credit**<br>Name: |\n"
    "| **Product RM (GTB/GM)**<br>Name: | **Head of Coverage**<br>Name: | **Sector Head**<br>Name: |\n"
    "| **Site CEO**<br>Name: | **Head of Credit**<br>Name: | **N2 Head of Credit**<br>Name: |\n")
COVENANTS = ("DSCR ≥ 1.25x covenant; Leverage ≤ 3.0x; "
             "AED 400mn → AED 520mn; tolerance ±0.1x.")


def _cam(content: str, name: str = "Credit Structure", code: str = "12") -> dict:
    return {"title": "CAM — Acme Steel", "status": "final",
            "sections": [{"section_code": code, "name": name, "content": content}]}


# ---- the covenant operators ----------------------------------------------

def test_the_pdf_carries_the_operators_a_covenant_is_written_with():
    """Either the font renders them, or the transliteration is faithful. What is
    not allowed is a '?' where an operator was, unreported."""
    pdf, report = exports.render_pdf_reported(_cam(COVENANTS))
    assert pdf[:4] == b"%PDF"
    assert report["characters_not_rendered"] == [], report
    if report["unicode"]:
        assert not report["transliterated"]


def test_a_character_the_pdf_cannot_write_is_reported_not_swallowed(monkeypatch):
    """On a host with no Unicode font the transliteration stays — it beats a
    failed export — but the report names what it could not represent, so the
    substitution reaches the export audit detail instead of only the page."""
    monkeypatch.setattr(exports, "_UNICODE_FONTS", ())
    monkeypatch.setattr(exports.settings, "pdf_font_path", "")
    pdf, report = exports.render_pdf_reported(
        _cam("Obligor: شركة الخليج. " + COVENANTS))
    assert pdf[:4] == b"%PDF"
    assert report["unicode"] is False and report["transliterated"] is True
    # the Arabic could not be written at all, and says so
    assert "ش" in report["characters_not_rendered"]
    # the operators ARE representable once mapped, so they are not in the list
    for operator in ("≥", "≤", "→", "±"):
        assert operator not in report["characters_not_rendered"]


def test_the_operator_map_covers_every_comparison_a_covenant_uses():
    """The original map covered the characters somebody hit in testing. These
    are the ones a credit covenant is actually written with."""
    for operator in ("≥", "≤", "≠", "≈", "±",
                     "×", "÷", "→", "←"):
        assert operator in exports._PDF_CHAR_MAP, operator
        assert "?" not in exports._PDF_CHAR_MAP[operator]


# ---- the sign-off grid ----------------------------------------------------

def test_a_cell_is_split_on_its_authored_line_break():
    assert cell_lines("**RCO**<br>Name:") == ["RCO", "Name:"]
    assert cell_lines("**GRM / NRM**<BR />Name:") == ["GRM / NRM", "Name:"]
    assert flatten_breaks("**Site CEO**<br/>Name:") == "Site CEO\nName:"
    assert cell_lines("") == [""]          # callers index [0] unguarded


def test_no_export_of_the_signoff_grid_carries_literal_markup():
    doc = Document(io.BytesIO(exports.render_docx(_cam(SIGNOFF, "Signed off", "11"))))
    cells = [c.text for t in doc.tables for r in t.rows for c in r.cells]
    assert cells, "the grid did not render at all"
    assert not any("<br" in c.lower() for c in cells), cells
    # the nine role labels survive, each above its own empty name line
    assert "RCO\nName:" in cells and "N2 Head of Credit\nName:" in cells
    # and the break is a real one in the XML, not two paragraphs or a space
    cell = next(c for t in doc.tables for r in t.rows for c in r.cells
                if c.text == "RCO\nName:")
    assert "<w:br" in cell._tc.xml


def test_the_grid_matches_a_banks_own_row_labels_instead_of_falling_to_position():
    """A label reduced to "rco br name" matched none of a template's "RCO" rows,
    so the grid went through the whole-table positional fallback and the export
    was reported unclean for a reason unrelated to the bank's template."""
    doc = Document()
    doc.add_heading("Signed off", level=1)
    table = doc.add_table(rows=4, cols=3)
    for j, header in enumerate(("Role", "Name", "Date")):
        table.rows[0].cells[j].text = header
    for i, role in enumerate(("RCO", "GRM / NRM", "Unit Head of Credit"), start=1):
        table.rows[i].cells[0].text = role
    buf = io.BytesIO()
    doc.save(buf)

    memo = ("| Role | Name | Date |\n|---|---|---|\n"
            "| **RCO**<br>Name: | | |\n| **GRM / NRM**<br>Name: | | |\n"
            "| **Unit Head of Credit**<br>Name: | | |\n")
    _, report = house.fill(buf.getvalue(),
                           {"sections": [{"section_code": "11", "name": "Signed off",
                                          "content": memo}]})
    wire = report.as_dict()
    assert wire["tables_populated_by_label"] == 1
    assert wire["tables_populated_by_position"] == 0
    assert wire["clean"] is True


def test_an_ambiguous_first_line_key_is_not_guessed_at():
    """Two template rows leading with the same word cannot be told apart by it,
    so the row falls through to being placed and reported like any other."""
    doc = Document()
    doc.add_heading("Approvals", level=1)
    table = doc.add_table(rows=3, cols=2)
    table.rows[0].cells[0].text = "Item"
    table.rows[0].cells[1].text = "Value"
    table.rows[1].cells[0].text = "RCO\nSignature:"
    table.rows[2].cells[0].text = "RCO\nName:"
    buf = io.BytesIO()
    doc.save(buf)
    memo = ("| Item | Value |\n|---|---|\n| RCO<br>Name: | x |\n"
            "| RCO’s deputy | y |\n")
    _, report = house.fill(buf.getvalue(),
                           {"sections": [{"section_code": "11", "name": "Approvals",
                                          "content": memo}]})
    # "rco" leads both template rows, so neither is claimed by it; nothing is
    # written into the wrong approver's row
    assert report.as_dict()["tables_populated_by_label"] == 0


# ---- row order ------------------------------------------------------------

def _appetite_template() -> bytes:
    doc = Document()
    doc.add_heading("Group Credit Appetite", level=1)
    table = doc.add_table(rows=3, cols=2)
    table.rows[0].cells[0].text = "Facility"
    table.rows[0].cells[1].text = "Amount"
    table.rows[1].cells[0].text = "Settlement Limit"
    table.rows[2].cells[0].text = "Sub-Total"
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _rows(blob: bytes) -> list[list[str]]:
    return [[c.text for c in r.cells] for r in Document(io.BytesIO(blob)).tables[0].rows]


def test_a_total_row_the_template_does_not_draw_keeps_its_place():
    memo = ("| Facility | Amount |\n|---|---|\n| Settlement Limit | 25.0 |\n"
            "| Sub-Total | 750.0 |\n| Grand Total | 850.0 |\n")
    out, report = house.fill(_appetite_template(), {"sections": [
        {"section_code": "12", "name": "Group Credit Appetite", "content": memo}]})
    assert [r[0] for r in _rows(out)] == [
        "Facility", "Settlement Limit", "Sub-Total", "Grand Total"]
    assert _rows(out)[-1][1] == "850.0"
    assert report.as_dict()["rows_added"], "an added row must still be reported"


def test_a_row_the_memo_puts_in_the_middle_is_not_appended_to_the_bottom():
    memo = ("| Facility | Amount |\n|---|---|\n| Settlement Limit | 25.0 |\n"
            "| Guarantee Limit | 100.0 |\n| Sub-Total | 750.0 |\n")
    out, _ = house.fill(_appetite_template(), {"sections": [
        {"section_code": "12", "name": "Group Credit Appetite", "content": memo}]})
    assert [r[0] for r in _rows(out)] == [
        "Facility", "Settlement Limit", "Guarantee Limit", "Sub-Total"]
    # and the figures went with their own labels, not the row above or below
    assert _rows(out)[2] == ["Guarantee Limit", "100.0"]
    assert _rows(out)[3][1] == "750.0"


def _abc_template() -> bytes:
    """Three labelled rows, so a memo can interleave rows between them."""
    doc = Document()
    doc.add_heading("Group Credit Appetite", level=1)
    table = doc.add_table(rows=4, cols=2)
    table.rows[0].cells[0].text = "Facility"
    table.rows[0].cells[1].text = "Amount"
    for i, label in enumerate(["Settlement Limit", "Sub-Total", "Grand Total"], start=1):
        table.rows[i].cells[0].text = label
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_two_rows_the_template_lacks_go_in_the_memo_s_order_not_reversed():
    """Both share one neighbour, so both anchor to the same template row. The
    first version resolved each against a PRE-INSERT index and inserted them at
    the same position, which put the second above the first — the same reversal
    the single-row fix was written to stop, surviving wherever a memo adds more
    than one row to a table.
    """
    memo = ("| Facility | Amount |\n|---|---|\n| Settlement Limit | 25.0 |\n"
            "| Guarantee Limit | 100.0 |\n| Performance Bond | 60.0 |\n"
            "| Sub-Total | 750.0 |\n| Grand Total | 850.0 |\n")
    out, _ = house.fill(_abc_template(), {"sections": [
        {"section_code": "12", "name": "Group Credit Appetite", "content": memo}]})
    assert [r[0] for r in _rows(out)] == [
        "Facility", "Settlement Limit", "Guarantee Limit", "Performance Bond",
        "Sub-Total", "Grand Total"]
    # and each figure stayed with its own label through two inserts
    assert _rows(out)[2] == ["Guarantee Limit", "100.0"]
    assert _rows(out)[3] == ["Performance Bond", "60.0"]
    assert _rows(out)[4][1] == "750.0"


def test_a_second_insert_lower_down_is_not_thrown_off_by_the_first():
    """Two added rows with DIFFERENT neighbours. The first insert shifts every
    template row beneath it, so the second row's anchor — recorded before that
    insert — pointed one row too high and the row landed above the neighbour it
    was meant to follow.
    """
    memo = ("| Facility | Amount |\n|---|---|\n| Settlement Limit | 25.0 |\n"
            "| Guarantee Limit | 100.0 |\n| Sub-Total | 750.0 |\n"
            "| Documentary Credit | 40.0 |\n| Grand Total | 890.0 |\n")
    out, _ = house.fill(_abc_template(), {"sections": [
        {"section_code": "12", "name": "Group Credit Appetite", "content": memo}]})
    assert [r[0] for r in _rows(out)] == [
        "Facility", "Settlement Limit", "Guarantee Limit", "Sub-Total",
        "Documentary Credit", "Grand Total"]
    assert _rows(out)[4] == ["Documentary Credit", "40.0"]
    assert _rows(out)[5][1] == "890.0"


def test_the_report_says_where_an_added_row_actually_landed():
    """`rows_added` is what somebody checks an export against, so the position
    in it has to be the row's real one, not the anchor it was computed from."""
    memo = ("| Facility | Amount |\n|---|---|\n| Settlement Limit | 25.0 |\n"
            "| Guarantee Limit | 100.0 |\n| Performance Bond | 60.0 |\n"
            "| Sub-Total | 750.0 |\n| Grand Total | 850.0 |\n")
    out, report = house.fill(_abc_template(), {"sections": [
        {"section_code": "12", "name": "Group Credit Appetite", "content": memo}]})
    labels = [r[0] for r in _rows(out)]
    for line in report.as_dict()["rows_added"]:
        name = line.split("row '", 1)[1].split("'", 1)[0]
        position = int(line.rsplit("position ", 1)[1])
        assert labels[position] == name, f"{line} -> {labels}"
