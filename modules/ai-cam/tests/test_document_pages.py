"""Page maps and source locators: naming WHERE in a document a section's
evidence came from.

Two halves. Extraction must report the page offsets it used to flatten away —
including the ones truncation removed, because a page map that outruns the
stored extract cites a page nobody can open. And `locators` must render what
those offsets support and nothing more: pages when the map pins them, chunks
when retrieval narrowed the document, "whole document" otherwise (ADR-0009).
"""
from __future__ import annotations

import io

import openpyxl
import pytest
from fastapi.testclient import TestClient
from fpdf import FPDF
from tests.conftest import make_service_headers, make_user_headers

from cam.services.document import extraction, locators
from cam.services.document import main as doc_main
from cam.services.document import vaf

ANALYST = make_user_headers("analyst1", ["analyst"])
SERVICE = make_service_headers("orchestration")

PAGE_ONE = "Page one: audited balance sheet for the year"
PAGE_TWO = "Page two: cash flow statement and covenant tests"
PAGE_THREE = "Page three: notes to the accounts and contingencies"


def make_pdf(bodies: list[str]) -> bytes:
    """A PDF with one page per entry; an empty entry is a page with no text
    layer, which is what a scanned page looks like to extraction."""
    pdf = FPDF()
    pdf.set_font("helvetica", size=12)
    for body in bodies:
        pdf.add_page()
        if body:
            pdf.cell(text=body)
    return bytes(pdf.output())


def make_xlsx(sheets: dict[str, list]) -> bytes:
    workbook = openpyxl.Workbook()
    workbook.remove(workbook.active)
    for title, rows in sheets.items():
        sheet = workbook.create_sheet(title)
        for row in rows:
            sheet.append(row)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def make_docx(paragraphs: list[str]) -> bytes:
    import docx

    document = docx.Document()
    for p in paragraphs:
        document.add_paragraph(p)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


# ------------------------------------------------------------- extraction

class TestThePageMapIndexesTheStoredText:

    def test_each_pdf_page_is_pinned_to_where_its_text_begins(self):
        text, page_map = extraction.extract_with_pages(
            make_pdf([PAGE_ONE, PAGE_TWO, PAGE_THREE]), ".pdf")

        assert [e["n"] for e in page_map] == [1, 2, 3]
        assert [e["label"] for e in page_map] == ["", "", ""]
        # the offset is into the text as stored, which is the only thing a
        # citation can be resolved against later
        for entry, body in zip(page_map, [PAGE_ONE, PAGE_TWO, PAGE_THREE]):
            assert text[entry["char_start"]:].startswith(body)

    def test_extract_text_still_returns_the_text_alone(self):
        content = make_pdf([PAGE_ONE, PAGE_TWO])
        # several callers depend on this signature and return type, including
        # the RAG path with its larger cap
        assert extraction.extract_text(content, ".pdf") == \
            extraction.extract_with_pages(content, ".pdf")[0]
        assert isinstance(extraction.extract_text(content, ".pdf"), str)

    def test_a_page_beyond_the_truncation_cap_is_dropped(self):
        content = make_pdf([PAGE_ONE, PAGE_TWO, PAGE_THREE])
        _, full = extraction.extract_with_pages(content, ".pdf")
        cap = full[2]["char_start"]  # exactly where the third page starts

        text, page_map = extraction.extract_with_pages(content, ".pdf", max_chars=cap)

        assert len(text) == cap
        # page three begins at the cap, so none of it is in the stored text —
        # left in the map, its offset would point past the end of the extract
        assert [e["n"] for e in page_map] == [1, 2]
        assert all(e["char_start"] < len(text) for e in page_map)

    def test_a_page_with_no_text_layer_is_not_citable(self):
        # The scanned page contributed no characters, so no offset can land in
        # it. Mapped anyway, it sits at the offset where page one's text ends
        # and every chunk reaching that point cited it.
        text, page_map = extraction.extract_with_pages(
            make_pdf([PAGE_ONE, "", PAGE_THREE]), ".pdf")

        assert [e["n"] for e in page_map] == [1, 3]
        assert locators.pages_for(page_map, text.index("Page three"), len(text)) == [3]

    def test_a_workbook_is_pinned_by_sheet_with_its_title(self):
        text, page_map = extraction.extract_with_pages(
            make_xlsx({"Balance Sheet": [["Total debt", 1150.0]],
                       "Profit and Loss": [["Revenue", 4200.0]]}), ".xlsx")

        assert [(e["n"], e["label"]) for e in page_map] == \
            [(1, "Balance Sheet"), (2, "Profit and Loss")]
        # the marker the extract already wrote is where the sheet starts
        for entry in page_map:
            assert text[entry["char_start"]:].startswith(f"[sheet: {entry['label']}]")

    @pytest.mark.parametrize("content,ext", [
        (make_docx(["Facility agreement", "Clause 14 — financial covenants"]), ".docx"),
        (b"borrower,limit\nAcme,1200", ".csv"),
        (b"Plain narrative about the obligor.", ".txt"),
    ])
    def test_a_format_with_no_pages_maps_nothing(self, content, ext):
        # Not paragraph-pages: a .docx has no page boundaries until something
        # lays it out, and the locator says "whole document" instead.
        text, page_map = extraction.extract_with_pages(content, ext)

        assert text and page_map == []
        assert locators.describe(locators.KIND_WHOLE) == "whole document"

    def test_an_unparseable_or_unsupported_file_still_fails_open(self):
        assert extraction.extract_with_pages(b"not a pdf at all", ".pdf") == (None, [])
        assert extraction.extract_with_pages(b"anything", ".zip") == (None, [])
        assert extraction.extract_text(b"not a pdf at all", ".pdf") is None


