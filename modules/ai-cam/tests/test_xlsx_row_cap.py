"""A workbook sheet is read only to its row cap (D-19, SEAM-1).

Past the cap the reader used to walk every row of the sheet twice, once for
the values and once for the formulas, only to count them: a guide workbook
near the knowledge base's 25 MB cap took longer than the gateway waits. Now no
more than the cap and one row are pulled from a sheet, for every caller (the
knowledge base, the retrieval service's checks and case intake), and the
formulas are read only for the rows kept. A sheet under its cap gives the text
it always gave, byte for byte. The note on a cut sheet counts its rows only
when the sheet states its size and that size agrees with the rows seen;
otherwise it says that more rows were not kept, without a count. Synthetic
workbooks only; every name is invented.

Since (FIX2.md, Finish): the note says the count is the size the file states
(FX2H-6), so a file that overstates its size is not taken at its word as the
sheet's row count; and the formulas are read only when a kept cell has no
value, the one cell written from its formula, so a workbook whose kept cells
all have values is opened once (FX2H-5).

Since (FIX2.md, Finish 2, FX2R-2): the rows stream again, as at 7735402, so
the reader holds a row at a time and not every kept row of a sheet. The
formulas workbook is opened at the first kept row that holds an empty value,
and its rows are read from that row on, beside the values."""
from __future__ import annotations

import hashlib
import io
import re
import zipfile
from collections import Counter

import openpyxl
import pytest
from openpyxl.worksheet._read_only import ReadOnlyWorksheet

from cam.common import grounding as G
from cam.services.document import extraction, vaf
from cam.services.document.knowledge import service as knowledge
from cam.services.orchestration import worker
from cam.services.retrieval import engine

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def make(sheets: dict[str, list], *, write_only: bool = False) -> bytes:
    """A workbook of the given sheets. The default writer states each sheet's
    size (its dimension); a streaming writer (`write_only`) states none."""
    workbook = openpyxl.Workbook(write_only=write_only)
    if not write_only:
        workbook.remove(workbook.active)
    for title, rows in sheets.items():
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def with_dimension(content: bytes, ref: str) -> bytes:
    source = zipfile.ZipFile(io.BytesIO(content))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target:
        for name in source.namelist():
            data = source.read(name)
            if name.startswith("xl/worksheets/sheet"):
                data = re.sub(rb'<dimension ref="[^"]*"/>', f'<dimension ref="{ref}"/>'.encode(),
                              data)
            target.writestr(name, data)
    return out.getvalue()


def rows(n: int) -> list[list]:
    return [[f"Example Fabrikam row {i}", i, "=B1*2" if i == 3 else i * 1.5]
            for i in range(1, n + 1)]


@pytest.fixture
def pulled(monkeypatch) -> Counter:
    """How many rows each sheet gave up, by `(title, "values" | "formulas")`."""
    counts: Counter = Counter()
    original = ReadOnlyWorksheet._cells_by_row

    def counting(self, *args, **kwargs):
        key = (self.title, "values" if self.parent.data_only else "formulas")
        for row in original(self, *args, **kwargs):
            counts[key] += 1
            yield row

    monkeypatch.setattr(ReadOnlyWorksheet, "_cells_by_row", counting)
    return counts


def test_no_more_than_the_cap_and_one_row_are_pulled_from_a_sheet(pulled):
    content = make({"Data": rows(5_000), "Small": rows(10)})
    full = extraction.extract_full(content, ".xlsx", max_chars=1_000_000, max_rows=200)
    assert pulled[("Data", "values")] <= 201
    # the formulas are read for the rows kept, and no further
    assert pulled[("Data", "formulas")] <= 200
    assert pulled[("Small", "values")] == pulled[("Small", "formulas")] == 10
    assert "Example Fabrikam row 200 |" in full.text and "row 201 |" not in full.text
    # the formula of a kept row whose value was never computed is still written
    assert "Example Fabrikam row 3 | 3 | =B1*2" in full.text


