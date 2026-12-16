"""The portfolio peer comparison's open items, closed (ADR-0050, "Closed after
review"):

1. the commentary's claims, not only its figures, are held to the table;
2. a figure changed by hand inside a comparison is traced at accept and at
   sign-off, and a comparison its obligor's table has moved away from is named;
3. borrowers are told apart by the bank's customer identifier where both carry
   one, and a trailing legal form is not the name;
4. the year-end is read from the memo or the facts behind it, not assumed,
   where either says it;
5. a table headed by any currency and unit, with rows named as banks commonly
   name them, is read;
6. a sector's peers are the memos of the industries it holds now;
7. two requests reading the same memo at once leave one record.

Every name is invented (D-6). No model and no service is called.
"""
from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from cam.common import peers as P
from cam.common import structure
from cam.services.output import peers as peer_store
from cam.services.output import verify as V
from tests.test_peers_pure import AS_OF, PEERS, SUBJECT, fa_block, frozen, row

BUILT = P.build_block(SUBJECT, fa_block(), frozen(PEERS), as_of=AS_OF)


def prow(name, *, customer_ref="", currency="USD", year_end_month=12,
         year_end_basis="assumed", **kw):
    """A stored peer row with the fields the closed items added."""
    r = row(name, **kw)
    r.update(customer_ref=customer_ref, currency=currency, year_end_month=year_end_month,
             year_end_basis=year_end_basis)
    return r


# ============================================================ 1. the claims
@pytest.mark.parametrize("sentence", [
    f"{SUBJECT}'s gross leverage of 3.90x is above the peer median of 2.70x.",
    "Interest cover of 3.10x is weaker than the peer median of 4.60x.",
    "Its EBITDA margin of 14.2% is stronger than the peer median of 11.0%.",
    "The obligor is weaker on gross leverage, net leverage and gearing.",
    "Gross leverage of 3.90x is above Beta Test Mills PJSC's 2.50x.",
    "Alpha is stronger on EBITDA margin but weaker on gross leverage.",
    "The peer median interest cover of 4.60x is above Alpha's 3.10x.",
    "Alpha is weaker than its peers on interest cover.",
    "Revenue of USD 812.0M is above the peer median of USD 760.0M.",
    "Against a peer median of 2.70x, Alpha's gross leverage of 3.90x is higher.",
    # comparing verbs other than the prompt's, read the way they point
    "Interest cover of 3.10x falls short of the peer median of 4.60x.",
    "Alpha's gross leverage compares unfavourably with the peer median.",
    "Its EBITDA margin of 14.2% outstrips the peer median of 11.0%.",
    # figures set side by side make no comparison
    "The widest gap to the median is gearing (1.80x against 1.20x).",
    "Interest cover of 3.10x compared with a peer median of 4.60x.",
])
def test_a_true_comparison_stands(sentence):
    assert P.claims_check(sentence, BUILT) == ""


@pytest.mark.parametrize("sentence,why", [
    # the defect the item named: a figure quoted right, the comparison wrong
    ("Gross leverage of 3.90x is stronger than the peer median of 2.70x.",
     "claim_contradicts_table"),
    ("Its interest cover of 3.10x is above the peer median of 4.60x.",
     "claim_contradicts_table"),
    ("The obligor is stronger on gross leverage and gearing.", "claim_contradicts_table"),
    ("Gross leverage is in line with the peer median.", "claim_contradicts_table"),
    ("Gross leverage of 3.90x is below Beta Test Mills PJSC's 2.50x.",
     "claim_contradicts_table"),
    ("The peer median interest cover of 4.60x is below Alpha's 3.10x.",
     "claim_contradicts_table"),
    # a second clause with the peers as its subject, read the right way round
    ("Alpha's leverage is higher, and peers' cover is weaker.", "claim_contradicts_table"),
    # comparing verbs other than the prompt's are held to the table too
    ("Interest cover of 3.10x outpaces the peer median of 4.60x.", "claim_contradicts_table"),
    ("Alpha's gross leverage compares favourably with the peer median.",
     "claim_contradicts_table"),
    ("Gross leverage of 3.90x falls short of the peer median of 2.70x.",
     "claim_contradicts_table"),
    # ...and one the check does not know is not let through unread
    ("Alpha's interest cover eclipses the peer median.", "comparison_not_read"),
    ("The peer median interest cover is 4.60x.", "comparison_not_read"),
    # what the checker cannot hold to the table, refused rather than guessed
    ("Interest cover is not weaker than the median.", "negation"),
    ("Gross leverage is materially above the peer median.", "degree"),
    ("Margins improved to 14.2%.", "change_over_time"),
    ("Alpha has the highest leverage among its peers.", "rank"),
    ("Gross leverage of 4.60x is above the peer median.", "figure_set_beside_another_measure"),
    ("Alpha is stronger than its peers overall.", "comparison_without_a_measure"),
    ("Revenue is stronger than the peer median.", "quality_of_revenue"),
])
def test_a_comparison_the_table_does_not_bear_out_is_refused(sentence, why):
    assert P.claims_check(sentence, BUILT) == why


