"""The inline-emphasis parser both exporters share.

It gained italics because the generated body actually produces them — the
auto-generated data-gap trailer opens with `*This trailer is generated
automatically…*` and the deviations annexure closes with `_Every check and
parameter behind this table…_` — and both exporters were writing the markers
out literally, so a memo went to a credit committee with asterisks in it.

The risk in adding italics is the opposite failure: eating a marker that was
never emphasis. `p2_financial_analysis`, `annual_report` and an arithmetic
asterisk all appear in generated prose, and each one is pinned below.
"""
from __future__ import annotations

import pytest

from cam.common.markdownish import (Span, emphasis_spans, parse_blocks,
                                    strip_emphasis)


def marks(text: str) -> list[tuple[str, bool, bool]]:
    return [(s.text, s.bold, s.italic) for s in emphasis_spans(text)]


# ------------------------------------------------------------- what it resolves
@pytest.mark.parametrize("text,expected", [
    ("a **b** c", [("a ", False, False), ("b", True, False), (" c", False, False)]),
    ("*just italic*", [("just italic", False, True)]),
    ("_also italic_", [("also italic", False, True)]),
    ("***both***", [("both", True, True)]),
    ("plain", [("plain", False, False)]),
    ("", []),
])
def test_the_forms_the_generator_produces(text, expected):
    assert marks(text) == expected


def test_bold_wins_over_italic_on_a_double_marker():
    """`**x**` must not be read as `*` + `*x*` + `*` — the longest marker is
    matched first, or every bold span in the memo becomes two italic ones."""
    assert marks("**Sub-Total**") == [("Sub-Total", True, False)]


def test_the_real_trailer_line_resolves():
    line = ("*This trailer is generated automatically and discloses the inputs "
            "that were missing or unusable for this AI-assisted draft.*")
    (span,) = emphasis_spans(line)
    assert span.italic and not span.bold
    assert span.text.startswith("This trailer") and "*" not in span.text


def test_the_real_deviations_footer_resolves():
    line = ("_Every check and parameter behind this table, with its outcome and "
            "the master or uploaded sheet it came from, is set out in the Policy "
            "& RAC Deviations annexure._")
    (span,) = emphasis_spans(line)
    assert span.italic and "_" not in span.text


# --------------------------------------------------------- what it leaves alone
@pytest.mark.parametrize("text", [
    "the p2_financial_analysis section",           # a section code in prose
    "grounded on annual_report and cbrb_report",   # doctype codes
    "_gaps and _deviations are appended",          # the platform's own codes
    "a * b * c",                                   # spaced asterisks
    "AED 5*3 units",                               # arithmetic
    "utilisation 68% * 0.5",
    "an unclosed *marker stays",
    "trailing underscore_",
])
def test_a_marker_that_is_not_emphasis_survives_verbatim(text):
    """Eating one of these is worse than leaving an asterisk visible: the reader
    cannot tell that `p2_financial_analysis` lost two characters."""
    assert strip_emphasis(text) == text
    assert marks(text) == [(text, False, False)]


def test_snake_case_is_not_italics_even_with_two_tokens():
    """Two snake_case tokens on one line put an underscore on each side of a
    plausible span — the word-boundary rule is what refuses it."""
    text = "compare annual_report against financial_spreads"
    assert strip_emphasis(text) == text


# -------------------------------------------------------------- strip_emphasis
def test_stripping_keeps_every_character_that_was_not_a_marker():
    assert strip_emphasis("a **b** and *c* and ***d***") == "a b and c and d"


def test_stripping_is_exactly_the_spans_rejoined():
    """The two entry points share one parser, so a form one handles and the other
    does not is impossible by construction. Asserted rather than assumed."""
    for text in ["a **b**", "*i*", "_u_", "***bi***", "p2_x", "a * b", "plain"]:
        assert strip_emphasis(text) == "".join(s.text for s in emphasis_spans(text))


# ---------------------------------------------------- the block parser is intact
def test_emphasis_does_not_disturb_block_parsing():
    """Emphasis is resolved by the renderers, not the block parser — a table row
    or heading still arrives with its markers for the renderer to handle."""
    blocks = parse_blocks("### *Heading*\n\n| A | B |\n|---|---|\n| **x** | 1 |\n\nA *para*.")
    kinds = [b.kind for b in blocks]
    assert kinds == ["heading", "table", "paragraph"], kinds
    assert blocks[1].rows[1] == ["**x**", "1"]


def test_a_span_defaults_to_plain():
    assert Span("x") == ("x", False, False)
