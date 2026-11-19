"""Per-format text extraction (FR-C05).

Every reader reads the whole file (D-19). A Word file is read where its text
stands, tables, tracked insertions, content controls and notes included. A
workbook is read to its last row, up to a high cap that is a setting, and a cut
is recorded. A PDF is read page by page: a page with no usable text layer is
classified so intake can send it to OCR or name it. A text file is decoded by
its own encoding. Extract size is capped so a rogue file cannot bloat the
extract store, and that cut is recorded too: nothing is cut silently.

Extraction also reports WHERE in the file each stretch of the extract came from
(the page map). Joining the pages into one string was what made a page citation
impossible everywhere downstream: a drafted section could name the document it
rested on and nothing narrower.
"""
from __future__ import annotations

import codecs
import io
import itertools
import unicodedata
from dataclasses import dataclass, field

import docx
import openpyxl
from lxml import etree
from pypdf import PdfReader

from .locators import plain_label

MAX_EXTRACT_CHARS = 200_000
# Rows kept per sheet by the readers that are not case intake (the knowledge
# base, the retrieval service's checks). Case intake passes its own setting.
LEGACY_XLSX_ROWS = 200


@dataclass
class Extract:
    """What one file gave: its text (None when nothing could be read), its page
    map, the cuts made on the way, the kind of each PDF page, and why there is
    no text when there is none (`password`, `parse_error` or `unsupported`)."""
    text: str | None
    pages: list[dict] = field(default_factory=list)
    cuts: list[dict] = field(default_factory=list)
    page_kinds: list[str] = field(default_factory=list)
    no_text_reason: str | None = None


# ------------------------------------------------------------------ PDF

@dataclass
class PdfPages:
    """A PDF's pages, each read on its own. `kinds[i]` is `text`, `empty`,
    `image_like`, `garbled` or `failed`. `reason` is `password` or
    `parse_error` when the file does not open; the lists are then empty."""
    texts: list[str]
    kinds: list[str]
    reason: str | None = None


# A page with an image and fewer letters than this is a scan with a footer.
_IMAGE_PAGE_LETTERS = 100
# A page where this share of the characters is unreadable has a broken layer.
_GARBLED_SHARE = 0.3
_UNREADABLE_CATEGORIES = frozenset({"Co", "Cs", "Cn", "Cc"})


def _has_image(page) -> bool:
    """Whether the page draws an image: an image XObject in its resources, or
    one level down in a form XObject's. Never raises."""
    def images(resources, depth: int) -> bool:
        resources = resources.get_object() if resources is not None else None
        if not hasattr(resources, "get"):
            return False
        xobjects = resources.get("/XObject")
        xobjects = xobjects.get_object() if xobjects is not None else None
        if not hasattr(xobjects, "values"):
            return False
        for item in xobjects.values():
            item = item.get_object()
            subtype = item.get("/Subtype") if hasattr(item, "get") else None
            if subtype == "/Image":
                return True
            if subtype == "/Form" and depth == 0 and images(item.get("/Resources"), 1):
                return True
        return False

    try:
        return images(page.get("/Resources"), 0)
    except Exception:
        return False


def _garbled(text: str) -> bool:
    chars = [ch for ch in text if not ch.isspace()]
    if not chars:
        return False
    bad = sum(1 for ch in chars
              if ch == "�" or unicodedata.category(ch) in _UNREADABLE_CATEGORIES)
    return bad >= _GARBLED_SHARE * len(chars)


def pdf_pages(content: bytes) -> PdfPages:
    """Each page of a PDF read in its own `try`, so one page that cannot be read
    is recorded and the others are kept."""
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            try:
                opened = reader.decrypt("")
            except Exception:
                opened = 0
            if not opened:
                return PdfPages([], [], "password")
        pages = list(reader.pages)
    except Exception:
        return PdfPages([], [], "parse_error")
    texts: list[str] = []
    kinds: list[str] = []
    for page in pages:
        try:
            text = page.extract_text() or ""
        except Exception:
            texts.append("")
            kinds.append("failed")
            continue
        texts.append(text)
        if not text.strip():
            kinds.append("empty")
        elif _has_image(page) and sum(ch.isalpha() for ch in text) < _IMAGE_PAGE_LETTERS:
            kinds.append("image_like")
        elif _garbled(text):
            kinds.append("garbled")
        else:
            kinds.append("text")
    return PdfPages(texts, kinds)


