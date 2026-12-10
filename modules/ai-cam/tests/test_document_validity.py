"""Document validity, the pure half (ADR-0041): reading a period label, the month
arithmetic, the dict a tag carries, the readiness warnings and the industry
library's staleness.

The module is pure on purpose. The document service and the retrieval service
both call it, and retrieval may reach the platform only from its resolver, so a
network call hidden in here would break that boundary without failing a test.
Every date is passed in: a clock read in here would make "expired" depend on the
day the suite ran.

The readings are the ones DESIGN.md 5.3 tabulates, each checked against a scratch
prototype before it was written down. A wrong reading is not cosmetic: a label
read too late keeps a stale document looking current on a credit file, and a
label read too early flags a current one.
"""
from __future__ import annotations

import ast
import pathlib
import re
from datetime import date, datetime, timedelta, timezone

import pytest

from cam.common import validity as V

ROOT = pathlib.Path(__file__).resolve().parents[1]
TYPES = ROOT / "frontend" / "src" / "api" / "types.ts"
TODAY = date(2026, 10, 30)


def rule(valid_for=1, unit="years", measured_from="period_end", code="industry_report",
         name="Industry Report", version=1) -> V.Rule:
    return V.Rule(doctype_code=code, valid_for=valid_for, unit=unit,
                  measured_from=measured_from, version=version, doctype_name=name)


# ------------------------------------------------------------- the grammar
READINGS = [
    # 1 ISO date (and a time after it)
    ("2024-12-31", "2024-12-31", "date", False, "2024-12-31"),
    ("2024-12-31T00:00:00Z", "2024-12-31", "date", False, "2024-12-31"),
    # 2 numeric, day first
    ("31/12/2024", "2024-12-31", "date", False, "31/12/2024"),
    ("31.12.2024", "2024-12-31", "date", False, "31.12.2024"),
    ("31-12-2024", "2024-12-31", "date", False, "31-12-2024"),
    # 3 day MONTH year
    ("31 Dec 2024", "2024-12-31", "date", False, "31 Dec 2024"),
    ("31-Dec-2024", "2024-12-31", "date", False, "31-Dec-2024"),
    ("31st December 2024", "2024-12-31", "date", False, "31st December 2024"),
    ("30 June 2025", "2025-06-30", "date", False, "30 June 2025"),
    ("31-Dec-24", "2024-12-31", "date", False, "31-Dec-24"),
    # 4 MONTH day, year
    ("December 31, 2024", "2024-12-31", "date", False, "December 31, 2024"),
    # 5 MONTH year
    ("Dec 2024", "2024-12-31", "month", False, "Dec 2024"),
    ("December 2024", "2024-12-31", "month", False, "December 2024"),
    ("Dec. 2024", "2024-12-31", "month", False, "Dec. 2024"),
    ("Dec-24", "2024-12-31", "month", False, "Dec-24"),
    ("Mar'25", "2025-03-31", "month", False, "Mar'25"),
    ("Mar’25", "2025-03-31", "month", False, "Mar'25"),
    # 6 numeric month
    ("2024-12", "2024-12-31", "month", False, "2024-12"),
    ("12/2024", "2024-12-31", "month", False, "12/2024"),
    # 7 quarter
    ("Q1 2025", "2025-03-31", "quarter", False, "Q1 2025"),
    ("Q2 2025", "2025-06-30", "quarter", False, "Q2 2025"),
    ("Q3 2025", "2025-09-30", "quarter", False, "Q3 2025"),
    ("Q4 2025", "2025-12-31", "quarter", False, "Q4 2025"),
    ("Q3-2025", "2025-09-30", "quarter", False, "Q3-2025"),
    ("Q3'25", "2025-09-30", "quarter", False, "Q3'25"),
    ("3Q25", "2025-09-30", "quarter", False, "3Q25"),
    ("Q3 FY25", "2025-09-30", "quarter", True, "Q3 FY25"),
    ("2025 Q3", "2025-09-30", "quarter", False, "2025 Q3"),
    ("2025Q3", "2025-09-30", "quarter", False, "2025Q3"),
    # 8 half
    ("H1 2025", "2025-06-30", "half", False, "H1 2025"),
    ("H2 2025", "2025-12-31", "half", False, "H2 2025"),
    ("1H25", "2025-06-30", "half", False, "1H25"),
    ("H2 FY2025", "2025-12-31", "half", True, "H2 FY2025"),
    ("2025 H1", "2025-06-30", "half", False, "2025 H1"),
    # 9 months to date
    ("9M 2025", "2025-09-30", "months_to_date", False, "9M 2025"),
    ("9M25", "2025-09-30", "months_to_date", False, "9M25"),
    ("6M 2025", "2025-06-30", "months_to_date", False, "6M 2025"),
    ("9MFY25", "2025-09-30", "months_to_date", True, "9MFY25"),
    # 10 fiscal year: 31 December of the (first) named year, assumed
    ("FY2024", "2024-12-31", "fiscal_year", True, "FY2024"),
    ("FY 2024", "2024-12-31", "fiscal_year", True, "FY 2024"),
    ("FY24", "2024-12-31", "fiscal_year", True, "FY24"),
    ("FY2024-25", "2024-12-31", "fiscal_year", True, "FY2024-25"),
    ("FY24/25", "2024-12-31", "fiscal_year", True, "FY24/25"),
    ("FY2024-2025", "2024-12-31", "fiscal_year", True, "FY2024-2025"),
    ("FY2025 Q1", "2025-03-31", "quarter", True, "FY2025 Q1"),
    ("FY25 Q1", "2025-03-31", "quarter", True, "FY25 Q1"),
    ("FY2025 H1", "2025-06-30", "half", True, "FY2025 H1"),
    ("FY25 H1", "2025-06-30", "half", True, "FY25 H1"),
    ("FY99", "1999-12-31", "fiscal_year", True, "FY99"),
    ("FY2042", "2042-12-31", "fiscal_year", True, "FY2042"),
    # 11 year
    ("2024", "2024-12-31", "year", False, "2024"),
    ("CY2024", "2024-12-31", "year", False, "CY2024"),
    ("2025 9M", "2025-09-30", "months_to_date", False, "2025 9M"),
    # the industry library's own labels: "<year> <host> <stem>-<6 hex>"
    ("2026 ferrum-research.example global-steel-outlook-a1b2c3", "2026-12-31", "year",
     False, "2026"),
    # a host that LOOKS like a sub-period is still a host
    ("2026 h1-research.example x-a1b2c3", "2026-12-31", "year", False, "2026"),
    ("2026 9m.example x", "2026-12-31", "year", False, "2026"),
    ("2026 q1-media.example x", "2026-12-31", "year", False, "2026"),
    ("2026 to-research.example x", "2026-12-31", "year", False, "2026"),
    # qualifiers come off the front
    ("Audited FY2024", "2024-12-31", "fiscal_year", True, "FY2024"),
    ("Annual Report 2024", "2024-12-31", "year", False, "2024"),
    ("Unaudited Q3 2025", "2025-09-30", "quarter", False, "Q3 2025"),
    ("Management accounts Sep 2025", "2025-09-30", "month", False, "Sep 2025"),
    ("Audited consolidated financial statements FY2024", "2024-12-31", "fiscal_year",
     True, "FY2024"),
    ("YE 2024", "2024-12-31", "year", False, "2024"),
    ("as at 30 June 2025", "2025-06-30", "date", False, "30 June 2025"),
    ("Year ended 31 March 2025", "2025-03-31", "date", False, "31 March 2025"),
    ("For the year ended 31 Dec 2024", "2024-12-31", "date", False, "31 Dec 2024"),
    # ranges are read by their END
    ("Jan-Jun 2026", "2026-06-30", "month", False, "Jan-Jun 2026"),
    ("Q1-Q3 2025", "2025-09-30", "quarter", False, "Q1-Q3 2025"),
    ("01/04/2024 - 31/03/2025", "2025-03-31", "date", False, "01/04/2024 - 31/03/2025"),
    ("Apr 2024 - Mar 2025", "2025-03-31", "month", False, "Apr 2024 - Mar 2025"),
    ("Apr 2025 – Mar 2026", "2026-03-31", "month", False, "Apr 2025 - Mar 2026"),
    ("from 1 Apr 2024 to 31 Mar 2025", "2025-03-31", "date", False,
     "1 Apr 2024 to 31 Mar 2025"),
    ("Statement Apr 2026 - Sep 2026", "2026-09-30", "month", False, "Apr 2026 - Sep 2026"),
    ("Apr 2026 - Sep 2026", "2026-09-30", "month", False, "Apr 2026 - Sep 2026"),
    ("2021-2024", "2024-12-31", "year", False, "2021-2024"),
    ("FY2023-FY2024", "2024-12-31", "fiscal_year", True, "FY2023-FY2024"),
    # two consecutive bare years name ONE split year, read as FY2023-24 is
    ("2023-2024", "2023-12-31", "fiscal_year", True, "2023-2024"),
    ("2023 - 2024", "2023-12-31", "fiscal_year", True, "2023 - 2024"),
    # a separator that is not followed by a period is not a range
    ("Q3 2025 - draft", "2025-09-30", "quarter", False, "Q3 2025"),
    # trailing punctuation
    ("31 Dec 2024, audited", "2024-12-31", "date", False, "31 Dec 2024"),
    ("FY2024.", "2024-12-31", "fiscal_year", True, "FY2024"),
    ("FY2024. Audited", "2024-12-31", "fiscal_year", True, "FY2024"),
    ("  FY2024  ", "2024-12-31", "fiscal_year", True, "FY2024"),
    # A hyphen after FY (review F1). The separator class was written `[ -']`, which
    # is the character RANGE space..apostrophe: it let `FY!2024` in and kept the
    # hyphen out, so an `FY-2024` annual report fell back to its receipt and read
    # valid for two more years after it had expired.
    ("FY-2024", "2024-12-31", "fiscal_year", True, "FY-2024"),
    ("FY-24", "2024-12-31", "fiscal_year", True, "FY-24"),
    ("FY-2024-25", "2024-12-31", "fiscal_year", True, "FY-2024-25"),
    ("FY–2024", "2024-12-31", "fiscal_year", True, "FY-2024"),
    ("Q1 FY-25", "2025-03-31", "quarter", True, "Q1 FY-25"),
    ("H1 FY-2025", "2025-06-30", "half", True, "H1 FY-2025"),
    ("9M FY-25", "2025-09-30", "months_to_date", True, "9M FY-25"),
    # A spaced dash between a sub-period and its year (review F2), as a month
    # already allowed (`Jan - 2026`). Without it `Q1 - 2025` was read as the
    # range "Q1 .. 2025" and dated 31 December, nine months late, with a basis
    # saying the label "names only a year".
    ("Q1 - 2025", "2025-03-31", "quarter", False, "Q1 - 2025"),
    ("Q1 – 2025", "2025-03-31", "quarter", False, "Q1 - 2025"),
    ("1Q - 2025", "2025-03-31", "quarter", False, "1Q - 2025"),
    ("H1 - 2025", "2025-06-30", "half", False, "H1 - 2025"),
    ("Q3 - FY2025", "2025-09-30", "quarter", True, "Q3 - FY2025"),
    ("9M - 2025", "2025-09-30", "months_to_date", False, "9M - 2025"),
    # ... and a range of sub-periods is still a range, read by its end
    ("H1 - H2 2025", "2025-12-31", "half", False, "H1 - H2 2025"),
    ("Q1 - Q3 2025", "2025-09-30", "quarter", False, "Q1 - Q3 2025"),
    # A sub-period of a split fiscal year, written sub-period first (review F7),
    # as `FY2024-25 Q3` already read: the calendar sub-period of the FIRST year
    # (Decided D1), which in any convention ends no later than the fiscal one.
    # Unread, these fell back to receipt; `Q3 FY2024-2025` was read as a range
    # ending 31 December 2025, fifteen months late.
    ("Q3 FY2024-25", "2024-09-30", "quarter", True, "Q3 FY2024-25"),
    ("Q3 FY24-25", "2024-09-30", "quarter", True, "Q3 FY24-25"),
    ("Q3 FY2024/25", "2024-09-30", "quarter", True, "Q3 FY2024/25"),
    ("Q3 FY2024-2025", "2024-09-30", "quarter", True, "Q3 FY2024-2025"),
    ("3Q FY2024-25", "2024-09-30", "quarter", True, "3Q FY2024-25"),
    ("H1 FY2024-25", "2024-06-30", "half", True, "H1 FY2024-25"),
    ("9M FY2024-25", "2024-09-30", "months_to_date", True, "9M FY2024-25"),
    ("Unaudited Q3 FY2024-25", "2024-09-30", "quarter", True, "Q3 FY2024-25"),
]


