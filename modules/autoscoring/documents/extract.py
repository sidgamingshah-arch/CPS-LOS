"""One entry point: bytes and a filename in, pages of text out.

Format is decided by CONTENT first and the extension second. An uploaded file
is named by whoever uploaded it, and a .pdf that is really a Word document
should be read as a Word document rather than refused -- but a .txt that is
really a zip must NOT be unzipped on the strength of its name either.

PAGINATION IS THE HARD PART, not extraction. The evidence ledger cites
(document, page) and `assessment/validation.py` refuses a quote it cannot find
in the stored page, so every format needs a page anchor that is STABLE: the
same file must paginate identically every time, or a stored citation stops
resolving. PDF and text with form feeds carry real pages. DOCX, XLSX, HTML and
CSV do not, so they are paginated by an explicit deterministic rule stated per
format below and recorded on the document, rather than by anything that could
vary with a library version or a rendering choice.
"""
import csv
import io
import json
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from xml.etree import ElementTree

from .ocr import apply as ocr_apply
from .pdf import PdfError, read_pdf_report

PAGE_BREAK = "\f"
MAX_BYTES = 64 << 20
MAX_PAGES = 5000
# Synthetic pagination for formats with no pages of their own. Chosen to be a
# readable screenful and, more importantly, FIXED: changing it would move
# every stored citation on every document already ingested.
SYNTHETIC_PAGE_CHARS = 3000

SUPPORTED = {
    "pdf": "PDF with a text layer",
    "docx": "Word (.docx)",
    "xlsx": "Excel (.xlsx, .xlsm)",
    "pptx": "PowerPoint (.pptx)",
    "html": "HTML",
    "csv": "CSV or TSV",
    "json": "pages as JSON",
    "txt": "plain text",
}


class ExtractionError(Exception):
    def __init__(self, message: str, code: str = "unreadable"):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Extracted:
    pages: List[dict]
    kind: str
    pagination: str
    notes: List[str] = field(default_factory=list)
    #: Pages present in the file that carried no extractable text. Reported
    #: rather than silently dropped: a credit file of 60 pages that ingests as
    #: 12 needs to say which 48 were images.
    empty_pages: List[int] = field(default_factory=list)
    #: Page numbers whose text came from OCR rather than a text layer. Those
    #: pages carry source='ocr' so the provenance survives into the ledger.
    ocr_pages: List[int] = field(default_factory=list)


# ── sniffing ─────────────────────────────────────────────────────────────────
_OOXML = {
    "word/document.xml": "docx",
    "xl/workbook.xml": "xlsx",
    "ppt/presentation.xml": "pptx",
}


def sniff(data: bytes, filename: str = "") -> str:
    """The format, from CONTENT where content is decisive."""
    head = data[:8]
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                names = set(zf.namelist())
        except zipfile.BadZipFile:
            raise ExtractionError(
                "that file starts like a zip but cannot be opened as one -- "
                "it is probably truncated. Upload it again.", "bad_zip")
        for marker, kind in _OOXML.items():
            if marker in names:
                return kind
        raise ExtractionError(
            "that is a zip archive but not a Word, Excel or PowerPoint file. "
            "Upload the document itself rather than an archive of it.",
            "unsupported_zip")

    extension = (filename.rsplit(".", 1)[-1] if "." in filename else "").lower()
    stripped = data.lstrip()[:512].lower()
    if stripped.startswith((b"<!doctype html", b"<html", b"<?xml")) \
            or b"<body" in stripped:
        return "html"
    if extension in ("html", "htm"):
        return "html"
    if extension == "json":
        return "json"
    if extension in ("csv", "tsv"):
        return "csv"
    # A JSON array or object of pages, regardless of what it is called.
    if stripped.startswith((b"[", b"{")):
        return "json"
    if extension in ("txt", "text", "md", "log", ""):
        return "txt"
    if extension in ("doc", "xls", "ppt"):
        raise ExtractionError(
            "that is the old binary Office format (.%s), which this reader "
            "does not handle. Open it and save as .%sx, or export it as PDF."
            % (extension, extension), "legacy_office")
    if extension in ("jpg", "jpeg", "png", "tif", "tiff", "bmp", "gif"):
        raise ExtractionError(
            "that is an image, and there is no OCR here. An image carries no "
            "text a quote could be located in, so it cannot support evidence. "
            "OCR it first and upload the searchable PDF.", "image_no_ocr")
    return "txt"


