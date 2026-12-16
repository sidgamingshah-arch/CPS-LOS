"""Document validity (ADR-0041): how long a document of one type stays current.

The rule is a master (`validities`, keyed by doctype code). This module holds
everything that is not fetching it: reading a period label, the month
arithmetic, the validity a tag carries, the readiness warnings, and the industry
library's staleness.

PURE, on purpose. No network, no database, no clock: `today` is always passed
in. Two services call it, and the retrieval service may reach the platform only
from its resolver (`PLATFORM_CALLERS`), so a fetch hidden in here would breach
that boundary from wherever this is imported. A clock read in here would make
"expired" depend on the moment of the call instead of the day the caller means.

Validity is COMPUTED, never stored. A date written onto a document would go
stale the moment the bank changed its rule; computing it from the published
rule and today is what makes "publish a new rule" re-date every document at
once.

Expiry FLAGS a document. Nothing here deletes, blocks or refuses one: the user's
rule for this platform is "record, don't block".
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

INDUSTRY_REPORT = "industry_report"
UNITS = ("months", "years")
MEASURED_FROM = ("period_end", "received")
MIN_MONTHS, MAX_MONTHS = 1, 120
DEFAULT_WARNING_DAYS = 30
# A period ending later than today + this is not believed. `FY2042` typed for
# `FY2024`, or a two-digit year read into the wrong century, would otherwise keep
# a document current for decades; its received date is used instead, and the
# basis says why.
FUTURE_TOLERANCE_DAYS = 366

VALID, EXPIRING_SOON, EXPIRED, UNASSESSED = "valid", "expiring_soon", "expired", "unassessed"
STATUSES = (VALID, EXPIRING_SOON, EXPIRED, UNASSESSED)
# the statuses a readiness check can say something about
_DATED = (VALID, EXPIRING_SOON, EXPIRED)

MASTER_UNREADABLE = ("the document validity master could not be read, so whether this "
                     "document has expired is not known")
UNASSESSED_TEXT = ("Document validity could not be checked: the document validity master "
                   "could not be read. No document is reported as expired, which does not "
                   "mean none has.")

_MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July",
                "August", "September", "October", "November", "December")


def long_date(d: date) -> str:
    """`31 December 2025`. Spelt out here rather than with strftime, whose month
    names follow the server's locale: a basis sentence must read the same on
    every deployment."""
    return f"{d.day} {_MONTH_NAMES[d.month - 1]} {d.year}"


# ------------------------------------------------------------------ the rule
@dataclass(frozen=True)
class Rule:
    """One published document-validity rule, as the services read it."""
    doctype_code: str
    valid_for: int
    unit: str                 # "months" | "years"
    measured_from: str        # "period_end" | "received"
    note: str = ""
    version: int | None = None
    doctype_name: str = ""    # "" -> the code is used

    @property
    def months(self) -> int:
        return self.valid_for * 12 if self.unit == "years" else self.valid_for

    @property
    def name(self) -> str:
        """What a credit officer calls the type. A code they cannot read is not
        acted on, so a warning names the doctype, and falls back to the code only
        where the doctype has no published name."""
        return self.doctype_name or self.doctype_code

    def span(self) -> str:
        singular = self.unit[:-1]
        return f"{self.valid_for} {singular if self.valid_for == 1 else self.unit}"

    def as_dict(self) -> dict:
        return {"doctype_code": self.doctype_code, "doctype_name": self.name,
                "valid_for": self.valid_for, "unit": self.unit,
                "measured_from": self.measured_from, "version": self.version}

    @classmethod
    def from_payload(cls, row: dict | None) -> "Rule | None":
        """None for None and for anything malformed: an unknown unit or basis, a
        `valid_for` that is not an int or is a bool, months outside 1..120, a
        missing doctype_code. Tolerant on purpose: a bad row read off the wire is
        "no rule", never an exception in a list call that a case page waits on.
        `doctype_name`, `note` and `version` are optional."""
        if not isinstance(row, dict):
            return None
        code, valid_for = row.get("doctype_code"), row.get("valid_for")
        unit, basis = row.get("unit"), row.get("measured_from")
        # bool is an int in Python: `true` is not one month
        if not isinstance(code, str) or not code.strip():
            return None
        if not isinstance(valid_for, int) or isinstance(valid_for, bool):
            return None
        if unit not in UNITS or basis not in MEASURED_FROM:
            return None
        months = valid_for * 12 if unit == "years" else valid_for
        if not MIN_MONTHS <= months <= MAX_MONTHS:
            return None
        version = row.get("version")
        if not isinstance(version, int) or isinstance(version, bool):
            version = None
        name, note = row.get("doctype_name"), row.get("note")
        return cls(doctype_code=code, valid_for=valid_for, unit=unit, measured_from=basis,
                   note=note if isinstance(note, str) else "", version=version,
                   doctype_name=name if isinstance(name, str) else "")


def rules_by_doctype(rows: Iterable[dict] | None) -> dict[str, Rule]:
    """{doctype_code: Rule} from the published read. Malformed rows are dropped;
    the first row for a code wins (the route returns one per code)."""
    out: dict[str, Rule] = {}
    for row in rows or []:
        parsed = Rule.from_payload(row)
        if parsed is not None and parsed.doctype_code not in out:
            out[parsed.doctype_code] = parsed
    return out


# ---------------------------------------------------------- period labels
@dataclass(frozen=True)
class PeriodEnd:
    end: date
    form: str       # "date" | "month" | "quarter" | "half" | "months_to_date" | "fiscal_year" | "year"
    text: str       # the matched expression, spacing normalised, original case
    assumed: bool   # the label names a FISCAL period whose end it does not state


class _NotADate(Exception):
    """The first syntactic match is not a real date: the label is unreadable."""


_MONTH = (r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?")
_MONTH_NO = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)}
_YY = r"\d{4}|\d{2}"
# The year after a quarter, half or nM. A two-digit one cannot be followed by a
# month name: in `Q1 - 31 Mar 2025` the 31 is the day of the quarter's end, and
# read as a year it dated the label 31 March 2031 (review V1).
_YYS = r"\d{4}|\d{2}(?![ ,.'-]*(?:" + _MONTH + r")\b)"
# After FY or CY: a space, a hyphen or an apostrophe (`FY 2024`, `FY-2024`,
# `FY'24`). The hyphen goes LAST in the class: written `[ -']` it is the range
# space..apostrophe, which let `FY!2024` in and kept `FY-2024` out, so a
# hyphenated annual report fell back to its receipt and read valid long after
# it had expired (review F1).
_FYM = r"(?:(fy|cy)[ '-]?)?"
_SUB = r"(?:[ -]?(q[1-4]|h[12]|(?:3|6|9|12)m))?"
# Between a quarter, a half or `9M` and its year: nothing, a space, a hyphen, or
# a dash with spaces round it, as a month already allows (`Jan - 2026`). Without
# the spaced dash `Q1 - 2025` was read as the range "Q1 .. 2025" and dated 31
# December, nine months late (review F2). `Q1 - Q3 2025` still reads as a
# range: no year follows the first dash.
_SUBSEP = r"(?:\s*-\s*|[ -])?"
# What may start the second half of a range.
_PS = r"(?:\d|(?:" + _MONTH + r")\b|q[1-4]|h[12]|[1-4]q|[12]h|fy|cy)"
# What may follow a period expression. A `.` only before whitespace or the end,
# and no letter or digit straight after: the library writes labels such as
# "2026 9m.example ..." and "2026 h1-research.example ...", whose host must not
# be read as a sub-period of the year.
_END = r"$|\s|[,;:)\]]|\.(?=\s|$)"
_B = r"(?=" + _END + r"|\s*-\s*" + _PS + r")"
_B_ISO = r"(?=" + _END + r"|t\d|\s*-\s*" + _PS + r")"   # an ISO date may carry a time

# Digit-free words that come before the period in labels people actually type
# ("Audited FY2024", "Annual Report 2024", "For the year ended 31 Dec 2024").
# Digit-free is the point: a qualifier cannot carry a second reading of a label.
# `restated` is deliberately absent, so "Restated 2023 comparatives in FY2024"
# stays unreadable rather than being dated from 2023.
_QUALIFIERS = (
    r"for the (?:year|period|quarter|half[- ]year|(?:three|six|nine|twelve) months) (?:ended|ending)",
    r"(?:year|period|quarter|half[- ]year|(?:three|six|nine|twelve) months) (?:ended|ending)",
    r"year end", r"period end", r"valued as at", r"valuation date", r"as at", r"as of",
    r"as on", r"ended", r"ending", r"dated", r"from", r"ye",
    r"audited", r"unaudited", r"reviewed", r"draft", r"final", r"provisional",
    r"consolidated", r"standalone", r"annual", r"interim", r"quarterly", r"half[- ]yearly",
    r"management", r"financial", r"statements?", r"accounts", r"report", r"ar", r"fs",
    r"mis", r"year",
)
_QUAL_RE = re.compile(r"^(?:" + "|".join(_QUALIFIERS) + r")(?:\s*[:\-]\s*|\s+)", re.I)
_MAX_QUALIFIERS = 8
_SEP_RE = re.compile(r"^(?:\s*-\s*|\s+(?:to|till|until|through|thru)\s+)", re.I)
_PERIOD_START = re.compile(r"^" + _PS, re.I)
_END_OK = re.compile(r"^(?:" + _END + r"|t\d)", re.I)
# A range may start with an expression that has no year of its own
# ("Jan-Jun 2026", "Q1-Q3 2025", "1 Apr to 31 Mar 2025").
_YEARLESS_START = re.compile(
    r"^(?:\d{1,2}(?:st|nd|rd|th)?[ -]?(?:" + _MONTH + r")\.?|(?:" + _MONTH + r")\.?"
    r"|q[1-4]|h[12]|[1-4]q|[12]h)(?=\s*-\s*|\s+(?:to|till|until|through|thru)\s+)", re.I)


def _year(text: str) -> int:
    """A four-digit year, or a two-digit one on a FIXED pivot (00-49 -> 20xx,
    50-99 -> 19xx). Fixed rather than relative to today so the reading of a label
    does not change with the date it is read on."""
    y = int(text)
    if len(text) == 2:
        y = 2000 + y if y <= 49 else 1900 + y
    if not 1950 <= y <= 2100:
        raise _NotADate
    return y


def _month_end(y: int, m: int) -> date:
    if not 1 <= m <= 12:
        raise _NotADate
    return date(y, m, calendar.monthrange(y, m)[1])


def _date(y: int, m: int, d: int) -> date:
    try:
        return date(y, m, d)
    except ValueError as exc:
        raise _NotADate from exc


def _sub_end(y: int, sub: str) -> tuple[date, str]:
    sub = sub.lower()
    if sub.startswith("q"):
        return _month_end(y, int(sub[1]) * 3), "quarter"
    if sub.startswith("h"):
        return _month_end(y, int(sub[1]) * 6), "half"
    return _month_end(y, int(sub[:-1])), "months_to_date"


def _fy(marker: str | None) -> bool:
    return bool(marker) and marker.lower() == "fy"


def _next_year(y: int, text: str) -> None:
    """The second year of a split fiscal year must be the next one: `FY2024-26`
    names no fiscal year, and reading it as one would date it from a guess."""
    if int(text) != ((y + 1) % 100 if len(text) == 2 else y + 1):
        raise _NotADate


def _fiscal(m) -> tuple[date, str, bool]:
    """`FY2024`, `FY2024-25`, `FY2025 Q1`. A split fiscal year is dated from 31
    December of its FIRST year (Decided D1): in any convention the split year ends
    after that date, so the document expires no later than it should."""
    y = _year(m[1])
    if m[2]:
        _next_year(y, m[2])
    if m[3]:
        end, form = _sub_end(y, m[3])
        return end, form, True
    return date(y, 12, 31), "fiscal_year", True


def _split_sub(m) -> tuple[date, str, bool]:
    """`Q3 FY2024-25`, `H1 FY24/25`, `9M FY2024-2025`: the CALENDAR sub-period of
    the split year's FIRST year, as `FY2024-25 Q3` is read. A fiscal year that
    starts in any month after January ends its quarters, halves and nine months
    later than the calendar ones, so the document expires no later than it
    should (Decided D1). Marked assumed."""
    y = _year(m[6])
    _next_year(y, m[7])
    if m[1] or m[2]:
        return _month_end(y, int(m[1] or m[2]) * 3), "quarter", True
    if m[3] or m[4]:
        return _month_end(y, int(m[3] or m[4]) * 6), "half", True
    return _month_end(y, int(m[5])), "months_to_date", True


def _calendar_year(m) -> tuple[date, str, bool]:
    y = _year(m[1])
    if m[2]:
        end, form = _sub_end(y, m[2])
        return end, form, False
    return date(y, 12, 31), "year", False


# Tried in order; the FIRST that matches the syntax, boundary included, decides
# (DESIGN 5.3). A later pattern never gets a second try at a label the first
# matched and could not date: `2024-13` is month 13, not the year 2024.
_PATTERNS = (
    (re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})" + _B_ISO, re.I),
     lambda m: (_date(_year(m[1]), int(m[2]), int(m[3])), "date", False)),
    # numeric dates are DAY first only (Decided D4): 12/31/2024 is refused
    (re.compile(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})" + _B, re.I),
     lambda m: (_date(_year(m[3]), int(m[2]), int(m[1])), "date", False)),
    (re.compile(r"(\d{1,2})(?:st|nd|rd|th)?[ -]?(" + _MONTH + r")\.?(?:[ ,-]*(\d{4})|[-'](\d{2}))"
                + _B, re.I),
     lambda m: (_date(_year(m[3] or m[4]), _MONTH_NO[m[2][:3].lower()], int(m[1])), "date", False)),
    (re.compile(r"(" + _MONTH + r")\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})" + _B, re.I),
     lambda m: (_date(_year(m[3]), _MONTH_NO[m[1][:3].lower()], int(m[2])), "date", False)),
    (re.compile(r"(" + _MONTH + r")\.?(?:[ ,-]*(\d{4})|[-'](\d{2}))" + _B, re.I),
     lambda m: (_month_end(_year(m[2] or m[3]), _MONTH_NO[m[1][:3].lower()]), "month", False)),
    (re.compile(r"(?:(\d{4})-(\d{1,2})|(\d{1,2})/(\d{4}))" + _B, re.I),
     lambda m: (_month_end(_year(m[1] or m[4]), int(m[2] or m[3])), "month", False)),
    # A sub-period of a SPLIT fiscal year, sub-period first (review F7). Before
    # the plain sub-period rows, which would match `Q3 FY2024` and then read the
    # `-25` as the end of a range: unreadable, or for `Q3 FY2024-2025` dated 31
    # December 2025, fifteen months late.
    (re.compile(r"(?:q([1-4])|([1-4])q|h([12])|([12])h|(3|6|9|12)m)" + _SUBSEP
                + r"fy[ '-]?(" + _YY + r")[-/](\d{4}|\d{2})(?!\d)" + _B, re.I),
     _split_sub),
    (re.compile(r"(?:q([1-4])" + _SUBSEP + _FYM + r"[ '-]?(" + _YYS + r")|([1-4])q" + _SUBSEP
                + _FYM + r"[ '-]?(" + _YYS + r")|(\d{4})[ -]?q([1-4]))" + _B, re.I),
     lambda m: (_month_end(_year(m[3] or m[6] or m[7]), int(m[1] or m[4] or m[8]) * 3),
                "quarter", _fy(m[2]) or _fy(m[5]))),
    (re.compile(r"(?:h([12])" + _SUBSEP + _FYM + r"[ '-]?(" + _YYS + r")|([12])h" + _SUBSEP
                + _FYM + r"[ '-]?(" + _YYS + r")|(\d{4})[ -]?h([12]))" + _B, re.I),
     lambda m: (_month_end(_year(m[3] or m[6] or m[7]), int(m[1] or m[4] or m[8]) * 6),
                "half", _fy(m[2]) or _fy(m[5]))),
    (re.compile(r"(3|6|9|12)m" + _SUBSEP + _FYM + r"[ '-]?(" + _YYS + r")" + _B, re.I),
     lambda m: (_month_end(_year(m[3]), int(m[1])), "months_to_date", _fy(m[2]))),
    (re.compile(r"fy[ '-]?(" + _YY + r")(?:[-/](\d{4}|\d{2})(?!\d))?" + _SUB + _B, re.I),
     _fiscal),
    (re.compile(r"(?:cy[ -]?)?(\d{4})" + _SUB + _B, re.I), _calendar_year),
)


def _first(s: str) -> tuple[tuple[date, str, bool], int] | None:
    """((end, form, assumed), length consumed) for the first pattern that matches
    the start of `s`; None when none does. Raises _NotADate when that first match
    is not a real date."""
    for rx, build in _PATTERNS:
        m = rx.match(s)
        if m:
            return build(m), m.end()
    return None


def _normalise(label: str) -> str:
    s = label.replace("–", "-").replace("—", "-").replace("’", "'")
    return re.sub(r"\s+", " ", s).strip()


def _strip_qualifiers(s: str) -> str:
    for _ in range(_MAX_QUALIFIERS):
        m = _QUAL_RE.match(s)
        if not m:
            break
        s = s[m.end():]
    return s


def _second_half(tail: str) -> tuple[tuple[date, str, bool], int] | None:
    """The END of a range, which must itself be a whole period expression. A range
    whose end cannot be read is unreadable, never read by its start: `Apr 2024 -
    Mar` dated from April would date it a year early."""
    second = _first(tail)
    if second is None or not _END_OK.match(tail[second[1]:]):
        return None
    return second


def read_period_end(label: str | None) -> PeriodEnd | None:
    """The end of the period a label names, or None when it names none this can
    read (the caller then uses the received date, and says so).

    Anchored at the START of the label, after digit-free qualifiers, so no label
    reads two ways (Decided D2). A range is read by its END. A year, quarter,
    half or month with no stated date is taken at its CALENDAR end, and a fiscal
    year with no date (`FY2024`) at 31 December, marked `assumed`."""
    if not label or not label.strip():
        return None
    s = _strip_qualifiers(_normalise(label))
    try:
        first = _first(s)
        if first is None:
            start = _YEARLESS_START.match(s)
            if not start:
                return None
            rest = s[start.end():]
            sep = _SEP_RE.match(rest)
            second = _second_half(rest[sep.end():])
            if second is None:
                return None
            (end, form, assumed), n = second
            return PeriodEnd(end, form, s[:start.end() + sep.end() + n], assumed)
        (end, form, assumed), n = first
        rest = s[n:]
        sep = _SEP_RE.match(rest)
        if sep and _PERIOD_START.match(rest[sep.end():]):
            second = _second_half(rest[sep.end():])
            if second is None:
                return None
            (end2, form2, assumed2), n2 = second
            text = s[:n + sep.end() + n2]
            if form == "year" and form2 == "year" and end2.year == end.year + 1:
                # Two consecutive bare years name ONE split year ("2023-2024"),
                # read as FY2023-24 is (Decided D3): conservative, as D1.
                return PeriodEnd(end, "fiscal_year", text, True)
            return PeriodEnd(end2, form2, text, assumed2)
        if not _END_OK.match(rest):
            return None
        return PeriodEnd(end, form, s[:n], assumed)
    except _NotADate:
        return None


# ---------------------------------------------------------- the arithmetic
def add_months(anchor: date, months: int, *, keep_month_end: bool = True) -> date:
    """`anchor` plus whole months, the day clamped to the target month.

    With `keep_month_end` (for a PERIOD end) a month end stays a month end (30
    June + 6 = 31 December), so a period end measured forward is still a period
    end. Without it the day is kept: a receipt on 28 February is not a period
    end, and snapped forward it kept a three-month bureau report valid until 31
    May, three days past its three months (review F5)."""
    y, m = divmod(anchor.month - 1 + months, 12)
    y, m = anchor.year + y, m + 1
    last = calendar.monthrange(y, m)[1]
    if keep_month_end and anchor.day == calendar.monthrange(anchor.year, anchor.month)[1]:
        return date(y, m, last)
    return date(y, m, min(anchor.day, last))


def valid_until(rule: Rule, anchor: date, *, period_end: bool = True) -> date:
    """The last day the document is valid on: INCLUSIVE, expired from the next.
    `period_end` says what `anchor` is: a period end keeps its month end, a
    receipt keeps its day."""
    return add_months(anchor, rule.months, keep_month_end=period_end)


def as_date(value: date | datetime | str | None) -> date | None:
    """A UTC calendar day (Decided D16), from a date, a datetime (naive = UTC, as
    the platform stores it) or an ISO string; None for anything else."""
    if value is None:
        return None
    if isinstance(value, datetime):         # before `date`: a datetime IS a date
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return as_date(datetime.fromisoformat(value.strip()))
        except ValueError:
            pass
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


# ------------------------------------------------------------ one document
def unassessed(reason: str = MASTER_UNREADABLE) -> dict:
    """The validity of a tag that could not be dated. The same keys as an
    assessed one, so a reader never has to tell a missing key from a null; and
    never `valid`, so an outage cannot read as "nothing has expired"."""
    return {"status": UNASSESSED, "valid_until": None, "days_left": None,
            "measured_from": None, "anchor": None, "fallback": False,
            "basis": reason, "rule": None}


def _basis(rule: Rule, *, pe: PeriodEnd | None, anchor: date, fallback: str | None,
           label: str) -> str:
    span = rule.span()
    if fallback is None and pe is not None:
        if pe.assumed:
            return (f"Valid for {span} from the end of its period '{pe.text}', taken as "
                    f"{long_date(pe.end)}: the label names a fiscal period but not the date "
                    "it ends, so the calendar period end is assumed")
        if pe.form == "date":
            return (f"Valid for {span} from the end of its period, {long_date(pe.end)}, as "
                    "its period label states")
        if pe.form == "year":
            return (f"Valid for {span} from the end of its period '{pe.text}', "
                    f"{long_date(pe.end)}: the label names only a year, so the year's last "
                    "day is used")
        return f"Valid for {span} from the end of its period '{pe.text}', {long_date(pe.end)}"
    head = f"Valid for {span} from receipt on {long_date(anchor)}"
    if fallback == "no_label":
        return f"{head}: it has no period label, so the date it was received is used"
    if fallback == "unreadable":
        return (f"{head}: its period label '{label}' could not be read as a period, so "
                "the date it was received is used")
    if fallback == "future":
        return (f"{head}: its period label '{label}' names a period ending "
                f"{long_date(pe.end)}, more than a year from now, so the date it was "
                "received is used")
    return head


def assess(rule: Rule | None, *, period_label: str | None,
           received: date | datetime | str | None, today: date,
           warning_days: int = DEFAULT_WARNING_DAYS) -> dict | None:
    """The validity a tag carries (DESIGN 5.5), or None when its type has no rule
    (it never expires).

    A `period_end` rule reads the label; a label that cannot be read, or that
    names a period more than a year ahead, falls back to the received date and
    the basis says so (`fallback`). A `received` rule does not read the label at
    all. `basis` is printed verbatim by the SPA, so it states every assumption
    made."""
    if rule is None:
        return None
    received_day = as_date(received)
    label = (period_label or "").strip()
    pe, fallback = None, None
    if rule.measured_from == "period_end":
        pe = read_period_end(label)
        if pe is not None and pe.end <= today + timedelta(days=FUTURE_TOLERANCE_DAYS):
            anchor, measured = pe.end, "period_end"
        else:
            anchor, measured = received_day, "received"
            fallback = "future" if pe is not None else ("unreadable" if label else "no_label")
    else:
        anchor, measured = received_day, "received"
    if anchor is None:
        return unassessed("it has no readable period label and no received date")
    until = valid_until(rule, anchor, period_end=measured == "period_end")
    days = (until - today).days
    window = max(0, int(warning_days))
    status = EXPIRED if days < 0 else EXPIRING_SOON if days <= window else VALID
    return {"status": status, "valid_until": until.isoformat(), "days_left": days,
            "measured_from": measured, "anchor": anchor.isoformat(),
            "fallback": fallback is not None,
            "basis": _basis(rule, pe=pe, anchor=anchor, fallback=fallback, label=label),
            "rule": rule.as_dict()}


# ------------------------------------------------------- readiness warnings
def _warning(**fields) -> dict:
    base = {"code": None, "severity": "warning", "document_id": None, "tag_id": None,
            "filename": None, "party_id": None, "doctype_code": None,
            "doctype_name": None, "period_label": None, "page_range": None,
            "valid_until": None, "days_left": None, "basis": MASTER_UNREADABLE,
            "superseded": False, "superseded_by": None, "text": ""}
    return {**base, **fields}


def _day(iso_text: str) -> str:
    return long_date(date.fromisoformat(iso_text))


# The industry library ends every label with "-" and six hex characters of the
# report's sha256 (retrieval `document_label`), different for each edition.
_LIBRARY_HASH = re.compile(r"-[0-9a-f]{6}$")


def _edition(label: str | None) -> str:
    """Which report an industry report's label names, its period and the
    library's hash removed: "2026 ferrum-research.example global-steel-outlook-
    a1b2c3" -> "ferrum-research.example global-steel-outlook", the same for every
    edition of that report. "" when the label names nothing but a period
    (`FY2024`), so nothing says which report it is."""
    s = _strip_qualifiers(_normalise(label or ""))
    pe = read_period_end(label)
    if pe is not None:
        s = s[len(pe.text):]          # `text` is the front of this same string
    elif s.lower().startswith("undated "):
        s = s[len("undated "):]
    return _LIBRARY_HASH.sub("", s.strip().lower()).strip()


def readiness_warnings(documents: list[dict], *, assessed: bool) -> list[dict]:
    """The case's readiness warnings about validity (DESIGN 5.6). Pure: documents
    as `Document.to_dict()` gives them, each tag already carrying `validity`.

    A credit file holds several years of accounts by design, so every expired
    document is raised but an older one with a newer one of its type on file
    (same party; for an industry report, a later edition of the same report) is
    marked `superseded`, for the SPA to collapse. An expiring-soon document with
    a newer one is not raised at all: it is not the one the memo relies on.
    Warnings only; `severity` is a constant nothing reads to block."""
    if not assessed:
        return [_warning(code="validity_unassessed", text=UNASSESSED_TEXT)]

    entries: list[dict] = []
    seen: set[tuple] = set()
    for doc in documents:
        if doc.get("status") == "quarantined":
            continue
        for tag in doc.get("tags") or []:
            v = tag.get("validity")
            if not v or v.get("status") not in _DATED:
                continue
            # The same bytes filed twice for the same PARTY under the same period
            # are one document. Not across parties: group accounts filed for the
            # borrower and for a guarantor are each party's own, and dropping one
            # copy dropped that party's only warning (review F4).
            key = (doc.get("party_id") or "", doc.get("sha256"), tag.get("doctype_code"),
                   (tag.get("period_label") or "").strip().lower())
            if key in seen:
                continue
            seen.add(key)
            entries.append({"doc": doc, "tag": tag, "v": v})

    groups: dict[tuple, list[dict]] = {}
    for i, e in enumerate(entries):
        code = e["tag"].get("doctype_code")
        e["group"] = (e["doc"].get("party_id") or "", code)
        if code == INDUSTRY_REPORT:
            # An industry report has no party, and one case can hold reports on
            # several industries: "of its type" made a 2026 cement outlook the
            # newer one of an expired steel outlook (review F6). Only a later
            # edition of the SAME report replaces one, and a report whose label
            # names no report is in a group of its own.
            e["group"] += (_edition(e["tag"].get("period_label")) or ("alone", i),)
        groups.setdefault(e["group"], []).append(e)

    def newer_than(e: dict) -> dict | None:
        # A newer document must be a READABLE one on other bytes: an unreadable
        # scan or a second page range of the same file is not a replacement. Nor
        # is one dated from its receipt because its label is missing or could not
        # be read: that says when it arrived, not what period it covers, and
        # counted as newer it folded a current "Obtain a current one" away, or
        # silenced an expiring-soon warning outright (review F3).
        later = [n for n in groups[e["group"]]
                 if n is not e and n["doc"].get("status") == "ready"
                 and n["doc"].get("sha256") != e["doc"].get("sha256")
                 and not n["v"].get("fallback")
                 and n["v"]["valid_until"] > e["v"]["valid_until"]]
        if not later:
            return None
        return max(later, key=lambda n: (n["v"]["valid_until"], n["doc"].get("uploaded_at") or "",
                                         n["tag"].get("id") or ""))

    headline, soon, older = [], [], []
    for e in entries:
        status = e["v"]["status"]
        if status == VALID:
            continue
        newer = newer_than(e)
        if status == EXPIRING_SOON:
            if newer is None:
                soon.append((e, None))
        elif newer is None:
            headline.append((e, None))
        else:
            older.append((e, newer))

    def order(pair):
        e = pair[0]
        return (e["v"]["valid_until"], e["doc"].get("filename") or "", e["tag"].get("id") or "")

    out = []
    for e, newer in sorted(headline, key=order) + sorted(soon, key=order) + sorted(older, key=order):
        doc, tag, v = e["doc"], e["tag"], e["v"]
        name = (v.get("rule") or {}).get("doctype_name") or tag.get("doctype_code")
        who = f"{doc.get('filename')} ({name})"
        until = _day(v["valid_until"])
        superseded_by = None
        if v["status"] == EXPIRING_SOON:
            code = "document_expiring_soon"
            days = v["days_left"]
            when = (f"expires today, {until}" if days == 0 else
                    f"expires on {until}, in 1 day" if days == 1 else
                    f"expires on {until}, in {days} days")
            text = f"{who} {when}. {v['basis']}."
        elif newer is None:
            code = "document_expired"
            text = (f"{who} expired on {until}. {v['basis']}. Obtain a current one if the "
                    "credit policy needs it: this one stays on the file, and the memo is "
                    "not blocked.")
        else:
            code = "document_expired"
            nv = newer["v"]
            superseded_by = {"document_id": newer["doc"].get("id"),
                             "filename": newer["doc"].get("filename"),
                             "period_label": newer["tag"].get("period_label"),
                             "valid_until": nv["valid_until"], "status": nv["status"]}
            standing = (f"which itself expired on {_day(nv['valid_until'])}"
                        if nv["status"] == EXPIRED else f"valid until {_day(nv['valid_until'])}")
            text = (f"{who} expired on {until}; a newer one is on the file, "
                    f"{newer['doc'].get('filename')}, {standing}. The memo is not blocked.")
        out.append(_warning(
            code=code, document_id=doc.get("id"), tag_id=tag.get("id"),
            filename=doc.get("filename"), party_id=doc.get("party_id"),
            doctype_code=tag.get("doctype_code"), doctype_name=name,
            period_label=tag.get("period_label"), page_range=tag.get("page_range"),
            valid_until=v["valid_until"], days_left=v["days_left"], basis=v["basis"],
            superseded=superseded_by is not None, superseded_by=superseded_by, text=text))
    return out


# ------------------------------------------------------ the industry library
def library_valid_until(rule: Rule, *, period_year: int | None,
                        fetched_at: date | datetime | None) -> date | None:
    """The last valid day of a shared-library entry. The library knows a
    report's period only as a YEAR (its publication year), taken at 31 December;
    with no period year, or under a `received` rule, it ages from when the
    library fetched it (Decided D5). None when there is nothing to measure from."""
    if rule.measured_from == "period_end" and period_year is not None:
        return valid_until(rule, date(int(period_year), 12, 31))
    fetched = as_date(fetched_at)
    # a fetch is a receipt, not a period end: it keeps its day
    return valid_until(rule, fetched, period_end=False) if fetched is not None else None


def library_is_stale(rule: Rule, *, period_year: int | None,
                     fetched_at: date | datetime | None, today: date) -> bool:
    """For N whole years from period end this is exactly `period_year <
    today.year - N`, the arithmetic `retrieval_industry_max_age_years` applied
    (pinned by test), so the rule replaces the setting without moving an entry
    the bank did not ask to move."""
    until = library_valid_until(rule, period_year=period_year, fetched_at=fetched_at)
    return until is not None and today > until


def min_period_year(rule: Rule | None, *, today: date, fallback_years: int) -> int:
    """The earliest period year an industry-report candidate may have and still
    be valid today: the lookup's `too_old` floor. With no rule, or a rule measured
    from receipt (a report fetched today is always received today, so it sets no
    period floor; Decided D7), the setting decides, exactly as before."""
    if rule is None or rule.measured_from != "period_end":
        return today.year - int(fallback_years)
    year = today.year - -(-rule.months // 12) - 1     # always too old: search upward
    while add_months(date(year, 12, 31), rule.months) < today:
        year += 1
    return year


def _master_ref(rule: Rule, *, bare: bool = False) -> str:
    tag = f"v{rule.version}" if rule.version is not None else ""
    if bare:
        return f"document validity master {tag}".strip()
    return f"the document validity master ({tag})" if tag else "the document validity master"


def stale_note(rule: Rule, *, until: date, period_year: int | None,
               fetched_at: date | datetime | None, today: date) -> str:
    """The note a library entry carries when the rule marks it stale: which rule,
    which version, measured from what, and on what day, so the mark can be
    explained after the rule has changed again."""
    head = (f"its validity ended on {long_date(until)}: {rule.doctype_code} documents are "
            f"valid for {rule.span()}")
    if rule.measured_from == "period_end" and period_year is not None:
        return (f"{head} from the end of their period ({period_year}) under "
                f"{_master_ref(rule)}, as of {today.isoformat()}")
    fetched = as_date(fetched_at)
    when = long_date(fetched) if fetched is not None else "an unknown date"
    return (f"{head} from receipt, and it was fetched on {when} "
            f"({_master_ref(rule, bare=True)}), as of {today.isoformat()}")


def revived_note(rule: Rule, *, until: date, today: date) -> str:
    return (f"valid again under {_master_ref(rule)}: {rule.doctype_code} documents are "
            f"valid for {rule.span()}, so this one is valid until {long_date(until)}, as of "
            f"{today.isoformat()}")