@pytest.mark.parametrize("label,end,form,assumed,text", READINGS)
def test_a_period_label_is_read_by_the_grammar(label, end, form, assumed, text):
    pe = V.read_period_end(label)
    assert pe is not None, f"{label!r} was not read"
    assert (pe.end.isoformat(), pe.form, pe.assumed, pe.text) == (end, form, assumed, text)


UNREADABLE = [
    "", "   ", None, "Audited",
    "undated ferrum-research.example global-steel-outlook-a1b2c3",
    # `restated` is deliberately not a qualifier: the label reads two ways
    "Restated 2023 comparatives in FY2024",
    # no FY, and row 6 reads `2024-25` as month 25: the first match decides
    "2024-25", "2024/25", "2024-13",
    "31/13/2024", "30 Feb 2025",
    # month-first numeric dates are refused (Decided D4)
    "12/31/2024", "13/2024",
    "Q5 2025", "H3 2025", "1890", "2024abc", "FY", "FY2024-26",
    # day or year? refused
    "Dec 24",
    # a range whose end has no year is never read by its start
    "Apr 2024 - Mar",
    # punctuation the `[ -']` range let in as an FY separator (review F1)
    "FY!2024", 'FY"2024', "FY#24", "FY&2024", "FY%24", "FY$2024",
    # a split fiscal year whose second year is not the next one, sub-period first
    "Q3 FY2024-26", "H1 FY2024/26",
]


@pytest.mark.parametrize("label", UNREADABLE)
def test_a_label_that_cannot_be_read_is_none(label):
    assert V.read_period_end(label) is None


