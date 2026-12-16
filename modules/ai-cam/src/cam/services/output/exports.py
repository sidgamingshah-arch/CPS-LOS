"""DOCX / PDF exporters for CAM documents (FR-E07/E08).

Both renderers consume the full Cam JSON (as produced by the service, sections
in ``order`` with current head ``content``) and share ``cam.common.markdownish``
for the markdown-subset parsing, so the two formats stay in lockstep.

Watermark rule (FR-E08): while ``status == "draft"`` every export carries
"AI-ASSISTED DRAFT — not for credit decision" (page header + top banner);
finalisation drops it. The auto-generated trailers — ``_gaps``, ``_deviations``
and ``_sources`` — are always rendered.
"""
from __future__ import annotations

import io
import logging
import os
import re

from docx import Document
from docx.shared import Pt, RGBColor
from fpdf import FPDF
from fpdf.enums import XPos, YPos

from cam.common.config import get_settings
from cam.common.db import iso, utcnow
from cam.common.markdownish import (Block, cell_lines, emphasis_spans,
                                    flatten_breaks, parse_blocks, strip_emphasis)

log = logging.getLogger(__name__)
settings = get_settings("output")

WATERMARK = "AI-ASSISTED DRAFT — not for credit decision"
AMBER = (0xB8, 0x86, 0x0B)  # amber-ish / dark goldenrod

GAPS_CODE = "_gaps"
SOURCES_CODE = "_sources"

GAPS_INTRO = "Disclosed data gaps for this generation:"

# THE SOURCES APPENDIX — ADR-0009's closing position, reversed on purpose. That
# ADR left the exports carrying no provenance at all: "whether a committee pack
# should carry an evidence appendix is a format decision for the bank, not a
# default to assume". The bank has now made that decision, so the pack names the
# documents each section was drafted from.
#
# What has NOT changed is the rule underneath it (ADR-0009, and ADR-0026 for
# material from outside the file): never claim a precision the evidence does not
# have. Hence the last sentence here, on the page rather than in an ADR nobody
# in a credit committee reads — "whole document" beside one source and "pp. 4-7"
# beside another is the honest difference between them, not an omission. Since
# D-19 a document is sent whole or read in full in parts, and the passages
# ranked as most relevant are the pages of a long document sent in full beside
# the facts its reading took; each line says which.
SOURCES_INTRO = ("Documents this draft was generated from, by section. Each line says "
                 "whether a document was sent whole or read in parts, which passages "
                 "were sent, and any pages not read. A locator names pages only where "
                 "the evidence pins them, and otherwise passage numbers or the whole "
                 "document.")

# The italic line a trailer opens with, keyed by section code. `_deviations` has
# none: its own first line states what it assessed. One table rather than a branch
# in each renderer, so the DOCX and the PDF cannot end up carrying different ones.
SECTION_INTROS = {GAPS_CODE: GAPS_INTRO, SOURCES_CODE: SOURCES_INTRO}


# A line that is ONE bold span and nothing else: how the pipeline writes the
# section a group of sources belongs to, the same way the gap trailer writes its
# labels.
_GROUP_LABEL = re.compile(r"^\*\*(?P<text>[^*]+)\*\*$")


def _sources_markdown(content: str) -> str:
    """The sources appendix, re-laid-out so both renderers read it as a list.

    Two rewrites, each for a failure seen in the first render of it:

    ONE SOURCE PER LINE. `parse_blocks` joins consecutive lines into a paragraph,
    which is right for prose and ruinous for locators — a section's sources came
    out as "... pp. 4-7, 12 Management Accounts Jun-2025 (ACME_MA_Jun2025.pdf),
    whole document", one line in which no reader can tell which locator belongs
    to which document, which is the only thing the appendix is for. A blank line
    after each non-table line is the whole fix, and it leaves a pipe table
    (whose rows must stay adjacent to parse as a table at all) alone.

    THE SECTION A GROUP NAMES IS A HEADING. The PDF path strips inline emphasis
    (`strip_emphasis` — it writes no runs), so a bold group label printed exactly
    like the documents under it and the appendix read as one flat list of
    unrelated lines. A heading is the one structure both renderers weight and
    space, so the group label becomes one.
    """
    out: list[str] = []
    for raw in content.splitlines():
        line = raw.strip()
        label = _GROUP_LABEL.match(line)
        out.append(f"### {label['text'].strip()}" if label else raw)
        if not line.startswith("|"):
            out.append("")
    return "\n".join(out)


