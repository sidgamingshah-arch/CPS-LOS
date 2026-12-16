"""Tiny markdown-subset block parser shared by the DOCX/PDF exporters.

Supports what generation produces: headings, bullet lists, pipe tables and
paragraphs with **bold** and *italic* spans. Deliberately not a full markdown
engine — exports must be deterministic and dependency-light.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import NamedTuple


@dataclass
class Block:
    kind: str  # heading | bullets | table | paragraph
    text: str = ""
    level: int = 0
    items: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)


def _is_table_row(line: str) -> bool:
    s = line.strip()
    return s.startswith("|") and s.endswith("|") and s.count("|") >= 2


def _is_separator_row(line: str) -> bool:
    s = line.strip().strip("|")
    return bool(s) and all(set(cell.strip()) <= set(":-") and cell.strip() for cell in s.split("|"))


def parse_blocks(markdown: str) -> list[Block]:
    blocks: list[Block] = []
    lines = (markdown or "").splitlines()
    i = 0
    para: list[str] = []

    def flush_para():
        nonlocal para
        if para:
            blocks.append(Block(kind="paragraph", text=" ".join(para).strip()))
            para = []

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            flush_para()
            i += 1
            continue
        if stripped.startswith("#"):
            flush_para()
            level = len(stripped) - len(stripped.lstrip("#"))
            blocks.append(Block(kind="heading", level=min(level, 4), text=stripped.lstrip("#").strip()))
            i += 1
            continue
        if stripped.startswith(("- ", "* ")):
            flush_para()
            items = []
            while i < len(lines) and lines[i].strip().startswith(("- ", "* ")):
                items.append(lines[i].strip()[2:].strip())
                i += 1
            blocks.append(Block(kind="bullets", items=items))
            continue
        if _is_table_row(stripped):
            flush_para()
            rows = []
            while i < len(lines) and _is_table_row(lines[i].strip()):
                row_line = lines[i].strip()
                if not _is_separator_row(row_line):
                    cells = [c.strip() for c in row_line.strip("|").split("|")]
                    rows.append(cells)
                i += 1
            if rows:
                blocks.append(Block(kind="table", rows=rows))
            continue
        para.append(stripped)
        i += 1
    flush_para()
    return blocks


class Span(NamedTuple):
    """One run of text and the emphasis it carries."""

    text: str
    bold: bool = False
    italic: bool = False


# Ordered longest-marker-first, so `***x***` is not read as `*` + `**x**`.
#
# Each marker requires a NON-SPACE character immediately inside it, which is what
# keeps a lone or arithmetic asterisk literal: `a * b` has a space after the star,
# so it never opens a span.
#
# The underscore form additionally requires a non-word character on each outside
# edge. Without that, `p2_financial_analysis` and `annual_report` — which do appear
# in generated prose — would render as italics with the underscores eaten.
_EMPHASIS = re.compile(
    r"\*\*\*(?P<bi>[^*]+?)\*\*\*"
    r"|\*\*(?P<b>[^*]+?)\*\*"
    r"|\*(?P<i>[^*\s][^*]*?)\*"
    r"|(?<![0-9A-Za-z_])_(?P<u>[^_\s][^_]*?)_(?![0-9A-Za-z_])",
    re.S,
)


def emphasis_spans(text: str) -> list[Span]:
    """Split ``a **b** and *c*`` into its runs, with the markers removed.

    Returns whole-text-as-one-plain-span when there is no emphasis, so a caller
    can always iterate the result rather than special-casing.
    """
    spans: list[Span] = []
    cursor = 0
    for m in _EMPHASIS.finditer(text or ""):
        if m.start() > cursor:
            spans.append(Span(text[cursor:m.start()]))
        if m.group("bi") is not None:
            spans.append(Span(m.group("bi"), bold=True, italic=True))
        elif m.group("b") is not None:
            spans.append(Span(m.group("b"), bold=True))
        else:
            spans.append(Span(m.group("i") or m.group("u"), italic=True))
        cursor = m.end()
    tail = (text or "")[cursor:]
    if tail:
        spans.append(Span(tail))
    return spans


def strip_emphasis(text: str) -> str:
    """The text without its markers, for the places that cannot carry runs —
    table cells, headings, and the whole PDF path."""
    return "".join(span.text for span in emphasis_spans(text))


# `<br>`, `<br/>`, `<BR />` — one line break, however a drafter spells it.
BR = re.compile(r"<\s*br\s*/?\s*>", re.I)


def cell_lines(text: str) -> list[str]:
    """A table cell split into its lines.

    The sign-off grid the format mandates is authored `**RCO**<br>Name:` and
    `seed/sections.json` pins those labels exactly, so the markup is deliberate
    (ADR-0018 normalises its spelling for that reason). Nothing rendered it:
    every committee pack went out with a signature block reading `RCO<br>Name:`
    while the analyst reviewing the memo on screen saw it correctly, because the
    SPA parses with `marked` and `<br>` is in DOMPurify's allowlist. So the
    defect was always discovered by the recipient.

    Returns at least one element, so a caller can write `lines[0]` unguarded.
    """
    parts = [part.strip() for part in BR.split(strip_emphasis(text))]
    return parts or [""]


def flatten_breaks(text: str) -> str:
    """A cell's text with its line breaks as real newlines, for the renderers
    that take multi-line strings, and for key reduction — "rco br name" matched
    none of a template's "RCO" row labels, so the sign-off grid fell to the
    whole-table positional fallback and the export was reported unclean for a
    reason that had nothing to do with the bank's template."""
    return "\n".join(cell_lines(text))