# ── the entry point ──────────────────────────────────────────────────────────
def extract(data: bytes, filename: str = "", ocr=None) -> Extracted:
    if not data:
        raise ExtractionError("that file is empty.", "empty")
    if len(data) > MAX_BYTES:
        raise ExtractionError(
            "that file is %d MB; the limit is %d MB."
            % (len(data) >> 20, MAX_BYTES >> 20), "too_large")
    kind = sniff(data, filename)
    reader = {
        "pdf": _pdf, "docx": _docx, "xlsx": _xlsx, "pptx": _pptx,
        "html": _html, "csv": _csv, "json": _json, "txt": _txt,
    }[kind]
    # Only the PDF reader takes it: a .docx has no pages of its own and
    # therefore no page that could be an image, and passing it everywhere
    # would suggest otherwise.
    out = _pdf(data, filename, ocr) if kind == "pdf" else reader(data, filename)
    if not out.pages:
        raise ExtractionError(
            "no text could be read from that file.", "no_text")
    if len(out.pages) > MAX_PAGES:
        out.notes.append(
            "only the first %d pages were kept; the file had %d."
            % (MAX_PAGES, len(out.pages)))
        out.pages = out.pages[:MAX_PAGES]
    return out


def _pdf(data: bytes, filename: str, ocr=None) -> Extracted:
    try:
        pages, empty = read_pdf_report(data)
    except PdfError as exc:
        # A file with NO readable page at all still raises. OCR does not get a
        # look here: read_pdf_report only reports empty pages for a PDF it
        # could parse, and a file it could not parse is not a scan problem.
        raise ExtractionError(exc.message, exc.code)
    notes = []
    recovered, read, unread, ocr_note = ocr_apply(ocr, data, empty)
    if recovered:
        pages = sorted(pages + recovered, key=lambda page: page["page_no"])
    if ocr_note:
        notes.append(ocr_note)
    if unread:
        # Unchanged wording for the pages still unread, because the advice is
        # unchanged: the refusal is the default and OCR is opt-in.
        notes.append(
            "%d of %d page(s) had no text layer and were skipped: %s. Those "
            "pages are images -- if they carry figures the rating needs, OCR "
            "them and upload the searchable version."
            % (len(unread), len(pages) + len(unread), _ranges(unread)))
    return Extracted(pages, "pdf", "pdf page numbers", notes, unread,
                     ocr_pages=read)


def _ranges(numbers: List[int]) -> str:
    """"1-3, 7, 40-60" -- a list of 48 page numbers is unreadable."""
    if not numbers:
        return ""
    out, start, previous = [], numbers[0], numbers[0]
    for number in numbers[1:] + [None]:
        if number == previous + 1:
            previous = number
            continue
        out.append(str(start) if start == previous
                   else "%d-%d" % (start, previous))
        if number is None:
            break
        start = previous = number
    return ", ".join(out)


# ── OOXML: docx, xlsx, pptx ──────────────────────────────────────────────────
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"