def test_every_caller_reads_a_sheet_only_to_its_cap(pulled, monkeypatch):
    content = make({"Data": rows(3_000)})
    # the knowledge base, 200 rows a sheet
    text = knowledge.read_upload_text(content, ".xlsx")
    assert text.rstrip().endswith(
        "[sheet Data: the file states 3000 rows; rows after 200 were not kept]")
    assert pulled[("Data", "values")] <= 201 and pulled[("Data", "formulas")] <= 200
    pulled.clear()
    # the retrieval service's checks of a fetched file, 200 rows a sheet
    rendering = engine.render(content, XLSX, "example-fabrikam.xlsx")
    assert "rows after 200 were not kept" in rendering.text
    assert pulled[("Data", "values")] <= 201 and pulled[("Data", "formulas")] <= 200
    pulled.clear()
    # case intake, at its own setting
    monkeypatch.setattr(vaf.settings, "xlsx_max_rows_per_sheet", 1_000)
    read = vaf.read_file(content, ".xlsx", XLSX)
    assert read["cuts"] == [{"kind": "formulas_uncomputed", "sheet": "Data", "cells": 1},
                            {"kind": "rows", "sheet": "Data", "kept": 1_000, "total": 3_000}]
    assert pulled[("Data", "values")] <= 1_001 and pulled[("Data", "formulas")] <= 1_000


def test_a_cut_sheet_counts_its_rows_only_when_its_stated_size_agrees():
    stated = make({"Data": rows(1_500)})
    full = extraction.extract_full(stated, ".xlsx", max_chars=1_000_000, max_rows=1_000)
    assert full.text.rstrip().endswith(
        "[sheet Data: the file states 1500 rows; rows after 1000 were not kept]")
    assert full.cuts[-1] == {"kind": "rows", "sheet": "Data", "kept": 1_000, "total": 1_500}
    # no stated size (a streaming writer), a size of one cell, or a size the
    # rows read already pass: more rows were not kept, and no count is given
    for content in (make({"Data": rows(1_500)}, write_only=True),
                    with_dimension(stated, "A1"), with_dimension(stated, "A1:C900")):
        full = extraction.extract_full(content, ".xlsx", max_chars=1_000_000, max_rows=1_000)
        assert full.text.rstrip().endswith("[sheet Data: rows after 1000 were not kept]")
        assert full.cuts[-1] == {"kind": "rows", "sheet": "Data", "kept": 1_000,
                                 "total": None}
        assert "Example Fabrikam row 1000 |" in full.text
        assert "Example Fabrikam row 1001 |" not in full.text


def test_every_reader_of_a_cut_says_the_same_when_the_count_is_unknown():
    cut = {"kind": "rows", "sheet": "Data", "kept": 1_000, "total": None}
    (entry,) = worker._intake_unread({"extract_cuts": [cut]}, "", [])
    assert entry == {"pages": "sheet Data", "reason": "rows_limit",
                     "words": "rows after 1000 of sheet Data were not stored"}
    assert G.reason_words("rows_limit", kept=1_000, sheet="Data") == entry["words"]


def _under_cap():
    ragged = [["Example Contoso metric", "FY2024", "FY2025", "Note"], ["Revenue", 1200, 1310],
              ["Margin"], [], [None, None, 4.5, "placeholder"],
              ["Total", "=SUM(B2:B3)", None, None]]
    yield "ragged", make({"Summary": ragged, "Second": [["a", 1], ["b", 2]]}), 50_000
    yield "a1", with_dimension(make({"Rows": [[f"Row {i}", i] for i in range(1, 30)]}),
                               "A1"), 50_000
    yield "exactly-the-cap", make({"Cap": [[f"Row {i}", i * 3] for i in range(1, 201)]}), 200
    yield "streamed", make({"Streamed": [["Example Northwind", n, n * 2.5]
                                         for n in range(1, 120)]}, write_only=True), 200


# The text these workbooks gave before this change (592e9c7), by sha256 and length.
BEFORE = {"ragged": ("135f302153cb5ea5d91704ca554c2ff75cd05c508ad8f72992c3acae89b84491", 193),
          "a1": ("13cb8a787c7ae5791f10a84c549e9658f576b3d26bf5d0bd466c44b323c78a86", 343),
          "exactly-the-cap": ("c2fc941072bb29c0543cbb400fa71cd3d8f150ad676c188bb7cdf6d21626dbe1",
                              2668),
          "streamed": ("5d850bfce365f6aae37be215be7aa0d0e6a8dd68049be8cdb176a48038fbb23b", 3557)}


