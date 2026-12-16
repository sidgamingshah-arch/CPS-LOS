"""The industry library's pure pieces: which hosts are never a publisher's own
site (ruling R1 check 3), what makes a fetched file an industry report (R2),
and the licence clauses the terms reader records without ever acting on them
(R6, the user's decision 4).

Pure functions throughout, so every case is a literal: no network, no database.
The flow that uses them is pinned in tests/test_retrieval_industry.py.
"""
from __future__ import annotations

import pytest

from cam.services.retrieval import confirm, countries, terms
from tests.retrieval_harness import TERMS_PERMITTED

# ======================================================== R1 check 3: re-uploads

# A copy of a report on someone else's site is not that report released
# freely: anybody can upload a paid study there. Each family the ruling names,
# in the spellings a search result carries.
REUPLOAD_HOSTS = [
    "dokumen.pub", "www.pdfcoffee.com", "pdfcoffee.com", "www.studocu.com", "documents.pub",
    "vdocuments.net", "vdocuments.mx", "vdocuments.site", "fdocuments.in", "fdocuments.net",
    "kupdf.net", "idoc.pub", "www.pdfdrive.com", "docplayer.net", "docplayer.es",
    "docplayer.com.br", "www.yumpu.com", "www.calameo.com", "en.calameo.com",
    "www.coursehero.com", "z-lib.org", "z-library.sk", "libgen.rs", "libgen.is",
    "web.archive.org", "www.researchgate.net", "www.academia.edu", "independent.academia.edu",
    "www.scribd.com", "issuu.com", "www.slideshare.net"]


@pytest.mark.parametrize("host", REUPLOAD_HOSTS)
def test_a_reupload_host_is_never_a_publishers_own_site(host):
    reason = countries.not_own_site_host(host)
    assert reason, host
    assert "not the company's own site" in reason


@pytest.mark.parametrize("host", [
    "www.documentsolutions.example", "academia-consulting.example", "steel-research.example",
    "libgeneral.example", "www.vdocumentary.example"])
def test_a_publisher_whose_name_only_resembles_one_is_still_a_site(host):
    """Matched on a dot boundary or on a brand's own first label, never on a
    substring: a consultancy called Documentsolutions is somebody's own site."""
    assert countries.not_own_site_host(host) is None


# ======================================================== R2: an industry report

STEEL = dict(industry_name="Steel and Metals", sector_name="Metals and Mining",
             keywords=["steel", "metals"])


