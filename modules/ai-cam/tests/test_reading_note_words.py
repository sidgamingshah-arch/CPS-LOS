"""The line genai puts before a document read in parts says how it was read,
in the document's own unit (D-19, RC-NOTE).

Orchestration sends the reading's `status` (`complete`, or `partial` when
pages were not read) and, for a workbook, `page_unit: "sheet"`. A partial
reading is never called "read in full", and pages it names as not read are
never said to have been read. A workbook is counted in sheets. A complete
reading of pages gives the note it always gave, byte for byte, so the cached
prefix and the offline digest do not move. Synthetic text only."""
from __future__ import annotations

from cam.services.genai import assembly

COMPLETE = ("NOTE ON THE NEXT DOCUMENT: it is 300 pages long, longer than one model call "
            "holds. It was read in full, in 6 parts, before this call, and the facts taken "
            "from every part are among this section's facts. Below are the passages chosen "
            "for this section, in page order, each headed by its pages. Pages not shown were "
            "read, not skipped.")


def _note(reading: dict) -> str:
    wrapped = assembly.wrap_grounding_docs([{
        "doctype_code": "annual_report", "label": "annual_report:FY2025",
        "text": "[page 84]\nNet debt was 950.", "reading": reading}])
    note, _fence = wrapped.split("\n<document", 1)
    return note


def _parts(**kw) -> dict:
    return {"mode": "parts", "pages_total": 300, "chars": 900_000, "parts": 6,
            "unread": "", **kw}


def test_a_complete_reading_of_pages_gives_the_note_it_always_gave():
    assert _note(_parts()) == COMPLETE
    assert _note(_parts(status="complete")) == COMPLETE
    assert _note(_parts(status="complete", page_unit="page")) == COMPLETE


def test_a_partial_reading_says_which_pages_were_not_read_and_never_read_in_full():
    note = _note(_parts(status="partial", unread="pp. 101–150"))
    assert note == (
        "NOTE ON THE NEXT DOCUMENT: it is 300 pages long, longer than one model call holds. "
        "It was read in 6 parts; the pages named below were not read. The facts taken from "
        "the pages read are among this section's facts. Below are the passages chosen for "
        "this section, in page order, each headed by its pages. Not read: pp. 101–150.")
    assert "read in full" not in note and "not skipped" not in note
    # pages named as not read make a reading partial, whatever its status says
    assert _note(_parts(unread="pp. 101–150")) == note
    assert _note(_parts(status="complete", unread="pp. 101–150")) == note


def test_a_partial_reading_with_no_pages_named_still_says_some_were_not_read():
    note = _note(_parts(status="partial"))
    assert "It was read in 6 parts; some pages were not read." in note
    assert "read in full" not in note and "not skipped" not in note
    assert "Not read:" not in note


def test_a_workbook_is_counted_in_sheets():
    complete = _note(_parts(pages_total=4, chars=90_000, parts=2, page_unit="sheet",
                            status="complete"))
    assert complete == (
        "NOTE ON THE NEXT DOCUMENT: it is 4 sheets long, longer than one model call holds. "
        "It was read in full, in 2 parts, before this call, and the facts taken from every "
        "part are among this section's facts. Below are the passages chosen for this "
        "section, in sheet order, each headed by its sheets. Sheets not shown were read, "
        "not skipped.")
    assert "pages" not in complete.lower()
    partial = _note(_parts(pages_total=4, chars=90_000, parts=2, page_unit="sheet",
                           status="partial", unread="sheet Q1 (rows after 200 of sheet Q1 "
                                                    "were not stored)"))
    assert partial == (
        "NOTE ON THE NEXT DOCUMENT: it is 4 sheets long, longer than one model call holds. "
        "It was read in 2 parts; the sheets named below were not read. The facts taken from "
        "the sheets read are among this section's facts. Below are the passages chosen for "
        "this section, in sheet order, each headed by its sheets. Not read: sheet Q1 (rows "
        "after 200 of sheet Q1 were not stored).")
    one = _note(_parts(pages_total=1, chars=400_000, parts=3, page_unit="sheet",
                       status="complete"))
    assert one.startswith("NOTE ON THE NEXT DOCUMENT: it is 1 sheet long, ")


def test_a_document_with_no_pages_is_counted_in_characters_and_passages():
    complete = _note(_parts(pages_total=None, chars=450_000, parts=3, status="complete"))
    assert ("it is 450,000 characters long, longer than one model call holds. It was read "
            "in full, in 3 parts,") in complete
    assert complete.endswith("Passages not shown were read, not skipped.")
    partial = _note(_parts(pages_total=None, chars=450_000, parts=3, status="partial",
                           unread="passages 13–15 (the model could not read this part)"))
    assert ("It was read in 3 parts; the passages named below were not read. The facts "
            "taken from the passages read are among this section's facts.") in partial
    assert partial.endswith("Not read: passages 13–15 (the model could not read this part).")
    assert "read in full" not in partial and "not skipped" not in partial


def test_passages_only_of_a_workbook_name_sheets():
    pages = _note({"mode": "passages", "pages_total": 300, "chars": 900_000, "parts": 0,
                   "unread": "pp. 1–3, 5–9"})
    assert pages == (
        "NOTE ON THE NEXT DOCUMENT: it is longer than one model call holds and was not read "
        "in full for this call. Only the passages below were sent. Not read: pp. 1–3, 5–9. "
        "Where this matters, say that these pages were not read.")
    sheets = _note({"mode": "passages", "pages_total": 6, "chars": 90_000, "parts": 0,
                    "unread": "sheets Q1, Q2", "page_unit": "sheet"})
    assert sheets.endswith("Not read: sheets Q1, Q2. Where this matters, say that these "
                           "sheets were not read.")


def test_a_reading_in_one_part_counts_one_part():
    """FX2H-8: "1 part", never "1 parts". A reading of two or more parts keeps
    the words it had, byte for byte."""
    partial = _note(_parts(parts=1, status="partial"))
    assert "It was read in 1 part; some pages were not read." in partial
    assert "1 parts" not in partial
    complete = _note(_parts(parts=1, status="complete"))
    assert "It was read in full, in 1 part, before this call," in complete
    assert "1 parts" not in complete
    sheets = _note(_parts(pages_total=1, chars=400_000, parts=1, page_unit="sheet",
                          status="partial", unread="sheet Q1"))
    assert "It was read in 1 part; the sheets named below were not read." in sheets
    assert _note(_parts()) == COMPLETE
    assert "It was read in 2 parts; some pages were not read." in _note(
        _parts(parts=2, status="partial"))