def test_the_first_syntactic_match_decides():
    """`2024-13` matches the numeric-month row, and month 13 is not a month. A
    later row reading it as the year 2024 would date it from a period the label
    does not name."""
    assert V.read_period_end("2024-13") is None
    assert V.read_period_end("Apr 2024 - Mar") is None


def test_two_digit_years_pivot_at_fifty():
    assert V.read_period_end("FY49").end == date(2049, 12, 31)
    assert V.read_period_end("FY50").end == date(1950, 12, 31)


def test_an_fy_hyphen_annual_report_past_its_validity_reads_expired():
    """Review F1, the consequence: `FY-2024` under 18 months from period end
    expired on 30 June 2026. Unread, it fell back to a receipt in October 2026
    and read VALID until April 2028, with no readiness warning at all."""
    r = rule(18, "months", code="annual_report", name="Annual Report")
    v = V.assess(r, period_label="FY-2024", received="2026-10-01T09:00:00Z", today=TODAY)
    assert (v["status"], v["valid_until"], v["fallback"]) == ("expired", "2026-06-30", False)


def test_a_spaced_dash_quarter_is_dated_from_its_quarter_and_says_so():
    """Review F2, the consequence: an interim report for `Q1 - 2025` under six
    months expired on 30 September 2025. Read as a whole year it was valid until
    30 June 2026, and its basis told the officer the label named only a year."""
    r = rule(6, "months", code="interim_report", name="Interim Report")
    v = V.assess(r, period_label="Q1 - 2025", received="2025-05-01", today=date(2026, 1, 15))
    assert (v["status"], v["valid_until"]) == ("expired", "2025-09-30")
    assert v["basis"] == ("Valid for 6 months from the end of its period 'Q1 - 2025', "
                          "31 March 2025")


@pytest.mark.parametrize("label,end", [
    ("Q1 - 31 Mar 2025", date(2025, 3, 31)),
    ("Q1 - 31 March 2025", date(2025, 3, 31)),
    ("Q2 - 30 June 2025", date(2025, 6, 30)),
    ("Q3 - 30 Sep 2025", date(2025, 9, 30)),
    ("Q4 - 31 Dec 2024", date(2024, 12, 31)),
    ("H1 - 30 Jun 2025", date(2025, 6, 30)),
    ("H2 - 31 Dec 2024", date(2024, 12, 31)),
])
def test_a_quarter_then_its_end_date_reads_the_date(label, end):
    """Review V1: the F2 fix let a two-digit year follow a quarter or half
    after a spaced dash, so the 31 of `Q1 - 31 Mar 2025` was read as the year
    and the label dated 31 March 2031."""
    found = V.read_period_end(label)
    assert found is not None and found.end == end, found


def test_an_interim_report_labelled_by_its_quarter_end_date_reads_expired():
    """Review V1, the consequence: `Q4 - 31 Dec 2024` under six months expired on
    30 June 2025. Read as Q4 2031 it fell back to receipt and read valid."""
    r = rule(6, "months", code="interim_report", name="Interim Report")
    v = V.assess(r, period_label="Q4 - 31 Dec 2024", received="2026-09-01T09:00:00Z",
                 today=TODAY)
    assert (v["status"], v["valid_until"]) == ("expired", "2025-06-30")


def test_long_hostile_labels_are_read_quickly():
    """The period patterns run on free text an analyst types, on every documents
    read of a case. A pattern that backtracks badly on a long label would stall
    the case page; each of these must take milliseconds, not seconds."""
    import time
    start = time.perf_counter()
    for s in ("2024-" * 20000, "audited " * 20000 + "FY2024", "Q1-" * 20000 + "2025",
              "Q1 " + " " * 50000 + "- 2025", "Q3 FY" + "2024-" * 20000, "9M" + " -" * 30000):
        V.read_period_end(s)
    assert time.perf_counter() - start < 1.0


# ------------------------------------------------------- month arithmetic
@pytest.mark.parametrize("anchor,months,result", [
    (date(2025, 6, 30), 6, date(2025, 12, 31)),
    (date(2024, 12, 31), 18, date(2026, 6, 30)),
    (date(2025, 1, 31), 1, date(2025, 2, 28)),
    (date(2024, 1, 31), 1, date(2024, 2, 29)),
    (date(2024, 2, 29), 12, date(2025, 2, 28)),
    (date(2025, 2, 28), 12, date(2026, 2, 28)),
    (date(2025, 3, 15), 18, date(2026, 9, 15)),
    (date(2025, 4, 30), 1, date(2025, 5, 31)),
    (date(2026, 8, 1), 3, date(2026, 11, 1)),
])
def test_add_months_keeps_month_ends_month_ends(anchor, months, result):
    assert V.add_months(anchor, months) == result


@pytest.mark.parametrize("anchor,months,result", [
    (date(2026, 2, 28), 3, date(2026, 5, 28)),
    (date(2026, 2, 28), 1, date(2026, 3, 28)),
    (date(2024, 2, 29), 3, date(2024, 5, 29)),
    (date(2025, 4, 30), 1, date(2025, 5, 30)),
    # the day is still clamped to a shorter target month
    (date(2025, 1, 31), 1, date(2025, 2, 28)),
    (date(2026, 8, 31), 3, date(2026, 11, 30)),
])
def test_add_months_without_the_month_end_rule_keeps_the_day(anchor, months, result):
    assert V.add_months(anchor, months, keep_month_end=False) == result


@pytest.mark.parametrize("received,months,until", [
    ("2026-02-28T10:00:00Z", 3, "2026-05-28"),
    ("2026-02-28T10:00:00Z", 1, "2026-03-28"),
    ("2024-02-29T10:00:00Z", 3, "2024-05-29"),
    ("2025-04-30T10:00:00Z", 1, "2025-05-30"),
])
def test_a_receipt_on_a_month_end_is_not_moved_to_the_target_months_end(received, months, until):
    """Review F5. Keeping a month end a month end is right for a PERIOD end (30
    June + 6 months is the half-year end, 31 December). A receipt on the last day
    of February is not a period end: snapped, a bureau report pulled on 28
    February stayed valid until 31 May, three days past its three months, on
    every shipped received rule (AECB, CBRB, screening, web search)."""
    r = rule(months, "months", "received", code="aecb_report", name="AECB Report")
    assert V.assess(r, period_label=None, received=received, today=date(2024, 1, 1))[
        "valid_until"] == until
    # the period_end rule's receipt FALLBACK is a receipt too
    p = rule(months, "months", "period_end", code="annual_report", name="Annual Report")
    v = V.assess(p, period_label=None, received=received, today=date(2024, 1, 1))
    assert (v["fallback"], v["valid_until"]) == (True, until)


def test_a_period_end_still_stays_a_month_end():
    """The other half of F5's fix: a label naming a month end is measured as one."""
    r = rule(3, "months", code="interim_report", name="Interim Report")
    assert V.assess(r, period_label="28 Feb 2026", received=None,
                    today=date(2026, 1, 1))["valid_until"] == "2026-05-31"
    assert V.valid_until(r, date(2026, 2, 28)) == date(2026, 5, 31)
    assert V.valid_until(r, date(2026, 2, 28), period_end=False) == date(2026, 5, 28)