def _report(title="Global Steel Outlook 2026", year=2026, pad=40_000, extra=""):
    body = (f"{title}\nPublished by Ferrum Research, October {year}\n"
            "Contents\nExecutive summary\nDemand by region\nCapacity and utilisation\n"
            f"Steel demand is forecast to grow in {year} as construction recovers. "
            f"{extra}")
    filler = "Crude steel capacity utilisation and finished steel prices by region. " * (pad // 70)
    return body + filler


def _own_line(line: str) -> str:
    """`line` as a stamp stands on a report's first pages, heading a line of
    its own: `_report` runs `extra` on from a sentence, and a buyer's stamp
    is a label, never a sentence's words (round 7, Q-C2)."""
    return f"\n{line}\n"


def _confirm(text, *, page_count=24, min_year=2024, **kw):
    args = {**STEEL, **kw}
    return confirm.confirm_industry_report(text, min_year=min_year, page_count=page_count, **args)


def test_a_full_report_about_the_industry_confirms():
    result = _confirm(_report())
    assert result.ok, result.reasons
    assert result.year == 2026
    assert set(result.checks) == {"year", "full", "topic"}


def test_a_report_about_another_industry_is_off_topic():
    """R2: ABOUT the industry. The search finds what its words find, and a
    coffee outlook that mentions shipping steel containers once is not a steel
    report: the name or a keyword must be in the title or the first pages."""
    coffee = ("Global Coffee Market Outlook 2026\nPublished by Bean Analytics\n"
              + "Arabica and robusta prices, harvests and consumption by region. " * 700
              + "Containers are made of steel.")
    result = _confirm(coffee)
    assert not result.ok and result.checks["topic"]["pass"] is False


def test_a_sector_review_is_on_topic_by_a_word_of_the_industrys_own_name():
    """"Metals" is a word of Steel and Metals' own name, so this sector review
    is about the industry; the sector's name would not have made it so."""
    text = ("Metals and Mining Sector Review 2026\n"
            + "Producers, prices and capital expenditure across the sector. " * 700)
    result = _confirm(text)
    assert result.ok and "'metals'" in result.checks["topic"]["detail"]


def test_a_report_older_than_the_window_is_too_old():
    result = _confirm(_report(title="Global Steel Outlook 2022", year=2022))
    assert not result.ok and result.checks["year"]["pass"] is False
    assert result.year == 2022


def test_a_report_that_states_no_period_is_not_recent():
    """Unclear means no (§4) here as at the gate: a year the text does not state
    is unknown, and unknown is a fail."""
    text = ("Steel Market Perspectives\n"
            + "Crude steel capacity utilisation and finished steel prices by region. " * 700)
    result = _confirm(text)
    assert not result.ok and result.checks["year"]["pass"] is None


def test_a_two_page_flyer_is_not_the_full_report():
    result = _confirm(_report(pad=2_000), page_count=2)
    assert not result.ok and result.checks["full"]["pass"] is False
    assert "8-page floor" in result.checks["full"]["detail"]


@pytest.mark.parametrize("title", [
    "Global Steel Outlook 2026 — Executive Summary",
    "Global Steel Outlook 2026: Key Findings",
    "Steel Industry Report 2026 Brochure",
    "Steel Outlook 2026 Infographic",
    "Steel Outlook 2026 Fact Sheet",
    "PRESS RELEASE: Global Steel Outlook 2026",
    "FOR IMMEDIATE RELEASE",
])
def test_a_summary_flyer_or_press_release_is_not_the_full_report(title):
    """A publisher's free teaser is often 20 glossy pages, so the floor alone
    does not catch it: the title has to say what it is."""
    result = _confirm(_report(title=title), page_count=20)
    assert not result.ok and result.checks["full"]["pass"] is False


@pytest.mark.parametrize("sentence", [
    "To purchase the full report, contact our sales team.",
    "This is an extract from the full report, which is available to subscribers.",
    "Download the full report from our website.",
    "These sample pages are taken from the complete study.",
])
def test_a_teaser_that_says_the_full_report_is_elsewhere_is_not_it(sentence):
    result = _confirm(_report(extra=sentence), page_count=20)
    assert not result.ok and result.checks["full"]["pass"] is False


def test_the_entity_confirmation_refuses_the_industry_kind():
    """An industry report has no entity to match. Confirmed through the entity
    path it would need the borrower's name in it, and every report would fail."""
    with pytest.raises(ValueError, match="confirm_industry_report"):
        confirm.confirm_document(_report(), kind="industry_report", legal_name="Acme plc",
                                 identifiers=[], min_year=2024, page_count=24)


def test_the_industry_floor_is_its_own():
    assert confirm.FULL_FLOORS["industry_report"][0] == 8


# ======================================================== R6: licence notes

COMMERCIAL = TERMS_PERMITTED.format(name="Ferrum Research") + (
    " The reports on this website are provided for your information and may not be used "
    "for commercial purposes without a licence.")
REDISTRIBUTION = TERMS_PERMITTED.format(name="Ferrum Research") + (
    " You may not redistribute, resell or republish any report without our consent.")
COPYRIGHT = TERMS_PERMITTED.format(name="Ferrum Research") + (
    " No part of any publication may be reproduced or transmitted in any form without the "
    "prior written permission of Ferrum Research.")


@pytest.mark.parametrize("text, words", [
    (COMMERCIAL, "commercial purposes"),
    (REDISTRIBUTION, "redistribute"),
    (COPYRIGHT, "prior written permission"),
])
def test_a_licence_clause_is_quoted_and_never_changes_the_verdict(text, words):
    """Decision 4: record, don't block. The clause is quoted for compliance,
    and the reading of whether robots are allowed is what it was without it."""
    notes = terms.licence_notes(text)
    assert any(words in note for note in notes), notes
    assert terms.read_terms_deterministic(text).verdict == terms.PERMITTED


def test_terms_with_no_restriction_record_no_note():
    """A statement that content is protected by copyright restricts nothing;
    noted, every site in the world would carry a licence note."""
    assert terms.licence_notes(TERMS_PERMITTED.format(name="Ferrum Research")) == []
    assert terms.licence_notes("") == []


def test_licence_notes_are_bounded_and_distinct():
    text = " ".join([f"Clause {n}. You may not redistribute report {n} without consent."
                     for n in range(30)])
    notes = terms.licence_notes(text)
    assert 0 < len(notes) <= terms.MAX_LICENCE_NOTES
    assert len(set(notes)) == len(notes)
    assert all(len(note) <= 420 for note in notes)


# ======================================================== the review's fixes: pure pieces

# R1 check 3, the families the ruling names on the names they also go by: the
# Library Genesis and Z-Library mirrors, the sibling names of listed families,
# and the re-upload aggregators that rank for "<topic> report filetype:pdf".
# Each was returned None, and an ebin.pub copy was filed as "the publisher's
# own site".
MORE_REUPLOAD_HOSTS = [
    "gen.lib.rus.ec", "annas-archive.org", "annas-archive.se", "b-ok.org", "b-ok.cc",
    "singlelogin.re", "ebin.pub", "vdoc.pub", "doku.pub", "epdf.tips", "silo.pub",
    "pdfslide.us", "docslib.org", "studylib.net", "studylib.es", "1library.net",
    "1library.co", "123dok.com", "id.123dok.com", "readkong.com", "pdf4pro.com",
    "doczz.net", "doczz.fr", "documents.tips", "anyflip.com", "online.anyflip.com",
    "pubhtml5.com", "online.pubhtml5.com"]


@pytest.mark.parametrize("host", MORE_REUPLOAD_HOSTS)
def test_the_reviews_reupload_hosts_are_never_a_publishers_own_site(host):
    reason = countries.not_own_site_host(host)
    assert reason, host
    assert "not the company's own site" in reason


@pytest.mark.parametrize("wording", [
    "This report is members-only.",
    "Single-user licence: USD 4,950. Buy now.",
    "Single user license USD 4,950",
    "Buy this report",
    "Purchase report: USD 4,950",
    "Premium report. Purchase to download.",
    "Get instant access for $299",
    "Add to cart",
    "Proceed to checkout",
])
def test_the_common_wordings_of_a_paywall_are_read_as_one(wording):
    """R1 check 4. Each of these sold the report on the page that linked it,
    and was read as no paywall at all."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    assert industry.paywall_on(html_page("Global Steel Outlook 2026", wording)), wording


@pytest.mark.parametrize("wording", [
    "Subscribe to our newsletter for the latest insights.",
    "Members of the World Steel Association report their output monthly.",
    "Buy-side analysts expect prices to recover.",
    "The Purchasing Managers' Index report for October rose to 52.",
    "Our premium is set by the market.",
    # "A single-user licence is available on request." was here: round 4's F8
    # reads a licence tier offered by name as a call to action, a wall
    # (`test_the_calls_to_action_a_selling_page_was_read_past_with_are_walls`)
    "Checkout our latest insights on the steel market.",
])
def test_lone_words_of_a_paywall_are_not_one(wording):
    """Phrases, not words: a footer's newsletter, a members' association and
    a PMI report are on every publisher's free pages."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    assert industry.paywall_on(html_page("Global Steel Outlook 2026", wording)) is None


@pytest.mark.parametrize("marker", [
    "Licensed to: Gulf Steel Trading LLC (j.smith@gulfsteel.example)",
    "This copy is licensed to Gulf Steel Trading LLC for internal use only.",
    _own_line("For the exclusive use of Gulf Steel Trading LLC"),
    "Single-user licence. Not for redistribution.",
    "Purchased by: Gulf Steel Trading LLC on 3 March 2026",
])
def test_a_licensed_copy_marker_on_the_reports_first_pages_is_read(marker):
    """R1 check 4 for a report reached with no page in front of it: a paid
    copy says whose it is on its own first pages."""
    from cam.services.retrieval import industry
    text = _report(extra=marker)
    assert industry.licensed_copy(text), marker


@pytest.mark.parametrize("sentence", [
    "Twelve banks are licensed to operate in the free zone.",
    "Most of the steel purchased by automakers is flat product.",
    "Copyright 2026 Ferrum Research. All rights reserved.",
])
def test_ordinary_report_sentences_are_not_licensed_copy_markers(sentence):
    from cam.services.retrieval import industry
    assert industry.licensed_copy(_report(extra=sentence)) is None


def test_an_old_outlook_that_forecasts_a_later_year_reads_as_the_year_it_was_published():
    """R2 "recent": the period is the PUBLICATION year. An outlook mentions the
    year it forecasts more often than its own, and read by votes a 2019
    outlook was filed, and kept in the library until 2029, as a 2026 report."""
    text = ("Global Steel Outlook 2019\nPublished by Ferrum Research, October 2019\n"
            "Contents\nSteel demand is expected to recover after the 2018 slowdown. "
            + "Our forecast for 2026 puts capacity utilisation at 78 per cent. " * 4
            + "Crude steel capacity utilisation and finished steel prices by region. " * 600)
    result = _confirm(text)
    assert result.year == 2019
    assert not result.ok and result.checks["year"]["pass"] is False


@pytest.mark.parametrize("forecast", [
    "Our forecast for 2026 puts utilisation at 78 per cent.",
    "Capacity is expected to reach 90 Mt by 2026.",
    "The outlook to 2026 is for steady growth.",
    "Demand of 4.2 Mt in 2026E follows 4.0 Mt.",
    "Demand of 4.2 Mt in 2026F follows 4.0 Mt.",
])
def test_a_forecast_phrasing_never_sets_the_period(forecast):
    """With no metadata, no publication line and no year in the title, the
    period is the latest year the report mentions — never one it forecasts."""
    text = ("Steel Market Perspectives\nFerrum Research\nContents\n"
            f"Demand recovered in 2024 and again in 2025. {forecast} "
            + "Crude steel capacity utilisation and finished steel prices by region. " * 600)
    assert _confirm(text).year == 2025, forecast


def test_a_copyright_line_dates_the_report_before_its_title_does():
    text = ("Global Steel Outlook 2026\n(c) 2024 Ferrum Research. All rights reserved.\n"
            "Contents\n" + "Crude steel capacity utilisation by region. " * 600)
    assert _confirm(text).year == 2024


HOSPITALS = dict(industry_name="Hospitals and Clinics", sector_name="Healthcare and Education",
                 keywords=["hospitals", "clinics", "healthcare", "education"])
SECURITY = dict(industry_name="Security Services",
                sector_name="Professional and Business Services",
                keywords=["security", "professional", "business"])


@pytest.mark.parametrize("industry, title, body", [
    (HOSPITALS, "Higher Education Outlook 2026",
     "University enrolment, tuition revenue and research funding across the sector. "),
    (SECURITY, "Global Business Outlook 2026",
     "Business confidence, consumer spending and interest rates across the economies. "),
])
def test_one_word_of_the_sector_name_is_not_a_report_about_the_industry(industry, title, body):
    """The review's two false matches: a higher-education outlook filed as a
    hospitals report, and a business outlook as a security-services one, each
    on one word of the SECTOR's name in its title."""
    text = f"{title}\nPublished by Outlook Partners, October 2026\nContents\n" + body * 600
    result = _confirm(text, **industry)
    assert result.checks["topic"]["pass"] is False, result.checks["topic"]
    assert not result.ok


def test_the_sector_name_alone_never_puts_a_report_on_topic():
    text = ("Mining Sector Review 2026\nPublished by Gulf Industry Review, October 2026\n"
            "Contents\n" + "Producers, prices and capital expenditure across the sector. " * 700)
    result = _confirm(text, sector_name="Mining")
    assert result.checks["topic"]["pass"] is False


def test_a_distinctive_word_of_the_industrys_own_name_on_the_title_line_is_enough():
    """K-M4: one word of the name counts on the title line (and the subtitle
    under it), not in the opening. The round-2 fixture, "hospitals" in the
    first sentence after the contents, is now off topic: a single word that
    far in is what "the central bank" was to a Banks report."""
    title_line = ("UAE Private Hospitals Market Report 2026\n"
                  "Published by Gulf Health Insight, October 2026\nContents\n"
                  + "Bed capacity, occupancy and payer mix across the emirates. " * 700)
    assert _confirm(title_line, **HOSPITALS).checks["topic"]["pass"] is True
    opening = ("Healthcare Market Report UAE 2026\n"
               "Published by Gulf Health Insight, October 2026\n"
               "Contents\nPrivate hospitals added 1,200 beds in Dubai and Abu Dhabi. "
               + "Bed capacity, occupancy and payer mix across the emirates. " * 700)
    assert _confirm(opening, **HOSPITALS).checks["topic"]["pass"] is False


def test_a_generic_word_of_the_industrys_name_is_not_a_distinctive_one():
    """"Services" names no industry: a cleaning-services outlook is not about
    Security Services."""
    text = ("Cleaning Services Outlook 2026\nPublished by Outlook Partners, October 2026\n"
            "Contents\n" + "Contract cleaning revenue and staffing across facilities. " * 700)
    assert _confirm(text, **SECURITY).checks["topic"]["pass"] is False


# ======================================================== the review's fixes, round 2

def _macro_with_contents(title: str, body: str) -> str:
    """A report as a real one reads: a cover, a contents page of a dozen lines,
    and the body from page three. The body is outside the title region."""
    contents = "\n".join(["Contents", "1 Executive summary", "2 Growth", "3 Inflation",
                          "4 Rates", "5 Trade", "6 Currencies", "7 Commodities", "8 Regions",
                          "9 Risks", "10 Scenarios", "Annex: Methodology"])
    return (f"{title}\nPublished by Outlook Partners, October 2026\n{contents}\n"
            + body * 600)


REAL_ESTATE = dict(industry_name="Real Estate Development", sector_name="Real Estate",
                   keywords=confirm.name_keywords("Real Estate Development", "Real Estate"))
HOTELS = dict(industry_name="Hotels and Resorts", sector_name="Hospitality and Leisure",
              keywords=confirm.name_keywords("Hotels and Resorts", "Hospitality and Leisure"))


def test_real_gdp_in_the_body_of_an_economic_outlook_is_not_a_real_estate_report():
    """J-N5. One word of the industry's name was accepted anywhere in the first
    12,000 characters, and "Real GDP" on page three filed a macro outlook as a
    Real Estate Development report. A single word counts in the title region
    only, and "real" is no distinctive word of any name."""
    text = _macro_with_contents(
        "Global Economic Outlook 2026",
        "Real GDP growth is projected to slow as interest rates stay high and trade weakens. ")
    result = _confirm(text, **REAL_ESTATE)
    assert result.checks["topic"]["pass"] is False, result.checks["topic"]


@pytest.mark.parametrize("word", ["real", "higher", "public", "private", "new", "total",
                                  "gross", "net", "domestic", "foreign", "retail", "wholesale",
                                  "primary", "secondary", "light", "heavy", "basic", "special",
                                  "speciality", "specialty", "commercial", "consumer",
                                  "industrial"])
def test_a_word_a_name_shares_with_macroeconomic_text_is_not_distinctive(word):
    assert word not in confirm.name_keywords(f"{word.capitalize()} Widgets")


def test_a_distinctive_word_in_the_body_alone_is_not_enough():
    """The HEAD rule, restored: outside the title region only the WHOLE name
    puts a report on topic, because a word such as "power" or "security" is in
    the body of reports about almost anything."""
    text = _macro_with_contents(
        "Global Consumer Outlook 2026",
        "Household purchasing power, retail spending and consumer credit by region. ")
    result = _confirm(text, industry_name="Power Generation (IPP)", sector_name="Utilities",
                      keywords=["power", "generation"])
    assert result.checks["topic"]["pass"] is False, result.checks["topic"]
    whole = _macro_with_contents(
        "Global Utilities Outlook 2026",
        "Power generation capacity, tariffs and fuel costs by region. ")
    assert _confirm(whole, industry_name="Power Generation (IPP)", sector_name="Utilities",
                    keywords=["power", "generation"]).checks["topic"]["pass"] is True


def test_a_singular_title_is_on_topic_for_a_plural_industry_name():
    """J-N5 folding: "UAE Hotel Market Review 2026" is about Hotels and Resorts."""
    text = ("UAE Hotel Market Review 2026\nPublished by Gulf Hospitality Insight, October 2026\n"
            "Contents\n" + "Occupancy, average daily rates and pipeline by emirate. " * 700)
    assert _confirm(text, **HOTELS).checks["topic"]["pass"] is True


@pytest.mark.parametrize("name, title", [
    ("Hotels and Resorts", "UAE Hotel and Resort Outlook 2026"),
    ("Hospitals and Clinics", "Gulf Hospital and Clinic Review 2026"),
    ("Glass Industries", "Global Glasses Industry Review 2026"),
])
def test_singular_and_plural_fold_both_ways_for_the_whole_name(name, title):
    text = (f"{title}\nPublished by Outlook Partners, October 2026\nContents\n"
            + "Capacity, prices and demand by region. " * 700)
    result = _confirm(text, industry_name=name, sector_name="", keywords=[])
    assert result.checks["topic"]["pass"] is True, (name, result.checks["topic"])


def test_ss_endings_and_short_words_are_not_folded():
    assert confirm.fold_word("glass") == "glass"
    assert confirm.fold_word("gas") == "gas"
    assert confirm.fold_word("glasses") == "glass"
    assert confirm.fold_word("industries") == "industry"
    assert confirm.fold_word("clinics") == "clinic"
    assert confirm.fold_word("hotels") == "hotel"


# J-N6: scope from the title first, never from an address or a nationality

_STEEL_BODY = ("Steel demand is forecast to grow as construction recovers. Capacity "
               "utilisation, prices and trade flows for steel by region are set out below. ")


def test_a_publishers_address_is_not_a_market():
    from cam.services.retrieval import industry
    text = ("UAE Steel Market Report 2026\n"
            "Published by Ferrum Research Ltd, 1 Fleet Street, London, United Kingdom, "
            "October 2026\nMarket focus: United Arab Emirates\n" + _STEEL_BODY * 10)
    assert industry.report_scope(text) == ["AE"]


def test_a_title_naming_its_market_wins_over_the_suppliers_its_body_names():
    """The ruling's control: a UAE report naming three supplier countries is
    the UAE's, not global."""
    from cam.services.retrieval import industry
    text = ("UAE Steel Market 2026\nPublished by Ferrum Research, October 2026\n"
            "Executive summary: imports from China, India and Turkey met 60 per cent of "
            "demand. China, India and Turkey are the largest suppliers.\n" + _STEEL_BODY * 10)
    assert industry.report_scope(text) == ["AE"]


def test_a_city_in_the_title_names_its_country():
    from cam.services.retrieval import industry
    text = ("Dubai Residential Real Estate Market Report 2026\n"
            "Published by Ferrum Research, October 2026\n"
            "Buyers from India, the United Kingdom and Russia led transactions in Dubai "
            "Marina and Downtown. India and the United Kingdom again led in the fourth "
            "quarter.\n" + _STEEL_BODY * 10)
    assert industry.report_scope(text) == ["AE"]
    assert industry.report_scope("KSA Cement Review 2026\nPublished 2026\n" +
                                 _STEEL_BODY) == ["SA"]


def test_with_no_country_in_the_title_a_market_is_a_name_the_body_says_twice():
    """The round-2 control, retitled: its title was "Steel in the GCC", which
    now names a region and is scoped to its six members (K-M5). With no
    market or region in the title, a body naming the UAE, Saudi Arabia and
    Qatar twice each is scoped to those three."""
    from cam.services.retrieval import industry
    text = ("Regional Steel Review\nPublished by Ferrum Research, October 2026\n"
            "Demand in the United Arab Emirates and Saudi Arabia rose; Qatar was flat. "
            "The UAE and Saudi Arabia added capacity, and Qatar imported more.\n"
            + _STEEL_BODY * 10)
    assert industry.report_scope(text) == ["AE", "SA", "QA"]


def test_a_nationality_or_a_name_said_once_is_not_a_market():
    from cam.services.retrieval import industry
    text = ("Regional Steel Review\nPublished by Ferrum Research, October 2026\n"
            "Indian, British and Russian buyers, and Saudi and Emirati investors, were "
            "active. Demand in Bahrain rose.\n" + _STEEL_BODY * 10)
    assert industry.report_scope(text) == []


def test_address_contact_and_imprint_lines_name_no_market():
    from cam.services.retrieval import industry
    text = ("Regional Steel Review\n"
            "Published by Ferrum Research\n1 Fleet Street\nLondon EC4Y 1AA\nUnited Kingdom\n"
            "Tel +44 20 7946 0000, Fax +44 20 7946 0001\n"
            "Ferrum Research Ltd, registered in England and Wales, United Kingdom\n"
            "© 2026 Ferrum Research, United Kingdom\n"
            + _STEEL_BODY * 10)
    assert industry.report_scope(text) == []


def test_four_markets_named_twice_in_the_body_are_global():
    """Four markets of no one region (K-M5 narrows four of ONE region to
    those four; the round-2 fixture named four GCC markets under "Steel in
    the Gulf", a region's name, and is in the region tests below)."""
    from cam.services.retrieval import industry
    text = ("Regional Steel Review\nPublished by Ferrum Research, October 2026\n"
            "Oman, Kenya, Brazil and Poland each added capacity. Oman, Kenya, Brazil and "
            "Poland each imported more.\n" + _STEEL_BODY * 10)
    assert industry.report_scope(text) == []


# J-N2: stems one word apart name one report

@pytest.mark.parametrize("a, b, same", [
    ("global steel outlook", "global steel market outlook", True),
    ("global steel outlook", "steel global outlook", True),
    ("gulf steel market outlook", "gulf steel outlook", True),
    ("global steel outlook", "global steel price market outlook", False),
    ("steel outlook", "steel market outlook", False),       # two words: a phrase or nothing
    ("steel", "steel", False),                             # one word claims no report
    ("global steel outlook", "global aluminium outlook", False),
])
def test_stems_one_word_apart_name_one_report(a, b, same):
    from cam.services.retrieval import industry
    assert industry.same_report(a, b) is same
    assert industry.same_report(b, a) is same


# J-N4: an open licence or a free-release line is not a licensed copy

@pytest.mark.parametrize("line", [
    "This copy is licensed under a Creative Commons Attribution 4.0 International licence.",
    # "Complimentary copy, not for resale." was a control here until round 4:
    # F6 rules that a complimentary copy is no open release, so its marker
    # stands (`test_a_free_line_to_an_audience_or_a_complimentary_copy_is_no_open_release`)
    "Licensed to: the public, under CC BY 4.0.",
    "Licensed to: everyone. Open access.",
])
def test_an_open_or_free_line_beside_a_marker_is_not_a_licensed_copy(line):
    """The round-2 controls that still hold (K-H3): each says THIS copy is
    open or free, or licenses it to the public."""
    from cam.services.retrieval import industry
    assert industry.licensed_copy(_report(extra=line)) is None, line


@pytest.mark.parametrize("line", [
    # The Ministry's line was the third: round 4 rules it HELD, a licence
    # conflict, and it is tested in
    # `test_a_marker_and_a_free_phrase_in_its_own_clause_are_a_licence_conflict`.
    "Not for resale. Free to download from our website.",
    _own_line("For the exclusive use of members; freely available to all under CC0."),
])
def test_a_free_line_with_no_this_copy_subject_leaves_the_marker_standing(line):
    """Round 2 read these three as free; K-H3 inverts them, a FAIL-CLOSED
    residual (ADR-0040). None says that THIS copy is free: "published free of
    charge" and "free to download" have no subject, and "freely available to
    all" follows a marker naming its users. Read as any free phrase, the same
    rule let a data source's licence or "freely available at imf.org" cancel
    the marker on a paid copy stamped with its buyer, and it was filed. A
    free report refused this way costs the analyst one manual upload."""
    from cam.services.retrieval import industry
    assert industry.licensed_copy(_report(extra=line)), line


def test_a_marker_with_no_open_or_free_line_is_still_a_licensed_copy():
    from cam.services.retrieval import industry
    assert industry.licensed_copy(_report(extra="Licensed to: Gulf Commercial Bank PJSC. "
                                                "Single-user licence."))


# J-N9: labels never collide

def test_a_host_too_long_for_its_title_is_cut_and_the_label_carries_the_hash():
    from cam.services.retrieval import industry
    host = "insights.global-industrial-research-consultancy-partners.example"
    a, fa = industry.document_label({"publisher_host": host, "title": "Global Steel Outlook 2026",
                                     "period": "2026", "filename": "a.pdf", "sha256": "a1" * 32})
    b, fb = industry.document_label({"publisher_host": host,
                                     "title": "Gulf Aluminium Review 2026", "period": "2026",
                                     "filename": "b.pdf", "sha256": "b2" * 32})
    assert a != b and fa != fb
    assert len(a) <= 64 and len(b) <= 64
    assert a.endswith("-a1a1a1") and fa.endswith("-a1a1a1.pdf")
    assert b.endswith("-b2b2b2") and fb.endswith("-b2b2b2.pdf")


def test_two_long_hosts_of_one_title_get_two_labels():
    from cam.services.retrieval import industry
    title = "Global Steel and Metals Market Outlook and Forecast Review 2026"
    one = industry.document_label({"publisher_host": "research.ferrum-industrial-metals.example",
                                   "title": title, "period": "2026", "filename": "x.pdf",
                                   "sha256": "c3" * 32})
    two = industry.document_label({"publisher_host": "research.ferrum-industrial-metals.example",
                                   "title": title, "period": "2026", "filename": "x.pdf",
                                   "sha256": "d4" * 32})
    assert one[0] != two[0] and one[1] != two[1]
    # the host is never the part shortened while the title has room to give
    assert "research.ferrum-industrial-metals.example" in one[0]


def test_a_label_that_fits_is_uncut_and_still_carries_the_hash():
    """L6: every label ends with the report's hash, the ones that fit too."""
    from cam.services.retrieval import industry
    label, filename = industry.document_label({
        "publisher_host": "ferrum-research.example", "title": "Global Steel Outlook 2026",
        "period": "2026", "filename": "g.pdf", "sha256": "e5" * 32})
    assert label == "2026 ferrum-research.example global-steel-outlook-e5e5e5"
    assert filename == "ferrum-research.example_global-steel-outlook_2026-e5e5e5.pdf"


# ======================================================== the review's fixes, round 3

# K-H3: an open line cancels a licensed-copy marker only when it is about THIS copy

_STAMPED = "Licensed to: Gulf Commercial Bank PJSC. Single-user licence."


@pytest.mark.parametrize("line", [
    "Source: World Bank, World Development Indicators, licensed under CC BY 4.0.",
    "Trade data from the IMF Direction of Trade Statistics, freely available at imf.org.",
    "Contains public sector information licensed under the Open Government Licence v3.0.",
    "Open access to the Jebel Ali port has kept freight costs down.",
    "Port throughput data published free of charge by the Federal Transport Authority.",
    "Figure 3: this report is free of charge to members of the association.",
])
def test_an_open_line_about_something_else_leaves_a_licensed_copy_standing(line):
    """The review's H3 probes, inverted. Read as any open or free phrase on
    the first pages, a data source's licence, a free statistics portal or a
    port's open access cancelled the marker on a paid copy stamped with its
    buyer. Only a line about THIS copy counts, and never on a source, data,
    figure, table, chart or note line."""
    from cam.services.retrieval import industry
    assert industry.licensed_copy(_report(extra=f"{_STAMPED}\n{line}\n")), line


def test_a_named_buyer_wins_over_an_open_line_about_the_copy():
    """Fails closed: the stamp naming a buyer is the one statement about who
    this copy is for, so a Creative Commons line beside it does not make it
    free."""
    from cam.services.retrieval import industry
    text = _report(extra=f"{_STAMPED}\nThis copy is licensed under a Creative Commons "
                         "Attribution 4.0 licence.\n")
    assert industry.licensed_copy(text)


# K-H4: the title line skips banners and the publisher's name

@pytest.mark.parametrize("cover, title", [
    (["INDUSTRY INSIGHT", "Global Steel Outlook 2026", "Published by Ferrum Research, 2026"],
     "Global Steel Outlook 2026"),
    (["SECTOR REPORT", "Gulf Cement Review", "October 2026"], "Gulf Cement Review"),
    (["World Bank Group", "Global Economic Prospects", "January 2026"],
     "Global Economic Prospects"),
    (["Kuwait Financial Centre", "GCC Petrochemicals Outlook 2026", "October 2026"],
     "GCC Petrochemicals Outlook 2026"),
    # round 4: the title-like line above the dated one, in the title block, is
    # the title's first line (a title wrapped over two), so both are read
    (["Global Steel Outlook", "Navigating overcapacity in 2026", "Ferrum Research Ltd"],
     "Global Steel Outlook Navigating overcapacity in 2026"),
])
def test_the_title_line_is_not_a_banner_or_an_organisations_name(cover, title):
    """K-H4 rule 1. Taken as the first cover line of two words or more, a
    series banner ("INDUSTRY INSIGHT") was the title of the paid report under
    it: the landing check searched for the banner and every wall missed the
    report. Of the lines left, the first carrying a year is preferred."""
    text = "\n".join(cover) + "\n" + _STEEL_BODY * 20
    assert confirm.industry_title(text) == title


def test_a_banner_run_as_a_header_on_every_page_is_not_the_title():
    from cam.services.retrieval import confirm as K
    text = "\n".join(["Market Notes", "Gulf Steel Review 2026", "Published October 2026",
                      *[f"Market Notes\nPage {n}\n{_STEEL_BODY}" for n in range(2, 6)]])
    assert K.industry_title(text) == "Gulf Steel Review 2026"


def test_a_cover_of_banners_only_still_has_a_title():
    """With nothing else on the cover reading as a title, the first line that
    does is taken, so the report still has a name to be walled by."""
    text = "STEEL OUTLOOK\nOctober 2026\n" + _STEEL_BODY * 20
    assert confirm.industry_title(text) == "STEEL OUTLOOK"


# K-H4 rule 4: the phrase a landing check quotes

@pytest.mark.parametrize("printed, phrase", [
    ("Global Steel Outlook 2026: Navigating Overcapacity", "global steel outlook"),
    ("Steel Market Report 2026 United Arab Emirates", "steel market report"),
    ("Q3 2026 Gulf Cement Monitor", "gulf cement monitor"),
    ("Oil & Gas Outlook 2026", "oil and gas outlook"),
    ("Steel 2026", ""),
    ("global steel outlook 2026", "global steel outlook"),
    ("4471", ""),
])
def test_the_landing_check_quotes_the_longest_run_of_printed_words_with_no_number(
        printed, phrase):
    from cam.services.retrieval import industry
    assert industry.quoted_phrase(printed) == phrase


# K-M4: one word of a name counts on the title line only

def _cover_contents_body(title, line2, body):
    contents = ["Contents", "1 Executive summary", "2 Demand", "3 Supply", "4 Prices",
                "5 Trade", "6 Outlook", "7 Risks", "8 Appendix"]
    return "\n".join([title, line2, "October 2026", *contents, *([body] * 30)])


def _topic(text, industry):
    return confirm._topic_check(text, industry_name=industry, sector_name="",
                                keywords=confirm.name_keywords(industry))


@pytest.mark.parametrize("industry, body", [
    ("Banks", "The central bank kept its policy rate unchanged as inflation eased. "),
    ("Renewables", "Oil majors raised renewable capacity spending while upstream budgets held. "),
    ("Petrochemicals", "Refiners integrated petrochemical units to lift margins on naphtha. "),
])
def test_a_one_word_industry_name_counts_on_the_title_line_only(industry, body):
    """The review's M4 probes, inverted: a one-word name's WHOLE name is that
    word, and folded, "the central bank" on page two made an economic outlook
    a Banks report."""
    text = _cover_contents_body("Global Economic Outlook 2026", "Published by Outlook Partners",
                                body)
    ok, detail = _topic(text, industry)
    assert ok is False, detail
    on_title = _cover_contents_body(f"Gulf {industry} Outlook 2026",
                                    "Published by Outlook Partners", body)
    assert _topic(on_title, industry)[0] is True


@pytest.mark.parametrize("industry, title, line", [
    ("Banks", "Global Economic Prospects 2026", "World Bank Group"),
    ("Exchange Houses", "Gulf Remittance Corridors Outlook 2026", "Gulf Publishing House"),
    ("Data Centres", "Gulf Fintech Outlook 2026", "Dubai International Financial Centre"),
])
def test_a_publishers_or_a_places_name_on_the_cover_is_not_a_word_of_the_industry(
        industry, title, line):
    """The review's M4 probes, inverted: folded, a publisher's singular name
    under the title put the report on topic."""
    text = "\n".join([title, line, "October 2026", "Contents", "1 Overview",
                      *(["Macroeconomic conditions, trade and prices by region."] * 30)])
    ok, detail = _topic(text, industry)
    assert ok is False, detail


def test_a_contents_line_is_not_the_title():
    """L7: the title region was twelve lines, so "Food security" on a contents
    page made a food outlook a Security Services report."""
    text = "\n".join(["Global Food Outlook 2026", "Published by Outlook Partners", "Contents",
                      "1 Grain markets", "2 Food security and fertiliser",
                      *(["Grain prices and fertiliser supply by region."] * 30)])
    ok, detail = _topic(text, "Security Services")
    assert ok is False, detail


def test_a_word_a_name_negates_is_not_distinctive():
    """L7: "Non-food Retail" was told apart by "food" alone, and took a food
    retail report. Its whole phrase still puts a report on topic."""
    assert "food" not in confirm.name_keywords("Non-food Retail")
    food = _cover_contents_body("UAE Food Retail Market 2026", "Published by Gulf Analytics",
                                "Grocery sales by format and region. ")
    assert _topic(food, "Non-food Retail")[0] is False
    non_food = _cover_contents_body("UAE Non-food Retail Market 2026",
                                    "Published by Gulf Analytics",
                                    "Apparel and electronics sales by format. ")
    assert _topic(non_food, "Non-food Retail")[0] is True


def test_a_word_on_the_subtitle_line_counts():
    text = _cover_contents_body("Gulf Leisure Review 2026", "Hotels and serviced apartments",
                                "Occupancy and rates by emirate. ")
    assert _topic(text, "Hotels and Resorts")[0] is True


@pytest.mark.parametrize("word", ["centre", "centres", "center", "centers", "house", "houses",
                                  "hub", "hubs", "office", "offices", "park", "parks", "zone",
                                  "zones", "city", "cities"])
def test_a_word_a_place_or_a_publisher_is_named_by_is_not_distinctive(word):
    assert word not in confirm.name_keywords(f"{word.capitalize()} Widgets")


# K-M5: a regional report is scoped to its region

@pytest.mark.parametrize("title, scope", [
    ("GCC Steel Market Report 2026", ["AE", "SA", "QA", "KW", "BH", "OM"]),
    ("Steel in the Gulf Cooperation Council 2026", ["AE", "SA", "QA", "KW", "BH", "OM"]),
    ("Steel in the Gulf 2026", ["AE", "SA", "QA", "KW", "BH", "OM"]),
    ("MENA Cement Review 2026", ["AE", "SA", "QA", "KW", "BH", "OM", "EG", "JO", "LB", "MA",
                                 "TN", "DZ", "IQ"]),
    ("ASEAN Steel Outlook 2026", ["SG", "MY", "ID", "TH", "PH", "VN"]),
    ("Egypt and GCC Steel Review 2026", ["EG", "AE", "SA", "QA", "KW", "BH", "OM"]),
])
def test_a_title_naming_a_region_is_scoped_to_its_members(title, scope):
    from cam.services.retrieval import industry
    text = f"{title}\nPublished by Gulf Analytics, October 2026\n" + _STEEL_BODY * 10
    assert industry.report_scope(text) == scope


def test_four_markets_of_one_region_named_in_the_body_are_those_markets_not_the_world():
    """The review's M5 probe, inverted: a GCC report naming its markets read
    as covering the world, and was filed into a US case."""
    from cam.services.retrieval import industry
    gcc = ["Saudi Arabia", "the United Arab Emirates", "Qatar", "Kuwait", "Oman", "Bahrain"]
    body = " ".join(f"Steel demand in {c} grew. Prices in {c} rose." for c in gcc)
    text = "Regional Steel Market Report 2026\nPublished by Gulf Analytics\n" + body + \
        _STEEL_BODY * 10
    assert industry.report_scope(text) == ["SA", "AE", "QA", "KW", "OM", "BH"]


# L4, L5: an organisation's name scopes nothing; a capital names its country

@pytest.mark.parametrize("title, scope", [
    ("Qatar Central Bank Banking Sector Outlook 2026", []),
    ("Central Bank of Egypt Banking Outlook 2026", []),
    ("Kuwait Financial Centre\nGCC Petrochemicals Outlook 2026",
     ["AE", "SA", "QA", "KW", "BH", "OM"]),
    ("Kuwait Banking Sector Report 2026", ["KW"]),
])
def test_a_country_inside_an_organisations_name_on_the_title_line_scopes_nothing(title, scope):
    from cam.services.retrieval import industry
    text = f"{title}\nOctober 2026\n" + _STEEL_BODY * 10
    assert industry.report_scope(text) == scope


@pytest.mark.parametrize("city, iso", [("Doha", "QA"), ("Manama", "BH"), ("Muscat", "OM"),
                                       ("Cairo", "EG"), ("Amman", "JO"), ("Mumbai", "IN"),
                                       ("New Delhi", "IN"), ("Jakarta", "ID")])
def test_a_capital_or_a_major_city_in_the_title_names_its_country(city, iso):
    """L5: a "Doha Hotel Market Review" named no market and was global."""
    from cam.services.retrieval import industry
    text = f"{city} Hotel Market Review 2026\nPublished by Gulf Analytics\n" + \
        "Hotel occupancy rose as new rooms opened. " * 20
    assert industry.report_scope(text) == [iso]


# L6: every label carries its report's hash

def test_two_editions_of_one_host_stem_and_year_get_two_labels():
    """The review's L6 probe, inverted: a label that fit carried no hash, so
    a January and a March monitor were one label and one filename."""
    from cam.services.retrieval import industry
    base = {"publisher_host": "ferrum-research.example", "title_stem": "steel market monitor",
            "period": "2026", "filename": "x.pdf"}
    a = industry.document_label({**base, "title": "Steel Market Monitor January 2026",
                                 "sha256": "a" * 64})
    b = industry.document_label({**base, "title": "Steel Market Monitor March 2026",
                                 "sha256": "b" * 64})
    assert a[0] != b[0] and a[1] != b[1]
    assert a[0].endswith("-aaaaaa") and len(a[0]) <= 64


# L3: a wall compares addresses as one, however they are written

@pytest.mark.parametrize("listed", [
    "https://ferrum-research.example/files/gso-2026.pdf",
    "https://FERRUM-RESEARCH.example/files/gso-2026.pdf",
    "https://ferrum-research.example:443/files/gso-2026.pdf",
    "https://ferrum-research.example/files/gso-2026.pdf#page=2",
    "http://www.ferrum-research.example/files/gso-2026.pdf",
])
def test_a_wall_reads_one_address_however_it_is_written(listed):
    """The review's L3 probe, inverted: (b) needed the exact address string,
    so a shop linking its report at www.<host> did not cover the file the
    search listed at the bare host."""
    from cam.services.retrieval import industry
    shop = "https://www.ferrum-research.example/shop/"
    wall = industry._Wall(key="ferrum-research.example", url=shop, quote="Add to cart",
                          urls={shop}, stems=set(),
                          sold={"https://www.ferrum-research.example/files/gso-2026.pdf"})
    assert wall.covers("ferrum-research.example", urls={listed})
    assert wall.covers("ferrum-research.example", urls={"https://ferrum-research.example/shop"})
    assert not wall.covers("ferrum-research.example",
                           urls={"https://ferrum-research.example/files/gso-2025.pdf"})


# ======================================================== the review's fixes, round 4

# L3's strict half: E1 compares addresses strictly

@pytest.mark.parametrize("written, read", [
    ("HTTPS://WWW.Ferrum-Research.example:443/Files/GSO-2026.pdf#p=2",
     "https://ferrum-research.example/Files/GSO-2026.pdf"),
    ("https://ferrum-research.example/files/gso%2D2026.pdf/",
     "https://ferrum-research.example/files/gso-2026.pdf"),
    ("https://ferrum-research.example/files/a%2fb.pdf",
     "https://ferrum-research.example/files/a%2Fb.pdf"),
    ("https://ferrum-research.example/download.php?id=1&x=%7e",
     "https://ferrum-research.example/download.php?id=1&x=~"),
    # round 5, N-H7: "http" is "https" to E1; a port that is not the default
    # is still kept
    ("http://ferrum-research.example:8080/r.pdf", "https://ferrum-research.example:8080/r.pdf"),
])
def test_the_strict_address_keeps_the_query_the_path_case_and_reserved_escapes(written, read):
    from cam.services.retrieval import industry
    assert industry.strict_address(written) == read


def test_the_strict_address_tells_apart_what_a_wall_reads_as_one():
    """Never the wall's: a page linking "?id=1" vouches for "?id=1" alone,
    and the path's case is kept. INVERTED in part by round 5's N-H7: http IS
    https to E1 — kept apart, the page still linking "http://" vouched for
    nothing and the free report was held."""
    from cam.services.retrieval import industry
    one, two = ("https://ferrum-research.example/download.php?id=1",
                "https://ferrum-research.example/download.php?id=2")
    assert industry.strict_address(one) != industry.strict_address(two)
    assert industry.strict_address("http://ferrum-research.example/a.pdf") == \
        industry.strict_address("https://ferrum-research.example/a.pdf")
    assert industry.strict_address("https://ferrum-research.example/A.pdf") != \
        industry.strict_address("https://ferrum-research.example/a.pdf")


# The licence reading: copy (refused), conflict (held), open (E2)

@pytest.mark.parametrize("line, kind", [
    # a conflict until round 6's P-O5: "Prepared for the exclusive use of" is
    # a buyer's stamp, which names whose copy it is whatever stands beside it
    ("Prepared for the exclusive use of the Ministry of Industry and published free of charge.",
     "copy"),
    ("Single-user licence, published free of charge.", "conflict"),
    # a conflict until F6 (round 4): a complimentary copy is no open release,
    # so the marker beside it stands and the copy is refused
    ("Complimentary copy, not for resale.", "copy"),
    ("This copy is licensed under a Creative Commons Attribution 4.0 International licence.",
     "open"),
    ("Licensed to: the public, under CC BY 4.0.", "open"),
    # round 5, N-M2: "free of charge" gives no E2 any more (named licences
    # only), so the copy is held unless a clean page vouches for it (E1)
    ("This report is free of charge.", None),
    ("Licensed to: Gulf Commercial Bank PJSC. This report is free of charge.", "copy"),
    ("Not for resale. Free to download from our website.", "copy"),
    (_own_line("For the exclusive use of members; freely available to all under CC0."),
     "copy"),
    ("Single-user licence.", "copy"),
    ("Steel demand is forecast to grow.", None),
])
def test_a_reports_own_pages_read_as_a_licensed_copy_a_licence_conflict_or_an_open_release(
        line, kind):
    """Round 4 replaces "open wins unless a buyer is named" with a licence
    conflict, held for an analyst; a named buyer is still refused. A marker
    whose own words ARE the open statement is that statement, not a marker."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_report(extra=line))[0] == kind, line


def test_a_marker_and_a_free_phrase_in_its_own_clause_are_a_licence_conflict():
    """A marker that names no buyer and a free phrase in its own clause: not a
    licensed copy to refuse, and not an open release to file (round 4)."""
    from cam.services.retrieval import industry
    text = _report(extra="Single-user licence, published free of charge.")
    assert industry.licensed_copy(text) is None
    kind, said = industry.licence_reading(text)
    assert kind == "conflict" and "published free of charge" in said


def test_the_ministrys_prepared_for_line_is_a_buyers_copy():
    """INVERTED by round 6's P-O5. The Ministry's line (round 2's, refused in
    round 3, held as a licence conflict by round 4's ruling) names whose
    copy it is: "Prepared for the (sole | exclusive) use of" is a buyer's
    stamp, refused whatever free phrase stands in its clause."""
    from cam.services.retrieval import industry
    text = _report(extra="Prepared for the exclusive use of the Ministry of Industry and "
                         "published free of charge.")
    assert "exclusive use of" in (industry.licensed_copy(text) or "")


@pytest.mark.parametrize("sentence, sample", [
    ("This excerpt covers the first three chapters.", True),
    ("To purchase the full report, contact our sales team.", True),
    ("The full report is available to subscribers.", True),
    ("A preview edition for our clients.", True),
    ("A sample of 500 steel buyers was surveyed.", False),
    ("Steel prices were previewed by the ministry.", False),
])
def test_a_file_that_says_it_is_a_sample_of_a_paid_report_is_read_so(sentence, sample):
    from cam.services.retrieval import industry
    assert bool(industry.sample_of_paid(_report(extra=sentence))) is sample, sentence


@pytest.mark.parametrize("href, sale", [
    ("/shop/cart?item=4711", True),
    ("/checkout/start", False),
    ("https://pay.ferrum-research.example/payment/gso", False),
    ("/basket", False),
    ("/files/payments-industry-outlook-2026.pdf", False),   # a report file is never one
    ("/insights/cartography-review/", False),
    ("/legal/terms", False),
])
def test_a_link_into_a_cart_or_a_checkout_is_never_a_doubt_on_the_page(href, sale):
    """INVERTED by round 5's N-H7: a link into a cart, a basket, a checkout or
    a payment was a doubt, and every shop-enabled publisher's navigation held
    its free reports. A bare one is navigation; one that puts something in
    the cart is a SALE (`paywall_on`); "payment" is dropped."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    page = html_page("Global Steel Outlook 2026", "Free to download.", links=[(href, "x")])
    url = "https://ferrum-research.example/insights/gso/"
    assert industry.doubt_on(page, url) is None, href
    assert bool(industry.paywall_on(page, url)) is sale, href


def test_a_page_prints_a_reports_stem_whatever_the_years_inside_it():
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    page = html_page("Checkout", "Global Steel Outlook 2026: Navigating Overcapacity. Buy now.")
    assert industry.prints_stem(page, {"global steel outlook navigating overcapacity"})
    assert industry.prints_stem(page, {"steel"}) is None          # one word claims nothing
    assert industry.prints_stem(page, {"gulf aluminium review"}) is None


def test_every_held_reason_has_plain_words():
    from cam.services.retrieval import industry
    from cam.services.retrieval.models import HELD_REASONS, LIBRARY_STATUSES, RECEIPT_OUTCOMES
    assert "held" in LIBRARY_STATUSES and "held" in RECEIPT_OUTCOMES
    for code in HELD_REASONS:
        words = industry.held_words(code)
        assert words.startswith("Held for an analyst's review: ") and code not in words
    assert "held_for_review" in industry.SKIP_CODES


# ======================================== round 4's items: F1, F4-F10, L3, the Gulf

_FERRUM = "ferrum-research.example"
_OPENING = "The central bank kept its policy rate unchanged as inflation eased."


def _cover_text(cover, body=_STEEL_BODY * 20):
    return "\n".join(cover) + "\n" + body


# F1: a cover title in capitals

def test_a_cover_title_in_capitals_is_among_the_stems_a_wall_knows_the_report_by():
    """The review's H1 probe: "STEEL OUTLOOK" was a banner by the rule, and a
    banner was in no stem, so the page selling "Steel Outlook 2026" covered a
    report known only by its subtitle. It is a stem, and the landing check
    searches it after the title line."""
    from cam.services.retrieval import industry
    cover = confirm.read_cover(_cover_text([
        "STEEL OUTLOOK", "Overcapacity, prices and trade in a slowing steel market",
        "Published by Ferrum Research, October 2026"]), _FERRUM)
    assert "steel outlook" in industry.report_stems(cover)
    assert "STEEL OUTLOOK" in cover.others


@pytest.mark.parametrize("cover, title, industry", [
    (["STEEL OUTLOOK", "Published by Ferrum Research, October 2026"], "STEEL OUTLOOK",
     "Steel and Metals"),
    (["STEEL OUTLOOK", "2026", "Published by Ferrum Research, October 2026"], "STEEL OUTLOOK",
     "Steel and Metals"),
    (["GCC CEMENT OUTLOOK", "Published by Gulf Analytics, 2026"], "GCC CEMENT OUTLOOK", "Cement"),
    (["STEEL", "GLOBAL STEEL OUTLOOK", "October 2026"], "GLOBAL STEEL OUTLOOK",
     "Steel and Metals"),
])
def test_with_only_banners_in_the_title_block_the_longest_is_the_title_and_counts(
        cover, title, industry):
    """F1: the title is never taken from beyond the title block. With only
    banners in it, the longest of two words or more is the title line, read
    for the topic like any title: taken from beyond, the report's opening
    sentence was its title."""
    text = _cover_text(cover, f"{_OPENING}\n" + _STEEL_BODY * 20)
    assert confirm.industry_title(text, _FERRUM) == title
    assert _topic(text, industry)[0] is True


def test_with_its_title_in_capitals_the_opening_sentence_is_not_the_title():
    """F10, the review's K-M4 probe: the opening sentence was the title line,
    and "the central bank" on it made a Global Economic Outlook a Banks
    report."""
    text = "\n".join(["GLOBAL ECONOMIC OUTLOOK", "Published by Ferrum Research, October 2026",
                      _OPENING, "Contents", "1 Growth",
                      "Growth slowed across the major economies. " * 40])
    assert confirm.industry_title(text, _FERRUM) == "GLOBAL ECONOMIC OUTLOOK"
    assert _topic(text, "Banks")[0] is False


# F5: a dated header is a date line, never the title

@pytest.mark.parametrize("cover, title", [
    (["Sector Report | March 2026", "Global Steel Outlook 2026",
      "Published by Ferrum Research, March 2026"], "Global Steel Outlook 2026"),
    (["Ferrum Research — 12 March 2026", "Gulf Cement Review", "Published by Ferrum Research"],
     "Gulf Cement Review"),
    (["Industry Update, 2026-03", "Global Steel Outlook", "Published by Ferrum Research"],
     "Global Steel Outlook"),
])
def test_a_dated_header_is_never_the_title_line(cover, title):
    """The review's H5 probe: preferred for its year, "Sector Report | March
    2026" was the title, and the landing check searched "sector report march"
    alone."""
    assert confirm.industry_title(_cover_text(cover), _FERRUM) == title


# F9: a publisher line is not the title

@pytest.mark.parametrize("line", ["Ferrum Research", "Ferrum Analytics", "Ferrum Advisory",
                                  "Gulf Market Intelligence"])
def test_a_publishers_printed_name_is_never_the_title_whatever_its_domain_spells(line):
    """The review's F9 probe: by its domain's words, "Ferrum Research" at
    frx.example was no publisher's name, and was the title."""
    text = _cover_text([line, "Global Steel Outlook", "Published by Ferrum Research, 2026"])
    assert confirm.industry_title(text, "frx.example") == "Global Steel Outlook"


# Wrapped titles (fail-closed regression)

def test_a_title_wrapped_over_two_lines_is_read_as_one_and_both_lines_count():
    """The review's wrapped-title probe [cover0]: the line with the year was
    the title, and the line above it, "The Global Steel Industry", no longer
    counted, so a steel report was off topic."""
    text = "\n".join(["The Global Steel Industry", "Outlook for 2026 and Beyond",
                      "Published by Ferrum Research, October 2026", "Contents",
                      "1 Market overview",
                      "Mill margins, capacity and trade flows by region are set out below. " * 30])
    assert confirm.industry_title(text) == "The Global Steel Industry Outlook for 2026 and Beyond"
    result = confirm.confirm_industry_report(
        text, industry_name="Steel and Metals", sector_name="Metals and Mining",
        keywords=confirm.name_keywords("Steel and Metals", "Metals and Mining"), min_year=2023,
        page_count=12)
    assert result.checks["topic"]["pass"] is True, result.checks["topic"]


# The banking fold (fail-closed regression)

@pytest.mark.parametrize("industry, title", [
    ("Banks", "UAE Banking Sector Outlook 2026"),
    ("Banks", "GCC Banking Perspectives 2026"),
    ("Telecommunications", "Gulf Telecoms Outlook 2026"),
    ("Rail", "GCC Railways Review 2026"),
    ("Refining", "Global Refinery Margins Review 2026"),
    ("Refining", "Gulf Refineries Outlook 2026"),
])
def test_an_industry_word_in_another_form_on_the_title_line_is_on_topic(industry, title):
    """The review's banking probes, inverted: "banking" did not fold to "bank",
    the body's "banks" no longer counts, and a banking outlook was off topic
    for Banks; so were telecoms, railways and refinery titles."""
    text = "\n".join([title, "Published by Ferrum Research, October 2026", "Contents",
                      "Loans, capacity and margins by market are set out below. " * 30])
    ok, detail = _topic(text, industry)
    assert ok is True, detail


@pytest.mark.parametrize("industry, title", [
    ("Cleaning and Support Services", "Clean Energy Outlook 2026"),
    ("Civil Contracting", "Contract Logistics Outlook 2026"),
    ("Food Processing", "Process Industries Review 2026"),
    ("Building Materials", "Build-to-Rent Housing Outlook 2026"),
    ("Banks", "Global Building and Trading Outlook 2026"),
    ("General Trading", "Global Building and Trading Outlook 2026"),
])
def test_an_ing_word_puts_no_unrelated_industry_on_topic(industry, title):
    """The fold drops a REPORT's "-ing", never the industry's own: folded both
    ways, "Cleaning and Support Services" was a word of every "Clean Energy"
    title, and "Civil Contracting" of every "Contract Logistics" one."""
    text = "\n".join([title, "Published by Ferrum Research, October 2026", "Contents",
                      "Demand, supply and prices by market are set out below. " * 30])
    ok, detail = _topic(text, industry)
    assert ok is False, detail


# F4: "the public", "everyone", "all" are no buyer only as the whole object

@pytest.mark.parametrize("stamp", [
    "Licensed to: The Public Investment Fund. Single-user licence.",
    "Licensed to: All Nippon Airways Co., Ltd. Single-user licence.",
    "Licensed to: Everyone at Gulf Commercial Bank PJSC. Not for redistribution.",
    "This report is licensed to the Public Investment Fund for internal use.",
])
def test_a_buyer_whose_name_begins_like_the_public_is_a_buyer(stamp):
    """The review's H4 probes, inverted: read by their opening words, these
    stamps licensed the copy to nobody and cancelled their own marker."""
    from cam.services.retrieval import industry
    text = "\n".join([*_report().splitlines()[:2], stamp, *_report().splitlines()[2:]])
    assert industry.licence_reading(text)[0] == "copy", stamp


@pytest.mark.parametrize("line, kind", [("Licensed to: the public, under CC BY 4.0.", "open"),
                                        # round 5, N-M2: a licence to the whole public
                                        # under no named open licence is no E2 (held
                                        # unless E1); it is still no buyer
                                        ("Licensed to: everyone.", None),
                                        ("Licensed to: the public", None)])
def test_the_public_as_the_whole_object_of_a_licence_is_no_buyer(line, kind):
    from cam.services.retrieval import industry
    text = "\n".join([*_report().splitlines()[:2], line, *_report().splitlines()[2:]])
    assert industry.licence_reading(text)[0] == kind, line


def test_the_public_under_an_open_licence_is_no_buyer_and_no_open_release():
    """F4 read literally makes "the public under CC BY" a buyer and refuses
    the copy, which round 2's control forbids; read as open it would be filed
    on a phrase F4 no longer accepts. It is neither: a marker beside a free
    phrase in its own clause, a licence conflict, held (fails closed)."""
    from cam.services.retrieval import industry
    text = "Global Steel Outlook 2026\nThis publication is licensed to the public under CC BY.\n"
    assert industry.licensed_copy(text) is None
    assert industry.licence_reading(text)[0] == "conflict"


# F6: "is free" narrowed; a complimentary copy is no open release

@pytest.mark.parametrize("line", [
    "This report is free to Ferrum Pro subscribers and is not for redistribution.",
    "This report is free for clients of Ferrum Research. Single-user licence.",
    "This publication is free with an annual membership. Not for resale.",
    "Complimentary copy for Gulf Commercial Bank PJSC. Not for redistribution.",
    "Complimentary copy provided to Gulf Commercial Bank PJSC.",
    "Complimentary copy. Licensed to: “Gulf Commercial Bank PJSC”. Not for redistribution.",
    _own_line("For the exclusive use of members and free of charge to members."),
])
def test_a_free_line_to_an_audience_or_a_complimentary_copy_is_no_open_release(line):
    """The review's H6 probes, inverted: "free to subscribers", "free for
    clients", "free with a membership" are a sale's terms, and a complimentary
    copy for a named client is that client's copy; each cancelled the marker."""
    from cam.services.retrieval import industry
    assert industry.licensed_copy(_report(extra=line)), line


@pytest.mark.parametrize("line, kind", [
    # round 5, N-M2 INVERTS the first five: a free line gives no E2 any more
    # (`test_only_a_named_open_licence_is_this_copys_open_release`), and a
    # subscriber's line is a licensed-copy marker, refused
    ("This report is free of charge.", None),
    ("This report is free to download.", None),
    ("This report is free to read.", None),
    ("This report is freely available.", None),
    ("This report is free.", None),
    ("This report is free to subscribers.", "copy"),
    ("This report is free for members of the association.", "copy"),
    ("This report is free with registration.", None),
    ("This report is distributed free to members.", "copy"),
    ("Complimentary copy.", None),
])
def test_only_a_release_to_everyone_is_this_copys_open_release(line, kind):
    """E2 and the conflict read the same narrowed "free" (F6)."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_report(extra=line))[0] == kind, line


# F7: year forms

@pytest.mark.parametrize("title", [
    "Global Steel Outlook | December 2025 | Ferrum Research",
    "Global Steel Outlook | 2025-12 | Ferrum Research",
    "Global Steel Outlook — Vision 2030 | Ferrum Research",
    "Agenda 2030: Global Steel Outlook",
    "Global Steel Outlook, published 2025",
    "Global Steel Outlook (updated 2025)",
])
def test_a_date_a_programmes_name_or_a_release_phrase_is_no_plain_year(title):
    """The review's H7 probes: each read as the one plain year it names, and
    narrowed the wall to it."""
    from cam.services.retrieval import industry
    assert industry.plain_period(title) is None, title


@pytest.mark.parametrize("title, year", [("Global Steel Outlook 2026 — Ferrum Research", 2026),
                                         ("Steel Market Report 2026", 2026),
                                         ("Gulf Metals Yearbook 2025", 2025)])
def test_a_reports_own_titled_year_is_still_a_plain_year(title, year):
    from cam.services.retrieval import industry
    assert industry.plain_period(title) == year


@pytest.mark.parametrize("url, years", [
    ("https://ferrum-research.example/wp-content/uploads/2025/10/global-steel-outlook.pdf", set()),
    ("https://ferrum-research.example/files/2025/global-steel-outlook.pdf", set()),
    ("https://ferrum-research.example/files/global-steel-outlook-2026.pdf", {2026}),
])
def test_an_upload_folder_in_the_address_is_not_the_reports_period(url, years):
    from cam.services.retrieval import industry
    assert industry.report_years("", [url]) == years


# F8: the sale reader widens

@pytest.mark.parametrize("raw", [
    '<table><tr><th>Price</th><td>USD 4,950</td></tr></table>',
    '<form action="/cart"><input type="submit" value="Add to cart"></form>',
    '<input type="submit" value="Add to cart">',
    '<a href="/x" aria-label="Buy now"><img src="b.png"></a>',
    '<p>USD 4,950</p><iframe src="https://checkout.example-pay.com/b/4711"></iframe>',
    '<p>USD 4,950</p><button><svg><text>Buy now</text></svg></button>',
    '<form action="/shop/purchase"><button>Continue</button></form>',
])
def test_a_sale_the_text_reader_cannot_see_is_a_wall(raw):
    """The review's H8 probes, inverted: a price in a table's cells, a
    button's value, a checkout in an iframe, a "Buy now" drawn in SVG."""
    from cam.services.retrieval import industry
    page = f"<html><head><title>Global Steel Outlook 2026</title></head><body>{raw}</body></html>"
    assert industry.paywall_on(page), raw


@pytest.mark.parametrize("wording", [
    # "Purchase report" was here: round 10's W2 reads it in running text as a
    # title's words, a doubt; it walls as a link's or a button's whole text
    # (`test_a_titles_purchase_report_walls_only_as_a_links_whole_text`)
    "Order now", "Buy report", "Buy this report", "Purchase this report",
    "Add to basket", "Purchase: USD 4,950", "Single user licence", "Multi-user licence",
    "Enterprise license", "Corporate licence", "Report price | GBP 900",
    "A single-user licence is available on request.",
    # "Licence fee: EUR 1,200" was here: round 7's Q-C1 reads a price label
    # another word qualifies — a mining licence's fee as readily as a
    # report's — as a doubt, never a wall
    # (`test_a_price_label_walls_only_as_the_head_of_its_line_cell_or_sentence`)
])
def test_the_calls_to_action_a_selling_page_was_read_past_with_are_walls(wording):
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    assert industry.paywall_on(html_page("Global Steel Outlook 2026", wording)), wording


@pytest.mark.parametrize("wording", [
    "Hot-rolled coil prices averaged USD 650/t in the third quarter.",
    "Price: USD 650 per tonne for hot-rolled coil.",
    "Capex cost: USD 2 billion over five years.",
    "Price | USD 82 per barrel",
    "Cost: USD 4.5bn",
    "The tariff cost USD 120/MWh.",
])
def test_a_market_figure_is_no_price(wording):
    """F8's control: a steel report's own page prints its market's prices."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    assert industry.paywall_on(html_page("Global Steel Outlook 2026", wording)) is None, wording


@pytest.mark.parametrize("wording, doubt", [
    # round 5, N-H7: a sample is a doubt only as a link's or a button's offer
    # (`test_a_sample_offered_by_a_link_or_a_button_is_a_doubt`), never said
    # in a sentence; the table of contents, "for clients" and "client access"
    # are dropped as doubts ("Available for clients" is a wall, which beats one)
    ("Download a free sample of the report.", False),
    ("Free sample (PDF)", False),
    ("View the table of contents.", False),
    ("Request a copy of the full report.", True),
    ("Request access", True),
    ("Fill in the form below to download the report.", True),
    ("Available for clients", False),
    ("Client access", False),
    ("A sample of 500 steel buyers was surveyed.", False),
    ("Steel prices were previewed by the ministry.", False),
    ("Download the report (PDF)", False),
])
def test_an_offer_a_request_or_a_restricted_access_is_a_doubt_on_the_page(wording, doubt):
    """F8's doubt signals: none sells in words, and none shows the report to
    be free. Held, never filed (`doubt_on_page`)."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    page = html_page("Global Steel Outlook 2026", "Our outlook.", wording)
    assert bool(industry.doubt_on(page, "https://ferrum-research.example/insights/gso/")) is doubt


def test_a_form_that_asks_for_an_email_before_the_download_is_a_doubt():
    from cam.services.retrieval import industry
    gated = ('<html><body><form action="/thanks"><input type="email" name="email">'
             '<button>Download the report</button></form></body></html>')
    newsletter = ('<html><body><form action="/subscribe"><input type="email" name="email">'
                  '<button>Subscribe</button></form></body></html>')
    url = "https://ferrum-research.example/insights/gso/"
    assert industry.doubt_on(gated, url)
    assert industry.doubt_on(newsletter, url) is None


# L3's lenient half: a wall reads the query, the case and the escapes as one

@pytest.mark.parametrize("link", ["/files/gso-2026.pdf?ref=shop", "/files/GSO-2026.pdf",
                                  "/files/gso%2D2026.pdf", "/files/./gso-2026.pdf"])
def test_a_wall_reads_an_address_written_another_way_as_its_own(link):
    """The review's L3 probes, inverted: (b) missed the link when the shop
    wrote the report's address with a query, in capitals or percent-encoded."""
    from cam.services.retrieval import industry
    shop = "https://ferrum-research.example/shop/item-4711/"
    wall = industry._Wall(key=_FERRUM, url=shop, quote="Add to cart", urls={shop}, stems=set(),
                          sold={f"https://ferrum-research.example{link}"})
    assert wall.covers(_FERRUM, urls={"https://ferrum-research.example/files/gso-2026.pdf"})


# The Gulf (LOW)

@pytest.mark.parametrize("title, scope", [
    ("Offshore Drilling in the Gulf of Mexico 2026", ["MX"]),
    ("Petrochemicals on the Gulf Coast: Outlook 2026", []),
    ("Shipping in the Gulf of Guinea 2026", []),
    ("Arabian Gulf Steel Review 2026", ["AE", "SA", "QA", "KW", "BH", "OM"]),
    ("Gulf States Cement Outlook 2026", ["AE", "SA", "QA", "KW", "BH", "OM"]),
    ("Steel in the Gulf region 2026", ["AE", "SA", "QA", "KW", "BH", "OM"]),
])
def test_the_gulf_is_the_gcc_only_when_no_of_or_coast_follows_it(title, scope):
    """The review's K-M5 probes, inverted."""
    from cam.services.retrieval import industry
    text = f"{title}\nPublished by Gulf Analytics, October 2026\n" + \
        "Activity in the region is set out below. " * 30
    assert industry.report_scope(text) == scope


# ======================================================== the review's fixes, round 5
#
# What counts as evidence, as a sale and as a doubt (N-H1, N-M2, N-M3, N-H7).

def _first_pages(line: str) -> str:
    return "\n".join([*_report().splitlines()[:2], line, *_report().splitlines()[2:]])


# N-H1: "licensed to you" is a buyer's stamp

@pytest.mark.parametrize("stamp", [
    "This copy is licensed to you, the purchaser, under the terms of your Ferrum Pro "
    "subscription.",
    "Licensed to: You",
    "This copy is licensed to you - please do not share it.",
    "Licensed to: you, the purchaser.",
])
def test_a_copy_licensed_to_you_is_a_licensed_copy(stamp):
    """The review's HIGH finding inverted: read as the whole public, "you"
    made the purchaser's stamp the copy's own open release (E2)."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(stamp))[0] == "copy", stamp


@pytest.mark.parametrize("line", [
    # "open access" in a marker's clause, which no ruling named as free
    "Prepared for the exclusive use of Gulf Commercial Bank PJSC, with open access for its staff.",
    # "anyone", which no ruling named as the whole public
    "For the exclusive use of the Ministry of Industry and free of charge to anyone there.",
    # "all" that is not the WHOLE object (F4 read in the free phrase too)
    "For the exclusive use of members and free of charge to all members.",
    # a quote mark after "the public", which F4 did not name as an end
    "Licensed to: The Public’s Pension Fund of Oman.",
])
def test_the_round_4_lists_widened_past_the_rulings_no_longer_cancel_a_marker(line):
    """N-H1's audit: each entry a round-4 list gained that no ruling named
    made a buyer's or a user's copy a licence conflict (held) or an open
    release (filed). Removed, the marker stands and the copy is refused."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == "copy", line


# N-M2: E2 is a named open licence; a subscriber's line is a marker

@pytest.mark.parametrize("line, kind", [
    ("This report is free of charge.", None),
    ("This report is free to download.", None),
    ("This report is free to read.", None),
    ("This report is freely available.", None),
    ("This report is free.", None),
    ("This report is published under an open licence.", None),
    ("Licensed to: everyone.", None),
    ("This report is licensed under CC BY 4.0.", "open"),
    ("This report is licensed under CC BY-NC-ND 4.0.", "open"),
    ("This work is licensed under a Creative Commons Attribution 4.0 International License.",
     "open"),
    ("This document is released under CC0 1.0.", "open"),
    ("This publication is licensed under the Open Government Licence v3.0.", "open"),
    ("This publication is available under the terms of the Open Government Licence.", "open"),
    ("This report is in the public domain.", "open"),
    ("Licensed to: the public, under CC BY 4.0.", "open"),
])
def test_only_a_named_open_licence_is_this_copys_open_release(line, kind):
    """N-M2: E2 counts only this copy released under a named open licence —
    Creative Commons in any form, the Open Government Licence, the public
    domain. "Free of charge", "free to download" and "freely available" are
    what a subscriber's copy says too, and give no E2 any more."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == kind, line


@pytest.mark.parametrize("line", [
    "This report is free of charge as part of your Ferrum Pro subscription.",
    "This report is free of charge, subject to an active Ferrum Pro subscription.",
    "This report is free to download from the members' area.",
    "This report is freely available within your organisation.",
    "This report is free to subscribers.",
    "This copy is provided to you as a Ferrum Pro subscriber.",
    "This report is licensed under CC BY 4.0 for the use of our clients only.",
])
def test_a_subscribers_line_about_this_copy_is_a_licensed_copy(line):
    """N-M2, the review's probes inverted: a sentence whose subject is this
    report or copy, tying it to a subscription, members, clients or the
    reader's organisation, names whose copy it is, and refuses it."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == "copy", line


@pytest.mark.parametrize("line", [
    "This report is free to download. Subscribe to our newsletter for updates.",
    "Subscribers to our mailing list receive each new report first.",
    "This report is free of charge; subscribers to our mailing list receive it first.",
    "This report is free to download, and subscribers to our newsletter receive it first.",
    "This report is based on a survey of our members and their customers.",
    "This report examines growth in subscription revenue across Gulf telecom operators.",
])
def test_a_free_reports_newsletter_lines_are_no_subscribers_copy(line):
    """N-M2's controls: a free report's newsletter lines, and a report that
    is ABOUT members or subscriptions, tie the copy to no one."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] is None, line


@pytest.mark.parametrize("line", [
    "Not for resale.\nThis report is free of charge.",
    "Not for redistribution.\nLicensed to: the public.",
])
def test_a_free_line_beside_a_marker_is_still_a_licence_conflict(line):
    """N-M2: the free lines give no E2, but beside a marker they still make a
    licence conflict, held, as round 4 held it."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == "conflict", line


# N-M3: more sale and doubt wording

@pytest.mark.parametrize("wording", [
    "Single User PDF - USD 4,950. Multi User PDF - USD 9,900.",
    "Price: 4,950 USD (excl. VAT).",
    "Report price from USD 4,950.",
    # "USD 4,950 is the price of the full report." was here: round 6's P-O2
    # reads an amount no strong sale form puts on sale as a doubt, never a
    # wall (`test_any_other_currency_amount_is_a_doubt_never_a_wall`)
    "Enterprise access: USD 9,900 per seat.",
    "Enquire about pricing.",
    "Enquire to buy.",
    "Request pricing",
    "Add to bag",
    "Add to basket",
])
def test_a_shops_other_ways_of_asking_are_walls(wording):
    """N-M3: a price word and an amount within six words either way, the
    amount either way round, an amount next to what a shop sells by, and the
    shop's other calls to action. Each was a clean page, and E1."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    assert industry.paywall_on(html_page("Global Steel Outlook 2026", wording)), wording


@pytest.mark.parametrize("wording", [
    "Hot-rolled coil prices averaged USD 650/t in the third quarter.",
    "The Gulf steel sector is a USD 120 billion market.",
    "Rebar traded at USD 600 per tonne.",
    "A market worth USD 4.9 billion in 2025.",
    "Planned capex of USD 2.1 bn over five years.",
    "Price: USD 650 per tonne for hot-rolled coil.",
])
def test_a_market_figure_beside_a_price_word_is_still_no_price(wording):
    """N-M3's controls: a steel report's own page prints its market's prices."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    assert industry.paywall_on(html_page("Global Steel Outlook 2026", wording)) is None, wording


@pytest.mark.parametrize("wording", [
    "Available to our members.",
    "Available to subscribers of Ferrum Pro.",
    "Members can download the full report below.",
    "Subscribers can access the data annex.",
    "Subscription required.",
    "For members only.",
    "Member access",
    "Log in to access the report.",
    "Login to download",
    "Sign in to read the full report.",
])
def test_a_members_or_subscribers_access_is_a_doubt_on_the_page(wording):
    """N-M3, the review's probes inverted: none of these was a wall or a
    doubt, and a members' page linking its full file was E1."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    page = html_page("Global Steel Outlook 2026", "Our outlook.", wording)
    assert industry.doubt_on(page, "https://ferrum-research.example/insights/gso/"), wording


# N-H7: furniture is not a doubt

_PAGE = ("<!doctype html><html><head><title>Global Steel Outlook 2026</title></head><body>"
         "<h1>Global Steel Outlook 2026</h1><p>Our Global Steel Outlook 2026 is free to "
         "download.</p>{}</body></html>")


@pytest.mark.parametrize("furniture", [
    '<footer><form action="/newsletter"><label>Sign up to receive our latest research</label>'
    '<input type="email" name="email"><button>Subscribe</button></form></footer>',
    '<form action="/contact"><h3>Contact us</h3><input type="email" name="email">'
    '<button>Send</button></form>',
    '<footer><p>Enter your email to receive our monthly steel briefing.</p></footer>',
    '<nav><a href="/client-access">Client access</a></nav>',
    '<nav><a href="/cart">Cart (0)</a></nav>',
    '<nav><a href="/basket">Basket (0)</a></nav>',
    '<nav><a href="/checkout/start">Checkout</a></nav>',
    '<p>We provide bespoke research for clients across the Gulf.</p>',
    '<nav><a href="/sectors/payments">Payments</a></nav>',
    '<p>Download the table of contents, or the full report above.</p>',
    '<p>An excerpt from the report appeared in the Gulf Times.</p>',
    '<p>Download a free sample of the report.</p>',
])
def test_a_pages_furniture_is_no_doubt(furniture):
    """N-H7, the review's survey inverted at the unit: a newsletter or
    contact form, "Enter your email to receive" with no report as its
    object, a bare cart, basket or checkout link, "client access", "for
    clients", a payments sector link, a table of contents, and a sample
    named in a sentence rather than offered by a link or a button."""
    from cam.services.retrieval import industry
    page = _PAGE.format(furniture)
    url = "https://ferrum-research.example/insights/gso/"
    assert industry.doubt_on(page, url) is None, furniture
    assert industry.paywall_on(page, url) is None, furniture


@pytest.mark.parametrize("offer", [
    '<a href="/contact/sample-request">Request a sample</a>',
    '<a href="/files/gso-sample.pdf">Download a free sample</a>',
    '<button>Preview the report</button>',
    '<a href="/files/gso-pages.pdf">Sample pages (PDF)</a>',
    '<input type="submit" value="Get a free excerpt">',
])
def test_a_sample_offered_by_a_link_or_a_button_is_a_doubt(offer):
    from cam.services.retrieval import industry
    assert industry.doubt_on(_PAGE.format(offer), "https://ferrum-research.example/insights/gso/")


@pytest.mark.parametrize("form, gate", [
    ('<form action="/thanks"><input type="email" name="email"><button>Download the report'
     '</button></form>', True),
    # straight under <body> again, as round 5 wrote it: round 8's S10 takes
    # the last heading before a form whose walk reaches the body
    ('<h2>Get the report</h2><form action="/thanks"><input type="email" name="email">'
     '<button>Submit</button></form>', True),
    ('<form action="/thanks"><label>Send me the report</label><input type="email" name="email">'
     '<button>Go</button></form>', True),
    ('<form action="/thanks"><label>Receive the full report by email</label>'
     '<input type="email" name="email"><button>Go</button></form>', True),
    ('<form action="/newsletter"><label>Sign up to receive our latest research</label>'
     '<input type="email" name="email"><button>Subscribe</button></form>', False),
    ('<form action="/newsletter"><input type="email" name="email"><button>Sign up</button>'
     '</form>', False),
])
def test_a_form_gates_the_download_only_when_it_names_getting_the_report(form, gate):
    """N-H7: a form is a download gate only when its label, its submit text
    or its nearest heading names getting the report."""
    from cam.services.retrieval import industry
    page = _PAGE.format(form)
    assert bool(industry.doubt_on(page, "https://ferrum-research.example/insights/gso/")) is gate


@pytest.mark.parametrize("href, sale", [
    ("/shop/cart?item=4711", True),
    ("/checkout/?add-to-cart=4711", True),
    ("/basket?product=gso-2026&quantity=1", True),
    ("/cart?sku=GSO-26", True),
    ("/cart", False),
    ("/checkout/start", False),
    ("/cart?ref=nav", False),
    ("/cartography/maps?item=4", False),
    ("/sectors/payments?item=2", False),
])
def test_a_link_that_puts_the_report_in_a_cart_is_a_sale(href, sale):
    """N-H7: a whole path segment "cart", "basket" or "checkout" with an add,
    product, sku, item or quantity parameter is an add-to-cart link, so a
    SALE; a bare one is navigation, and neither a sale nor a doubt."""
    from cam.services.retrieval import industry
    page = _PAGE.format(f'<a href="{href}">Go</a>')
    url = "https://ferrum-research.example/insights/gso/"
    assert bool(industry.paywall_on(page, url)) is sale, href
    assert industry.doubt_on(page, url) is None, href


@pytest.mark.parametrize("a, b", [
    ("http://ferrum-research.example/a.pdf", "https://ferrum-research.example/a.pdf"),
    ("https://ferrum-research.example/a.pdf?utm_source=x&utm_campaign=y",
     "https://ferrum-research.example/a.pdf"),
    ("https://ferrum-research.example/a.pdf?gclid=1&fbclid=2&mc_cid=3&mc_eid=4&_hsenc=5"
     "&_hsmi=6&_ga=7", "https://ferrum-research.example/a.pdf"),
    ("https://ferrum-research.example/d.php?utm_medium=web&id=2", "https://ferrum-research.example"
     "/d.php?id=2"),
])
def test_the_strict_address_reads_one_scheme_and_drops_only_tracking_parameters(a, b):
    """N-H7: http is https to E1, and a campaign's or a click's parameters
    are not part of the file's address."""
    from cam.services.retrieval import industry
    assert industry.strict_address(a) == industry.strict_address(b)


def test_the_strict_address_keeps_every_other_parameter():
    from cam.services.retrieval import industry
    base = "https://ferrum-research.example/d.php"
    assert industry.strict_address(f"{base}?id=1") != industry.strict_address(f"{base}?id=2")
    assert industry.strict_address(f"{base}?ref=shop") != industry.strict_address(base)
    assert industry.strict_address(f"{base}?utm=1") != industry.strict_address(base)


@pytest.mark.parametrize("a, b, same", [
    # INVERTED by round 6's P-O3: the same path on another host of the domain
    # is another file. Read host-collapsed, a public page linking the free
    # summary vouched for the members' host's full report at the same path
    ("https://cdn.ferrum-research.example/files/a.pdf",
     "https://ferrum-research.example/files/a.pdf", False),
    ("https://www.ferrum-research.example/files/a.pdf",
     "http://files.ferrum-research.example/files/a.pdf", False),
    ("https://cdn.ferrum-research.example/files/a.pdf",
     "https://cdn.ferrum-research.example/files/b.pdf", False),
    ("https://metals-insight.example/files/a.pdf",
     "https://ferrum-research.example/files/a.pdf", False),
    # a CDN file linked by its own CDN address, and "www." as the host itself
    ("https://cdn.ferrum-research.example/files/a.pdf",
     "http://cdn.ferrum-research.example/files/a.pdf", True),
    ("https://www.ferrum-research.example/files/a.pdf",
     "https://ferrum-research.example/files/a.pdf", True),
])
def test_a_page_vouches_for_the_exact_file_at_its_own_host_and_path(a, b, same):
    """P-O3: E1 compares the file's host AND path strictly; the page itself
    may be on any host of the publisher's domain."""
    from cam.services.retrieval import industry
    assert (industry.strict_address(a) == industry.strict_address(b)) is same


@pytest.mark.parametrize("url, parents", [
    ("https://f.example/reports/2026/gso.pdf",
     ["https://f.example/reports/2026/", "https://f.example/reports/"]),
    ("https://f.example/a/b/c/gso.pdf?id=1",
     ["https://f.example/a/b/c/", "https://f.example/a/b/"]),
    ("https://f.example/files/gso.pdf", ["https://f.example/files/"]),
    ("https://f.example/gso.pdf", []),
])
def test_the_parent_pages_of_an_address_are_its_directories_never_the_root(url, parents):
    from cam.services.retrieval import industry
    assert industry.parent_pages(url) == parents


# ======================================================== the review's fixes, round 6
#
# A server's directory listing is evidence of nothing (P-O1); a currency amount
# is read market figure first, strong sale next, a doubt otherwise (P-O2, C1);
# "members" is not always an audience (P-C2, C5); a gate form's label is its
# own (P-C3); a sole cache-busting parameter is no part of a report's address
# (P-C4); E1 matches the file's own host and path (P-O3); and what E2 and the
# licensed-copy marker read (P-O5).

def _autoindex(title: str, first_link: tuple[str, str] = ("../", "Parent Directory"),
               *, h1: str | None = None, pre: bool = False) -> str:
    """A page shaped as a server writes its directory index."""
    href, text = first_link
    rows = (f'<a href="{href}">{text}</a>\n<a href="gso-2026.pdf">gso-2026.pdf</a>  2.1M'
            if pre else f'<tr><td><a href="{href}">{text}</a></td></tr><tr><td>'
                        '<a href="gso-2026.pdf">gso-2026.pdf</a></td></tr>')
    listing = f"<pre>{rows}</pre>" if pre else f"<table>{rows}</table>"
    return (f"<html><head><title>{title}</title></head><body><h1>{h1 if h1 is not None else title}"
            f"</h1>{listing}</body></html>")


@pytest.mark.parametrize("page", [
    _autoindex("Index of /files/reports/"),                                   # Apache
    _autoindex("Index of /files/", ("../", "../"), pre=True),                 # nginx
    _autoindex("Directory listing for /files/", ("gso-2026.pdf", "gso-2026.pdf")),  # http.server
    _autoindex("reports.ferrum-research.example - /files/",
               ("/", "[To Parent Directory]"), pre=True),                     # IIS
    _autoindex("Files", ("../", "Parent Directory")),
    _autoindex("Files", ("../", "Up one level"), h1="Files", pre=True),
    _autoindex("Ferrum Research", h1="Index of /wp-content/uploads/2026/03/"),
])
def test_a_servers_directory_listing_is_read_as_one(page):
    """P-O1: a listing a server writes for a folder — a title or heading
    "Index of /", "Directory listing for", a "Parent Directory" link, or an
    index whose first link is "../" — is no page of the publisher's. Read
    as a clean page linking the exact file, it was E1 for every file in a
    listable folder, whatever the file was."""
    from cam.services.retrieval import industry
    assert industry.directory_listing(page), page


@pytest.mark.parametrize("page", [
    _PAGE.format('<p><a href="/reports/2026/">Reports from 2026</a></p>'),
    _PAGE.format('<table><tr><td><a href="/files/gso-2026.pdf">Global Steel Outlook 2026</a>'
                 '</td></tr></table>'),
    _PAGE.format('<p>An index of our reports.</p><p><a href="../">Back to Insights</a></p>'),
    _PAGE.format('<p><a href="/about/parent">Our parent company</a></p>'),
])
def test_a_publishers_own_report_index_is_no_directory_listing(page):
    from cam.services.retrieval import industry
    assert industry.directory_listing(page) is None, page


@pytest.mark.parametrize("wording", [
    # "The iron ore price averaged USD 105 in 2025.", "The copper price hit a
    # record USD 11,000 in May.", "The cost of steel rose 12% to USD 640.",
    # "Freight cost per TEU rose to USD 3,200." and the nickel and coking coal
    # figures with no unit were here: round 8's S1 takes the market-move
    # reading out, and a market's price printed without its unit is a doubt
    # (the ruled residual, `test_no_market_verb_makes_an_amount_clean`)
    "Gold price averaged USD 2,400/oz in 2025.",
    "The 2025 edition: USD 4.9 billion of new capacity.",
    "Billet traded at USD 540 a tonne.",
    "Aluminium is USD 2,500/t; nickel stood at USD 16,000/t.",
    "Spot power cost EUR 85/MWh, and coking coal fell to USD 210/t.",
    # the ruled market figures (N-M3), still no price and now no doubt either
    "prices averaged USD 650/t", "a USD 120 billion market", "USD 600 per tonne",
    "a market worth USD 4.9 billion in 2025", "capex of USD 2.1 bn",
])
def test_a_market_figure_is_neither_a_sale_nor_a_doubt(wording):
    """P-O2 and C1, rule 1, read FIRST: an amount followed by a scale or a
    unit is a market figure. Read after the sold-by forms and beside any
    price word within six words, these walled free reports, and a refresh
    withdrew one filed."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    page = html_page("Global Steel Outlook 2026", "Our outlook is free to download.", wording)
    url = "https://ferrum-research.example/insights/gso/"
    assert industry.paywall_on(page, url) is None, wording
    assert industry.doubt_on(page, url) is None, wording


@pytest.mark.parametrize("wording", [
    "Global Steel Outlook 2026 — USD 4,950. Buy the report.",
    "Buy for USD 4,950.",
    "Get the full report for $499.",
    "Pay USD 4,950 to download.",
    "£1,995 + VAT. Order your copy.",
    "Price is USD 4,950.",
    "Priced at USD 4,950.",
    # "Fees from GBP 900." was here: round 7's Q-C1 walls on a SINGULAR price
    # label only; plural "fees" is a doubt
    # (`test_any_other_currency_amount_is_a_doubt_never_a_wall`)
    "Report price: USD 4,950.",
    "USD 4,950 (excl. VAT)",
    "EUR 1,200 incl. VAT",
    "Add to bag: USD 4,950",
    "Checkout: USD 4,950",
    "USD 4,950 per user",
    "USD 9,900 per seat",
    "USD 4,950 a copy",
    "Licence: EUR 1,200",
])
def test_a_strong_sale_beside_an_amount_is_a_wall(wording):
    """P-O2, rule 2: a price word put to the amount (":", "|", "is", "at",
    "from", "of"), or a sale word within three words of it, is a sale. These
    read as a clean page, so E1, and the sold report was filed."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    assert industry.paywall_on(html_page("Global Steel Outlook 2026", wording)), wording


@pytest.mark.parametrize("wording", [
    "This report costs USD 4,950.",
    "USD 4,950 is the price of the full report.",
    "The figure is USD 95.",
    "Our outlook: USD 4,950.",
    "Steel at USD 640.",
    # round 7, Q-C1: a plural price word is no label
    "Fees from GBP 900.",
])
def test_any_other_currency_amount_is_a_doubt_never_a_wall(wording):
    """P-O2, rule 3: an amount no market unit or verb explains, and no sale
    form puts on sale, holds the report for a reviewer. Round 5's six-word
    price window walled some of these (and filed others): a doubt now,
    never a wall."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    page = html_page("Global Steel Outlook 2026", "Our outlook.", wording)
    url = "https://ferrum-research.example/insights/gso/"
    assert industry.paywall_on(page, url) is None, wording
    assert industry.doubt_on(page, url), wording


@pytest.mark.parametrize("wording", [
    "Log in to your account to download the full report.",
    "Sign in with your Ferrum ID to read the report.",
    "Create an account to download the report.",
    "Register for free to access the report.",
    "Join Ferrum Pro to download.",
    "Exclusive to Ferrum Pro subscribers.",
    "Exclusive to our corporate members.",
    "Members: download the full report below.",
    "Subscribers: access the data annex here.",
    "Subscribers only.",
    "Contact us for pricing.",
    "Request a quote.",
])
def test_a_members_page_in_the_wording_round_5_did_not_know_is_a_doubt_or_a_wall(wording):
    """P-O2, the members' wording: each read as a clean page, so E1, and the
    members' report was filed."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    page = html_page("Global Steel Outlook 2026", "Our outlook.", wording)
    url = "https://ferrum-research.example/insights/gso/"
    assert industry.doubt_on(page, url) or industry.paywall_on(page, url), wording


@pytest.mark.parametrize("line", [
    "This report is free to download for members of the public.",
    "This publication is available free of charge to all member countries.",
    "This publication is available free of charge to all member countries and to the public.",
    "This report is available to members and non-members alike.",
    "This report is available free of charge to non-members.",
    "This report is available to member states and member institutions.",
    "This report is available to all its members and the public.",
])
def test_a_free_line_naming_members_that_are_no_audience_is_no_subscribers_copy(line):
    """P-C2: "members of the public", "member countries" (states, economies,
    governments, institutions), "members and non-members", "non-members" and
    "all (its) members and the public" are no audience. Read as one, a free
    report a clean page links was refused as a subscriber's copy."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] is None, line


@pytest.mark.parametrize("line", [
    "This report is available to members.",
    "This report is free to Ferrum Pro members.",
    "This report is available to members and partners.",
    "This report is free of charge to member firms.",
])
def test_a_free_line_naming_members_as_its_audience_is_still_a_subscribers_copy(line):
    """P-C2's control: members are an audience everywhere else."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == "copy", line


def test_available_to_members_and_the_public_is_no_paywall_and_no_doubt():
    """C5: the chamber's "available to members and the public free of charge"
    sells nothing and restricts nothing. Read as "available to members", the
    free report was refused."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    url = "https://ferrum-research.example/insights/gso/"
    for wording in ("This report is available to members and the public free of charge.",
                    "Available to members and the public."):
        page = html_page("Global Steel Outlook 2026", wording)
        assert industry.paywall_on(page, url) is None, wording
        assert industry.doubt_on(page, url) is None, wording
    for wording, wall in (("Available to our members.", False),
                          ("Available exclusively to members.", True)):
        page = html_page("Global Steel Outlook 2026", wording)
        assert bool(industry.paywall_on(page, url)) is wall, wording
        assert industry.paywall_on(page, url) or industry.doubt_on(page, url), wording


@pytest.mark.parametrize("form, gate", [
    # a footer's email box after the page's own "Download the report"
    ('<h2>Download the report</h2><p><a href="/files/gso-2026.pdf">PDF</a></p><footer><form '
     'action="/newsletter"><input type="email" name="email"><button>Subscribe</button></form>'
     '</footer>', False),
    ('<section><h2>Download the report</h2><p>PDF</p></section><section><form action="/n">'
     '<input type="email" name="email"><button>Sign up</button></form></section>', False),
    # a heading inside the container that holds the form is its label
    ('<section><h2>Download the report</h2><form action="/thanks"><input type="email" '
     'name="email"><button>Submit</button></form></section>', True),
    ('<div><h3>Get the full report</h3><p>Tell us who you are.</p><form action="/thanks">'
     '<input type="email" name="email"><button>Go</button></form></div>', True),
    ('<form action="/thanks"><h3>Download the report</h3><input type="email" name="email">'
     '<button>Go</button></form>', True),
])
def test_a_gate_forms_label_is_its_own(form, gate):
    """P-C3: a form takes its label from its own content or from a heading in
    the container that holds it, never from the last heading of an earlier
    section. Read so, a footer's newsletter box under the page's "Download
    the report" heading was a download gate, and the free report was held."""
    from cam.services.retrieval import industry
    page = _PAGE.format(form)
    assert bool(industry.doubt_on(page, "https://ferrum-research.example/insights/gso/")) is gate


@pytest.mark.parametrize("name", ["v", "ver", "version", "cb", "ts", "t", "_"])
def test_a_sole_cache_busting_parameter_is_no_part_of_a_reports_address(name):
    """P-C4: on an address whose path ends in a report file's extension, a
    SOLE cache-busting parameter is dropped. Kept, the page linking "?v=3"
    vouched for nothing the search listed bare, and the free report was held."""
    from cam.services.retrieval import industry
    base = "https://ferrum-research.example/files/gso-2026.pdf"
    assert industry.strict_address(f"{base}?{name}=3") == industry.strict_address(base)
    assert industry.strict_address(f"{base}?{name}=3&utm_source=x") == \
        industry.strict_address(base)


def test_every_other_parameter_is_kept_with_a_cache_busting_one():
    """P-C4's controls: a parameter that is not alone, or not on a report
    file's address, is kept, so a page linking "?id=1" vouches for "?id=1"."""
    from cam.services.retrieval import industry
    php = "https://ferrum-research.example/download.php"
    assert industry.strict_address(f"{php}?id=1&v=3").endswith("?id=1&v=3")
    assert industry.strict_address(f"{php}?v=3").endswith("?v=3")
    pdf = "https://ferrum-research.example/files/gso-2026.pdf"
    assert industry.strict_address(f"{pdf}?v=3&id=2").endswith("?v=3&id=2")
    assert industry.strict_address(f"{pdf}?id=2") != industry.strict_address(pdf)
    assert industry.strict_address(f"{pdf}?version=2&lang=en") != industry.strict_address(pdf)


@pytest.mark.parametrize("line", [
    "Cover photo: steel mill, Wikimedia Commons. This work is licensed under CC BY-SA 4.0.",
    "Cover image: This work is licensed under CC BY 4.0.",
    "Illustrations: This work is licensed under CC BY-SA 4.0.",
    "Photo credit: This work is licensed under a Creative Commons Attribution licence.",
])
def test_a_line_about_a_photo_an_image_or_a_credit_is_no_e2(line):
    """P-O5: a line about a photo, an image, a picture, an illustration, a
    figure or a credit says nothing of this copy's release. Read as E2, a
    paid report whose cover photo was CC-licensed was filed."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] is None, line


@pytest.mark.parametrize("line", [
    "This report is released under CC BY-NC 4.0 to Ferrum Pro subscribers.",
    "This report is published under CC BY-NC 4.0 for Ferrum Pro members.",
    "This report is distributed under a Creative Commons licence to our clients.",
    "This report is made available under CC BY 4.0 for subscribers of Ferrum Pro.",
    "This report is issued under the Open Government Licence to member firms.",
])
def test_a_named_licence_given_to_an_audience_is_a_subscribers_copy(line):
    """P-O5: "<released | published | distributed | issued | made available>
    under <licence> <to | for> <audience>" ties the copy to its audience: a
    subscriber's marker, refused. Read as E2, it filed the subscriber's copy."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == "copy", line


@pytest.mark.parametrize("line", [
    "This report is released under CC BY 4.0 for members of the public.",
    "This report is published under CC BY 4.0 to all member countries.",
    "This report is licensed under CC BY 4.0.",
])
def test_a_named_licence_to_no_audience_is_still_e2(line):
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == "open", line


@pytest.mark.parametrize("stamp", [
    "Licensee: Gulf Commercial Bank PJSC",
    "Prepared for the sole use of Gulf Commercial Bank PJSC",
    "Prepared for the exclusive use of Gulf Commercial Bank PJSC",
    "Downloaded by j.smith@gulfbank.example on 3 March 2026",
    "Copy no. 0042 issued to Gulf Commercial Bank PJSC",
    # was "Copy number 17, issued to the Treasury desk": round 7's Q-C2 reads
    # the number followed only by "–", ":" or "is", and "issued to" followed
    # by ":" or a capitalised name — the label form, never a sentence
    "Copy number 17 – issued to: the Treasury desk",
    "Issued to: Gulf Commercial Bank PJSC",
    "Licensed copy for Gulf Commercial Bank PJSC",
])
@pytest.mark.parametrize("beside", ["", "This report is licensed under CC BY 4.0.",
                                    "This report is free of charge."])
def test_a_buyers_stamp_is_a_licensed_copy_whatever_stands_beside_it(stamp, beside):
    """P-O5's buyer markers: each names whose copy it is, and refuses it
    whatever open or free line stands beside it. None was a marker, and
    beside a CC line the buyer's copy was filed on E2."""
    from cam.services.retrieval import industry
    # a stamp is a label on a line of its own (round 7, Q-C2), the line
    # beside it on the next; one too long a line to be a stamp is
    # `test_a_licensee_label_on_a_line_too_long_for_a_stamp_holds_an_open_line`
    line = f"{stamp}\n{beside}" if beside else stamp
    assert industry.licence_reading(_first_pages(line))[0] == "copy", line


# ======================================================== the review's fixes, round 7
#
# Ambiguity holds: an amount, a marker or a listing the reader cannot place is
# held for a reviewer, never filed past and never refused. A currency amount
# is read counted-in-a-market's-units first, then a strong sale, then a
# market's move, a zero being nothing, and a doubt otherwise (Q-O1, Q-C1);
# a buyer's stamp is a label, not prose (Q-C2); a wall is read before a
# listing, and a listing is told by its own markers (Q-O2, Q-O3, Q-C3); a
# cache-busting value is a number, a hash or a date (Q-O4); a gate form's
# label is its section's (Q-O5); members' exclusions keep their "only"
# (Q-C4); and a photo credit owns no sentence about the report itself (Q-C5).

_GSO = "https://ferrum-research.example/insights/gso/"


def _amount_page(wording: str, link: str = "Download PDF") -> str:
    """A free report's page printing `wording`, its download link below."""
    return ("<!doctype html><html><head><title>Global Steel Outlook 2026</title></head><body>"
            "<h1>Global Steel Outlook 2026</h1><p>Our Global Steel Outlook 2026 is free to "
            f"download. {wording}</p><p><a href=\"/files/gso-2026.pdf\">{link}</a></p>"
            "</body></html>")


def _reads(page: str) -> str:
    from cam.services.retrieval import industry
    if industry.paywall_on(page, _GSO):
        return "wall"
    return "doubt" if industry.doubt_on(page, _GSO) else "clean"


@pytest.mark.parametrize("wording", [
    "The full report is valued at USD 4,950 per licence.",
    "Introductory price reached USD 4,950 per copy.",
    "Single-site licence: USD 4,950 per site.",
    "Global licence USD 9,900 per site.",
    "Order your copy: USD 4,950 per organisation.",
    "Price: USD 4.95k.",
    "Price: USD 4,950 per site.",
    "Buy the report: USD 4,950 per site.",
    # "USD 4,950 per company, USD 9,900 per institution." was here: round 8's
    # S3 reads who a licence is bought for as no sold-by word, so with no
    # other sale form it is a doubt
    # (`test_who_a_licence_is_bought_for_is_no_sold_by_word`)
])
def test_a_sale_behind_a_per_word_a_scale_or_a_market_verb_is_still_a_wall(wording):
    """Q-O1, the review's O7-1 probes inverted: read as a market's figure
    first, "per <any word>", a "k" and a market verb before the amount hid
    the sale forms round 5 walled — a price label put to the amount, a
    sold-by word beside it — and the selling page was clean, so E1."""
    assert _reads(_amount_page(wording)) == "wall", wording


def test_a_report_price_that_dropped_is_a_doubt_not_a_market_figure():
    """Q-O1: a market verb counts only in a sentence that names no report,
    no offer and no launch. "The report's price dropped" is the report's."""
    page = _amount_page("Launch offer: the report's price dropped to USD 3,960.")
    assert _reads(page) == "doubt"


@pytest.mark.parametrize("wording", [
    "Iron ore: USD 105, coking coal: USD 230.",
    "GDP per capita USD 21,000.",
    "Support our work: donate $25.",
    "Join us at the launch event, tickets from USD 95.",
    "Steel prices: USD 640 (HRC), USD 710 (CRC).",
    "Membership fee: USD 500 per year.",
    "Licence fees from USD 2,000 for mining permits.",
    "A mining licence costs USD 2,000.",
    "Order a print copy for USD 45.",
])
def test_an_ordinary_amount_on_a_free_page_is_a_doubt_never_a_wall(wording):
    """Q-C1, the review's C7-1 probes inverted: a window that ran past its
    sentence into the "Download PDF" link, a plural price word or "costs",
    and a print copy's price each made a free report's page a wall, kept a
    year. Each is an amount the reader cannot place: a doubt, held."""
    assert _reads(_amount_page(wording)) == "doubt", wording


@pytest.mark.parametrize("raw, reads", [
    # the link's "PDF" is another block's, and a link to download sells nothing
    ('<p>Iron ore: USD 105.</p><p><a href="/x.pdf">Download PDF</a></p>', "doubt"),
    ('<p>Iron ore USD 105 <a href="/x.pdf">Download PDF</a></p>', "doubt"),
    # a button is a block of its own
    ('<p><span>Iron ore USD 105</span><button>PDF edition</button></p>', "doubt"),
    # the cells of one table row are one line
    ('<table><tr><td>Single User PDF</td><td>USD 4,950</td></tr></table>', "wall"),
    ('<table><tr><th>Price</th><td>USD 4,950</td></tr></table>', "wall"),
    ('<table><tr><td>Licence</td><td>USD 4,950</td></tr></table>', "wall"),
])
def test_a_window_stays_inside_its_sentence_and_its_block(raw, reads):
    """Q-C1: no window crosses a sentence's end or a block's — a paragraph,
    a heading, a list item, a table row or a button — but a row's cells are
    one line."""
    page = f"<html><head><title>Global Steel Outlook 2026</title></head><body>{raw}</body></html>"
    assert _reads(page) == reads, raw


@pytest.mark.parametrize("wording, reads", [
    ("Global Steel Outlook 2026 — USD 4,950. Buy the report.", "wall"),
    ("USD 4,950. Order your copy today.", "wall"),
    # round 8's S5: the opening verb must be followed by a buyer's object, and
    # "Purchase it here" names none, so the amount is a doubt
    ("USD 4,950. Purchase it here.", "doubt"),
    ("USD 4,950. Purchase the PDF here.", "wall"),
    ("USD 4,950. Add to basket.", "wall"),
    ("USD 4,950. Our team will be in touch.", "doubt"),
    ("USD 4,950. Download PDF.", "doubt"),
])
def test_only_a_next_sentence_that_asks_to_buy_extends_the_window(wording, reads):
    """Q-C1's one exception, forward only: the window runs into the next
    sentence when it begins with buy, order, purchase, checkout or add to a
    cart, basket or bag."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


# "Price: USD 0." was here: round 8's S2 holds a zero a sale form puts on sale
# as a doubt (`test_a_zero_a_sale_form_puts_on_sale_is_a_doubt`)
@pytest.mark.parametrize("wording", ["Your basket: £0.00", "Total EUR 0,00"])
def test_a_zero_amount_is_neither_a_sale_nor_a_doubt(wording):
    """Q-C1, rule 4: an amount of zero no form puts on sale sells nothing.
    Read as a doubt, a shop's "Cart £0.00" on the host's root held every free
    report it links directly."""
    page = _amount_page(wording)
    assert _reads(page) == "clean", wording
    nav = ('<html><body><nav><a href="/cart">Cart £0.00</a></nav><p>Independent research.</p>'
           '</body></html>')
    assert _reads(nav) == "clean"


@pytest.mark.parametrize("wording, reads", [
    ("Order a print copy for USD 45.", "doubt"),
    ("Print edition: USD 45.", "doubt"),
    ("Buy the hardback edition for GBP 60.", "doubt"),
    ("Order the PDF or a print copy for USD 45.", "wall"),
    ("Buy the digital edition for USD 45.", "wall"),
])
def test_a_print_copy_alone_is_a_doubt_never_a_wall(wording, reads):
    """Q-C1: an agency's free PDF beside its priced print copy is the common
    free page; a sale whose own words name only a print copy is a doubt. The
    same words naming a PDF or a digital copy sell it."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("wording", [
    "Revenue of USD 4.95k per member.",
    "USD 4,950 per year.",
    "USD 3 thousand of support.",
    "Rated at USD 40 per unit.",
    "The full report is valued at USD 4,950.",
    "A market worth USD 4,950.",
    # "Rebar sold at USD 600 per ton." was here: round 8's S6 counts tons as
    # a market's unit (`test_a_ton_is_a_markets_unit`)
])
def test_only_a_markets_own_units_and_verbs_make_a_figure_clean(wording):
    """Q-O1: "k", "m", "thousand", "unit(s)", "per <any other word>",
    "valued" and "worth" no longer explain an amount. Each falls through to
    the sale forms, and here to a doubt."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "doubt", wording


@pytest.mark.parametrize("wording, reads", [
    ("Price: USD 4,950.", "wall"),
    ("The report's price is USD 4,950.", "wall"),
    ("Introductory price: USD 3,960.", "wall"),
    ("Single-user price from USD 4,950.", "wall"),
    # round 8's S4: "standard" qualifies a membership's fee as readily as a
    # report's, and is no sale qualifier; the label it heads is a doubt
    ("Our standard fee: USD 950.", "doubt"),
    ("Our special fee: USD 950.", "wall"),
    ("The report price: USD 950.", "wall"),
    ("The cost of the report: USD 950.", "doubt"),
    ("Price | USD 4,950", "wall"),
    ("Steel price: USD 640.", "doubt"),
    ("Iron ore price: USD 105.", "doubt"),
    ("Membership fee: USD 500.", "doubt"),
    ("Licence fee: EUR 1,200.", "doubt"),
    ("Steel prices: USD 640.", "doubt"),
    ("This report costs USD 4,950.", "doubt"),
])
def test_a_price_label_walls_only_as_the_head_of_its_line_cell_or_sentence(wording, reads):
    """Q-C1, rule 2b: a SINGULAR price, cost or fee put to the amount walls
    only when none but a sale's qualifiers stand before it. A label any
    other word qualifies, a plural, and "costs" are doubts."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("wording, reads", [
    ("Single-user licence: USD 4,950.", "wall"),
    ("Enterprise licence USD 9,900.", "wall"),
    ("Licence: USD 4,950.", "wall"),
    ("USD 4,950 per licence.", "wall"),
    ("Mining licence: USD 2,000.", "doubt"),
    ("Licence fees from USD 2,000.", "doubt"),
    ("A mining licence costs USD 2,000.", "doubt"),
])
def test_a_licence_sells_only_when_its_type_is_named_or_it_heads_its_line(wording, reads):
    """Q-C1, rule 2d: a licence is a sale word only when typed (single-user,
    site, enterprise …) or as a bare "Licence" heading its line or cell; "per
    licence" after the amount is what a shop sells by. An untyped licence
    anywhere else is a mining licence as readily as a report's."""
    page = f"<html><body><p>{wording}</p></body></html>"
    assert _reads(page) == reads, wording