def _zip_text(data: bytes, name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        try:
            with zf.open(name) as handle:
                return handle.read(MAX_BYTES)
        except KeyError:
            return b""


def _docx(data: bytes, filename: str) -> Extracted:
    """Paragraphs and table cells in document order.

    WORD HAS NO PAGES. Pagination is a RENDERING decision made by Word from the
    page size, fonts and printer metrics; the file does not record it, and two
    machines can paginate the same .docx differently. So pages here are
    synthetic: paragraphs are packed into %d-character pages, never splitting a
    paragraph. That is deterministic for a given file, which is what a stored
    citation needs -- and an EXPLICIT page break in the document starts a new
    page, since the author meant one there.
    """ % SYNTHETIC_PAGE_CHARS
    xml = _zip_text(data, "word/document.xml")
    if not xml:
        raise ExtractionError(
            "that .docx has no word/document.xml, so it is not a readable "
            "Word file.", "bad_docx")
    root = _xml(xml, "Word")
    blocks: List[str] = []
    # Paragraphs INSIDE a table are emitted as part of their row, so they must
    # not also be emitted on their own -- root.iter() visits both the w:tbl and
    # every w:p under it, which duplicated every cell.
    in_table = {id(p) for tbl in root.iter(W + "tbl") for p in tbl.iter(W + "p")}
    for node in root.iter():
        if node.tag == W + "p" and id(node) in in_table:
            continue
        if node.tag == W + "p":
            text = "".join(t.text or "" for t in node.iter(W + "t"))
            if node.find(".//" + W + "br[@" + W + "type='page']") is not None:
                blocks.append(PAGE_BREAK)
            if text.strip():
                blocks.append(text)
        elif node.tag == W + "tbl":
            for row in node.iter(W + "tr"):
                cells = ["".join(t.text or "" for t in cell.iter(W + "t"))
                         for cell in row.iter(W + "tc")]
                if any(c.strip() for c in cells):
                    blocks.append(" | ".join(c.strip() for c in cells))
    return Extracted(_pack(blocks), "docx",
                     "synthetic: %d characters per page, explicit page breaks "
                     "honoured" % SYNTHETIC_PAGE_CHARS)


def _xlsx(data: bytes, filename: str) -> Extracted:
    """One page per WORKSHEET, which is the only page anchor a workbook has.

    Reuses configio.xlsx -- the reader already in this repo, already tested,
    and already the one the parameter workbook goes through. A second xlsx
    reader would be a second set of bugs.
    """
    from configio import xlsx as reader
    try:
        sheets = reader.read_workbook(data)
    except Exception as exc:                       # reader raises XlsxError
        raise ExtractionError(
            "that workbook could not be read: %s" % exc, "bad_xlsx")
    pages = []
    for number, (name, rows) in enumerate(sheets.items(), start=1):
        lines = [name, ""]
        for row in rows:
            if any(str(c).strip() for c in row):
                lines.append(" | ".join(str(c) for c in row).rstrip(" |"))
        text = "\n".join(lines).strip()
        if len(text) > len(name):
            pages.append({"page_no": number, "text": text, "source": "text_layer"})
    return Extracted(pages, "xlsx", "one page per worksheet")


def _pptx(data: bytes, filename: str) -> Extracted:
    """One page per SLIDE -- a slide is a real page anchor."""
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = sorted(
            (n for n in zf.namelist()
             if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
            key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[1]).group(1)))
        pages = []
        for number, name in enumerate(names, start=1):
            with zf.open(name) as handle:
                root = _xml(handle.read(MAX_BYTES), "PowerPoint")
            text = "\n".join(t.text for t in root.iter(A + "t")
                             if (t.text or "").strip())
            if text.strip():
                pages.append({"page_no": number, "text": text, "source": "text_layer"})
    return Extracted(pages, "pptx", "one page per slide")


def _xml(raw: bytes, label: str):
    """Parsed with entity expansion refused.

    An uploaded document is untrusted input, and an XXE or a billion-laughs
    payload in a .docx is a real attack on a service that unzips and parses
    whatever it is handed. ElementTree does not resolve external entities, and
    a DOCTYPE is refused outright so an internal entity bomb cannot expand
    either.
    """
    if re.search(rb"<!DOCTYPE", raw[:4096], re.I):
        raise ExtractionError(
            "that file declares a DOCTYPE. A document does not need one and "
            "it is refused, because entity expansion in an uploaded file is a "
            "denial-of-service vector.", "doctype_refused")
    try:
        return ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise ExtractionError(
            "the %s XML inside that file is malformed: %s" % (label, exc),
            "bad_xml")


# ── text-ish formats ─────────────────────────────────────────────────────────
def _html(data: bytes, filename: str) -> Extracted:
    """Tags stripped, block elements becoming line breaks.

    Reuses research.fetch.extract, which already strips a fetched page for the
    web-research path -- the same job, and one implementation.
    """
    from research.fetch import extract as strip
    # It returns (title, text, published_at) -- taking it as a string was the
    # first bug driving this, and it only showed on a real HTML upload.
    title, text, _published = strip(_text(data))
    blocks = ([title] if title else []) + text.split("\n\n")
    return Extracted(_pack(blocks), "html",
                     "synthetic: %d characters per page"
                     % SYNTHETIC_PAGE_CHARS)


def _csv(data: bytes, filename: str) -> Extracted:
    text = _text(data)
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",\t;|")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.reader(io.StringIO(text), dialect))
    lines = [" | ".join(str(c) for c in row) for row in rows
             if any(str(c).strip() for c in row)]
    return Extracted(_pack(lines), "csv",
                     "synthetic: %d characters per page, rows kept whole"
                     % SYNTHETIC_PAGE_CHARS)


