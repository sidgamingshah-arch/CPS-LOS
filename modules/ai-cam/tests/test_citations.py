"""Figure-level citations: every number in a drafted section traced to the facts
behind it, with computed figures traced to the statements they are computed FROM.

The value of this is entirely in its precision. A citation that points at the
wrong sentence is worse than no citation, because a reviewer stops looking. So
these tests hold the two things that make it trustworthy: the tolerance is the
figure's own printed precision (not an epsilon), and a derivation is searched
within one source document before the section as a whole.
"""
from __future__ import annotations

from cam.common.citations import cite_figures, citation_summary, printed_places
from cam.common.numbers import extract_numbers, is_figure

# One interim statement, as the extraction agent would return it.
INTERIM = [
    {"item": "Total Debts (External)", "value": "705.0", "unit": "AED'M",
     "source": "interim_financials:H1-2025", "quote": "Total Debts (External) 705.0"},
    {"item": "EBITDA", "value": "290.0", "unit": "AED'M",
     "source": "interim_financials:H1-2025", "quote": "EBITDA 290.0 (H1 2025)"},
    {"item": "Cash and marketable securities", "value": "85.0", "unit": "AED'M",
     "source": "interim_financials:H1-2025", "quote": "Cash and marketable securities 85.0"},
    {"item": "Gross interest expense", "value": "50.0", "unit": "AED'M",
     "source": "interim_financials:H1-2025", "quote": "Gross interest expense 50.0"},
]
AUDITED = [
    {"item": "Sales Revenue", "value": "1240.0", "unit": "AED'M",
     "source": "audited_financials:FY2024", "quote": "Sales Revenue 1,240.0 (FY2023: 1,105.0)"},
]
FACTS = INTERIM + AUDITED


def _by_figure(content, facts=FACTS, grounding=None):
    return {c["figure"]: c for c in cite_figures(content, facts, grounding)}


# ------------------------------------------------------------------ quoted

def test_a_figure_lifted_from_a_source_cites_that_source():
    cite = _by_figure("Revenue of AED'M 1,240.0 for the year.")["1240"]
    assert cite["kind"] == "quoted"
    assert FACTS[cite["fact_indexes"][0]]["source"] == "audited_financials:FY2024"
    assert "Sales Revenue 1,240.0" in FACTS[cite["fact_indexes"][0]]["quote"]


def test_presentation_differences_are_the_same_figure():
    """`4,210`, `4210` and `4210.0` are one figure and must reach one fact —
    otherwise a thousands separator loses a citation."""
    facts = [{"item": "Revenue", "value": "4210.0", "unit": "Cr", "source": "a:1",
              "quote": "Revenue was Rs. 4,210 crore"}]
    for written in ("4,210", "4210", "4210.0"):
        assert _by_figure(f"Revenue {written} crore.", facts)["4210"]["kind"] == "quoted"


def test_a_figure_inside_a_quote_counts_even_when_it_is_not_the_fact_value():
    """The prior-year comparative sits in the quote, not in `value`. A memo citing
    it is citing the file, so it must resolve."""
    cite = _by_figure("Revenue fell from 1,105.0 in FY2023.")["1105"]
    assert cite["kind"] == "quoted"
    assert FACTS[cite["fact_indexes"][0]]["item"] == "Sales Revenue"


# ----------------------------------------------------------------- derived

def test_a_computed_ratio_cites_the_statements_it_is_computed_from():
    cite = _by_figure("Gross leverage stands at 2.43x.")["2.43"]
    assert cite["kind"] == "derived"
    top = cite["derivations"][0]
    assert top["operation"] == "ratio" and top["expression"] == "705 / 290"
    assert [FACTS[i]["item"] for i in top["fact_indexes"]] == \
        ["Total Debts (External)", "EBITDA"]
    assert top["same_source"] and top["same_unit"]


def test_net_of_cash_leverage_needs_three_operands_and_gets_them():
    """(debt − cash) / EBITDA is the most common computed figure in a credit memo
    and the one a pairs-only search cannot reach."""
    cite = _by_figure("Net leverage of 2.14x.")["2.14"]
    assert cite["kind"] == "derived"
    top = cite["derivations"][0]
    assert top["operation"] == "net_ratio" and top["expression"] == "(705 − 85) / 290"
    assert [FACTS[i]["item"] for i in top["fact_indexes"]] == \
        ["Total Debts (External)", "Cash and marketable securities", "EBITDA"]


def test_a_percentage_margin_is_derived_and_reports_what_it_crossed():
    """Interim EBITDA over audited revenue is a real thing an analyst writes and a
    real thing a reviewer should notice, so it resolves — and says it crossed two
    documents."""
    cite = _by_figure("EBITDA margin of 23.4%.")["23.4"]
    assert cite["kind"] == "derived"
    top = cite["derivations"][0]
    assert top["operation"] == "percent" and top["expression"] == "290 / 1240 × 100"
    assert top["same_source"] is False