@pytest.mark.parametrize("wording, reads", [
    ("Get the full report for $499.", "wall"),
    ("Available for download for USD 99.", "wall"),
    ("Unlock it for USD 99.", "wall"),
    ("Tickets for $95.", "doubt"),
    ("Lunch is served for USD 40 a head.", "doubt"),
])
def test_for_an_amount_sells_only_beside_the_report_or_a_word_that_buys(wording, reads):
    """Q-C1, rule 2c."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("line, kind", [
    ("Last year's edition was downloaded by more than 20,000 readers.", None),
    # round 8's S8: a stamp's words in a looser form than its label are a
    # licence conflict, held for a reviewer — never a licensed copy, and
    # never nothing (`test_a_stamps_words_that_miss_its_label_form_are_a_licence_conflict`)
    ("Licensee: Etisalat; licence type: unified; expiry: 2031.", "conflict"),
    ("Licensee: Etisalat, licence type: unified", "conflict"),
    ("Mining licences issued to: Ma'aden (3), Emirates Global Aluminium (1).", "conflict"),
    ("The terminal operates for the sole use of Vale's Valemax fleet.", "conflict"),
    ("Copy no. 3 of the ministerial brief was issued to the cabinet.", None),
    ("Copy number 17, issued to the Treasury desk", "conflict"),
    ("Downloaded by 4,000 analysts last year.", None),
    ("Downloaded by over 4,000 analysts last year.", None),
    ("The port is for the exclusive use of the national carrier.", None),
])
def test_prose_in_a_stamps_words_is_no_buyers_stamp(line, kind):
    """Q-C2, the review's C7-2 probes inverted: a buyer's stamp is a LABEL
    heading a line and followed by a name. Read anywhere, each of these
    refused a free report as a licensed copy, and the startup sweep
    withdrew an approved one and walled its bytes."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == kind, line


