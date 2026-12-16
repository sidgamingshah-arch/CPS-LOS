"""FR-D04 enforcement backstop: after generation, every significant numeric
token in the output must be traceable to the grounding material (or the
resolved case placeholders). Untraceable figures are flagged — they surface in
the run record and the data-gap trailer, never silently accepted.

This is a deterministic heuristic complement to the prompt-level standing
rules, not a replacement for analyst review (the HITL controls in FR-E06). What
counts as a figure lives in cam.common.numbers, shared with the figure-level
citation pass so the two can never disagree about it.
"""
from __future__ import annotations

# re-exported: several callers and tests import these from here
from cam.common.numbers import (  # noqa: F401
    NUMBER_RE,
    ORDERED_LIST_RE,
    extract_numbers,
)


def untraceable_numbers(output: str, grounding_texts: list[str],
                        extra_context: str = "") -> list[str]:
    source_numbers: set[str] = set()
    for text in [*grounding_texts, extra_context]:
        source_numbers |= extract_numbers(text)
    return sorted(extract_numbers(output) - source_numbers)
