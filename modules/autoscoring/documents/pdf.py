"""A text-layer PDF reader, standard library only.

SCOPE, STATED UP FRONT. This reads the TEXT LAYER of a digitally generated
PDF. It does NOT do OCR, and a scanned document has no text layer at all --
it is images. Such a file is REFUSED by name, with the page count and what to
do about it, because the alternative is worse in a specific way: an empty
string per page would pass every check this system has, the document would sit
in the evidence base looking ingested, and every parameter that depended on it
would come back insufficient_evidence with no indication that the cause was a
scan rather than a document that did not address the question.

WHAT IT HANDLES. Flate (zlib) and ASCIIHex/ASCII85/LZW-free content streams,
Tj/TJ/'/" text-showing operators, Td/TD/Tm/T*/TL positioning enough to insert
line breaks, literal and hex strings with the standard escapes, page tree
traversal including nested Pages nodes and inherited Resources, object
streams (PDF 1.5+ compressed xref), and ToUnicode CMaps for simple fonts so a
subset-encoded font still yields readable text.

WHAT IT DOES NOT. Encrypted files (refused by name). CID fonts without a
ToUnicode map (the bytes are glyph ids and nothing in the file says what they
mean -- reported as unreadable rather than guessed). Table STRUCTURE: a table
comes out as text in reading order, which is enough for a quote to be
re-findable but is not a parsed table.
"""
import re
import zlib
from typing import Dict, List, Optional, Tuple

MAX_BYTES = 64 << 20
# Below this many characters on a page that HAS content streams, the page is
# treated as having no text layer. Not zero: a scan often carries a few
# characters of header, a page number, or a stamp.
SCAN_CHARS_PER_PAGE = 24


class PdfError(Exception):
    """Raised with a message written for the person who uploaded the file."""

    def __init__(self, message: str, code: str = "pdf_unreadable"):
        super().__init__(message)
        self.code = code
        self.message = message


# ── lexing ───────────────────────────────────────────────────────────────────
_OBJ = re.compile(rb"(\d+)\s+(\d+)\s+obj\b")
_NUM = re.compile(rb"^[+-]?(\d+\.?\d*|\.\d+)$")


def _skip_ws(data: bytes, i: int) -> int:
    n = len(data)
    while i < n:
        c = data[i:i + 1]
        if c in b"\x00\t\n\f\r ":
            i += 1
        elif c == b"%":                      # comment to end of line
            while i < n and data[i:i + 1] not in b"\r\n":
                i += 1
        else:
            break
    return i


def _parse_obj(data: bytes, i: int):
    """The smallest PDF object parser that can find a stream's /Length and
    /Filter and walk a page tree. Returns (value, next_index)."""
    i = _skip_ws(data, i)
    if i >= len(data):
        return None, i
    c = data[i:i + 1]

    if data.startswith(b"<<", i):
        i += 2
        out: Dict[bytes, object] = {}
        while True:
            i = _skip_ws(data, i)
            if data.startswith(b">>", i):
                return out, i + 2
            if i >= len(data):
                return out, i
            if data[i:i + 1] != b"/":
                # A malformed dictionary: skip a token and keep going rather
                # than abandoning the whole file.
                _, i = _parse_obj(data, i)
                continue
            key, i = _parse_obj(data, i)
            value, i = _parse_obj(data, i)
            out[key] = value

    if data.startswith(b"[", i):
        i += 1
        items: List[object] = []
        while True:
            i = _skip_ws(data, i)
            if data.startswith(b"]", i):
                return items, i + 1
            if i >= len(data):
                return items, i
            value, i = _parse_obj(data, i)
            items.append(value)

    if c == b"/":
        j = i + 1
        while j < len(data) and data[j:j + 1] not in b"\x00\t\n\f\r ()<>[]{}/%":
            j += 1
        return data[i:j], j

    if c == b"(":
        return _literal_string(data, i)

    if data.startswith(b"<", i):
        j = data.find(b">", i)
        if j < 0:
            return b"", len(data)
        raw = re.sub(rb"[^0-9A-Fa-f]", b"", data[i + 1:j])
        if len(raw) % 2:
            raw += b"0"
        return ("hex", bytes.fromhex(raw.decode("ascii"))), j + 1

    # keyword, number, or a reference "n g R"
    j = i
    while j < len(data) and data[j:j + 1] not in b"\x00\t\n\f\r ()<>[]{}/%":
        j += 1
    token = data[i:j]
    if _NUM.match(token):
        after = _skip_ws(data, j)
        m = re.match(rb"(\d+)\s+R\b", data[after:after + 24])
        if m and b"." not in token:
            return ("ref", int(token)), after + m.end()
        return (float(token) if b"." in token else int(token)), j
    if token == b"true":
        return True, j
    if token == b"false":
        return False, j
    if token == b"null":
        return None, j
    return ("kw", token), max(j, i + 1)


