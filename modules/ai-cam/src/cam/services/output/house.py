"""Populate the bank's OWN CAM template with a finalised memo's content.

`render_docx` builds a document from scratch, so the memo's content was right and
its presentation was ours: python-docx defaults, no cover page, no house font, no
logo, a generic table style. A bank has a CAM template. This puts the content into
it.

**This is a formatter, not an agent, and the reason is governance rather than
cost.** The exported document has to be the same artefact that was reviewed,
finalised and audited: section versions are stored, finalisation is an audited
event, the hash chain records it. A model that re-flowed or rewrote content at
export time would hand the credit committee a document that differs from the one
that was approved, with nothing in the trail saying so. So export is a PURE
FUNCTION of stored content plus the template — every block that goes in comes out
of `SectionVersion`, unchanged.

There is nothing for a model to decide HERE, either. Sections already carry
`section_code` and `name`; the content is already written and already structurally
verified. Placement is a lookup — of a mapping resolved once, when the template
was uploaded, and stored on the template row (ADR-0032).

That mapping is where meaning is read, and it is read exactly once. Reduced-text
matching cannot see that "Obligor Background & Group Structure" is where a
bank keeps its Borrower Profile, so a model chooses from the template's OWN
headings for whatever text matching could not place, and an administrator
corrects it. None of that happens in this module and none of it happens at
export: `match` consults the stored answer and calls nothing. So the guarantee
above holds — two exports of one finalised memo cannot place content
differently, because no decision is taken during an export.

HOW A TEMPLATE IS READ
    Headings, with pre-drawn tables. Each section's heading in the template is the
    anchor for that section's content. A table already drawn under that heading is
    POPULATED IN PLACE, cell by cell, keyed on its row labels and column headers —
    not on position — so the bank's own borders, banding, widths and fonts survive
    exactly. Where the memo has more tables than the template drew, the extra ones
    are appended using the template's own table style; where it has more ROWS than
    a pre-drawn table has, the extra rows are appended as clones of that table's
    last row, so they carry its cell borders, shading and widths.

WHAT IS NEVER SILENT
    A heading the template lacks, a pre-drawn table the memo had nothing for, a
    table matched positionally because no label lined up, a row appended, a column
    the template had nowhere to put: each is counted and named in the report, and
    `clean` is false for the ones where content went missing or a figure may have
    landed in the wrong cell. A formatter that quietly drops a mandated row is
    worse than one that fails, because the gap arrives in a credit committee pack
    instead of a log.
"""
from __future__ import annotations

import copy
import io
import re
from dataclasses import dataclass, field

from docx import Document
from docx.shared import Pt, RGBColor
from docx.table import Table
from docx.text.paragraph import Paragraph

from cam.common.markdownish import Block, cell_lines, emphasis_spans, strip_emphasis

from . import headingmap
from .exports import AMBER, WATERMARK, section_blocks
from cam.common.structure import _norm

# Leading numbering a template puts on a heading that the section name does not
# carry: "2. Group Credit Appetite", "5. B. Relationship Economics", "PART II:".
#
# A bare letter must be FOLLOWED by '.' or ')' to count as numbering. The first
# version allowed a lone letter and, because the text is lower-cased first, ate
# the initial of every heading that had no numbering at all — "Group Credit
# Appetite" reduced to "roup credit appetite" and matched nothing.
_LEADING_NUMBER = re.compile(
    r"^(?:\s*(?:part\s+[ivxlc]+|section)\b[\s:.\-–—]*)?"      # PART II: / Section
    # a NUMBER may be followed by '.' / ')' or just whitespace ("3.2 Working
    # Capital" is as common as "3.2. Working Capital"); a bare LETTER must have the
    # separator, or a heading with no numbering loses its initial
    r"(?:\s*(?:\d+(?:\.\d+)*[.)]?\s+|\d+(?:\.\d+)*[.)]\s*|[a-z][.)]\s*))*"
    r"[\s:.\-–—]*", re.I)