def test_the_platforms_own_sentences_pass_the_same_check():
    """The fallback is what stands when a model's commentary is refused: it must
    itself be true of the table, by the same rules."""
    assert P.claims_check(BUILT["fallback"], BUILT) == ""
    sector = P.build_block(SUBJECT, fa_block(gross="2.10x", icr="5.00x"),
                           frozen(PEERS, level="sector"), as_of=AS_OF)
    assert P.claims_check(sector["fallback"], sector) == ""


def test_the_commentary_check_names_why_and_holds_claims_only_with_the_block():
    assert P.commentary_check("x", offline=True, untraceable=[], built=BUILT) == "offline"
    assert P.commentary_check("x", offline=False, untraceable=["9.9"],
                              built=BUILT) == "untraceable_figures"
    assert P.commentary_check("- a\n- b", offline=False, untraceable=[],
                              built=BUILT) == "not_prose"
    wrong = "Gross leverage of 3.90x is stronger than the peer median of 2.70x."
    assert P.commentary_check(wrong, offline=False, untraceable=[],
                              built=BUILT) == "claim_contradicts_table"
    # the old call, without the block, still checks the form only
    assert P.commentary_ok(wrong, offline=False, untraceable=[]) is True
    assert P.commentary_ok(wrong, offline=False, untraceable=[], built=BUILT) is False


def test_a_peer_whose_name_reads_as_a_comparison_is_not_one():
    peers = [row("Higher Ground Test Steel LLC", revenue="900.0", gross_leverage="2.50"),
             *PEERS[1:]]
    built = P.build_block(SUBJECT, fa_block(), frozen(peers), as_of=AS_OF)
    assert P.claims_check("Gross leverage of 3.90x is above Higher Ground Test Steel "
                          "LLC's 2.50x.", built) == ""


def test_the_prompt_asks_for_what_the_checker_can_hold_to_the_table():
    for words in ("the obligor the subject of each comparison", "word of degree",
                  "change over time", "do not rank",
                  "above, below, higher, lower, stronger, weaker or in line with"):
        assert words in P.COMMENTARY_PROMPT


# ===================================================== 3. telling borrowers apart
@pytest.mark.parametrize("a,b", [
    ("Alpha Test Trading LLC", "Alpha Test Trading"),
    ("Alpha Test Trading L.L.C.", "alpha test trading"),
    ("Beta Test Mills PJSC", "Beta Test Mills"),
    ("The Gamma Test Wire Company", "Gamma Test Wire"),
    ("Delta Test Alloys FZ-LLC", "Delta Test Alloys"),
])
def test_a_trailing_legal_form_is_not_the_name(a, b):
    assert P.party_key(a) == P.party_key(b)


@pytest.mark.parametrize("a,b", [
    ("Beta Test Holdings PJSC", "Beta Test PJSC"),
    ("Gamma Test Group", "Gamma Test"),
    ("Delta Test Industries LLC", "Delta Test LLC"),
])
def test_holdings_group_and_industries_name_another_entity(a, b):
    assert P.party_key(a) != P.party_key(b)


def test_a_name_that_is_only_a_legal_form_keeps_it():
    assert P.party_key("Limited") == "limited"


def test_the_customer_identifier_decides_where_both_carry_one():
    same_ref = ({"party_name": "Alpha Test Trading LLC", "customer_ref": "CIF 00123"},
                {"party_name": "ATT Holdco", "customer_ref": "cif-00123"})
    assert P.same_borrower(*same_ref)
    other_ref = ({"party_name": "Alpha Test Trading LLC", "customer_ref": "CIF00123"},
                 {"party_name": "Alpha Test Trading LLC", "customer_ref": "CIF00999"})
    assert not P.same_borrower(*other_ref)
    one_ref = ({"party_name": "Alpha Test Trading LLC", "customer_ref": "CIF00123"},
               {"name": "Alpha Test Trading", "customer_ref": ""})
    assert P.same_borrower(*one_ref)


