"""The screen (spec §4): what the platform takes out of model-written text
before any of it is stored.

D-13 asks that the knowledge base never hold a borrower's name. The model is
told not to write one; the screen is what holds when it does anyway. Every
name in these fixtures is invented.
"""
from __future__ import annotations

import gc
import time

import pytest

from cam.services.document.knowledge import screen
from cam.services.document.knowledge.screen import PLACEHOLDERS, NameIndex

NAME, IDENTIFIER, FIGURE = (PLACEHOLDERS[k] for k in ("name", "identifier", "figure"))
NOBODY = NameIndex([], [])


def _screen(text: str, listed=(), known=()) -> str:
    return screen.screen_text(text, "financial_analysis", NameIndex(listed, known))[0]


def _timed(call):
    """`call()`'s result and the seconds it took, with the garbage collector
    paused: late in a run of the whole suite its heap is large, and a full
    collection that falls inside the call is no time of the screen's. A call
    over a second is timed twice more and the best kept, so one stall of the
    machine is not read as a slow screen; a slow one stays over every time."""
    best, result = float("inf"), None
    for _attempt in range(3):
        enabled = gc.isenabled()
        gc.disable()
        try:
            started = time.perf_counter()
            result = call()
            best = min(best, time.perf_counter() - started)
        finally:
            if enabled:
                gc.enable()
        if best < 1.0:
            break
    return result, best


def _offsets_point_at_placeholders(text: str, removals: list[dict]) -> None:
    for r in removals:
        assert text[r["start"]:r["end"]] == PLACEHOLDERS[r["kind"]], (r, text)


# ======================================================= 1. listed and known
def test_a_listed_name_matches_ignoring_case_and_whitespace():
    out = _screen("- Ask how EXAMPLE   trading\nllc funds its stock.",
                  listed=["Example Trading LLC"])
    assert out == f"- Ask how {NAME} funds its stock."


def test_a_known_name_of_two_words_matches_ignoring_case():
    out = _screen("- the contoso works yard is a pledge", known=["Contoso Works"])
    assert out == f"- the {NAME} yard is a pledge"


def test_a_known_name_of_one_word_matches_only_in_its_own_capitalisation_or_capitals():
    known = ["Fabrikam"]
    assert _screen("- Fabrikam pays on time.", known=known) == f"- {NAME} pays on time."
    assert _screen("- fabrikam pays on time.", known=known) == "- fabrikam pays on time."
    # in capitals, as a table or a heading writes it
    assert _screen("- FABRIKAM pays on time.", known=known) == f"- {NAME} pays on time."
    # listed, the same word matches whatever its case
    assert _screen("- fabrikam pays.", listed=known) == f"- {NAME} pays."


def test_whole_words_only_but_a_possessive_or_compound_still_matches():
    known = ["Fabrikam"]
    assert _screen("- Fabrikams are not names.", known=known) == "- Fabrikams are not names."
    assert _screen("- Fabrikam's revenue", known=known) == f"- {NAME}'s revenue"
    assert _screen("- Fabrikam-owned plants", known=known) == f"- {NAME}-owned plants"


def test_a_name_shorter_than_four_characters_is_skipped():
    assert _screen("- Abc and abc stay.", listed=["Abc"], known=["Abc"]) == \
        "- Abc and abc stay."


def test_a_stem_matches_and_a_known_stem_only_in_its_own_capitalisation():
    # a listed name ending in a legal suffix lists its stem too
    assert _screen("- Northwind Example is cited.", listed=["Northwind Example LLC"]) == \
        f"- {NAME} is cited."
    # a known one does as well, in the name's own capitalisation only
    known = ["Sample Trading LLC"]
    assert _screen("- Sample Trading reported late.", known=known) == f"- {NAME} reported late."
    assert _screen("- sample trading patterns differ.", known=known) == \
        "- sample trading patterns differ."
    # a stem of one word is not listed
    assert _screen("- Examplia is a word here.", listed=["Examplia LLC"]) == \
        "- Examplia is a word here."


# ========================================================= 2. legal suffixes
@pytest.mark.parametrize("suffix", screen.LEGAL_SUFFIXES)
def test_capitalised_words_before_a_legal_suffix_are_a_name(suffix):
    out = _screen(f"- we met with Northwind Example {suffix} today.")
    assert out == f"- we met with {NAME} today.", (suffix, out)


def test_the_group_stays_and_so_do_other_article_phrases():
    # an article, or only words for a role or a kind of company, is no name
    for phrase in ("The Group", "Each Group", "Our Holdings", "This Holding Company",
                   "The Promoter Group", "A Parent Company"):
        text = f"- {phrase} reports quarterly."
        assert _screen(text) == text, phrase
    # a leading article stays in the text, outside the placeholder
    assert _screen("- The Contoso Group reports.") == f"- The {NAME} reports."


def test_a_suffix_must_be_a_whole_word():
    text = "- Example Groupings and Example Agendas stay."
    assert _screen(text) == text


# ============================================================ 3. honorifics
@pytest.mark.parametrize("person", [
    "Mr Test Person", "Mr. Test Person", "Mrs Test Person", "Ms Test Person",
    "Miss Test Person", "Dr Test Person", "Dr. Test Person", "Sheikh Test Person",
    "Shaikh Test Person", "Sheikha Test Person", "H.E. Test Person", "H.E Test Person",
    "His Excellency Test Person", "Her Excellency Test Person", "Eng. Test Person",
    "Sheikh Test bin Sample al Person", "Mr Test van Sample"])
def test_an_honorific_and_the_capitalised_words_after_it_are_a_name(person):
    assert _screen(f"- the sponsor, {person}, signs.") == f"- the sponsor, {NAME}, signs."


def test_an_honorific_takes_at_most_six_capitalised_words():
    # six, for the longest Gulf names ("Sheikh Example bin Placeholder bin ...")
    out = _screen("- Mr Alpha Beta Gamma Delta Epsilon Zeta Eta spoke.")
    assert out == f"- {NAME} Eta spoke."


# ============================== names as people write them (KB-B1, H1)
@pytest.mark.parametrize("person", [
    # an initial, with its full stop, is one of the words
    "Mr. Test A. Person", "Dr. T. Person", "Mr T. A. Person", "Ms A.B. Person",
    # "&" joins two words of one name
    "Mr Test & Sample Person",
    # a name the text wraps onto the next line
    "Mr\nTest Person", "Mr Test\nPerson", "Sheikh\nExample bin Placeholder",
    "Dr.\r\nTest Person"])
def test_an_honorific_name_with_initials_an_ampersand_or_a_line_break(person):
    assert _screen(f"- ask {person} for the waiver.") == f"- ask {NAME} for the waiver."


@pytest.mark.parametrize("company", [
    # a comma before the suffix, as these forms are often written
    "Northwind Logistics, Inc.", "Northwind Logistics, LLC", "Northwind Logistics, Ltd.",
    "Northwind Logistics, L.L.C.", "Northwind Logistics, PJSC",
    # "&" joins the words of one name, and stands before "Co."
    "Fabrikam & Example LLC", "Fabrikam & Co.", "Fabrikam & Example Trading Group",
    # a name the text wraps onto the next line
    "Placeholder Rolling\nMills Ltd", "Placeholder\nRolling Mills Ltd",
    "Northwind Logistics,\nInc."])
def test_a_legal_name_with_a_comma_an_ampersand_or_a_line_break(company):
    assert _screen(f"- {company} is the offtaker.") == f"- {NAME} is the offtaker."


def test_a_name_ends_at_a_blank_line_or_a_new_bullet():
    # one line break joins the words of a name; a paragraph or a list item does not
    assert _screen("- ask Mr Test\n\nPerson today") == f"- ask {NAME}\n\nPerson today"
    assert _screen("- ask Mr Test\n- Person today") == f"- ask {NAME}\n- Person today"


def test_a_comma_before_an_everyday_word_or_a_short_abbreviation_stays():
    # the comma form is taken only before a suffix that is no ordinary word
    for text in ("- Read the Borrower, Group and Sponsor accounts together.",
                 "- Compare Revenue, Holdings and Company returns.",
                 "- Check DSCR, LP and GP commitments.",
                 "- Sales to Europe, SA and Asia rose."):
        assert _screen(text) == text, text


# ===================================================== 4 to 9. identifiers
@pytest.mark.parametrize("value", [
    "test.person@example.com",                       # 4 email
    "+971 4 123 4567", "+971-50-123-4567", "00971501234567",   # 5 phones
    "050 123 4567", "04 123 4567", "04-123-4567",
    "AE07 0331 2345 6789 0123 456", "GB82WEST12345698765432",  # 6 IBAN
    "784-1990-1234567-1", "784199012345671",          # 7 Emirates ID
    "Bearer abcdefgh12345678",                        # 8 the log patterns
    "eyJhbGciOiJIUzI1.eyJzdWIiOiIxMjM0.c2lnbmF0dXJlMTIz",
    "ABCDE1234F", "4111 1111 1111 1111", "1234 5678 9012", "1234567890",
    "api_key=s3cr3tvalue",
    "12345678",                                       # 9 eight digits
])
def test_each_identifier_pattern_leaves_its_placeholder(value):
    out, removals = screen.screen_text(f"- quote {value} here", "x", NOBODY)
    assert out == f"- quote {IDENTIFIER} here", (value, out)
    assert [r["kind"] for r in removals] == ["identifier"]


# ============================================================ 10. figures
@pytest.mark.parametrize("value", [
    "AED 12.5 million", "USD 3,000", "$5m", "€ 2bn", "£40k", "₹ 10 crore", "¥500",
    "Rs 500 lakh", "US$ 2.5bn", "SAR 7 mn", "QAR 9", "KWD 1.2 billion", "BHD 4",
    "OMR 3 thousand", "INR 6 cr", "JPY 800", "CNY 90", "CHF 12", "EUR 1,250.50",
    "GBP 75", "Dhs 400", "Dh 50", "1.2 bn AED", "500 Dhs", "3 mn USD", "40 million EUR",
    # Indian grouping (KB-B2)
    "INR 5,00,000", "Rs 2,50,00,000", "INR 1,25,000 crore", "5,00,000 INR", "₹ 10,00,000.50",
    # thousands grouped by a full stop or a space (KB-B2)
    "EUR 1.234.567", "EUR 1.234.567,89", "CHF 1 234 567", "AED 1 200 000", "1 234 567 CHF",
])
def test_a_currency_amount_either_way_round_is_a_figure(value):
    out, removals = screen.screen_text(f"- facility of {value} today", "x", NOBODY)
    assert out == f"- facility of {FIGURE} today", (value, out)
    assert [r["kind"] for r in removals] == ["figure"]


def test_a_grouped_amount_takes_no_digit_beyond_its_groups():
    # a year after an amount is left as it is, not read as one more group
    assert _screen("- AED 400 2024 results") == f"- {FIGURE} 2024 results"


@pytest.mark.parametrize("gap", [" ", " "])
def test_a_long_run_of_spaced_digit_groups_screens_in_well_under_a_second(gap):
    # an amount has a handful of groups; a run of thousands, with no currency,
    # is not tried as one amount from every digit in it
    text = "- 1" + f"{gap}234" * 6000
    _out, elapsed = _timed(lambda: screen.screen_text(text, "x", NOBODY))
    assert elapsed < 1.0, elapsed


def test_percentages_and_multiples_stay():
    text = ("- Keep cover of at least 1.25x and leverage below 3.5x.\n"
            "- Margins of 12% or 12.5 per cent are typical; 2024 and 30 days stay.")
    assert _screen(text) == text


# =============================================================== overlaps
def test_the_earliest_start_wins():
    out = _screen("- Northwind Example Tower Stores filed.",
                  listed=["Northwind Example", "Example Tower Stores"])
    assert out == f"- {NAME} Tower Stores filed."


def test_on_the_same_start_the_longest_wins():
    out, removals = screen.screen_text(
        "- Northwind Example Tower filed.", "x",
        NameIndex(["Northwind", "Northwind Example Tower"], []))
    assert out == f"- {NAME} filed."
    assert len(removals) == 1
    # across kinds too: the amount starts before the digit run inside it
    out, removals = screen.screen_text("- a fee of USD 12345678 was paid", "x", NOBODY)
    assert out == f"- a fee of {FIGURE} was paid"
    assert [r["kind"] for r in removals] == ["figure"]


# ========================================================= the record kept
def test_offsets_point_at_the_placeholders_in_the_screened_text():
    text = ("- Mr Test Person guarantees AED 4 million.\n"
            "- Call +971 4 123 4567 or mail test.person@example.com about Northwind Example LLC.")
    out, removals = screen.screen_text(text, "security", NOBODY)
    assert [r["kind"] for r in removals] == ["name", "figure", "identifier", "identifier",
                                             "name"]
    assert {r["field"] for r in removals} == {"security"}
    _offsets_point_at_placeholders(out, removals)


def test_screen_content_names_each_field_and_the_overview():
    content = {"overview": "- Mr Test Person founded it.",
               "sections": {"financial_analysis": "- AED 5m of debt.", "industry": "- fine"}}
    out, removals = screen.screen_content(content, NOBODY)
    assert out == {"overview": f"- {NAME} founded it.",
                   "sections": {"financial_analysis": f"- {FIGURE} of debt.",
                                "industry": "- fine"}}
    assert [(r["field"], r["kind"]) for r in removals] == [("_overview", "name"),
                                                           ("financial_analysis", "figure")]
    for r in removals:
        field_text = out["overview"] if r["field"] == "_overview" else out["sections"][r["field"]]
        assert field_text[r["start"]:r["end"]] == PLACEHOLDERS[r["kind"]]


def test_the_removals_are_counted_by_kind():
    content = {"overview": "- Mr Test Person and Northwind Example LLC.",
               "sections": {"a": "- AED 5m"}}
    _out, removals = screen.screen_content(content, NOBODY)
    assert screen.counts(removals) == {"name": 2, "identifier": 0, "figure": 1}
    assert screen.counts([]) == {"name": 0, "identifier": 0, "figure": 0}


def test_screening_twice_changes_nothing():
    text = ("- Mr Test Person of Northwind Example LLC, test.person@example.com, "
            "AED 3m, 784-1990-1234567-1, +971 4 123 4567.\n"
            "- Northwind Example Tower Partners filed.\n"
            "- Mr. Test A. Person of Fabrikam & Example LLC and Northwind Logistics, Inc.\n"
            "- Dr\nTest Person owes INR 5,00,000 and EUR 1.234.567 and CHF 1 234 567.")
    index = NameIndex(["Northwind Example", "Example Tower Partners", "Name Removed"], [])
    once, first = screen.screen_text(text, "x", index)
    twice, second = screen.screen_text(once, "x", index)
    assert first and twice == once and second == []