# Sections the platform generates rather than the format declaring them: the
# data-gap trailer, the policy & RAC deviations and the sources appendix. No bank
# template has a heading for any of them, so their absence is expected and must not
# make `clean` false — but they are exactly the sections a credit committee has to
# see, so they are appended with a heading of their own rather than dropped.
PLATFORM_SECTIONS = frozenset({"_gaps", "_deviations", "_sources"})


def _match_key(text: str) -> str:
    """A heading reduced to what identifies it, so a template's numbering and
    punctuation do not stop it matching the section it names."""
    plain = _norm(text or "").lower()
    plain = _LEADING_NUMBER.sub("", plain, count=1)
    return re.sub(r"[^a-z0-9]+", " ", plain).strip()


def _spelling_key(text: str) -> str:
    """`_match_key` with en-GB/en-US spelling folded together.

    Used for COLUMN headers only, and only after an exact key has failed. The
    shipped configuration is the reason: the house style mandates UK English
    ("Utilisation") and a transcribed format carries "Utilization", and a bank's
    own template will differ from both. Two spellings of one column must not be
    two different columns — before this, the mismatch fell through to a
    positional write and put the exposure figure under the limits header.
    """
    key = _match_key(text)
    key = re.sub(r"is(ation|ations|e|es|ed|ing)\b", r"iz\1", key)
    return re.sub(r"\bisz", "is", key)


#: The reducer, publicly. `headingmap` takes it as an argument rather than
#: importing it — house imports headingmap, so the other direction would be a
#: cycle — and a caller resolving a mapping needs the SAME reduction the
#: formatter will use, or the two disagree about what a heading is.
#:
#: Deliberately NOT `_spelling_key`: that fold is for COLUMN headers inside a
#: table, where two spellings of one column must not be two columns. A stored
#: SECTION mapping is a decision a person reviewed and the template's own
#: heading text is what it was made against, so widening it here would make a
#: reviewed mapping resolve to a heading nobody approved.
match_key = _match_key



@dataclass
class Report:
    """What the formatter did, and everything it could not do.

    Returned to the caller and recorded on the audit event, because "which
    template produced this document, and did anything fall on the floor" is an
    audit question about a document a committee will act on.
    """
    template_sha256: str = ""
    sections_placed: list[str] = field(default_factory=list)
    # a section the memo has and the template has no heading for. Its content
    # would be LOST, so the caller decides what to do — this module never drops it
    # silently and never invents a home for it.
    sections_without_heading: list[str] = field(default_factory=list)
    # headings the template carries that no section claimed. Usually a cover page
    # or an appendix, sometimes a section the bank renamed.
    headings_unclaimed: list[str] = field(default_factory=list)
    tables_populated_by_label: int = 0
    # the fallback, counted separately: the labels did not line up so the cells
    # were filled positionally. Correct far less often, so it must be visible.
    tables_populated_by_position: int = 0
    tables_appended: int = 0
    # a pre-drawn table the memo produced nothing for. An empty mandated grid in a
    # committee pack is exactly the failure this whole report exists to surface.
    tables_left_empty: list[str] = field(default_factory=list)
    # a row or column the template draws that the memo's table did not carry
    cells_unmatched: list[str] = field(default_factory=list)
    # a column the memo carries whose header matched no header in the template's
    # table, while the template had a cell at that position. The figure is NOT
    # written: writing it positionally is how a mandated number ends up under the
    # wrong heading, and that is worse than an entry in a report somebody reads.
    columns_unmatched: list[str] = field(default_factory=list)
    rows_added: list[str] = field(default_factory=list)
    sections_appended: list[str] = field(default_factory=list)
    # Sections whose anchor a MODEL proposed, at upload, rather than text
    # matching. Named on the report and therefore on the export's audit event,
    # because "a model decided this content goes under this heading" is a fact
    # about a document a committee acts on, and it should not have to be
    # reconstructed from the template row (ADR-0032).
    sections_placed_by_model: list[str] = field(default_factory=list)
    # The mapping stored on the template was consulted rather than recomputed.
    # False for a template uploaded before mappings existed, which falls back to
    # the deterministic ladder and behaves exactly as it always did.
    used_stored_mapping: bool = False

    def as_dict(self) -> dict:
        return {
            "template_sha256": self.template_sha256,
            "sections_placed": len(self.sections_placed),
            "sections_without_heading": self.sections_without_heading,
            "headings_unclaimed": self.headings_unclaimed,
            "tables_populated_by_label": self.tables_populated_by_label,
            "tables_populated_by_position": self.tables_populated_by_position,
            "tables_appended": self.tables_appended,
            "tables_left_empty": self.tables_left_empty,
            "cells_unmatched": self.cells_unmatched[:40],
            "columns_unmatched": self.columns_unmatched[:40],
            "rows_added": self.rows_added[:40],
            "sections_appended": self.sections_appended,
            "sections_placed_by_model": self.sections_placed_by_model,
            "used_stored_mapping": self.used_stored_mapping,
            # `clean` means nothing needs a human's eye. cells_unmatched and
            # columns_unmatched are in it because they are the entries that mean
            # CONTENT WAS DROPPED — a figure the memo produced that the export
            # does not carry. rows_added is not: a row the template did not draw
            # is cloned in AT THE MEMO'S OWN POSITION, so it keeps both its
            # content and its order (it used to be appended at the bottom, which
            # printed a mandated `Grand Total` under the `Sub-Total` it totals).
            # headings_unclaimed is not either: a template heading no section
            # claimed is usually the bank's own — approvals, signatures, a cover
            # page. And neither is sections_placed_by_model: a section the AI
            # mapping placed is placed, and the mapping it used was reviewed
            # before it was stored (ADR-0032).
            # sections_appended is NOT here: the trailers land there on every
            # export and failing on them would make `clean` always false.
            "clean": not (self.sections_without_heading or self.tables_left_empty
                          or self.tables_populated_by_position
                          or self.cells_unmatched
                          or self.columns_unmatched),
        }


