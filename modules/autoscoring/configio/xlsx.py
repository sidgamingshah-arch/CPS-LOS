"""A minimal .xlsx reader and writer built on zipfile and xml.etree.

WHY NOT A LIBRARY. The backend is stdlib-only on purpose -- the boundary test in
tests/test_boundary.py exists to keep the rating path free of anything that could
introduce network access, a clock, or a surprise upgrade. An .xlsx file is a zip
of XML, so reading and writing one needs neither.

WHAT IT DOES NOT DO. This is not a spreadsheet engine. It writes values, not
formulas; it reads cached values, not formula logic. There is no date handling:
Excel stores dates as serial numbers against a workbook epoch, and guessing
which cells are dates is exactly the kind of silent misreading this project
refuses elsewhere, so a date is a string here or it is a number. Merged cells,
charts and images are ignored on read and never produced on write.

WHAT IT DOES GUARANTEE. A workbook written here reads back through read_workbook
with the same cell text, and opens in Excel and LibreOffice. Every cell comes
back as a STRING, including numbers and booleans, because the caller knows what
it asked for and a reader that coerced would have to guess.
"""
import re
import zipfile
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from xml.etree import ElementTree
from xml.sax.saxutils import escape, quoteattr

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"

# A workbook this app produces is a few hundred rows. Anything wildly larger is
# either not one of ours or is a zip bomb, and both should stop before the XML
# parser allocates. The cap is on the DECOMPRESSED size, which is the number
# that matters -- a 40 KB upload can claim to hold 4 GB.
MAX_ENTRY_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024

CONTENT_TYPE = ("application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet")

# Excel rejects a workbook whose sheet name holds one of these, or is empty, or
# runs past 31 characters. Failing here beats handing the user a file that opens
# with a repair dialog.
BAD_SHEET_CHARS = set(r"[]:*?/\\")

_CELL_REF = re.compile(r"^([A-Z]+)([0-9]+)$")
# Tab, newline and carriage return are the only control characters XML 1.0
# allows. Anything else has to go or the file will not parse -- pasted text from
# a PDF carries them surprisingly often.
_ILLEGAL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


class XlsxError(Exception):
    """A workbook that cannot be read as a workbook."""


class Sheet:
    """One worksheet: a name, rows of cell values, and optional column widths.

    `header_rows` are styled bold and frozen, so a long sheet stays readable
    while it is scrolled -- the only formatting this module bothers with.
    """

    def __init__(self, name: str, rows: Sequence[Sequence[Any]],
                 widths: Optional[Sequence[int]] = None,
                 header_rows: int = 1):
        problems = sheet_name_problems(name)
        if problems:
            raise XlsxError("; ".join(problems))
        self.name = name
        self.rows = [list(r) for r in rows]
        self.widths = list(widths or ())
        self.header_rows = header_rows


def sheet_name_problems(name: str) -> List[str]:
    problems = []
    if not name:
        problems.append("a sheet name cannot be empty")
    if len(name) > 31:
        problems.append("sheet name %r is longer than Excel's 31 characters"
                        % name)
    bad = sorted(set(name) & BAD_SHEET_CHARS)
    if bad:
        problems.append("sheet name %r contains %s, which Excel forbids"
                        % (name, " ".join(bad)))
    return problems