def test_a_row_without_an_identifier_joins_the_one_identified_borrower_of_its_name():
    rows = [prow("Alpha Test Steel LLC", cam="c1", signed="2025-01-01", customer_ref="CIF1"),
            row("Alpha Test Steel", cam="c2", signed="2026-01-01"),
            prow("Beta Test Mills PJSC", cam="c3", customer_ref="CIF2"),
            prow("Beta Test Mills PJSC", cam="c4", customer_ref="CIF3"),
            row("Beta Test Mills", cam="c5")]
    latest = {r["cam_id"] for r in P.latest_per_borrower(rows)}
    # c2 is Alpha's newest; c5 cannot be told between CIF2 and CIF3, so it is out
    assert latest == {"c2", "c3", "c4"}


def test_a_party_of_this_case_is_not_its_peer_under_another_name():
    rows = [prow("ATT Holdco Test", cam="c1", customer_ref="CIF-777"),
            prow("Alpha Test Steel LLC", cam="c2", customer_ref="CIF-888"), *PEERS]
    parties = [{"name": SUBJECT, "customer_ref": "CIF-777"}]
    group = P.peer_group(rows, industry_code="steel", sector_code="manufacturing",
                         case_id="case-1", exclude_keys=set(), exclude_parties=parties,
                         as_of=AS_OF)
    names = {r["party_name"] for r in group["candidates"]}
    # the same identifier under another name is this case's party; the same name
    # under another identifier is another borrower
    assert "ATT Holdco Test" not in names and "Alpha Test Steel LLC" in names


# ============================================================ 4. the year-end
@pytest.mark.parametrize("label,year,month", [
    ("FY Mar-24 Audited", 2024, 3),
    ("Audited 31.03.2024", 2024, 3),
    ("Audited 31-Mar-2024", 2024, 3),
    ("FY24 (Jun) Audited", 2024, 6),
    ("FY2023/24 Audited", 2024, 12),
])
def test_the_audited_column_may_say_when_the_year_ends(label, year, month):
    assert P.fiscal_year(label) == year
    assert P.year_end(label, "", None, year)[0] == month


def test_a_split_year_ends_in_its_second_year():
    assert P.fiscal_year("FY2023/24 Audited") == 2024
    assert P.fiscal_year("FY 23-24 Audited") == 2024
    assert P.fiscal_year("2023-2024 Audited") == 2024


def test_the_year_end_comes_from_the_block_then_the_facts_else_it_is_assumed():
    assert P.year_end("FY24 Audited", "The financial year ended on 31 March 2024.",
                      None, 2024) == (3, "stated")
    assert P.year_end("FY24 Audited", "FYE: June.", None, 2024) == (6, "stated")
    periods = ["year ended 31 March 2024", "31/03/2024", "FY2024", "31 December 2023",
               "six months ended 30 September 2024"]
    # March twice for 2024; the half-year and the other year are not counted
    assert P.year_end("FY24 Audited", "", periods, 2024) == (3, "stated")
    tie = ["year ended 31 March 2024", "31 December 2024"]
    assert P.year_end("FY24 Audited", "", tie, 2024) == (12, "assumed")
    assert P.year_end("FY24 Audited", "", None, 2024) == (12, "assumed")


def test_the_window_counts_from_the_month_the_year_ended():
    as_of = date(2026, 4, 15)          # the window opens on 15 April 2024
    march = prow("Kappa Test Mills PJSC", cam="k", fy=2024, year_end_month=3,
                year_end_basis="stated")
    december = row("Lambda Test Wire LLC", cam="l", fy=2024)
    rows = [march, december, *PEERS]
    group = P.peer_group(rows, industry_code="steel", sector_code="", case_id="case-1",
                         exclude_keys=set(), as_of=as_of)
    names = {r["party_name"] for r in group["candidates"]}
    # March 2024 is more than 24 months before; December 2024 is not
    assert "Kappa Test Mills PJSC" not in names and "Lambda Test Wire LLC" in names


def test_the_block_reads_its_year_end_and_the_table_shows_a_stated_one():
    block = fa_block(header="| USD'M | FY22 Audited | FY23 Audited | FY Mar-24 Audited "
                            "| FY25 Forecast | FY26 Forecast |")
    reading, _ = P.read_block(block)
    assert (reading["year_end_month"], reading["year_end_basis"]) == (3, "stated")
    built = P.build_block(SUBJECT, block, frozen(PEERS), as_of=AS_OF)
    assert f"| {SUBJECT} (this memo) | FY24 (Mar) |" in built["table"]
    # the peers carry no stated year-end: the intro says what was assumed
    assert ("For four peers listed, neither the memo nor its documents say when the "
            "financial year ends, and it is taken to end in December.") in built["intro"]