# --------------------------------------------------------------- reading a docx
def _body_items(doc) -> list[Paragraph | Table]:
    """Paragraphs and tables in DOCUMENT order.

    `doc.paragraphs` and `doc.tables` are two flat lists, so neither tells you
    which table sits under which heading. Walking the body element does.
    """
    out: list[Paragraph | Table] = []
    for el in doc.element.body.iterchildren():
        tag = el.tag.split("}")[-1]
        if tag == "p":
            out.append(Paragraph(el, doc))
        elif tag == "tbl":
            out.append(Table(el, doc))
    return out


def _is_heading(item) -> bool:
    """A heading by STYLE, or a short fully-bold line.

    The bold fallback is there because real templates do it: a house style with
    "Heading 2" applied is the common case, but a bold Normal paragraph used as a
    heading is common enough that refusing to see it would fail templates that are
    perfectly usable.
    """
    if not isinstance(item, Paragraph):
        return False
    name = (item.style.name or "") if item.style is not None else ""
    if name.startswith("Heading") or name in ("Title", "Subtitle"):
        return True
    text = (item.text or "").strip()
    if not text or len(text) > 120:
        return False
    runs = [r for r in item.runs if (r.text or "").strip()]
    return bool(runs) and all(r.bold for r in runs)


#: Styles that name the DOCUMENT rather than a section of it. `_is_heading`
#: counts them, because for reading structure they are headings — but nothing in
#: a memo belongs "under the title", so they are not section anchors.
TITLE_STYLES = ("Title", "Subtitle")


def headings(template: bytes) -> list[str]:
    """Every heading the template carries, in order. Used by the upload check."""
    doc = Document(io.BytesIO(template))
    return [item.text.strip() for item in _body_items(doc) if _is_heading(item)]


def section_headings(template: bytes) -> list[str]:
    """The headings that can ANCHOR a section — the title is not one of them.

    `headings` reports the whole structure, including the cover title, and that
    is right for showing an administrator what the formatter can see. It is
    wrong as the set a mapping chooses from: "CREDIT APPLICATION — FULL REVIEW"
    is the name of the document, and a section placed under it would be written
    above the first real heading.

    Found by offering the title to a model and watching it taken: the word
    overlap between a document title and a section about the credit application
    is high, and nothing in the candidate set said the title was different in
    kind. A closed set is only as safe as what is put in it.
    """
    doc = Document(io.BytesIO(template))
    out = []
    for item in _body_items(doc):
        if not _is_heading(item):
            continue
        name = (item.style.name or "") if item.style is not None else ""
        if name in TITLE_STYLES:
            continue
        out.append(item.text.strip())
    return out