def test_interest_cover_derives_as_a_within_document_ratio():
    cite = _by_figure("Interest cover of 5.80x.")["5.8"]
    assert cite["kind"] == "derived"
    assert cite["derivations"][0]["expression"] == "290 / 50"


# ------------------------------------------------- precision is the tolerance

def test_the_printed_precision_sets_the_tolerance():
    assert printed_places("2.43") == 2
    assert printed_places("2.0") == 1
    assert printed_places("1,240") == 0
    # a trailing printed zero is precision, not noise: taking it from the
    # normalised key ("2.0" -> "2") would compare at whole numbers and admit 2.4
    assert printed_places("2.0") != printed_places("2")


def test_a_figure_close_to_the_arithmetic_is_not_a_match():
    """705/290 = 2.43103…, so 2.43 matches and 2.44 does not. Nothing in the file
    supports 2.44, and saying it is "derived from" debt over EBITDA would be a
    false citation — the worst outcome available."""
    assert _by_figure("Leverage 2.44x.")["2.44"]["kind"] == "unattributed"


def test_a_coarsely_printed_figure_is_not_matched_at_a_looser_precision():
    """705/290 rounds to 2 at whole-number precision. A memo that writes "2.0x"
    has claimed one decimal, so the candidate must round to 2.0, which 2.431 does
    not."""
    assert _by_figure("Leverage 2.0x.")["2"]["kind"] == "unattributed"


def test_the_tightest_precision_in_the_section_governs():
    """A section printing both "2.4x" and "2.43x" has claimed two decimals
    somewhere; the looser reading would admit a candidate the tighter rejects."""
    cite = _by_figure("Leverage 2.4x, precisely 2.43x.")
    assert cite["2.43"]["kind"] == "derived"
    # 2.4 is its own figure and 705/290 rounds to 2.4 at one decimal
    assert cite["2.4"]["kind"] == "derived"


# ------------------------------------------------------------ unattributed

def test_a_figure_nothing_supports_is_reported_as_unattributed():
    cite = _by_figure("The committee approved 987.6 of headroom.")["987.6"]
    assert cite["kind"] == "unattributed"
    assert cite["in_sources"] is False


def test_a_figure_in_the_file_but_not_extracted_is_distinguished():
    """A retrieval or extraction shortfall is not a fabrication, and conflating
    them would make the no-fabrication signal untrustworthy."""
    cite = _by_figure("Capacity utilisation reached 82%.", grounding={"82"})["82"]
    assert cite["kind"] == "unattributed"
    assert cite["in_sources"] is True


# --------------------------------------------------------------- ambiguity

def test_more_than_one_combination_is_flagged_rather_than_hidden():
    """With two facts of 100 and 200 in one document, 2 is 200/100 and also
    300 − 298 elsewhere. Where several combinations reproduce a figure the
    reviewer must look, so the count travels with the citation."""
    facts = [{"item": "A", "value": "100", "unit": "m", "source": "d:1", "quote": "A 100"},
             {"item": "B", "value": "200", "unit": "m", "source": "d:1", "quote": "B 200"},
             {"item": "C", "value": "400", "unit": "m", "source": "d:1", "quote": "C 400"}]
    # 2.0 = 200/100 and = 400/200
    cite = _by_figure("Ratio of 2.0.", facts)["2"]
    assert cite["kind"] == "derived"
    assert cite["ambiguous"] is True and cite["derivation_count"] >= 2


def test_a_within_document_derivation_beats_a_cross_document_one():
    """Searching one document first is what keeps the answer usable: a genuine
    ratio's inputs come off one statement, and the per-document operand pool is a
    fraction of the section's."""
    facts = [{"item": "Debt", "value": "705.0", "unit": "m", "source": "interim:H1",
              "quote": "Debt 705.0"},
             {"item": "EBITDA", "value": "290.0", "unit": "m", "source": "interim:H1",
              "quote": "EBITDA 290.0"},
             # the same arithmetic is available across documents, and must lose
             {"item": "Other debt", "value": "705.0", "unit": "m", "source": "audited:FY24",
              "quote": "Other debt 705.0"}]
    top = _by_figure("Leverage 2.43x.", facts)["2.43"]["derivations"][0]
    assert top["same_source"] is True
    assert {facts[i]["source"] for i in top["fact_indexes"]} == {"interim:H1"}


# ---------------------------------------------------- shape and consistency

def test_the_summary_counts_what_a_reviewer_needs_to_know():
    cites = cite_figures(
        "Revenue 1,240.0 and EBITDA 290.0 give leverage of 2.43x; headroom 987.6.", FACTS)
    assert citation_summary(cites) == {"figures": 4, "quoted": 2, "derived": 1,
                                       "unattributed": 1,
                                       # the subset of `unattributed` whose only
                                       # source is outside the bank's file. Zero
                                       # here: this fixture has no external
                                       # grounding at all (ADR-0026).
                                       "external_only": 0, "ambiguous": 0}