def test_a_section_reads_each_blocks_year_end_from_its_own_facts():
    content = (f"### {SUBJECT}\n\n{fa_block()}\n\n### Beta Test Wire LLC\n\n{fa_block()}")
    periods = {P.party_key(SUBJECT): ["year ended 31 March 2024"],
               P.party_key("Beta Test Wire LLC"): ["year ended 30 June 2024"]}
    rows, _ = P.read_section(content, [SUBJECT, "Beta Test Wire LLC"], SUBJECT, periods)
    assert {r["party_name"]: r["year_end_month"] for r in rows} == {
        SUBJECT: 3, "Beta Test Wire LLC": 6}


# ====================================================== 5. reading other tables
def test_a_table_in_thousands_of_another_currency_is_read_in_millions():
    header = "| AED'000 | FY22 Audited | FY23 Audited | FY24 Audited | FY25 Forecast | FY26 Forecast |"
    reading, reason = P.read_block(fa_block(header=header, rev="812,000.0", ebitda="115,300.0"))
    assert reason == "" and reading["currency"] == "AED"
    assert Decimal(reading["figures"]["revenue"]) == Decimal("812")
    # a ratio has no unit to scale
    assert reading["figures"]["gross_leverage"] == "3.90"
    assert reading["figures"]["ebitda_margin"] == "14.2"


@pytest.mark.parametrize("cell,currency,scale", [
    ("USD'M", "USD", Decimal(1)), ("(SAR mn)", "SAR", Decimal(1)),
    ("Amounts in USD millions", "USD", Decimal(1)), ("EUR'000", "EUR", Decimal("0.001")),
    ("AED bn", "AED", Decimal(1000)),
])
def test_a_currency_and_unit_head_a_financial_table(cell, currency, scale):
    assert P.amount_head(cell) == (currency, scale)


@pytest.mark.parametrize("cell", ["Portfolio peer", "Key ratios", "Year", "USD"])
def test_other_first_cells_head_no_financial_table(cell):
    assert P.amount_head(cell) is None


def test_rows_named_as_banks_commonly_name_them_are_read():
    table = ("| AED'M | FY23 Audited | FY24 Audited |\n|---|---|---|\n"
             "| Revenue | 700.0 | 812.0 |\n"
             "| EBITDA (reported) | 90.0 | 115.3 |\n"
             "| Total debt | 420.0 | 449.7 |\n"
             "| Net debt / EBITDA | 3.8x | 3.40x |\n"
             "| Total debt / EBITDA | 4.2x | 3.90x |\n"
             "| Interest coverage ratio | 2.9x | 3.10x |\n"
             "| DSCR | 1.2x | 1.25x |\n"
             "| Cash conversion cycle (days) | 98 | 96 |\n"
             "| – Sales volume (tonnes) | 1,000 | 1,200 |\n")
    reading, reason = P.read_block(table)
    assert reason == ""
    f = reading["figures"]
    assert f["revenue"] == "812.0" and f["ebitda"] == "115.3"
    # net before gross, and leverage never read as total debt
    assert f["net_leverage"] == "3.40" and f["gross_leverage"] == "3.90"
    assert f["total_debt"] == "449.7"
    assert f["interest_cover"] == "3.10" and f["dscr"] == "1.25" and f["wc_days"] == "96"


def test_an_indented_sub_row_is_never_a_main_row():
    table = ("| USD'M | FY24 Audited |\n|---|---|\n"
             "| – Sales | 999.0 |\n| Sales Revenue | 812.0 |\n| EBITDA | 115.3 |\n")
    reading, _ = P.read_block(table)
    assert reading["figures"]["revenue"] == "812.0"


def test_a_peer_reporting_in_another_currency_has_its_ratios_compared_not_its_revenue():
    peers = [prow("Beta Test Mills PJSC", revenue="3,300.0", currency="AED"), *PEERS[1:]]
    built = P.build_block(SUBJECT, fa_block(), frozen(peers), as_of=AS_OF)
    table = structure.parse_tables(built["table"])[0]
    beta = next(r for r in table["rows"] if r[0] == "Beta Test Mills PJSC")
    assert beta[2] == "–" and beta[4] != "–"          # revenue gone, leverage kept
    assert ("One peer listed reports in another currency, so its revenue is not shown "
            "or compared.") in built["intro"]