def test_a_library_entry_fetched_on_a_month_end_ages_from_that_day():
    """F5 on the library's receipt path: `fetched_at` is a receipt, not a period."""
    received = rule(3, "months", "received")
    fetched = datetime(2026, 2, 28, 12, 0)
    assert V.library_valid_until(received, period_year=2026, fetched_at=fetched) == date(2026, 5, 28)
    assert V.library_valid_until(rule(3, "months"), period_year=None,
                                 fetched_at=fetched) == date(2026, 5, 28)
    # the period year is still a period end
    assert V.library_valid_until(rule(2, "months"), period_year=2025,
                                 fetched_at=fetched) == date(2026, 2, 28)


def test_valid_until_is_inclusive():
    """1 Aug + 3 months: valid through 1 Nov, expired on 2 Nov."""
    r = rule(3, "months", "received", code="aecb_report", name="AECB Report")
    on = V.assess(r, period_label=None, received="2026-08-01T09:00:00Z", today=date(2026, 11, 1))
    after = V.assess(r, period_label=None, received="2026-08-01T09:00:00Z", today=date(2026, 11, 2))
    assert on["valid_until"] == "2026-11-01" and on["status"] == "expiring_soon"
    assert on["days_left"] == 0
    assert after["status"] == "expired" and after["days_left"] == -1


# ---------------------------------------------------------------- assess
def _received_rule(**kw):
    return rule(3, "months", "received", code="aecb_report", name="AECB Report", **kw)


@pytest.mark.parametrize("days_before_until,warning_days,status", [
    (31, 30, "valid"),
    (30, 30, "expiring_soon"),
    (1, 30, "expiring_soon"),
    (0, 30, "expiring_soon"),
    (-1, 30, "expired"),
    (1, 0, "valid"),
    (0, 0, "expiring_soon"),
    (1, -5, "valid"),            # a negative window is treated as 0
    (0, -5, "expiring_soon"),
])
def test_status_at_the_window_boundaries(days_before_until, warning_days, status):
    r = _received_rule()
    received = date(2026, 8, 1)
    until = V.valid_until(r, received)
    today = date.fromordinal(until.toordinal() - days_before_until)
    v = V.assess(r, period_label=None, received=received, today=today,
                 warning_days=warning_days)
    assert v["status"] == status
    assert v["days_left"] == days_before_until


def test_the_shipped_fixture_shapes_are_what_assess_returns():
    """The two fixtures the SPA tests copy (DESIGN 8.5), byte for byte."""
    expired = V.assess(rule(), period_label="FY2024", received="2026-01-05T10:00:00Z",
                       today=TODAY)
    assert expired == {
        "status": "expired", "valid_until": "2025-12-31", "days_left": -303,
        "measured_from": "period_end", "anchor": "2024-12-31", "fallback": False,
        "basis": "Valid for 1 year from the end of its period 'FY2024', taken as "
                 "31 December 2024: the label names a fiscal period but not the date "
                 "it ends, so the calendar period end is assumed",
        "rule": {"doctype_code": "industry_report", "doctype_name": "Industry Report",
                 "valid_for": 1, "unit": "years", "measured_from": "period_end",
                 "version": 1}}
    soon = V.assess(_received_rule(), period_label="FY2024",
                    received="2026-08-29T08:00:00Z", today=TODAY)
    assert soon == {
        "status": "expiring_soon", "valid_until": "2026-11-29", "days_left": 30,
        "measured_from": "received", "anchor": "2026-08-29", "fallback": False,
        "basis": "Valid for 3 months from receipt on 29 August 2026",
        "rule": {"doctype_code": "aecb_report", "doctype_name": "AECB Report",
                 "valid_for": 3, "unit": "months", "measured_from": "received",
                 "version": 1}}


@pytest.mark.parametrize("label,r,basis", [
    ("31 Dec 2024", rule(18, "months", code="annual_report", name="Annual Report"),
     "Valid for 18 months from the end of its period, 31 December 2024, as its period "
     "label states"),
    ("Q3 2025", rule(6, "months", code="interim_report", name="Interim Report"),
     "Valid for 6 months from the end of its period 'Q3 2025', 30 September 2025"),
    ("Annual Report 2025", rule(),
     "Valid for 1 year from the end of its period '2025', 31 December 2025: the label "
     "names only a year, so the year's last day is used"),
    ("FY2024", rule(2),
     "Valid for 2 years from the end of its period 'FY2024', taken as 31 December 2024: "
     "the label names a fiscal period but not the date it ends, so the calendar period "
     "end is assumed"),
    ("Q3 FY25", rule(1, "months"),
     "Valid for 1 month from the end of its period 'Q3 FY25', taken as 30 September 2025: "
     "the label names a fiscal period but not the date it ends, so the calendar period "
     "end is assumed"),
])
def test_each_period_basis_sentence(label, r, basis):
    v = V.assess(r, period_label=label, received="2026-10-01T00:00:00Z", today=TODAY)
    assert v["basis"] == basis
    assert v["measured_from"] == "period_end" and v["fallback"] is False


def test_no_label_falls_back_to_receipt_and_says_so():
    v = V.assess(rule(), period_label=None, received="2026-03-02T11:00:00Z", today=TODAY)
    assert v["fallback"] is True and v["measured_from"] == "received"
    assert v["anchor"] == "2026-03-02" and v["valid_until"] == "2027-03-02"
    assert v["basis"] == ("Valid for 1 year from receipt on 2 March 2026: it has no period "
                          "label, so the date it was received is used")
    blank = V.assess(rule(), period_label="   ", received="2026-03-02T11:00:00Z", today=TODAY)
    assert blank["basis"] == v["basis"]


def test_an_unreadable_label_is_quoted_in_the_fallback():
    v = V.assess(rule(), period_label=" Restated 2023 comparatives in FY2024 ",
                 received="2026-03-02T11:00:00Z", today=TODAY)
    assert v["fallback"] is True and v["measured_from"] == "received"
    assert v["basis"] == ("Valid for 1 year from receipt on 2 March 2026: its period label "
                          "'Restated 2023 comparatives in FY2024' could not be read as a "
                          "period, so the date it was received is used")


def test_a_period_more_than_a_year_ahead_is_not_believed():
    """`FY2042` would otherwise keep a document current for sixteen years."""
    v = V.assess(rule(), period_label="FY2042", received="2026-03-02T11:00:00Z", today=TODAY)
    assert v["fallback"] is True and v["measured_from"] == "received"
    assert v["anchor"] == "2026-03-02"
    assert v["basis"] == ("Valid for 1 year from receipt on 2 March 2026: its period label "
                          "'FY2042' names a period ending 31 December 2042, more than a "
                          "year from now, so the date it was received is used")
    # within a year of today it is believed
    near = V.assess(rule(), period_label="H1 2027", received="2026-03-02T11:00:00Z", today=TODAY)
    assert near["fallback"] is False and near["anchor"] == "2027-06-30"


def test_a_received_rule_does_not_read_the_label():
    v = V.assess(_received_rule(), period_label="31 Dec 2020", received="2026-10-01T00:00:00Z",
                 today=TODAY)
    assert v["measured_from"] == "received" and v["fallback"] is False
    assert v["anchor"] == "2026-10-01"
    assert v["basis"] == "Valid for 3 months from receipt on 1 October 2026"