@pytest.mark.parametrize("stamp", [
    "Licensee: Gulf Commercial Bank PJSC",
    "Licensee – Gulf Commercial Bank PJSC, Abu Dhabi, 3 March 2026",
    "Downloaded by: j.smith",
    "Downloaded by jane.smith@gulfbank.example",
    "Downloaded by Jane Smith (Gulf Commercial Bank)",
    "Copy no. 0042 issued to Gulf Commercial Bank PJSC",
    "Copy number 17 is issued to Treasury Desk",
    "Copy no. 9: issued to: the Treasury desk",
    "Issued to: Gulf Commercial Bank PJSC",
    "Licensed copy for Gulf Commercial Bank PJSC",
    "For the exclusive use of the Ministry of Industry",
    "Printed for the sole use of Gulf Commercial Bank PJSC",
    "Supplied for the exclusive use of Gulf Commercial Bank PJSC",
])
def test_a_buyers_stamp_in_its_label_form_is_a_licensed_copy(stamp):
    """Q-C2's controls: each marker in the form a stamp takes still names
    whose copy it is, and refuses it."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(stamp))[0] == "copy", stamp


def test_a_licensee_label_on_a_line_too_long_for_a_stamp_holds_an_open_line():
    """Q-C2: "Licensee:" is a stamp only on a line of twelve words or fewer.
    The round-6 probe's line runs to thirteen, the copy's CC licence beside
    the label: read as no stamp, it was E2 and the buyer's copy was filed.
    A label the reader cannot place beside an open licence is a conflict,
    held — and, by round 8's S8, with no open line beside it too: a looser
    "Licensee:" line is never nothing."""
    from cam.services.retrieval import industry
    line = "Licensee: Gulf Commercial Bank PJSC. This report is licensed under CC BY 4.0."
    assert industry.licence_reading(_first_pages(line))[0] == "conflict"
    long = ("Licensee: the ministry named in the agreement holds the right to publish this "
            "outlook in each market")
    assert industry.licence_reading(_first_pages(long))[0] == "conflict"


def _caddy(path: str, files) -> str:
    """Caddy's browse page: the title is the path, the table's first links
    sort it, and "Go up" points at ".."."""
    rows = "".join(f'<tr><td><a href="./{f}">{f}</a></td><td>2.1 MiB</td></tr>' for f in files)
    return (f"<!DOCTYPE html><html><head><title>{path}</title></head><body><header><h1>"
            f'<a href="/">/</a>{path}</h1></header><main><table><thead><tr><th><a href="?sort='
            'name">Name</a></th><th><a href="?sort=size">Size</a></th></tr></thead><tbody><tr>'
            f'<td><a href=".."><span>Go up</span></a></td><td>-</td></tr>{rows}</tbody></table>'
            "</main></body></html>")


def _go_fileserver(files) -> str:
    """Go's `http.FileServer`: a bare <pre> of links."""
    return "<pre>\n" + "".join(f'<a href="{f}">{f}</a>\n' for f in files) + "</pre>\n"


