"""What counts as a figure, and how one is normalised for comparison.

Two things depend on this and must not disagree: the no-fabrication backstop
(genai/trace.py), which flags figures absent from the sources, and figure-level
citations (common/citations.py), which trace figures back to the facts behind
them. If one counted "3 years" as a figure and the other did not, a section could
report a number as untraceable and as uncited-because-not-a-figure at the same
time.
"""
from __future__ import annotations

import re

NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?%?")
ORDERED_LIST_RE = re.compile(r"^\s{0,3}\d+\.\s", re.MULTILINE)

# A word character IMMEDIATELY before a number means the digits belong to an
# identifier or a period label, not to a measurement: `FY2023`, `H1`, `IAA2`,
# `GASG_covenant_certificate_Jun2025.txt`. An underscore immediately AFTER says
# the same thing from the other side (`GASG_interim_H1_2025.txt`).
IDENTIFIER_CHAR_RE = re.compile(r"[A-Za-z_]")

# A one-digit whole number ("3 years", a list level) matches everything and
# evidences nothing, so it is not a figure for either purpose. A single digit
# WRITTEN AS a measurement is: "2.0x" of leverage and "8%" of margin are figures a
# memo is accountable for, and treating them as noise exempted them from the
# no-fabrication backstop as well as from citation.
MIN_DIGITS = 2


def normalise_number(token: str) -> str:
    """Canonical value form: thousands separators, a percent sign and trailing
    decimal zeroes are presentation, not value.

    `4,210`, `4210` and `4210.0` are one figure and must trace to one fact; so are
    `5.8` and `5.80`. Stripping ALL trailing decimal zeroes rather than just a
    single ".0" is what makes a memo writing "5.80x" reach a source stating "5.8".
    Precision is not lost by this — the citation pass reads it from the token as
    written (see printed_places).
    """
    token = token.replace(",", "").rstrip("%").rstrip(".")
    if "." in token:
        token = token.rstrip("0").rstrip(".")
    return token or "0"


def is_figure(raw_token: str) -> bool:
    """Whether a matched token is a figure worth tracing.

    Two digits, or a decimal point or percent sign — the punctuation is the
    author saying "this is a measurement", which a bare digit does not.
    """
    if "." in raw_token or "%" in raw_token:
        return True
    return len(normalise_number(raw_token).replace(".", "")) >= MIN_DIGITS


def strip_list_markers(text: str) -> str:
    """`1.` opening a markdown list item is a list level, not a figure."""
    return ORDERED_LIST_RE.sub("", text or "")


def is_standalone(text: str, start: int, end: int) -> bool:
    """Whether the number at ``text[start:end]`` is a figure in the prose rather
    than digits inside an identifier or a period label.

    A section's grounding line lists filenames —
    `covenant_compliance_certificate:GASG_covenant_certificate_Jun2025.txt` — and
    a spread quotes comparatives as `FY2023`. Counted as figures, those are
    reported as untraceable (no fact says "2025" on its own) and offered for
    citation, which is noise in both directions: a reviewer is told a memo has
    seven unsupported numbers when it has none, and the digits inside half a
    filename invite a click that can never land.

    Measured over the demonstrator corpus (448 KB of drafted sections, extracted
    facts and source documents), the word-character-before test accounts for every
    one of the 1,039 rejections — `FY2023` comparatives and filename fragments. A
    trailing-unit exemption is therefore not needed and deliberately absent:
    `512.0mn`, `74bps` and `2.99x` are figures, and a rule that dropped them would
    exempt a real number from the no-fabrication backstop to suppress a citation
    nobody wanted.

    A number written bare in prose is untouched — "in 2023 the group refinanced"
    still cites, and the arithmetic search keeps years out separately (see
    ``citations._is_year``).
    """
    before = text[start - 1:start] if start else ""
    if before and IDENTIFIER_CHAR_RE.match(before):
        return False
    return text[end:end + 1] != "_"


def raw_figure_tokens(text: str) -> list[str]:
    """Figures AS WRITTEN, in order — thousands separators and trailing decimal
    zeroes intact. The citation pass needs the printed form: how precisely a
    figure was written is what sets the tolerance for reproducing it."""
    text = strip_list_markers(text)
    return [m.group() for m in NUMBER_RE.finditer(text)
            if is_figure(m.group()) and is_standalone(text, m.start(), m.end())]


def figure_tokens(text: str) -> list[str]:
    """Normalised figures in order of appearance, duplicates kept.

    Order matters to the citation pass: an evidence list should read down the
    section the way the section reads.
    """
    return [normalise_number(m) for m in raw_figure_tokens(text)]


def extract_numbers(text: str) -> set[str]:
    """The distinct figures in a text."""
    return set(figure_tokens(text))