# --------------------------------------------------------------- locators

class TestPagesForASpan:

    MAP = [{"n": 1, "label": "", "char_start": 0},
           {"n": 2, "label": "", "char_start": 100},
           {"n": 3, "label": "", "char_start": 200}]

    def test_a_span_inside_one_page(self):
        assert locators.pages_for(self.MAP, 110, 150) == [2]

    def test_a_span_across_several_pages(self):
        assert locators.pages_for(self.MAP, 90, 210) == [1, 2, 3]

    def test_a_span_that_ends_exactly_where_the_next_page_starts(self):
        # half-open: the character at 100 is page two's first, so a span ending
        # there does not reach it
        assert locators.pages_for(self.MAP, 10, 100) == [1]

    def test_no_page_map_pins_nothing(self):
        assert locators.pages_for([], 0, 50) == []
        assert locators.pages_for(None, 0, 50) == []

    def test_an_empty_span_pins_nothing(self):
        assert locators.pages_for(self.MAP, 120, 120) == []
        assert locators.pages_for(self.MAP, 150, 120) == []

    def test_offsets_past_the_end_stay_inside_the_map(self):
        # The map carries no text length, so the last entry runs to the end —
        # whatever the caller's offsets claim, the answer is a page the map
        # holds and never an invented one.
        assert locators.pages_for(self.MAP, 9_000, 9_999) == [3]
        assert locators.pages_for(self.MAP, 150, 9_999) == [2, 3]

    def test_a_map_stored_out_of_order_is_read_in_offset_order(self):
        shuffled = [self.MAP[2], self.MAP[0], self.MAP[1]]
        assert locators.pages_for(shuffled, 90, 210) == [1, 2, 3]

    def test_an_entry_without_usable_offsets_pins_nothing(self):
        assert locators.pages_for([{"n": 1}, {"char_start": 0}, "junk"], 0, 50) == []


