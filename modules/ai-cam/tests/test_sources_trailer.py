"""The Sources appendix: which documents a section was drafted from, and where
in each of them.

ADR-0009 ended by leaving the exports carrying no provenance at all — "whether a
committee pack should carry an evidence appendix is a format decision for the
bank, not a default to assume". The bank has made that decision, so a third
auto-generated section now travels with every memo beside `_gaps` and
`_deviations`, and this file pins what that section has to do when it leaves the
platform as a DOCX or a PDF.

Three things it must not do, each of them discovered the hard way elsewhere in
this codebase:

  RUN TWO DOCUMENTS TOGETHER. `parse_blocks` joins consecutive lines into one
  paragraph, which is right for prose and ruinous for a list of locators: the
  first render came out as "2. Financial Analysis Audited Financials FY2024
  (ACME_Audited_FY24.pdf), pp. 4-7, 12 Management Accounts Jun-2025 ..., whole
  document", one line in which no reader can tell which locator belongs to which
  document — the only thing the appendix exists to say.

  DISAGREE WITH ITSELF ACROSS FORMATS. The PDF path transliterates through a
  latin-1 map when no Unicode font is on the host (see `test_export_fidelity`),
  and a page RANGE is written with an en dash. Either the font carries it or the
  map turns it into a hyphen; what is not allowed is a committee pack whose PDF
  and DOCX disagree about which pages a figure came off, or a "?" where the range
  was.

  CLAIM A PRECISION THE EVIDENCE DOES NOT HAVE. The locator is rendered upstream
  and printed verbatim here, so "whole document" stays "whole document" — and an
  external source, which under ADR-0026 is context and never evidence, is marked
  as external and given no page at all.
"""
from __future__ import annotations

import io
import uuid

import pytest
from docx import Document
from fastapi.testclient import TestClient
from pypdf import PdfReader

from cam.common.markdownish import parse_blocks
from cam.services.output import exports, house, lifecycle
from cam.services.output import main as output_main
from tests.conftest import make_service_headers, make_user_headers

ANALYST = make_user_headers("analyst1", ["analyst"])
SVC = make_service_headers("orchestration")

# The shape the user approved, as the pipeline writes it: one line per document,
# "label (file)" or "label (external)", then the rendered locator.
TRAILER = ("**2. Financial Analysis**\n"
           "Audited Financials FY2024 (ACME_Audited_FY24.pdf), pp. 4–7, 12\n"
           "Management Accounts Jun-2025 (ACME_MA_Jun2025.pdf), whole document\n"
           "\n"
           "**3. Working Capital**\n"
           "Stock & Debtors Ageing (ACME_Ageing.xlsx), sheet Debtors Ageing\n"
           "Bank Statements FY2025 (ACME_Bank.pdf), chunks 3, 7\n"
           "\n"
           "**4. Industry & Market**\n"
           "Industry Report - Steel (external), whole document\n")

AUDITED_LINE = "Audited Financials FY2024 (ACME_Audited_FY24.pdf), pp. 4–7, 12"
MA_LINE = "Management Accounts Jun-2025 (ACME_MA_Jun2025.pdf), whole document"
EXTERNAL_LINE = "Industry Report - Steel (external), whole document"


@pytest.fixture
def client():
    with TestClient(output_main.app) as c:
        yield c


def _cam(trailer: str) -> dict:
    return {"title": "CAM — Sourcewell Forge Ltd", "status": "final",
            "sections": [
                {"section_code": "2", "name": "Financial Analysis",
                 "content": "Gross leverage closed FY2024 at 2.43x."},
                {"section_code": "_sources", "name": "Sources", "content": trailer}]}


def _docx_paragraphs(blob: bytes) -> list[str]:
    return [p.text for p in Document(io.BytesIO(blob)).paragraphs if p.text.strip()]


def _pdf_lines(cam: dict) -> list[str]:
    """The PDF's text, line by line, with nothing lost in the writing of it."""
    pdf, report = exports.render_pdf_reported(cam)
    assert pdf[:4] == b"%PDF"
    assert report["characters_not_rendered"] == [], report
    text = "\n".join(page.extract_text() or ""
                     for page in PdfReader(io.BytesIO(pdf)).pages)
    return [line.strip() for line in text.splitlines() if line.strip()]


# ---- one document, one line ----------------------------------------------

def test_prose_still_joins_its_lines():
    """The split below is the appendix's own rule, not a change to the parser:
    every other section is prose, where joining wrapped lines is correct."""
    assert len(parse_blocks(TRAILER)) == 3  # three paragraphs, eight lines