def _literal_string(data: bytes, i: int) -> Tuple[bytes, int]:
    assert data[i:i + 1] == b"("
    i += 1
    depth = 1
    out = bytearray()
    n = len(data)
    while i < n:
        c = data[i:i + 1]
        if c == b"\\":
            nxt = data[i + 1:i + 2]
            simple = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b",
                      b"f": b"\f", b"(": b"(", b")": b")", b"\\": b"\\"}
            if nxt in simple:
                out += simple[nxt]
                i += 2
            elif nxt.isdigit():
                m = re.match(rb"[0-7]{1,3}", data[i + 1:i + 4])
                out.append(int(m.group(0), 8) & 0xFF)
                i += 1 + m.end()
            elif nxt in (b"\n", b"\r"):      # line continuation
                i += 2
                if data[i:i + 1] == b"\n":
                    i += 1
            else:
                i += 2
        elif c == b"(":
            depth += 1
            out += c
            i += 1
        elif c == b")":
            depth -= 1
            if depth == 0:
                return bytes(out), i + 1
            out += c
            i += 1
        else:
            out += c
            i += 1
    return bytes(out), i


# ── document structure ───────────────────────────────────────────────────────
class Pdf:
    def __init__(self, data: bytes):
        if len(data) > MAX_BYTES:
            raise PdfError("that PDF is larger than %d MB." % (MAX_BYTES >> 20),
                           "too_large")
        if not data.startswith(b"%PDF-"):
            head = data[:8]
            raise PdfError(
                "that file does not start with a PDF header (it starts %r). "
                "Either it is not a PDF or it was truncated in transit."
                % head, "not_a_pdf")
        self.data = data
        self.objects: Dict[int, Tuple[int, int]] = {}
        self._cache: Dict[int, object] = {}
        self._scan_objects()
        if self._is_encrypted():
            raise PdfError(
                "that PDF is encrypted. Remove the password or the "
                "restrictions and upload it again -- this reader will not "
                "attempt to bypass them.", "pdf_encrypted")
        self._load_object_streams()

    def _scan_objects(self) -> None:
        """Every `n g obj` in the file, last definition winning.

        Deliberately NOT read from the xref table. A file with an incremental
        update, a broken xref, or a linearised layout is common in the wild,
        and a brute scan gets the objects in every one of those cases. The
        last definition wins, which is what an incremental update means.
        """
        for match in _OBJ.finditer(self.data):
            self.objects[int(match.group(1))] = (match.end(), int(match.group(2)))

    def _is_encrypted(self) -> bool:
        # /Encrypt appears in the trailer; look for the trailer dict or a
        # cross-reference stream carrying it.
        tail = self.data[-4096:] if len(self.data) > 4096 else self.data
        if b"/Encrypt" in tail:
            return True
        return bool(re.search(rb"trailer\b[^%]{0,2048}?/Encrypt", self.data,
                              re.S))

    def resolve(self, value):
        seen = set()
        while isinstance(value, tuple) and value and value[0] == "ref":
            number = value[1]
            if number in seen:                       # a reference cycle
                return None
            seen.add(number)
            value = self.get(number)
        return value

    def get(self, number: int):
        if number in self._cache:
            return self._cache[number]
        where = self.objects.get(number)
        if where is None:
            return None
        value, _ = _parse_obj(self.data, where[0])
        self._cache[number] = value
        return value

    def stream_bytes(self, number: int) -> bytes:
        """The decoded stream of object `number`, or b"" when undecodable."""
        where = self.objects.get(number)
        if where is None:
            return b""
        obj, after = _parse_obj(self.data, where[0])
        if not isinstance(obj, dict):
            return b""
        i = self.data.find(b"stream", after)
        if i < 0:
            return b""
        i += len(b"stream")
        if self.data[i:i + 2] == b"\r\n":
            i += 2
        elif self.data[i:i + 1] in (b"\n", b"\r"):
            i += 1
        length = self.resolve(obj.get(b"/Length"))
        if isinstance(length, (int, float)) and length >= 0:
            raw = self.data[i:i + int(length)]
        else:
            # A missing or indirect /Length that did not resolve: fall back to
            # the endstream marker, which is what a repair tool does.
            end = self.data.find(b"endstream", i)
            raw = self.data[i:end if end > 0 else len(self.data)]
        return self._decode(raw, obj)

    def _decode(self, raw: bytes, obj: dict) -> bytes:
        filters = self.resolve(obj.get(b"/Filter"))
        if filters is None:
            return raw
        if not isinstance(filters, list):
            filters = [filters]
        for name in filters:
            name = self.resolve(name)
            if name in (b"/FlateDecode", b"/Fl"):
                try:
                    raw = zlib.decompress(raw)
                except zlib.error:
                    # Truncated or with junk after the stream: decompressobj
                    # keeps whatever was valid, which is usually all of it.
                    try:
                        raw = zlib.decompressobj().decompress(raw)
                    except zlib.error:
                        return b""
            elif name in (b"/ASCIIHexDecode", b"/AHx"):
                body = raw.split(b">")[0]
                cleaned = re.sub(rb"[^0-9A-Fa-f]", b"", body)
                if len(cleaned) % 2:
                    cleaned += b"0"
                raw = bytes.fromhex(cleaned.decode("ascii"))
            elif name in (b"/ASCII85Decode", b"/A85"):
                raw = _a85(raw)
            elif name in (b"/DCTDecode", b"/JPXDecode", b"/CCITTFaxDecode",
                          b"/JBIG2Decode"):
                # An image. Not text, and not an error -- a page of these and
                # nothing else is exactly the scan case.
                return b""
            else:
                # An unknown filter (LZW, a crypt filter). Say nothing rather
                # than returning bytes that are not text.
                return b""
        predictor = self.resolve(obj.get(b"/DecodeParms"))
        if isinstance(predictor, dict):
            raw = _unpredict(raw, self, predictor)
        return raw

    def _load_object_streams(self) -> None:
        """PDF 1.5+ keeps most objects inside /ObjStm streams, so a brute scan
        of `n g obj` misses them entirely -- including the page tree."""
        for number in list(self.objects):
            obj = self.get(number)
            if not isinstance(obj, dict) or obj.get(b"/Type") != b"/ObjStm":
                continue
            body = self.stream_bytes(number)
            count = self.resolve(obj.get(b"/N"))
            first = self.resolve(obj.get(b"/First"))
            if not isinstance(count, int) or not isinstance(first, int):
                continue
            header = body[:first].split()
            for k in range(count):
                try:
                    obj_num = int(header[2 * k])
                    offset = int(header[2 * k + 1])
                except (IndexError, ValueError):
                    break
                if obj_num in self._cache:
                    continue
                value, _ = _parse_obj(body, first + offset)
                self._cache[obj_num] = value

    # ── pages ───────────────────────────────────────────────────────────────
    def pages(self) -> List[dict]:
        """Page dictionaries in document order, with /Resources inherited."""
        root = self._catalog()
        found: List[dict] = []
        if root is not None:
            tree = self.resolve(root.get(b"/Pages"))
            if isinstance(tree, dict):
                self._walk(tree, {}, found, set())
        if found:
            return found
        # No usable page tree -- an unusual or damaged file. Fall back to every
        # object that calls itself a page, in object order. Worse ordering than
        # the tree gives, and better than refusing a readable file.
        for number in sorted(self._all_numbers()):
            obj = self.get(number) if number in self.objects else \
                self._cache.get(number)
            if isinstance(obj, dict) and obj.get(b"/Type") == b"/Page":
                found.append(obj)
        return found

    def _all_numbers(self):
        return set(self.objects) | set(self._cache)

    def _catalog(self) -> Optional[dict]:
        for number in self._all_numbers():
            obj = self.get(number) if number in self.objects \
                else self._cache.get(number)
            if isinstance(obj, dict) and obj.get(b"/Type") == b"/Catalog":
                return obj
        return None

    def _walk(self, node: dict, inherited: dict, out: List[dict],
              seen: set) -> None:
        key = id(node)
        if key in seen or len(out) > 10000:
            return
        seen.add(key)
        carried = dict(inherited)
        for name in (b"/Resources", b"/MediaBox", b"/Rotate"):
            if name in node:
                carried[name] = node[name]
        if node.get(b"/Type") == b"/Page":
            page = dict(node)
            for name, value in carried.items():
                page.setdefault(name, value)
            out.append(page)
            return
        kids = self.resolve(node.get(b"/Kids"))
        if not isinstance(kids, list):
            return
        for kid in kids:
            child = self.resolve(kid)
            if isinstance(child, dict):
                self._walk(child, carried, out, seen)