def match(template: bytes, sections: list[dict], *,
          stored: dict | None = None,
          by_model: list[str] | None = None) -> tuple[dict[str, str], Report]:
    """section_code -> the template heading that anchors it.

    Two sources, in this order.

    THE MAPPING STORED ON THE TEMPLATE, if there is one. It was resolved once
    when the template was uploaded — where text matching was enough, by text;
    where it was not, by a model choosing from this template's own headings; and
    corrected by an administrator wherever they disagreed (ADR-0032). Consulted
    rather than recomputed, so an export is a pure function of stored content,
    the template, and a decision that was already made and reviewed. No model is
    consulted here, which is what keeps the opening claim of this module true.

    THE DETERMINISTIC LADDER for anything the stored mapping does not cover, and
    for every template uploaded before mappings existed — so an older template
    behaves exactly as it always did. Exact on the reduced key, then containment
    in either direction, ambiguity refused rather than guessed.

    A stored heading this template does not carry is IGNORED and the section
    falls back to the ladder. That should be impossible — the mapping lives on
    the same row as the bytes — and if it ever happens, honouring it would
    anchor content to a heading that is not there.
    """
    found = headings(template)
    present = set(found)
    report = Report()
    mapping: dict[str, str] = {}
    from_model = set(by_model or [])
    covered: set[str] = set()

    if stored:
        report.used_stored_mapping = True
        claimed: set[str] = set()
        for section in sections:
            code = section.get("section_code") or ""
            if not code or code not in stored:
                continue
            heading = stored[code]
            if not heading:
                # A DELIBERATE unmapping — an administrator saying this template
                # has no home for the section. An ANSWER, so the ladder is not
                # asked again; re-guessing it would make the surface argue back
                # on every export.
                covered.add(code)
                continue
            if heading not in present or heading in claimed:
                # The mapping has an opinion and it is not usable — the heading
                # is not in this document, or another section took it first. NOT
                # covered: an unusable answer is not an answer, and the section
                # goes to the ladder rather than losing its anchor entirely.
                continue
            covered.add(code)
            claimed.add(heading)
            mapping[code] = heading
            if code in from_model:
                report.sections_placed_by_model.append(code)

    rest = [s for s in sections
            if (s.get("section_code") or "") and (s.get("section_code") or "") not in covered]
    if rest:
        free = [h for h in found if h not in set(mapping.values())]
        ladder = headingmap.deterministic(rest, free, key=_match_key)
        mapping.update(ladder.mapping)

    for section in sections:
        code = section.get("section_code") or ""
        if code and code not in mapping and code not in PLATFORM_SECTIONS:
            # Appended at the end either way (see `fill`) — but a NUMBERED section
            # missing from the template means the template and the published format
            # disagree, which someone should fix, so only that fails `clean`.
            report.sections_without_heading.append(code)

    report.headings_unclaimed = [t for t in found if t not in set(mapping.values())]
    return mapping, report


# -------------------------------------------------------------- writing a docx
def _set_cell(cell, text: str) -> None:
    """Write a value KEEPING the template's cell formatting, and its line breaks.

    `cell.text = x` replaces the cell's paragraph and takes its style, alignment
    and run formatting with it — which is how a populated table stops looking like
    the bank's table. Reusing the existing paragraph and its first run keeps the
    font, size and alignment the template chose.
    """
    para = cell.paragraphs[0] if cell.paragraphs else cell.add_paragraph()
    lines = cell_lines(text)
    runs = para.runs
    if runs:
        runs[0].text = lines[0]
        for extra in runs[1:]:
            extra.text = ""
    else:
        para.add_run(lines[0])
    # Any further authored lines are appended as real breaks on the SAME
    # paragraph, so the cell keeps the template's style and alignment — the
    # whole reason this function exists rather than assigning `cell.text`.
    for line in lines[1:]:
        para.add_run().add_break()
        para.add_run(line)