def cut_chars(text: str, pages: list[dict], max_chars: int) -> tuple[str, list[dict], list[dict]]:
    """`text` held to `max_chars`, the page map held to what is kept, and the
    cut, recorded: `{"kind": "chars", "kept", "total", "last_page"}`."""
    if len(text) <= max_chars:
        return text, pages, []
    kept = text[:max_chars]
    # A page beginning at or past the cap is not in the stored text at all.
    # Kept, it would hand a reviewer a page whose offsets point past the end of
    # the extract — and every consumer resolves a citation by those offsets.
    pages = [p for p in pages if p["char_start"] < len(kept)]
    last = max(pages, key=lambda p: p["char_start"])["n"] if pages else None
    return kept, pages, [{"kind": "chars", "kept": max_chars, "total": len(text),
                          "last_page": last}]


def join_pages(texts: list[str], max_chars: int) -> tuple[str, list[dict], list[dict]]:
    """The pages joined with "\\n", the page map of every page with text, and the
    cut at `max_chars`, recorded."""
    pages: list[dict] = []
    offset = 0
    for n, piece in enumerate(texts, start=1):
        # A page that extracted nothing contributed no characters, so no offset
        # can land in it and citing it would be a claim about an image. Kept in
        # the map, every image page of a mostly-scanned report joined the
        # locator: the empty pages all sit at the offset where the preceding
        # page's text ends, so one chunk off page 1 cited "pp. 1-50".
        if piece.strip():
            pages.append({"n": n, "label": "", "char_start": offset})
        offset += len(piece) + 1  # the "\n" the join puts after this page
    return cut_chars("\n".join(texts), pages, max_chars)


# ------------------------------------------------------------------ Word

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_P, _TBL, _TR, _TC, _SDT = f"{_W}p", f"{_W}tbl", f"{_W}tr", f"{_W}tc", f"{_W}sdt"
_SDT_CONTENT, _CUSTOM_XML = f"{_W}sdtContent", f"{_W}customXml"
# Deleted and moved-away text, the copy of a drawing kept for old readers, and
# a content control's own properties: none of it is the document's text.
_SKIPPED = frozenset({f"{_W}del", f"{_W}moveFrom", f"{_MC}Fallback", f"{_W}sdtPr",
                      f"{_W}sdtEndPr", f"{_W}rPr", f"{_W}pPr"})
_BREAKS = frozenset({f"{_W}br", f"{_W}cr"})
_TABS = frozenset({f"{_W}tab", f"{_W}ptab"})
_NOTE_SEPARATORS = frozenset({"separator", "continuationSeparator", "continuationNotice"})
_SAFE_XML = etree.XMLParser(resolve_entities=False, no_network=True)


def _unwrapped(element) -> list:
    """`element`'s children with every content control and custom XML wrapper
    replaced by what it wraps, at any depth: blocks, rows and cells a content
    control wraps are read where they stand."""
    out = []
    for child in element:
        if child.tag == _SDT:
            for part in child:
                if part.tag == _SDT_CONTENT:
                    out.extend(_unwrapped(part))
        elif child.tag == _CUSTOM_XML:
            out.extend(_unwrapped(child))
        else:
            out.append(child)
    return out