def test_a_placeholder_is_never_screened_again_even_by_a_listed_name():
    text = f"- {NAME} and {IDENTIFIER} stay as they are."
    out, removals = screen.screen_text(text, "x", NameIndex(["Name Removed", "removed"], []))
    assert out == text and removals == []


def test_five_thousand_names_screen_a_hundred_thousand_characters_in_under_a_second():
    known = [f"Northwind{i:04d} Example Trading LLC" for i in range(2500)]
    known += [f"Fabrikam{i:04d}" for i in range(2500)]
    index = NameIndex(["Contoso Person"], known)
    line = ("- The borrower's cover of 1.25x is tested against the sector norm, "
            "with stock days and receivable days read together. ")
    text = (line * (100_000 // len(line) + 1))[:100_000]
    text = text[:50_000] + " Northwind0042 Example Trading " + text[50_000:]
    (out, removals), elapsed = _timed(lambda: screen.screen_text(text, "x", index))
    assert elapsed < 1.0, elapsed
    assert [r["kind"] for r in removals] == ["name"]
    assert "Northwind0042" not in out


# ================= forms the verification battery found getting through
# Every name here is invented. Each case reads "- {form} pays late." or
# "- ask {form} today." and must come out with one placeholder in its place.
@pytest.mark.parametrize("person", [
    # a full stop with no space after it, or initials run into the surname
    "Mr.Test Person", "Mrs.Test Person", "Ms.Test Person", "Sheikh.Example Person",
    "Dr.T. Person", "Dr. T.Person", "Mr. A.B.Person", "Mr A.K.Person",
    # particles between the parts of a name
    "Mr Test d'Person", "Mr Test de la Person", "Mr Test van der Person",
    "Sheikh Example ibn Placeholder", "Sheikh Example bin al Placeholder",
    "Sheikh Example bin Placeholder al-Northwind",
    "Sheikh Example bin Placeholder bin Northwind Al Fabrikam",
    # an honorific and the name in capitals
    "MR TEST PERSON", "MR. TEST PERSON", "DR TEST PERSON", "SHAIKH EXAMPLE PERSON",
    "SHEIKH EXAMPLE BIN PLACEHOLDER",
    # honorifics used in Indian and Gulf papers, and others
    "Shri Test Person", "Shree Test Person", "Smt. Test Person", "Smt Test Person",
    "Sri Test Person", "Kumari Test Person", "Prof. Test Person", "Capt. Test Person",
    "Engr. Test Person", "H.H. Test Person", "Sayyid Test Person", "Syed Test Person",
    # a firm named by M/s or Messrs, with or without a suffix
    "M/s Fabrikam Enterprises", "M/s. Fabrikam Traders", "M/S FABRIKAM ENTERPRISES",
    "Messrs Fabrikam & Partners", "Messrs. Test Person and Example Person"])
def test_more_written_forms_of_a_person_or_a_firm_are_a_name(person):
    assert _screen(f"- ask {person} today.") == f"- ask {NAME} today.", person


@pytest.mark.parametrize("company", [
    # the name, the suffix or both in capitals; a mixed-case abbreviation
    "NORTHWIND LOGISTICS LTD", "CONTOSO STEELS LIMITED", "CONTOSO STEELS PVT LTD",
    "FABRIKAM HOLDINGS", "FABRIKAM TRADING COMPANY", "FABRIKAM TRADING CO.",
    "TAILSPIN SYSTEMS INC.", "TAILSPIN CORPORATION", "Contoso Steels LTD",
    "Contoso Steels PVT. LTD.", "Northwind Retail Plc", "Northwind Retail plc",
    "Northwind Cement Pjsc", "Northwind Cement Llc",
    # Indian, Gulf and other legal forms
    "Fabrikam Steels Pvt. Ltd.", "Fabrikam Steels Pvt Ltd", "Fabrikam Steels (Pvt) Ltd",
    "Fabrikam Steels (P) Ltd", "Fabrikam Steels Private Limited",
    "Fabrikam Steels (Private) Limited", "Fabrikam Trading W.L.L", "Fabrikam Trading L.L.C",
    "Fabrikam Services SARL", "Fabrikam Impianti S.p.A.", "Fabrikam Contracting Co",
    "Northwind Investment B.S.C. (c)", "Northwind Industries Q.P.S.C.",
    "Northwind Logistics K.S.C.C.", "Northwind Logistics K.S.C.P.",
    "Northwind Cement S.A.O.G.", "Northwind Ceramics P.S.C.", "Fabrikam Energia S.A.L.",
    "Fabrikam General Trading Est.", "Fabrikam General Trading Establishment",
    "Fabrikam Media LLC-FZ", "Tailspin Palm Sdn. Bhd.", "Tailspin Steel Pte. Ltd.",
    # what may stand between the words of one name
    "Fabrikam & Sons", "Fabrikam Brothers", "Fabrikam and Sons Trading LLC",
    "Fabrikam + Partners LLC", "Fabrikam 2000 Trading LLC", "Contoso (Middle East) LLC",
    "Contoso (India) Pvt Ltd", "Contoso of Arabia LLC",
    "Al Fabrikam for General Trading & Contracting Co. W.L.L.",
    # capital letters beyond Latin-1
    "Łukawind Trading LLC", "Şahinwind Trading LLC"])
def test_more_written_forms_of_a_company_are_a_name(company):
    assert _screen(f"- {company} pays late.") == f"- {NAME} pays late.", company


def test_a_short_name_given_in_brackets_and_later_mentions_go_too():
    assert _screen('- Northwind Logistics LLC ("Northwind") pays late; Northwind also '
                   "owes the bank.") == f"- {NAME} pays late; {NAME} also owes the bank."
    assert _screen("- Northwind Logistics LLC pays late. Northwind Logistics also owes "
                   "the bank.") == f"- {NAME} pays late. {NAME} also owes the bank."
    assert _screen("- Mr Test Fabrikam signs. Fabrikam also guarantees.") == \
        f"- {NAME} signs. {NAME} also guarantees."
    # a surname that is an everyday word goes with the name and is not learnt
    assert _screen("- Mr Test Person signs. Person also guarantees.") == \
        f"- {NAME} signs. Person also guarantees."
    # a defined term that is an everyday word is no name, and stays
    assert _screen('- Northwind Logistics LLC (the "Company") pays late.') == \
        f'- {NAME} (the "Company") pays late.'
    # a title after the name is not part of it, and is not learnt
    assert _screen("- Mr Test Person Chief Executive signs. Executive Summary follows.") == \
        f"- {NAME} Chief Executive signs. Executive Summary follows."


def test_a_name_found_in_one_field_is_removed_from_the_others():
    content = {"overview": "- Contoso is cited below.",
               "sections": {"a": "- Northwind Logistics LLC is the offtaker.",
                            "b": "- Northwind pays in 90 days."}}
    out, removals = screen.screen_content(content, NOBODY)
    assert out["sections"] == {"a": f"- {NAME} is the offtaker.",
                               "b": f"- {NAME} pays in 90 days."}
    assert out["overview"] == "- Contoso is cited below."
    assert [(r["field"], r["kind"]) for r in removals] == [("a", "name"), ("b", "name")]
    for r in removals:
        assert out["sections"][r["field"]][r["start"]:r["end"]] == NAME


def test_a_listed_name_matches_across_apostrophes_hyphens_and_capitals():
    assert _screen("- Example O’Person signs.", listed=["Example O'Person"]) == \
        f"- {NAME} signs."
    for text in ("- Example Al Northwind signs.", "- Example AlNorthwind signs.",
                 "- Example Al-Northwind signs."):
        assert _screen(text, listed=["Example Al-Northwind"]) == f"- {NAME} signs.", text
    assert _screen("- Contoso-Trading pays late.", listed=["Contoso Trading"]) == \
        f"- {NAME} pays late."
    # a known name, or its stem, in capitals
    assert _screen("- NORTHWIND LOGISTICS pays late.", known=["Northwind Logistics L.L.C."]) \
        == f"- {NAME} pays late."


@pytest.mark.parametrize("value", [
    # the code written against the number, either way round
    "AED5m", "USD1,250,000", "INR50lakh", "SAR10mn", "Rs50,000", "Rs.50,000", "Dhs5m",
    "5mAED", "USD1.2bn",
    # a negative or bracketed amount, a range
    "AED -5m", "AED −5m", "AED (5.2m)", "AED (1,250,000)", "AED 5-10m", "AED 5–10m",
    "AED 5 to 10 million", "USD 1.2-1.5bn", "AED 5m and 10m",
    # more grouping, codes, scales and currency words
    "CHF 1'234'567", "CHF 1’234’567", "SR 50 million", "KD 12 million", "BD 7.5 million",
    "QR 40 million", "RO 9 million", "EGP 300 million", "PKR 2 billion", "SGD 20 million",
    "AUD 20 million", "20 million dollars", "50 lakh rupees", "Rs 50 lacs",
    "EUR 5,5 Mio.", "EUR 5.5 Mio", "USD 3 mln",
    # an amount in words, with its currency
    "AED five million", "five million dirhams", "USD one hundred thousand",
    # a table header that gives the currency, and the figures after it
    "(AED '000): 410,250", "(AED m) 410"])
def test_more_written_forms_of_an_amount_are_a_figure(value):
    out = _screen(f"- a limit of {value} today")
    assert out == f"- a limit of {FIGURE} today", (value, out)


# A corpus of ordinary credit guidance. None of it is a name or an amount, and
# the screen must leave every line as it is: over-removal empties the guides.
GUIDANCE = [
    "- The Promoter Group's shareholding should stay above 51%.",
    "- A Holding Company structure adds structural subordination.",
    "- The Parent Company may give a corporate guarantee.",
    "- Each Group Company should be tested on its own cash flow.",
    "- A Private Limited company cannot list its shares; a Public Limited Company can.",
    "- A Limited Liability Company is common in the Gulf.",
    "- Listed Company peers trade at 8x EBITDA.",
    "- Large Corporate Group exposures need board approval.",
    "- This Holding Company reports quarterly.",
    "- The Borrower and the Sponsor sign together; the Borrower Group is tested as one.",
    "- LLC structures and Pvt Ltd companies differ in liability.",
    "## A. Overview", "## B. Financial Analysis", "## FINANCIAL PROFILE OF THE GROUP",
    "## KEY RISKS FOR THE COMPANY", "## BORROWER GROUP",
    "- See Section 4.2 and Annex B.", "- Compare Q1 & Q2 sales.",
    "- S&P and Moody's rate the sector BBB; Fitch is close.",
    "- EBITDA/Interest above 3.0x is comfortable.",
    "- Keep DSCR above 1.25x and TOL/TNW below 3x.",
    "- AED-denominated loans carry no currency risk; USD exposure needs a hedge.",
    "- INR depreciation hurts importers; quote rates per tonne in USD.",
    "- Margins of 12% to 15% are typical in FY2024 and FY25.",
    "- Debtors over 90 days and stock over 120 days are a warning.",
    "- Basel III and IFRS 9 staging apply; Ind AS 109 too.",
    "- RBI and SEBI rules, GST filings, MSME status and NBFC funding all matter.",
    "- Tier 1 cities, Phase 2 of the plant and Line 4 commissioning.",
    "- Steel prices fell 20% in 2023-24.",
    "- Exports to Sri Lanka and Bangladesh grew.",
    "- Key Risks and Mitigants", "- Executive Summary and Recommendation",
    "- The Chief Executive Officer and the Board approve budgets.",
    "- Ratings from CRISIL, ICRA and CARE are common.",
    "- A 10-year loan with a 2-year moratorium.",
    "- Gulf contractors face long receivable cycles.",
    "- Company law requires a board.", "- The Group's leverage is high.",
    "- Joint Venture partners share control.", "- Family Business Group succession.",
    "- Operating Company cash is trapped by dividend limits.",
    "- A Special Purpose Vehicle ring-fences the project.",
    "- Sister Concerns and Group Entities should be listed.",
    "- QR codes on invoices help; a RO plant needs a power supply.",
    "- USD/INR moves and EUR/USD rates matter for exporters.",
    "- Interest cover of 2.5 times is the floor.",
]


def test_ordinary_credit_guidance_is_left_as_it_is():
    changed = [(line, _screen(line)) for line in GUIDANCE if _screen(line) != line]
    assert changed == []


def _shared_first_word(size: int) -> tuple[str, NameIndex]:
    # many learnt names that share their first word, each mentioned bare too
    lines = (f"- Northwind Alpha{i} Ltd is a peer; Northwind leads the region.\n"
             for i in range(size // 40))
    return "".join(lines)[:size], NOBODY


def _known_names_starting_with_the(size: int) -> tuple[str, NameIndex]:
    # 2,000 parties and borrowers whose names start with "The", on ordinary guidance
    known = [f"The Alpha{i} Bravo{i} LLC" for i in range(2000)]
    text = "\n".join(GUIDANCE) + "\n"
    return (text * (size // len(text) + 1))[:size], NameIndex([], known)


def _repeat(unit: str):
    """A unit repeated to the size asked: the suffix chains of V3-13."""
    def make(size: int) -> tuple[str, NameIndex]:
        return (unit * (size // len(unit) + 1))[:size], NOBODY
    make.__name__ = f"repeat {unit!r}"
    return make


def _random_suffix_chain(size: int) -> tuple[str, NameIndex]:
    # the words of every legal suffix in a seeded random order
    import random
    rng = random.Random(41)
    words = [w for sfx in screen.LEGAL_SUFFIXES for w in sfx.split()]
    parts, total = [], 0
    while total < size:
        word = rng.choice(words) + rng.choice([" ", " ", " ", ", ", "\n"])
        parts.append(word)
        total += len(word)
    return "".join(parts)[:size], NOBODY


@pytest.mark.parametrize("shape", [
    "Aaaa ", "AAAA ", "A. ", "A.B.", "& ", "Mr Aaaa ", "M/s Aaaa ", "Aaaa and ",
    "(Aaaa) ", "1,234,", "AED 1 ", "1 ", "Aaaa-Bbbb ", "Sheikh Aaaa bin ",
    _shared_first_word, _known_names_starting_with_the,
    # suffix chains (V3-13), 200 KB each
    _repeat("Sdn Bhd Pte Ltd "), _repeat("Co. Ltd. W.L.L. "), _repeat("Ltd LLC Pvt Bhd Co. Group "),
    _repeat("Contoso Sdn Bhd Pte Ltd "), _repeat("Pvt Ltd Private Limited Sdn. Bhd. "),
    _random_suffix_chain,
    # firm joins and place-led heads (V4-2), 200 KB each
    _repeat("Contoso & Co. "), _repeat("Contoso and Co. "), _repeat("Contoso & Sons "),
    _repeat("Gulf Steel Company "), _repeat("Sohar Example Steel Company "),
    # "&" before an everyday suffix and a capital: a heading each time (V5-2)
    _repeat("Contoso & Group "), _repeat("Contoso & Trust "), _repeat("Contoso & Holding "),
    _repeat("Contoso & Holdings "), _repeat("Contoso & Industries "),
    _repeat("Contoso & Group Structure "), _repeat("Contoso Profile & Group Structure ")])
def test_adversarial_runs_screen_in_well_under_a_second(shape):
    if callable(shape):
        text, names = shape(200_000)
    else:
        text, names = "- " + shape * (100_000 // len(shape)), NOBODY
    _out, elapsed = _timed(lambda: screen.screen_text(text, "x", names))
    assert elapsed < 1.0, (shape, elapsed)
    # the same text as a guide of fifteen sections
    step = len(text) // 15 + 1
    sections = {f"s{i}": text[i * step:(i + 1) * step] for i in range(15)}
    _out, elapsed = _timed(lambda: screen.screen_content({"overview": "", "sections": sections},
                                                         names))
    assert elapsed < 1.0, (shape, elapsed)


# The verification's 248-line corpus of sector guidance and the lines of its
# over-removal probes: none of it is a name, and every line must stay.
GUIDANCE_CORPUS = [
    '# Sector Guide: General Corporate Lending',
    '## 1. Overview',
    '## 2. Promoter Group and Management',
    "- The Promoter Group's shareholding should stay above 51% through the tenor.",
    '- Pledged Holding above 20% of the Promoter Holding is a warning sign.',
    '- Total Holding of the Promoters, and any pledge on it, belongs in the summary.',
    '- Institutional Holding above 25% usually means better disclosure.',
    '- A Holding Company structure adds structural subordination at the Holdco level.',
    "- Read the Holding Company's standalone cash flows, not only the consolidated ones.",
    '- Other Group Companies should be listed with their exposure and rating.',
    '- Key Group Companies and their linkages go in Annexure 2.',
    "- Major Group Companies with losses can draw on the Borrower's cash.",
    '- These Group Companies often share management and treasury.',
    '- Monitor Group cash flows quarterly where the Borrower funds Group entities.',
    '- Check Group exposure across all lenders before the sanction.',
    '- Consolidated Group leverage matters more than the standalone figure.',
    '- Consolidated figures should be read under Ind AS 110.',
    '## 3. KEY RISKS AND MITIGANTS',
    '## 4. FINANCIAL ANALYSIS',
    '- Keep DSCR above 1.25x in every year of the tenor; the average should exceed 1.40x.',
    '- TOL/TNW below 3.0x is comfortable; above 4.0x needs a reason.',
    '- Total Debt/EBITDA under 3.5x is the norm for an investment-grade name.',
    '- Interest cover of 2.0x is the floor for a BBB rating.',
    '- Current Ratio of 1.33 is the norm the bank uses for working capital.',
    '- Use audited figures for FY24 and provisional figures for FY25.',
    '- Q1FY26 results are often seasonal; do not annualise them.',
    "- H1 and Q3 numbers need the auditor's limited review.",
    '## 5. WORKING CAPITAL ASSESSMENT',
    '- Inventory Holding Period above 90 days needs a reason.',
    '- Raw Material Holding of more than two months is unusual outside sugar.',
    '- Finished Goods Holding rises before a price fall.',
    '- Receivables Holding above 120 days is a warning in trading.',
    '- Stock Holding and Debtors Holding drive the drawing power.',
    '- Cash Holdings above 10% of assets may be trapped in subsidiaries.',
    '- The Tandon Committee norms and the second method of lending still guide MPBF.',
    '- Drawing power should be computed on paid stock only.',
    '## 6. RATINGS AND REGULATION',
    '- Ratings from CRISIL, ICRA, CARE and India Ratings are accepted.',
    "- Fitch, Moody's and S&P ratings apply for foreign currency borrowings.",
    "- A rating below BBB- needs the Credit Committee's approval.",
    "- RBI's Large Exposure Framework caps exposure to a single counterparty at 20% of Tier 1 capital.",
    '- Basel III requires a Common Equity Tier 1 ratio of at least 5.5% plus buffers.',
    "- SEBI's LODR rules apply to listed borrowers.",
    '- The RBI Working Group report on digital lending sets the expectations.',
    '- The Working Group recommended a cap on lending through apps.',
    '- Working Capital limits are reviewed every 12 months.',
    '- Ind AS 109 expected credit loss staging applies to NBFCs.',
    '- IFRS 9 Stage 2 accounts need a closer look.',
    '## 7. SECURITY',
    '- A first pari passu charge on fixed assets is the usual security.',
    '- A Corporate Guarantee from the Parent Company supports the SPV.',
    '- Personal Guarantees of the Promoters are standard for unlisted companies.',
    '- An escrow account with a waterfall protects lenders in project finance.',
    '## 8. TERMS',
    '- A 7-year term loan with a 2-year moratorium suits a greenfield project.',
    "- Tenors beyond 15 years need the Board's approval.",
    '- Pricing is usually linked to the 1-year MCLR or the 3-month T-bill rate.',
    '- USD loans need a hedge; INR loans to exporters carry a natural hedge.',
    "- A EUR or GBP facility needs the treasury's view on the swap cost.",
    '- AED-denominated facilities carry no currency risk for the bank in the UAE.',
    '# Steel',
    '## STEEL SECTOR OVERVIEW',
    '- Integrated steel plants have better margins than secondary producers.',
    '- MS BILLETS AND TMT BARS are the main products of secondary producers.',
    '- MS Billets and MS Ingots trade at thin margins.',
    '- Iron ore and coking coal prices drive costs; check the pass-through clause.',
    '- Capacity utilisation above 80% is healthy; below 60% is a concern.',
    '- EBITDA per tonne is the key measure; compare it with peers.',
    '- Captive Power Plant (CPP) capacity lowers the cost of power.',
    '- Capt. Power Plant costs should be read per unit generated.',
    '- Imports from China and FTA countries pressure domestic prices.',
    '- Safeguard duty and anti-dumping duty decisions move prices quickly.',
    '- The DRI route depends on non-coking coal from linked mines.',
    '- Steel Group companies with mining assets are more resilient.',
    '- ## Key Ratios for Steel',
    '- Net Debt/EBITDA above 4x is a red flag in a downturn.',
    '- Inventory of 60 to 75 days is typical for long products.',
    '# Cement',
    '## CEMENT: KEY DRIVERS',
    '- Regional pricing matters more than the national average.',
    '- Cement demand in Gujarat and Rajasthan follows infrastructure spending.',
    '- Limestone reserves of 30 years or more are expected for a new plant.',
    '- Freight is 25% to 30% of the cost; rail coverage is an advantage.',
    '- Power and fuel costs depend on pet coke and imported coal prices.',
    '- Waste Heat Recovery Systems cut power costs by 10% or more.',
    '- Clinker capacity, not grinding capacity, limits output.',
    '- Capacity additions in the East and Central regions may weigh on prices.',
    '- EBITDA per tonne below the industry median is a weakness.',
    "- The Cement Group's market share in its region is the key strength.",
    '# Textiles',
    '## Textiles and Apparel',
    '- Cotton prices swing with the monsoon and MSP decisions.',
    '- Spinning mills face thin margins when cotton prices rise faster than yarn.',
    '- Integrated players from fibre to garment are more stable.',
    '- Exports to the US and EU carry order-book visibility of three to six months.',
    '- The PLI scheme for MMF and technical textiles supports new capacity.',
    '- Reverse osmosis (RO) plants are needed for dyeing units under ZLD norms.',
    '- Effluent treatment plants and Zero Liquid Discharge are a regulatory must.',
    '- Working capital cycles of 120 to 150 days are common for exporters.',
    '- Rebate of State and Central Taxes and Levies (RoSCTL) supports garment exporters.',
    '# NBFCs and Financial Services',
    '## NON-BANKING FINANCIAL COMPANIES',
    '- A Non-Banking Financial Company (NBFC) must keep a capital adequacy ratio of 15%.',
    '- Non-Banking Financial Companies in the upper layer face bank-like rules.',
    '- A Housing Finance Company is regulated by the RBI and supervised by the NHB.',
    '- Housing loans to the Low Income Group (LIG) and Economically Weaker Section carry subsidy.',
    '- An Asset Management Company earns fees linked to assets under management.',
    '- Asset quality is the first test: watch GNPA and NNPA trends.',
    '- Asset Liability Management gaps in the 1-year bucket need a contingency plan.',
    '- An Asset Reconstruction Company buys stressed loans at a discount.',
    '- A Core Investment Company holds at least 90% of its assets in group companies.',
    '- Micro Finance Institutions lend to joint liability groups.',
    '- Micro, Small and Medium Enterprises need collateral-free lending under CGTMSE.',
    '- Gold loan NBFCs keep LTV within 75%.',
    '- Standard Assets need a provision of 0.40% under RBI norms.',
    '- Stage 3 assets above 5% need a closer look at collections.',
    '- Tier 1 capital below 10% limits growth for an NBFC.',
    '- Borrowings from banks above 60% of liabilities concentrate funding risk.',
    '- A Credit Information Company report is mandatory for every borrower.',
    '- An Infrastructure Finance Company must deploy 75% of assets in infrastructure.',
    '- Co-lending with banks under the RBI framework shares risk 80:20.',
    '- One Person Company (OPC) borrowers have limited governance.',
    '- A Section 8 Company cannot distribute profits.',
    '- A Producer Company owned by farmers can borrow under NABARD schemes.',
    '- Total Holding by the Promoters should not fall below 26% for an NBFC.',
    '# Real Estate',
    '## REAL ESTATE DEVELOPERS',
    '- A Real Estate Company with a land bank in metros carries lower risk.',
    '- Real Estate developers depend on pre-sales; track bookings and collections.',
    '- RERA registration is mandatory for every project above 500 square metres.',
    '- Land Holdings should be valued at circle rates, not market rates.',
    '- Small Land Holdings in a project area slow down aggregation.',
    '- Escrow of 70% of collections under RERA protects buyers and lenders.',
    '- An SPV for each project ring-fences cash flows.',
    '- JV and JDA structures share land and development risk.',
    '- Unsold inventory above 24 months of sales is a warning.',
    '- Commercial leasing gives annuity income; check the WALE.',
    '- Road access and approvals drive the project timeline.',
    '- Dubai off-plan sales depend on payment plans.',
    '- In Abu Dhabi, freehold zones are limited for foreign buyers.',
    '# Contracting and Infrastructure',
    '## EPC CONTRACTORS',
    '- An order book of 2.5x to 3.5x of revenue gives visibility.',
    '- Unbilled revenue above 30% of revenue is a warning sign.',
    '- Mobilisation advances and retention money tie up working capital.',
    '- Bank guarantees for performance and advances need sanctioned BG limits.',
    '- HAM road projects carry less traffic risk than BOT toll projects.',
    '- NHAI and state agencies may pay late; read the arbitration history.',
    '- Road projects need 80% of land in hand before the appointed date.',
    '- City Gas Distribution projects need PNGRB authorisation.',
    "- A JV partner's track record matters for prequalification.",
    '- Joint Venture accounts are consolidated under Ind AS 111.',
    '- The Working Group on Infrastructure Financing proposed longer tenors.',
    '- Contractors in the Gulf face long receivable cycles from government clients.',
    '# Trading',
    '## Trading Companies',
    '- A Trading Company earns thin margins; volume and turnover matter.',
    '- Commodity traders need hedging policies and stop-loss limits.',
    '- Receivable days above 90 and payable days below 30 stretch liquidity.',
    '- LC-backed sales reduce counterparty risk.',
    '- Trade receivables discounting through TReDS improves cash flow.',
    '- Inventory financing needs a warehouse receipt from an accredited warehouse.',
    '- Collateral managers should report stock weekly.',
    '- Re-export trade from Jebel Ali carries freight and customs risks.',
    '# Hospitality',
    '## HOTELS AND RESORTS',
    '- Occupancy above 70% and ARR growth signal a healthy market.',
    "- RevPAR is the key measure; compare it with the city's competitive set.",
    '- Hotel projects need 3 to 4 years from land to opening.',
    '- Management contracts with international brands support occupancy.',
    '- Seasonality in leisure markets calls for a debt service reserve account.',
    '- A DSRA of two quarters of debt service is usual for hotels.',
    '- F&B revenue above 35% of total revenue is typical for city hotels.',
    '- The Expo and events calendar affects occupancy in Dubai.',
    '# Healthcare',
    '## Hospitals',
    '- Average revenue per occupied bed (ARPOB) and occupancy drive hospital margins.',
    '- A new hospital takes 3 to 5 years to break even.',
    '- Doctor retention and the specialty mix matter for revenue.',
    '- Payer mix matters: insurance, government schemes and cash patients.',
    '- Ayushman Bharat rates are lower than private insurance rates.',
    '- Trust hospitals and society-run hospitals have restricted surpluses.',
    '- Diagnostic chains have high fixed costs and need volume.',
    '- Pharma companies face USFDA inspection risk; read the latest Form 483 status.',
    "- Dr. and Cr. entries in the hospital's bank statement should match receipts.",
    '# Power',
    '## POWER GENERATION AND DISTRIBUTION',
    '- PPA tenor of 25 years with a state discom is standard for solar projects.',
    '- Discom payment delays are the key risk; LPS rules have helped.',
    '- Plant Load Factor above 80% is good for thermal plants.',
    '- CUF of 20% to 25% is typical for solar in western India.',
    "- A Power Distribution Company's AT&C losses drive its finances.",
    '- Transmission projects under TBCB have low risk once commissioned.',
    '- Hydro projects carry geological risk during construction.',
    '- A Power Finance Corporation loan often sits alongside bank debt.',
    '- Green hydrogen and battery storage need new risk frameworks.',
    '- Renewable Energy Certificates add revenue but are volatile.',
    '# Telecom',
    '## TELECOM AND TOWERS',
    "- A Tower Company's tenancy ratio drives returns.",
    '- Tower tenancy above 2.0x is healthy.',
    '- ARPU and subscriber churn are the key measures for operators.',
    '- Spectrum payments are long-dated liabilities; read the DoT schedule.',
    "- AGR dues have strained operators' balance sheets.",
    '- Fibre assets support 5G rollout and enterprise revenue.',
    "- A DR site and backup power are part of the operator's resilience plan.",
    '- DR DRILLS SHOULD BE RUN EVERY QUARTER.',
    '# Auto Components',
    '## Auto Components and OEM Suppliers',
    '- Auto Components suppliers depend on OEM volumes and model cycles.',
    '- Revenue from the top three OEMs above 60% is a concentration risk.',
    '- EV transition risk is high for engine and transmission parts makers.',
    '- Bharat Stage VI norms raised the content per vehicle.',
    '- Raw material pass-through to OEMs lags by one quarter.',
    '- Exports to Europe and North America add currency risk in EUR and USD.',
    '- PLI incentives for advanced automotive technology support capex.',
    '- Tooling costs and PPAP approvals delay new programmes.',
    '- Clusters in Chennai, Pune and Sri City host most suppliers.',
    '# Agriculture and Food Processing',
    '## AGRICULTURE',
    '- Crop loans depend on the monsoon; read the IMD forecast.',
    '- Kisan Credit Card limits follow the scale of finance for each crop.',
    '- Fragmented Land Holdings limit mechanisation.',
    '- Warehouse receipts under WDRA give eligible collateral.',
    '- Sugar mills face cane price arrears when sugar prices fall.',
    '- FRP and SAP for cane drive the cost of sugar mills.',
    '- Rice millers exporting basmati need MEP and quality certifications.',
    '- Dairy co-operatives pay farmers weekly; check the milk procurement price.',
    '- Edible oil refiners face import duty changes; track the duty notifications.',
    '- Agri commodity prices are volatile; check the MSP and the export policy.',
    '- Food processing units under PMKSY get capital subsidy.',
    '- The Export Credit Guarantee Corporation of India (ECGC) covers export receivables.',
    '- Export incentives under RoDTEP support processed food exporters.',
    '| Ratio | Norm | Watch |',
    '|---|---|---|',
    '| DSCR | 1.25x | Below 1.10x |',
    '| TOL/TNW | 3.0x | Above 4.0x |',
    '| Current Ratio | 1.33 | Below 1.10 |',
    '| Interest Cover | 2.0x | Below 1.5x |',
    '| Particulars | FY24 | FY25 Est. |',
    '| Revenue Est. | per budget | per plan |',
    '| Holding Period | Raw Material Holding | Finished Goods Holding |',
    '- Exports to Sri Lankan buyers grew; the Sri Lankan rupee is volatile.',
    '- SRI LANKAN DEMAND',
    '- City Gas Distribution networks need PNGRB approval.',
    '- MS PIPES AND TUBES face import competition.',
    '- MS EXCEL MODELS SHOULD BE LOCKED BEFORE THE COMMITTEE.',
    '- DR SITE COSTS ARE PART OF CAPEX.',
    '- Debit (Dr) and Credit (Cr) entries should agree.',
    '- Legal & Prof. Fees above 1% of revenue need a look.',
    '- Prof. Tax and other state levies are small.',
    '- Eng. Services revenue is lumpy.',
    '- A DSCR of 1.25x; Fees are paid upfront.',
    '- Check Group exposure across all lenders before sanction.',
    '- Monitor Group cash flows quarterly for leakage.',
    '- Raw Material Holding of more than two months needs a reason.',
    '- Total Holding of the Promoters should stay above 51%.',
    '- A Non-Banking Financial Company (NBFC) must keep its capital ratio.',
    '- A Housing Finance Company is regulated by the RBI and the NHB.',
    '- An Asset Management Company earns fees on assets under management.',
    '- The Working Group recommended a cap on unhedged exposure.',
    '- An Insurance Company must keep a solvency margin of 150%.',
    '- The Group Company structure needs a map.',
    '- A Shipping Company earns charter hire.',
    '- A Power Company sells to the grid under a PPA.',
    '- A Steel Company is exposed to iron ore prices.',
    '- A Cement Company faces freight costs.',
    '- A Finance Company needs a diversified borrowing base.',
    '- A Leasing Company carries residual value risk.',
    '- The Lead Bank convenes the Consortium.',
    '- Ask for the Group structure chart.',
    '- Stock Holding Period is read with debtor days.',
    '- Debtor Holding is read in days of sales.',
    '- Average Holding Period of finished goods is 45 days.',
    '- A Credit Holding of more than 10% needs approval.',
    "- A rating below BBB- needs the Credit Committee's approval.",
    '- Revenue Holding Pattern matters.',
    '- A Road Company with toll rights is safer.',
    '- MS pipes and MS plates are the main products.',
    '- MS SCRAP PRICES DRIVE MARGINS.',
    '- MR NOTES MUST BE FILED.',
    '- A Capt Power Plant lowers costs.',
    '| FY24 Act. | FY25 Est. | FY26 Proj. |',
    '- DRI and MS ingots feed the rolling mill.',
    '- Plant utilisation above 80% is healthy.',
    '- City gas distribution needs a licence.',
    '- Lankan tea prices are volatile.',
    '- A cement group or a steel group may cross-guarantee.',
]

# Headings that join a word to a suffix word (VD-01), with and without "&".
GUIDANCE_HEADINGS = [
    "- Cover Borrower Profile & Group Structure the way the bank's format sets it out.",
    '- Under Obligor Background & Group Structure, show every layer to the ultimate parent.',
    '- Ownership & Group Structure should name the ultimate parent.',
    '- Ownership & Group Structure: show the chain to the ultimate parent.',
    '- Describe the Shareholding & Group Structure, then the management.',
    '- Shareholding & Group Structure should name every layer.',
    '- Management & Group Structure come before the financials.',
    '- Directors & Company Secretary sign the board resolution.',
    '- Ownership & Holding Structure: show the chain to the ultimate parent.',
    '- Legal & Group Structure charts belong in the annex.',
    '- Background & Group Profile comes first.',
    '- Capital & Holding Structure: list each layer.',
    '- Key Management & Group Companies need a short profile each.',
    '## Borrower Profile & Group Structure',
    '## Ownership & Holding Structure',
    '## Obligor Background & Group Structure',
    '- Promoter & Group Background comes first.',
    '- Corporate & Group Structure is shown as a chart.',
    '- Business & Group Overview leads the memo.',
    "- Cover Borrower Profile Group Structure the way the bank's format sets it out.",
    '- Ownership Group Structure: show the chain to the ultimate parent.',
    '- Legal Group Structure charts belong in the annex.',
    '- Background and Group Structure comes first.',
    '- Ownership and Group Structure: show the chain.',
    '- Directors and Company Secretary sign the board resolution.',
    # a plural of the vocabulary before a firm's join and a capital (V5-1)
    '## Lessees & Partners Exposure',
    '## Integrators & Partners Pipeline',
    '## Hyperscalers & Partners Demand',
    '## Telcos & Partners Towers',
    '## OEMs & Partners Programme',
    '| OEMs & Partners Programme | 40% |',
    '## Hoteliers & Partners Revenue Share',
    'Hoteliers & Partners Revenue Share runs 60:40.',
    '## Remitters & Partners Corridors',
    'The Brewers & Co. Review is published each spring.',
    '## Carriers & Associates Review',
    '## Shippers & Company Overview',
    '## Landlords & Sons Exposure',
    '## Fabricators & Co. Exposure',
    '## Lessors and Partners Review',
    '## Weavers and Associates Overview',
]

# Kinds of company, legal categories and sector phrases before an everyday
# suffix: guidance, not names.
GUIDANCE_KINDS_OF_COMPANY = [
    "- Indian Companies Act 2013 requires a board of at least three directors.",
    "- The Limited Liability Partnership Act governs LLPs.",
    "- A Private Limited Company may not invite the public to subscribe.",
    "- Public Limited Companies must have at least seven members.",
    "- International Finance Corporation loans carry covenants.",
    "- Export Credit Guarantee Corporation cover helps exporters.",
    "- Farmer Producer Companies need working capital in the sowing season.",
    "- Insurance Broking Companies earn commission income.",
    "- Port Trust land is leased, not sold.",
    "- Free Zone Establishment (FZE) has one shareholder.",
    "- Free Zone Company (FZCO) has two or more shareholders.",
    "- A Limited Liability Company (LLC) needs a memorandum.",
    "- A Public Joint Stock Company (PJSC) lists its shares.",
    "- A Sole Establishment is owned by one person.",
    "- A Dormant Company files a short return.",
    "- A Wholly Owned Subsidiary needs a board resolution.",
    "- A Real Estate Investment Trust distributes most of its income.",
    "- A Multi-State Cooperative Society is regulated centrally.",
    "- A Conglomerate Group spreads risk.",
    "- Omani Closed Joint Stock Companies (SAOC) do not list.",
    "- Malaysian Private Limited Companies (Sdn Bhd) are common.",
    "- Singapore Private Limited Companies (Pte Ltd) file with the registrar.",
    "- A Microfinance Company lends to joint liability groups.",
    "- A Distressed Company needs a turnaround plan.",
    "- An Insurtech Company sells policies online.",
    "- A Dealership Company holds vehicle inventory.",
    "- Wholesaler Traders work on thin margins.",
    "- A Franchisee Company pays royalties.",
    "- Courier Companies depend on fuel prices.",
    "- Bullion Traders carry price risk.",
    "- Garmenting Industries employ many workers.",
    "- A Readymix Company sells concrete by the cubic metre.",
]

# Lines whose identifier and figure shapes belong to the figure rules: no name
# placeholder may appear in them.
GUIDANCE_FIGURE_SHAPES = [
    '- Bearer instruments are not acceptable as security.',
    '- Bearer securities and bearer debentures should be avoided.',
    '- Commission the 2 RO plants before the dyeing line starts.',
    '- Compare FY23 FY24 FY25 margins in one table before writing the trend.',
    '- The trend over 2022 2023 2024 should be read with the order book.',
]

# The fourth verification (FIX4): public bodies led by a place (item 1), a kind
# of company named by an acronym and the capitals spelling of a mixed-case legal
# form (item 2), and the AML standard setters (item 5). The two held-out lines
# that changed at 4d3e7db come first.
GUIDANCE_FOURTH = [
    "A (Pty) Ltd is a private company; an SOC Ltd is state-owned; an NPC is non-profit.",
    "APRA's APS 220 sets credit risk management standards for ADIs.",
    "- ADI APS 112 sets capital.",
    # item 1: statutory and public bodies, and their places in other lines
    "- Port dues to the Mumbai Port Trust rank ahead of the lenders.",
    "- Mumbai Port handles most of the city's container traffic.",
    "- The Kerala Financial Corporation co-lends to small hotels.",
    "- Delhi Transport Corporation buses run on CNG.",
    "- The Delhi Transport Department sets the fares.",
    "- Chennai Port Trust land is leased, not sold.",
    "- Chennai Port volumes rose in FY24.",
    "- The Pune Municipal Corporation approves the building plan.",
    "- Flats within Pune Municipal limits pay higher stamp duty.",
    "- Haryana Financial Corporation loans fund small units.",
    "- Punjab Financial Corporation and Rajasthan Financial Corporation lend to MSMEs.",
    "- The Surat Municipal Corporation collects property tax.",
    "- Nagpur Municipal Corporation approves the layouts.",
    "## Nagpur Municipal Area",
    # item 2: a kind of company named by an acronym before a legal form
    "- An SPV LLC holds the project assets.",
    "- A JV LLC between the sponsors holds the plant.",
    "- A WOS Pvt Ltd of a foreign parent needs a comfort letter.",
    "- A PSU Ltd pays a dividend to the state.",
    "- An NBFC Ltd must register with the central bank.",
    "- An SME LLC needs a trade licence.",
    "- An MSME Pvt Ltd gets priority sector credit.",
    "- An OPC Pvt Ltd has one member.",
    "- An MNC Ltd subsidiary often pays royalty to its parent.",
    "- A GRE LLC may carry implicit government support.",
    "- An SOE Ltd needs the ministry's approval for large loans.",
    "- An ADGM SPV Ltd holds the aircraft.",
    # item 2: the capitals spelling of SpA, Bhd and ApS as an ordinary capitals word
    "- Signed SPA",
    "| Signed SPA | Yes |",
    "## Key SPA Terms",
    "## Off-Plan SPA Checks",
    "- Review the Developer SPA before the escrow release.",
    "- A Tripartite SPA binds the bank too.",
    "- The Initial SPA is replaced by the final one.",
    # item 5: the AML standard setters are sector context
    "- The Wolfsberg Group questionnaire is standard for correspondent banks.",
    "- The Egmont Group links the financial intelligence units.",
]


def _names_in(text: str) -> int:
    return text.count(NAME)


@pytest.mark.parametrize("line", GUIDANCE_CORPUS + GUIDANCE_HEADINGS + GUIDANCE_KINDS_OF_COMPANY
                         + GUIDANCE_FOURTH)
def test_the_verification_corpus_of_guidance_is_left_as_it_is(line):
    assert _screen(line) == line


def test_the_verification_corpus_screened_as_one_guide_loses_no_word():
    # learning across the guide must not spread a false positive (VS-9)
    sections = {f"s{i}": line for i, line in enumerate(GUIDANCE_CORPUS + GUIDANCE_HEADINGS
                                                       + GUIDANCE_FOURTH)}
    out, removals = screen.screen_content({"overview": "", "sections": sections}, NOBODY)
    assert out["sections"] == sections
    assert removals == []
    text = "\n".join(GUIDANCE_CORPUS + GUIDANCE_HEADINGS + GUIDANCE_FOURTH)
    assert screen.screen_text(text, "x", NOBODY)[0] == text


@pytest.mark.parametrize("line", GUIDANCE_FIGURE_SHAPES)
def test_identifier_and_figure_shapes_in_guidance_lose_no_word_to_a_name_rule(line):
    assert _names_in(_screen(line)) == 0


# ============== the second verification (FIX2): two tiers of legal suffix
@pytest.mark.parametrize("suffix", ["Ltd", "LLC", "PJSC", "Pvt Ltd", "HUF", "(HUF)", "JSC",
                                    "Berhad", "Tbk", "K.K.", "A/S", "Oy", "S.A.E.", "A.Ş."])
def test_a_strong_suffix_makes_any_capitalised_head_a_name(suffix):
    # ordinary words before an unambiguous legal form are still a name
    assert _screen(f"- Gulf Example Cement {suffix} pays late.") == f"- {NAME} pays late."


@pytest.mark.parametrize("line", [
    "- An Indian Pvt Ltd company must file annual returns.",
    "- A Malaysian Sdn Bhd files audited accounts.",
    "- A UAE LLC needs a local partner in some activities.",
    "- A Saudi LLC is the usual form for a family business.",
    "- Most Indian Private Limited companies are family owned.",
    "- A Dubai FZ LLC needs a trade licence.",
    "- An Omani SAOG must list on the exchange.",
    "- A Qatari WLL is common for contractors.",
    "- A Sdn Bhd files audited accounts.",
    "- A UK PLC can raise public equity.",
    "- A German GmbH keeps a commercial register entry.",
    "- An Emirati PJSC publishes quarterly results.",
    "- A Bahraini B.S.C. (c) is a closed company.",
    "- Singapore Pte Ltd companies file with the registrar.",
    "- A Kuwaiti KSCC is a closed company.",
    "- Gulf WLL structures often hide related parties.",
    "- An Abu Dhabi LLC needs a licence from the emirate.",
])
def test_a_legal_form_after_only_a_place_is_a_kind_of_company(line):
    # a place and the words of a legal form say what kind of company, not which
    assert _screen(line) == line


@pytest.mark.parametrize("company", [
    "Contoso Sdn Bhd", "Northwind FZ LLC", "Fabrikam Pvt Ltd", "Tailspin GmbH",
    "Dubai Contoso LLC", "Northwind Holding LLC", "Gulf Fabrikam WLL",
    "Indian Contoso Pvt Ltd", "Abu Dhabi Northwind PJSC"])
def test_a_legal_form_after_a_place_and_a_name_word_is_a_name(company):
    assert _screen(f"- {company} pays late.") == f"- {NAME} pays late."


@pytest.mark.parametrize("phrase", [
    "Other Group Companies", "Key Group Companies", "Check Group exposure",
    "Inventory Holding Period", "A Housing Finance Company", "A Real Estate Company",
    "The Working Group", "A Tower Company's", "A Section 8 Company", "FY25 Est.",
    "Revenue Est.", "A Public Charitable Trust", "An Educational Society", "A Family Trust",
    "Small Industries", "Micro, Small and Medium Enterprises", "Joint Venture Partners",
    "Commodity Traders", "Sugar Mills", "An Office REIT", "Key SE Asian markets",
    "Prices Per KG", "One Person Company (OPC)", "A Hindu Undivided Family (HUF)",
    "The RBI Working Group", "Other Limited Companies",
    # "OPC" is also Ordinary Portland Cement (fixer B's keep list): weak
    "53 Grade OPC", "Prices of 53 Grade OPC", "Cement OPC", "43 Grade OPC and PPC"])
def test_a_weak_suffix_needs_a_distinctive_word_before_it(phrase):
    text = f"- {phrase} matter here."
    assert _screen(text) == text


@pytest.mark.parametrize("company", [
    "National Fabrikam Company", "Contoso Charitable Trust", "Northwind Educational Society",
    "Tailspin Welfare Society", "Contoso Foundation", "The Northwind Family Trust",
    "Contoso Infrastructure Investment Trust", "Northwind Office REIT", "Fabrikam Industries",
    "Contoso Enterprises", "Northwind Partners", "Fabrikam Associates", "Contoso Traders",
    "Contoso OPC", "Northwind Cement OPC",
    "Northwind Textile Mills", "Tailspin Urban Co-operative Credit Society",
    "Northwind & Company", "Tailspin & Brothers", "Contoso Holding", "Fabrikam Stål AB",
    "Tailspin Chemicals SE", "Fabrikam Logistik KG", "Tailspin Community Energy CIC"])
def test_a_weak_suffix_after_a_distinctive_word_is_a_name(company):
    out = _screen(f"- {company} pays late.")
    assert "Contoso" not in out and "Northwind" not in out and "Fabrikam" not in out \
        and "Tailspin" not in out, out
    assert NAME in out


@pytest.mark.parametrize("company", [
    "Contoso Kumar HUF", "Test Person (HUF)", "CONTOSO KUMAR (HUF)", "Northwind & Sons (HUF)",
    "Contoso General Trading (L.L.C.)", "Northwind Trading (LLC)",
    "El Fabrikam for Industries S.A.E.", "Tailspin Cement JSC", "Contoso İnşaat A.Ş.",
    "FABRIKAM ENERJİ A.Ş.", "Northwind Tekstil San. ve Tic. Ltd. Şti.", "Tailspin Holding A.Ş.",
    "Contoso Plantations Berhad", "Northwind Palm Oil Sendirian Berhad", "PT Contoso Indah Tbk",
    "Fabrikam K.K.", "Fabrikam Kabushiki Kaisha", "Contoso Industrie S.A.S.",
    "Contoso Industrie SAS", "Northwind Ibérica S.L.", "Tailspin Shipping A/S",
    "Contoso Paper Oy", "Northwind Offshore ASA", "Contoso Polska Sp. z o.o.",
    "Northwind Holdco S.à r.l.", "Fabrikam Trading Sàrl", "Fabrikam Anlagen KGaA",
    "Contoso Siam Public Company Limited", "Northwind Viet Joint Stock Company",
    "Tailspin (Shenzhen) Electronics Co., Ltd."])
def test_more_legal_forms_are_suffixes(company):
    out = _screen(f"- {company} pays late.")
    assert out == f"- {NAME} pays late.", (company, out)


@pytest.mark.parametrize("text, expected", [
    ("- It is a Contoso Group-owned hotel company.", f"- It is a {NAME}-owned hotel company."),
    ("- The loan is Northwind Ltd-backed.", f"- The loan is {NAME}-backed."),
    ("- M/s.Contoso Traders is the dealer.", f"- {NAME} is the dealer."),
    ("- eContoso Solutions Pvt Ltd builds software.", f"- {NAME} builds software."),
    ("- Contoso.com Ltd sells online.", f"- {NAME} sells online."),
    ("- PT Northwind Jaya makes tiles.", f"- {NAME} makes tiles."),
])
def test_a_hyphen_after_a_suffix_m_s_with_no_space_and_brand_forms(text, expected):
    assert _screen(text) == expected


@pytest.mark.parametrize("company", [
    "Contoso Inds. Ltd.", "Contoso Mfg. Co. Ltd.", "Contoso Engg. Works Pvt. Ltd.",
    "Contoso Intl. Pvt Ltd", "Contoso Corpn. Ltd.", "Contoso Mktg. Pvt. Ltd.",
    "Contoso Agro Inds. (P) Ltd.", "Northwind Chem. & Pharma. Ltd.",
    "Fabrikam Const. Co. W.L.L.", "Tailspin Gen. Trdg. LLC", "Contoso St. Louis Holdings",
    "Fabrikam Trdg. Est.", "Northwind Bros. & Co."])
def test_an_abbreviated_word_with_a_full_stop_is_part_of_the_name(company):
    assert _screen(f"- {company} pays late.") == f"- {NAME} pays late.", company


def test_a_full_stop_after_a_word_still_ends_a_sentence():
    # a dotted word joins a name only before another word of it, not before "The"
    assert _screen("- M/s Fabrikam Traders. The firm pays late.") == \
        f"- {NAME}. The firm pays late."
    assert _screen("- Contoso Inds. The Group reports.") == "- Contoso Inds. The Group reports."


# ===================================================== VD-01: "&" headings
@pytest.mark.parametrize("text", [
    "- Contoso & Co. is the offtaker.", "- Fabrikam & Sons is the offtaker.",
    "- Northwind & Company supplies the steel.", "- Fabrikam & Example LLC is the offtaker.",
    "- Contoso & Sons Trading LLC is the offtaker."])
def test_the_names_the_ampersand_rule_is_for_still_go(text):
    out = _screen(text)
    assert "Contoso" not in out and "Fabrikam" not in out and "Northwind" not in out, out


def test_an_ampersand_heading_with_a_distinctive_word_stays_a_heading():
    # "&" straight before a weak suffix that a capitalised word follows is a heading
    text = "- Contoso Profile & Group Structure follows."
    assert _screen(text) == text
    assert _screen("- Northwind Group Structure is complex.") == \
        f"- {NAME} Structure is complex."


# ============================================== two tiers of honorific
@pytest.mark.parametrize("person", [
    "Sh. Test Person", "Sh Test Person", "Thiru. Test Person", "Tmt. Test Person",
    "Shrimati Test Person", "Km. Test Person", "Haji Example Placeholder",
    "Hj. Example Placeholder", "Al-Haj Example Placeholder", "Haj Example Placeholder",
    "HRH Prince Example bin Placeholder", "Seyed Example Placeholder",
    "Dato' Example bin Placeholder", "Datuk Example Placeholder", "Datin Example Placeholder",
    "Tan Sri Example Placeholder", "Tengku Example Placeholder", "Encik Example Placeholder",
    "Puan Example Placeholder", "Agha Example Placeholder", "Mohandes Example Placeholder",
    "Sayın Example Placeholder", "Atty. Example Placeholder", "Khun Example Placeholder",
    "Mme Example Placeholder", "Frau Example Placeholder",
    # ambiguous ones, before two capitalised words that are no business word
    "Er. Test Person", "CA Test Person", "Adv. Test Person", "Col. Test Person",
    "Lt. Col. Test Person", "Maj. Test Person", "Brig. Test Person", "Gen. Test Person",
    "Prince Example bin Placeholder", "Lord Example Placeholder",
    # "Lady" is an everyday word: the words after it must be no word of the
    # vocabulary at all (FIX3 principle 4)
    "Lady Contoso Placeholder",
    "Herr Example Placeholder", "M. Example Placeholder", "Capt. Test Person",
    "Prof. Test Person", "Eng. Test Person", "Sri Test Person"])
def test_more_honorifics_take_the_name_after_them(person):
    assert _screen(f"- ask {person} today.") == f"- ask {NAME} today.", person


def test_a_turkish_honorific_after_the_name():
    assert _screen("- Example Placeholder Bey is the chairman.") == \
        f"- {NAME} is the chairman."


@pytest.mark.parametrize("text", [
    "- MS BILLETS AND TMT BARS are the main products of a mini steel plant.",
    "- DR DRILLS SHOULD BE RUN EVERY QUARTER.",
    "- MS EXCEL MODELS SHOULD BE LOCKED BEFORE THE COMMITTEE.",
    "- DR SITE COSTS ARE PART OF CAPEX.", "- MR NOTES MUST BE FILED.",
    "- Exports to Sri Lankan buyers grew; the Sri Lankan rupee is volatile.",
    "- Clusters in Chennai, Pune and Sri City host most suppliers.",
    "- Capt. Power Plant costs are lower than grid power.",
    "- Legal & Prof. Fees above 1% of sales need a reason.",
    "- Eng. Services revenue is lumpy.", "- Prof. Tax and other state levies are small.",
    "- CA Firms audit most of them.", "- Gen Z buyers prefer online channels.",
    "- Prince Edward Island ports are small.", "- M. Tech graduates staff the plant."])
def test_an_ambiguous_honorific_before_ordinary_words_stays(text):
    assert _screen(text) == text


def test_an_honorific_name_ends_before_s_o_and_place_words():
    assert _screen("- Mr Test Person S/o Mr Example Person signs.") == f"- {NAME} {NAME} signs."
    # an honorific that opens a place of several words names the place
    # (market_words.PLACE_PHRASES), FIX3 principle 3
    for text in ("- Properties on Sheikh Zayed Road command a premium.",
                 "## SHEIKH ZAYED ROAD TOWERS"):
        assert _screen(text) == text
    assert _screen("- Sheikh Zayed Contoso signed.") == f"- {NAME} signed."


@pytest.mark.parametrize("text, expected", [
    ("- Mr Test Person S/o Example Placeholder signs.", f"- {NAME} {NAME} signs."),
    ("- Ms Example Person D/o Test Placeholder signs.", f"- {NAME} {NAME} signs."),
    ("- Mrs Example Person W/o Late Test Placeholder signs.", f"- {NAME} {NAME} signs."),
    ("- MR TEST PERSON S/O EXAMPLE PLACEHOLDER signs.", f"- {NAME} {NAME} signs."),
])
def test_son_daughter_or_wife_of_names_a_person(text, expected):
    # "S/o", "D/o", "W/o" (son, daughter, wife of) name a person, as an honorific does
    assert _screen(text) == expected


@pytest.mark.parametrize("text", [
    "- Collect the D/O from the shipping line before the goods arrive.",
    "- Set up an S/O for the monthly instalment.",
    "- Loans W/O Collateral carry a higher spread.",
    "- Funding w/o security needs a strong promoter."])
def test_a_standing_or_delivery_order_is_no_name(text):
    assert _screen(text) == text


# ===================================================== firms: VS-18
@pytest.mark.parametrize("text, expected", [
    ("- M/s. Northwind Steels Pvt. Ltd. supplies billets.", f"- {NAME} supplies billets."),
    ("- Messrs A.B. Contoso & Co. are the auditors.", f"- {NAME} are the auditors."),
    ("- M/S. FABRIKAM CASTINGS PVT LTD supplies castings.", f"- {NAME} supplies castings."),
    ("- M/s Contoso Ispat (P) Ltd. buys scrap.", f"- {NAME} buys scrap."),
])
def test_a_firm_takes_its_dotted_suffixes_whole(text, expected):
    assert _screen(text) == expected


# ================================================ short defined names: VS-1
@pytest.mark.parametrize("text, short", [
    ("- Contoso Steels Limited (CSL) is the borrower; CSL pays late.", "CSL"),
    ('- Northwind Logistics LLC ("NWL") is the borrower; NWL pays late.', "NWL"),
    ("- Contoso Steels Pvt Ltd (CSPL) is the borrower; CSPL pays late.", "CSPL"),
    ('- Tailspin Toys Ltd (hereinafter referred to as "TTL") pays late; TTL also owes.', "TTL"),
    ('- Tailspin Toys Ltd (hereinafter "Tailspin") pays late; Tailspin also owes.', "Tailspin"),
    ("- Mr Test Person (TP) signs; TP also guarantees.", "TP"),
    ('- Northwind Cement Ltd ("NCL") is the borrower. NCL\'s plant is new.', "NCL"),
    ('- Contoso Pharma Ltd ("CPL" or "the Company") pays late. CPL owes more.', "CPL"),
    ('- M/s Tailspin Traders ("TT") is the dealer; TT pays late.', "TT"),
])
def test_a_short_name_defined_after_a_name_goes_everywhere(text, short):
    out = _screen(text)
    assert short not in out.replace("[name removed]", ""), out
    assert screen.screen_text(out, "x", NOBODY)[1] == []


def test_a_short_name_defined_in_one_field_goes_from_the_others():
    for definition in ("- Fabrikam Agro Pvt Ltd (FAPL) is the borrower.",
                       '- Fabrikam Agro Pvt Ltd ("FAPL") is the borrower.'):
        out, _removals = screen.screen_content(
            {"overview": "", "sections": {"a": definition, "b": "- FAPL has a DSCR of 1.4x."}},
            NOBODY)
        assert out["sections"]["b"] == f"- {NAME} has a DSCR of 1.4x.", definition
    out, _removals = screen.screen_content(
        {"overview": "", "sections": {"a": '- Fabrikam Metals Ltd ("FML") is the borrower.',
                                      "b": "| FML | 1.3x | 2.1x |"}}, NOBODY)
    assert out["sections"]["b"] == f"| {NAME} | 1.3x | 2.1x |"


def test_a_listed_short_name_in_capitals_matches_as_a_whole_word_only():
    index = NameIndex(["CSL"], [])
    assert screen.screen_text("- CSL pays; CSLs and csl stay.", "x", index)[0] == \
        f"- {NAME} pays; CSLs and csl stay."
    # a defined term that is a finance acronym or an everyday word goes where it
    # is defined and is learnt in its own field only (V3-16)
    out, _removals = screen.screen_content(
        {"overview": "", "sections": {"a": '- Contoso Finance Ltd ("NBFC") lends.',
                                      "b": "- Each NBFC reports."}}, NOBODY)
    assert out["sections"] == {"a": f"- {NAME} lends.", "b": "- Each NBFC reports."}


# ================================================ learning: VS-4, VS-9, VS-15
def test_a_name_met_in_capitals_is_learnt_in_title_case():
    content = {"overview": "## PROFILE OF NORTHWIND STEELS LIMITED",
               "sections": {"a": "- Northwind Steels sells billets.",
                            "b": "- Northwind is the borrower.",
                            "c": "| MR. TEST FABRIKAM | CHAIRMAN |\n- Fabrikam founded the firm."}}
    out, _removals = screen.screen_content(content, NOBODY)
    assert out["sections"]["a"] == f"- {NAME} sells billets."
    assert out["sections"]["b"] == f"- {NAME} is the borrower."
    assert out["sections"]["c"] == f"| {NAME} | CHAIRMAN |\n- {NAME} founded the firm."


@pytest.mark.parametrize("first, later", [
    ("- Al Contoso General Trading LLC is the borrower.", ["- Al Contoso pays late.",
                                                           "- Contoso owes the bank."]),
    ("- Emirates Northwind Industries LLC makes pipes.",
     ["- Emirates Northwind exports half its output.", "- Northwind exports."]),
    ("- National Fabrikam Company produces cement.", ["- Fabrikam is the market leader."]),
    ("- Dar Al Tailspin LLC builds villas.", ["- Tailspin bids.", "- Dar Al Tailspin bids."]),
    ("- Gulf Northwind Trading LLC is the borrower.", ["- Northwind Trading pays late.",
                                                       "- Northwind owes the bank."]),
])
def test_a_company_is_learnt_by_its_first_distinctive_word(first, later):
    sections = {"a": first, **{f"b{i}": line for i, line in enumerate(later)}}
    out, _removals = screen.screen_content({"overview": "", "sections": sections}, NOBODY)
    for key, line in out["sections"].items():
        for word in ("Contoso", "Northwind", "Fabrikam", "Tailspin"):
            assert word not in line, (key, line)


def test_a_name_learnt_in_a_later_pass_of_one_field_goes_from_the_others():
    fields = ["- Northwind Steels Ltd is the borrower.", '- Northwind ("Contoso") signs the deed.',
              "- Contoso pays in 90 days."]
    out, _removals = screen.screen_content(
        {"overview": fields[0], "sections": {"a": fields[1], "b": fields[2]}}, NOBODY)
    assert out["sections"]["b"] == f"- {NAME} pays in 90 days."


@pytest.mark.parametrize("span", [
    "The Working Group", "A Real Estate Company", "FY25 Est.", "Capt. Power Plant",
    "DR DRILLS SHOULD BE RUN EVERY QUARTER", "Sri City", "Prof. Fees", "Other Group Companies",
    "Inventory Holding Period", "Asset Management Company", "Credit Holding"])
def test_nothing_is_learnt_from_ordinary_words(span):
    assert screen._learn(span) == []


def test_a_period_token_or_a_finance_acronym_is_never_learnt():
    assert screen._learn("FY25 Holdings Ltd") == []
    assert "DSCR" not in screen._learn('Contoso Steels Ltd ("DSCR")')
    assert screen._learn("NBFC Holdings Ltd") == []


@pytest.mark.parametrize("text", [
    'Northwind Steels Ltd pays. Northwind ("Contoso") signs. Contoso ("Tailspin") pays. '
    "Tailspin+971 4 123 4567 is the line.",
    'Northwind Steels Ltd pays. Northwind ("Contoso") signs. Contoso+971 4 123 4567 is the line.',
    'Northwind Steels Ltd pays. Northwind ("Contoso") signs. Contoso ("Tailspin") pays. '
    'Tailspin ("Fabrikam") pays. Fabrikam owes the bank.',
])
def test_a_chain_of_learning_is_followed_to_its_end(text):
    out, removals = screen.screen_text(text, "x", NOBODY)
    for word in ("Northwind", "Contoso", "Tailspin", "Fabrikam", "+971"):
        assert word not in out, out
    _offsets_point_at_placeholders(out, removals)
    assert screen.screen_text(out, "x", NOBODY) == (out, [])


def test_the_patterns_run_once_however_much_is_learnt(monkeypatch):
    calls = []
    real = screen._candidates

    def counted(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(screen, "_candidates", counted)
    text = 'Northwind Steels Ltd pays. Northwind ("Contoso") signs. Contoso pays late.\n' * 20
    out, _removals = screen.screen_text(text, "x", NOBODY)
    assert "Contoso" not in out and "Northwind" not in out
    assert len(calls) == 1


# ===================== the third verification (FIX3): rules by category
def _guide(**sections) -> dict:
    return screen.screen_content({"overview": "", "sections": sections}, NOBODY)[0]["sections"]


# --- V3-1, principle 3: a place leads a name; the stem is learnt, never the place
@pytest.mark.parametrize("name, stem, place_line", [
    ("- Sohar Fabrikam LLC runs a port warehouse.", "Fabrikam",
     "- The Sohar free zone offers tax holidays."),
    ("- Morbi Northwind Ceramics Pvt Ltd uses gas kilns.", "Northwind",
     "- Tile units in Morbi face gas price risk."),
    ("- Jubail Tailspin Petrochemical Co. buys ethane.", "Tailspin",
     "- Jubail Industrial City hosts the crackers."),
    ("- Klang Contoso Logistics Sdn Bhd runs a depot.", "Contoso",
     "- Port Klang competes for transhipment."),
    ("- Jebel Ali Contoso FZE stores tyres.", "Contoso",
     "- Jebel Ali port handles most containers; Ali Contoso is not here."),
    ("- Ras Al Khaimah Northwind Ceramics PJSC makes tiles.", "Northwind",
     "- Ras Al Khaimah quarries supply aggregates."),
])
def test_a_place_led_name_teaches_its_stem_and_never_the_place(name, stem, place_line):
    out = _guide(a=name, b=f"- {stem}'s margins are thin.", c=place_line.replace(" Contoso", ""))
    assert out["a"].startswith(f"- {NAME} "), out
    assert out["b"] == f"- {NAME}'s margins are thin.", out
    assert out["c"] == place_line.replace(" Contoso", ""), out


@pytest.mark.parametrize("name, head", [
    ("- Gulf Example Steel LLC rolls rebar.", "Gulf Example Steel"),
    ("- Jebel Ali Steel FZE rolls coils.", "Jebel Ali Steel"),
    ("- Sohar Example Port LLC runs the berths.", "Sohar Example Port"),
])
def test_a_place_led_name_with_no_distinctive_word_goes_but_teaches_nothing(name, head):
    # FIX4 item 1: a head made only of a place and words of the vocabulary is
    # never learnt, so the place and its words stay in the other sections
    place = " ".join(head.split()[:-1])
    out = _guide(a=name, b=f"- {head} raised prices.", c=f"- {place} has a port.")
    assert out["a"].startswith(f"- {NAME} "), out
    assert out["b"] == f"- {head} raised prices.", out
    assert out["c"] == f"- {place} has a port.", out


def test_a_place_alone_or_a_part_of_one_is_never_learnt():
    assert screen._learn("Sohar LLC") == []
    assert screen._learn("Jebel Ali LLC") == []
    learnt = screen._learn("Jebel Ali Contoso FZE")
    assert "Contoso" in learnt and "Ali" not in learnt and "Jebel Ali" not in learnt, learnt


# --- V3-2: descriptors, institutions, "-listed" and multi-word places name a kind
@pytest.mark.parametrize("line", [
    "- A Mainland LLC can trade onshore, while a Free Zone company needs a distributor.",
    "- An Onshore LLC can bid for government work.", "- An Offshore LLC cannot trade in the UAE.",
    "- A Free Zone LLC cannot trade onshore directly.", "- A Single-Owner LLC has one shareholder.",
    "- A Professional LLC needs licensed partners.", "- A Trading LLC needs a trade licence.",
    "- A General Trading LLC needs a wider licence.", "- An Orphan SPC holds the sukuk assets.",
    "- A Dormant Ltd company files nil returns.", "- A Shelf Ltd company has no trading history.",
    "- A Nominee LLC holds shares for the owner.", "- An Exempt Ltd company files less.",
    "- A Ras Al Khaimah FZE is licensed by the free zone.",
    "- A Jebel Ali FZE cannot sell onshore directly.", "- A JAFZA FZE cannot sell onshore directly.",
    "- An ADGM Ltd company follows common law.", "- DIFC Prescribed Companies hold assets.",
    "- A KSA LLC needs a commercial registration.", "- A Labuan Ltd company is an offshore vehicle.",
    "- An NSE-listed Ltd company publishes quarterly results.",
    "- A Bursa-listed Bhd publishes quarterly results.",
    "- A DIFC-registered Ltd company files with the registrar.",
    "- German GmbH & Co. KG structures separate the general partner from the limited partners.",
])
def test_a_legal_form_after_descriptors_institutions_or_places_is_a_kind_of_company(line):
    assert _screen(line) == line


@pytest.mark.parametrize("company", [
    "Contoso General Trading LLC", "Contoso Mainland LLC", "Fabrikam Free Zone LLC",
    "Northwind Offshore Ltd", "Jebel Ali Contoso FZE", "Mainland Contoso LLC"])
def test_a_descriptor_beside_a_name_word_is_still_a_name(company):
    assert _screen(f"- {company} pays late.") == f"- {NAME} pays late."


# --- V3-3, principle 5: the name connectors of the markets
@pytest.mark.parametrize("person", [
    "Datin Contoso binti Fabrikam", "Puan Contoso binti Northwind", "Puan Contoso bte Northwind",
    "Puan Contoso bt. Northwind", "Encik Fabrikam a/l Northwind", "Puan Fabrikam a/p Northwind",
    "Mr. Fabrikam s/o Northwind", "Ms. Contoso d/o Fabrikam", "Mrs Contoso w/o Fabrikam",
    "Ms. Contoso binte Fabrikam", "Encik Contoso anak Fabrikam", "Tunku Contoso ibni Fabrikam",
    "Mr Contoso ben Fabrikam", "Sr. Contoso dos Fabrikam", "PUAN CONTOSO BINTI NORTHWIND",
    "ENCIK FABRIKAM A/L NORTHWIND"])
def test_a_name_continues_after_the_connectors_of_the_markets(person):
    assert _screen(f"- {person} is a guarantor.") == f"- {NAME} is a guarantor.", person


# --- V3-5, principle 5: the honorifics of the markets, in two tiers
@pytest.mark.parametrize("person", [
    "Kum. Fabrikam Contoso", "Ku. Fabrikam Contoso", "Ir. Contoso Fabrikam", "Bapak Contoso Fabrikam",
    "Ibu Northwind Fabrikam", "Tuan Contoso Fabrikam", "Janab Contoso Fabrikam",
    "Begum Northwind Fabrikam", "Khanum Northwind Contoso", "Advocate Northwind Contoso",
    "Justice Fabrikam Contoso", "Khun Contoso", "Ông Contoso Fabrikam", "Bà Northwind Fabrikam",
    "Alhaji Contoso Fabrikam", "Alhaja Northwind Fabrikam", "Mallam Contoso Fabrikam",
    "Sardar Contoso Fabrikam", "Thiru Contoso Fabrikam", "Selvi Contoso", "Sra. Contoso Fabrikam",
    "Herr Contoso", "Frau Contoso", "Mme Contoso", "Mlle Contoso", "Mdm Contoso Fabrikam",
    "Hajji Contoso Fabrikam", "Drs. Contoso Fabrikam", "Sdr. Contoso Fabrikam", "Begum Fabrikam",
    "Tuan Northwind", "Sharifah Contoso Fabrikam", "Datuk Seri Contoso Fabrikam"])
def test_the_honorifics_of_the_markets_take_the_name_after_them(person):
    assert _screen(f"- ask {person} today.") == f"- ask {NAME} today.", person


@pytest.mark.parametrize("person", [
    "Colonel Fabrikam Contoso", "Major Fabrikam Contoso", "Captain Northwind Fabrikam",
    "Brigadier Contoso Northwind", "General Contoso Fabrikam", "Commander Northwind Contoso",
    "Lieutenant Contoso Fabrikam", "Mirza Contoso Fabrikam", "Ar. Contoso Fabrikam",
    "Pak Contoso Fabrikam", "Bu Northwind Fabrikam", "Chief Contoso Fabrikam",
    "Late Contoso Fabrikam", "Ir Contoso Fabrikam", "Sr. Contoso Fabrikam", "Pandit Contoso Fabrikam",
    "S/o Late Shri Contoso Fabrikam"])
def test_the_ambiguous_honorifics_of_the_markets_take_two_name_words(person):
    assert _screen(f"- ask {person} today.") == f"- ask {NAME} today.", person


@pytest.mark.parametrize("text", [
    "- Major Risks and Mitigants follow the summary.", "- Major Customers pay in 60 days.",
    "- General Trading licences are cheap to renew.", "- Chief Risk Officer signs the note.",
    "- Chief Economist forecasts slower growth.", "- Late Payment Surcharge applies to dues.",
    "- Late Fees are charged monthly.", "- Captain Pilots fly long hours.",
    "- Pak Rupee weakness hurts importers.", "- Sr. Citizen Deposits pay more.",
    "- Sr. Manager Credit approves the limit.", "- Commander Class vessels cost more."])
def test_an_honorific_that_is_also_a_word_stays_before_everyday_words(text):
    assert _screen(text) == text


# --- V3-15: words that end a name after Dr and Haj
@pytest.mark.parametrize("text", [
    "- Creditors with Dr Balance should be reclassified as advances.",
    "- Creditors with Dr. Balance should be reclassified.", "- Check the Dr Side of the account.",
    "- Dr Entries and Cr Entries must agree.", "- The Dr Total should match the Cr Total.",
    "- Dr Cr totals are checked.", "- Haj Tour Operators need a ministry licence.",
    "- Haj Pilgrims drive seasonal demand in Jeddah.", "- The Haj Quota caps pilgrim numbers.",
    "- Haj Season lifts airline yields.", "- Haj Flights fill early."])
def test_dr_and_haj_before_their_ordinary_words_stay(text):
    assert _screen(text) == text


def test_dr_and_haj_still_take_a_name():
    assert _screen("- Dr Contoso Fabrikam signs.") == f"- {NAME} signs."
    assert _screen("- Haj Contoso Fabrikam owns the agency.") == f"- {NAME} owns the agency."


# --- V3-6, principle 5: legal-form spellings, brackets, prefixes and joins
@pytest.mark.parametrize("company", [
    "Contoso Incorporated", "Contoso, Incorporated", "Northwind Technologies Incorporated",
    "Contoso L.L.P.", "Fabrikam Advisors L.L.P.", "Contoso P.L.C.", "Fabrikam Sdn.Bhd.",
    "FABRIKAM SDN.BHD.", "Northwind Sdn.Bhd", "Contoso Pvt.Limited", "Contoso Pvt.Ltd.",
    "Contoso Infra Limited Liability Partnership", "Contoso [Gulf] LLC", "Contoso [India] Pvt Ltd",
    "Contoso and Northwind Pvt Ltd", "Contoso and Fabrikam LLP", "Contoso and Associates",
    "Contoso and Fabrikam Associates", "Contoso and Northwind Industries",
    "Contoso and Northwind (India) Pvt Ltd", "Fabrikam Cement SAOC",
    "Northwind Holding K.S.C. (Closed)", "Contoso Investments B.S.C. (Closed)",
    "Fabrikam Industries Q.S.C.", "Northwind Pharma S.A.E.", "Northwind Pharma SAE",
    "Contoso Trading (Pvt) Ltd", "Contoso Textiles (Private) Limited", "Northwind Mining (Pty) Ltd",
    "Northwind Mining Pty Ltd", "Fabrikam Foods PCL", "Contoso Holdings Public Company Limited",
    "Northwind Trading K.K.", "Contoso Shoji G.K.", "Fabrikam Godo Kaisha",
    "Northwind Comercio Ltda.", "Contoso Mexicana S.A. de C.V.", "Fabrikam Polska Sp. z o.o.",
    "Contoso Italia S.p.A.", "Fabrikam Italia S.r.l.", "Northwind Holland B.V.",
    "Contoso Benelux N.V.", "Fabrikam Shipping ASA", "Northwind Rus OOO", "Fabrikam Tekstil A.Ş.",
    "Northwind Gida Ltd. Şti.", "Contoso Textile Mills (SMC-Pvt) Ltd", "Contoso Kft.",
    "Northwind Solutions PLT", "Fabrikam Partners L.P.", "PT Contoso Indah (Persero) Tbk",
    "CV Fabrikam Jaya", "CV. Northwind Abadi", "UD Contoso Makmur"])
def test_more_legal_form_spellings_and_joins_are_a_name(company):
    assert _screen(f"- {company} pays late.") == f"- {NAME} pays late.", company


@pytest.mark.parametrize("text, expected", [
    ("- Contoso and Associates, Chartered Accountants, audited the books.",
     f"- {NAME}, Chartered Accountants, audited the books."),
    ("- CV Joints and CV Boots wear out.", "- CV Joints and CV Boots wear out."),
    ("- Sales and Marketing teams report to the board.",
     "- Sales and Marketing teams report to the board."),
    ("- Mr Test Fabrikam and Northwind Example LLC signed.", f"- {NAME} and {NAME} signed."),
    ("- Contoso Steels Ltd and Northwind Pvt Ltd signed.", f"- {NAME} and {NAME} signed."),
])
def test_and_joins_two_distinctive_words_only(text, expected):
    assert _screen(text) == expected


# "PT", "CV" or "UD" before a distinctive word and a place of the markets is a
# firm: the place is an everyday word (market_words.PLACES), but no longer
# lets the name through; a place first, or one word alone, still stays
@pytest.mark.parametrize("text, expected", [
    ("- PT Contoso Indonesia pays late.", f"- {NAME} pays late."),
    ("- PT Contoso Sumatra Plantations pays late.", f"- {NAME} Plantations pays late."),
    ("- PT Fabrikam Kalimantan Mining pays late.", f"- {NAME} Mining pays late."),
    ("- CV Contoso Bali pays late.", f"- {NAME} pays late."),
    ("- PT Sumatra Plantations are large.", None),
    ("- PT Indonesia Contoso pays late.", None),
])
def test_a_firm_prefix_takes_a_distinctive_word_and_a_place(text, expected):
    assert _screen(text) == (text if expected is None else expected)


def test_a_known_name_before_and_is_a_party_of_its_own():
    # "X and Y LLC" is one name, unless X is a name the screen already knows
    known = NameIndex([], ["Fabrikam"])
    assert screen.screen_text("- Fabrikam and Northwind Example LLC kept 1.25x.", "x",
                              known)[0] == f"- {NAME} and {NAME} kept 1.25x."
    assert _screen("- Fabrikam and Northwind Example LLC kept 1.25x.") == \
        f"- {NAME} kept 1.25x."
    listed = NameIndex(["Contoso"], [])
    assert screen.screen_text("- Contoso and Northwind Pvt Ltd built the plant.", "x",
                              listed)[0] == f"- {NAME} and {NAME} built the plant."


# a dotted acronym before a capitalised word ends a sentence; the next
# sentence is no part of a name with it, so a firm ending there needs a
# distinctive word of its own
@pytest.mark.parametrize("text, expected", [
    ("- Most buyers are European OEMs. Technical Textiles need long trials.", None),
    ("- Exports go to OEMs. Specialty Chemicals face dumping duties.", None),
    ("- The regulator is KHDA. Rolling Mills need a separate permit.", None),
    ("- Buyers include PSUs. Steel Castings follow IS 1030.", None),
    ("- Dealers sell to OEMs.\nTechnical Textiles need long trials.", None),
    ("- The buyer is an OEM. Contoso Textiles is a supplier.",
     f"- The buyer is an OEM. {NAME} is a supplier."),
    ("- Approval comes from SEBI. Contoso Textiles is listed.",
     f"- Approval comes from SEBI. {NAME} is listed."),
    # abbreviations inside a name still join it
    ("- Fabrikam Const. Co. W.L.L. pays late.", f"- {NAME} pays late."),
    ("- Contoso ENGG. Works Ltd pays late.", f"- {NAME} pays late."),
    ("- NORTHWIND INDS. LTD. pays late.", f"- {NAME} pays late."),
    ("- PT. Contoso Tbk pays late.", f"- {NAME} pays late."),
])
def test_a_dotted_acronym_before_a_capital_ends_the_name(text, expected):
    assert _screen(text) == (text if expected is None else expected)


# ...and so does one before the suffix itself, or a place with its full stop
@pytest.mark.parametrize("text, expected", [
    ("- Schools are licensed by the KHDA. Trust deeds must be registered.", None),
    ("- Hospitals cluster in India. Tertiary Healthcare projects have long gestation.", None),
    ("- Exports go to India. Contoso Healthcare is the buyer.",
     f"- Exports go to India. {NAME} is the buyer."),
    ("- Northwind St. Louis Holdings pays late.", f"- {NAME} pays late."),
])
def test_a_full_stop_after_an_acronym_or_a_place_ends_the_sentence(text, expected):
    assert _screen(text) == (text if expected is None else expected)


# An acronym of the vocabulary that an honorific spells in another case ends a
# sentence like any acronym ("SDR" and "Sdr.", "MS" and "Ms", "TMT" and "Tmt");
# one that is an honorific as written ("CA") still joins the name it opens
@pytest.mark.parametrize("text, expected", [
    ("- Lenders invoked SDR. Contoso Fabrikam Ltd then lost control.",
     f"- Lenders invoked SDR. {NAME} then lost control."),
    ("- The pipes are made of MS. Contoso Fabrikam Ltd supplies them.",
     f"- The pipes are made of MS. {NAME} supplies them."),
    ("- Bars are sold as TMT. Contoso Fabrikam Ltd makes them.",
     f"- Bars are sold as TMT. {NAME} makes them."),
    ("- Lenders invoked SDR.\nContoso Fabrikam Ltd then lost control.",
     f"- Lenders invoked SDR.\n{NAME} then lost control."),
    ("- Signed by the CA. Contoso Fabrikam Ltd then filed them.",
     f"- Signed by the {NAME} then filed them."),
    ("- Sdr. Contoso Fabrikam signed the deed.", f"- {NAME} signed the deed."),
    ("- Tmt. Contoso Fabrikam signed the deed.", f"- {NAME} signed the deed."),
])
def test_an_acronym_spelt_like_an_honorific_ends_a_sentence(text, expected):
    assert _screen(text) == expected


# In capitals an honorific that is also an acronym of the vocabulary is an
# ambiguous one: "TMT" is the bars before it is "Tmt" (Thirumathi)
@pytest.mark.parametrize("text, expected", [
    ("## TMT STEEL REBARS", None), ("TMT BAR PRICES ROSE", None),
    ("## TMT FE 500D BARS", None), ("## TMT. CONTOSO FABRIKAM", f"## {NAME}"),
    ("## SHRI CONTOSO FABRIKAM", f"## {NAME}"),
])
def test_in_capitals_an_honorific_that_is_an_acronym_is_ambiguous(text, expected):
    assert _screen(text) == (text if expected is None else expected)


# A heading is a line of its own, and a full stop that ends a line ends its
# sentence: a name runs on to the next line from neither, so the next line's
# kind of company or firm ending is read by itself
@pytest.mark.parametrize("text", [
    "## Pharma & Healthcare\nUK plc borrowers must publish annual reports.",
    "## Education & Healthcare Trusts\nIndonesian Tbk-listed issuers report quarterly.",
    "## MR PRODUCTIVITY & FIELD FORCE\nProjects need a debt service reserve.",
    "### Textiles & Apparel\nOmani SAOG companies publish quarterly results.",
    "- Hospitals cluster in India.\nTertiary Healthcare projects have long gestation.",
    "- Schools are licensed by the KHDA.\nTrust deeds must be registered.",
    "- Suppliers serve European OEMs.\nProjects above the limit need a second review.",
    "- Filings follow the LLP Act.\nUK plc borrowers must publish annual reports.",
    "- Accounts close in H1 FY26.\nGerman GmbH accounts are filed annually.",
    # a role's abbreviation is no part of a name: "AGM." ends its sentence
    "- Members approve the accounts at the AGM.\nOmani SAOG companies report quarterly.",
])
def test_a_name_does_not_run_on_out_of_a_heading_or_past_a_full_stop_that_ends_a_line(text):
    assert _screen(text) == text


@pytest.mark.parametrize("text, expected", [
    ("## Borrower Profile\nContoso Fabrikam Ltd supplies yarn.",
     f"## Borrower Profile\n{NAME} supplies yarn."),
    ("## Group Companies\nContoso Fabrikam Ltd supplies yarn.",
     f"## Group Companies\n{NAME} supplies yarn."),
    ("- Exports go to India.\nContoso Healthcare is the buyer.",
     f"- Exports go to India.\n{NAME} is the buyer."),
    # a name wraps onto the next line of a paragraph, after an abbreviation too
    ("- The borrower is Contoso Fabrikam\nPrivate Limited, a supplier.",
     f"- The borrower is {NAME}, a supplier."),
    ("- The supplier is Contoso Engg.\nWorks Pvt Ltd of Pune.", f"- The supplier is {NAME} of Pune."),
    ("- The supplier is Northwind St.\nLouis Holdings Ltd of Ohio.",
     f"- The supplier is {NAME} of Ohio."),
    ("- The supplier is Contoso Textiles Pvt.\nLtd. of Pune.", f"- The supplier is {NAME} of Pune."),
])
def test_a_name_after_a_heading_or_a_sentence_goes_and_a_wrapped_name_goes_whole(text, expected):
    assert _screen(text) == expected


def test_a_window_of_a_text_reads_a_heading_from_the_whole_line():
    # a later pass screens a window after the placeholder ("{NAME}:"), which
    # starts inside the heading; it still knows the line is a heading
    text = "## Contoso Fabrikam Ltd: Pharma & Healthcare\nUK plc borrowers file reports."
    assert screen.screen_text(text, "x", NOBODY)[0] == \
        f"## {NAME}: Pharma & Healthcare\nUK plc borrowers file reports."


# --- V3-7, principle 4: surnames
@pytest.mark.parametrize("person, other", [
    ("- Mr. Example Green is the sponsor.",
     "- Green Bonds and Green Hydrogen projects need a use-of-proceeds check."),
    ("- Ms. Example Cash is the CFO.", "- Cash Credit limits follow the operating cycle."),
    ("- Mr. Fabrikam Gold is the promoter.", "- Gold Metal Loan facilities suit jewellers."),
    ("- Mr. Test Person is the promoter.",
     "- One Person Company (OPC) structures convert above thresholds."),
    ("- Mr. Example Field signed the guarantee.", "- Field Force productivity drives pharma sales."),
    ("- Mrs. Placeholder White is a director.", "- White Goods makers depend on festive demand."),
    ("- Dr. Test Long chairs the board.",
     "- Long Products and Flat Products have different spreads."),
    ("- Ms. Test Price is the treasurer.", "- Price Variation clauses protect EPC contractors."),
])
def test_a_surname_that_is_an_everyday_word_is_removed_but_not_learnt(person, other):
    out = _guide(a=person, b=other)
    assert out["a"] == f"- {NAME} " + person.split(" ", 4)[4], out
    assert out["b"] == other, out


@pytest.mark.parametrize("text", [
    "- Dr. Contoso Long chairs the board.", "- Ms. Northwind Price is the treasurer.",
    "- Mr. Fabrikam Banks is the guarantor.", "- Mrs. Contoso Power signed the guarantee.",
    "- Mr Test Price signs the deed.", "- Sheikh Contoso Trading owns the land."])
def test_a_surname_that_is_a_business_word_goes_with_the_name(text):
    assert _screen(text) == f"- {NAME} " + text.split(" ", 4)[4]


def test_a_name_word_that_is_no_everyday_word_is_still_learnt():
    assert _screen("- Mr Test Fabrikam signs. Fabrikam also guarantees.") == \
        f"- {NAME} signs. {NAME} also guarantees."


# --- V3-8, principle 4: an ambiguous honorific needs two words that are no everyday word
@pytest.mark.parametrize("text", [
    "## MR FIELD FORCE", "## MS STRUCTURAL STEEL", "## MR PRODUCTIVITY & FIELD FORCE",
    "## KM RUN & FLEET UTILISATION", "## DR SITE COSTS",
    "- Capt. Power Plant Costs are lower.", "- Prof. Fees Paid rose."])
def test_an_ambiguous_honorific_before_everyday_words_stays(text):
    assert _screen(text) == text


# where the evidence is weak (a capitals line, an honorific that is itself an
# everyday word) the words after it must be no word of the vocabulary at all
@pytest.mark.parametrize("text", [
    "| MR FIELD FORCE | FY24 |", "## DR TEST RESULTS", "### MS TEST PERSON",
    "- General Body Meeting approves the accounts.", "- Major Field Visit is due.",
    "- Late Night Shifts cost more.", "- Chief Guest Speech closed the event.",
    "- Captain Class Room fees rose.", "- Lady Doctor Visit is free.",
    "- Major General Body Meeting is in May."])
def test_where_the_evidence_is_weak_everyday_words_after_an_ambiguous_honorific_stay(text):
    assert _screen(text) == text


@pytest.mark.parametrize("text, expected", [
    # in a line of mixed case, a capitalised word that is no business word will do
    ("- ask MR TEST PERSON today.", f"- ask {NAME} today."),
    ("- the MS EXAMPLE PERSON account", f"- the {NAME} account"),
    ("| DR TEST PERSON | Chairman |", f"| {NAME} | Chairman |"),
    ("- Er. Test Person runs the plant.", f"- {NAME} runs the plant."),
    ("- Late Prof. Test Person founded it.", f"- {NAME} founded it."),
    # a word that is no word of the vocabulary does after an everyday honorific
    ("- General Contoso Fabrikam retired.", f"- {NAME} retired."),
    ("## MR CONTOSO FABRIKAM", f"## {NAME}"),
])
def test_an_ambiguous_honorific_takes_a_person_word_in_a_line_of_mixed_case(text, expected):
    assert _screen(text) == expected


def test_a_placeholder_does_not_make_a_capitals_line_mixed():
    out = _screen("## CONTOSO STEELS LTD: MR FIELD FORCE")
    assert out == f"## {NAME}: MR FIELD FORCE"
    assert _screen(out) == out


def test_an_honorific_in_capitals_with_its_full_stop_is_unambiguous():
    assert _screen("| MR. TEST PERSON | CHAIRMAN |") == f"| {NAME} | CHAIRMAN |"
    assert _screen("| MR CONTOSO FABRIKAM | CHAIRMAN |") == f"| {NAME} | CHAIRMAN |"
    assert _screen("| DR. NORTHWIND | CHAIRMAN |") == f"| {NAME} | CHAIRMAN |"


# --- V3-14, V3-16: a short name defined after a name, with or without brackets
@pytest.mark.parametrize("first", [
    "- Northwind Petrochem FZE, referred to as NPF in this note, refines base oil.",
    "- Northwind Petrochem FZE, hereinafter NPF, refines base oil.",
    "- Northwind Petrochem FZE, hereafter NPF, refines base oil.",
    "- Northwind Petrochem FZE, known as NPF, refines base oil.",
    "- Northwind Petrochem FZE, called NPF here, refines base oil.",
    '- Northwind Petrochem FZE, hereinafter referred to as "NPF", refines base oil.',
    "- Northwind Petrochem FZE, NPF for short, refines base oil.",
    "- Northwind Petrochem FZE - NPF - refines base oil.",
    "- Northwind Petrochem FZE – NPF – refines base oil.",
    "- Northwind Petrochem FZE (referred to as NPF) refines base oil."])
def test_a_short_name_defined_without_brackets_goes_where_defined_and_everywhere(first):
    out = _guide(a=first, b="- NPF runs at low utilisation.")
    assert "NPF" not in out["a"] and "Northwind" not in out["a"], out
    assert out["b"] == f"- {NAME} runs at low utilisation.", out
    once = screen.screen_text(first, "x", NOBODY)[0]
    assert screen.screen_text(once, "x", NOBODY) == (once, [])


@pytest.mark.parametrize("first, same, other", [
    ('- Northwind Power Ltd ("NPL") sells to the grid.', "- NPL also trades power.",
     "- Read the NPL ratio with write-offs."),
    ("- Tailspin Logistics Ltd (TL) runs trucks.", "- TL owns the depots.",
     "- The TL tenor should match the asset life."),
    ('- Fabrikam Lubricants Co. ("LC") blends oils.', "- LC pays its suppliers late.",
     "- LC terms should follow the sales contract."),
    ("- Northwind Power Ltd, NPL for short, sells power.", "- NPL also trades power.",
     "- Read the NPL ratio with write-offs."),
    ('- Contoso Advisors LLP ("FY") audits.', "- FY signs.", "- FY25 and FY margins differ."),
])
def test_a_short_name_that_is_a_common_term_goes_where_defined_and_from_its_own_section(
        first, same, other):
    out = _guide(a=first + "\n" + same, b=other)
    term = same.split()[1]
    assert term not in out["a"].replace(NAME, ""), out
    assert out["a"].endswith(f"\n- {NAME} " + same.split(" ", 2)[2]), out
    assert out["b"] == other, out


def test_a_defined_finance_acronym_is_learnt_in_its_own_field_only():
    assert _screen('- Contoso Finance Ltd ("NBFC") lends. Each NBFC reports.') == \
        f"- {NAME} lends. Each {NAME} reports."
    assert screen._learn('Contoso Steels Ltd ("DSCR")') == ["Contoso"]
    assert screen._learn_local('Contoso Steels Ltd ("DSCR")') == ["DSCR"]


# --- V3-19(c): the common firm endings are weak suffixes
FIRM_ENDINGS = [
    "Exports", "Exporters", "Imports", "Impex", "Overseas", "International", "Global", "Ventures",
    "Textiles", "Fabrics", "Garments", "Apparels", "Steels", "Metals", "Alloys", "Castings",
    "Forgings", "Polymers", "Plastics", "Chemicals", "Pharma", "Pharmaceuticals", "Healthcare",
    "Logistics", "Motors", "Automobiles", "Builders", "Developers", "Constructions", "Infra",
    "Infrastructure", "Projects", "Engineers", "Agencies", "Associates", "Foods", "Agro",
    "Jewellers", "Electricals", "Electronics", "Technologies", "Solutions", "Systems"]


@pytest.mark.parametrize("ending", FIRM_ENDINGS)
def test_a_firm_ending_after_a_distinctive_word_is_a_name(ending):
    assert _screen(f"- Northwind {ending} pays late.") == f"- {NAME} pays late.", ending
    assert _screen(f"- Contoso Fabrikam {ending} pays late.") == f"- {NAME} pays late.", ending


@pytest.mark.parametrize("line", [
    "- Steel Exports rose in FY24.", "- Indian Textiles face cotton price risk.",
    "- Specialty Chemicals margins are high.", "- Base Metals and Precious Metals move apart.",
    "- Rating Agencies upgraded the sector.", "- Real Estate Developers need escrow accounts.",
    "- Packaged Foods grow with urbanisation.", "- IT Solutions and ERP Systems need licences.",
    "- Engineering Plastics replace metal parts.", "- Consumer Electronics demand is seasonal.",
    "- Home Textiles and Technical Textiles are export-led.", "- EPC Projects carry delay risk.",
    "- Credit Rating Agencies rate the paper.", "- Cold Chain Logistics needs power.",
    "- Electric Motors and Induction Motors use copper.", "- Generic Pharma margins are thin."])
def test_a_firm_ending_after_everyday_words_stays(line):
    assert _screen(line) == line


# --- a place and a weak suffix make a name only with a distinctive word between
# them (FIX4 item 1): a place and words of the vocabulary are guidance
@pytest.mark.parametrize("text, expected", [
    ("- Sohar Fabrikam Company raised prices.", f"- {NAME} raised prices."),
    ("- The Gulf Northwind Company rolls rebar.", f"- The {NAME} rolls rebar."),
    ("- Oman Tailspin Co. exports clinker.", f"- {NAME} exports clinker."),
    ("- A Gulf Steel Company needs scrap.", "- A Gulf Steel Company needs scrap."),
    ("- Each Gulf Steel Company needs scrap.", "- Each Gulf Steel Company needs scrap."),
    ("- any Gulf Steel Company needs scrap.", "- any Gulf Steel Company needs scrap."),
    ("- Gulf Steel Companies need scrap.", "- Gulf Steel Companies need scrap."),
    ("- Indian Steel Industries need scrap.", "- Indian Steel Industries need scrap."),
    ("- For a typical Gulf Example Cement Company, fuel is the main cost.",
     "- For a typical Gulf Example Cement Company, fuel is the main cost."),
    ("- Gulf Trading Company and Gulf Trading LLC are kinds of firm.",
     "- Gulf Trading Company and Gulf Trading LLC are kinds of firm."),
])
def test_a_place_and_a_weak_suffix_need_a_distinctive_word_between(text, expected):
    assert _screen(text) == expected


# ============ the fourth verification (FIX4): names, vocabulary and speed
# --- item 1: a public body led by a place stays, and teaches no other section
def test_a_public_body_led_by_a_place_teaches_no_other_section():
    sections = {"a": "- The Mumbai Port Trust levies port dues.",
                "b": "- Mumbai Port handles most of the city's container traffic.",
                "c": "- Nagpur Municipal Corporation approves the layouts.",
                "d": "## Nagpur Municipal Area",
                "e": "- The Kerala Financial Corporation co-lends to small hotels.",
                "f": "- Kerala Financial year-end falls in March."}
    assert _guide(**sections) == sections


# --- item 2: the names before these forms still go
@pytest.mark.parametrize("company", [
    "Contoso SPV LLC", "Northwind JV Pvt Ltd", "Fabrikam SOC Ltd", "Fabrikam SpA", "Tailspin ApS",
    "Contoso Bhd", "Contoso Sdn Bhd", "Fabrikam S.p.A.", "Northwind Infra InvIT"])
def test_a_name_before_a_kind_acronym_or_a_mixed_case_form_still_goes(company):
    assert _screen(f"- {company} pays late.") == f"- {NAME} pays late.", company


@pytest.mark.parametrize("line", ["- CONTOSO SDN BHD PAYS LATE.", "- FABRIKAM S.P.A. PAYS LATE.",
                                  "- NORTHWIND PVT LTD PAYS LATE."])
def test_a_capitals_line_still_takes_the_capitals_spelling_of_a_form(line):
    assert _screen(line) == f"- {NAME} PAYS LATE.", line


def test_the_capitals_spelling_of_a_mixed_case_form_that_is_an_acronym_is_no_suffix():
    # "SPA" (SpA) is a sale and purchase agreement, "BHD" (Bhd) a currency and
    # "APS" (ApS) a prudential standard: ordinary capitals words of credit papers
    capitals = {form.upper() for form in screen.LEGAL_SUFFIXES if form != form.upper()}
    acronyms = {c for c in capitals if c.rstrip(".") in screen.ACRONYMS}
    assert {"SPA", "BHD", "APS"} <= acronyms
    assert not acronyms & set(screen._ALL_SUFFIXES), sorted(acronyms & set(screen._ALL_SUFFIXES))


def test_a_label_before_a_currency_code_loses_no_word_to_a_name_rule():
    out = _screen("- Working Capital Limit BHD 5 million")
    assert NAME not in out and out.startswith("- Working Capital Limit "), out


# --- V4-5 is a residual (FIX4 item 7, V5-1): "&" before a firm's join and a
# capital reads as a heading, so "Northwind & Co. Chartered Accountants" stays.
# The firm's other forms still go.
@pytest.mark.parametrize("text, expected", [
    ("- Northwind & Co., Chartered Accountants, audit the entity.",
     f"- {NAME}, Chartered Accountants, audit the entity."),
    ("- The auditor is Northwind & Co.", f"- The auditor is {NAME}"),
    ("- Northwind & Co. audit the entity.", f"- {NAME} audit the entity."),
    ("- Contoso & Sons is the offtaker.", f"- {NAME} is the offtaker."),
    ("- Contoso & Brothers Fabrics weave the cloth.", f"- {NAME} weave the cloth.")])
def test_a_firm_join_after_a_distinctive_word_goes_before_a_comma_a_stop_or_a_verb(text,
                                                                                   expected):
    assert _screen(text) == expected


# --- V5-2: a heading refusal is cheap, and a shorter name before it still goes
@pytest.mark.parametrize("text, expected", [
    ("## Contoso Limited & Group Structure", f"## {NAME} & Group Structure"),
    ("## Contoso Pvt Ltd & Group Entities", f"## {NAME} & Group Entities"),
    ("- Contoso Holdings & Group Structure is shown below.",
     f"- {NAME} & Group Structure is shown below."),
    ("- Contoso Holdings & Group Fabrikam & Group Structure follow.",
     f"- {NAME} & Group Fabrikam & Group Structure follow.")])
def test_a_name_before_a_heading_join_still_goes(text, expected):
    assert _screen(text) == expected


@pytest.mark.parametrize("text", [
    "- Contoso Profile & Partners Overview follows.",
    "- Northwind Background & Associates Overview follows.",
    "- Directors & Company Secretary sign the board resolution.",
    "- Subsidiaries & Associates Overview comes next."])
def test_a_join_after_an_everyday_word_before_a_capital_stays_a_heading(text):
    # the heading check still holds where the word before "&" is no name word
    assert _screen(text) == text