def section_blocks(section: dict) -> list[Block]:
    """The blocks of one section, as EVERY renderer reads them.

    `house.fill` calls this too: a trailer that reads one way in the bank's own
    template and another in ours is the same class of defect as the PDF and the
    DOCX of one memo disagreeing about a covenant.
    """
    content = section.get("content") or ""
    if section.get("section_code") == SOURCES_CODE:
        content = _sources_markdown(content)
    return parse_blocks(content)


def _meta_line(cam: dict) -> str:
    """The provenance line both exporters print under the title.

    It named the template, the status, the export time and the run, and NOT what
    wrote the document. A memo leaves this system as a DOCX or a PDF and is read,
    circulated and signed there — so if the export does not say which model drafted
    it, nothing downstream does. `[model not recorded]` rather than a blank, because
    a missing field reads as "no model was involved".
    """
    # "pending" is the run's own initial value; a run whose only completed job was
    # the rendered policy section never overwrites it, and `.strip()` made it
    # truthy — so the export named a state as a model.
    model = (cam.get("model_identity") or "").strip()
    if model in ("", "pending", "unavailable"):
        model = "[model not recorded]"
    # WHO SIGNED IT, on the document itself. Both live on the row and neither
    # reached the page, so two exports of one case — one signed, one a later
    # draft — carried the same provenance line. The status alone does not say
    # whose signature a committee is reading.
    signed = ""
    if cam.get("finalised_by"):
        at = (cam.get("finalised_at") or "")[:10]
        signed = f" · Signed by: {cam['finalised_by']}" + (f" on {at}" if at else "")
    # WHICH TEXT and WHICH FORMAT (CPS Theme A6): the memo's own version, so two
    # exports of one memo can be told apart by the page alone, and the version of
    # the template it was drafted under. A memo from before either was recorded
    # says so, never a guessed number.
    tv = cam.get("template_version")
    template = f"{cam.get('template_key', '')} v{tv}" if isinstance(tv, int) \
        else f"{cam.get('template_key', '')} [template version not recorded]"
    mv = cam.get("memo_version")
    memo = f" · Memo version: v{mv}" if isinstance(mv, int) else ""
    return (f"Template: {template}{memo} · Status: {cam.get('status', '')}{signed} · "
            f"Generated: {iso(utcnow())} · Run: {cam.get('run_id', '')} · "
            f"Drafted by: {model}")


def _with_part_breaks(sections: list[dict]):
    """Yield ``(part_label_or_None, section)`` — the label is set only on the first
    section of each part, so callers print one part heading per part.

    Part grouping is template configuration (``TemplateSection.part``) rendered
    here, rather than text the model is asked to emit: a part heading must survive
    section regeneration and manual editing, and must not depend on a model
    remembering to write it.
    """
    current = None
    for section in sections:
        part = (section.get("part") or "").strip()
        yield (part if part and part != current else None), section
        current = part


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------

def _docx_runs(paragraph, text: str, *, force_bold: bool = False) -> None:
    for span in emphasis_spans(text):
        run = paragraph.add_run(span.text)
        run.bold = True if force_bold else span.bold
        run.italic = span.italic


def _docx_table(doc, rows: list[list[str]]) -> None:
    cols = max(len(r) for r in rows)
    table = doc.add_table(rows=len(rows), cols=cols)
    table.style = "Table Grid"
    for r_idx, row in enumerate(rows):
        for c_idx in range(cols):
            raw = row[c_idx] if c_idx < len(row) else ""
            cell = table.cell(r_idx, c_idx)
            cell.text = ""
            para = cell.paragraphs[0]
            # An authored `<br>` is a line break, not eight characters of
            # markup: the mandated sign-off grid is written `**RCO**<br>Name:`
            # and went out reading exactly that.
            for i, line in enumerate(cell_lines(raw)):
                if i:
                    para.add_run().add_break()
                run = para.add_run(line)
                if r_idx == 0:
                    run.bold = True  # header row