def _paragraph_text(paragraph) -> str:
    """A paragraph's current text, in document order. A text box anchored in it
    is read where it is anchored, each of its paragraphs on its own line."""
    out: list[str] = []

    def walk(element) -> None:
        for child in element:
            tag = child.tag
            if not isinstance(tag, str) or tag in _SKIPPED:
                continue
            if tag == f"{_W}t":
                out.append(child.text or "")
            elif tag in _TABS:
                out.append("\t")
            elif tag in _BREAKS:
                out.append("\n")
            elif tag == f"{_W}noBreakHyphen":
                out.append("-")
            elif tag == _P:
                if out and not out[-1].endswith("\n"):
                    out.append("\n")
                walk(child)
                out.append("\n")
            elif tag == _TBL:
                if out and not out[-1].endswith("\n"):
                    out.append("\n")
                out.append("\n".join(_table_lines(child)) + "\n")
            else:
                walk(child)

    walk(paragraph)
    return "".join(out).rstrip("\n")


def _cell_text(cell) -> str:
    """A cell's own blocks in order: its paragraphs joined by a space, and a
    nested table as `[` + its row lines joined by ` ; ` + `]`."""
    pieces = []
    for block in _unwrapped(cell):
        if block.tag == _P:
            pieces.append(_paragraph_text(block))
        elif block.tag == _TBL:
            pieces.append("[" + " ; ".join(_table_lines(block)) + "]")
    return " ".join(piece for piece in pieces if piece)


def _table_lines(table) -> list[str]:
    """One line per row, rows and cells wrapped in content controls included."""
    return [" | ".join(_cell_text(cell) for cell in _unwrapped(row) if cell.tag == _TC)
            for row in _unwrapped(table) if row.tag == _TR]


def _block_lines(container) -> list[str]:
    lines: list[str] = []
    for block in _unwrapped(container):
        if block.tag == _P:
            lines.append(_paragraph_text(block))
        elif block.tag == _TBL:
            lines.extend(_table_lines(block))
        elif block.tag == f"{_MC}AlternateContent":
            choice = next((c for c in block if c.tag == f"{_MC}Choice"), None)
            if choice is not None:
                lines.extend(_block_lines(choice))
        # anything else (w:sectPr, bookmarks) gives nothing
    return lines


def _notes(blob: bytes, tag: str) -> list[str]:
    root = etree.fromstring(blob, parser=_SAFE_XML)
    lines: list[str] = []
    for note in root.iter(f"{_W}{tag}"):
        if note.get(f"{_W}type") in _NOTE_SEPARATORS:
            continue
        lines.extend(line for line in _block_lines(note) if line.strip())
    return lines


def _docx(content: bytes) -> tuple[str, list[dict]]:
    document = docx.Document(io.BytesIO(content))
    lines = _block_lines(document.element.body)
    footnotes: list[str] = []
    endnotes: list[str] = []
    margins: list[str] = []
    for rel in document.part.rels.values():
        if rel.is_external:
            continue
        kind = rel.reltype.rsplit("/", 1)[-1]
        if kind not in ("footnotes", "endnotes", "header", "footer"):
            continue
        blob = rel.target_part.blob
        if kind == "footnotes":
            footnotes += _notes(blob, "footnote")
        elif kind == "endnotes":
            endnotes += _notes(blob, "endnote")
        else:
            text = "\n".join(line for line in _block_lines(
                etree.fromstring(blob, parser=_SAFE_XML)) if line.strip())
            if text and text not in margins:
                margins.append(text)
    # Comments are not read: they are reviewers' notes, not the document's text.
    for heading, part in (("[footnotes]", footnotes), ("[endnotes]", endnotes),
                          ("[headers and footers]", margins)):
        if part:
            lines += [heading, *part]
    # No page map: a .docx has no page boundaries until something lays it out,
    # and numbering paragraphs would put a page number in a citation that the
    # file does not contain.
    return "\n".join(lines), []


# ------------------------------------------------------------------ workbooks

def _cell(value, formula) -> tuple[str, bool]:
    """A cell as written, and whether it was written as its formula: a cell with
    no saved value whose formula is known is written as the formula."""
    if value is None:
        text = getattr(formula, "text", formula)
        if isinstance(text, str) and text.startswith("="):
            return text, True
        return "", False
    return str(value), False