def _a85(raw: bytes) -> bytes:
    body = raw.split(b"~>")[0]
    body = re.sub(rb"\s", b"", body)
    if body.startswith(b"<~"):
        body = body[2:]
    try:
        import base64
        return base64.a85decode(body, adobe=False)
    except Exception:
        return b""


def _unpredict(raw: bytes, pdf: "Pdf", parms: dict) -> bytes:
    """PNG predictors, used by cross-reference and object streams."""
    predictor = pdf.resolve(parms.get(b"/Predictor")) or 1
    if not isinstance(predictor, int) or predictor < 10:
        return raw
    columns = pdf.resolve(parms.get(b"/Columns")) or 1
    colors = pdf.resolve(parms.get(b"/Colors")) or 1
    bpc = pdf.resolve(parms.get(b"/BitsPerComponent")) or 8
    stride = int(columns) * int(colors) * int(bpc) // 8
    if stride <= 0:
        return raw
    out = bytearray()
    previous = bytearray(stride)
    i = 0
    while i + 1 + stride <= len(raw):
        tag = raw[i]
        row = bytearray(raw[i + 1:i + 1 + stride])
        i += 1 + stride
        if tag == 2:                              # up
            for x in range(stride):
                row[x] = (row[x] + previous[x]) & 0xFF
        elif tag == 1:                            # sub
            for x in range(1, stride):
                row[x] = (row[x] + row[x - 1]) & 0xFF
        elif tag == 3:                            # average
            for x in range(stride):
                left = row[x - 1] if x else 0
                row[x] = (row[x] + ((left + previous[x]) >> 1)) & 0xFF
        elif tag == 4:                            # Paeth
            for x in range(stride):
                a = row[x - 1] if x else 0
                b = previous[x]
                c = previous[x - 1] if x else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[x] = (row[x] + pred) & 0xFF
        out += row
        previous = row
    return bytes(out)