def _docx_block(doc, block: Block) -> None:
    if block.kind == "heading":
        doc.add_heading(strip_emphasis(block.text), level=min(block.level + 1, 4))
    elif block.kind == "bullets":
        for item in block.items:
            p = doc.add_paragraph(style="List Bullet")
            _docx_runs(p, item)
    elif block.kind == "table":
        _docx_table(doc, block.rows)
    else:  # paragraph
        p = doc.add_paragraph()
        _docx_runs(p, block.text)


def render_docx(cam: dict) -> bytes:
    doc = Document()
    draft = cam.get("status") == "draft"

    if draft:
        # FR-E08: watermark in the page header of every docx section ...
        for docx_section in doc.sections:
            header_p = docx_section.header.paragraphs[0]
            run = header_p.add_run(WATERMARK)
            run.bold = True
            run.font.color.rgb = RGBColor(*AMBER)
        # ... and a bold amber banner at the top of the body.
        banner = doc.add_paragraph()
        run = banner.add_run(WATERMARK)
        run.bold = True
        run.font.size = Pt(12)
        run.font.color.rgb = RGBColor(*AMBER)

    doc.add_heading(cam.get("title", "Credit Assessment Memo"), level=0)
    meta = doc.add_paragraph()
    meta.add_run(_meta_line(cam)).italic = True

    for part, section in _with_part_breaks(cam.get("sections", [])):
        if part:
            doc.add_heading(part, level=1)
        doc.add_heading(section.get("name", section.get("section_code", "")), level=2)
        intro = SECTION_INTROS.get(section.get("section_code"))
        if intro:
            para = doc.add_paragraph()
            para.add_run(intro).italic = True
        for block in section_blocks(section):
            _docx_block(doc, block)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# PDF (fpdf2)
#
# fpdf's built-in fonts are latin-1 only. Writing a credit memo through them
# turned "DSCR ≥ 1.25x" into "DSCR ? 1.25x" and an Arabic obligor name into a
# row of question marks - on the PDF alone, so the DOCX and the PDF of one memo
# disagreed about a covenant, and nothing in the export report or the audit
# trail said a character had been replaced. A Unicode TrueType font is
# registered when one can be found, and then nothing is transliterated at all.
#
# Where no such font is on the machine the transliteration stays - it beats a
# failed export - but every character it still cannot write faithfully is
# COUNTED and reported, so no committee pack leaves with an unnoticed "?" in a
# covenant.
# ---------------------------------------------------------------------------

CORE_FONT = "Helvetica"
UNICODE_FONT = "CamSans"
_STYLES = ("", "B", "I", "BI")

# Tried in order; the first whose regular face exists wins. `pdf_font_path` in
# settings overrides the lot, for a host carrying none of these or a bank that
# wants its own brand font in the pack.
_UNICODE_FONTS: tuple[dict[str, str], ...] = (
    {"": "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
     "B": "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
     "I": "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
     "BI": "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf"},
    {"": "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
     "B": "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
     "I": "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
     "BI": "/usr/share/fonts/truetype/liberation/LiberationSans-BoldItalic.ttf"},
    {"": "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
     "B": "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
     "I": "/usr/share/fonts/truetype/freefont/FreeSansOblique.ttf",
     "BI": "/usr/share/fonts/truetype/freefont/FreeSansBoldOblique.ttf"},
    # Windows and macOS, where a bank's own workstation image is the host
    {"": "C:/Windows/Fonts/arial.ttf", "B": "C:/Windows/Fonts/arialbd.ttf",
     "I": "C:/Windows/Fonts/ariali.ttf", "BI": "C:/Windows/Fonts/arialbi.ttf"},
    {"": "/Library/Fonts/Arial Unicode.ttf"},
    {"": "/System/Library/Fonts/Supplemental/Arial Unicode.ttf"},
)