def _lead_key(text: str) -> str:
    """The key of a cell's FIRST line.

    A cell can legitimately hold more than one line — the mandated sign-off grid
    is authored `**RCO**<br>Name:` — and a cell's LABEL is its first line. Whole
    -cell reduction turned that into "rco br name", which matched none of a
    template's "RCO" row labels, so the grid fell through to the whole-table
    positional fallback and the export was reported unclean for a reason that
    had nothing to do with the bank's template.
    """
    return _match_key(cell_lines(text)[0])


def _labels(table: Table) -> tuple[list[str], list[str], list[str]]:
    """(column headers, row labels, row labels reduced to their first line) as
    the template draws them."""
    if not table.rows:
        return [], [], []
    header = [_match_key(c.text) for c in table.rows[0].cells]
    rows = [_match_key(r.cells[0].text) if r.cells else "" for r in table.rows]
    leads = [_lead_key(r.cells[0].text) if r.cells else "" for r in table.rows]
    return header, rows, leads


class Columns:
    """The template's header row, and how a memo's column header finds its place
    in it: exact key first, then the same key with en-GB/en-US spelling folded.
    Every lookup is by label — `labelled` exists so the caller can tell a header
    that DISAGREES from a header cell that is simply blank."""

    def __init__(self, header: list[str]):
        self._header = header
        self._exact = {key: i for i, key in enumerate(header) if key}
        # first spelling wins, so a template carrying both variants keeps the
        # exact match for whichever it spells the same way as the memo
        self._folded: dict[str, int] = {}
        for i, key in enumerate(header):
            if key:
                self._folded.setdefault(_spelling_key(key), i)

    def column_for(self, key: str, _j: int) -> int | None:
        if not key:
            return None
        hit = self._exact.get(key)
        if hit is not None:
            return hit
        return self._folded.get(_spelling_key(key))

    def labelled(self, j: int) -> bool:
        return j < len(self._header) and bool(self._header[j])

    def header_list(self) -> str:
        return ", ".join(f"'{k}'" for k in self._header if k) or "(no labelled columns)"


def _write_row(table: Table, r: int, src_row: list[str], src_header: list[str],
               cols: "Columns", where: str, report: Report, *,
               label_cell: bool = False) -> int:
    """Write one generated row into row `r` of a pre-drawn table, column by column,
    keyed on the header. Returns how many cells were written.

    There is no positional default. A header the template does not carry used to
    fall back to the memo's own column index, so a bank writing "Utilisation"
    where the memo says "Utilization" got the obligor's exposure printed under
    "Existing Approved Total Limits" and a `clean` report with it. Position is
    now used only where the template's header cell is genuinely blank, which is
    the one case where there is no label to key on.
    """
    written = 0
    start = 0 if label_cell else 1
    row_width = len(table.rows[r].cells)
    for j, value in enumerate(src_row[start:], start=start):
        key = src_header[j] if j < len(src_header) else ""
        c = cols.column_for(key, j)
        if c is None and j < row_width and not cols.labelled(j):
            c = j                       # unlabelled template column: nothing to key on
        if c is None or c >= row_width:
            if j < row_width and key:
                # The template has a cell here and its header says something else.
                # The figure is dropped rather than guessed at, and `clean` fails.
                report.columns_unmatched.append(
                    f"{where}: column '{key}' matched none of {cols.header_list()}")
            else:
                # A column the template has no place for at all. Unlike a row, this
                # cannot be appended: adding a column redistributes every width in
                # the bank's table. Reported as dropped content, which fails `clean`.
                report.cells_unmatched.append(f"{where}: column '{key or j}'")
            continue
        _set_cell(table.rows[r].cells[c], strip_emphasis(value))
        written += 1
    return written