@pytest.mark.parametrize("page", [
    _caddy("/files/reports/", ["gso-2026.pdf", "client-pack.pdf"]),
    _go_fileserver(["gso-2026.pdf", "client-pack.pdf"]),
    ('<!doctype html><meta name="viewport" content="width=device-width">'
     + _go_fileserver(["gso-2026.pdf"])),
    # a first link up, in a table whose header names the file's columns
    ('<html><head><title>Files</title></head><body><table><tr><th>Name</th><th>Last '
     'modified</th></tr><tr><td><a href="..">..</a></td><td></td></tr><tr><td><a href="gso.pdf"'
     '>gso.pdf</a></td><td>2026-03-02</td></tr></table></body></html>'),
])
def test_a_listing_the_round_6_markers_missed_is_read_as_one(page):
    """Q-O2, the review's O7-2 probes inverted: a title that is a bare path
    (Caddy), a page that is one <pre> of links (Go), and a first link ".."
    or "Go up" under a listing's header: each was E1 for every file it
    listed."""
    from cam.services.retrieval import industry
    assert industry.directory_listing(page), page


@pytest.mark.parametrize("page", [
    _PAGE.format("<p>It includes a directory listing for 400 steel producers.</p>"),
    ('<html><head><title>Global Steel Outlook 2026 — Shop</title></head><body><table><tr><td>'
     '<a href="../">&larr; All reports</a></td></tr><tr><td><h1>Global Steel Outlook 2026</h1>'
     '</td></tr></table></body></html>'),
    _PAGE.format('<table><tr><th>Report</th><th>Year</th></tr><tr><td><a href="..">Back</a>'
                 '</td></tr></table>'),
    _PAGE.format("<pre>Steel output, 2026\n<a href=\"/files/gso-2026.pdf\">PDF</a></pre>"),
    _PAGE.format('<p>Paths such as <code>/files/</code> hold our reports.</p>'),
])
def test_a_listing_marker_counts_only_where_a_server_puts_it(page):
    """Q-O3 and Q-C3: "Directory listing for" only in the title or the first
    heading; a first link up only in a <pre> or a listing's table. Read
    anywhere, a free page saying it "includes a directory listing for 400
    producers" was skipped unread, and a shop's layout table hid its wall."""
    from cam.services.retrieval import industry
    assert industry.directory_listing(page) is None, page


@pytest.mark.parametrize("value, dropped", [
    ("3", True), ("20261030", True), ("1730246400", True), ("2026-10-30", True),
    ("2026-10-30T10:14:00Z", True), ("a1b2c3d4e5", True), ("5F3A9C", True),
    ("summary", False), ("full", False), ("en", False), ("1.2", False), ("abc12", False),
    ("", False),
])
def test_a_sole_cache_busting_parameter_is_dropped_only_with_a_cache_busters_value(value,
                                                                                   dropped):
    """Q-O4, the review's O7-4 probe inverted: "?version=summary" and
    "?version=full" are two files at one path. Dropped as a cache-buster
    whatever its value, the page linking the free summary vouched for the
    full report. Only a number, a hash or a date is a cache-buster's."""
    from cam.services.retrieval import industry
    pdf = "https://ferrum-research.example/files/gso-2026.pdf"
    for name in ("v", "version", "t"):
        same = industry.strict_address(f"{pdf}?{name}={value}") == industry.strict_address(pdf)
        assert same is dropped, (name, value)


_GATE = ('<form action="/dl"><input type="email" name="email" placeholder="Email">'
         '<button>Submit</button></form>')


@pytest.mark.parametrize("form, gate", [
    # the section's heading labels a form wrapped one element or two below it
    (f'<section><h2>Download the full report</h2><div class="form-wrap">{_GATE}</div>'
     '</section>', True),
    (f'<article><h2>Get the report</h2><div><div class="hs-form">{_GATE}</div></div></article>',
     True),
    (f'<div class="card"><h3>Download the report</h3><div class="row">{_GATE}</div></div>', True),
    # no sectioning ancestor before the body: round 8's S10 takes the last
    # heading before the form, so the hero's "Get the report" labels it (this
    # reverses round 7's FILED, in the holding direction)
    (f'<div class="hero"><h2>Get the report</h2></div><div class="hs-form">{_GATE}</div>', True),
    # the footer is the stop
    (f'<h2>Download the report</h2><footer><div>{_GATE}</div></footer>', False),
    (f'<section><h2>Download the report</h2></section><aside><div>{_GATE}</div></aside>', False),
])
def test_a_gate_forms_label_is_its_sections_heading(form, gate):
    """Q-O5, the review's O7-5 probe inverted: read from its immediate
    parent alone, an email gate wrapped in a <div> inside the section headed
    "Download the full report" had no label, so no doubt, and the page was
    E1. Up through its ancestors, stopping after the first sectioning
    element, the section's heading labels it; at the body, the last heading
    before the form does (round 8, S10)."""
    from cam.services.retrieval import industry
    page = _PAGE.format(form)
    assert bool(industry.doubt_on(page, _GSO)) is gate, form


@pytest.mark.parametrize("line", [
    "This report is available free of charge to member institutions only.",
    "This report is free to download for members of the public who hold a Ferrum Pro "
    "subscription.",
    "This report is available to member states that pay the annual levy.",
    "This report is available to non-members with a subscription.",
    "This report is free to members of the public that are subscribed to Ferrum Pro.",
])
def test_a_members_exclusion_narrowed_again_is_a_subscribers_copy(line):
    """Q-C4, the review's O7-6 probes inverted: P-C2's exclusions keep their
    "only", their "who hold a subscription", their "with a membership". Taken
    out whatever followed, these named no audience, and the subscribers'
    copies were filed on E1."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == "copy", line


@pytest.mark.parametrize("wording", [
    "Available exclusively to members and the public sector.",
    "Available to members and the public who subscribe.",
    "Available to members and the public authorities.",
])
def test_members_and_a_narrowed_public_are_still_a_members_wall(wording):
    """Q-C4, the review's O7-6 page cases inverted: C5's "members and the
    public" is no public when "the public" is a sector, a service, an
    authority or a body, or a subscription narrows it. Read as the public,
    each members' page walled nothing."""
    from cam.services.retrieval import industry
    from tests.retrieval_harness import html_page
    assert industry.paywall_on(html_page("Global Steel Outlook 2026", wording), _GSO), wording


@pytest.mark.parametrize("line, kind", [
    ("Cover photo: Reuters. This report is licensed under CC BY 4.0.", "open"),
    ("Photo credit: Getty Images. This publication is licensed under the Open Government "
     "Licence.", "open"),
    ("Cover image: Ferrum. This study is in the public domain.", "open"),
    # "This work" after a credit is still the photo's (P-O5)
    ("Cover photo: steel mill, Wikimedia Commons. This work is licensed under CC BY-SA 4.0.",
     None),
    ("Cover image: This work is licensed under CC BY 4.0.", None),
    # a line that attributes anything else is owned whole
    ("Source: World Bank. This report is licensed under CC BY 4.0.", None),
    ("Cover photo: Reuters. This report is licensed under CC BY 4.0; data: World Bank.", None),
])
def test_a_photo_credit_owns_its_sentences_up_to_one_about_the_document(line, kind):
    """Q-C5, the review's C7-3 probe inverted: on a line that opens with a
    photo's, an image's or the cover's credit, the credit owns the sentences
    up to the first whose subject is this report, publication, document,
    paper or study. Owned whole, "Cover photo: Reuters. This report is
    licensed under CC BY 4.0." gave no E2, and the free report was held."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == kind, line


# ======================================================== the review's fixes, round 8
#
# Every loose match holds (round 8): no market verb makes an amount clean
# (S1); a zero a sale form puts on sale is a doubt (S2); who a licence is
# bought for is no sold-by word (S3); the head-label qualifiers name a
# document's sale only (S4); the forward window needs a buyer's object (S5);
# tons are a market's unit (S6); the Gulf's own currency forms are amounts
# (S7); a stamp's words that miss its label form are a licence conflict (S8);
# members' exclusions keep any restricting word that follows (S9); a form
# straight under the body takes the last heading before it (S10); a year
# names an edition (S11); and three more servers' listing titles (S12).

_OWN_PRICE_MOVES = [
    "Introductory price fell to USD 3,960.",
    "Special price dropped to USD 3,960.",
    "Early-bird price dropped to USD 3,960.",
    "Sale price dropped to USD 3,960.",
    "Member price dropped to USD 3,960.",
    "Our price dropped to USD 3,960 until 31 March. Get the report today.",
    "The annual subscription rose to USD 4,950.",
]


@pytest.mark.parametrize("wording", [
    *_OWN_PRICE_MOVES,
    # the ruled residual: a market's price printed without its unit is held
    "The iron ore price averaged USD 105 in 2025.",
    "The copper price hit a record USD 11,000 in May.",
    "The cost of steel rose 12% to USD 640.",
    "Freight cost per TEU rose to USD 3,200.",
])
def test_no_market_verb_makes_an_amount_clean(wording):
    """S1, the review's R8-O1 probes inverted: read as a market's move, the
    page's OWN price put with a verb before it ("Introductory price fell to
    USD 3,960") was clean, so E1, and the sold report was filed. Only a
    market's units make an amount clean; every other amount is a sale or a
    doubt."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "doubt", wording


@pytest.mark.parametrize("wording", [
    "Gold price averaged USD 2,400/oz in 2025.",
    "The 2025 edition: USD 4.9 billion of new capacity.",
    "Billet traded at USD 540 a tonne.",
    "Hot-rolled coil prices averaged USD 650/t in the third quarter.",
])
def test_a_figure_counted_in_a_markets_units_is_still_clean(wording):
    """S1's control: a unit or a scale after the amount still makes it a
    market's figure, whatever verb stands before it."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "clean", wording


@pytest.mark.parametrize("wording, reads", [
    ("Member price: USD 0.00", "doubt"),
    ("Price: USD 0 (with an annual subscription)", "doubt"),
    ("Subscribers pay USD 0 for this report.", "doubt"),
    ("Price: USD 0.", "doubt"),
    ("Your basket: £0.00", "clean"),
    ("Total EUR 0,00", "clean"),
])
def test_a_zero_a_sale_form_puts_on_sale_is_a_doubt(wording, reads):
    """S2, the review's R8-O2 probes inverted: read before the sale forms, a
    zero cancelled them, and a members' or subscribers' price of nothing
    made the page clean, so E1. A zero no form puts on sale is still
    nothing."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording
    nav = ('<html><body><nav><a href="/cart">Cart £0.00</a></nav><p>Independent research.</p>'
           '</body></html>')
    assert _reads(nav) == "clean"


@pytest.mark.parametrize("wording, reads", [
    ("Mobile ARPU averaged AED 85 per subscriber per month.", "doubt"),
    ("The average compliance cost was USD 4,950 per firm.", "doubt"),
    ("Tower tenancy revenue reached USD 12,000 per site.", "doubt"),
    ("Opex of USD 300 per department, per team and per location.", "doubt"),
    ("Spend averaged USD 900 per company and USD 400 per organisation.", "doubt"),
    # what a shop sells by still walls: the round-5 forms, and a licence
    ("Cinema admissions averaged SAR 55 per seat.", "wall"),
    ("USD 4,950 per user.", "wall"),
    ("USD 4,950 per licence.", "wall"),
    ("USD 4,950 per copy.", "wall"),
    ("Single-site licence: USD 4,950.", "wall"),
    ("Global licence USD 9,900.", "wall"),
])
def test_who_a_licence_is_bought_for_is_no_sold_by_word(wording, reads):
    """S3, the review's R8-C1 probes inverted: "per subscriber", "per firm"
    and "per site" after an amount walled the free telecom, banking and
    infrastructure reports that print a market's figure so, and a refresh
    withdrew one filed. Each is a doubt; "per seat" stays a wall (a ruled
    residual)."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("wording, reads", [
    ("Annual fee: USD 500.", "doubt"),
    ("Standard fee: USD 500 for members.", "doubt"),
    ("Full price: USD 82 (Brent, the 2025 average).", "doubt"),
    ("Member price: USD 3,960.", "doubt"),
    ("Non-member price: USD 4,950.", "doubt"),
    ("Regular price: USD 4,950.", "doubt"),
    ("Site price: USD 4,950.", "doubt"),
    ("Global price: USD 4,950.", "doubt"),
    # a document's own sale's qualifiers still head a wall
    ("Introductory price: USD 3,960.", "wall"),
    ("Single-user price from USD 4,950.", "wall"),
    ("Enterprise price: USD 9,900.", "wall"),
    ("The report's price is USD 4,950.", "wall"),
    # typed licences are walls under the other forms
    ("Single-site licence: USD 4,950.", "wall"),
    ("Global licence USD 9,900.", "wall"),
])
def test_a_price_label_walls_only_under_a_documents_sale_qualifiers(wording, reads):
    """S4, the review's R8-C6 probes inverted: "Annual fee", "Standard fee"
    and "Full price" head a membership's or a market's figure as readily as
    a report's price, and walled free reports. A label they head is a
    doubt."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("wording, reads", [
    ("Iron ore averaged USD 105. Order books at Gulf mills remain full.", "doubt"),
    ("GDP per capita reached USD 4,950. Purchase prices for scrap rose 4%.", "doubt"),
    ("USD 4,950. Purchase it here.", "doubt"),
    ("USD 4,950. Buy the report.", "wall"),
    ("USD 4,950. Order your copy today.", "wall"),
    ("USD 4,950. Purchase the PDF today.", "wall"),
    ("USD 4,950. Checkout online.", "wall"),
    ("USD 4,950. Buy now.", "wall"),
])
def test_the_forward_window_runs_only_into_a_sentence_that_buys_an_object(wording, reads):
    """S5, the review's R8-C2 probes inverted: a next sentence opening on
    "Order books" or "Purchase prices" asks nothing of the reader, and run
    into, it walled the free report. The window runs on only when the
    opening verb is followed by a buyer's object."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("wording", [
    "Cement: USD 60 per ton.",
    "Copper: USD 9,800 per metric ton.",
    "Exports: USD 640 a ton.",
    "Coal: USD 120/short ton; iron ore: USD 105 per long ton.",
    "Rebar sold at USD 600 per ton.",
    "Scrap: USD 380 per tons shipped.",
])
def test_a_ton_is_a_markets_unit(wording):
    """S6, the review's R8-C3 probes inverted: "ton" was no unit, so a
    commodity priced per ton held the free report it stood in front of."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "clean", wording


@pytest.mark.parametrize("amount", [
    "SR 18,500", "18,500 SR", "QR 4,950", "KD 1,500", "1,500 KD", "BD 1,850", "RO 1,900",
    "Dhs 18,500", "DHS 18,500", "JOD 3,500", "MAD 45,000", "4.950 TL", "TL 4.950",
    "TRY 150,000", "RM 21,000", "MYR 21,000", "US$ 4,950", "₺150.000", "150.000 ₺", "4,950 $",
    "18,500 riyals", "1 riyal", "18,500 dirhams", "1,500 dinars", "4,950 dollars",
    "4,500 euros",
])
def test_the_gulfs_own_currency_forms_are_amounts(amount):
    """S7, the review's R8-O6 probes inverted: a price in a currency form no
    reader knew — "SR 18,500", "Dhs 18,500", "4.950 TL", "4,950 $" — was
    no amount at all, and a selling page in it was clean, so E1. Gulf pages
    write prices so. Each is an amount now; with no sale form, a doubt."""
    assert _reads(_amount_page(f"Steel at {amount}.", link="Terms of use")) == "doubt", amount


@pytest.mark.parametrize("wording", [
    "Steel at sr 18,500 and tl 4.950.",
    "Ferrum PRO 2026 brings the outlook to every desk.",
    "The SRO 2026 framework applies.",
    "Scan the QR code on page 3.",
])
def test_a_two_letter_code_is_an_amount_only_in_capitals_beside_a_number(wording):
    """S7's control: the two-letter codes match in upper case only, as a
    code of their own beside a number."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "clean", wording


def test_a_price_in_the_gulfs_own_currency_forms_is_a_sale_by_its_form():
    """S7: an amount the reader now reads is put on sale by its form as any
    other: "Price: SR 18,500 per user" walls."""
    for wording in ("Price: SR 18,500 per user.", "Price: Dhs 18,500 per user.",
                    "Price: 4,950 $ per user."):
        assert _reads(_amount_page(wording, link="Terms of use")) == "wall", wording


@pytest.mark.parametrize("stamp", [
    # a bare bulleted "Licensee: <name>" and "These pages are for the sole
    # use of <name>" moved to the round-9 conflict tests (T3, T2): a key-facts
    # list's licensee and a berth's prose were read as stamps and refused.
    # "* Downloaded by: j.smith", "· For the exclusive use of <bank>" and the
    # rows with a licence id or a seat moved to round 10's conflict test
    # (W7): after a bullet a strict form is loose, and a "Licensee:" row is
    # strict only by an order's, an invoice's, a download's or a copy's field
    "• Licensee: Gulf Commercial Bank PJSC | Order no: 77812",
    "This document is for the exclusive use of Gulf Commercial Bank PJSC.",
    "This report is for the sole and exclusive use of the Ministry of Industry.",
    "Licensee: Gulf Commercial Bank PJSC | Order no: 77812",
    "Licensee: Gulf Commercial Bank PJSC | Invoice 2026-0412",
])
@pytest.mark.parametrize("beside", ["", "This report is licensed under CC BY 4.0."])
def test_a_stamp_in_its_strict_label_form_is_a_licensed_copy(stamp, beside):
    """S8, the review's R8-O3 probes inverted: "is for the exclusive use of
    <name>" and "Licensee: <name> | Order no: 77812", bulleted or not, are
    a buyer's stamp's label forms. Missed, each beside the copy's CC line
    was E2, and the buyer's copy was filed."""
    from cam.services.retrieval import industry
    line = f"{stamp}\n{beside}" if beside else stamp
    assert industry.licence_reading(_first_pages(line))[0] == "copy", line


@pytest.mark.parametrize("line", [
    "Licensee: Gulf Commercial Bank PJSC; single site",
    "Licensee: Gulf Commercial Bank PJSC   Page 3 of 120   © Ferrum Research 2026. All rights "
    "reserved.",
    "Licensee: the ministry named in the agreement holds the right to publish this outlook in "
    "each market",
    "Licensee: Etisalat; licence type: unified; expiry: 2031.",
    "Licensee: Gulf Commercial Bank PJSC | Region: GCC",
    "Copy issued to: Gulf Commercial Bank PJSC",
    "Mining licences issued to: Ma'aden (3), Emirates Global Aluminium (1).",
    "This copy was downloaded by Jane Doe on 2 March 2026.",
    "This PDF was downloaded by jane.doe@gcb.ae on 2 March 2026.",
    "Copy no. 17, issued to Gulf Commercial Bank PJSC",
    "Copy number 17 was issued to the Treasury desk",
    "The terminal operates for the sole use of Vale's Valemax fleet.",
    # a line that continues a sentence the line before it did not end
    "The new terminal at Ras Al Khair is reserved\nfor the exclusive use of Ma'aden's phosphate "
    "exports.",
    "Last year's edition was\ndownloaded by Gulf banks more than 20,000 times.",
    "The register is kept by the regulator, and the\nlicensee: Etisalat holds it",
])
@pytest.mark.parametrize("beside", ["", "This report is licensed under CC BY 4.0."])
def test_a_stamps_words_that_miss_its_label_form_are_a_licence_conflict(line, beside):
    """S8, the review's R8-O3 and R8-C5 probes inverted: a stamp's words in
    any looser form are a licence CONFLICT, held for a reviewer, never
    nothing and never E2. Read as nothing, "Copy issued to: <bank>" and
    "This copy was downloaded by Jane Doe" beside a CC line filed the
    buyer's copy; read as a stamp at a wrapped line's start, "for the
    exclusive use of Ma'aden's phosphate exports" refused a free report."""
    from cam.services.retrieval import industry
    text = f"{line}\n{beside}" if beside else line
    assert industry.licence_reading(_first_pages(text))[0] == "conflict", text


@pytest.mark.parametrize("line", [
    "Last year's edition was downloaded by more than 20,000 readers.",
    "Downloaded by 4,000 analysts last year.",
    "Downloaded by over 4,000 analysts last year.",
    "The data were downloaded by more than 300 banks.",
    "Copy no. 3 of the ministerial brief was issued to the cabinet.",
    "The port is for the exclusive use of the national carrier.",
])
def test_a_stamps_words_with_no_name_after_them_are_still_nothing(line):
    """S8's control: a number or a quantity word after "downloaded by", a
    copy number far from "issued to", and a sole use of no capitalised name
    are prose."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] is None, line


@pytest.mark.parametrize("line", [
    "This report is available free of charge to member institutions which subscribe to "
    "Ferrum Pro.",
    "This report is available free of charge to member institutions, only.",
    "This report is available free of charge to member institutions alone.",
    "This report is available free of charge to member institutions exclusively.",
    "This report is available free of charge to member countries solely.",
    "This report is free to download for members of the public holding a Ferrum Pro account.",
    "This report is free to download for members of the public who are logged in.",
    "This report is free to download for members of the public, registered with Ferrum.",
    "This report is free to download for members of the public subscribing to Ferrum Pro.",
])
def test_a_members_exclusion_only_round_8s_restricting_words_narrow_is_a_licence_conflict(line):
    """S9, the review's R8-O4 probes inverted, and T1 (round 9): P-C2's
    exclusions keep their audience when a restricting word follows in the
    same clause — a comma ends nothing here. Narrowed in words round 7 did
    not list ("which subscribe", ", only", "alone", "exclusively"), the
    members' copies were filed on E1. Each was a subscriber's copy in round
    8, REFUSED, and the startup sweep withdrew a reviewer's approved report
    for such words and walled its bytes; a narrowing only round 8's words
    make is a licence conflict now, held for a reviewer."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == "conflict", line