def test_figures_are_keyed_not_positioned_so_editing_cannot_misalign_them():
    """A citation index keyed by the figure survives an analyst's edit; a character
    offset would point into the middle of a word after the first insertion."""
    cites = cite_figures("Leverage 2.43x.", FACTS)
    edited = cite_figures("Leverage, after review, remains 2.43x — see below.", FACTS)
    assert cites[0]["figure"] == edited[0]["figure"] == "2.43"
    assert cites[0]["derivations"] == edited[0]["derivations"]


def test_a_single_digit_is_not_a_figure_but_a_measurement_is():
    """"3 years" and a markdown list level are noise; "2.0x" of leverage and "8%"
    of margin are figures the memo is accountable for — and were previously exempt
    from the no-fabrication backstop as well as from citation."""
    assert not is_figure("3")
    assert is_figure("2.0") and is_figure("8%") and is_figure("12")
    # kept as figures, keyed by canonical value ("2.0" and "2.00" are one figure)
    assert extract_numbers("1. First item over 3 years at 8% on 2.0x") == {"8", "2"}


def test_an_empty_or_factless_section_cites_nothing_and_does_not_fail():
    assert cite_figures("", FACTS) == []
    assert [c["kind"] for c in cite_figures("Leverage 2.43x.", [])] == ["unattributed"]


# ------------------------------------------- guards found by running it for real

def test_digits_inside_an_identifier_or_period_label_are_not_figures():
    """Seven "unattributed" figures in the live memo were all the same artefact: a
    year inside a filename in the machine-generated grounding line
    (`..._Jun2025.txt`), plus `FY2023` comparatives in the spreads. Counted as
    figures they read as unsupported numbers a reviewer must chase, and the mark-up
    invited a click that could never land.

    The rule lived in the SPA, which marks the prose, but not in the tokeniser,
    which counts. Both now read cam.common.numbers.is_standalone."""
    grounding = ("Assessment grounded on the following sources: "
                 "covenant_compliance_certificate:GASG_covenant_certificate_Jun2025.txt, "
                 "interim_financials:GASG_interim_H1_2025.txt.")
    assert extract_numbers(grounding) == set()
    assert extract_numbers("Revenue 1,240.0 (FY2023: 1,105.0)") == {"1240", "1105"}
    # ...and a trailing unit is the opposite case: these must stay figures, or a
    # real number escapes the no-fabrication backstop to suppress a stray citation
    assert extract_numbers("Debt 512.0mn at 2.99x, priced at 74bps") \
        == {"512", "2.99", "74"}
    # a year written bare in the prose is still a figure, still citable
    assert extract_numbers("refinanced in 2023") == {"2023"}
    # a figure opening a line is not judged by the previous line's last character
    assert extract_numbers("Total Debts (External)\n1,150.0") == {"1150"}


def test_a_year_is_never_explained_by_arithmetic():
    """The first live run reported "2024 = 2025 − 1.25", pairing a covenant test
    date with a covenant strike. The arithmetic was true, the claim was
    meaningless, and one citation like that costs the reviewer's trust in every
    other one on the page. Years stay citable by quote; they leave the arithmetic."""
    facts = [{"item": "Test date: 30 June 2025", "value": "2025", "unit": "",
              "source": "covenant_certificate:Jun2025", "quote": "Test date: 30 June 2025"},
             {"item": "DSCR covenant", "value": "1.25", "unit": "x",
              "source": "covenant_certificate:Jun2025",
              "quote": "Debt Service Cover Ratio 1.55x, covenant not less than 1.25x"}]
    # written bare in the prose: `FY2024` is a period label, not a figure at all
    cite = _by_figure("Reviewed for the year to 2024 against the covenant.", facts)["2024"]
    assert cite["kind"] == "unattributed"
    # ...and the year itself is still citable when a source states it
    assert _by_figure("Tested at 30 June 2025.", facts)["2025"]["kind"] == "quoted"


def test_a_difference_between_unlike_quantities_is_not_offered():
    """Subtracting a ratio from a count is not a derivation. A quotient across
    units is — AED'M over tonnes is EBITDA per tonne — so the rule applies to
    difference and sum only."""
    facts = [{"item": "Headcount", "value": "1450", "unit": "staff", "source": "d:1",
              "quote": "Headcount 1,450"},
             {"item": "Leverage", "value": "3.5", "unit": "x", "source": "d:1",
              "quote": "Leverage 3.5x"}]
    assert _by_figure("A figure of 1446.5 appears.", facts)["1446.5"]["kind"] == "unattributed"
    # the same two facts DO form a legitimate cross-unit quotient
    assert _by_figure("Ratio 414.29 per turn.", facts)["414.29"]["kind"] == "derived"


