"""Source locators: which pages, sheets or retrieved chunks of a document a
drafted section rests on.

Pure and deterministic (no I/O, no model calls) so it is unit tested directly,
like its neighbour ``chunking`` — whose chunk offsets are what this reads.

A locator never claims more precision than the evidence carries, which is
ADR-0009's rule for figures applied to prose: pages when a page map pins the
offsets, chunks when retrieval narrowed the document, and "whole document" when
the section was grounded on the whole of it. "Probably page 4" is the one answer
a credit file cannot use, so every unpinnable case lands on the whole document
rather than on a guess.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Sequence

# The locator kinds, in descending order of precision. `passages` names the
# 1-based passage numbers of a document without pages, the numbers the reading
# pass and the passages sent use (D-19); `chunks` is the retrieval index's own
# ordinals, kept for old entries.
KIND_PAGES = "pages"
KIND_PASSAGES = "passages"
KIND_CHUNKS = "chunks"
KIND_WHOLE = "whole"

WHOLE_DOCUMENT = "whole document"

# A page RANGE, not a hyphenated compound.
_EN_DASH = "–"

# Units with a conventional abbreviation; anything else pluralises with an "s".
_UNIT_FORMS = {"page": ("p.", "pp.")}

# A page's label (a workbook sheet's title) is at most this long, the length a
# reading mark's label may have.
LABEL_CHARS = 120


def plain_label(text: object) -> str:
    """A sheet's title as a page label: one line, control and format characters
    dropped, each run of spaces and line breaks one space, at most `LABEL_CHARS`
    characters. The title is the file's own words and is cited, and sent to the
    model, outside the document (VB-4). A title without any of these is kept as
    it is."""
    raw = str(text or "")[:LABEL_CHARS * 32]
    if not raw.isprintable():
        raw = "".join(ch for ch in raw
                      if ch.isspace() or unicodedata.category(ch)[0] != "C")
    return " ".join(raw.split())[:LABEL_CHARS]


def _entries(page_map: Sequence[dict] | None) -> list[dict]:
    """The usable map entries, normalised and ordered by offset.

    Sorted rather than trusted: the span arithmetic below reads each entry's
    successor to find where a page ends, so one out-of-order entry would hand
    back the wrong page number. Entries without a usable number and offset are
    dropped — a half-written map must pin nothing, not pin page None.
    """
    out: list[dict] = []
    for entry in page_map or []:
        if not isinstance(entry, dict):
            continue
        try:
            n = int(entry["n"])
            char_start = int(entry["char_start"])
        except (KeyError, TypeError, ValueError):
            continue
        # A map stored before `plain_label` was applied is read the same way.
        out.append({"n": n, "label": plain_label(entry.get("label")),
                    "char_start": max(0, char_start)})
    return sorted(out, key=lambda e: e["char_start"])


def pages_for(page_map: Sequence[dict] | None, char_start: int,
              char_end: int) -> list[int]:
    """The 1-based page numbers the span ``[char_start, char_end)`` falls in.

    ``[]`` when the document has no page map (a format with no pages, or pages
    that yielded no text) or the span is empty — in both cases the offsets pin
    no page, and the caller renders "whole document".

    A page runs from its own ``char_start`` to the next entry's. The LAST entry
    runs to the end of the text, because the map does not carry the text's
    length: a span that starts past everything mapped therefore resolves to the
    last mapped page rather than to a page number the map does not hold.
    """
    entries = _entries(page_map)
    if not entries:
        return []
    start = max(0, int(char_start or 0))
    end = int(char_end or 0)
    if end <= start:
        return []

    pages: list[int] = []
    for i, entry in enumerate(entries):
        page_start = entry["char_start"]
        if page_start >= end:
            break
        next_start = entries[i + 1]["char_start"] if i + 1 < len(entries) else None
        if next_start is not None and next_start <= start:
            continue  # the span begins after this page ends
        pages.append(entry["n"])
    return pages


def labels_for(page_map: Sequence[dict] | None,
               pages: Sequence[int] | None) -> list[str]:
    """The labels carried by ``pages``, in reading order — a workbook's sheet
    titles. ``[]`` when the map labels nothing, which is every PDF, whose pages
    are their own names.

    So a caller renders either kind of page with::

        labels = labels_for(page_map, pages)
        locator = describe(KIND_PAGES, labels or pages, None,
                           page_unit="sheet" if labels else "page")
    """
    wanted = set()
    for p in pages or []:
        try:
            wanted.add(int(p))
        except (TypeError, ValueError):
            continue
    return [e["label"] for e in _entries(page_map)
            if e["n"] in wanted and e["label"].strip()]


def describe(kind: str, pages: Sequence[int | str] | None = None,
             chunks: Sequence[dict | int] | None = None,
             page_unit: str = "page") -> str:
    """The locator as a reader sees it: ``"pp. 4–7, 12"``, ``"sheet Balance
    Sheet"``, ``"chunks 3, 7"`` or ``"whole document"``.

    Rendered once, here, and stored with the citation: the export, the
    workspace and the audit trail then cannot disagree about what a section was
    drafted from.

    Anything that names nothing — an unknown kind, or a kind with no pages or
    chunks behind it — renders as the whole document, which is the weakest claim
    available and the only honest one when the evidence pins nothing.
    """
    if kind == KIND_PAGES and pages:
        return _render_pages(pages, page_unit)
    if kind == KIND_PASSAGES and chunks:
        return _render_passages(chunks)
    if kind == KIND_CHUNKS and chunks:
        return _render_chunks(chunks)
    return WHOLE_DOCUMENT


def _unit_word(unit: str, many: bool) -> str:
    singular, plural = _UNIT_FORMS.get(unit, (unit, f"{unit}s"))
    return plural if many else singular


def _render_pages(pages: Sequence[int | str], unit: str) -> str:
    numbers: list[int] = []
    labels: list[str] = []
    for page in pages:
        if isinstance(page, int):
            numbers.append(page)
            continue
        text = str(page).strip()
        if text.isdigit():
            numbers.append(int(text))
        elif text:
            labels.append(text)

    if labels:
        # A label is a name, so it is listed as written: collapsing "Balance
        # Sheet" and "P&L" into a range would be meaningless.
        unique = list(dict.fromkeys(labels))
        return f"{_unit_word(unit, len(unique) > 1)} " + ", ".join(unique)
    if not numbers:
        return WHOLE_DOCUMENT

    ordered = sorted(set(numbers))
    spans = ", ".join(f"{a}{_EN_DASH}{b}" if a != b else str(a)
                      for a, b in _runs(ordered))
    return f"{_unit_word(unit, len(ordered) > 1)} {spans}"


def _runs(numbers: list[int]) -> list[tuple[int, int]]:
    """Consecutive pages collapsed to (first, last) pairs, so a section drafted
    off a whole statement reads "pp. 4-11" and not eight page numbers."""
    runs: list[tuple[int, int]] = []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1] = (runs[-1][0], n)
        else:
            runs.append((n, n))
    return runs


def _render_chunks(chunks: Sequence[dict | int]) -> str:
    ordinals: list[int] = []
    for chunk in chunks:
        value = chunk.get("ordinal") if isinstance(chunk, dict) else chunk
        try:
            ordinals.append(int(value))
        except (TypeError, ValueError):
            continue
    ordinals = sorted(set(ordinals))
    if not ordinals:
        return WHOLE_DOCUMENT
    # Listed, never collapsed into a range: the windows overlap and are ranked
    # independently, so "chunks 3-7" would read as one stretch of the
    # document where there are five separately ranked passages. The ordinal
    # is the one the chunk is STORED under, so a reviewer asking which passage
    # this was can be shown it.
    word = "chunks" if len(ordinals) > 1 else "chunk"
    return f"{word} " + ", ".join(str(o) for o in ordinals)


def _render_passages(numbers: Sequence[dict | int]) -> str:
    """``passage 13`` or ``passages 13–15, 20``: passage numbers of a document
    without pages, collapsed into ranges like pages, because consecutive
    passages are one stretch of the document."""
    ordered: list[int] = []
    for number in numbers:
        value = number.get("n") if isinstance(number, dict) else number
        try:
            ordered.append(int(value))
        except (TypeError, ValueError):
            continue
    ordered = sorted(set(ordered))
    if not ordered:
        return WHOLE_DOCUMENT
    spans = ", ".join(f"{a}{_EN_DASH}{b}" if a != b else str(a) for a, b in _runs(ordered))
    return f"{'passages' if len(ordered) > 1 else 'passage'} {spans}"