@pytest.mark.parametrize("line", [
    "This report is free to download for members of the public only.",
    "This report is free to download for members of the public alone.",
    "This report is available to members of the public exclusively.",
])
def test_members_of_the_public_only_are_still_everyone(line):
    """S9's one exception, the review's R8-C4 probe inverted: the public
    alone is everyone. Read as narrowed, "for members of the public only"
    refused a free report as a subscriber's copy."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] is None, line


@pytest.mark.parametrize("wording", [
    "Available exclusively to members and the public with a Ferrum Pro subscription.",
    "Available to members and the public who are Ferrum Pro subscribers.",
    "Available to members and the public, subscribed to Ferrum Pro.",
])
def test_members_and_a_public_only_round_8s_words_narrow_are_a_doubt_never_a_wall(wording):
    """S9, the review's R8-O4 page probes inverted, and T1 (round 9): C5's
    "members and the public" follows the same restricting rule. Read as the
    public, each members' page walled nothing, and the report it linked was
    filed. A members' wall in round 8, it refused free reports and withdrew
    one filed; narrowed by none of round 7's words, it is a doubt now."""
    from tests.retrieval_harness import html_page
    assert _reads(html_page("Global Steel Outlook 2026", wording)) == "doubt", wording


@pytest.mark.parametrize("form, gate", [
    (f'<div class="hero"><h2>Get the report</h2></div><div class="hs-form">{_GATE}</div>', True),
    (f'<h2>Get the full report</h2>{_GATE}', True),
    (f'<h2>Download the report</h2><p>Tell us who you are.</p><div>{_GATE}</div>', True),
    # the footer is still the stop, and a section's own heading is read first
    (f'<h2>Download the report</h2><footer><div>{_GATE}</div></footer>', False),
    (f'<h2>Download the report</h2><section><h3>Our newsletter</h3>{_GATE}</section>', False),
    (f'<h2>Our newsletter</h2>{_GATE.replace("Submit", "Subscribe")}', False),
])
def test_a_form_straight_under_the_body_takes_the_last_heading_before_it(form, gate):
    """S10, the review's R8-O5 probe inverted: never reading the body's
    headings, an email gate directly under <body> below "Get the full
    report" had no label, no doubt, and the page was E1."""
    from cam.services.retrieval import industry
    page = _PAGE.format(form)
    assert bool(industry.doubt_on(page, _GSO)) is gate, form


@pytest.mark.parametrize("value, dropped", [
    ("2025", False), ("2026", False), ("1900", False), ("2100", False),
    ("1899", True), ("2101", True), ("20261030", True), ("1730246400", True), ("3", True),
])
def test_a_year_valued_cache_busting_parameter_names_an_edition(value, dropped):
    """S11, the review's R8-O7 probe inverted: "?version=2025" and
    "?version=2026" are two editions at one path. Dropped as a cache-buster,
    the page linking last year's vouched for this year's other bytes."""
    from cam.services.retrieval import industry
    pdf = "https://ferrum-research.example/files/gso-2026.pdf"
    for name in ("v", "version", "t"):
        same = industry.strict_address(f"{pdf}?{name}={value}") == industry.strict_address(pdf)
        assert same is dropped, (name, value)


_LISTED = ["global-steel-outlook-2026.pdf", "client-pack-gcb.pdf"]


@pytest.mark.parametrize("page", [
    # Jetty
    ('<html><head><title>Directory: /files/</title></head><body><h1 class="title">Directory: '
     '/files/</h1><table class="listing"><thead><tr><th class="name"><a href="?C=N&O=D">Name</a>'
     '</th><th class="lastmodified"><a href="?C=M&O=A">Last Modified</a></th></tr></thead><tbody>'
     + "".join(f'<tr><td class="name"><a href="/files/{f}">{f}</a></td><td>2026</td></tr>'
               for f in _LISTED) + "</tbody></table></body></html>"),
    ('<html><head><title>Directory: /</title></head><body><h1 class="title">Directory: /</h1>'
     '<table class="listing"><tbody>'
     + "".join(f'<tr><td class="name"><a href="/{f}">{f}</a></td></tr>' for f in _LISTED)
     + "</tbody></table></body></html>"),
    # Express serve-index
    ("<!DOCTYPE html><html><head><meta charset='utf-8'><title>listing directory /files/</title>"
     '</head><body class="directory"><div id="wrapper"><h1><a href="/">~</a> / <a href="/files/">'
     'files</a> / </h1><ul id="files"><li><a href="/" class="icon icon-directory" title="..">'
     '<span class="name">..</span></a></li>'
     + "".join(f'<li><a href="/files/{f}" class="icon" title="{f}"><span class="name">{f}</span>'
               "</a></li>" for f in _LISTED) + "</ul></div></body></html>"),
    # IIS, at the root: no parent link
    ("<html><head><title>files.ferrum-research.example - /</title></head><body><H1>"
     "files.ferrum-research.example - /</H1><hr>\n\n<pre>"
     + "".join(f'  3/2/2026 10:14 AM      2100000 <A HREF="/{f}">{f}</A><br>' for f in _LISTED)
     + "</pre><hr></body></html>"),
    ("<html><head><title>ferrum-research.example - /files/reports/</title></head><body><p>"
     + "".join(f'<a href="/files/reports/{f}">{f}</a><br>' for f in _LISTED)
     + "</p></body></html>"),
])
def test_three_more_servers_listing_titles_are_listings(page):
    """S12, the review's R8-O8 probes inverted: Jetty's "Directory: /…",
    Express serve-index's "listing directory /…" and an IIS root's
    "<host> - /…" showed none of the markers, and each listing was E1 for
    every file in its folder."""
    from cam.services.retrieval import industry
    assert industry.directory_listing(page), page


@pytest.mark.parametrize("title", [
    "Global Steel Outlook 2026 - Ferrum Research",
    "Directory of steel producers 2026",
    "Ferrum Research - Insights",
    "Steel - the 2026 outlook",
])
def test_a_title_that_only_looks_like_a_listing_is_none(title):
    """S12's control: a publisher's own page titles are no listing's."""
    from cam.services.retrieval import industry
    page = (f"<html><head><title>{title}</title></head><body><h1>{title}</h1><p><a href="
            '"/files/gso-2026.pdf">Global Steel Outlook 2026 (PDF)</a></p></body></html>')
    assert industry.directory_listing(page) is None, title


# ======================================================== the review's fixes, round 9
#
# A reading new in round 8 that matches on loose wording holds and never
# refuses (round 9): a restricting word only round 8 reads narrows P-C2's
# exclusions into a licence conflict and C5's "members and the public" into
# a doubt; a relative clause narrows only with a restricting word, a negated
# one restricts nothing, and the public alone is everyone in every phrasing
# (T1); "is for the exclusive use of" is a stamp only with the document as
# its subject (T2); a bulleted bare "Licensee:" is loose (T3); the plain
# words of a sale are a doubt (T4); more of a stamp's words are a conflict
# (T5); more narrowing words (T6); a zero is clean only in shop furniture
# (T7); more currency forms (T8); ordinary words are no amounts (T9); more
# of a market's units (T10); three more listings (T11).

_CC_LINE = "This report is licensed under CC BY 4.0."


@pytest.mark.parametrize("line", [
    # a relative clause with no restricting word narrows nothing
    "This report is available free of charge to all member countries, which use it to plan "
    "their budgets.",
    "This report is available free of charge to member states that request it.",
    "This publication is available free of charge to members of the public who wish to obtain "
    "a copy.",
    "This report is free to download for members of the public, who may reproduce it with "
    "attribution.",
    "This report is available free of charge to members and non-members alike, which reflects "
    "our mandate.",
    # a list is not a clause: "registered" before a noun no audience is named by
    "This report is free for members of the public, registered charities and schools.",
    # a negated restricting word restricts nothing
    "This report is free to download for members of the public, with no login required.",
    "This report is available free of charge to member institutions, registered or not.",
    "This report is available free of charge to member countries without registration.",
    "This report is free to members of the public, who may download it whether or not they "
    "subscribe.",
    # the public alone is everyone, in every phrasing
    "This report is available free of charge to member countries and the general public only.",
    "This report is available free of charge to all members and the public only.",
])
def test_a_members_exclusion_stands_unless_a_restricting_word_narrows_it(line):
    """T1, the review's R9-C1 probes inverted: read as narrowing whatever
    verb followed, "which", "who" or "that" turned an intergovernmental
    body's and a ministry's own release line into a subscriber's line, and
    the free report a clean page links was REFUSED as a licensed copy. A
    relative clause narrows only with a subscription, payment, licence,
    login, registration or membership word in it, a negated one ("with no
    login required", "registered or not") restricts nothing, and the public
    followed by "only" is everyone."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] is None, line


@pytest.mark.parametrize("line", [
    # T6: the narrowing words round 8 did not list
    "This report is available free of charge to member institutions in good standing.",
    "This report is available free of charge to member institutions upon payment of the "
    "annual fee.",
    "This report is available free of charge to member institutions: Ferrum Pro subscribers.",
    "This report is available free of charge to member institutions under their Ferrum Pro "
    "licence.",
    "This report is available free of charge to member institutions paying the annual levy.",
    "This report is available free of charge to member institutions — Ferrum Pro subscribers.",
    # a relative clause that carries a restricting word
    "This report is available free of charge to member countries, which pay an annual "
    "membership fee.",
    "This report is free to download for members of the public who are registered Ferrum Pro "
    "users.",
    "This report is available free of charge to member institutions that keep a Ferrum Pro "
    "account.",
])
def test_a_members_exclusion_narrowed_in_words_round_7_did_not_read_is_a_licence_conflict(line):
    """T1 and T6, the review's R9-O4 probes inverted: narrowed "in good
    standing", "upon payment of the annual fee", by subscribers after a
    colon or "under their Ferrum Pro licence", the members' copy named no
    audience, and E1 filed it. Each is a licence conflict, held for a
    reviewer: never a subscriber's copy, which a refresh would withdraw."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == "conflict", line


@pytest.mark.parametrize("wording", [
    "Available to members and the public, who can download it below.",
    "Available to members and the public only.",
    "Available to members and the public with no login required.",
    "Available to members and the public, registered or not.",
])
def test_members_and_the_public_no_restricting_word_narrows_are_the_public(wording):
    """T1, the review's R9-C1 page probes inverted: read as narrowed by a
    relative clause with no restricting word, by "only" after "the public",
    or by a negated login or registration, "Available to members" was a
    wall: the free report was REFUSED, and a refresh withdrew it filed."""
    from tests.retrieval_harness import html_page
    assert _reads(html_page("Global Steel Outlook 2026", wording)) == "clean", wording


@pytest.mark.parametrize("line", [
    "The Jebel Ali terminal is for the exclusive use of DP World's container fleet.",
    "The East-West pipeline is for the exclusive use of Saudi Aramco.",
    "Both berths are for the exclusive use of Qatar Petroleum.",
    "The land bank is for the exclusive use of the Ministry of Housing.",
    "The new rail spur, which is for the exclusive use of Ma'aden, opened in 2025.",
    # "These pages are for the sole use of <bank>" was here: W4 (round 10)
    # reads "pages" as the document itself again, a licensed copy
    # (`test_the_document_with_its_adjective_or_plural_for_a_named_users_use_is_a_licensed_copy`)
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_is_for_the_exclusive_use_of_said_of_anything_but_the_document_is_a_conflict(line, beside):
    """T2, the review's R9-C2 probes inverted: "is for the exclusive use of"
    a capitalised name was a strict stamp wherever it stood, so an industry
    report's prose about a terminal, a pipeline or a berth REFUSED it, and
    the startup sweep withdrew an approved one and walled its bytes. Said
    of anything but the document itself, it is the loose form, a conflict."""
    from cam.services.retrieval import industry
    text = f"{line}\n{beside}" if beside else line
    assert industry.licence_reading(_first_pages(text))[0] == "conflict", text


@pytest.mark.parametrize("stamp", [
    "This document is for the exclusive use of Gulf Commercial Bank PJSC.",
    "This copy is for the sole use of Gulf Commercial Bank PJSC.",
    "Your PDF is for the exclusive use of Gulf Commercial Bank PJSC.",
    "The report is for the sole and exclusive use of the Ministry of Industry.",
    "This file is for the exclusive use of Jane Doe.",
])
def test_the_document_said_to_be_for_the_exclusive_use_of_a_name_is_still_a_licensed_copy(stamp):
    """T2's control: with the document itself as its subject, "is for the
    exclusive use of <name>" names whose copy it is, and refuses it (R8-O3)."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(f"{stamp}\n{_CC_LINE}"))[0] == "copy", stamp


@pytest.mark.parametrize("lines", [
    "Key facts:\n· Licensee: Ooredoo Qatar\n· Spectrum: 3.5 GHz",
    "Licences awarded in 2025:\n- Licensee: Ma'aden\n- Licensee: Manara Minerals",
    "* Licensee: Etisalat",
    # moved from the strict forms
    "• Licensee: Gulf Commercial Bank PJSC",
    "- Licensee: Gulf Commercial Bank PJSC",
    "• Licensee – Gulf Commercial Bank PJSC",
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_a_bare_licensee_line_after_a_bullet_is_a_licence_conflict(lines, beside):
    """T3, the review's R9-C6 probes inverted: a bullet made a key-facts
    list's "· Licensee: Ooredoo Qatar" a buyer's stamp, and the free
    telecom report was REFUSED. A bare bulleted "Licensee: <name>", with no
    stamp field after it, is a conflict; a bullet still starts the line for
    every other strict form."""
    from cam.services.retrieval import industry
    text = f"{lines}\n{beside}" if beside else lines
    assert industry.licence_reading(_first_pages(text))[0] == "conflict", text


@pytest.mark.parametrize("wording", [
    "Buy the report",
    "Buy the PDF.",
    "Buy a copy.",
    "Buy your copy.",
    "Order the report.",
    "Order your copy of the Global Steel Outlook 2026 today.",
    "Order a copy.",
    "Order the e-book.",
    # "Order a print copy." was here: W5 (round 10) reads a print copy as no
    # doubt, since selling paper ties no PDF to a sale
    # (`test_t4s_words_for_a_print_copy_or_a_free_one_are_no_doubt`)
    "Purchase the PDF.",
    "Purchase a copy.",
    "Buy the full edition.",
    "To purchase a copy, contact sales@ferrum-research.example.",
    "To order the report, write to us.",
    "Contact us to buy the report.",
    "Contact sales to obtain the study.",
    "Contact our sales team to order it.",
    "Become a subscriber to access the full report.",
    "Become a client to read it.",
    "Become a customer to download the PDF.",
    "Sign up to download the report.",
    "Sign up to read the full study.",
    "Full report available to Ferrum Pro members.",
    "The full study is available only to our clients.",
    "Report available to registered customers.",
])
def test_the_plain_words_of_a_sale_are_a_doubt(wording):
    """T4, the review's R9-O1 probes inverted: with no amount on the page,
    "Buy the report", "Order your copy", "Contact us to buy the report",
    "Become a subscriber to access the full report" and their kin were no
    wall and no doubt, and the selling page was E1 for the report it
    links. Each is a doubt, held for a reviewer."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "doubt", wording


@pytest.mark.parametrize("wording", [
    "Buy the full report today.",
    "Buy this report.",
    "Buy report",
    "Order the full study now.",
    "Become a member to access the report.",
])
def test_the_wall_forms_of_a_sale_still_wall(wording):
    """T4's control: the wall forms are unchanged."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "wall", wording


@pytest.mark.parametrize("line", [
    "This copy was purchased by Gulf Commercial Bank PJSC on 2 March 2026.",
    "Purchased by jane.doe@gcb.ae on 2 March 2026",
    "Bought by Gulf Commercial Bank PJSC",
    # "Licensed by <bank> for internal use" was here: W6 (round 10) takes
    # "licensed by" out of T5, since "operators licensed by CITRA" and a
    # report "licensed by" its publisher under CC BY are prose
    # (`test_t5s_and_t6s_words_in_a_free_reports_prose_are_nothing`)
    "Downloaded on 2 March 2026 by Jane Doe (Gulf Commercial Bank PJSC)",
    "Downloaded on 2026-03-02 by j.smith",
    "Licensed user: Jane Doe, Gulf Commercial Bank PJSC",
    "Licensed users: 5",
    "Prepared for: Gulf Commercial Bank PJSC",
    "Prepared exclusively for: Gulf Commercial Bank PJSC",
    "Prepared specially for: the Treasury desk",
    "Licencee: Gulf Commercial Bank PJSC",
    "This copy issued to Gulf Commercial Bank PJSC.",
    "Copy is issued to the Treasury desk",
    "This report was bought by Gulf Commercial Bank PJSC.",
    "This document was downloaded by the Treasury desk.",
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_more_of_a_buyers_stamps_words_are_a_licence_conflict(line, beside):
    """T5, the review's R9-O3 probes inverted: a buyer's stamp in words no
    form read — "This copy was purchased by", "Downloaded on <date> by",
    "Licensed user:", "Prepared for:", "Licencee:", "This copy issued to" —
    was nothing, and beside the copy's CC line it was E2: the buyer's copy
    was filed. Each is a conflict, held."""
    from cam.services.retrieval import industry
    text = f"{line}\n{beside}" if beside else line
    assert industry.licence_reading(_first_pages(text))[0] == "conflict", text


@pytest.mark.parametrize("line", [
    "Last year's edition was downloaded by more than 20,000 readers.",
    "Steel purchased by automakers rose 4% in 2025.",
    "The bonds were bought by local banks.",
    "Banks licensed by the central bank must report quarterly.",
])
def test_a_purchase_or_a_download_said_of_no_copy_is_still_nothing(line):
    """T5's control: "purchased by", "bought by" and "licensed by" followed
    by no capitalised name, and an edition downloaded by readers, are
    prose."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] is None, line


@pytest.mark.parametrize("wording, reads", [
    ("Member price USD 0", "doubt"),
    ("Price for members USD 0", "doubt"),
    ("Subscriber price — USD 0.00", "doubt"),
    ("USD 0 for subscribers", "doubt"),
    ("Members USD 0 | Non-members on request", "doubt"),
    ("Basket total: USD 0.00 at the member price", "doubt"),
    # shop furniture stays nothing
    ("Your basket: £0.00", "clean"),
    ("Total EUR 0,00", "clean"),
    ("Subtotal: USD 0.00", "clean"),
])
def test_a_zero_is_clean_only_in_shop_furniture(wording, reads):
    """T7, the review's R9-O7 probes inverted: a zero no sale form listed
    put on sale — "Member price USD 0", "USD 0 for subscribers" — was
    nothing, and the members' page was clean. A zero is nothing only on a
    line naming a basket, a cart, a bag, a total or a checkout and no price,
    member or subscriber; every other zero is a doubt."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording
    nav = ('<html><body><nav><a href="/cart">Cart £0.00</a></nav><p>Independent research.</p>'
           '</body></html>')
    assert _reads(nav) == "clean"


@pytest.mark.parametrize("amount", [
    "SEK 49,500", "49,500 SEK", "NOK 49,500", "DKK 35,000", "PLN 19,000", "CZK 120,000",
    "HUF 1,900,000", "RON 23,000", "KRW 6,500,000", "RMB 35,000", "IDR 75,000,000",
    "NGN 2,500,000", "THB 150,000", "VND 120,000,000", "ILS 18,000", "NIS 18,000",
    "MXN 85,000", "COP 19,000,000", "CLP 4,500,000", "ARS 4,500,000", "TWD 150,000",
    "RUB 450,000", "KZT 2,300,000", "PKR 1,400,000", "BDT 550,000", "LKR 1,500,000",
    "NPR 650,000", "KES 650,000",
    "₩6,500,000", "6,500,000 ₩", "₦2,500,000", "₱280,000", "฿150,000", "₫120,000,000",
    "₪18,000", "₽450,000", "₸2,300,000", "₨1,400,000", "﷼18,500", "18,500 ﷼", "円750,000",
    "750,000円", "元35,000", "35,000元",
    "Rs. 1,25,000", "Rs 1,25,000", "Rp 75.000.000", "Rp75.000.000",
    "19.000 zł", "120.000 Kč", "49.500 kr", "49.500 kr.", "23.000 lei",
    "18,500 ريال", "ريال 18,500", "١٨٬٥٠٠ ريال", "18,500 ر.س", "18,500 د.إ", "18,500 درهم",
    "3,500 دينار",
    "Dhs. 18,500",
])
def test_more_currency_forms_are_amounts(amount):
    """T8, the review's R9-O2 probes inverted: India's "Rs.", "Dhs." with
    its stop, an Arabic price, and the codes and signs of the Nordics,
    Poland, Korea, China and the rest of the IMF list were no amount, and a
    selling page priced in them was clean, so E1. Each is an amount now;
    with no sale form, a doubt."""
    assert _reads(_amount_page(f"Steel at {amount}.", link="Terms of use")) == "doubt", amount


@pytest.mark.parametrize("amount", ["JD 3,500", "LE 95,000", "Tk 55,000", "55,000 Ft",
                                    "Fr. 4,950", "SFr. 4,950"])
def test_a_currency_form_too_common_a_word_to_read_is_still_no_amount(amount):
    """T8's ruled residual: "JD", "LE", "Tk", "Ft", "Fr." and "SFr." are each
    a common word, initials or a title, and are not read. A price in them
    stays unseen."""
    assert _reads(_amount_page(f"Steel at {amount}.", link="Terms of use")) == "clean", amount


@pytest.mark.parametrize("wording", [
    "The new refinery produces Euro 5 diesel for export.",
    "New trucks must meet Euro 6 emission standards from 2027.",
    "Euro 2024 drew record crowds to the region's hotels.",
    "Ferrum Research, Str. Victoriei 12, Bucharest, RO 010101.",
    "Try 14 days of Ferrum Pro free.",
    "try 3 months of Ferrum Pro free.",
    # "Exit SR 12" and "The KD 99 survey" moved to Y1's doubt test: a Gulf
    # code before a small number is a doubt with no sale form (round 11);
    # "Flight QR 2025" moved to G1's plain-price test: a code before a year
    # is an amount (round 12)
])
def test_an_ordinary_word_before_a_small_number_a_year_or_a_long_one_is_no_amount(wording):
    """T9, the review's R9-C4 probes inverted: a named currency or a
    two-letter code before any number read as an amount, so "Euro 5
    diesel", "Euro 2024", the postcode "RO 010101" and "Try 14 days" held
    the free report. Before one or two digits, a year or five digits or
    more with no separator, they read no amount; "TRY", "MAD", "JOD" and
    "MYR" read in capitals only."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "clean", wording


@pytest.mark.parametrize("amount", [
    "USD 1995", "$2000", "€2024", "RM 204", "304 SR", "SR 12,500", "SR 12.5", "12 SR",
    "euro 120", "2025 euros", "RO 1,900", "TRY 150,000", "MAD 45", "JOD 12",
])
def test_an_amount_beside_an_ordinary_word_is_still_an_amount(amount):
    """T9's control: after the number the words read as before; an ISO code
    and a sign read before any number; a decimal, a separator or three or
    four digits that are no year still make an amount."""
    assert _reads(_amount_page(f"Steel at {amount}.", link="Terms of use")) == "doubt", amount


@pytest.mark.parametrize("wording", [
    "Dubai residential prices rose to AED 1,450 per sq ft.",
    "Rent averaged AED 120 per sq. ft. in 2025.",
    "Rent averaged AED 120 per sq ft",
    "Riyadh office rents rose to SAR 1,200 per square metre.",
    "Office rents rose to AED 1,450 per square metre",
    "Land sold at USD 95 per square foot.",
    "Retail space let at USD 1,200 per square meter.",
    "Warehouses let at SAR 300 per sqm.",
    "Warehouses let at SAR 300/m².",
    "Warehouses let at SAR 300 per m².",
    "Iron ore averaged USD 105/dmt in 2025.",
    "Iron ore averaged USD 98 per wmt.",
    "Iron ore averaged USD 105 per dry metric tonne.",
    "Gold averaged USD 2,400/troy oz.",
    "Gold averaged USD 2,400 per troy ounce.",
    "Diesel averaged USD 0.62 per liter.",
    "Hotel ADR reached AED 650 per room night",
    "RevPAR stood at AED 480 per available room",
    "Rooms averaged AED 650 per night.",
    "Container rates hit USD 4,950 per 40ft box",
    "Container rates hit USD 2,600 per 20ft box.",
    "Freight averaged USD 3,200 per FEU.",
    "Freight averaged USD 1,800/FEU.",
    "Output reached USD 4,950 per capita.",
    "Earnings reached SAR 2.10 per share.",
    "The budget allots INR 48 lakh crore.",
    "Capex reached INR 2,000 crore.",
    "Investment reached EUR 4,9 Mrd.",
    "The global steel market reached $1.2T in 2025.",
    "Deals worth $4.9B closed.",
    "Capex of USD 450M was approved.",
    "Capex of USD 4.9bn was approved.",
    "Capex of USD 3 mn was approved.",
])
def test_more_of_a_markets_units_make_a_figure_clean(wording):
    """T10, the review's R9-C3 probes inverted, and round 8's S1 examples:
    a market's figure counted in a unit rule 1 did not list — Dubai's "per
    sq ft", iron ore's "/dmt", gold's "/troy oz", a hotel's "per room
    night", a box's "per 40ft box", "lakh crore", "$1.2T" — was a doubt,
    and held the free report it stood in front of."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "clean", wording


@pytest.mark.parametrize("wording", [
    "Plots sold at INR 5 lakh.",
    "Subscriptions from USD 450K.",
    "Subscriptions from USD 450k a year.",
    "Rooms from AED 650 per room.",
    "GDP per capita reached USD 4,950.",
])
def test_a_figure_in_a_unit_still_unlisted_is_still_a_doubt(wording):
    """T10's control: "lakh" alone and "K" can count a report's or a small
    price as readily as a market's, and are not added; a unit before the
    amount counts nothing."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "doubt", wording


_SHARED = ["global-steel-outlook-2026.pdf", "client-pack-gcb.pdf"]


@pytest.mark.parametrize("page", [
    # Nextcloud's public share
    ("<html><head><title>reports - Ferrum Cloud</title></head><body><header><h1>reports</h1>"
     '</header><table id="filestable"><thead><tr><th>Name</th><th>Size</th><th>Modified</th>'
     "</tr></thead><tbody>"
     + "".join(f'<tr><td><a href="/s/x/download?path=%2F&files={f}">{f}</a></td><td>2 MB</td>'
               "</tr>" for f in _SHARED) + "</tbody></table></body></html>"),
    # ownCloud's, the same markup and its share token
    ('<html><head><title>ownCloud</title></head><body><input type="hidden" name="sharingToken" '
     'value="aBc"><div id="app-content"><ul>'
     + "".join(f'<li><a href="/index.php/s/aBc/download?files={f}">{f}</a></li>' for f in _SHARED)
     + "</ul></div></body></html>"),
    # an S3-style index with no leading slash
    ("<html><head><title>Index of bucket 'ferrum-reports'</title></head><body><h1>Index of "
     "bucket 'ferrum-reports'</h1><table><tr><th>Name</th><th>Last modified</th><th>Size</th>"
     "</tr>" + "".join(f'<tr><td><a href="{f}">{f}</a></td><td>2026</td><td>2M</td></tr>'
                       for f in _SHARED) + "</table></body></html>"),
    ("<html><head><title>Index of ferrum-reports/</title></head><body><ul>"
     + "".join(f'<li><a href="{f}">{f}</a></li>' for f in _SHARED) + "</ul></body></html>"),
    # S3's own listing
    ('<?xml version="1.0" encoding="UTF-8"?><ListBucketResult xmlns="http://s3.amazonaws.com/'
     'doc/2006-03-01/"><Name>ferrum-reports</Name>'
     + "".join(f"<Contents><Key>{f}</Key><Size>2100000</Size></Contents>" for f in _SHARED)
     + "</ListBucketResult>"),
    # Express serve-index under a title of its own
    ('<html><head><title>Ferrum files</title></head><body class="directory"><h1><a href="/">~'
     '</a> / <a href="/files/">files</a> / </h1><ul id="files"><li><a href="/" title="..">'
     '<span class="name">..</span></a></li>'
     + "".join(f'<li><a href="/files/{f}"><span class="name">{f}</span></a></li>'
               for f in _SHARED) + "</ul></body></html>"),
])
def test_three_more_listings_are_listings(page):
    """T11, the review's R9-O6 battery inverted: a Nextcloud or ownCloud
    public share, an S3-style "Index of <bucket>" and S3's own XML, and
    serve-index under a custom title showed no listing's marker, and each
    was E1 for every file it listed."""
    from cam.services.retrieval import industry
    assert industry.directory_listing(page), page


@pytest.mark.parametrize("page", [
    ("<html><head><title>Index of Industrial Production 2026 — Ferrum Research</title></head>"
     "<body><h1>Index of Industrial Production 2026</h1><p><a href=\"/files/iip-2026.pdf\">"
     "Download the report (PDF)</a></p></body></html>"),
    ('<html><head><title>Downloads — Ferrum Research</title></head><body><h1>Downloads</h1>'
     '<ul id="files"><li><a href="/files/gso-2026.pdf">Global Steel Outlook 2026 (PDF)</a></li>'
     "</ul></body></html>"),
    ('<html><head><title>Global Steel Outlook 2026</title></head><body><p>Also on our cloud: '
     '<a href="https://cloud.ferrum-research.example/s/aBc/download">the data pack</a></p>'
     "</body></html>"),
])
def test_a_publishers_own_page_like_a_share_or_an_index_is_no_listing(page):
    """T11's control: a report titled "Index of …", a page's own list of
    downloads and a link to a share are a publisher's page."""
    from cam.services.retrieval import industry
    assert industry.directory_listing(page) is None, page


# ======================================================== the review's fixes, round 10
#
# A reading new in rounds 8 to 10 that matches on loose wording holds and
# never refuses (round 10): a sale form decides a Gulf code or a currency
# word before a bare number, and the IMF list's codes before a small number
# are a doubt at most (W1); P-C2's exclusions reach the page's members' wall,
# and a title's "Purchase Study" walls only as a link's or a button's whole
# text (W2); more restricting words, a negation right beside its word, and
# a narrower "the public only" (W3); the document-subject exclusive-use form
# takes its adjectives and plurals, and what follows "use of" decides (W4);
# T4's forms take three more words, three more doubts, and neither a print
# copy nor a free one (W5); T5's purchase stamps need the document as their
# subject, "licensed by" leaves them, and T6 reads no open licence, account
# or attention (W6); a bullet makes a strict stamp loose, and a "Licensee:"
# row is strict only by an order's, an invoice's, a download's or a copy's
# field (W7).


@pytest.mark.parametrize("wording", [
    "Price: KD 75 per user",
    "Price: BD 95 (single user)",
    "Single-user PDF - RO 96",
    "Price: SR 18500 per user",
    "QR 18500 per seat",
    "Price: RM 1999",
    "Get the full report for TL 2000",
    # "Price: riyals 18500" moved to Y2's doubt test: a currency word under
    # a price label is a doubt, never a wall (round 11)
    "KD 75 per licence",
    "KD 75. Buy your copy.",
])
def test_a_gulf_code_or_a_currency_word_before_a_bare_number_a_sale_form_is_put_to_is_a_wall(
        wording):
    """W1, the review's R10-O1 probes inverted: T9 read a two-letter code or
    a currency word before one or two digits, a year or a long bare number
    as no amount whatever stood beside it, so a Kuwaiti report priced "KD
    75 per user" under "Price:" left its selling page clean, and E1 filed
    the sold report. Under a price label, a sold-by word, "for" in a
    sentence that buys the report, or the forward window, it is a price."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "wall", wording


@pytest.mark.parametrize("wording, reads", [
    # only a sale word beside it in its own sentence: the token may be no
    # currency at all, so it is held, never refused
    ("The Euro 2024 edition drew record crowds to the region's hotels.", "doubt"),
    ("Migrant workers pay SR 50 a month in levies.", "doubt"),
    ("KD 75 + VAT", "doubt"),
    # a zero a sale form puts on sale, and a print copy alone, as for any amount
    ("Price: KD 0", "doubt"),
    ("Order a print copy for KD 15.", "doubt"),
    # rule 1 is read first
    ("Cost: SR 50 million", "clean"),
    # and with no sale form, T9 stands for a currency word ("Exit SR 12"
    # moved to Y1's doubt test: a Gulf code before a small number is a doubt)
    ("Euro 2024 drew record crowds to the region's hotels.", "clean"),
])
def test_a_guarded_token_is_a_wall_only_under_a_strict_sale_form(wording, reads):
    """W1's limits: a sale word within three words of a guarded token in its
    own sentence is the loose form, a doubt; a market's unit is still read
    first; a zero or a print copy is a doubt; and with no sale form at all
    the token reads no amount."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("wording, reads", [
    # spaced from a bare one- or two-digit number: a doubt, never a wall
    ("The price of RON 95 petrol rose to RM 2.05 per litre in 2025.", "doubt"),
    ("Edition: COP 28 special.", "doubt"),
    ("Price: SEK 49", "doubt"),
    ("Fuel price: RON 95 at RM 2.05 per litre.", "doubt"),
    # after the number the same
    ("The price of 95 RON petrol rose in 2025.", "doubt"),
    # fused to its digits: no amount at all
    ("Price: RON95 petrol is subsidised at RM 2.05 per litre.", "clean"),
    ("Cost of NIS2 compliance for Gulf banks: USD 1.2 billion.", "clean"),
    ("Delegates met at COP28 in Dubai.", "clean"),
])
def test_an_imf_list_code_before_a_small_number_is_a_doubt_at_most(wording, reads):
    """W1, the review's R10-C1 probes inverted: T8's codes are words too —
    "RON 95" is petrol's octane, "NIS2" the EU's cyber directive, "COP28"
    the climate summit — and under "The price of" or "Edition:" each was a
    strong sale, so the free report was REFUSED and a refresh withdrew an
    approved one. Before a bare one- or two-digit number such a code is a
    doubt only; fused to the digits it is no amount."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("wording", [
    "Price: SEK 4950",
    "Price: SEK 49,500",
    "Price: KWD 75 per user",
    "Price: USD 95",
    "Price: ₩95",
    "Price: KD 75.000 per user",
])
def test_an_iso_code_from_before_round_9_a_sign_or_a_larger_number_still_walls(wording):
    """W1's control: ISO codes read before round 9, every sign, and the IMF
    list's codes before anything but a bare small number are unchanged."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "wall", wording


