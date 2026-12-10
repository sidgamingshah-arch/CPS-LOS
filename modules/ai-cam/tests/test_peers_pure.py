"""Portfolio peers, the pure half (ADR-0050): reading a signed Financial Analysis
table, choosing peers, and writing the comparison block.

Every name here is invented (D-6). Nothing here calls a model or a service.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from cam.common import peers as P
from cam.common import structure

SUBJECT = "Alpha Test Steel LLC"

FA_ROWS = """\
| Sales Revenue | 700.0 | 760.5 | {rev} | 850.0 | 900.0 |
| EBITDA | 90.0 | 101.0 | {ebitda} | 120.0 | 125.0 |
| Net Profit | 30.0 | 35.0 | 41.2 | 45.0 | 50.0 |
| Tangible Net Worth | 250.0 | 270.0 | 290.0 | 300.0 | 320.0 |
| Total Debts (External) | 380.0 | 420.0 | 449.7 | 440.0 | 430.0 |
| Total Lease-adjusted Debt (if applicable) | [not provided] | [not provided] | [not provided] | [not provided] | [not provided] |
| Ending Cash + Mkt Securities | 30.0 | 35.0 | 58.0 | 60.0 | 62.0 |
| Total Assets | 900.0 | 950.0 | 1,010.0 | 1,050.0 | 1,100.0 |
| Net Operating Cash Flow (NOCF) | 40.0 | 45.0 | 60.0 | 62.0 | 64.0 |
| Capex | (20.0) | (25.0) | (30.0) | (30.0) | (30.0) |
| Working Capital Days (AR Days + Inventory Days − Supplier's Credit) | 100 | 98 | {wc} | 95 | 94 |
| Gross Leverage (Debt/EBITDA) (x) | 4.22x | 4.16x | {gross} | 3.67x | 3.44x |
| Net Leverage (Debt − Cash / EBITDA) (x) | 3.89x | 3.81x | 3.40x | 3.17x | 2.94x |
| Interest Cover Ratio (x) | 2.80x | 2.90x | {icr} | 3.30x | 3.50x |
| Debt Service Cover Ratio (x) | 1.10x | 1.20x | 1.25x | 1.30x | 1.35x |
| Gearing (Total Liabilities inc contingencies esp for contractors) / Total Equity | 1.9x | 1.8x | {gearing} | 1.7x | 1.6x |
| Sector Specific Metrics (add as appropriate) |  |  |  |  |  |
| – EBITDA margin | 12.9% | 13.3% | 99.9% | 14.1% | 13.9% |
| Covenant Compliance (add as appropriate) |  |  |  |  |  |
"""

HEADER = "| USD'M | FY22 Audited | FY23 Audited | FY24 Audited | FY25 Forecast | FY26 Forecast |"


def fa_block(rev="812.0", ebitda="115.3", wc="96", gross="3.90x", icr="3.10x",
             gearing="180%", header=HEADER, basis="Consolidated basis.") -> str:
    return (f"{basis}\n\n{header}\n|---|---|---|---|---|---|\n"
            "| AED Currency @ Exchange Rate: 3.6725 |  |  |  |  |  |\n"
            + FA_ROWS.format(rev=rev, ebitda=ebitda, wc=wc, gross=gross, icr=icr,
                             gearing=gearing)
            + "\n**Performance drivers** — volumes rose.\n")


# ---------------------------------------------------------------- reading a table
def test_the_latest_audited_column_is_read_and_forecasts_are_not():
    reading, reason = P.read_block(fa_block())
    assert reason == ""
    assert reading["column"] == "FY24 Audited" and reading["fiscal_year"] == 2024
    assert reading["basis"] == "consolidated"
    f = reading["figures"]
    assert f["revenue"] == "812.0" and f["ebitda"] == "115.3"
    assert f["gross_leverage"] == "3.90" and f["interest_cover"] == "3.10"
    assert f["net_leverage"] == "3.40" and f["dscr"] == "1.25"
    assert f["wc_days"] == "96" and f["total_debt"] == "449.7"


def test_gearing_written_as_a_percentage_is_read_as_a_multiple():
    reading, _ = P.read_block(fa_block(gearing="180%"))
    assert Decimal(reading["figures"]["gearing"]) == Decimal("1.8")
    reading, _ = P.read_block(fa_block(gearing="1.8x"))
    assert Decimal(reading["figures"]["gearing"]) == Decimal("1.8")


def test_the_margin_is_computed_and_a_sector_sub_row_never_overrides_it():
    reading, _ = P.read_block(fa_block(rev="812.0", ebitda="115.3"))
    # 115.3 / 812.0 = 14.199...%, and the "– EBITDA margin" sub-row says 99.9%
    assert reading["figures"]["ebitda_margin"] == "14.2"


def test_the_interim_column_is_never_the_audited_one():
    header = ("| USD'M | FY23 Audited | FY24 Audited | H1 FY25 Interim (Annualized) "
              "| FY25 Forecast | FY26 Forecast |")
    reading, _ = P.read_block(fa_block(header=header))
    assert reading["column"] == "FY24 Audited" and reading["fiscal_year"] == 2024
    # the third figure column is the interim one, so FY24 is the SECOND
    assert reading["figures"]["revenue"] == "760.5"


@pytest.mark.parametrize("label,year", [
    ("FY24 Audited", 2024), ("FY 2024 Audited", 2024), ("FY'24 Audited", 2024),
    ("FY-24 Audited", 2024), ("Audited 2023", 2023), ("FY2025 (Audited)", 2025),
    ("FYxx Audited", None), ("Audited", None)])
def test_financial_year_forms(label, year):
    assert P.fiscal_year(label) == year


@pytest.mark.parametrize("label", [
    "FY24 Unaudited", "FY24 Audited / Latest Interim", "FY25 Forecast",
    "FY24 Management Accounts", "FY24 Pro Forma Audited", "FY24 Annualised Audited"])
def test_a_column_that_is_not_plainly_audited_is_not_used(label):
    header = ["USD'M", label]
    assert P.audited_column(header) is None


def test_an_unfilled_template_has_no_audited_year():
    header = ("| USD'M | FYxx Audited | FYxx Audited | FYxx Audited / Latest Interim "
              "| FYxx Forecast | FYxx Forecast |")
    reading, reason = P.read_block(fa_block(header=header))
    assert reading is None and reason == "no_audited_year"


def test_a_block_with_no_usd_table_is_skipped_with_a_reason():
    assert P.read_block("**Performance drivers** — nothing tabled.") == (None, "no_table")


def test_the_peer_table_is_never_read_back_as_a_financial_table():
    text = ("| Portfolio peer | FY | Revenue (USD'M) |\n|---|---|---|\n"
            "| Beta Test Mills PJSC | FY24 | 500.0 |\n\n" + fa_block())
    reading, _ = P.read_block(text)
    assert reading["figures"]["revenue"] == "812.0"


def test_a_cell_saying_not_provided_is_no_figure():
    reading, _ = P.read_block(fa_block(icr="[not provided]"))
    assert "interest_cover" not in reading["figures"]


# ------------------------------------------------------------- splitting a section
def test_a_multi_party_section_splits_on_the_party_headings_only():
    content = (f"### {SUBJECT}\n\n{fa_block()}\n### Performance notes\n\nmore prose\n\n"
               f"### Beta Test Mills PJSC\n\n{fa_block(rev='500.0')}")
    blocks = P.split_blocks(content, [SUBJECT, "Beta Test Mills PJSC"])
    assert [name for name, _ in blocks] == [SUBJECT, "Beta Test Mills PJSC"]
    # a sub-heading the model wrote stays inside its party's block
    assert "Performance notes" in blocks[0][1]


def test_a_section_with_no_party_heading_is_one_block():
    assert P.split_blocks(fa_block(), [SUBJECT]) == [(None, fa_block())]


def test_party_headings_match_however_the_name_is_punctuated():
    content = f"### Alpha Test Steel L.L.C.\n\n{fa_block()}"
    assert P.split_blocks(content, ["Alpha Test Steel LLC"])[0][0] == "Alpha Test Steel L.L.C."


@pytest.mark.parametrize("a,b", [
    ("Alpha Test Steel LLC", "ALPHA TEST STEEL L.L.C."),
    ("Delta-Test Wire Co", "Delta Test Wire Co"),
    ("Gamma & Sons Test", "Gamma and Sons Test")])
def test_the_party_key_ignores_case_and_punctuation(a, b):
    assert P.party_key(a) == P.party_key(b)


def test_read_section_names_each_obligor_and_says_why_one_was_skipped():
    content = (f"### {SUBJECT}\n\n{fa_block()}\n\n### Beta Test Mills PJSC\n\n"
               "**Performance drivers** — the accounts were not provided.")
    rows, skipped = P.read_section(content, [SUBJECT, "Beta Test Mills PJSC"], SUBJECT)
    assert [r["party_name"] for r in rows] == [SUBJECT]
    assert skipped == [{"party_name": "Beta Test Mills PJSC", "reason": "no_table"}]


def test_read_section_with_one_block_belongs_to_the_borrower():
    rows, skipped = P.read_section(fa_block(), [SUBJECT], SUBJECT)
    assert [r["party_name"] for r in rows] == [SUBJECT] and skipped == []


def test_two_tables_and_no_party_headings_cannot_be_attributed():
    rows, skipped = P.read_section(fa_block() + "\n" + fa_block(rev="500.0"),
                                   [SUBJECT, "Beta Test Mills PJSC"], SUBJECT)
    assert rows == []
    assert skipped == [{"party_name": "", "reason": "tables_without_party_headings"}]


# --------------------------------------------------------------------- peer groups
def row(name, *, industry="steel", sector="manufacturing", fy=2024, signed="2026-06-01",
        case="case-other", cam=None, **figures):
    base = {"revenue": "500.0", "ebitda_margin": "11.0", "gross_leverage": "2.80",
            "net_leverage": "2.40", "interest_cover": "4.60", "dscr": "1.60",
            "gearing": "1.20", "wc_days": "71"}
    base.update({k: v for k, v in figures.items() if v is not None})
    for k in [k for k, v in figures.items() if v is None]:
        base.pop(k, None)
    return {"cam_id": cam or f"cam-{P.party_key(name)}", "case_id": case,
            "party_name": name, "party_key": P.party_key(name), "industry_code": industry,
            "sector_code": sector, "basis": "consolidated", "column": f"FY{fy % 100} Audited",
            "fiscal_year": fy, "figures": base, "signed_at": signed}


AS_OF = date(2026, 11, 15)


def group(rows, **kw):
    args = dict(industry_code="steel", sector_code="manufacturing", case_id="case-1",
                exclude_keys={P.party_key(SUBJECT)}, as_of=AS_OF)
    args.update(kw)
    return P.peer_group(rows, **args)


def test_the_industry_is_used_when_it_has_three_peers():
    rows = [row(n) for n in ("Beta Test Mills PJSC", "Gamma Test Alloys LLC",
                             "Delta Test Wire Co")]
    g = group(rows)
    assert g["level"] == "industry" and len(g["candidates"]) == 3


def test_the_sector_is_used_when_the_industry_has_fewer_than_three():
    rows = [row("Beta Test Mills PJSC"), row("Gamma Test Alloys LLC"),
            row("Epsilon Test Tubes LLC", industry="tubes")]
    g = group(rows)
    assert g["level"] == "sector" and len(g["candidates"]) == 3


def test_no_group_when_even_the_sector_has_fewer_than_three():
    g = group([row("Beta Test Mills PJSC"), row("Epsilon Test Tubes LLC", industry="tubes")])
    assert g["level"] == "" and g["candidates"] == [] and g["reason"] == "fewer_than_min"


def test_the_case_itself_and_its_own_parties_are_never_peers():
    rows = [row("Beta Test Mills PJSC"), row("Gamma Test Alloys LLC"),
            row("Delta Test Wire Co"),
            row("Zeta Test Coil Trading", case="case-1"),     # an earlier memo of this case
            row(SUBJECT.upper())]                             # the borrower's own old memo
    g = group(rows)
    assert {c["party_name"] for c in g["candidates"]} == {
        "Beta Test Mills PJSC", "Gamma Test Alloys LLC", "Delta Test Wire Co"}


def test_a_year_that_ended_more_than_24_months_ago_is_out():
    # 15 Nov 2026 less 24 months is 15 Nov 2024: FY2024 (31 Dec 2024) is in, FY2023 is out
    rows = [row("Beta Test Mills PJSC"), row("Gamma Test Alloys LLC"),
            row("Delta Test Wire Co", fy=2023)]
    g = group(rows)
    # two left in the industry and the same two in the sector: no group at all
    assert g["level"] == "" and g["candidates"] == []
    rows.append(row("Eta Test Metals LLC"))
    g = group(rows)
    assert g["level"] == "industry"
    assert "Delta Test Wire Co" not in {c["party_name"] for c in g["candidates"]}


def test_only_the_latest_signed_memo_of_a_borrower_counts():
    rows = [row("Beta Test Mills PJSC", signed="2025-03-01", cam="old", revenue="400.0"),
            row("Beta Test Mills PJSC", signed="2026-03-01", cam="new", revenue="450.0"),
            row("Gamma Test Alloys LLC"), row("Delta Test Wire Co")]
    g = group(rows)
    beta = [c for c in g["candidates"] if c["party_name"] == "Beta Test Mills PJSC"]
    assert [c["cam_id"] for c in beta] == ["new"]


def test_window_cut_off_counts_months_not_days():
    assert P.window_start(date(2026, 11, 15), 24) == date(2024, 11, 15)
    assert P.window_start(date(2026, 2, 28), 12) == date(2025, 2, 28)
    assert P.window_start(date(2024, 2, 29), 12) == date(2023, 2, 28)


# ------------------------------------------------------------ the comparison block
def frozen(rows, level="industry"):
    return {"name": SUBJECT, "industry_code": "steel", "industry_name": "Steel",
            "sector_code": "manufacturing", "sector_name": "Manufacturing",
            "level": level, "reason": "", "eligible": len(rows), "candidates": rows}


PEERS = [row("Beta Test Mills PJSC", revenue="900.0", gross_leverage="2.50"),
         row("Gamma Test Alloys LLC", revenue="700.0", gross_leverage="2.80"),
         row("Delta Test Wire Co", revenue="300.0", gross_leverage="3.00"),
         row("Epsilon Test Tubes LLC", revenue="820.0", gross_leverage="2.60", dscr=None)]


def test_peers_are_listed_nearest_in_revenue_first_and_capped():
    many = [row(f"Peer {i} Test LLC", revenue=f"{100 + 50 * i}.0") for i in range(12)]
    listed = P.listed_peers(many, Decimal("812.0"))
    assert len(listed) == P.MAX_LISTED == 8
    # revenues run 100 to 650: the eight nearest 812 are the eight largest
    assert [p["figures"]["revenue"] for p in listed] == [
        "650.0", "600.0", "550.0", "500.0", "450.0", "400.0", "350.0", "300.0"]


def test_without_the_obligor_revenue_the_newest_signed_come_first():
    rows = [row("Beta Test Mills PJSC", signed="2026-01-01"),
            row("Gamma Test Alloys LLC", signed="2026-05-01"),
            row("Delta Test Wire Co", signed="2025-09-01")]
    assert [p["party_name"] for p in P.listed_peers(rows, None)] == [
        "Gamma Test Alloys LLC", "Beta Test Mills PJSC", "Delta Test Wire Co"]


def test_a_median_needs_three_peer_figures():
    med = P.medians(PEERS)
    assert med["gross_leverage"] == (Decimal("2.70"), 4)
    assert med["dscr"] == (Decimal("1.60"), 3)
    med = P.medians(PEERS[:2])
    assert "gross_leverage" not in med


def test_the_block_shows_the_obligor_then_the_peers_then_the_median():
    built = P.build_block(SUBJECT, fa_block(), frozen(PEERS), as_of=AS_OF)
    assert built["status"] == "compared"
    table = structure.parse_tables(built["table"])
    assert len(table) == 1 and table[0]["header"][0] == P.TABLE_HEAD
    names = [r[0] for r in table[0]["rows"]]
    assert names[0] == f"{SUBJECT} (this memo)" and names[-1] == P.MEDIAN_ROW
    assert set(names[1:-1]) == {p["party_name"] for p in PEERS}
    obligor = table[0]["rows"][0]
    assert "3.90x" in obligor and "14.2%" in obligor


def test_the_fallback_commentary_reads_each_measure_the_right_way_round():
    built = P.build_block(SUBJECT, fa_block(), frozen(PEERS), as_of=AS_OF)
    text = built["fallback"]
    # leverage 3.90x above a 2.70x median is weaker; interest cover 3.10x below
    # a 4.60x median is weaker; margin 14.2% above 11.0% is stronger
    assert "stronger than the peer median on EBITDA margin" in text
    assert "weaker on" in text and "gross leverage" in text and "interest cover" in text


def test_the_fallback_commentary_carries_only_figures_the_table_prints():
    from cam.common.numbers import extract_numbers
    built = P.build_block(SUBJECT, fa_block(), frozen(PEERS), as_of=AS_OF)
    source = built["intro"] + " " + built["table"]
    assert extract_numbers(built["fallback"]) <= extract_numbers(source)


def test_too_few_peers_says_so_in_one_line():
    built = P.build_block(SUBJECT, fa_block(), frozen([], level=""), as_of=AS_OF)
    assert built["status"] == "few_peers" and built["table"] == ""
    assert "fewer than 3 borrowers" in P.compose_block(built, None).lower()


def test_peers_unavailable_says_so():
    built = P.build_block(SUBJECT, fa_block(), None, as_of=AS_OF)
    assert built["status"] == "unavailable"
    assert "could not be read" in P.compose_block(built, None)


def test_an_obligor_with_no_audited_figures_is_not_compared():
    header = "| USD'M | FYxx Audited | FYxx Audited | FYxx Audited | FY25 Forecast | FY26 Forecast |"
    built = P.build_block(SUBJECT, fa_block(header=header), frozen(PEERS), as_of=AS_OF)
    assert built["status"] == "no_figures"
    assert "no audited year" in P.compose_block(built, None)


def test_the_composed_block_starts_with_the_bold_heading():
    built = P.build_block(SUBJECT, fa_block(), frozen(PEERS), as_of=AS_OF)
    block = P.compose_block(built, "Margins are strong.")
    assert block.startswith(f"**{P.HEADING}** — ")
    assert built["table"] in block and block.rstrip().endswith("Margins are strong.")
    assert P.compose_block(built, None).rstrip().endswith(built["fallback"])


@pytest.mark.parametrize("text,offline,untraceable,ok", [
    ("Leverage of 3.90x is above the median.", False, [], True),
    ("Leverage of 3.90x is above the median.", True, [], False),
    ("Leverage of 4.10x is above the median.", False, ["4.10"], False),
    ("", False, [], False),
    ("| a | b |\n|---|---|", False, [], False),
    ("### Peers\nText.", False, [], False),
    ("- one\n- two", False, [], False),
    ("x" * 1600, False, [], False)])
def test_model_commentary_is_kept_only_when_it_holds_to_the_table(text, offline, untraceable, ok):
    assert P.commentary_ok(text, offline=offline, untraceable=untraceable) is ok


def test_the_commentary_source_carries_the_positions_and_the_table():
    built = P.build_block(SUBJECT, fa_block(), frozen(PEERS), as_of=AS_OF)
    doc = P.commentary_source(built)
    assert built["table"] in doc and "weaker" in doc and "lower is stronger" in doc


# ----------------------------------------------------- the structure check and it
def test_the_structure_check_does_not_count_the_peer_table():
    built = P.build_block(SUBJECT, fa_block(), frozen(PEERS), as_of=AS_OF)
    content = fa_block() + "\n" + P.compose_block(built, None)
    contract = {"structure": True, "tables": 1,
                "table_specs": [{"column_count": 6, "columns_start": ["USD'M"]}]}
    verdict = structure.verify(content, contract)
    assert verdict["passed"], verdict["violations"]


def test_the_structure_check_still_counts_every_other_table():
    content = fa_block() + "\n| A | B |\n|---|---|\n| 1 | 2 |\n"
    verdict = structure.verify(content, {"structure": True, "tables": 1})
    assert not verdict["passed"]


# ------------------------------------------------------------ the one-line forms
def test_a_block_with_no_table_says_so_rather_than_naming_a_table():
    built = P.build_block(SUBJECT, "**Performance drivers** — volumes rose.",
                          frozen(PEERS), as_of=AS_OF)
    assert built["status"] == "no_figures"
    # any currency and unit heads a table now (AED'000, SAR mn), so the line names
    # USD'M as an example, not as the only form
    assert built["line"] == (f"{SUBJECT}'s block above has no table of amounts headed by a "
                             "currency and unit (such as USD'M), so it is not compared with "
                             "portfolio peers.")


def test_a_table_with_no_figures_in_its_audited_year_says_so():
    header = "| USD'M | FY23 Audited | FY24 Audited | FY25 Forecast | FY26 Forecast | x |"
    empty = ("| USD'M | FY23 Audited | FY24 Audited | FY25 Forecast | FY26 Forecast | x |\n"
             "|---|---|---|---|---|---|\n| Something else | 1 | 2 | 3 | 4 | 5 |\n")
    assert header in empty
    built = P.build_block(SUBJECT, empty, frozen(PEERS), as_of=AS_OF)
    assert built["status"] == "no_figures"
    assert built["line"] == (f"{SUBJECT}'s table above gives no figures for its latest "
                             "audited year, so it is not compared with portfolio peers.")


def test_too_few_peers_names_the_industry_and_the_sector_it_widened_to():
    built = P.build_block(SUBJECT, fa_block(), frozen([], level=""), as_of=AS_OF)
    assert built["line"] == (
        f"Fewer than 3 borrowers with a signed memo in {SUBJECT}'s sub-industry (Steel) or "
        "its industry (Manufacturing) had an audited year ending within 24 months of "
        "15 November 2026, so no comparison is shown.")


def test_too_few_peers_in_an_industry_with_no_sector_says_there_was_none_to_widen_to():
    entry = {**frozen([], level=""), "sector_code": "", "sector_name": ""}
    built = P.build_block(SUBJECT, fa_block(), entry, as_of=AS_OF)
    assert built["line"] == (
        f"Fewer than 3 borrowers with a signed memo in {SUBJECT}'s sub-industry (Steel) had "
        "an audited year ending within 24 months of 15 November 2026, and the sub-industry "
        "has no industry to widen to, so no comparison is shown.")
    assert "its industry" not in built["line"]


def test_a_case_filed_at_the_industry_level_is_compared_within_its_industry():
    """Two levels (D-24): a case with no sub-industry names its industry as both
    codes. Its peers are the industry's, sub-industries and all, and the memo
    says so in one level's words."""
    rows = [{"case_id": f"c{i}", "cam_id": f"m{i}", "party_name": f"Peer {i} Example",
             "industry_code": "steel", "sector_code": "metals", "fiscal_year_end": "2025-12-31",
             "fiscal_year": 2025, "figures": {}} for i in range(3)]
    group = P.peer_group(rows, industry_code="metals", sector_code="metals", case_id="c-x",
                         exclude_keys=set(), as_of=date(2026, 11, 15))
    assert group["level"] == "sector" and group["eligible"] == 3
    entry = {**frozen([], level=""), "industry_code": "metals", "industry_name": "Metals",
             "sector_code": "metals", "sector_name": "Metals"}
    line = P.build_block(SUBJECT, fa_block(), entry, as_of=AS_OF)["line"]
    assert f"in {SUBJECT}'s industry (Metals) had an audited year" in line
    assert "sub-industry" not in line


def test_an_obligor_with_no_industry_recorded_is_not_compared():
    entry = {**frozen([], level=""), "industry_code": "", "industry_name": "",
             "sector_code": "", "sector_name": ""}
    built = P.build_block(SUBJECT, fa_block(), entry, as_of=AS_OF)
    assert built["status"] == "few_peers"
    assert built["line"] == (f"{SUBJECT} has no industry recorded on this transaction, so "
                             "it is not compared with portfolio peers.")


# ------------------------------------------------- taking the comparisons back out
def _block_for(subject: str) -> str:
    built = P.build_block(subject, fa_block(), frozen(PEERS), as_of=AS_OF)
    # a commentary of two paragraphs: a blank line inside it must not end the cut
    return P.compose_block(built, "First paragraph.\n\nSecond paragraph.")


def test_without_blocks_takes_the_comparison_off_one_obligors_text():
    draft = fa_block().strip()
    assert P.without_blocks(draft + "\n\n" + _block_for(SUBJECT)) == draft
    assert P.without_blocks(draft) == draft
    assert P.without_blocks("") == "" and P.without_blocks(None) == ""
    one_line = P.compose_block(P.build_block(SUBJECT, fa_block(), None, as_of=AS_OF), None)
    assert P.without_blocks(draft + "\n\n" + one_line) == draft


def test_without_blocks_takes_every_comparison_off_a_section_joined_from_obligors():
    other = "Beta Test Mills PJSC"
    a, b = fa_block().strip(), fa_block(rev="400.0").strip()
    merged = (f"### {SUBJECT}\n\n{a}\n\n{_block_for(SUBJECT)}\n\n"
              f"### {other}\n\n{b}\n\n{_block_for(other)}")
    assert P.without_blocks(merged) == f"### {SUBJECT}\n\n{a}\n\n### {other}\n\n{b}"
    # an obligor whose block has none keeps its text as it is
    merged = f"### {SUBJECT}\n\n{a}\n\n{_block_for(SUBJECT)}\n\n### {other}\n\n{b}"
    assert P.without_blocks(merged) == f"### {SUBJECT}\n\n{a}\n\n### {other}\n\n{b}"