def _clone_row(table: Table, before: int | None = None) -> int:
    """Add a row to a pre-drawn table by CLONING one of its rows, and return the
    new index. `before` inserts above that row; the default appends.

    The memo can legitimately produce a mandated row the template did not draw —
    one more borrower in a per-entity table, a `Sub-Total` the bank left out. The
    first version of this dropped such a row and reported it, which is data loss
    into a credit committee pack: the report is read by whoever exported, and the
    missing line is read by the committee.

    Cloning rather than `add_row()` because the clone carries the row's own cell
    borders, shading, widths and fonts, so an appended row looks like the ones
    above it instead of like a python-docx default.
    """
    if len(table.rows) < 2:
        # header only: nothing to clone, so let python-docx build one from the
        # table's own style
        table.add_row()
        return len(table.rows) - 1
    if before is None or before >= len(table.rows) or before < 1:
        source = table.rows[-1]._tr
        clone = copy.deepcopy(source)
        source.addnext(clone)
        index = len(table.rows) - 1
    else:
        # Inserted where the MEMO puts it. Appending was silent data damage of a
        # subtler kind than dropping the row: a mandated `Grand Total` printed
        # below the `Sub-Total` it totals, in a format whose prompt master says
        # "Add no rows, remove no rows, reorder nothing".
        anchor = table.rows[before]._tr
        clone = copy.deepcopy(table.rows[max(before - 1, 1)]._tr)
        anchor.addprevious(clone)
        index = before
    for cell in table.rows[index].cells:
        _set_cell(cell, "")
    return index


def _fill_table(table: Table, block: Block, where: str, report: Report) -> None:
    """Populate a pre-drawn table from a generated one.

    Keyed on row label x column header, NOT position: a bank that reorders its own
    rows, or adds a column, must not silently get the wrong figures in the right
    cells — which is the single worst thing a formatter of a credit memo can do.
    Falls back to positional only when the labels do not line up at all, and says
    so in the report, because positional is right far less often.
    """
    if len(block.rows) < 2 or not table.rows:
        report.tables_left_empty.append(where)
        return

    src_header = [_match_key(c) for c in block.rows[0]]
    tpl_header, tpl_rows, tpl_leads = _labels(table)
    cols = Columns(tpl_header)
    row_of = {key: i for i, key in enumerate(tpl_rows) if key}
    # Consulted only after an exact miss. A first-line key shared by two of the
    # template's rows is AMBIGUOUS — "RCO / Name" and "RCO / Signature" both
    # lead with "rco" — so it is dropped rather than guessed at, and the row
    # falls through to being appended and reported like any unmatched row.
    lead_of: dict[str, int | None] = {}
    for i, key in enumerate(tpl_leads):
        if key:
            lead_of[key] = None if key in lead_of else i

    matched = 0
    # (the memo's row, the template row index of the memo row ABOVE it or None).
    # The second element is what lets an unmatched row be placed rather than
    # appended: a `Grand Total` the template does not draw belongs under the
    # `Sub-Total` it follows in the memo, not at the bottom of the table.
    pending: list[tuple[list[str], int | None]] = []
    previous: int | None = None
    for src_row in block.rows[1:]:
        if not src_row:
            continue
        label = _match_key(src_row[0])
        r = row_of.get(label)
        if r is None:
            r = lead_of.get(_lead_key(src_row[0]))
        if r is None:  # no exact key, and no unambiguous first-line key either
            # Held back rather than dropped, and resolved only once we know this is
            # the right table at all — see the placement below.
            pending.append((src_row, previous))
            continue
        matched += _write_row(table, r, src_row, src_header, cols, where, report)
        previous = r

    if matched:
        report.tables_populated_by_label += 1
        # Placed where the memo has them, not all at the bottom. `after` is the
        # template row the PRECEDING memo row landed on, so a row the template
        # does not draw goes in immediately below its neighbour — and one the
        # memo puts last still appends.
        # `after` was recorded during the matching pass, so it is a PRE-INSERT
        # template row index and every insert below re-bases the ones beneath
        # it. `moved` carries each original row to where it is now; `tail`
        # remembers where the last row for a given anchor went, so several memo
        # rows sharing one neighbour go in BELOW each other in the memo's order
        # instead of stacking up reversed above it. Shifting `row_of`/`lead_of`
        # here, which an earlier version did, is useless: nothing reads them
        # again, while `pending`'s own anchors — which every later iteration
        # does read — were the ones going stale.
        moved = {i: i for i in range(len(table.rows))}
        tail: dict[int, int] = {}
        for src_row, after in pending:
            before = None if after is None else tail.get(after, moved[after]) + 1
            r = _clone_row(table, before)
            _write_row(table, r, src_row, src_header, cols, where, report,
                       label_cell=True)
            report.rows_added.append(
                f"{where}: row '{src_row[0][:40]}'"
                # where it actually LANDED: `_clone_row` appends when the
                # anchor is past the end, and a report that says otherwise is
                # the kind nobody can check an export against.
                + ("" if before is None else f" inserted at position {r}"))
            for key, idx in list(moved.items()):
                if idx >= r:
                    moved[key] = idx + 1
            for key, idx in list(tail.items()):
                if idx >= r:
                    tail[key] = idx + 1
            if after is not None:
                tail[after] = r
        return

    # No row label lined up. Positional is the last resort — reported, never quiet.
    for i, src_row in enumerate(block.rows[1:], start=1):
        if i >= len(table.rows):
            break
        for j, value in enumerate(src_row):
            if j < len(table.rows[i].cells):
                _set_cell(table.rows[i].cells[j], strip_emphasis(value))
    report.tables_populated_by_position += 1