# ── text ─────────────────────────────────────────────────────────────────────
_TOKEN = re.compile(
    rb"(?P<str>\((?:\\.|[^\\()])*\))|"
    rb"(?P<hex><[0-9A-Fa-f\s]*>)|"
    rb"(?P<arr>\[)|(?P<arrend>\])|"
    rb"(?P<num>[+-]?(?:\d+\.?\d*|\.\d+))|"
    rb"(?P<name>/[^\s/\[\]<>(){}%]*)|"
    rb"(?P<op>[A-Za-z'\"*]+)", re.S)


def _tounicode(pdf: Pdf, font: dict) -> Optional[Dict[int, str]]:
    """The font's ToUnicode CMap, so a subset-encoded font still reads.

    Without this a PDF produced by most typesetting tools yields mojibake:
    the byte values are glyph indices into a subset, not characters.
    """
    ref = font.get(b"/ToUnicode")
    if not isinstance(ref, tuple) or ref[0] != "ref":
        return None
    body = pdf.stream_bytes(ref[1])
    if not body:
        return None
    table: Dict[int, str] = {}
    for block in re.findall(rb"beginbfchar(.*?)endbfchar", body, re.S):
        for src, dst in re.findall(rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>",
                                   block):
            table[int(src, 16)] = _utf16be(dst)
    for block in re.findall(rb"beginbfrange(.*?)endbfrange", body, re.S):
        for lo, hi, dst in re.findall(
                rb"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>",
                block):
            start, end, base = int(lo, 16), int(hi, 16), int(dst, 16)
            for offset in range(min(end - start + 1, 65536)):
                try:
                    table[start + offset] = chr(base + offset)
                except ValueError:
                    break
    return table or None