@pytest.mark.parametrize("received", [
    "2026-10-01T23:59:59Z", "2026-10-01", datetime(2026, 10, 1, 23, 59, 59),
    date(2026, 10, 1),
    # a UTC calendar day (Decided D16): 03:00 in Dubai on 2 October is still
    # 1 October in UTC, which is the day the platform stored
    datetime(2026, 10, 2, 3, 0, tzinfo=timezone(timedelta(hours=4))),
    "2026-10-02T03:00:00+04:00"])
def test_received_as_a_string_a_datetime_or_a_date_gives_one_anchor(received):
    v = V.assess(_received_rule(), period_label=None, received=received, today=TODAY)
    assert v["anchor"] == "2026-10-01"


def test_no_rule_is_never_expires():
    assert V.assess(None, period_label="FY2001", received="2001-01-01", today=TODAY) is None


def test_no_anchor_at_all_is_unassessed_not_valid():
    v = V.assess(rule(), period_label="nonsense", received=None, today=TODAY)
    assert v["status"] == "unassessed"
    assert v["basis"] == "it has no readable period label and no received date"


def test_unassessed_has_exactly_the_keys_of_an_assessed_dict():
    assessed = V.assess(rule(), period_label="FY2024", received="2026-01-01", today=TODAY)
    blank = V.unassessed()
    assert set(blank) == set(assessed)
    assert blank == {"status": "unassessed", "valid_until": None, "days_left": None,
                     "measured_from": None, "anchor": None, "fallback": False,
                     "basis": V.MASTER_UNREADABLE, "rule": None}
    assert V.MASTER_UNREADABLE == ("the document validity master could not be read, so "
                                   "whether this document has expired is not known")


# ------------------------------------------------------------------ Rule
@pytest.mark.parametrize("row,months", [
    ({"doctype_code": "x", "valid_for": 120, "unit": "months", "measured_from": "received"}, 120),
    ({"doctype_code": "x", "valid_for": 10, "unit": "years", "measured_from": "period_end"}, 120),
    ({"doctype_code": "x", "valid_for": 1, "unit": "months", "measured_from": "received"}, 1),
])
def test_rule_from_payload_accepts_the_bounds(row, months):
    assert V.Rule.from_payload(row).months == months


@pytest.mark.parametrize("change", [
    {"valid_for": 0}, {"valid_for": 121, "unit": "months"}, {"valid_for": 11},
    {"unit": "days"}, {"measured_from": "issued"}, {"valid_for": "x"},
    {"valid_for": True}, {"valid_for": 1.5}, {"valid_for": None},
    {"doctype_code": ""}, {"doctype_code": None},
])
def test_rule_from_payload_refuses_a_malformed_row(change):
    """Tolerant on purpose: a bad row read off the wire is "no rule", never an
    exception in a list call."""
    row = {"doctype_code": "x", "valid_for": 1, "unit": "years",
           "measured_from": "period_end", **change}
    assert V.Rule.from_payload(row) is None


def test_rule_from_payload_none_and_non_dicts():
    assert V.Rule.from_payload(None) is None
    assert V.Rule.from_payload(["x"]) is None


def test_rule_carries_version_and_name_and_spells_its_span():
    r = V.Rule.from_payload({"doctype_code": "annual_report", "valid_for": 18,
                             "unit": "months", "measured_from": "period_end",
                             "note": "n", "version": 3, "doctype_name": "Annual Report"})
    assert (r.version, r.doctype_name, r.name, r.note) == (3, "Annual Report", "Annual Report", "n")
    assert r.span() == "18 months"
    assert rule(1).span() == "1 year" and rule(2).span() == "2 years"
    assert rule(1, "months").span() == "1 month"
    nameless = V.Rule.from_payload({"doctype_code": "x", "valid_for": 1, "unit": "years",
                                    "measured_from": "received"})
    assert nameless.name == "x" and nameless.version is None
    assert nameless.as_dict() == {"doctype_code": "x", "doctype_name": "x", "valid_for": 1,
                                  "unit": "years", "measured_from": "received",
                                  "version": None}


def test_rules_by_doctype_drops_malformed_rows_and_keeps_the_first():
    rows = [{"doctype_code": "a", "valid_for": 1, "unit": "years", "measured_from": "received"},
            {"doctype_code": "a", "valid_for": 2, "unit": "years", "measured_from": "received"},
            {"doctype_code": "b", "valid_for": 0, "unit": "years", "measured_from": "received"},
            "not a row", None]
    rules = V.rules_by_doctype(rows)
    assert set(rules) == {"a"} and rules["a"].valid_for == 1
    assert V.rules_by_doctype(None) == {}


# -------------------------------------------------------------- library
@pytest.mark.parametrize("n", range(1, 6))
def test_a_whole_years_rule_stales_exactly_what_the_setting_did(n):
    """The equivalence that lets the rule replace
    `retrieval_industry_max_age_years` without moving a single library entry
    the bank did not ask to move."""
    r = rule(n)
    for year in range(2024, 2028):
        for today in (date(year, 1, 1), date(year, 6, 30), date(year, 12, 31)):
            for period_year in range(2010, 2031):
                stale = V.library_is_stale(r, period_year=period_year, fetched_at=None,
                                           today=today)
                assert stale == (period_year < today.year - n), (n, today, period_year)


def test_an_eighteen_month_rule_stales_2024_after_june_2026_not_on_it():
    r = rule(18, "months")
    assert not V.library_is_stale(r, period_year=2024, fetched_at=None, today=date(2026, 6, 30))
    assert V.library_is_stale(r, period_year=2024, fetched_at=None, today=date(2026, 7, 1))
    assert V.library_valid_until(r, period_year=2024, fetched_at=None) == date(2026, 6, 30)


def test_library_received_and_undated_entries_age_from_fetched_at():
    received = rule(1, "years", "received")
    fetched = datetime(2025, 3, 10, 12, 0)
    assert V.library_valid_until(received, period_year=2026, fetched_at=fetched) == date(2026, 3, 10)
    assert V.library_is_stale(received, period_year=2026, fetched_at=fetched, today=TODAY)
    # period_end with no period year: the received fallback (Decided D5)
    assert V.library_valid_until(rule(), period_year=None, fetched_at=fetched) == date(2026, 3, 10)
    # no anchor at all: never stale
    assert V.library_valid_until(rule(), period_year=None, fetched_at=None) is None
    assert not V.library_is_stale(rule(), period_year=None, fetched_at=None, today=TODAY)
    assert not V.library_is_stale(received, period_year=2020, fetched_at=None, today=TODAY)


def test_min_period_year():
    assert V.min_period_year(None, today=TODAY, fallback_years=2) == 2024
    assert V.min_period_year(rule(1), today=TODAY, fallback_years=2) == 2025
    assert V.min_period_year(rule(2), today=TODAY, fallback_years=7) == 2024
    assert V.min_period_year(rule(18, "months"), today=TODAY, fallback_years=2) == 2025
    assert V.min_period_year(rule(18, "months"), today=date(2026, 6, 30), fallback_years=2) == 2024
    # a report fetched today is always received today: no period floor (D7)
    assert V.min_period_year(rule(1, "years", "received"), today=TODAY, fallback_years=2) == 2024