def _xlsx(content: bytes, max_rows: int) -> tuple[str, list[dict], list[dict]]:
    values = openpyxl.load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    # The formulas are read only when a kept cell has no saved value, the one
    # cell `_cell` writes from its formula: a workbook whose kept cells all have
    # values is opened once, not twice (FX2H-5). Loading a workbook parses each
    # sheet that states no size whole, so a second load cost as much as the first.
    # It is opened at the first kept row that holds an empty value, so the rows
    # are written as they are read, one at a time, and a wide sheet near its cap
    # is never held whole (FX2R-2).
    formulas = None
    parts: list[str] = []
    pages: list[dict] = []
    cuts: list[dict] = []
    offset = 0

    def emit(line: str) -> None:
        nonlocal offset
        parts.append(line)
        offset += len(line) + 1  # the "\n" the join puts after this line

    try:
        for n, sheet in enumerate(values.worksheets, start=1):
            # The sheet starts at its own marker, which the text already
            # carries. The label is the title because that is what a reader
            # calls this "page" — "sheet 3" is nothing they can look up. It is
            # the title on one plain line (`plain_label`): the label and a cut's
            # sheet are cited, and sent to the model, outside the document.
            name = plain_label(sheet.title)
            pages.append({"n": n, "label": name, "char_start": offset})
            emit(f"[sheet: {sheet.title}]")
            # The rows are read to the last one the sheet holds, whatever
            # dimension it declares (streaming writers declare A1), up to the
            # cap and one row more, which tells a cut sheet from a full one:
            # no row past it is pulled, for any caller (SEAM-1). A short row
            # is padded to the width the file declares, as rows always were,
            # but never past the widest row read: a sheet that declares every
            # column of the grid would otherwise pad each row to 16,384 cells.
            declared = sheet.max_column if isinstance(sheet.max_column, int) else 0
            # the size the sheet states, its last row, when it states one
            stated = sheet.max_row if isinstance(sheet.max_row, int) else None
            widest = 0
            sheet.reset_dimensions()
            # the formulas are read for the rows kept, and no further, and only
            # from the sheet's first kept row that holds a cell with no value:
            # a value that is there is written as it is, whatever its formula
            formula_rows = None
            seen = written = 0
            for row in itertools.islice(sheet.iter_rows(values_only=True), max_rows + 1):
                seen += 1
                if seen > max_rows:
                    break
                if formula_rows is None and any(value is None for value in row):
                    if formulas is None:
                        formulas = openpyxl.load_workbook(io.BytesIO(content), read_only=True,
                                                          data_only=False)
                    formula_rows = iter(())
                    if n <= len(formulas.worksheets):
                        formula_sheet = formulas.worksheets[n - 1]
                        formula_sheet.reset_dimensions()
                        # the same row of the same sheet: pass over the rows
                        # already written
                        formula_rows = itertools.islice(
                            formula_sheet.iter_rows(values_only=True), seen - 1, None)
                formula_row = next(formula_rows, None) if formula_rows is not None else None
                cells = list(itertools.zip_longest(row, formula_row or ()))
                widest = max(widest, len(cells))
                cells += [(None, None)] * (min(declared, widest) - len(cells))
                line = []
                for value, formula in cells:
                    text, from_formula = _cell(value, formula)
                    written += from_formula
                    line.append(text)
                emit(" | ".join(line))
            if written:
                cuts.append({"kind": "formulas_uncomputed", "sheet": name,
                             "cells": written})
            if seen > max_rows:
                # The rows past the cap are not read, so the note counts them
                # only as the size the file states, and only when that size is
                # at least the rows read: a file can state more rows than its
                # sheet holds (FX2H-6). Otherwise it says that more rows were
                # not kept, and the cut's total, the size the file states, is
                # None.
                total = stated if stated is not None and stated >= seen else None
                emit(f"[sheet {sheet.title}: the file states {total} rows; rows after "
                     f"{max_rows} were not kept]" if total is not None
                     else f"[sheet {sheet.title}: rows after {max_rows} were not kept]")
                cuts.append({"kind": "rows", "sheet": name, "kept": max_rows,
                             "total": total})
    finally:
        values.close()
        if formulas is not None:
            formulas.close()
    return "\n".join(parts), pages, cuts