def _runs(paragraph, text: str) -> None:
    """`**bold**` and `*italic*` as real runs, the way `render_docx` does it.

    Writing the text raw put literal asterisks on the bank's letterhead — the
    generated body carries markdownish emphasis, and the generic renderer resolves
    it. A formatter that leaves markup visible has not formatted anything.
    """
    for span in emphasis_spans(text):
        run = paragraph.add_run(span.text)
        run.bold = span.bold
        run.italic = span.italic


def _insert_block(doc, after, block: Block, table_style: str | None) -> object:
    """Put one generated block into the document after `after`, and return the new
    cursor. python-docx appends at the end, so everything is created and MOVED."""
    if block.kind == "table":
        rows = block.rows or [[]]
        table = doc.add_table(rows=len(rows), cols=max(len(r) for r in rows))
        if table_style:
            try:
                table.style = table_style
            except KeyError:
                pass                        # template lacks it; keep the default
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                if j < len(table.rows[i].cells):
                    _set_cell(table.rows[i].cells[j], strip_emphasis(value))
        after.addnext(table._tbl)
        return table._tbl

    if block.kind == "heading":
        para = doc.add_paragraph(strip_emphasis(block.text))
        try:
            para.style = doc.styles[f"Heading {min(block.level + 2, 5)}"]
        except KeyError:
            pass
        after.addnext(para._p)
        return para._p

    if block.kind == "bullets":
        cursor = after
        for item in block.items:
            para = doc.add_paragraph()
            _runs(para, item)
            try:
                para.style = doc.styles["List Bullet"]
            except KeyError:
                pass
            cursor.addnext(para._p)
            cursor = para._p
        return cursor

    para = doc.add_paragraph()
    _runs(para, block.text)
    after.addnext(para._p)
    return para._p


def _heading_style_of(doc) -> str | None:
    """The template's own section-heading style, so an appended heading looks like
    the template's rather than like a python-docx default."""
    for name in ("Heading 2", "Heading 1", "Heading 3"):
        try:
            doc.styles[name]
        except KeyError:
            continue
        return name
    return None


def _append_heading(doc, text: str, style: str | None):
    """A heading at the END of the document, for a section the template did not
    anchor. Returns the paragraph element, to be used as the insertion cursor."""
    p = doc.add_paragraph()
    if style:
        try:
            p.style = doc.styles[style]
        except KeyError:
            pass
    p.add_run(strip_emphasis(text))
    return p._p