def test_the_docx_gives_each_document_its_own_line():
    paragraphs = _docx_paragraphs(exports.render_docx(_cam(TRAILER)))
    assert AUDITED_LINE in paragraphs
    assert MA_LINE in paragraphs
    assert "2. Financial Analysis" in paragraphs, "the section it belongs to"
    # the failure this guards: two locators and two documents on one line
    assert not any("pp. 4" in p and "whole document" in p for p in paragraphs)


def test_the_section_a_group_names_is_a_heading_in_both_formats():
    """The PDF writes no emphasis runs at all (`strip_emphasis`), so a bold group
    label printed exactly like the documents under it and the appendix read as a
    flat list of lines with no way to see which section a source belonged to."""
    docx = Document(io.BytesIO(exports.render_docx(_cam(TRAILER))))
    label = next(p for p in docx.paragraphs if p.text == "2. Financial Analysis")
    assert label.style.name.startswith("Heading"), label.style.name
    assert "2. Financial Analysis" in _pdf_lines(_cam(TRAILER))


def test_the_pdf_gives_each_document_its_own_line():
    lines = _pdf_lines(_cam(TRAILER))
    assert MA_LINE in lines
    assert not any("pp. 4" in line and "whole document" in line for line in lines)
    # and the group heading is not glued to the first document under it
    assert "2. Financial Analysis" in lines


def test_the_banks_own_template_reads_the_appendix_the_same_way():
    """`house.fill` renders through the same `section_blocks`. A trailer that
    reads one way in the bank's template and another in ours is the defect
    `test_export_fidelity` exists for, one format further along."""
    out, report = house.fill(_template(), {"sections": [
        {"section_code": "2", "name": "Financial Analysis", "content": "Prose."},
        {"section_code": "_sources", "name": "Sources", "content": TRAILER}]})
    paragraphs = _docx_paragraphs(out)
    assert AUDITED_LINE in paragraphs and MA_LINE in paragraphs
    assert report.as_dict()["clean"] is True


# ---- a page range survives both renderings --------------------------------

def test_a_page_range_renders_as_a_range_in_both_formats():
    """An en dash, because "pp. 4–7" is a range and not a hyphenated compound."""
    assert AUDITED_LINE in _docx_paragraphs(exports.render_docx(_cam(TRAILER)))
    lines = _pdf_lines(_cam(TRAILER))
    # which dash the PDF carries is the host font's business (the test below);
    # that it names pages 4 to 7 is not
    assert AUDITED_LINE in lines or AUDITED_LINE.replace("–", "-") in lines, lines


def test_every_locator_kind_reaches_both_formats():
    """Pages, a workbook's sheet, retrieved passages, the whole document — what
    `locators.describe` can render, printed as rendered. Saying WHICH precision
    is behind each source is the appendix's entire job, so a kind that silently
    did not survive the export would put the pack back to implying one."""
    docx = _docx_paragraphs(exports.render_docx(_cam(TRAILER)))
    pdf = [line.replace("–", "-") for line in _pdf_lines(_cam(TRAILER))]
    for locator in ("pp. 4–7, 12", "sheet Debtors Ageing", "chunks 3, 7",
                    "whole document"):
        assert any(line.endswith(locator) for line in docx), locator
        assert any(line.endswith(locator.replace("–", "-")) for line in pdf), locator


def test_a_page_range_survives_a_host_with_no_unicode_font(monkeypatch):
    """On such a host the PDF transliterates (`test_export_fidelity` covers why
    that is allowed to happen at all). The range must come out as "pp. 4-7" —
    the same pages, faithfully — and never as a "?" in a committee pack."""
    monkeypatch.setattr(exports, "_UNICODE_FONTS", ())
    monkeypatch.setattr(exports.settings, "pdf_font_path", "")
    lines = _pdf_lines(_cam(TRAILER))
    assert "Audited Financials FY2024 (ACME_Audited_FY24.pdf), pp. 4-7, 12" in lines
    assert not any("?" in line for line in lines), lines
    # the DOCX of the same memo keeps the dash itself: the two still name the
    # same pages, which is the only thing that has to hold across formats
    assert AUDITED_LINE in _docx_paragraphs(exports.render_docx(_cam(TRAILER)))


# ---- what the appendix refuses to overstate -------------------------------

def test_an_external_source_is_marked_and_carries_no_page():
    """ADR-0026: material from outside the bank's file is context, never
    evidence. It arrives through no intake, so there is no page map to pin it and
    its locator is the whole document — and the line says so, to a committee that
    will never open the evidence panel."""
    for line in (next(p for p in _docx_paragraphs(exports.render_docx(_cam(TRAILER)))
                      if p.startswith("Industry Report")),
                 next(ln for ln in _pdf_lines(_cam(TRAILER))
                      if ln.startswith("Industry Report"))):
        assert line == EXTERNAL_LINE
        assert "pp." not in line and "chunk" not in line