def unicode_font_faces() -> dict[str, str] | None:
    """The style -> TTF path map for a usable Unicode font, or None.

    A missing face falls back to the regular one rather than being left
    unregistered: fpdf raises on an unregistered style, and a memo rendered
    without italics is a far smaller problem than a memo that cannot be
    exported at all.
    """
    configured = (settings.pdf_font_path or "").strip()
    candidates = ((({"": configured},) + _UNICODE_FONTS) if configured
                  else _UNICODE_FONTS)
    for faces in candidates:
        regular = faces.get("")
        if regular and os.path.isfile(regular):
            return {style: (faces[style] if faces.get(style)
                            and os.path.isfile(faces[style]) else regular)
                    for style in _STYLES}
    return None

_PDF_CHAR_MAP = {
    "₹": "Rs.", "€": "EUR",
    "–": "-", "—": "-", "−": "-",
    "‘": "'", "’": "'", "“": '"', "”": '"',
    "…": "...", " ": " ",
    "•": "\x95",  # bullet -> WinAnsi bullet glyph (renders as • in core fonts)
    # The operators a covenant is written with. Each of these used to reach the
    # committee as a literal "?" while the DOCX of the same memo carried the sign.
    "≥": ">=", "≤": "<=", "≠": "!=", "≈": "~", "±": "+/-",
    "×": "x", "÷": "/", "→": "->", "←": "<-", "⇒": "=>",
    "″": '"', "′": "'", "‑": "-", "‒": "-",
    "°": " deg", "™": "(TM)", "⁄": "/",
}

# Characters THIS render could not write faithfully. Collected by `pdf_text`
# and drained by `render_pdf` into its report, so a substitution reaches the
# export report and the audit detail instead of only the page.
_substitutions: list[str] = []


def pdf_text(text: str) -> str:
    """Prepare text for the PDF.

    With a Unicode font registered this is the identity function - which is the
    whole point of registering one. Without, the latin-1 transliteration
    applies, and anything it still cannot represent is RECORDED rather than
    quietly becoming a question mark.
    """
    if _unicode_ready:
        return text
    for src, dst in _PDF_CHAR_MAP.items():
        text = text.replace(src, dst)
    encoded = text.encode("latin-1", errors="replace").decode("latin-1")
    if "?" in encoded:
        _substitutions.extend(
            original for original, written in zip(text, encoded)
            if written == "?" and original != "?")
    return encoded


# True once a render has registered a Unicode font, which is what tells
# `pdf_text` there is nothing to transliterate. Module-level rather than
# per-instance because `pdf_text` is a free function called from every writer.
_unicode_ready = False


class CamPdf(FPDF):
    def __init__(self, watermark: bool):
        super().__init__(format="A4")
        self.watermark = watermark
        self.set_auto_page_break(auto=True, margin=18)
        global _unicode_ready
        self.family = CORE_FONT
        faces = unicode_font_faces()
        if faces:
            try:
                for style in _STYLES:
                    self.add_font(UNICODE_FONT, style=style, fname=faces[style])
                self.family = UNICODE_FONT
            except Exception:  # pragma: no cover - an unreadable font file
                log.exception("could not register a unicode PDF font; "
                              "falling back to core fonts")
        _unicode_ready = self.family == UNICODE_FONT

    def header(self):  # every page (FR-E08)
        if not self.watermark:
            return
        self.set_font(self.family, "B", 9)
        self.set_text_color(*AMBER)
        self.cell(0, 6, pdf_text(WATERMARK), align="C")
        self.ln(9)
        self.set_text_color(0, 0, 0)

    def footer(self):
        self.set_y(-14)
        self.set_font(self.family, "I", 8)
        self.set_text_color(120, 120, 120)
        self.cell(0, 8, f"Page {self.page_no()}", align="C")
        self.set_text_color(0, 0, 0)


_HEADING_SIZES = {1: 16, 2: 13}  # level >= 3 -> 11