def _table_style_of(doc) -> str | None:
    """The style the template's own tables use, so an APPENDED table looks like a
    table the bank drew rather than a python-docx default."""
    for item in _body_items(doc):
        if isinstance(item, Table) and item.style is not None and item.style.name:
            return item.style.name
    return None


def _stamp_draft(doc) -> None:
    """FR-E08 on the bank's own paper.

    `render_docx` stamps the draft marking on the document it builds; a
    house-template export never runs it. Without this, a draft memo would leave
    the building on bank letterhead with nothing saying it was AI-drafted — which
    is the single marking the rule exists to guarantee, and the more dangerous
    omission precisely because the paper looks official.

    The header run is APPENDED as its own paragraph so the template's letterhead
    is untouched, and each header definition is stamped once even where later
    sections inherit it.
    """
    stamped: set[int] = set()
    for docx_section in doc.sections:
        header = docx_section.header
        if id(header._element) in stamped:
            continue
        stamped.add(id(header._element))
        run = header.add_paragraph().add_run(WATERMARK)
        run.bold = True
        run.font.color.rgb = RGBColor(*AMBER)

    banner = doc.add_paragraph()
    run = banner.add_run(WATERMARK)
    run.bold = True
    run.font.size = Pt(12)
    run.font.color.rgb = RGBColor(*AMBER)
    # above the template's own cover page, not after it
    doc.element.body.insert(0, banner._p)


def fill(template: bytes, cam: dict, *, sha256: str = "",
         stored: dict | None = None,
         by_model: list[str] | None = None) -> tuple[bytes, Report]:
    """The bank's template, populated with this memo. Content is placed, never
    altered: every block written here came out of the stored section version.

    `stored` is the mapping resolved when the template was uploaded and kept on
    its row; `by_model` names the sections a model proposed an anchor for, so
    the report can say so. Both default to nothing, which is the pre-ADR-0032
    behaviour: recompute the deterministic ladder and place what it can.
    """
    doc = Document(io.BytesIO(template))
    sections = cam.get("sections") or []
    mapping, report = match(template, sections, stored=stored, by_model=by_model)
    report.template_sha256 = sha256
    table_style = _table_style_of(doc)

    # Resolve heading text -> the live paragraph, and the items that follow it up
    # to the next heading. Done once: inserting changes the body, so a second walk
    # would see content this function itself added.
    items = _body_items(doc)
    anchors: dict[str, tuple[object, list[Table]]] = {}
    for index, item in enumerate(items):
        if not _is_heading(item):
            continue
        text = item.text.strip()
        tables: list[Table] = []
        for follower in items[index + 1:]:
            if _is_heading(follower):
                break
            if isinstance(follower, Table):
                tables.append(follower)
        anchors.setdefault(text, (item._p, tables))

    heading_style = _heading_style_of(doc)
    for section in sections:
        code = section.get("section_code", "")
        heading = mapping.get(code)
        if heading is None or heading not in anchors:
            # NO ANCHOR — appended at the end of the document under a heading of
            # its own, never dropped. Every `PLATFORM_SECTIONS` code lands here on
            # every bank template: no format declares the data-gap trailer, the
            # deviations annexure or the sources appendix, and a credit committee
            # has to see all three. A section absent from a pack is the one failure
            # nobody reading the pack can detect, so an imperfectly-placed section
            # beats a missing one.
            anchor, prewritten = _append_heading(
                doc, section.get("name") or code, heading_style), []
        else:
            anchor, prewritten = anchors[heading]
            report.sections_placed.append(code)
        cursor = anchor
        pool = list(prewritten)
        for block in section_blocks(section):
            if block.kind == "table" and pool:
                target = pool.pop(0)
                _fill_table(target, block, f"{code}", report)
                cursor = target._tbl          # keep order: prose after this table
                continue
            cursor = _insert_block(doc, cursor, block, table_style)
            if block.kind == "table":
                report.tables_appended += 1
        for _leftover in pool:
            report.tables_left_empty.append(
                f"{code}: a pre-drawn table the memo produced no content for")
        if heading is None or heading not in anchors:
            report.sections_appended.append(code)

    if cam.get("status") == "draft":
        _stamp_draft(doc)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), report