@pytest.mark.parametrize("name, content, cap", list(_under_cap()),
                         ids=[n for n, _c, _m in _under_cap()])
def test_a_sheet_under_its_cap_gives_the_text_it_always_gave(name, content, cap):
    full = extraction.extract_full(content, ".xlsx", max_chars=1_000_000, max_rows=cap)
    assert (hashlib.sha256(full.text.encode()).hexdigest(), len(full.text)) == BEFORE[name]
    assert not [c for c in full.cuts if c["kind"] == "rows"]


def test_the_readers_keep_the_caps_they_had_at_73dd813():
    """The knowledge base and the retrieval service's checks keep 200 rows a
    sheet and their character caps, as the readers did before D-19."""
    assert extraction.LEGACY_XLSX_ROWS == 200
    assert extraction.MAX_EXTRACT_CHARS == 200_000
    assert knowledge.KNOWLEDGE_MAX_EXTRACT_CHARS == 2_000_000
    assert engine.CONFIRM_TEXT_CHARS == 2_000_000
    content = make({"Data": rows(450)})
    text, _pages = extraction.extract_with_pages(content, ".xlsx")
    kept = [ln for ln in text.splitlines() if ln.startswith("Example Fabrikam row")]
    assert len(kept) == 200


def test_a_cut_sheet_says_its_count_is_the_size_the_file_states():
    """FX2H-6: a file can state more rows than its sheet holds. The note gives
    the count as the file's, not as the sheet's, and the cut's total stays the
    size the file states (None when it states none, or fewer rows than were
    read). A sheet under its cap is unchanged."""
    overstated = with_dimension(make({"Summary": rows(300)}), "A1:C100000")
    full = extraction.extract_full(overstated, ".xlsx", max_chars=1_000_000, max_rows=200)
    assert full.text.rstrip().endswith(
        "[sheet Summary: the file states 100000 rows; rows after 200 were not kept]")
    assert full.cuts[-1] == {"kind": "rows", "sheet": "Summary", "kept": 200, "total": 100_000}
    assert "rows; rows after" not in full.text.replace("states 100000 rows; rows after", "")
    # what is read is unchanged: the kept rows, and nothing past them
    assert "Example Fabrikam row 200 |" in full.text and "row 201 |" not in full.text
    under = extraction.extract_full(overstated, ".xlsx", max_chars=1_000_000, max_rows=500)
    assert not [c for c in under.cuts if c["kind"] == "rows"]
    assert "the file states" not in under.text


@pytest.fixture
def loads(monkeypatch) -> list:
    """Each workbook the reader opens: "values" or "formulas"."""
    opened: list = []
    original = openpyxl.load_workbook

    def counting(*args, **kwargs):
        opened.append("values" if kwargs.get("data_only") else "formulas")
        return original(*args, **kwargs)

    monkeypatch.setattr(openpyxl, "load_workbook", counting)
    return opened


def test_a_workbook_whose_kept_cells_all_have_values_is_opened_once(loads, pulled):
    """FX2H-5: a cell is written from its formula only when it has no saved
    value, so the formulas are read only when a kept cell has none. A
    workbook with a value in every kept cell is opened once, and its text is
    the text it always gave."""
    filled = make({"Data": [[f"Example Contoso row {i}", i, i * 1.5] for i in range(1, 400)],
                   "Small": [["a", 1], ["b", 2]]})
    full = extraction.extract_full(filled, ".xlsx", max_chars=1_000_000, max_rows=200)
    assert loads == ["values"]
    assert pulled[("Data", "formulas")] == pulled[("Small", "formulas")] == 0
    assert "Example Contoso row 199 | 199 | 298.5\nExample Contoso row 200 | 200 | 300\n" in full.text
    assert "Example Contoso row 201 |" not in full.text
    # a kept cell with a formula and no saved value: the formulas are read once
    # more, for that workbook, and the formula is written
    loads.clear()
    full = extraction.extract_full(make({"Data": rows(300), "Small": [["a", 1]]}), ".xlsx",
                                   max_chars=1_000_000, max_rows=200)
    assert loads == ["values", "formulas"]
    assert "Example Fabrikam row 3 | 3 | =B1*2" in full.text
    assert full.cuts[0] == {"kind": "formulas_uncomputed", "sheet": "Data", "cells": 1}
    # a gap in a kept row has no value either
    loads.clear()
    extraction.extract_full(make({"Data": [["a", None, 3], ["b", 2, 4]]}), ".xlsx",
                            max_chars=1_000_000, max_rows=200)
    assert loads == ["values", "formulas"]


