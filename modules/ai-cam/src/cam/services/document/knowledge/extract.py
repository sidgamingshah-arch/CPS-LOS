"""Reading an upload in memory (spec §2.2, §2.4, §2.5): the multipart body, a
.docx in document order, and the chunks one notes call reads.

Nothing here touches the disk. Starlette's own form parser writes any file
part over 1 MB to a temporary file, and D-13 asks for the original to be gone
once the notes are written: the only way to promise that is never to write
it. So the body is parsed with the standard library, from bytes already held.
"""
from __future__ import annotations

import email.parser
import email.policy
import email.utils
import io
import re
from dataclasses import dataclass

import docx
from docx.table import Table
from docx.text.paragraph import Paragraph


@dataclass(frozen=True)
class Part:
    """One part of a form: its field name, its filename (None for a field)
    and its bytes."""
    name: str | None
    filename: str | None
    payload: bytes


def parse_multipart(body: bytes, content_type: str) -> list[Part] | None:
    """The parts of a `multipart/form-data` body, or None when it is not one."""
    ctype = (content_type or "").strip()
    if not ctype.lower().startswith("multipart/form-data"):
        return None
    try:
        head = b"Content-Type: " + ctype.encode("latin-1") + b"\r\n\r\n"
    except UnicodeEncodeError:
        return None
    message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(head + body)
    if not message.is_multipart() or not message.get_boundary():
        return None
    parts: list[Part] = []
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if isinstance(name, tuple):
            name = email.utils.collapse_rfc2231_value(name)
        payload = part.get_payload(decode=True)
        parts.append(Part(name=name, filename=part.get_filename(),
                          payload=payload if isinstance(payload, bytes) else b""))
    return parts


def docx_text(content: bytes, max_chars: int) -> str | None:
    """A .docx's text with its paragraphs and tables in DOCUMENT order, as
    output/house.py walks the body, so a table stays under the heading it sits
    under. The case-document reader puts every table after every paragraph.
    None when the file cannot be read."""
    try:
        document = docx.Document(io.BytesIO(content))
        lines: list[str] = []
        for element in document.element.body.iterchildren():
            tag = element.tag.split("}")[-1]
            if tag == "p":
                lines.append(Paragraph(element, document).text)
            elif tag == "tbl":
                for row in Table(element, document).rows:
                    lines.append(" | ".join(cell.text for cell in row.cells))
    except Exception:
        return None
    return "\n".join(lines)[:max_chars]


_PARAGRAPHS = re.compile(r"\n(?:[^\S\n]*\n)+")


def _cut(line: str, size: int) -> list[tuple[str, str]]:
    """A line longer than `size`, cut at the last whitespace before it or hard
    at `size`: each piece with the joiner that puts the line back together."""
    out: list[tuple[str, str]] = []
    joiner = ""
    while len(line) > size:
        at = next((i for i in range(size, 0, -1) if line[i].isspace()), 0)
        if at:
            out.append((joiner, line[:at]))
            joiner, line = line[at], line[at + 1:]
        else:
            out.append((joiner, line[:size]))
            joiner, line = "", line[size:]
    if line:
        out.append((joiner, line))
    return out


def chunks(text: str, size: int) -> list[str]:
    """`text` in pieces of at most `size` characters, for one notes call each:
    split at blank lines first, then at single newlines, and a line that is
    still too long at its last whitespace before the size, or hard at it."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    units: list[tuple[str, str]] = []
    for paragraph in _PARAGRAPHS.split(text):
        paragraph = paragraph.strip("\n")
        if not paragraph.strip():
            continue
        if len(paragraph) <= size:
            units.append(("\n\n", paragraph))
            continue
        first_line = True
        for line in paragraph.split("\n"):
            if not line.strip():
                continue
            for index, (joiner, piece) in enumerate(_cut(line, size)):
                if index == 0:  # a line starts after a newline, a paragraph after two
                    joiner = "\n\n" if first_line else "\n"
                units.append((joiner, piece))
            first_line = False
    out: list[str] = []
    current = ""
    for joiner, piece in units:
        if current and len(current) + len(joiner) + len(piece) <= size:
            current += joiner + piece
        else:
            if current:
                out.append(current)
            current = piece
    if current:
        out.append(current)
    return out