def test_a_section_with_no_sources_is_named_with_nothing_under_it():
    """A section whose documents all read empty cites none of them — the record
    will not claim a file the memo demonstrably could not read. Its heading still
    prints, and nothing drifts up under it from the group below: the appendix
    saying nothing about a section and saying the section rested on nothing are
    different claims, and only the second one is true."""
    trailer = ("**2. Financial Analysis**\n"
               "Audited Financials FY2024 (ACME_Audited_FY24.pdf), p. 4\n"
               "\n"
               "**3. Working Capital**\n"
               "\n"
               "**4. Industry & Market**\n"
               "Industry Report - Steel (external), whole document\n")
    for lines in (_docx_paragraphs(exports.render_docx(_cam(trailer))),
                  _pdf_lines(_cam(trailer))):
        assert "3. Working Capital" in lines
        assert lines[lines.index("3. Working Capital") + 1] == "4. Industry & Market"


def test_an_appendix_with_no_sources_still_says_what_it_is():
    """A memo drafted from nothing readable still carries the section. A bare
    heading reads as a rendering failure, so the intro — which is also where the
    pack states that a locator is only as precise as the evidence — is printed
    whether or not anything follows it."""
    docx = Document(io.BytesIO(exports.render_docx(_cam(""))))
    intro = next(p for p in docx.paragraphs if p.text == exports.SOURCES_INTRO)
    assert intro.runs[0].italic is True, "the trailers' intros are italic"
    assert "Sources" in [p.text for p in docx.paragraphs]
    # rejoined: the PDF wraps the intro at the page width, as it does any prose
    assert exports.SOURCES_INTRO in " ".join(_pdf_lines(_cam("")))


def test_the_intro_does_not_promise_pages_for_everything():
    """The appendix says WHICH precision each source has, per source. Promising
    pages in the intro and printing "whole document" underneath it is the one
    reading a credit file cannot use."""
    assert "only where the evidence pins them" in exports.SOURCES_INTRO
    assert "whole document" in exports.SOURCES_INTRO


# ---- the third auto-generated section, treated as the first two are -------

def test_the_appendix_is_auto_generated_wherever_that_is_enumerated():
    """`_sources` is produced and attributed by the pipeline, exactly as `_gaps`
    and `_deviations` are. Each of these enumerations is a separate copy of that
    fact, and a copy that was missed is how the appendix arrives editable, or
    counted in an edit rate, or reported as a heading the bank's template lacks."""
    assert "_sources" in lifecycle.AUTO_SECTION_CODES
    assert "_sources" in house.PLATFORM_SECTIONS
    assert "_sources" in exports.SECTION_INTROS


@pytest.mark.parametrize("code", sorted(output_main.GENERATED_SECTION_CODES))
def test_a_generated_section_is_refused_by_every_edit_path(client, code):
    """Parametrised over the service's OWN set rather than over the codes it
    holds today — the property is "a section the pipeline writes is never hand
    edited", and a trailer added later must inherit it rather than need its own
    test (the guard in ADR-0026 is pinned the same way)."""
    cam = _make_cam(client)
    section = next(s for s in cam["sections"] if s["section_code"] == code)
    base = f"/api/cams/{cam['id']}/sections/{section['id']}"

    edit = client.put(base, json={"content": "sneaky", "base_version_no": 1},
                      headers=ANALYST)
    assert edit.status_code == 422, edit.text
    assert "never editable" in edit.json()["error"]["message"]

    restore = client.post(f"{base}/versions/1/restore", headers=ANALYST)
    assert restore.status_code == 422, restore.text

    chat = client.post(f"/api/cams/{cam['id']}/chat",
                       json={"scope": "section", "section_id": section["id"],
                             "message": "tighten this"}, headers=ANALYST)
    assert chat.status_code == 422, chat.text