def _pdf_heading(pdf: FPDF, text: str, level: int) -> None:
    pdf.set_font(pdf.family, "B", _HEADING_SIZES.get(level, 11))
    pdf.ln(3)
    pdf.multi_cell(0, 7, pdf_text(strip_emphasis(text)), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.ln(1)
    pdf.set_font(pdf.family, "", 10)


def _pdf_table(pdf: FPDF, rows: list[list[str]]) -> None:
    cols = max(len(r) for r in rows)
    # `flatten_breaks` rather than `strip_emphasis`: fpdf's table cells take a
    # multi-line string, so an authored `<br>` becomes a real break here too
    padded = [[flatten_breaks(r[i]) if i < len(r) else "" for i in range(cols)]
              for r in rows]
    pdf.set_font(pdf.family, "", 9)
    if hasattr(pdf, "table"):  # fpdf2 >= 2.7 table() context manager
        with pdf.table() as table:
            for row in padded:
                table_row = table.row()
                for cell in row:
                    table_row.cell(pdf_text(cell))
    else:  # pragma: no cover - fallback for very old fpdf2
        width = pdf.epw / cols
        for r_idx, row in enumerate(padded):
            pdf.set_font(pdf.family, "B" if r_idx == 0 else "", 9)
            for cell in row:
                pdf.cell(width, 6, pdf_text(cell), border=1)
            pdf.ln(6)
    pdf.ln(2)
    pdf.set_font(pdf.family, "", 10)


def _pdf_block(pdf: FPDF, block: Block) -> None:
    if block.kind == "heading":
        _pdf_heading(pdf, block.text, min(block.level + 1, 4))
    elif block.kind == "bullets":
        pdf.set_font(pdf.family, "", 10)
        for item in block.items:
            pdf.multi_cell(0, 5.5, pdf_text("• " + strip_emphasis(item)),
                           new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(1)
    elif block.kind == "table":
        _pdf_table(pdf, block.rows)
    else:
        pdf.set_font(pdf.family, "", 10)
        pdf.multi_cell(0, 5.5, pdf_text(strip_emphasis(block.text)), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
        pdf.ln(1)


def render_pdf(cam: dict) -> bytes:
    """The PDF bytes. `render_pdf_reported` is the same render with its report."""
    return render_pdf_reported(cam)[0]


def render_pdf_reported(cam: dict) -> tuple[bytes, dict]:
    """The PDF, and what the render could not represent.

    The report is recorded on the export audit event. It is normally empty:
    with a Unicode font registered nothing is substituted at all. It is not
    empty on a host with no such font, and then somebody has to know BEFORE the
    pack is circulated that a covenant now reads ">= 1.25x" (fine) or that an
    obligor's name came out as question marks (not fine).
    """
    _substitutions.clear()
    pdf = CamPdf(watermark=cam.get("status") == "draft")
    pdf.add_page()

    # Title block
    pdf.set_font(pdf.family, "B", 20)
    pdf.multi_cell(0, 10, pdf_text(cam.get("title", "Credit Assessment Memo")),
                   new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_font(pdf.family, "I", 9)
    pdf.set_text_color(90, 90, 90)
    pdf.multi_cell(0, 5, pdf_text(_meta_line(cam)),
                   new_x=XPos.LMARGIN, new_y=YPos.NEXT)
    pdf.set_text_color(0, 0, 0)
    pdf.ln(4)

    for part, section in _with_part_breaks(cam.get("sections", [])):
        if part:
            _pdf_heading(pdf, part, 1)
        _pdf_heading(pdf, section.get("name", section.get("section_code", "")), 2)
        intro = SECTION_INTROS.get(section.get("section_code"))
        if intro:
            pdf.set_font(pdf.family, "I", 10)
            pdf.multi_cell(0, 5.5, pdf_text(intro), new_x=XPos.LMARGIN, new_y=YPos.NEXT)
            pdf.ln(1)
            pdf.set_font(pdf.family, "", 10)
        for block in section_blocks(section):
            _pdf_block(pdf, block)

    # sorted+unique so the report reads as a set of characters, not a tally of
    # every occurrence — "the Arabic name did not render" is the finding
    lost = sorted(set(_substitutions))
    _substitutions.clear()
    return bytes(pdf.output()), {
        "font": pdf.family,
        "unicode": pdf.family == UNICODE_FONT,
        "characters_not_rendered": lost,
        # transliterated FAITHFULLY (>= for ≥) rather than lost: not a defect,
        # but the reason the PDF and the DOCX of one memo can read differently
        "transliterated": not (pdf.family == UNICODE_FONT),
    }