def test_min_period_year_agrees_with_library_is_stale():
    for months in (1, 6, 12, 18, 30, 120):
        r = rule(months, "months")
        for today in (date(2026, 1, 1), date(2026, 6, 30), TODAY, date(2026, 12, 31)):
            floor = V.min_period_year(r, today=today, fallback_years=2)
            assert not V.library_is_stale(r, period_year=floor, fetched_at=None, today=today)
            assert V.library_is_stale(r, period_year=floor - 1, fetched_at=None, today=today)


def test_the_stale_and_revived_notes():
    assert V.stale_note(rule(), until=date(2025, 12, 31), period_year=2024, fetched_at=None,
                        today=TODAY) == (
        "its validity ended on 31 December 2025: industry_report documents are valid for "
        "1 year from the end of their period (2024) under the document validity master "
        "(v1), as of 2026-10-30")
    assert V.stale_note(rule(1, "years", "received"), until=date(2026, 3, 10), period_year=2026,
                        fetched_at=datetime(2025, 3, 10, 12), today=TODAY) == (
        "its validity ended on 10 March 2026: industry_report documents are valid for "
        "1 year from receipt, and it was fetched on 10 March 2025 (document validity "
        "master v1), as of 2026-10-30")
    assert V.stale_note(rule(), until=date(2026, 3, 10), period_year=None,
                        fetched_at=datetime(2025, 3, 10, 12), today=TODAY).startswith(
        "its validity ended on 10 March 2026: industry_report documents are valid for "
        "1 year from receipt, and it was fetched on 10 March 2025")
    assert V.revived_note(rule(2, version=4), until=date(2026, 12, 31), today=TODAY) == (
        "valid again under the document validity master (v4): industry_report documents "
        "are valid for 2 years, so this one is valid until 31 December 2026, as of "
        "2026-10-30")


def test_long_date_needs_no_locale():
    assert V.long_date(date(2025, 12, 31)) == "31 December 2025"
    assert V.long_date(date(2026, 3, 2)) == "2 March 2026"


# ------------------------------------------------------- readiness warnings
AR = rule(18, "months", code="annual_report", name="Annual Report")
AECB = _received_rule()


def _doc(doc_id, filename, tags, *, party="p1", sha=None, status="ready",
         uploaded="2026-09-01T10:00:00Z"):
    return {"id": doc_id, "filename": filename, "party_id": party, "status": status,
            "sha256": sha or f"sha-{doc_id}", "uploaded_at": uploaded,
            "tags": [{"id": tid, "doctype_code": code, "period_label": label,
                      "page_range": page_range}
                     for tid, code, label, page_range in tags]}


def _dated(docs, rules, today=TODAY, window=30):
    for d in docs:
        for t in d["tags"]:
            t["validity"] = (None if d["status"] == "quarantined" else
                             V.assess(rules.get(t["doctype_code"]),
                                      period_label=t["period_label"],
                                      received=d["uploaded_at"], today=today,
                                      warning_days=window))
    return docs


def _three_years(with_2025=True):
    docs = [_doc("d1", "ar-2023.pdf", [("t1", "annual_report", "FY2023", None)],
                 uploaded="2026-09-01T10:00:00Z"),
            _doc("d2", "ar-2024.pdf", [("t2", "annual_report", "FY2024", None)],
                 uploaded="2026-09-02T10:00:00Z")]
    if with_2025:
        docs.append(_doc("d3", "ar-2025.pdf", [("t3", "annual_report", "FY2025", None)],
                         uploaded="2026-09-03T10:00:00Z"))
    return _dated(docs, {"annual_report": AR})


def test_older_annual_reports_are_superseded_by_the_newest():
    """A credit file holds several years of accounts by design. Raising FY2023
    and FY2024 as headline problems would bury the one warning that matters
    under two that do not."""
    warnings = V.readiness_warnings(_three_years(), assessed=True)
    assert [w["code"] for w in warnings] == ["document_expired", "document_expired"]
    assert [w["tag_id"] for w in warnings] == ["t1", "t2"]
    assert all(w["superseded"] for w in warnings)
    newer = {"document_id": "d3", "filename": "ar-2025.pdf", "period_label": "FY2025",
             "valid_until": "2027-06-30", "status": "valid"}
    assert all(w["superseded_by"] == newer for w in warnings)
    assert warnings[0]["text"] == (
        "ar-2023.pdf (Annual Report) expired on 30 June 2025; a newer one is on the file, "
        "ar-2025.pdf, valid until 30 June 2027. The memo is not blocked.")
    assert warnings[0]["days_left"] == -487 and warnings[0]["valid_until"] == "2025-06-30"


def test_without_a_current_report_the_newest_expired_one_is_the_headline():
    warnings = V.readiness_warnings(_three_years(with_2025=False), assessed=True)
    assert [(w["tag_id"], w["superseded"]) for w in warnings] == [("t2", False), ("t1", True)]
    assert warnings[0]["text"] == (
        "ar-2024.pdf (Annual Report) expired on 30 June 2026. Valid for 18 months from the "
        "end of its period 'FY2024', taken as 31 December 2024: the label names a fiscal "
        "period but not the date it ends, so the calendar period end is assumed. Obtain a "
        "current one if the credit policy needs it: this one stays on the file, and the "
        "memo is not blocked.")
    assert warnings[0]["superseded_by"] is None
    assert warnings[1]["text"] == (
        "ar-2023.pdf (Annual Report) expired on 30 June 2025; a newer one is on the file, "
        "ar-2024.pdf, which itself expired on 30 June 2026. The memo is not blocked.")
    assert warnings[1]["superseded_by"]["status"] == "expired"


def test_the_same_file_twice_is_one_warning():
    docs = _dated([_doc("d1", "ar.pdf", [("t1", "annual_report", "FY2023", None)], sha="same"),
                   _doc("d2", "ar copy.pdf", [("t2", "annual_report", " fy2023 ", None)],
                        sha="same", uploaded="2026-09-05T10:00:00Z")],
                  {"annual_report": AR})
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [w["tag_id"] for w in warnings] == ["t1"]


def test_two_tags_of_one_type_on_one_document_are_warned_per_tag():
    docs = _dated([_doc("d1", "pack.pdf", [("t1", "annual_report", "FY2022", "1-40"),
                                           ("t2", "annual_report", "FY2023", "41-90")])],
                  {"annual_report": AR})
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [(w["tag_id"], w["page_range"], w["period_label"]) for w in warnings] == [
        ("t1", "1-40", "FY2022"), ("t2", "41-90", "FY2023")]
    # The FY2023 part is later, but it is the SAME file: a pack does not hold a
    # newer document than itself, so neither part is marked superseded.
    assert [w["superseded"] for w in warnings] == [False, False]


def test_another_partys_newer_report_does_not_supersede():
    docs = _dated([_doc("d1", "ar-2023.pdf", [("t1", "annual_report", "FY2023", None)], party="p1"),
                   _doc("d2", "ar-2025.pdf", [("t2", "annual_report", "FY2025", None)], party="p2")],
                  {"annual_report": AR})
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [(w["tag_id"], w["superseded"]) for w in warnings] == [("t1", False)]