def test_two_sources_for_one_operand_is_one_derivation_not_two():
    """Otherwise the ambiguity warning fires on its first outing, on a figure that
    has exactly one explanation."""
    facts = [{"item": "Debt (balance sheet)", "value": "705.0", "unit": "m", "source": "d:1",
              "quote": "Debt 705.0"},
             {"item": "Debt (notes)", "value": "705.0", "unit": "m", "source": "d:1",
              "quote": "Total borrowings 705.0"},
             {"item": "EBITDA", "value": "290.0", "unit": "m", "source": "d:1",
              "quote": "EBITDA 290.0"}]
    cite = _by_figure("Leverage 2.43x.", facts)["2.43"]
    assert cite["kind"] == "derived"
    assert [d["expression"] for d in cite["derivations"]] == ["705 / 290"]
    assert cite["ambiguous"] is False


def test_an_unstated_unit_does_not_block_the_arithmetic():
    """The unit rule rejects operands whose units DIFFER, not operands whose units
    are unknown. Requiring a unit to be present blocked every difference whenever
    the extraction agent left the field empty — which killed net leverage, the most
    common computed figure in a credit memo, on facts that were otherwise a perfect
    match. The year guard is what stops the nonsense this rule was written for."""
    facts = [{"item": "Total Debts (External)", "value": "705.0", "unit": "",
              "source": "audited:FY2024", "quote": "Total Debts (External) 705.0"},
             {"item": "Cash and marketable securities", "value": "85.0", "unit": "",
              "source": "audited:FY2024", "quote": "Cash and marketable securities 85.0"},
             {"item": "EBITDA", "value": "210.0", "unit": "",
              "source": "audited:FY2024", "quote": "EBITDA 210.0"}]
    cite = _by_figure("Net leverage of 2.95x.", facts)["2.95"]
    assert cite["kind"] == "derived"
    assert cite["derivations"][0]["expression"] == "(705 − 85) / 210"
    # and stated-but-different units are still refused
    mixed = [{**facts[0], "unit": "AED'M"}, {**facts[1], "unit": "tonnes"}, facts[2]]
    assert _by_figure("A figure of 2.95 appears.", mixed)["2.95"]["kind"] == "unattributed"


def test_a_day_of_the_month_is_never_an_operand():
    """A live run offered "(520 − 31) / 210" — total equity less a calendar day —
    as a second explanation for net leverage, because "year ended 31 December 2024"
    put a 31 in the operand pool. The guard needs a month standing next to the
    number, so a fact genuinely reporting 31 of something is unaffected."""
    facts = [{"item": "Total Equity", "value": "520.0", "unit": "m", "source": "d:1",
              "quote": "Total Equity 520.0"},
             {"item": "Report for the year ended 31 December 2024", "value": "31", "unit": "",
              "source": "d:1", "quote": "Report for the year ended 31 December 2024"},
             {"item": "EBITDA", "value": "210.0", "unit": "m", "source": "d:1",
              "quote": "EBITDA 210.0"}]
    assert _by_figure("A figure of 2.33 appears.", facts)["2.33"]["kind"] == "unattributed"
    # a real quantity of 31 stays usable
    real = [facts[0], {**facts[1], "item": "Retention receivables", "value": "31",
                       "unit": "m", "quote": "Retention receivables 31"}, facts[2]]
    assert _by_figure("A figure of 2.33 appears.", real)["2.33"]["kind"] == "derived"


def test_units_not_stated_is_not_units_differ():
    """Reporting only `same_unit` collapsed "stated and different" with "not
    stated", so the panel told a reviewer that operands "are stated in different
    units" about facts carrying no unit at all."""
    quiet = [{"item": "Debt", "value": "705.0", "unit": "", "source": "d:1", "quote": "Debt 705.0"},
             {"item": "EBITDA", "value": "290.0", "unit": "", "source": "d:1",
              "quote": "EBITDA 290.0"}]
    top = _by_figure("Leverage 2.43x.", quiet)["2.43"]["derivations"][0]
    assert top["same_unit"] is False and top["units_differ"] is False

    mixed = [{**quiet[0], "unit": "AED'M"}, {**quiet[1], "unit": "tonnes"}]
    top = _by_figure("Leverage 2.43x.", mixed)["2.43"]["derivations"][0]
    assert top["same_unit"] is False and top["units_differ"] is True

    agreed = [{**quiet[0], "unit": "AED'M"}, {**quiet[1], "unit": "AED'M"}]
    top = _by_figure("Leverage 2.43x.", agreed)["2.43"]["derivations"][0]
    assert top["same_unit"] is True and top["units_differ"] is False