class TestDescribe:

    def test_contiguous_pages_collapse_to_a_range(self):
        # The separator is an en dash, not a hyphen: it is a page range, and the
        # export renders this string verbatim.
        assert locators.describe(locators.KIND_PAGES, [4, 5, 6, 7, 12]) == "pp. 4–7, 12"

    def test_one_page_is_singular(self):
        assert locators.describe(locators.KIND_PAGES, [4]) == "p. 4"

    def test_pages_are_ordered_and_deduplicated(self):
        assert locators.describe(locators.KIND_PAGES, [12, 4, 4, 5]) == "pp. 4–5, 12"

    def test_a_sheet_is_named_by_its_title(self):
        assert locators.describe(locators.KIND_PAGES, ["Balance Sheet"], None,
                                 page_unit="sheet") == "sheet Balance Sheet"
        assert locators.describe(locators.KIND_PAGES, ["Balance Sheet", "Profit and Loss"],
                                 None, page_unit="sheet") == \
            "sheets Balance Sheet, Profit and Loss"

    def test_chunks_are_listed_not_ranged(self):
        # Retrieval windows overlap and are ranked independently, so "3-7"
        # would read as one stretch of the document rather than five passages.
        chunks = [{"ordinal": 7, "score": 0.41}, {"ordinal": 3, "score": 0.88}]
        assert locators.describe(locators.KIND_CHUNKS, None, chunks) == "chunks 3, 7"
        assert locators.describe(locators.KIND_CHUNKS, None,
                                 [{"ordinal": 3, "score": 0.88}]) == "chunk 3"

    def test_the_chunk_ordinal_is_the_one_it_is_stored_under(self):
        # chunking emits 0-based ordinals; renumbering them here would name a
        # passage the record does not hold
        assert locators.describe(locators.KIND_CHUNKS, None, [{"ordinal": 0}]) == "chunk 0"

    @pytest.mark.parametrize("kind,pages,chunks", [
        (locators.KIND_WHOLE, None, None),
        (locators.KIND_PAGES, [], None),            # a map that pinned nothing
        (locators.KIND_CHUNKS, None, []),           # retrieval returned nothing
        ("something_else", [4], [{"ordinal": 1}]),  # a kind nothing here knows
    ])
    def test_anything_that_pins_nothing_is_the_whole_document(self, kind, pages, chunks):
        assert locators.describe(kind, pages, chunks) == "whole document"


class TestLabelsFor:

    def test_sheet_titles_come_back_in_reading_order(self):
        page_map = [{"n": 1, "label": "Balance Sheet", "char_start": 0},
                    {"n": 2, "label": "Profit and Loss", "char_start": 40},
                    {"n": 3, "label": "Covenants", "char_start": 90}]
        assert locators.labels_for(page_map, [3, 1]) == ["Balance Sheet", "Covenants"]

    def test_a_pdf_labels_nothing_so_the_numbers_stand(self):
        page_map = [{"n": 1, "label": "", "char_start": 0},
                    {"n": 2, "label": "", "char_start": 50}]
        pages = locators.pages_for(page_map, 10, 60)
        labels = locators.labels_for(page_map, pages)

        assert labels == []
        assert locators.describe(locators.KIND_PAGES, labels or pages, None,
                                 page_unit="sheet" if labels else "page") == "pp. 1–2"


# ------------------------------------------------------- through the service

@pytest.fixture()
def client():
    with TestClient(doc_main.app) as c:
        yield c


@pytest.fixture(autouse=True)
def _no_auto_tag(monkeypatch):
    monkeypatch.setattr(vaf, "classify_document", lambda filename, text, parties=None: None)


def make_case(client, borrower):
    resp = client.post("/api/cases", json={
        "borrower_name": borrower, "segment": "corporate", "relationship": "etb",
        "industry_code": "IND-STEEL"}, headers=ANALYST)
    assert resp.status_code == 201, resp.text
    return resp.json()


def upload(client, case_id, filename, content, content_type):
    return client.post(f"/api/cases/{case_id}/documents",
                       files={"file": (filename, io.BytesIO(content), content_type)},
                       headers=ANALYST)


def test_intake_stores_the_page_map_and_serves_it_with_the_text(client):
    case = make_case(client, "Pagemap Pinning Industries Ltd")
    resp = upload(client, case["id"], "audited_financials.pdf",
                  make_pdf([PAGE_ONE, PAGE_TWO, PAGE_THREE]), "application/pdf")
    assert resp.status_code == 201, resp.text
    doc = resp.json()
    assert [e["n"] for e in doc["page_map"]] == [1, 2, 3]

    # the map travels with the extract it indexes, so a caller cannot pair one
    # read's offsets with another read's text
    body = client.get(f"/api/documents/{doc['id']}/text", headers=SERVICE).json()
    assert body["page_map"] == doc["page_map"]
    start = body["text"].index("Page two")
    assert locators.pages_for(body["page_map"], start, start + len(PAGE_TWO)) == [2]
    assert locators.describe(locators.KIND_PAGES, [2]) == "p. 2"


def test_a_pageless_upload_reports_no_pages_rather_than_a_guess(client):
    case = make_case(client, "Pageless Narrative Holdings Ltd")
    doc = upload(client, case["id"], "credit_note.txt",
                 b"Narrative about the obligor's standing.", "text/plain").json()

    assert doc["page_map"] == []
    assert client.get(f"/api/documents/{doc['id']}", headers=ANALYST).json()["page_map"] == []