def test_a_newer_unreadable_document_does_not_supersede():
    docs = _dated([_doc("d1", "ar-2023.pdf", [("t1", "annual_report", "FY2023", None)]),
                   _doc("d2", "ar-2025.pdf", [("t2", "annual_report", "FY2025", None)],
                        status="no_text")],
                  {"annual_report": AR})
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [(w["tag_id"], w["superseded"]) for w in warnings] == [("t1", False)]


def test_a_document_dated_from_its_receipt_does_not_supersede_a_dated_one():
    """Review F3 (and the SPA review's first finding). A document with no period
    label, or one that cannot be read, is dated from the day it arrived: every
    repository pull, any unlabelled upload. That says when it came in, not what
    period it covers, so it is no evidence of a newer document. Counted as one,
    an old annual report uploaded today without a label folded the current
    accounts' "Obtain a current one" warning away under "a newer one is on the
    file", which was false."""
    docs = _dated([_doc("d1", "ar-fy2024.pdf", [("t1", "annual_report", "FY2024", None)],
                        uploaded="2025-05-01T00:00:00Z"),
                   _doc("d2", "annual-report.pdf", [("t2", "annual_report", None, None)],
                        uploaded="2026-10-30T00:00:00Z"),
                   _doc("d3", "restated.pdf",
                        [("t3", "annual_report", "Restated 2023 comparatives in FY2024", None)],
                        uploaded="2026-10-01T00:00:00Z")],
                  {"annual_report": AR})
    assert [d["tags"][0]["validity"]["fallback"] for d in docs] == [False, True, True]
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [(w["tag_id"], w["superseded"]) for w in warnings] == [("t1", False)]
    assert warnings[0]["text"].endswith("Obtain a current one if the credit policy needs it: "
                                        "this one stays on the file, and the memo is not "
                                        "blocked.")


def test_a_document_dated_from_its_receipt_does_not_silence_an_expiring_one():
    """F3's worse half: an expiring-soon document with a newer one is not raised
    at all, so a receipt-dated arrival made the warning disappear."""
    today = date(2026, 6, 15)
    docs = _dated([_doc("d1", "ar-fy2024.pdf", [("t1", "annual_report", "FY2024", None)],
                        uploaded="2025-05-01T00:00:00Z"),
                   _doc("d2", "ar-scan.pdf", [("t2", "annual_report", "", None)],
                        uploaded="2026-06-01T00:00:00Z")],
                  {"annual_report": AR}, today=today)
    assert docs[0]["tags"][0]["validity"]["status"] == "expiring_soon"
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [(w["tag_id"], w["code"]) for w in warnings] == [("t1", "document_expiring_soon")]


def test_superseded_by_names_the_period_dated_successor():
    """With a receipt-dated document on the file as well, the newer one named is
    the one whose PERIOD is later, never the one that merely arrived later."""
    docs = _dated([_doc("d1", "ar-fy2023.pdf", [("t1", "annual_report", "FY2023", None)],
                        uploaded="2024-04-01T00:00:00Z"),
                   _doc("d2", "ar-fy2025.pdf", [("t2", "annual_report", "FY2025", None)],
                        uploaded="2026-04-01T00:00:00Z"),
                   _doc("d3", "restated.pdf",
                        [("t3", "annual_report", "Restated 2023 comparatives in FY2024", None)],
                        uploaded="2026-09-01T00:00:00Z")],
                  {"annual_report": AR})
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [(w["tag_id"], w["superseded"]) for w in warnings] == [("t1", True)]
    assert warnings[0]["superseded_by"]["filename"] == "ar-fy2025.pdf"


def test_a_receipt_dated_document_can_itself_be_superseded():
    """The fix is one-sided on purpose: an unlabelled document's receipt is no
    later than the period it covers ends, so a document dated by a later PERIOD
    is newer than it, and the older one is collapsed as before."""
    docs = _dated([_doc("d1", "ar-scan.pdf", [("t1", "annual_report", None, None)],
                        uploaded="2024-01-15T00:00:00Z"),
                   _doc("d2", "ar-fy2025.pdf", [("t2", "annual_report", "FY2025", None)],
                        uploaded="2026-04-01T00:00:00Z")],
                  {"annual_report": AR})
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [(w["tag_id"], w["superseded"]) for w in warnings] == [("t1", True)]


def test_the_same_bytes_for_two_parties_are_warned_for_each():
    """Review F4. Intake warns and proceeds on equal bytes, so consolidated group
    accounts filed for the borrower AND the guarantor are two documents, one per
    party. Deduplicated without the party, the guarantor's copy was dropped and
    the guarantor, whose only annual report had expired, got no headline."""
    docs = _dated([_doc("d1", "group-2023.pdf", [("t1", "annual_report", "FY2023", None)],
                        party="p1", sha="X"),
                   _doc("d2", "group-2023.pdf", [("t2", "annual_report", "FY2023", None)],
                        party="p2", sha="X", uploaded="2026-09-02T10:00:00Z"),
                   _doc("d3", "ar-2025.pdf", [("t3", "annual_report", "FY2025", None)],
                        party="p1", uploaded="2026-09-03T10:00:00Z")],
                  {"annual_report": AR})
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [(w["party_id"], w["tag_id"], w["superseded"]) for w in warnings] == [
        ("p2", "t2", False), ("p1", "t1", True)]


INDUSTRY = rule()


def _library_label(year: int, host: str, stem: str, hexes: str) -> str:
    """The label the industry library gives a case's copy (`document_label`)."""
    return f"{year} {host} {stem}-{hexes}"


def test_industry_reports_on_different_subjects_do_not_supersede():
    """Review F6. An industry report has no party, so every one on a case was in
    one group, and an industry lookup can name its own industry: a 2026 cement
    outlook "superseded" the expired 2024 steel outlook, the only steel report on
    the file. Only a later edition of the SAME report (publisher and title, the
    label without its period and its hash) supersedes one."""
    docs = _dated([
        _doc("d1", "steel.pdf", [("t1", "industry_report",
                                  _library_label(2024, "steelhost.example", "gcc-steel-outlook",
                                                 "a1b2c3"), None)], party=None),
        _doc("d2", "cement.pdf", [("t2", "industry_report",
                                   _library_label(2026, "cementhost.example", "uae-cement-outlook",
                                                  "d4e5f6"), None)], party=None)],
        {"industry_report": INDUSTRY})
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [(w["tag_id"], w["superseded"]) for w in warnings] == [("t1", False)]


def test_a_later_edition_of_the_same_industry_report_still_supersedes():
    docs = _dated([
        _doc("d1", "steel-2024.pdf", [("t1", "industry_report",
                                       _library_label(2024, "steelhost.example",
                                                      "gcc-steel-outlook", "a1b2c3"), None)],
             party=None),
        _doc("d2", "steel-2026.pdf", [("t2", "industry_report",
                                       _library_label(2026, "steelhost.example",
                                                      "gcc-steel-outlook", "0f9e8d"), None)],
             party=None)],
        {"industry_report": INDUSTRY})
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [(w["tag_id"], w["superseded"]) for w in warnings] == [("t1", True)]
    assert warnings[0]["superseded_by"]["filename"] == "steel-2026.pdf"