@pytest.mark.parametrize("wording", [
    "The full report is available to members of the public free of charge.",
    "The report is available to members and non-members alike, free of charge.",
    "Available to members of the public.",
    "Available to members of the public only.",
    "Available exclusively to members of the public and the press.",
])
def test_a_pages_members_of_the_public_are_no_members_wall_or_doubt(wording):
    """W2, the review's R10-C2 probes inverted: P-C2's exclusions were read
    on the file only, so a free page's "available to members of the public"
    was `_PAYWALL`'s "available to members", a wall: the free report was
    REFUSED, and a refresh withdrew an approved one."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "clean", wording


@pytest.mark.parametrize("wording, reads", [
    # narrowed in round 7's own words: a wall, as before
    ("Available to members of the public who subscribe to Ferrum Pro.", "wall"),
    # narrowed only in the words read since: a doubt
    ("Available to members of the public with a Ferrum Pro login.", "doubt"),
    ("Available to members of the public who are Ferrum Pro clients.", "doubt"),
])
def test_a_pages_members_of_the_public_narrowed_again_keep_their_audience(wording, reads):
    """W2's two steps, as on the file: round 7's words wall, the words read
    since make a doubt."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("page, reads", [
    (_amount_page("Our 2026 Car Purchase Study is free to download.", link="Terms of use"),
     "doubt"),
    (_amount_page("The Purchase Report for Q3 covers procurement.", link="Terms of use"),
     "doubt"),
    # moved from round 4's wall test
    (_amount_page("Purchase report", link="Terms of use"), "doubt"),
    (_amount_page("The definitive guide.", link="Purchase Study"), "wall"),
    (_amount_page("The definitive guide.", link="Purchase Report »"), "wall"),
    ("<html><body><p>The definitive guide.</p><button>Purchase Report</button></body></html>",
     "wall"),
    # an article makes it a sale's words, whatever holds them
    (_amount_page("Purchase the full report now.", link="Terms of use"), "wall"),
    (_amount_page("Purchase this report.", link="Terms of use"), "wall"),
    # round 1's "Premium report" stays a wall wherever it stands
    (_amount_page("Premium report. Purchase to download.", link="Terms of use"), "wall"),
])
def test_a_titles_purchase_report_walls_only_as_a_links_whole_text(page, reads):
    """W2, the review's title probe inverted: "Purchase Study" and
    "Purchase Report" are a report's title words as readily as a shop's,
    and read as a wall anywhere, "Our 2026 Car Purchase Study is free to
    download" REFUSED the free study. As a link's or a button's whole text
    they are a shop's, a wall; anywhere else, a doubt."""
    assert _reads(page) == reads, page


@pytest.mark.parametrize("line", [
    # W3.1: the restricting words round 9 did not list
    "This report is available free of charge to member institutions which have purchased a "
    "Ferrum Pro seat.",
    "This report is available free of charge to member institutions that purchase Ferrum Pro.",
    "This report is available free of charge to member institutions, which hold a Ferrum Pro "
    "seat.",
    "This report is available free of charge to members of the public, who are Ferrum Pro "
    "clients.",
    "This report is available free of charge to member countries that buy the Ferrum Pro "
    "package.",
    # W3.2: a negation of another word negates nothing
    "This report is available free of charge to member institutions, not individuals, "
    "subscribing to Ferrum Pro.",
    "This report is available free of charge to member institutions without delay that "
    "subscribe to Ferrum Pro.",
    # W3.3: a capitalised "Public" is a name, and a restricting word after
    # "only" narrows the public too
    "This report is available free of charge to member institutions listed as Ferrum Public "
    "only.",
    "This report is free to download for members of the public only after they subscribe.",
    "This report is free to download for members of the Public only.",
])
def test_a_members_exclusion_narrowed_in_words_round_9_did_not_read_is_a_licence_conflict(line):
    """W3, the review's R10-O2 probes inverted: narrowed by "which have
    purchased a seat", "who are clients", a "not" two words off, or
    "Ferrum Public only", the members' copy named no audience, and E1 filed
    it. Each is a licence conflict, held."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == "conflict", line


@pytest.mark.parametrize("line", [
    "This report is free to download for members of the public, with no login required.",
    "This report is available free of charge to member institutions, registered or not.",
    "This report is free to members of the public, who may download it whether or not they "
    "subscribe.",
    "This report is free to download for members of the public, with login optional.",
    "This report is free to download for members of the public, who can read it without a "
    "login.",
    "This report is free to download for members of the public only.",
])
def test_a_restricting_word_negated_right_beside_it_narrows_nothing(line):
    """W3.2's forms: "no", "not", "without" or "never" right before the
    word, an article at most between; "or not", "not required", "not
    needed" or "optional" right after it; "whether or not they <word>".
    And the public alone, in lower case, is everyone."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] is None, line