# ── column letters ───────────────────────────────────────────────────────────
def column_letter(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA."""
    if index < 0:
        raise ValueError("column index cannot be negative")
    letters = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(ord("A") + rem) + letters
    return letters


def column_index(letters: str) -> int:
    """A -> 0, AA -> 26."""
    total = 0
    for ch in letters:
        total = total * 26 + (ord(ch) - ord("A") + 1)
    return total - 1


# ── writing ──────────────────────────────────────────────────────────────────
def _text(value: Any) -> str:
    return _ILLEGAL.sub("", str(value))


def _cell(ref: str, value: Any, style: int) -> str:
    attr = ' s="%d"' % style if style else ""
    if value is None or value == "":
        # An empty cell is better left out than written as an empty string:
        # Excel shows both as blank, and the file is smaller.
        return "" if not style else '<c r="%s"%s/>' % (ref, attr)
    if isinstance(value, bool):
        return '<c r="%s"%s t="b"><v>%d</v></c>' % (ref, attr, 1 if value else 0)
    if isinstance(value, (int, float)):
        return '<c r="%s"%s><v>%r</v></c>' % (ref, attr, value)
    body = escape(_text(value))
    return ('<c r="%s"%s t="inlineStr"><is><t xml:space="preserve">%s</t>'
            '</is></c>' % (ref, attr, body))


def _sheet_xml(sheet: Sheet) -> bytes:
    out = ['<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
           '<worksheet xmlns="%s" xmlns:r="%s">' % (MAIN_NS, REL_NS)]
    if sheet.header_rows:
        out.append('<sheetViews><sheetView workbookViewId="0">'
                   '<pane ySplit="%d" topLeftCell="A%d" activePane="bottomLeft"'
                   ' state="frozen"/></sheetView></sheetViews>'
                   % (sheet.header_rows, sheet.header_rows + 1))
    if sheet.widths:
        cols = "".join(
            '<col min="%d" max="%d" width="%d" customWidth="1"/>'
            % (i + 1, i + 1, w) for i, w in enumerate(sheet.widths) if w)
        out.append("<cols>%s</cols>" % cols)
    out.append("<sheetData>")
    for r, row in enumerate(sheet.rows, start=1):
        style = 1 if r <= sheet.header_rows else 0
        cells = "".join(_cell(column_letter(c) + str(r), v, style)
                        for c, v in enumerate(row))
        if cells:
            out.append('<row r="%d">%s</row>' % (r, cells))
    out.append("</sheetData></worksheet>")
    return "".join(out).encode("utf-8")


_STYLES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
           '<styleSheet xmlns="%s">'
           '<fonts count="2">'
           '<font><sz val="11"/><name val="Calibri"/></font>'
           '<font><b/><sz val="11"/><name val="Calibri"/></font>'
           '</fonts>'
           '<fills count="2">'
           '<fill><patternFill patternType="none"/></fill>'
           '<fill><patternFill patternType="gray125"/></fill>'
           '</fills>'
           '<borders count="1"><border/></borders>'
           '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0"'
           ' borderId="0"/></cellStyleXfs>'
           '<cellXfs count="2">'
           '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"'
           ' applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>'
           '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0"'
           ' applyFont="1" applyAlignment="1"><alignment vertical="top"/></xf>'
           '</cellXfs>'
           # openpyxl and Excel both want a named default style to exist.
           '<cellStyles count="1"><cellStyle name="Normal" xfId="0"'
           ' builtinId="0"/></cellStyles>'
           '</styleSheet>') % MAIN_NS


def write_workbook(sheets: Sequence[Sheet]) -> bytes:
    """Serialise sheets to .xlsx bytes."""
    if not sheets:
        raise XlsxError("a workbook needs at least one sheet")
    seen = set()
    for sheet in sheets:
        key = sheet.name.casefold()
        if key in seen:
            raise XlsxError("two sheets are both named %r" % sheet.name)
        seen.add(key)

    n = len(sheets)
    parts: Dict[str, bytes] = {}

    overrides = "".join(
        '<Override PartName="/xl/worksheets/sheet%d.xml" ContentType='
        '"application/vnd.openxmlformats-officedocument.spreadsheetml.'
        'worksheet+xml"/>' % (i + 1) for i in range(n))
    parts["[Content_Types].xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="%s">'
        '<Default Extension="rels" ContentType="application/vnd.'
        'openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.'
        'openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.'
        'openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        '%s</Types>' % (CT_NS, overrides)).encode("utf-8")

    parts["_rels/.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="%s"><Relationship Id="rId1" Type="http://'
        'schemas.openxmlformats.org/officeDocument/2006/relationships/'
        'officeDocument" Target="xl/workbook.xml"/></Relationships>'
        % PKG_REL_NS).encode("utf-8")

    sheet_tags = "".join(
        '<sheet name=%s sheetId="%d" r:id="rId%d"/>'
        % (quoteattr(_text(s.name)), i + 1, i + 1)
        for i, s in enumerate(sheets))
    parts["xl/workbook.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="%s" xmlns:r="%s"><sheets>%s</sheets></workbook>'
        % (MAIN_NS, REL_NS, sheet_tags)).encode("utf-8")

    rels = "".join(
        '<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org/'
        'officeDocument/2006/relationships/worksheet" Target="worksheets/'
        'sheet%d.xml"/>' % (i + 1, i + 1) for i in range(n))
    rels += ('<Relationship Id="rId%d" Type="http://schemas.openxmlformats.org'
             '/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
             % (n + 1))
    parts["xl/_rels/workbook.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="%s">%s</Relationships>'
        % (PKG_REL_NS, rels)).encode("utf-8")

    parts["xl/styles.xml"] = _STYLES.encode("utf-8")
    for i, sheet in enumerate(sheets):
        parts["xl/worksheets/sheet%d.xml" % (i + 1)] = _sheet_xml(sheet)

    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        # [Content_Types].xml first: some readers insist on it.
        zf.writestr("[Content_Types].xml", parts.pop("[Content_Types].xml"))
        for name in sorted(parts):
            zf.writestr(name, parts[name])
    return buf.getvalue()


# ── reading ──────────────────────────────────────────────────────────────────
def _read_part(zf: zipfile.ZipFile, name: str, budget: List[int]) -> bytes:
    try:
        info = zf.getinfo(name)
    except KeyError:
        raise XlsxError("this file is missing %s, so it is not a workbook "
                        "this app can read." % name)
    if info.file_size > MAX_ENTRY_BYTES:
        raise XlsxError("%s expands to %d bytes, past the %d byte limit."
                        % (name, info.file_size, MAX_ENTRY_BYTES))
    budget[0] -= info.file_size
    if budget[0] < 0:
        raise XlsxError("this workbook expands past the %d byte limit."
                        % MAX_TOTAL_BYTES)
    with zf.open(info) as fh:
        return fh.read(MAX_ENTRY_BYTES + 1)


def _si_text(node) -> str:
    """A shared string is either one <t> or a run of them."""
    return "".join(t.text or "" for t in node.iter("{%s}t" % MAIN_NS))


def _shared_strings(zf, budget) -> List[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    root = ElementTree.fromstring(_read_part(zf, "xl/sharedStrings.xml", budget))
    return [_si_text(si) for si in root.findall("{%s}si" % MAIN_NS)]


def _sheet_targets(zf, budget) -> List[Tuple[str, str]]:
    book = ElementTree.fromstring(_read_part(zf, "xl/workbook.xml", budget))
    rels = ElementTree.fromstring(
        _read_part(zf, "xl/_rels/workbook.xml.rels", budget))
    by_id = {r.get("Id"): r.get("Target") or ""
             for r in rels.findall("{%s}Relationship" % PKG_REL_NS)}

    out = []
    sheets = book.find("{%s}sheets" % MAIN_NS)
    for sheet in (sheets if sheets is not None else []):
        name = sheet.get("name") or ""
        target = by_id.get(sheet.get("{%s}id" % REL_NS)) or ""
        if not target:
            continue
        # Targets are relative to xl/ unless they are absolute in the package.
        path = target[1:] if target.startswith("/") else "xl/" + target
        path = path.replace("/./", "/")
        out.append((name, path))
    if not out:
        raise XlsxError("this workbook declares no worksheets.")
    return out


def _cell_text(cell, shared: List[str]) -> str:
    kind = cell.get("t") or "n"
    if kind == "inlineStr":
        node = cell.find("{%s}is" % MAIN_NS)
        return "" if node is None else _si_text(node)
    value = cell.find("{%s}v" % MAIN_NS)
    raw = "" if value is None or value.text is None else value.text
    if kind == "s":
        try:
            return shared[int(raw)]
        except (ValueError, IndexError):
            raise XlsxError("cell %s points at shared string %r, which is not "
                            "in this workbook." % (cell.get("r"), raw))
    if kind == "b":
        return "TRUE" if raw.strip() in ("1", "true", "TRUE") else "FALSE"
    return raw


def _sheet_rows(data: bytes, shared: List[str]) -> List[List[str]]:
    root = ElementTree.fromstring(data)
    body = root.find("{%s}sheetData" % MAIN_NS)
    rows: Dict[int, Dict[int, str]] = {}
    for r, row in enumerate(body if body is not None else [], start=1):
        try:
            r = int(row.get("r") or r)
        except ValueError:
            pass
        cells = rows.setdefault(r, {})
        for c, cell in enumerate(row.findall("{%s}c" % MAIN_NS)):
            ref = cell.get("r") or ""
            match = _CELL_REF.match(ref)
            col = column_index(match.group(1)) if match else c
            cells[col] = _cell_text(cell, shared)
    if not rows:
        return []
    width = max((max(c) + 1 for c in rows.values() if c), default=0)
    return [[rows.get(r, {}).get(c, "") for c in range(width)]
            for r in range(1, max(rows) + 1)]


def read_workbook(data: bytes) -> Dict[str, List[List[str]]]:
    """Sheet name -> rows of cell text, in sheet order.

    Every value is a string. Trailing blank rows are dropped; blank cells inside
    a row are "".
    """
    import io
    if not data:
        raise XlsxError("the uploaded file is empty.")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise XlsxError(
            "this is not an .xlsx file. An .xlsx is a zip archive; this one is "
            "not, so it is most likely a .xls saved by an old Excel, or a CSV "
            "renamed. Save it again as 'Excel Workbook (.xlsx)'.")
    with zf:
        budget = [MAX_TOTAL_BYTES]
        shared = _shared_strings(zf, budget)
        out: Dict[str, List[List[str]]] = {}
        for name, path in _sheet_targets(zf, budget):
            try:
                rows = _sheet_rows(_read_part(zf, path, budget), shared)
            except ElementTree.ParseError as exc:
                raise XlsxError("sheet %r is not readable: %s" % (name, exc))
            while rows and not any(str(v).strip() for v in rows[-1]):
                rows.pop()
            out[name] = rows
        return out


class Row:
    """One data row, with the spreadsheet row number it came from.

    The number is the point: an import error that says "row 9" can be acted on,
    and one that says "a parameter code is blank" cannot.
    """

    __slots__ = ("number", "values")

    def __init__(self, number: int, values: Mapping[str, str]):
        self.number = number
        self.values = values

    def get(self, column: str) -> str:
        return self.values.get(_key(column), "")

    def filled(self) -> bool:
        return any(str(v).strip() for v in self.values.values())

    def where(self, sheet: str) -> str:
        return "%s row %d" % (sheet, self.number)


def table(rows: Sequence[Sequence[str]], expected: Sequence[str]) -> List[Row]:
    """Read a header row plus data rows into Rows keyed by header.

    Header matching is case- and space-insensitive, because a round trip through
    Excel and a human is where "Rating guidance" becomes "rating guidance ".
    Every expected column must be present; extra columns are kept, so a reviewer
    can add a comment column of their own without the upload failing.
    """
    if not rows:
        raise XlsxError("this sheet is empty.")
    header = [str(h or "").strip() for h in rows[0]]
    norm = {_key(h): i for i, h in enumerate(header) if h}
    missing = [c for c in expected if _key(c) not in norm]
    if missing:
        raise XlsxError("missing column(s): %s. Found: %s."
                        % (", ".join(missing),
                           ", ".join(h for h in header if h) or "(none)"))
    out = []
    for offset, row in enumerate(rows[1:], start=2):
        if not any(str(v).strip() for v in row):
            continue
        values = {head: (str(row[i]).strip() if i < len(row) else "")
                  for head, i in norm.items()}
        out.append(Row(offset, values))
    return out


def _key(name: str) -> str:
    return " ".join(str(name).split()).casefold()