def test_the_revenue_column_names_the_obligors_currency():
    header = "| AED'M | FY22 Audited | FY23 Audited | FY24 Audited | FY25 Forecast | FY26 Forecast |"
    built = P.build_block(SUBJECT, fa_block(header=header), frozen(PEERS), as_of=AS_OF)
    assert "| Revenue (AED'M) |" in built["table"] and "amounts in AED'M" in built["intro"]


# ================================================= 2. what an edit did to one
def _section_with_comparison(content: str = "") -> str:
    built = BUILT
    return (content or fa_block()).rstrip() + "\n\n" + P.compose_block(built, None)


def test_a_peer_figure_changed_by_hand_is_traced_at_accept():
    current = _section_with_comparison()
    edited = current.replace("| 2.50x |", "| 1.50x |", 1)
    verdict = V.verify_revision(current, edited, None)
    assert verdict["assessed"] is False            # no evidence, and still traced
    assert verdict["peer_figures_changed"] == ["1.5"]
    assert V.verify_revision(current, current, None)["peer_figures_changed"] == []


def test_a_comparison_the_obligors_table_has_moved_away_from_is_named():
    text = _section_with_comparison()
    assert P.stale_comparisons(text) == []
    moved = text.replace("| 3.90x | 3.67x |", "| 4.40x | 3.67x |", 1)
    assert P.stale_comparisons(moved) == [{"party_name": SUBJECT,
                                           "measures": ["gross leverage"]}]


def test_signing_off_names_both_and_the_annexure_says_so():
    platform = _section_with_comparison()
    signed = platform.replace("| 2.50x |", "| 1.50x |", 1).replace(
        "| 3.90x | 3.67x |", "| 4.40x | 3.67x |", 1)
    report = V.sweep_memo([{"section_code": P.SECTION_CODE, "name": "Financial Analysis",
                            "source": "manual", "content": signed,
                            "platform_content": platform}], lambda code: None)
    (finding,) = report["findings"]
    assert finding["peer_changed"] == ["1.5"]
    assert finding["peer_stale"] == [{"party_name": SUBJECT, "measures": ["gross leverage"]}]
    assert report["blocking"] == []                  # reported, never refused
    amendment = V.build_annexure_amendment(report)
    assert "**Figures changed by hand in a portfolio peer comparison:**" in amendment
    assert "- Financial Analysis: 1.5" in amendment
    assert f"- Financial Analysis, {SUBJECT}: gross leverage" in amendment


def test_an_untouched_comparison_finds_nothing_at_sign_off():
    platform = _section_with_comparison()
    edited = platform.replace("volumes rose", "volumes rose sharply")
    report = V.sweep_memo([{"section_code": P.SECTION_CODE, "name": "Financial Analysis",
                            "source": "manual", "content": edited,
                            "platform_content": platform}], lambda code: None)
    assert all(not f.get("peer_changed") and not f.get("peer_stale")
               for f in report["findings"])


# ============================================== 7. two reads of one memo at once
class _RacedSession:
    """A session whose commit meets the record another request committed first."""

    def __init__(self):
        self.rolled_back = False

    def commit(self):
        raise IntegrityError("INSERT INTO peer_captures", {}, Exception("duplicate key"))

    def rollback(self):
        self.rolled_back = True


def test_the_second_of_two_reads_gives_way_to_the_first():
    db = _RacedSession()

    class _Cam:
        id = str(uuid.uuid4())

    result = peer_store._commit(db, _Cam(), {"status": "captured", "rows": 2})
    assert db.rolled_back
    assert result == {"status": "already_read", "reason": "concurrent", "rows": 0,
                      "skipped": []}


def test_a_comparison_the_platform_never_wrote_is_reported_and_an_unknown_one_is_not():
    """A section with a comparison but no generated version (typed or pasted in
    whole) has every figure of it reported; a caller that gives no reference
    gets no peer finding, as before the check existed."""
    text = _section_with_comparison()
    base = {"section_code": P.SECTION_CODE, "name": "Financial Analysis", "source": "manual",
            "content": text}
    pasted = V.sweep_memo([{**base, "platform_content": ""}], lambda code: None)
    assert "2.5" in pasted["findings"][0]["peer_changed"]
    unknown = V.sweep_memo([base], lambda code: None)
    assert all(not f.get("peer_changed") for f in unknown["findings"])