def _json(data: bytes, filename: str) -> Extracted:
    """Already-extracted pages: [{page_no, text}, ...].

    This is the format that existed before any of the others, and it stays the
    escape hatch: whatever a parser cannot read, `pdftotext` and a script can
    produce in this shape. Page numbers here are the AUTHOR's, and are kept as
    given rather than renumbered.
    """
    try:
        parsed = json.loads(_text(data))
    except json.JSONDecodeError as exc:
        raise ExtractionError("that JSON could not be parsed: %s" % exc,
                              "bad_json")
    items = parsed.get("pages") if isinstance(parsed, dict) else parsed
    if not isinstance(items, list):
        raise ExtractionError(
            "that JSON is not a list of pages. Expected [{\"page_no\": 1, "
            "\"text\": \"...\"}, ...] or {\"pages\": [...]}.", "bad_json_shape")
    pages = []
    for index, item in enumerate(items, start=1):
        if isinstance(item, str):
            pages.append({"page_no": index, "text": item, "source": "text_layer"})
            continue
        if not isinstance(item, dict):
            raise ExtractionError(
                "page %d in that JSON is neither a string nor an object."
                % index, "bad_json_shape")
        text = item.get("text")
        if not isinstance(text, str):
            raise ExtractionError(
                "page %d in that JSON has no text." % index, "bad_json_shape")
        number = item.get("page_no", index)
        try:
            number = int(number)
        except (TypeError, ValueError):
            raise ExtractionError(
                "page %d in that JSON has a page_no that is not a number."
                % index, "bad_json_shape")
        if text.strip():
            pages.append({"page_no": number, "text": text, "source": "text_layer"})
    return Extracted(pages, "json", "page numbers as supplied in the file")


def _txt(data: bytes, filename: str) -> Extracted:
    """Form feeds are real page breaks -- that is what pdftotext writes."""
    _refuse_binary(data, filename)
    text = _text(data)
    if PAGE_BREAK in text:
        pages = [{"page_no": n, "text": part, "source": "text_layer"}
                 for n, part in enumerate(text.split(PAGE_BREAK), start=1)
                 if part.strip()]
        return Extracted(pages, "txt", "form feeds as page breaks")
    return Extracted(_pack(text.split("\n\n")), "txt",
                     "synthetic: %d characters per page"
                     % SYNTHETIC_PAGE_CHARS)


def _refuse_binary(data: bytes, filename: str) -> None:
    """Anything sniffed as text but full of control bytes is not text.

    `latin-1` decodes EVERY byte, so a binary file falls through to the text
    reader and produces pages of mojibake -- which then sit in the evidence
    base as a document that cannot support any quote. Measured on the NUL and
    control-character share of a sample, since those do not occur in real text
    of any encoding this reader handles.
    """
    sample = data[:8192]
    if not sample:
        return
    printable = sum(
        1 for b in sample
        if b in (9, 10, 12, 13) or 32 <= b < 127 or b >= 160)
    if printable / len(sample) < 0.85:
        raise ExtractionError(
            "that file is not text -- %d%% of the first few kilobytes are "
            "control bytes, so it is a binary format this reader does not "
            "recognise%s. Supported: %s."
            % (round(100 * (1 - printable / len(sample))),
               (" (named %s)" % filename) if filename else "",
               ", ".join(sorted(SUPPORTED.values()))),
            "not_text")


def _text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return data.decode("latin-1", "replace")


def _pack(blocks: List[str]) -> List[dict]:
    """Blocks into synthetic pages, never splitting a block.

    Deterministic for a given input, which is the whole requirement: a stored
    citation resolves only while the same file paginates the same way.
    """
    pages: List[dict] = []
    current: List[str] = []
    size = 0
    for block in blocks:
        if block == PAGE_BREAK:
            if current:
                pages.append({"page_no": len(pages) + 1,
                              "text": "\n\n".join(current).strip(),
                              "source": "text_layer"})
                current, size = [], 0
            continue
        block = block.strip()
        if not block:
            continue
        if size and size + len(block) > SYNTHETIC_PAGE_CHARS:
            pages.append({"page_no": len(pages) + 1,
                          "text": "\n\n".join(current).strip(),
                          "source": "text_layer"})
            current, size = [], 0
        current.append(block)
        size += len(block) + 2
    if current:
        pages.append({"page_no": len(pages) + 1,
                      "text": "\n\n".join(current).strip(),
                      "source": "text_layer"})
    return [p for p in pages if p["text"]]