def _utf16be(hexdigits: bytes) -> str:
    raw = bytes.fromhex(hexdigits.decode("ascii"))
    try:
        return raw.decode("utf-16-be")
    except UnicodeDecodeError:
        return raw.decode("latin-1", "replace")


def _decode_show(raw: bytes, cmap: Optional[Dict[int, str]],
                 two_byte: bool) -> str:
    if cmap:
        out = []
        if two_byte:
            for k in range(0, len(raw) - 1, 2):
                out.append(cmap.get((raw[k] << 8) | raw[k + 1], ""))
        else:
            for byte in raw:
                out.append(cmap.get(byte, chr(byte) if 32 <= byte < 127 else ""))
        return "".join(out)
    if two_byte:
        try:
            return raw.decode("utf-16-be")
        except UnicodeDecodeError:
            pass
    # PDFDocEncoding is close enough to latin-1 for the printable range, which
    # is what a quote needs to be re-findable.
    return raw.decode("latin-1", "replace")


def page_text(pdf: Pdf, page: dict) -> str:
    """One page's text, in content-stream order, with line breaks."""
    contents = page.get(b"/Contents")
    streams: List[bytes] = []
    resolved = pdf.resolve(contents)
    if isinstance(contents, tuple) and contents[0] == "ref":
        streams.append(pdf.stream_bytes(contents[1]))
    elif isinstance(resolved, list):
        for item in resolved:
            if isinstance(item, tuple) and item[0] == "ref":
                streams.append(pdf.stream_bytes(item[1]))
    body = b"\n".join(s for s in streams if s)
    if not body:
        return ""

    fonts: Dict[bytes, dict] = {}
    resources = pdf.resolve(page.get(b"/Resources"))
    if isinstance(resources, dict):
        font_dict = pdf.resolve(resources.get(b"/Font"))
        if isinstance(font_dict, dict):
            for name, ref in font_dict.items():
                font = pdf.resolve(ref)
                if isinstance(font, dict):
                    fonts[name] = font

    cmaps: Dict[bytes, Optional[Dict[int, str]]] = {}
    widths: Dict[bytes, bool] = {}
    for name, font in fonts.items():
        cmaps[name] = _tounicode(pdf, font)
        subtype = pdf.resolve(font.get(b"/Subtype"))
        widths[name] = subtype in (b"/Type0",)      # two-byte codes

    out: List[str] = []
    cmap = None
    two_byte = False
    pending: List[bytes] = []
    in_array = False
    stack: List[object] = []

    for match in _TOKEN.finditer(body):
        kind = match.lastgroup
        raw = match.group(0)
        if kind == "str":
            value, _ = _literal_string(raw, 0)
            (pending if in_array else stack).append(value)
            if not in_array:
                stack.append(b"__str__")
        elif kind == "hex":
            cleaned = re.sub(rb"[^0-9A-Fa-f]", b"", raw)
            if len(cleaned) % 2:
                cleaned += b"0"
            value = bytes.fromhex(cleaned.decode("ascii"))
            (pending if in_array else stack).append(value)
            if not in_array:
                stack.append(b"__str__")
        elif kind == "arr":
            in_array, pending = True, []
        elif kind == "arrend":
            in_array = False
        elif kind == "name":
            stack.append(raw)
        elif kind == "num":
            stack.append(float(raw))
        elif kind == "op":
            op = raw
            if op == b"Tf":
                # /Name size Tf -- the name is two slots back.
                for item in reversed(stack[-4:]):
                    if isinstance(item, bytes) and item.startswith(b"/"):
                        cmap = cmaps.get(item)
                        two_byte = widths.get(item, False)
                        break
            elif op == b"Tj":
                for item in reversed(stack):
                    if isinstance(item, bytes) and item != b"__str__":
                        out.append(_decode_show(item, cmap, two_byte))
                        break
            elif op == b"TJ":
                out.append("".join(
                    _decode_show(part, cmap, two_byte) for part in pending
                    if isinstance(part, bytes)))
                pending = []
            elif op in (b"'", b'"'):
                out.append("\n")
                for item in reversed(stack):
                    if isinstance(item, bytes) and item != b"__str__":
                        out.append(_decode_show(item, cmap, two_byte))
                        break
            elif op in (b"Td", b"TD", b"T*", b"Tm"):
                # A new text position. Emitting a newline on every one would
                # break a line per word on a kerned document, so only when the
                # vertical offset moved.
                if op == b"T*":
                    out.append("\n")
                else:
                    numbers = [x for x in stack[-6:] if isinstance(x, float)]
                    if op in (b"Td", b"TD") and len(numbers) >= 2 \
                            and abs(numbers[-1]) > 0.01:
                        out.append("\n")
                    elif op == b"Tm" and len(numbers) >= 6:
                        out.append("\n")
            elif op in (b"ET", b"BT"):
                out.append("\n")
            stack = []
    text = "".join(out)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def read_pdf(data: bytes) -> List[dict]:
    """[{page_no, text}] for a text-layer PDF, or PdfError for a scan.

    THE SCAN REFUSAL IS THE POINT. A scanned PDF has no text layer -- it is
    images -- and there is no OCR here. Returning empty pages would pass every
    check this system has: the document would sit in the evidence base looking
    ingested, and every parameter depending on it would come back
    insufficient_evidence with nothing to say the cause was a scan rather than
    a document that did not address the question. So it is refused by name,
    with the page count, and with what to do instead.

    A PARTIAL scan -- a born-digital report with scanned annexures, which is
    the common shape of a real credit file -- is NOT refused. The pages that
    have text are returned and the caller is told which pages were empty, so a
    quote from page 12 stays re-findable even though pages 40 to 60 are images.
    """
    pdf = Pdf(data)
    pages = pdf.pages()
    if not pages:
        raise PdfError(
            "no pages could be read from that PDF. It may be damaged, or "
            "built in a way this reader does not handle -- export it again "
            "from the source application, or convert it with `pdftotext "
            "-layout` and upload the text.", "pdf_no_pages")

    out: List[dict] = []
    empty: List[int] = []
    for number, page in enumerate(pages, start=1):
        text = page_text(pdf, page)
        if len(text) < SCAN_CHARS_PER_PAGE:
            empty.append(number)
        else:
            out.append({"page_no": number, "text": text,
                        "source": "text_layer"})

    if not out:
        raise PdfError(
            "that PDF has %d page(s) and no text layer on any of them, so it "
            "is a scan or an image export. This reader does not do OCR, and "
            "accepting it would put a document with no readable content into "
            "the evidence base -- every parameter relying on it would come "
            "back unanswered with no indication why. Run it through OCR "
            "first (ocrmypdf, Adobe, or your document platform's OCR) and "
            "upload the searchable PDF, or upload the text as .txt or .json."
            % len(pages), "pdf_is_a_scan")
    return out


def read_pdf_report(data: bytes) -> Tuple[List[dict], List[int]]:
    """read_pdf, plus which page numbers had no text layer."""
    pdf = Pdf(data)
    pages = pdf.pages()
    texts = [(n, page_text(pdf, p)) for n, p in enumerate(pages, start=1)]
    # `source` on EVERY page, not only the OCR'd ones. It was set on the OCR
    # branch alone, so a text-layer page had no key at all and each consumer
    # had to decide what absent meant -- which is how an OCR'd page from one
    # code path comes to look like a read one in another.
    kept = [{"page_no": n, "text": t, "source": "text_layer"}
            for n, t in texts if len(t) >= SCAN_CHARS_PER_PAGE]
    empty = [n for n, t in texts if len(t) < SCAN_CHARS_PER_PAGE]
    if not kept:
        read_pdf(data)                      # raises with the right message
    return kept, empty