@pytest.mark.parametrize("wording", [
    "Available to members and the public who are Ferrum Pro clients.",
    "Available to members and the public that buy the Ferrum Pro package.",
    "Available to members and the public only after they subscribe.",
])
def test_members_and_the_public_narrowed_in_words_round_9_did_not_read_are_a_doubt(wording):
    """W3, the review's R10-O3 probes inverted: narrowed by clients, a
    package or "only after they subscribe", C5's "members and the public"
    read as the public, and the selling page was E1. Each is a doubt."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "doubt", wording


@pytest.mark.parametrize("stamp", [
    "This licensed copy is for the exclusive use of Gulf Commercial Bank PJSC.",
    # the plurals ("These copies", "These pages", "These documents", "These
    # reports", "These files") moved to Y8's conflict test: only the
    # singular document names whose copy it is (round 11)
    "This single-user report is for the exclusive use of Jane Doe.",
    "Your personal copy is for the sole use of Jane Doe.",
    "This copy is for the sole use of jane.doe@gcb.example.",
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_the_document_with_its_adjective_or_plural_for_a_named_users_use_is_a_licensed_copy(
        stamp, beside):
    """W4, the review's R10-O4 probe and T2 observation inverted: T2's
    subject list held "This licensed copy …" as a conflict, which approve
    then let through, and an email address after "use of" was no name, so
    the copy beside its CC line was E2. Each singular document names whose
    copy it is; the plurals are conflicts (round 11, Y8)."""
    from cam.services.retrieval import industry
    text = f"{stamp}\n{beside}" if beside else stamp
    assert industry.licence_reading(_first_pages(text))[0] == "copy", text


@pytest.mark.parametrize("line", [
    "This document is for the exclusive use of gulf commercial bank.",
    "This copy is for the sole use of the recipient.",
    "This report is for the exclusive use of the client named on the cover.",
    "This copy is for the sole use of the subscriber.",
    "These pages are for the sole use of the addressee.",
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_the_document_for_the_use_of_no_capitalised_name_is_a_licence_conflict(line, beside):
    """W4.2: with no capitalised name and no email address after "use of",
    the document-subject form names no buyer it can quote, and read as
    nothing it let the CC line beside it make the copy E2. A conflict."""
    from cam.services.retrieval import industry
    text = f"{line}\n{beside}" if beside else line
    assert industry.licence_reading(_first_pages(text))[0] == "conflict", text


@pytest.mark.parametrize("wording", [
    "Become a Ferrum Pro member to read the full report.",
    "Subscribe today to read the full report.",
    "Sign up now to download the report.",
    "Contact our sales team today to obtain it.",
    "Order the latest steel report.",
    "The full report is included in your Ferrum Pro subscription.",
    "The full report is included in your plan.",
    "Buy access to the report.",
    "The report is reserved for members.",
    "The full study is reserved for our clients.",
    # "free shipping" is no free copy, and a print copy beside a digital one
    # is no print copy alone
    "Order your copy today, with free shipping.",
    "Order a print copy or the PDF.",
])
def test_t4s_words_with_three_more_and_three_more_forms_are_a_doubt(wording):
    """W5, the review's R10-O5 probes inverted: matched word for word, one
    word more ("Become a Ferrum Pro member to read", "Subscribe today to
    read") and "included in your subscription" escaped T4, and the selling
    page was E1."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "doubt", wording


@pytest.mark.parametrize("wording", [
    # moved from T4's doubt test: selling paper ties no PDF to a sale
    "Order a print copy.",
    "Order a hard copy.",
    "Order printed copies.",
    "Order a bound copy of the yearbook.",
    "Contact us to order printed copies.",
    # the same sentence says it is free
    "Order your copy free of charge.",
    "Order your free copy.",
    "The report is available to all customers free of charge.",
    "Order a copy of the report at no cost.",
    # not added: too common on free pages
    "Get your copy now.",
    "Order printed copy (free)",
])
def test_t4s_words_for_a_print_copy_or_a_free_one_are_no_doubt(wording):
    """W5.3 to W5.5, the review's R10-C4 probes inverted: T4 held a free
    page that sells its printed edition ("Order a print copy"), and one
    that says its copy is free of charge, as if it sold the PDF."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "clean", wording


@pytest.mark.parametrize("line", [
    "The stake was bought by Saudi Aramco in 2025.",
    "The mill was purchased by Emirates Steel Arkan in 2024.",
    "Telecom operators licensed by CITRA reported revenue growth.",
    "This report is licensed by Ferrum Research under CC BY 4.0.",
    "This report was downloaded by more than 20,000 readers.",
    # moved from T5's conflict test: "licensed by" leaves T5
    "Licensed by Gulf Commercial Bank PJSC for internal use",
    # T6: an open licence, an account and attention are no narrowing
    "This report is available free of charge to member countries, which account for 80% of "
    "world output.",
    "This report is available free of charge to member countries, which pay close attention "
    "to its forecasts.",
    "This report is available free of charge to member countries, paying particular attention "
    "to small states.",
    "This report is available free of charge to member countries under a Creative Commons "
    "licence.",
])
def test_t5s_and_t6s_words_in_a_free_reports_prose_are_nothing(line):
    """W6, the review's R10-C3 and R10-C4 probes inverted: "bought by" and
    "purchased by" a company, operators "licensed by" a regulator, a
    report's own "licensed by … under CC BY 4.0", "account for", "pay close
    attention" and "under a Creative Commons licence" each held a free
    report as a licence conflict."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] is None, line


@pytest.mark.parametrize("line", [
    "This copy was purchased by Gulf Commercial Bank PJSC on 2 March 2026.",
    "This report was bought by Gulf Commercial Bank PJSC.",
    "This document was downloaded by the Treasury desk.",
    "Your PDF has been downloaded by jane.doe@gcb.ae.",
    "Prepared for: Ministry of Economy, United Arab Emirates",
    # a label opening its line, no prose
    "Purchased by jane.doe@gcb.ae on 2 March 2026",
    "Bought by Gulf Commercial Bank PJSC",
    "This report is available free of charge to member countries, which pay an annual "
    "membership fee.",
    "This report is available free of charge to member institutions under their Ferrum Pro "
    "licence.",
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_t5s_stamps_with_the_document_as_subject_and_t6s_narrowing_still_hold(line, beside):
    """W6's control: the document said to be purchased, bought or
    downloaded by a name, "Prepared for:", a purchase label opening its
    line, a fee and "under their … licence" are still licence conflicts."""
    from cam.services.retrieval import industry
    text = f"{line}\n{beside}" if beside else line
    assert industry.licence_reading(_first_pages(text))[0] == "conflict", text


@pytest.mark.parametrize("lines", [
    "• For the sole use of NEOM's construction traffic, the new road opened in March.",
    "- for the exclusive use of the Saudi Ports Authority's tugs",
    "• Downloaded by Gulf banks and regulators, last year's edition set the benchmark.",
    "• Issued to: Gulf Commercial Bank PJSC",
    "• Copy no. 0042 issued to Gulf Commercial Bank PJSC",
    # moved from S8's strict test
    "* Downloaded by: j.smith",
    "· For the exclusive use of Gulf Commercial Bank PJSC",
    # W7.2: no order's, invoice's, download's or copy's field
    "Licensee: Etisalat | Licence number: 001 | Expiry: 2030",
    "Licensee: du | Users: 9.2 million",
    "Licensee: Zain KSA | Copy of licence available on request",
    "Licensee: Gulf Commercial Bank PJSC | Seat 3 of 5",
    "Licensee: Gulf Commercial Bank PJSC | Licence ID: GCB-4471 | Date: 2026-03-02",
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_a_bulleted_stamp_or_a_licensee_row_with_no_stamps_field_is_a_licence_conflict(
        lines, beside):
    """W7, the shapes left refused at the end of round 9: a bullet made a
    key-facts list's prose a strict stamp, and a telecom regulator's
    "Licensee: du | Users: 9.2 million" was a buyer's row; each REFUSED the
    free report, and the startup sweep would withdraw an approved one and
    wall its bytes. Each is a conflict, held."""
    from cam.services.retrieval import industry
    text = f"{lines}\n{beside}" if beside else lines
    assert industry.licence_reading(_first_pages(text))[0] == "conflict", text


@pytest.mark.parametrize("stamp", [
    "Licensee: Gulf Commercial Bank PJSC | Order no: 77812",
    "• Licensee: Gulf Commercial Bank PJSC | Order no: 77812",
    "Licensee: Gulf Commercial Bank PJSC | Invoice number: INV-4471",
    "Licensee: Gulf Commercial Bank PJSC | Invoice 2026-0412",
    "Licensee: Gulf Commercial Bank PJSC | Downloaded: 2 March 2026",
    "Licensee: Gulf Commercial Bank PJSC | Download ID: 7781",
    "Licensee: Gulf Commercial Bank PJSC | Copy no. 17",
    "• This document is for the exclusive use of Gulf Commercial Bank PJSC.",
    "For the exclusive use of the Ministry of Industry",
    "Downloaded by: j.smith",
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_a_licensee_row_with_a_stamps_field_and_an_unbulleted_stamp_still_refuse(stamp, beside):
    """W7's control: R8-O3's row, an invoice's, a download's or a copy's
    field, the document-subject form after a bullet, and a stamp opening
    its line with no bullet still name whose copy it is."""
    from cam.services.retrieval import industry
    text = f"{stamp}\n{beside}" if beside else stamp
    assert industry.licence_reading(_first_pages(text))[0] == "copy", text


# ======================================================== the review's fixes, round 11
#
# The rules stand: a reading new in rounds 8 to 11 that matches on loose
# wording holds, and never refuses, walls or withdraws. A Gulf code before a
# small number is a doubt with no sale form, and a code before a space and
# three digits is one amount (Y1); a guarded token walls only under a sale,
# and a currency word only doubts under a label (Y2); a free phrase frees
# only its own clause, and only for everyone (Y3); a body's name is no
# public, and sale terms narrow the page's exclusions (Y4); a buyer's stamp
# in a stamp's place is a conflict whatever its subject (Y5), and so is
# "Licensed to <Name>" with no colon (Y6); "an account for" is the noun
# (Y7); only the singular document names whose copy it is (Y8); an
# insurer's "Premium Report" is a doubt (Y9); and a print copy named
# through the gap words is no doubt (Y10).


@pytest.mark.parametrize("page", [
    _amount_page('</p><p class="price">KD 75</p><p>', link="Terms of use"),
    _amount_page("</p><dl><dt>Price</dt><dd>BD 95</dd></dl><p>", link="Terms of use"),
    _amount_page("Price KD 75", link="Terms of use"),
    _amount_page("Prices from RO 96 for a single user.", link="Terms of use"),
    _amount_page("Members: KD 50 | Non-members: KD 75", link="Terms of use"),
    _amount_page("The report is priced at KD 75.", link="Terms of use"),
    _amount_page("Annual subscription: KD 75", link="Terms of use"),
    _amount_page("Introductory offer: QR 95", link="Terms of use"),
    # moved from T9's no-amount test: the accepted effect
    _amount_page("Exit SR 12 leads to the port.", link="Terms of use"),
    _amount_page("The KD 99 survey covered 12 states.", link="Terms of use"),
    _amount_page("Report for RO 2 desalination plant.", link="Terms of use"),
])
def test_a_gulf_code_before_a_small_number_with_no_sale_form_is_a_doubt(page):
    """Y1, the review's R11-O1 probes inverted: T9 read "KD", "BD", "RO",
    "SR" and "QR" before one or two digits as no amount wherever no rule-2
    form was put to them, so a shop's own price element, a definition list,
    "Price KD 75" and "priced at KD 75" left the selling page clean, and E1
    filed the sold report; the same price in KWD held it. A doubt."""
    assert _reads(page) == "doubt", page


@pytest.mark.parametrize("wording", [
    # T9 stands for the currency words before a small number or a year, and
    # for the postcode
    "The new refinery produces Euro 5 diesel for export.",
    "New trucks must meet Euro 6 emission standards from 2027.",
    "Euro 2024 drew record crowds to the region's hotels.",
    "Ferrum Research, Str. Victoriei 12, Bucharest, RO 010101.",
    "Try 14 days of Ferrum Pro free.",
    # "RM 2 to RM 5 trucks" moved to G1's small-code doubt test (TL and RM
    # before a small number are doubts too), and "Flight QR 2025" to its
    # plain-price test (round 12)
    # and a figure rule 1 counts stays nothing
    "Saudi steel demand reached SR 50 billion in 2025.",
    "Qatar's cement imports were worth QR 18 million.",
])
def test_t9_stands_for_currency_words_the_postcode_and_rule_1(wording):
    """Y1's control, as G1 narrows T9: "Euro 5 diesel", "Euro 2024" and the
    postcode with no form stay no amount, and a market's figure in its
    scale is counted."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "clean", wording


@pytest.mark.parametrize("wording, reads", [
    ("Price: SEK 49 500", "wall"),
    ("Price: NOK 49 500 per user", "wall"),
    ("Price: CZK 95 000", "wall"),
    ("Price: PLN 9 900", "wall"),
    # as round 9 read them: no price label in English, a doubt
    ("Pris: SEK 49 500 exkl. moms", "doubt"),
    ("SEK 49 500 for a single user", "doubt"),
])
def test_an_imf_list_code_before_a_space_thousands_group_is_one_amount(wording, reads):
    """Y1.2, the review's space-thousands cases inverted: "SEK 49 500" is a
    Swedish price written with a space for its thousands, and read as the
    word-like "SEK 49" it was a doubt under "Price:", so the sold report was
    held where round 9 refused it. Read by rules 1 and 2, as round 9 read
    it."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("wording, reads", [
    # Y2.1's four "for" beside a report noun alone moved to G1's
    # currency-word test, a doubt (round 12)
    # Y2.2: a currency word under a label or a sold-by word is a doubt
    ("Edition: Euro 2024 special.", "doubt"),
    ("Price: Euro 5 diesel", "doubt"),
    ("Single-user PDF: Euro 6 standard explained", "doubt"),
    # "Price: riyals 18500" moved to G1's plain-price test: a currency word
    # before five digits is an amount, walled by its label (round 12)
    # Y2.3: a price label ending in "of" doubts a guarded token
    ("The cost of Euro 7 compliance for European carmakers is set out below.", "doubt"),
    ("The price of Euro 95 petrol rose to EUR 1.85 per litre in 2025.", "doubt"),
    ("Price of RO 25 membranes", "doubt"),
    ("The cost of SR 22 insurance filings rose.", "doubt"),
])
def test_a_guarded_token_walls_only_under_a_sale_and_a_currency_word_only_doubts(wording, reads):
    """Y2, the review's R11-C1 probes inverted: W1 read "Euro 6", "Euro 7",
    "Euro 95" and "Euro 2024" — emission standards, a petrol grade and a
    tournament — as prices under any rule-2 form, so "This report examines
    demand for Euro 6 trucks" and "The cost of Euro 7 compliance" REFUSED
    free reports, and a refresh withdrew an approved one."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("wording", [
    "Get the full report for TL 2000",
    "Buy the report for KD 75.",
    # "Get the full report for euros 50." and "Price: Euro 95. Buy the
    # report." moved to G1's currency-word test: a currency word never walls
    # (round 12)
    "The price of KD 75 per user",
    "Price: KD 75",
])
def test_a_guarded_token_under_a_sale_verb_a_forward_sale_or_a_strict_form_still_walls(wording):
    """Y2's control: "for" in a sentence that buys the report, and a Gulf
    code's sold-by word or price label, still wall it."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "wall", wording


def test_a_licence_heading_before_a_gulf_code_still_walls_as_round_8_read_it():
    """Y2's accepted residual: "Licence: SR 22 filings" walls at unit level."""
    from cam.services.retrieval import industry
    assert industry._amounts("Licence: SR 22 filings for insurers")[0] == "Licence: SR 22"


@pytest.mark.parametrize("wording", [
    "Contact our sales team to buy the report, free of charge for subscribers.",
    "Buy the report, or download the executive summary for free.",
    "Purchase a copy, free of charge to subscribers.",
    "Order your copy of the report, or read the summary online for free.",
    "Buy a copy, free of charge for members.",
    "Order your copy free of charge with a Ferrum Pro subscription.",
])
def test_a_free_phrase_frees_t4s_words_only_in_their_clause_and_for_everyone(wording):
    """Y3, the review's R11-O2 probes inverted: a free phrase anywhere in
    the T4 match's sentence cancelled its doubt, whatever it was said of —
    another object ("download the executive summary for free") or an
    audience ("free of charge for subscribers") — and the selling page was
    E1. Each is a doubt."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "doubt", wording


@pytest.mark.parametrize("wording", [
    "Order your copy free of charge.",
    "Order a copy of the report at no cost.",
    "The report is available to all customers free of charge.",
    "Order your copy for free.",
])
def test_a_free_phrase_in_t4s_own_clause_for_everyone_still_frees_it(wording):
    """Y3's control: W5.4's free phrase in the match's own clause, with no
    audience after it, still makes it nothing."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "clean", wording


@pytest.mark.parametrize("wording, reads", [
    # Y4.1: a capitalised "Public" before another capitalised word is a body
    ("The full report is available to members of the Public Relations Society.", "wall"),
    ("Exclusive to members of the Public Accounts Committee.", "wall"),
    ("The full report is available to members of the Public Investment Fund.", "wall"),
    # Y4.2: a sale term after the exclusion narrows it the loose way
    ("The full report is available to members and non-members for a fee.", "doubt"),
    ("The full report is available to members and non-members by subscription.", "doubt"),
    ("The full report is available to members and non-members on purchase.", "doubt"),
    ("The full report is available to members and non-members at a cost.", "doubt"),
    ("The full report is available to members and non-members via the shop.", "doubt"),
    ("Available for members and non-members at member rates.", "doubt"),
    ("The full report is available to paying members and non-members.", "doubt"),
])
def test_a_pages_exclusion_naming_a_body_or_narrowed_by_sale_terms_keeps_its_members(
        wording, reads):
    """Y4, the review's R11-O3 probes inverted: read as the public, "members
    of the Public Relations Society" and "members and non-members for a fee"
    left the selling page clean, and E1 filed the members' report. A body's
    name is no public (a wall, as rounds 7 to 9 read it); sale terms narrow
    the loose way (a doubt)."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("wording", [
    "The full report is available to members of the public free of charge.",
    "The report is available to members and non-members alike, free of charge.",
    "The full report is available to members of the public at no cost.",
    "The full report is available to Members of the Public.",
])
def test_a_pages_members_of_the_public_with_no_sale_term_are_still_the_public(wording):
    """Y4's control: W2's free pages, a negated cost, and title-case
    "Members of the Public" before no capitalised word stay the public."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "clean", wording


@pytest.mark.parametrize("line", [
    # Y5.1
    "This report is licensed by Ferrum Research to Gulf Commercial Bank PJSC.",
    "Licensed by Ferrum Research Ltd to jane.doe@gcb.example",
    "This file is licensed by Ferrum Research to GCB.",
    # Y5.2: a stamp's place, whatever the subject
    "© Ferrum Research 2026 · Purchased by jane.doe@gcb.example · 12 Oct 2026",
    "© Ferrum Research 2026 | Purchased by Gulf Commercial Bank PJSC | Order 77812",
    "PDF purchased by Gulf Commercial Bank PJSC on 12/10/2026",
    "This edition was purchased by Gulf Commercial Bank PJSC.",
    # Y5.3: a username or an account's id, the document as subject
    "This copy was downloaded by jdoe on 12 October 2026.",
    "This copy was purchased by jdoe (Gulf Commercial Bank).",
    "This copy was bought by gcb-treasury.",
    "This report was downloaded by user 77812.",
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_a_buyers_stamp_round_9_held_is_a_licence_conflict_again(line, beside):
    """Y5, the review's R11-O4 probes inverted: W6 made "licensed by" no
    stamp and "purchased by" one only after the document's own words, so
    "licensed by Ferrum Research to <bank>", a footer's "· Purchased by
    <email>", "PDF purchased by …", "This edition was purchased by …" and a
    username after "downloaded by" were nothing, and beside the copy's CC
    line the buyer's copy was E2. Each is a conflict, held."""
    from cam.services.retrieval import industry
    text = f"{line}\n{beside}" if beside else line
    assert industry.licence_reading(_first_pages(text))[0] == "conflict", text


@pytest.mark.parametrize("line", [
    "The stake was bought by Saudi Aramco in 2025.",
    "The mill was purchased by Emirates Steel Arkan in 2024.",
    "This report was downloaded by more than 20,000 readers.",
    "This report was downloaded by thousands.",
    "Telecom operators licensed by CITRA to operate 5G networks reported growth.",
])
def test_a_companys_purchase_a_quantity_and_a_regulators_licence_stay_nothing(line):
    """Y5's control: W6's prose stays nothing — a company's purchase with
    no stamp's place, a quantity after "by", and "licensed by" a regulator
    to do something."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] is None, line


@pytest.mark.parametrize("line", [
    "Licensed to Gulf Commercial Bank PJSC",
    "© Ferrum Research 2026 | Licensed to Gulf Commercial Bank PJSC",
    "Ferrum Research 2026 · Licensed to Gulf Commercial Bank PJSC",
    "• Licensed to Gulf Commercial Bank PJSC",
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_licensed_to_a_name_with_no_colon_in_a_stamps_place_is_a_licence_conflict(line, beside):
    """Y6, the review's R11-O5 probe inverted: "Licensed to <Name>" with no
    colon and no subject was no marker on any tree, and beside the copy's CC
    line it was E2."""
    from cam.services.retrieval import industry
    text = f"{line}\n{beside}" if beside else line
    assert industry.licence_reading(_first_pages(text))[0] == "conflict", text


@pytest.mark.parametrize("line", [
    "This report is available free of charge to member institutions with an account for the "
    "Ferrum Pro portal.",
    "This report is available free of charge to member institutions under a CC BY licence, with "
    "an account for the Ferrum Pro portal.",
    "This report is available free of charge to member institutions, each with their account "
    "for Ferrum Pro.",
])
def test_an_account_after_a_determiner_is_the_noun_and_narrows(line):
    """Y7, the review's R11-O6 case inverted: W6.5's "account for"
    exemption caught the noun "an account for the Ferrum Pro portal", so
    the members' copy named no audience. After a determiner the
    restricting word stands: a conflict, as round 9 read it."""
    from cam.services.retrieval import industry
    assert industry.licence_reading(_first_pages(line))[0] == "conflict", line


@pytest.mark.parametrize("stamp", [
    "The files are for the exclusive use of Saudi Aramco engineers.",
    "The reports are for the exclusive use of OPEC Member Countries' delegations.",
    "The pages are for the sole use of Gulf Cooperation Council members.",
    # moved from W4's copy test
    "These copies are for the exclusive use of Gulf Commercial Bank PJSC.",
    "These pages are for the sole use of Gulf Commercial Bank PJSC.",
    "These documents are for the sole use of the Ministry of Industry.",
    "These reports are for the exclusive use of Gulf Commercial Bank PJSC.",
    "These files are for the exclusive use of Jane Doe.",
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_a_plural_exclusive_use_subject_is_a_licence_conflict(stamp, beside):
    """Y8, the review's R11-C4 probe inverted: W4's plural subjects made
    "The files are for the exclusive use of Saudi Aramco engineers" in a
    free report's prose a licensed copy, so it was REFUSED, and the startup
    sweep withdrew an approved one and walled its bytes. A conflict."""
    from cam.services.retrieval import industry
    text = f"{stamp}\n{beside}" if beside else stamp
    assert industry.licence_reading(_first_pages(text))[0] == "conflict", text


@pytest.mark.parametrize("page, reads", [
    ("<html><head><title>Gulf Insurance Premium Report 2026</title></head><body><h1>Gulf "
     "Insurance Premium Report 2026</h1><p>Our annual report on written premiums is free to "
     "download.</p></body></html>", "doubt"),
    (_amount_page("The Gross Written Premium Report for Q3 is out.", link="Terms of use"),
     "doubt"),
    (_amount_page("Our Motor Premium Report covers 40 insurers.", link="Terms of use"), "doubt"),
    (_amount_page("The Takaful Premium Report 2026 is free to download.", link="Terms of use"),
     "doubt"),
    # round 1's F2 wall stands everywhere else
    (_amount_page("Premium report. Purchase to download.", link="Terms of use"), "wall"),
    (_amount_page("Our Premium Report is available to subscribers.", link="Terms of use"),
     "wall"),
    (_amount_page("Get the Premium Report.", link="Terms of use"), "wall"),
])
def test_an_insurers_premium_report_is_a_doubt_and_round_1s_wall_stands_elsewhere(page, reads):
    """Y9, the review's insurer probe inverted: round 1's "Premium report"
    wall REFUSED a free "Gulf Insurance Premium Report" on written
    premiums. With an insurer's word within two words before it, a doubt."""
    assert _reads(page) == reads, page


@pytest.mark.parametrize("page, reads", [
    (_amount_page("Download the free PDF or order a printed copy from our bookshop.",
                  link="Terms of use"), "clean"),
    # "Download the PDF or order a printed copy", "Order printed copies and
    # download the PDF" and "Read online, download the PDF or order a hard
    # copy" moved to G2's test: a PDF not said to be free keeps the digital
    # check, a doubt, as round 10 read them (round 12)
    # the accepted residual: a print copy as T4's own object beside a
    # digital one stays a doubt, as round 9 read it
    ("<html><body><h1>Global Steel Sector Outlook 2026</h1><p><a href=\"/x.pdf\">Download PDF"
     "</a> | <a href=\"/print\">Order a print copy</a></p></body></html>", "doubt"),
    (_amount_page("Order a print copy or the PDF.", link="Terms of use"), "doubt"),
])
def test_a_print_copy_named_through_the_gap_words_is_no_doubt(page, reads):
    """Y10, the review's R11-C2 probe inverted: W5's gap words let "order a
    printed copy" match T4, and the digital copy its sentence also named
    made it a doubt, so "Download the free PDF or order a printed copy from
    our bookshop" held the free report round 9 filed."""
    assert _reads(page) == reads, page


# ======================================================== the review's fixes, round 12
#
# The rules stand: a reading new in rounds 8 to 12 that matches on loose
# wording holds, and never refuses, walls or withdraws. Only the ambiguous
# tokens are guarded, and a code before a small number walls only under a
# strict form (G1); a print copy through the gap words keeps the digital
# check (G2); "and", "with", "plus" and brackets break a free phrase's
# clause, and a condition is its audience (G3); a sale term narrows only as
# an access's term (G4); a body's name needs a body's noun (G5); fewer
# false buyers' stamps (G6), and more of them, as conflicts (G7); and an
# insurer's premium study or survey, or a premium title said to be free,
# is a doubt (G8).


@pytest.mark.parametrize("wording, twin, reads", [
    # R12-O1: "for" in a sentence that names the report, as in USD
    ("Full report for SR 18500", "Full report for USD 18500", "wall"),
    ("Download the full report for SR 1999.", "Download the full report for USD 1999.", "wall"),
    ("Annual access for QR 18000", "Annual access for USD 18000", "wall"),
    ("The full report is available for TL 2000.", "The full report is available for USD 2000.",
     "wall"),
    ("Full report for riyals 18500", "Full report for USD 18500", "wall"),
    # moved from Y2's held test: the named move back to round 10's wall
    ("Price: riyals 18500", "Price: USD 18500", "wall"),
    # R12-O5: the same layouts in a price element or beside no form, a doubt
    ('</p><p class="price">SR 18500</p><p>', '</p><p class="price">USD 18500</p><p>', "doubt"),
    ("</p><dl><dt>Price</dt><dd>QR 2000</dd></dl><p>",
     "</p><dl><dt>Price</dt><dd>USD 2000</dd></dl><p>", "doubt"),
    ("The price of this report is SR 18500.", "The price of this report is USD 18500.", "doubt"),
    ("Price of the report: SR 18500", "Price of the report: USD 18500", "doubt"),
    ("A fee of BD 1999 applies to the full report.", "A fee of USD 1999 applies to the full "
     "report.", "doubt"),
    # moved from T9's no-amount test and Y1's control: a code before a year
    ("Flight QR 2025 departs Doha at 08:00.", "Flight USD 2025 departs Doha at 08:00.", "doubt"),
])
def test_a_code_before_a_year_or_five_digits_and_a_word_before_five_are_read_as_usd_is(
        wording, twin, reads):
    """G1.2, the review's R12-O1 and R12-O5 probes inverted: T9 guarded a
    Gulf code before a year-like number or five digits or more, and a
    currency word before five digits, so "Full report for SR 18500" and a
    price element's "SR 18500" were neither a wall nor a doubt, and E1
    filed the sold report where the same page in USD was refused or held.
    A plain price, read as "USD" before the same number is."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording
    assert _reads(_amount_page(twin, link="Terms of use")) == reads, twin


@pytest.mark.parametrize("wording, reads", [
    # walls: a sold-by word, a label closed by ":" or "|", "for" in a
    # sentence with a sale verb and a report noun, a next sentence that buys
    ("Single-user PDF - KD 75", "wall"),
    ("Price | KD 75", "wall"),
    ("Get the full report for KD 75", "wall"),
    ("KD 75. Buy your copy today.", "wall"),
    # every other form, a doubt
    ("Priced at KD 75", "doubt"),
    ("The price is KD 75.", "doubt"),
    ("Download the full report for KD 75", "doubt"),
    ("Full report for RM 95", "doubt"),
    ("Order intake for RO 2 plants doubled.", "doubt"),
    ("The ministry will buy land for RO 2 at Jubail.", "doubt"),
    # and no form at all, TL and RM as the Gulf codes
    ('</p><p class="price">RM 95</p><p>', "doubt"),
    ('</p><p class="price">TL 95</p><p>', "doubt"),
    ("The report covers RM 2 to RM 5 trucks.", "doubt"),
    ("Turkey's TL 95 note", "doubt"),
])
def test_a_code_before_a_small_number_walls_only_under_a_strict_form(wording, reads):
    """G1.3, the review's R12-C5 "Order intake for RO 2" probe inverted: a
    sale verb anywhere in the sentence walled a guarded token under "for",
    so a free report on order intake was REFUSED. A code before one or two
    digits walls only under a sold-by word, a price label closed by ":" or
    "|", the Licence heading, "for" beside both a sale verb and a report
    noun, or a next sentence that asks to buy; anywhere else, a doubt."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("wording, reads", [
    ('</p><p class="price">S.R. 75</p><p>', "doubt"),
    ('</p><p class="price">KD-75</p><p>', "doubt"),
    # never a wall, and rule 1 still counts a market's figure in it
    ("Price: KD-75 per user", "doubt"),
    ("S.R. 50 billion of contracts were awarded in 2025.", "clean"),
])
def test_a_gulf_code_with_stops_or_a_hyphen_is_a_doubt_never_a_wall(wording, reads):
    """G1's hunt lines inverted: "S.R. 75" and "KD-75" in a shop's price
    element were no currency form the reader knew, so the selling page was
    clean on every tree and E1 filed the sold report. A doubt, never a
    wall: the form is a model's or a person's initials as readily."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("wording", [
    # R12-C5: a sale verb the sentence never put to the token
    "Order books for Euro 6 trucks rose 20% in 2025.",
    "Purchase incentives for Euro 7 cars end in 2027.",
    "Carmakers get ready for Euro 7 in this outlook.",
    "Get the facts on spending for Euro 2024 in our report.",
    # moved from Y2's tests: "for" beside a report noun alone, a doubt (the
    # allowed move), and a currency word never walls
    "This report examines demand for Euro 6 trucks in the Gulf.",
    "Sponsorship spending for Euro 2024 is analysed in this report.",
    "Demand for Euro 6 trucks is set out in the report.",
    "Our outlook covers the market for Euro 7 engines.",
    "Get the full report for euros 50.",
    "Price: Euro 95. Buy the report.",
    # the postcode under a form
    "Edition: RO 010101",
])
def test_a_currency_word_or_a_postcode_under_any_form_is_a_doubt_never_a_wall(wording):
    """G1.4, the review's R12-C5 probes inverted: Y2 kept "for" in a
    sentence with a sale verb walling a currency word, so "Order books for
    Euro 6 trucks rose 20%" REFUSED a free report and a refresh withdrew an
    approved one. A currency word before a small number or a year, and the
    postcode, never wall: under any form, a doubt."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "doubt", wording


@pytest.mark.parametrize("wording", [
    "Buy a printed copy of the report and the PDF.",
    "Purchase a printed copy, PDF included.",
    "Buy a hard copy with PDF access.",
    "Buy your print-and-digital copy.",
    "Buy a hard copy, delivered with the PDF.",
    # moved from Y10's test, as round 10 read them
    "Download the PDF or order a printed copy.",
    "Order printed copies and download the PDF.",
    "Read online, download the PDF or order a hard copy.",
])
def test_a_print_copy_through_the_gap_words_beside_a_pdf_not_said_to_be_free_is_a_doubt(wording):
    """G2, the review's R12-O2 probes inverted: Y10 made a print copy named
    through the gap words no doubt whatever digital copy its sentence
    named, so "Buy a printed copy of the report and the PDF" sold the PDF on
    a clean page, and E1 filed the sold report. The digital check stands
    unless the digital copy is said to be free."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "doubt", wording


@pytest.mark.parametrize("wording", [
    "Download the free PDF or order a printed copy from our bookshop.",
    "Download the PDF for free or order a printed copy.",
    "Order a printed copy or download the PDF free of charge.",
    "Order a printed copy from our bookshop.",
])
def test_a_print_copy_beside_a_pdf_said_to_be_free_or_beside_none_is_still_no_doubt(wording):
    """G2's control: Y10's bookshop, a PDF said to be free, and a print copy
    beside no digital one stay no doubt."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "clean", wording


@pytest.mark.parametrize("wording", [
    "Purchase the report and receive the data annex free of charge.",
    "Order a copy of the report and download the summary free of charge.",
    "Order your copy of the report with shipping at no cost.",
    "Buy the report (summary free of charge).",
    "Buy the report plus the data annex at no cost.",
    "Buy the report free of charge if you subscribe to Ferrum Pro.",
    "Order your copy free of charge as a Ferrum Pro member.",
    "Order your copy of the report free of charge when you join Ferrum Pro.",
    "Order your copy free of charge once you have registered.",
    "Order your copy free of charge subject to a Ferrum Pro subscription.",
])
def test_a_free_phrase_past_and_with_plus_or_a_bracket_or_before_a_condition_frees_nothing(
        wording):
    """G3, the review's R12-O3 probes inverted: Y3's clause broke only at a
    comma, a semicolon, a colon, a dash or "or", and its audience was F6's
    alone, so "Purchase the report and receive the data annex free of
    charge" and "Buy the report free of charge if you subscribe" left the
    selling page clean, and E1 filed the sold report. Each is a doubt."""
    assert _reads(_amount_page(wording, link="Terms of use")) == "doubt", wording


@pytest.mark.parametrize("wording, reads", [
    ("The full report is available to members and non-members at a price.", "doubt"),
    ("The full report is available to members of the public for a small charge.", "doubt"),
    ("The full report is available to members and non-members - pricing on request.", "doubt"),
    ("The full report is available to members and non-members, price on application.",
     "doubt"),
    ("The full report is available to members of the public at a reasonable price.", "doubt"),
    # a topic's words, no access's term: the public again, as round 10 read
    # them
    ("It is available to members of the public and covers rates, costs and fees.", "clean"),
    ("It is available to members and non-members on the costs of steel.", "clean"),
    ("The report is available to members and non-members and analyses shop prices.", "clean"),
])
def test_a_sale_term_narrows_the_pages_exclusion_only_as_an_accesss_term(wording, reads):
    """G4, the review's R12-O4 and R12-C4 probes inverted: Y4.2 left out
    price, pricing and charge, so "members and non-members at a price" was
    the public and E1 filed the members' report; and it read any sale term
    in the block, so "… and covers rates, costs and fees" held a free
    report. A term narrows only after an access's preposition, never before
    "of", or in a fixed form."""
    assert _reads(_amount_page(wording, link="Terms of use")) == reads, wording


@pytest.mark.parametrize("page, reads", [
    (_amount_page("The report is available to Members of the Public Worldwide.",
                  link="Terms of use"), "clean"),
    (_amount_page("Available to Members of the Public Online.", link="Terms of use"), "clean"),
    (_amount_page("Available to Members of the Public In Full.", link="Terms of use"), "clean"),
    ("<html><body><h1>Global Steel Outlook 2026</h1><p>Available to Members of the Public <b>Free"
     "</b></p></body></html>", "clean"),
    ("<html><body><h1>Global Steel Outlook 2026</h1><p><span>Available to Members of the Public"
     "</span> <a href=\"/f.pdf\">Download PDF</a></p></body></html>", "clean"),
    # C5's "members and the public" reads the same body's name: the named
    # move to the members' wall
    (_amount_page("The full report is available to members and the Public Investment Fund.",
                  link="Terms of use"), "wall"),
])
def test_title_case_public_names_a_body_only_before_a_bodys_noun(page, reads):
    """G5, the review's R12-C1 probes inverted: Y4.1 read "Public" before
    any capitalised word as a body's name, so title-case "Members of the
    Public Worldwide" REFUSED a free report and a refresh withdrew an
    approved one. A body's name ends in a body's noun."""
    assert _reads(page) == reads, page


@pytest.mark.parametrize("line, beside", [
    ("This report is licensed by Ferrum Research to Everyone under CC BY 4.0.", ""),
    ("This report is licensed by its authors to Ferrum Research under CC BY 4.0.", ""),
    ("Figures are from a study purchased by the Ministry of Energy.", _CC_LINE),
    ("The report was downloaded by analysts at 40 banks.", _CC_LINE),
    ("The study was downloaded by readers in 40 countries.", _CC_LINE),
])
def test_a_free_reports_own_line_in_a_buyers_words_is_no_licence_conflict(line, beside):
    """G6, the review's R12-C2 probes inverted: Y5 read "licensed by … to"
    beside the report's own CC BY, a study an indefinite article names, and
    a readership after "downloaded by" as buyers' stamps, and each held a
    free report. None names this copy's buyer."""
    from cam.services.retrieval import industry
    text = f"{line}\n{beside}" if beside else line
    assert industry.licence_reading(_first_pages(text))[0] in (None, "open"), text


@pytest.mark.parametrize("line", [
    # G6.3's copy-specific subject: any single token
    "This copy was downloaded by jdoe from Gulf Commercial Bank",
    "This PDF was purchased by treasury from Gulf Commercial Bank",
    # a report's subject: an id, an account's, or a name after from, at or of
    "This report was downloaded by jane.doe at Gulf Commercial Bank.",
    "This report was downloaded by gcb_treasury.",
    "This study was purchased by jdoe from Gulf Commercial Bank.",
    "This report was downloaded by jdoe on 12 October 2026.",
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_a_buyer_g6_names_by_the_documents_subject_is_still_a_licence_conflict(line, beside):
    """G6's control: what follows "by" names a buyer by the subject's kind,
    and holds as Y5 did."""
    from cam.services.retrieval import industry
    text = f"{line}\n{beside}" if beside else line
    assert industry.licence_reading(_first_pages(text))[0] == "conflict", text


@pytest.mark.parametrize("line", [
    "© Ferrum Research 2026, purchased by Gulf Commercial Bank PJSC",
    "© Ferrum Research 2026 / Purchased by Gulf Commercial Bank PJSC",
    "© Ferrum Research 2026. Licensed to Gulf Commercial Bank PJSC.",
    "This report has been licensed to Gulf Commercial Bank PJSC",
    "Licensed to jane.doe@gcb.example",
    "Sold to Gulf Commercial Bank PJSC",
    "Customer: Gulf Commercial Bank PJSC",
    "Registered to Gulf Commercial Bank PJSC",
    "Licence holder: Gulf Commercial Bank PJSC",
    "Prepared exclusively for Gulf Commercial Bank PJSC",
    "Downloaded by user 77812",
    "Table 4 | Customer: Gulf Commercial Bank PJSC",
])
@pytest.mark.parametrize("beside", ["", _CC_LINE])
def test_a_buyers_stamp_in_a_stamps_place_is_a_licence_conflict(line, beside):
    """G7, the review's R12-O6 probes inverted: each of these was nothing,
    and beside the copy's CC line the buyer's copy was E2, so it was filed.
    A licence conflict, held, never refused."""
    from cam.services.retrieval import industry
    text = f"{line}\n{beside}" if beside else line
    assert industry.licence_reading(_first_pages(text))[0] == "conflict", text


@pytest.mark.parametrize("page, reads", [
    ("<html><head><title>Gulf Insurance Premium Report 2026</title></head><body><h1>Gulf "
     "Insurance Premium Report 2026</h1><p>Our annual premium report is free to download.</p>"
     "</body></html>", "doubt"),
    ("<html><body><h1>Motor Insurance Premium Study 2026</h1><p>Free to download.</p></body>"
     "</html>", "doubt"),
    (_amount_page("The Motor Insurance Premium Studies 2026 are out.", link="Terms of use"),
     "doubt"),
    (_amount_page("Our annual premium report is free to download.", link="Terms of use"),
     "doubt"),
    (_amount_page("This premium report is free of charge.", link="Terms of use"), "doubt"),
    # a shop cannot hide its wall behind an insurer's word: held, never filed
    (_amount_page("Motor Premium Report. Purchase to download.", link="Terms of use"), "doubt"),
    # round 1's wall stands where neither is said, or the free phrase has an
    # audience or a break
    (_amount_page("Premium report. Purchase to download.", link="Terms of use"), "wall"),
    (_amount_page("Our Premium Report is free to download for subscribers.",
                  link="Terms of use"), "wall"),
    (_amount_page("Premium Study, free to download.", link="Terms of use"), "wall"),
])
def test_an_insurers_premium_study_or_a_premium_report_said_to_be_free_is_a_doubt(page, reads):
    """G8, the review's pre-existing h_title cases inverted: "Motor
    Insurance Premium Study" and "Our annual premium report is free to
    download" REFUSED insurers' free reports on every tree. A doubt."""
    assert _reads(page) == reads, page