def test_the_appendix_is_not_part_of_any_edit_rate():
    """No edit path accepts it, so counting it as "machine-written and never
    touched" dilutes every denominator with a section no human was permitted to
    write."""
    from datetime import datetime
    t = datetime(2026, 3, 2, 9, 0, 0)
    out = lifecycle.summarise(
        cams=[{"id": "c1", "case_id": "ca1", "run_id": "r1", "status": "final",
               "created_by": "analyst1", "created_at": t, "finalised_by": "reviewer1",
               "finalised_at": t, "model_identity": "m1"}],
        sections=[{"cam_id": "c1", "id": "s1", "section_code": "p1_credit_summary",
                   "fixed_format": False, "current_version_no": 1, "updated_at": t},
                  {"cam_id": "c1", "id": "s2", "section_code": "_sources",
                   "fixed_format": True, "current_version_no": 1, "updated_at": t}],
        versions=[{"section_id": "s1", "version_no": 1, "source": "generated",
                   "created_by": "svc", "created_at": t},
                  {"section_id": "s2", "version_no": 1, "source": "generated",
                   "created_by": "svc", "created_at": t}],
        suggestions=[], scope="all")
    (row,) = out["cams"]
    assert row["editable_sections"] == 1, "_sources is not editable"
    kinds = {r["section_code"]: r["kind"] for r in out["by_section_code"]}
    assert kinds["_sources"] == "auto"
    assert any("_sources" in caveat for caveat in out["caveats"])


def test_a_bank_template_declaring_no_sources_heading_is_still_clean():
    """No bank's CAM format has a Sources heading, so its absence is expected:
    the appendix is appended under a heading of its own and `clean` stays true.
    A NUMBERED section missing from the template still fails `clean` — that one
    means the template and the published format disagree."""
    _out, report = house.fill(_template(), {"sections": [
        {"section_code": "2", "name": "Financial Analysis", "content": "Prose."},
        {"section_code": "_sources", "name": "Sources", "content": TRAILER}]})
    wire = report.as_dict()
    assert wire["clean"] is True
    assert wire["sections_without_heading"] == []
    assert "_sources" in report.sections_appended


# ---- fixtures -------------------------------------------------------------

def _template() -> bytes:
    """A bank template that declares the memo's own sections and nothing else."""
    doc = Document()
    doc.add_heading("2. Financial Analysis", level=1)
    doc.add_paragraph("")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _make_cam(client) -> dict:
    body = {
        "case_id": str(uuid.uuid4()), "run_id": str(uuid.uuid4()),
        "title": "CAM — Sourcewell Forge Ltd", "template_key": "ca-full-review",
        "created_by": "analyst1",
        "sections": [
            {"section_code": "2", "name": "Financial Analysis", "order": 1,
             "content": "Gross leverage closed FY2024 at 2.43x.",
             "fixed_format": False, "generated": True},
            {"section_code": "_deviations", "name": "Policy & RAC Deviations",
             "order": 97, "content": "None identified.", "fixed_format": True,
             "generated": True},
            {"section_code": "_gaps", "name": "Data Gaps & Disclosures", "order": 98,
             "content": "- Missing: sanction letter", "fixed_format": True,
             "generated": True},
            {"section_code": "_sources", "name": "Sources", "order": 99,
             "content": TRAILER, "fixed_format": True, "generated": True},
        ],
    }
    resp = client.post("/api/cams", json=body, headers=SVC)
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_the_appendix_reaches_a_memo_at_all():
    """The renderer, the record and the appendix existed separately and nothing
    joined them: `_maybe_finalize` appended `_deviations` and `_gaps` and there
    was no `build_sources_trailer`, so every piece of this feature passed its own
    tests while no memo ever carried a Sources section. A test per layer cannot
    see a missing layer, so this one asserts the join.
    """
    from cam.services.orchestration import worker as orch_worker
    assert hasattr(orch_worker, "build_sources_trailer")
    import inspect
    finalize = inspect.getsource(orch_worker._maybe_finalize)
    assert '"_sources"' in finalize and "build_sources_trailer(" in finalize


def test_every_generated_code_has_an_uneditable_reason():
    """The three edit paths raise ApiError.validation(_UNEDITABLE_REASON[code]),
    so a generated code missing from that table is a KeyError at request time
    rather than the refusal it should be. Pinned over the whole tuple, because a
    copy that was missed is exactly how the appendix arrives editable.
    """
    from cam.services.output import main as output_main
    for code in output_main.GENERATED_SECTION_CODES:
        assert code in output_main._UNEDITABLE_REASON, code
        assert "never editable" in output_main._UNEDITABLE_REASON[code]


def test_the_sources_appendix_is_a_generated_section_everywhere():
    """Five independent copies of "which sections are generated" exist across
    the services. The appendix has to be in all of them: the one it was missing
    from left it editable through the API while every other layer refused it.
    """
    from cam.services.output import main as output_main, lifecycle, house
    from cam.services.output import exports
    from cam.services.orchestration import promptdemand
    assert "_sources" in output_main.GENERATED_SECTION_CODES
    assert "_sources" in lifecycle.AUTO_SECTION_CODES
    assert "_sources" in house.PLATFORM_SECTIONS
    assert "_sources" in exports.SECTION_INTROS
    assert "_sources" in promptdemand.AUTO_SECTION_CODES