# ------------------------------------------------------------------ text files

def _plain(content: bytes) -> tuple[str, list[dict], list[dict]]:
    """A text file decoded by its own encoding: its byte-order mark, else a run
    of NUL bytes that only UTF-16 makes, else strict UTF-8, else Windows-1252.
    Characters that could not be read are counted."""
    head = content[:4_000]
    if content.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        encoding = "utf-32"
    elif content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encoding = "utf-16"
    elif content.startswith(codecs.BOM_UTF8):
        encoding = "utf-8-sig"
    elif head and head.count(0) >= 0.3 * len(head):
        odd = sum(1 for i in range(1, len(head), 2) if head[i] == 0)
        even = sum(1 for i in range(0, len(head), 2) if head[i] == 0)
        encoding = "utf-16-le" if odd >= even else "utf-16-be"
    else:
        try:
            text = content.decode("utf-8")
            encoding = ""
        except UnicodeDecodeError:
            encoding = "cp1252"
    if encoding:
        text = content.decode(encoding, errors="replace")
    text = text.replace("\x00", "")
    replaced = text.count("�")
    return text, [], ([{"kind": "decode", "replaced": replaced}] if replaced else [])


# ------------------------------------------------------------------ the readers

def _readers(max_rows: int):
    return {".docx": lambda content: (*_docx(content), []),
            ".xlsx": lambda content: _xlsx(content, max_rows),
            ".csv": _plain, ".txt": _plain}


def extract_full(content: bytes, ext: str, *, max_chars: int, max_rows: int) -> Extract:
    """Everything one file gives, held to `max_chars` characters and `max_rows`
    rows a sheet, with every cut recorded. A PDF is read page by page
    (`pdf_pages`, `join_pages`); its page kinds come back for the caller to
    send to OCR or name."""
    ext = (ext or "").lower()
    if ext == ".pdf":
        pdf = pdf_pages(content)
        if pdf.reason:
            return Extract(None, no_text_reason=pdf.reason)
        text, pages, cuts = join_pages(pdf.texts, max_chars)
        return Extract(text, pages, cuts, pdf.kinds)
    reader = _readers(max_rows).get(ext)
    if reader is None:
        return Extract(None, no_text_reason="unsupported")
    try:
        text, pages, cuts = reader(content)
    except Exception:
        return Extract(None, no_text_reason="parse_error")
    text, pages, cut = cut_chars(text, pages, max_chars)
    return Extract(text, pages, cuts + cut)


def extract_with_pages(content: bytes, ext: str,
                       max_chars: int = MAX_EXTRACT_CHARS) -> tuple[str | None, list[dict]]:
    """The extracted text (exactly what :func:`extract_text` returns) and the
    page map that indexes it: ``[{"n": <1-based>, "label": str,
    "char_start": int}, ...]``, one entry per page in reading order, where
    ``char_start`` is the offset into the returned text at which that page
    begins. ``label`` is ``""`` for a PDF page and the sheet title for a
    workbook.

    The map is ``[]`` for a format with no pages (docx, csv, txt) and for pages
    that yielded no text, so the caller says "whole document" rather than
    inventing a page number. It is empty, never ``None``, so a caller never has
    to distinguish the two. Workbooks keep ``LEGACY_XLSX_ROWS`` rows a sheet:
    this is the reader for callers that are not case intake.
    """
    full = extract_full(content, ext, max_chars=max_chars, max_rows=LEGACY_XLSX_ROWS)
    return full.text, (full.pages if full.text is not None else [])


def extract_text(content: bytes, ext: str, max_chars: int = MAX_EXTRACT_CHARS) -> str | None:
    """Extracted text capped at ``max_chars`` (default ``MAX_EXTRACT_CHARS``);
    ``None`` when the format is unsupported or the file cannot be parsed."""
    return extract_with_pages(content, ext, max_chars=max_chars)[0]