def test_an_industry_report_labelled_only_by_its_period_supersedes_nothing():
    """`FY2024` and `2026` name no report, so nothing says the 2026 one is a later
    edition of the 2024 one: the expired report stays a headline, which is the
    side to err on."""
    docs = _dated([_doc("d1", "outlook-a.pdf", [("t1", "industry_report", "FY2024", None)],
                        party=None),
                   _doc("d2", "outlook-b.pdf", [("t2", "industry_report", "2026", None)],
                        party=None)],
                  {"industry_report": INDUSTRY})
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [(w["tag_id"], w["superseded"]) for w in warnings] == [("t1", False)]


def test_an_expiring_document_with_a_newer_valid_one_is_not_raised():
    docs = _dated([_doc("d1", "aecb-aug.pdf", [("t1", "aecb_report", None, None)],
                        uploaded="2026-08-29T10:00:00Z"),
                   _doc("d2", "aecb-oct.pdf", [("t2", "aecb_report", None, None)],
                        uploaded="2026-10-20T10:00:00Z")],
                  {"aecb_report": AECB})
    assert V.readiness_warnings(docs, assessed=True) == []


def test_order_and_the_expiring_soon_texts():
    docs = _dated([
        _doc("d1", "aecb-today.pdf", [("t1", "aecb_report", None, None)],
             party="a", uploaded="2026-07-30T10:00:00Z"),
        _doc("d2", "aecb-1.pdf", [("t2", "aecb_report", None, None)],
             party="b", uploaded="2026-07-31T10:00:00Z"),
        _doc("d3", "aecb-30.pdf", [("t3", "aecb_report", None, None)],
             party="c", uploaded="2026-08-29T10:00:00Z"),
        _doc("d4", "ar-2023.pdf", [("t4", "annual_report", "FY2023", None)], party="d"),
        _doc("d5", "ar-2024.pdf", [("t5", "annual_report", "FY2024", None)], party="d"),
        _doc("d6", "ar-2022.pdf", [("t6", "annual_report", "FY2022", None)], party="e"),
    ], {"aecb_report": AECB, "annual_report": AR})
    warnings = V.readiness_warnings(docs, assessed=True)
    assert [(w["tag_id"], w["code"], w["superseded"]) for w in warnings] == [
        ("t6", "document_expired", False),
        ("t5", "document_expired", False),
        ("t1", "document_expiring_soon", False),
        ("t2", "document_expiring_soon", False),
        ("t3", "document_expiring_soon", False),
        ("t4", "document_expired", True),
    ]
    by_tag = {w["tag_id"]: w["text"] for w in warnings}
    assert by_tag["t1"] == ("aecb-today.pdf (AECB Report) expires today, 30 October 2026. "
                            "Valid for 3 months from receipt on 30 July 2026.")
    assert by_tag["t2"] == ("aecb-1.pdf (AECB Report) expires on 31 October 2026, in 1 day. "
                            "Valid for 3 months from receipt on 31 July 2026.")
    assert by_tag["t3"] == ("aecb-30.pdf (AECB Report) expires on 29 November 2026, in 30 "
                            "days. Valid for 3 months from receipt on 29 August 2026.")
    assert all(w["severity"] == "warning" for w in warnings)


def test_quarantined_and_undated_documents_are_not_entries():
    docs = _dated([_doc("d1", "bad.pdf", [("t1", "annual_report", "FY2020", None)],
                        status="quarantined"),
                   _doc("d2", "memo.pdf", [("t2", "offer_letter", "FY2020", None)])],
                  {"annual_report": AR})
    assert V.readiness_warnings(docs, assessed=True) == []


def test_an_unread_master_is_one_warning_that_says_so():
    warnings = V.readiness_warnings(_three_years(), assessed=False)
    assert warnings == [{
        "code": "validity_unassessed", "severity": "warning", "document_id": None,
        "tag_id": None, "filename": None, "party_id": None, "doctype_code": None,
        "doctype_name": None, "period_label": None, "page_range": None,
        "valid_until": None, "days_left": None, "basis": V.MASTER_UNREADABLE,
        "superseded": False, "superseded_by": None, "text": V.UNASSESSED_TEXT}]
    assert "could not be checked" in V.UNASSESSED_TEXT


def test_every_warning_has_the_same_keys():
    keys = {frozenset(w) for w in
            V.readiness_warnings(_three_years(with_2025=False), assessed=True)
            + V.readiness_warnings([], assessed=False)}
    assert len(keys) == 1


# ------------------------------------------------------------ the guards
def test_the_module_is_pure():
    """Retrieval may call the platform only from its resolver; a network or
    database import here would let it do so from anywhere that imports this."""
    tree = ast.parse((ROOT / "src" / "cam" / "common" / "validity.py").read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
            imported |= {f"{node.module}.{a.name}" for a in node.names}
    forbidden = {"httpx", "requests", "cam.common.http", "cam.common.db", "sqlalchemy"}
    assert not {m for m in imported for f in forbidden
                if m == f or m.startswith(f + ".")}, sorted(imported)


def _ts_interface(name: str) -> tuple[set[str], dict[str, set[str]], str]:
    """(top-level keys, {key: keys of its inline object type}, body) of a TS
    interface in types.ts, comments removed."""
    text = TYPES.read_text()
    m = re.search(rf"(?:export\s+)?interface\s+{name}\s*\{{", text)
    assert m, f"interface {name} not found in types.ts"
    depth, j = 1, m.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        j += 1
    body = re.sub(r"//[^\n]*", "", re.sub(r"/\*.*?\*/", "", text[m.end():j - 1], flags=re.S))
    top: set[str] = set()
    nested: dict[str, set[str]] = {}
    stack: list[str | None] = []
    last = None
    for tok in re.finditer(r"(\w+)\??\s*:|[{}]", body):
        if tok.group(0) == "{":
            stack.append(last)
        elif tok.group(0) == "}":
            stack.pop()
        elif not stack:
            top.add(tok.group(1))
            last = tok.group(1)
        else:
            nested.setdefault(stack[-1], set()).add(tok.group(1))
    return top, nested, body


def ts_keys(name: str, inner: str | None = None) -> set[str]:
    """Keys of interface `name`, or of its property `inner` when that is an
    inline object type or names another interface."""
    top, nested, body = _ts_interface(name)
    if inner is None:
        return top
    if inner in nested:
        return nested[inner]
    ref = re.search(rf"\b{inner}\??\s*:\s*(\w+)", body)
    assert ref, f"{name}.{inner} has no object type"
    return _ts_interface(ref.group(1))[0]


def test_assess_keys_match_the_ts_interface():
    """Cross-half (DESIGN 13.4): the SPA's `DocumentValidity` is what the chip
    renders from. A key renamed on one side reaches the chip as `undefined`,
    which renders as a blank date on a credit file rather than failing."""
    v = V.assess(rule(), period_label="FY2024", received="2026-01-01", today=TODAY)
    assert ts_keys("DocumentValidity") == set(v)
    assert ts_keys("DocumentValidity", "rule") == set(v["rule"])