@pytest.mark.parametrize("name, content, cap", list(_under_cap()),
                         ids=[n for n, _c, _m in _under_cap()])
def test_a_workbook_read_once_gives_the_text_it_gave_read_twice(name, content, cap, loads):
    full = extraction.extract_full(content, ".xlsx", max_chars=1_000_000, max_rows=cap)
    assert (hashlib.sha256(full.text.encode()).hexdigest(), len(full.text)) == BEFORE[name]
    # the ragged sheet has gaps and a formula; the others have a value in every cell
    assert loads == (["values", "formulas"] if name == "ragged" else ["values"]), name


# --------------------------------------------- a row at a time (FX2R-2)

def _first_cells(monkeypatch, pulled: Counter, loads: list, sheet: str) -> list[tuple]:
    """For each row of `sheet` whose text is written, when its first cell is
    written: the row's number, the rows pulled so far from the sheet's values
    and formulas, and the workbooks opened so far."""
    seen: list[tuple] = []
    original = extraction._cell

    def counting(value, formula):
        match = re.fullmatch(r"Example (?:Fabrikam|Contoso) row (\d+)", str(value))
        if match:
            seen.append((int(match.group(1)), pulled[(sheet, "values")],
                         pulled[(sheet, "formulas")], len(loads)))
        return original(value, formula)

    monkeypatch.setattr(extraction, "_cell", counting)
    return seen


def test_the_reader_writes_each_row_as_it_reads_it(pulled, loads, monkeypatch):
    """FX2R-2: when a row's first cell is written, the sheet has given up that
    row and no row after it. So the reader holds one row at a time, not every
    kept row of the sheet, whatever the cap (FX2H-5 held up to the cap and one
    row more: a wide sheet at a high cap took twice the memory). Counted, not
    timed: no threshold to flake on."""
    filled = [[f"Example Contoso row {i}", i, i * 1.5] for i in range(1, 501)]
    seen = _first_cells(monkeypatch, pulled, loads, "Data")
    full = extraction.extract_full(make({"Data": filled}), ".xlsx", max_chars=1_000_000,
                                   max_rows=400)
    assert [row for row, *_ in seen] == list(range(1, 401))
    assert all(values == row for row, values, _formulas, _loads in seen), seen[:3]
    # every kept cell has a value: the formulas are never opened
    assert loads == ["values"] and pulled[("Data", "formulas")] == 0
    assert full.cuts == [{"kind": "rows", "sheet": "Data", "kept": 400, "total": 500}]
    assert pulled[("Data", "values")] == 401


def test_the_formulas_are_opened_at_the_first_kept_row_with_an_empty_value(pulled, loads,
                                                                         monkeypatch):
    """The formulas workbook is opened when the first kept row that holds an
    empty value is reached, not before, and its rows are read from that row
    on, beside the values (the rows before it are passed over). A sheet with
    no empty kept value reads none of its formulas."""
    first = [[f"Example Contoso row {i}", i, i * 1.5] for i in range(1, 31)]
    second = [[f"Example Fabrikam row {i}", i, "=B1*2" if i == 12 else i * 1.5]
              for i in range(1, 41)]
    seen = _first_cells(monkeypatch, pulled, loads, "Second")
    content = make({"First": first, "Second": second})
    full = extraction.extract_full(content, ".xlsx", max_chars=1_000_000, max_rows=200)
    assert loads == ["values", "formulas"]
    assert pulled[("First", "formulas")] == 0
    second_rows = [entry for entry in seen if entry[0] <= 40 and entry[1] > 0]
    assert [row for row, *_ in second_rows] == list(range(1, 41))
    for row, values, formulas, opened in second_rows:
        assert values == row
        # opened at row 12, the first with no saved value, and read from there
        assert (formulas, opened) == ((row, 2) if row >= 12 else (0, 1)), row
    assert "Example Fabrikam row 12 | 12 | =B1*2" in full.text
    assert full.cuts == [{"kind": "formulas_uncomputed", "sheet": "Second", "cells": 1}]
