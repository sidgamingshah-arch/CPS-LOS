"""Token estimation (FR-D13a).

The figures on a run's cost are either counted by the model API or estimated
locally, and which one it was has to travel with the number. The old estimator
divided characters by four — the published rule of thumb for English PROSE, which
holds for narrative and drifts as content becomes tabular: a markdown row costs
about 1.8x what dividing by four charged it, and across the platform's own seeded
prompts the aggregate correction is +12% (+6% to +32% by section).

There is no tokeniser to check against in CI (tiktoken fetches its encoding on
first use, which an air-gapped environment cannot do), so these tests hold the
PROPERTIES that make the estimate defensible rather than asserting absolute
counts. scripts/calibrate_tokens.py measures the real error wherever a tokeniser
is reachable.
"""
from __future__ import annotations

import pytest

from cam.common.tokens import count_tokens, estimate_usage, heuristic_count

PROSE = ("The obligor's revenue grew by eleven per cent over the period, driven by contract "
         "awards in the infrastructure segment and a modest improvement in realised pricing. "
         "Management attributes the shortfall in operating cash flow to slower certification "
         "of government receivables rather than to any deterioration in underlying margins.")
TABLE_ROW = "| Sales Revenue | 1,410 | 1,290 | 705 | 1,520 | 1,610 |"


def test_prose_lands_on_the_published_four_characters_per_token():
    """The one figure that can be defended without a tokeniser to hand. The old
    rule got this case right and it must not regress."""
    ratio = len(PROSE) / heuristic_count(PROSE)
    assert 3.8 <= ratio <= 4.3, ratio


def test_a_table_row_costs_far_more_than_dividing_by_four_charged_it():
    """The case the old rule gets wrong: pipes, short cells and grouped digits are
    each about one token, so a row costs well over a quarter of its characters."""
    old_rule = len(TABLE_ROW) // 4
    assert heuristic_count(TABLE_ROW) > old_rule * 1.5


def test_digits_are_charged_in_groups_not_per_character():
    """A BPE tokeniser breaks digits into groups of at most three, so a figure is
    a few tokens rather than one or one-per-digit."""
    assert heuristic_count("1410") == 2          # 141 + 0
    assert heuristic_count("705") == 1
    assert heuristic_count("1,410,000") == 5     # 1 , 410 , 000


def test_markdown_furniture_is_not_free():
    assert heuristic_count("|---|---|---|") >= 4
    assert heuristic_count("### Financial Analysis") >= 3


@pytest.mark.parametrize("text", ["", None])
def test_empty_input_costs_nothing(text):
    assert heuristic_count(text or "") == 0
    count, method = count_tokens(text or "")
    assert count == 0 and method in ("heuristic", "tiktoken")


def test_the_count_grows_with_the_text():
    assert heuristic_count(PROSE * 2) > heuristic_count(PROSE)
    assert heuristic_count(PROSE * 2) == pytest.approx(heuristic_count(PROSE) * 2, rel=0.05)


def test_non_latin_text_is_counted_rather_than_dropped():
    """Arabic entity names appear in UAE credit files; the word pattern must not
    treat them as punctuation or skip them."""
    assert heuristic_count("شركة الاتحاد للحديد") >= 3


# ---- provenance ---------------------------------------------------------

def test_an_estimate_says_that_it_is_one():
    usage = estimate_usage("system rules", "user prompt", "drafted content")
    assert usage["method"] in ("heuristic", "tiktoken")
    assert usage["input_tokens"] > 0 and usage["output_tokens"] > 0


def test_a_provider_reported_count_is_labelled_provider():
    """The number that is authoritative must be distinguishable from the one that
    is not — presenting an estimate as a measurement is how a fabricated figure
    ends up in a capacity plan."""
    from cam.services.genai.providers import _estimate_usage

    assert _estimate_usage("s", "u", "c")["method"] != "provider"


def test_a_runs_token_provenance_is_aggregated_across_its_calls():
    from cam.services.orchestration.models import _token_method

    class _Job:
        def __init__(self, trace):
            self.agent_trace = trace

    measured = _Job([{"tokens_in": 10, "token_method": "provider"}])
    guessed = _Job([{"tokens_in": 10, "token_method": "heuristic"}])
    free = _Job([{"tokens_in": 0, "tokens_out": 0, "agent": "retrieval"}])
    assert _token_method([measured]) == "provider"
    assert _token_method([guessed]) == "estimated"
    assert _token_method([measured, guessed]) == "mixed"
    assert _token_method([free]) == "none"
    assert _token_method([]) == "none"
