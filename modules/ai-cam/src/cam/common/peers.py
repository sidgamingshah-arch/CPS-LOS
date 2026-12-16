"""Portfolio peers: the audited ratios of borrowers the bank has signed memos for,
set beside a new memo's obligor (ADR-0050).

The owner's decisions (2026-11-15), which every rule here serves:

  - peers are NAMED, and everyone who can read the memo sees them;
  - only SIGNED memos count, the latest one per borrower, and its latest audited
    year must have ended within 24 months;
  - at least three peers, widening from the industry to its sector when the
    industry has fewer;
  - audited figures only: never an interim, forecast or covenant figure;
  - no change to the template: the comparison sits at the end of each obligor's
    Financial Analysis block, written by the platform after the section's checks;
  - portfolio peers only: nothing from an industry report or the internet.

Pure, deliberately. It reads text and rows and returns text and rows, so the rules
are tested against fixed inputs. The output service stores what it reads from a
signed memo; orchestration chooses the peers when a run starts and the worker
writes the block; both call into here and nothing here calls out.
"""
from __future__ import annotations

import calendar
import math
import re
import statistics
import unicodedata
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from . import structure

#: The one section the comparison sits in, and the one it is read from.
SECTION_CODE = "p2_financial_analysis"
#: The fewest peers a comparison is drawn from, and the fewest figures a median is.
MIN_PEERS = 3
#: How recent a peer's latest audited year must be, in months before the run.
WINDOW_MONTHS = 24
#: The most peers one table lists.
MAX_LISTED = 8

HEADING = "Portfolio Peer Comparison"
#: The last row of the table: each cell is the median, the peers it is taken over in
#: brackets.
MEDIAN_ROW = "Peer median (number of peers)"
#: The first header cell of the platform's table. `structure.verify` leaves a table
#: headed so out of every count, so the section's contract still sees one table
#: per obligor.
TABLE_HEAD = structure.PEER_TABLE_HEAD

# --------------------------------------------------------------------------- measures
#: code, the table's column, the sentence's words, unit, which way is stronger.
METRICS = (
    ("revenue", "Revenue (USD'M)", "revenue", "amount", None),
    ("ebitda_margin", "EBITDA margin", "EBITDA margin", "pct", "higher"),
    ("gross_leverage", "Gross leverage (x)", "gross leverage", "x", "lower"),
    ("net_leverage", "Net leverage (x)", "net leverage", "x", "lower"),
    ("interest_cover", "Interest cover (x)", "interest cover", "x", "higher"),
    ("dscr", "DSCR (x)", "debt service cover", "x", "higher"),
    ("gearing", "Gearing (x)", "gearing", "x", "lower"),
    ("wc_days", "WC days", "working capital days", "days", "lower"),
)
_UNIT = {code: unit for code, _c, _w, unit, _b in METRICS}

#: Row labels of a Financial Analysis table: the label the prompt fixes, matched on
#: its opening words once case and decoration are gone, or a name banks commonly
#: give the same row, matched whole (a bracketed note after it allowed). EBITDA
#: is matched whole: a sector sub-row such as "– EBITDA margin" must never stand
#: in for it, and no indented sub-row is ever read as a main row. A row takes the
#: first measure it matches, in this order: `Net debt / EBITDA` is net leverage
#: before `debt / EBITDA` could make it gross, and `Total debt / EBITDA` is
#: leverage, not total debt.
_ROWS = (
    ("revenue", "sales revenue",
     r"total revenues?|net revenues?|operating revenues?|revenues?|net sales|sales|turnover",
     "amount"),
    ("ebitda", None, r"ebitda|reported ebitda|adjusted ebitda", "amount"),
    ("net_profit", "net profit", r"net income|profit after tax|net profit after tax|pat",
     "amount"),
    ("net_leverage", "net leverage", r"net debt\s*/\s*ebitda|net debt to ebitda", "x"),
    ("gross_leverage", "gross leverage",
     r"(?:total |gross )?debt\s*/\s*ebitda|(?:total |gross )?debt to ebitda", "x"),
    ("total_debt", "total debts",
     r"total debt|total borrowings|gross debt|total external debt", "amount"),
    ("interest_cover", "interest cover",
     r"interest coverage(?: ratio)?|icr|ebitda\s*/\s*interest(?: expense)?", "x"),
    ("dscr", "debt service cover", r"dscr|debt service coverage(?: ratio)?", "x"),
    ("gearing", "gearing",
     r"total liabilities\s*/\s*(?:total )?equity|total liabilities to (?:total )?equity"
     r"|tol\s*/\s*tnw", "x"),
    ("wc_days", "working capital days",
     r"net working capital days|working capital cycle(?: days)?|cash conversion cycle(?: days)?"
     r"|n?wc days", "days"),
)
_ROW_NAMES = {code: re.compile(r"^(?:" + names + r")(?:\s*\([^)]*\))*\s*(?:x|days)?\s*$")
              for code, _prefix, names, _unit in _ROWS}
#: An indented sub-row: "– EBITDA margin", "- Sales volume", "• Net debt".
_SUB_ROW = re.compile(r"^\s*[–—\-•*·]")

#: Words that make a column something other than a plain audited year.
_NOT_PLAIN_AUDITED = ("unaudited", "interim", "forecast", "projected", "projection",
                      "budget", "annualised", "annualized", "estimate", "pro forma",
                      "pro-forma", "proforma", "management", "latest")

_FY = re.compile(r"\bFY\s*['’\-]?\s*(\d{4}|\d{2})(?!\d)", re.I)
#: A split year, `FY2023/24`, `2023-24`, `FY 23/24`: the year it ends in is the second.
_SPLIT_FY = re.compile(r"(?<!\d)((?:19|20)?\d{2})\s*[/\-–]\s*((?:19|20)?\d{2})(?!\d)")
_YEAR = re.compile(r"\b(19\d{2}|20\d{2})\b")
#: The first header cell of a financial table: a currency and a unit, as `USD'M`,
#: `AED 000`, `(SAR mn)` or `Amounts in USD millions`. The unit scales amounts to
#: millions of that currency; ratios and days have no unit to scale.
_AMOUNT_HEAD = re.compile(
    r"^(?:\(|(?:all\s+)?(?:amounts?\s+|figures\s+)?in\s+)?\s*([a-z]{3})\s*['’]?\s*"
    r"(m|mn|mm|mio|millions?|'?000s?|thousands?|k|bn|billions?)\s*\)?$", re.I)
_SCALE = {"m": Decimal(1), "mn": Decimal(1), "mm": Decimal(1), "mio": Decimal(1),
          "million": Decimal(1), "millions": Decimal(1), "000": Decimal("0.001"),
          "000s": Decimal("0.001"), "thousand": Decimal("0.001"),
          "thousands": Decimal("0.001"), "k": Decimal("0.001"), "bn": Decimal(1000),
          "billion": Decimal(1000), "billions": Decimal(1000)}
#: A month, as a word or its first three letters.
_MONTH_WORD = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
               r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_MONTH_IN_LABEL = re.compile(r"\b" + _MONTH_WORD + r"\b", re.I)
_MONTH_YEAR = re.compile(r"\b" + _MONTH_WORD + r"[\s'’\-]*((?:19|20)\d{2}|\d{2})\b", re.I)
_DATE_NUMERIC = re.compile(r"\b(\d{1,2})[/.\-](\d{1,2})[/.\-]((?:19|20)?\d{2})\b")
_DATE_ISO = re.compile(r"\b((?:19|20)\d{2})-(\d{2})-(\d{2})\b")
#: A sentence that states when the financial year ends.
_YEAR_END_PHRASE = re.compile(
    r"\b(?:(?:financial|fiscal|accounting)\s+)?(?:year|fy)[\s\-]*(?:end(?:ed|ing|s)?|close[sd]?)"
    r"\s*(?:on|at|:)?\s*(?:\d{1,2}(?:st|nd|rd|th)?\s+)?" + _MONTH_WORD + r"\b"
    r"|\bfye\s*:?\s*(?:\d{1,2}(?:st|nd|rd|th)?\s+)?" + _MONTH_WORD + r"\b", re.I)
#: A period that is not a full year: never the source of a year-end.
_PART_YEAR = re.compile(r"\b(?:h[12]|q[1-4]|half|quarter|interim|months?|ytd|9m|6m|3m)\b",
                        re.I)
_PARTY_HEADING = re.compile(r"^#{3}\s+(.+?)\s*#*\s*$")
_LIST_LINE = re.compile(r"^\s*(?:[|#]|[-*•]\s|\d+[.)]\s)")

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December")


#: Legal forms a borrower's name may carry or drop from one memo to the next, taken
#: off its end before names are compared: `Alpha Trading LLC`, `Alpha Trading
#: L.L.C.` and `Alpha Trading` are one borrower. Only forms of incorporation:
#: `Holdings`, `Group` or `Industries` name a different entity and stay.
_LEGAL_FORMS = (
    "llc", "l l c", "fz llc", "fzllc", "fze", "fzco", "fzc", "ltd", "limited", "plc",
    "pjsc", "psc", "pjs", "saog", "saoc", "sao", "sae", "wll", "w l l", "bsc", "bsc c",
    "qpsc", "qsc", "kscc", "ksc", "kscp", "est", "establishment", "co", "company", "inc",
    "incorporated", "corp", "corporation", "sa", "ag", "gmbh", "bv", "nv", "spa", "srl",
    "pte", "pvt", "private", "lp", "llp")
_LEGAL_TAIL = re.compile(r"(?:\s(?:" + "|".join(
    re.escape(form) for form in sorted(_LEGAL_FORMS, key=len, reverse=True)) + r"))+$")


def party_key(name: str) -> str:
    """One borrower however its name is typed: `ABC L.L.C.` is `ABC LLC` is `ABC`.

    Case, `&`, dots, punctuation and a trailing legal form are not the name. A
    name that is nothing but a legal form keeps it, so it is never empty."""
    text = unicodedata.normalize("NFKC", name or "").casefold().replace("&", " and ")
    text = re.sub(r"[^\w\s]", " ", text.replace(".", ""))
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^the\s", "", text)
    bare = _LEGAL_TAIL.sub("", " " + text).strip()
    return bare or text


def customer_ref_key(ref: str | None) -> str:
    """The bank's customer identifier, compared without case, spaces or dashes."""
    return re.sub(r"[\s\-_./]", "", unicodedata.normalize("NFKC", ref or "")).casefold()


def same_borrower(a: dict, b: dict) -> bool:
    """Whether two rows (or parties) are one borrower.

    The bank's customer identifier decides when both carry one: equal is one
    borrower whatever the names say, different is two whatever they say. Where
    either lacks one, the names do, as `party_key` compares them."""
    ref_a, ref_b = customer_ref_key(a.get("customer_ref")), customer_ref_key(b.get("customer_ref"))
    if ref_a and ref_b:
        return ref_a == ref_b
    return (party_key(a.get("party_name") or a.get("name") or "")
            == party_key(b.get("party_name") or b.get("name") or ""))


def _century(digits: str, like: str = "") -> int:
    year = int(digits)
    if len(digits) == 2:
        if len(like) == 4:
            year += int(like) // 100 * 100
            return year + 100 if year < int(like) else year
        year += 2000 if year < 70 else 1900
    return year


def fiscal_year(label: str) -> int | None:
    """The year a column header names: FY24, FY 2024, FY'24, FY-24 or 2024. A
    split year (`FY2023/24`, `2023-24`) is the year it ends in."""
    split = _SPLIT_FY.search(label or "")
    if split:
        first, second = split.group(1), split.group(2)
        start, end = _century(first), _century(second, first if len(first) == 4 else "")
        if end == start + 1:
            return end
    match = _FY.search(label or "")
    if match:
        digits = match.group(1)
        year = int(digits)
        if len(digits) == 2:
            year += 2000 if year < 70 else 1900
        return year
    match = _MONTH_YEAR.search(label or "")     # Mar-24, Dec 2024, Mar'24
    if match:
        return _century(match.group(2))
    match = _YEAR.search(label or "")
    return int(match.group(1)) if match else None


def audited_column(header: list[str]) -> tuple[int, str, int] | None:
    """`(index, label, year)` of the right-most plainly audited year, or None."""
    for index in range(len(header) - 1, 0, -1):
        label = header[index]
        low = label.lower()
        if "audited" not in low or any(word in low for word in _NOT_PLAIN_AUDITED):
            continue
        year = fiscal_year(label)
        if year:
            return index, label, year
    return None


def _label(cell: str) -> str:
    text = (cell or "").replace(" ", " ")
    text = re.sub(r"^[^0-9A-Za-z]+", "", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def amount_head(cell: str) -> tuple[str, Decimal] | None:
    """`(currency, scale to millions)` of a financial table's first header cell,
    or None when the cell is not a currency and a unit: `USD'M` is `("USD", 1)`,
    `AED'000` is `("AED", 0.001)`."""
    match = _AMOUNT_HEAD.fullmatch((cell or "").strip())
    if not match:
        return None
    unit = match.group(2).lower().lstrip("'")
    return match.group(1).upper(), _SCALE.get(unit, Decimal(1))


def _is_fa_table(table: dict) -> bool:
    head = table.get("header") or []
    return bool(head) and amount_head(head[0]) is not None


def _row_code(cell: str) -> str | None:
    """The measure a row label names, or None (an indented sub-row names none)."""
    if _SUB_ROW.match(cell or ""):
        return None
    label = _label(cell)
    for code, prefix, _names, _unit in _ROWS:
        if (label == "ebitda" if prefix is None and code == "ebitda"
                else prefix is not None and label.startswith(prefix)):
            return code
        if _ROW_NAMES[code].match(label):
            return code
    return None


def _figures(table: dict, column: int, scale: Decimal = Decimal(1)) -> dict[str, str]:
    found: dict[str, Decimal] = {}
    units = {code: unit for code, _p, _n, unit in _ROWS}
    for row in table.get("rows") or []:
        if not row:
            continue
        code = _row_code(row[0])
        if code is None or code in found:
            continue
        cell = row[column] if column < len(row) else ""
        value = structure.parse_number(cell)
        if value is None:
            found.setdefault(code, None)  # the row is there: a later look-alike is not it
            continue
        if units[code] == "x" and "%" in cell:
            value = value / 100      # a gearing of 180% is a multiple of 1.8
        elif units[code] == "amount" and scale != 1:
            value = value * scale    # AED'000 to AED'M
        found[code] = value
    found = {code: value for code, value in found.items() if value is not None}
    revenue, ebitda = found.get("revenue"), found.get("ebitda")
    if revenue is not None and ebitda is not None and revenue > 0:
        found["ebitda_margin"] = (ebitda / revenue * 100).quantize(
            Decimal("0.1"), rounding=ROUND_HALF_UP)
    return {code: _plain(value) for code, value in found.items()}


def _plain(value: Decimal) -> str:
    text = format(value, "f")
    if "." in text and value == value.to_integral_value() and value.as_tuple().exponent < -2:
        text = text.rstrip("0").rstrip(".")
    return text


def _basis(text: str, table_line: int) -> str:
    """Consolidated or standalone, from the lines just above the table."""
    lines = text.split("\n")[: max(0, table_line - 1)]
    near = [line for line in reversed(lines) if line.strip()][:3]
    for line in near:
        low = line.lower()
        if "consolidated" in low:
            return "consolidated"
        if "standalone" in low or "stand-alone" in low or "stand alone" in low:
            return "standalone"
    return ""


def _month(word: str) -> int:
    return [m[:3].lower() for m in MONTHS].index(word[:3].lower()) + 1


def _numeric_month(text: str, year: int) -> int | None:
    """The month of a date written in figures whose year is `year`: `31/03/2024`,
    `31.03.24` (day first, as the bank writes dates) or `2024-03-31`."""
    for match in _DATE_ISO.finditer(text):
        if int(match.group(1)) == year and 1 <= int(match.group(2)) <= 12:
            return int(match.group(2))
    for match in _DATE_NUMERIC.finditer(text):
        if _century(match.group(3)) == year and 1 <= int(match.group(2)) <= 12 \
                and int(match.group(1)) >= 28:
            return int(match.group(2))
    return None


def year_end(label: str, text: str = "", periods: list[str] | None = None,
             year: int | None = None) -> tuple[int, str]:
    """`(month, basis)`: when the obligor's financial year ends, and whether a
    source `stated` it or it is `assumed` to be December.

    In order: the audited column's own header (`FY Mar-24 Audited`, `Audited
    31-Mar-2024`); a sentence of the block that says when the year ends (`year
    ended 31 March 2024`, `FYE: March`); the periods of the facts extracted for
    the block's section (`year ended 31 March 2024`, `31/03/2024`), the month
    most of them give for that year, part-year periods left out. A tie between
    two months states nothing."""
    month = _MONTH_IN_LABEL.search(label or "")
    if month:
        return _month(month.group(1)), "stated"
    if year and (found := _numeric_month(label or "", year)):
        return found, "stated"
    phrase = _YEAR_END_PHRASE.search(text or "")
    if phrase:
        word = next(g for g in phrase.groups() if g)
        return _month(word), "stated"
    counts: dict[int, int] = {}
    for period in periods or []:
        period = str(period or "")
        if not period or _PART_YEAR.search(period) or (year and str(year) not in period
                                                       and f"{year % 100:02d}" not in period):
            continue
        word = _MONTH_IN_LABEL.search(period)
        found = _month(word.group(1)) if word else (_numeric_month(period, year)
                                                    if year else None)
        if found:
            counts[found] = counts.get(found, 0) + 1
    if counts:
        best = max(counts.values())
        months = [m for m, n in counts.items() if n == best]
        if len(months) == 1:
            return months[0], "stated"
    return 12, "assumed"


def read_block(text: str, periods: list[str] | None = None) -> tuple[dict | None, str]:
    """One obligor's latest audited figures from its Financial Analysis block.

    `periods` are the periods of the facts extracted for the block, read for the
    year-end when the block itself does not say it. Returns `(reading, "")` or
    `(None, reason)`, the reason one of `no_table`, `no_audited_year` or
    `no_figures`."""
    table = next((t for t in structure.parse_tables(text or "") if _is_fa_table(t)), None)
    if table is None:
        return None, "no_table"
    currency, scale = amount_head(table["header"][0]) or ("USD", Decimal(1))
    column = audited_column(table["header"])
    if column is None:
        return None, "no_audited_year"
    index, label, year = column
    figures = _figures(table, index, scale)
    if not figures:
        return None, "no_figures"
    month, basis = year_end(label, without_blocks(text), periods, year)
    return {"basis": _basis(text, table["line"]), "column": label, "fiscal_year": year,
            "currency": currency, "year_end_month": month, "year_end_basis": basis,
            "figures": figures}, ""


def split_blocks(content: str, party_names: list[str]) -> list[tuple[str | None, str]]:
    """A section's party blocks: `[(heading, text)]`.

    A per-party section is joined as `### {party}` blocks. Only a heading that
    names a party starts one, so a `###` sub-heading the drafter wrote stays in its
    party's block. With no party heading the section is one block, `(None, text)`."""
    keys = {party_key(n) for n in party_names if n}
    lines = (content or "").split("\n")
    starts = []
    for index, line in enumerate(lines):
        match = _PARTY_HEADING.match(line)
        if match and party_key(match.group(1)) in keys:
            starts.append((index, match.group(1).strip()))
    if not starts:
        return [(None, content)]
    blocks = []
    for n, (index, name) in enumerate(starts):
        end = starts[n + 1][0] if n + 1 < len(starts) else len(lines)
        blocks.append((name, "\n".join(lines[index + 1:end])))
    return blocks


def read_section(content: str, party_names: list[str], borrower_name: str,
                 periods: dict[str, list[str]] | None = None) -> tuple[list[dict], list[dict]]:
    """Every obligor's reading in a signed Financial Analysis section.

    Returns `(rows, skipped)`. A section with no party heading belongs to the
    memo's borrower, unless it holds more than one financial table: then which
    table is whose cannot be told, and none is taken. `periods` are the periods
    of the facts behind each block, by `party_key` (`""` for a one-block
    section), read for a year-end the block does not state."""
    periods = periods or {}
    blocks = split_blocks(content, party_names)
    if blocks == [(None, content)]:
        tables = [t for t in structure.parse_tables(content or "") if _is_fa_table(t)]
        if len(tables) > 1:
            return [], [{"party_name": "", "reason": "tables_without_party_headings"}]
        blocks = [(borrower_name, content)]
    rows, skipped = [], []
    for name, text in blocks:
        reading, reason = read_block(text, periods.get(party_key(name or ""))
                                     or (periods.get("") if len(blocks) == 1 else None))
        if reading is None:
            skipped.append({"party_name": name or "", "reason": reason})
        else:
            rows.append({"party_name": name or "", "party_key": party_key(name or ""),
                         **reading})
    return rows, skipped


# ------------------------------------------------------------------------ choosing
def window_start(as_of: date, months: int) -> date:
    """The day `months` before `as_of`, the day clamped to the month's last."""
    total = as_of.year * 12 + (as_of.month - 1) - months
    year, month = divmod(total, 12)
    month += 1
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    last = (nxt - date.resolution).day
    return date(year, month, min(as_of.day, last))


def _year_end(row: dict) -> date | None:
    """The last day of the row's audited year: its stated month's, else December's."""
    try:
        year = int(row.get("fiscal_year"))
        month = int(row.get("year_end_month") or 12)
        if not 1 <= month <= 12:
            month = 12
        return date(year, month, calendar.monthrange(year, month)[1])
    except (TypeError, ValueError):
        return None


def borrower_groups(rows: list[dict]) -> list[list[dict]]:
    """The rows of each borrower, as `same_borrower` tells borrowers apart.

    Rows carrying the bank's customer identifier group by it. A row without one
    joins the one identified borrower its name matches; with no identified
    borrower of that name it groups with the other unidentified rows of the name;
    and where two identified borrowers share its name it cannot be told whose it
    is, and is left out rather than guessed."""
    by_ref: dict[str, list[dict]] = {}
    names_to_refs: dict[str, set[str]] = {}
    for row in rows:
        ref = customer_ref_key(row.get("customer_ref"))
        if ref:
            by_ref.setdefault(ref, []).append(row)
            names_to_refs.setdefault(party_key(row.get("party_name") or ""), set()).add(ref)
    by_name: dict[str, list[dict]] = {}
    for row in rows:
        if customer_ref_key(row.get("customer_ref")):
            continue
        key = party_key(row.get("party_name") or "")
        refs = names_to_refs.get(key, set())
        if len(refs) == 1:
            by_ref[next(iter(refs))].append(row)
        elif not refs:
            by_name.setdefault(key, []).append(row)
    return list(by_ref.values()) + list(by_name.values())


def _newest(rows: list[dict]) -> dict:
    return max(rows, key=lambda r: (r.get("signed_at") or "", r.get("cam_id") or ""))


def latest_per_borrower(rows: list[dict]) -> list[dict]:
    """The row of each borrower's newest signed memo."""
    return [_newest(group) for group in borrower_groups(rows)]


def is_party_of(row: dict, parties: list[dict]) -> bool:
    """Whether a peer row is one of this transaction's own parties."""
    return any(same_borrower(row, party) for party in parties)


def peer_group(rows: list[dict], *, industry_code: str, sector_code: str, case_id: str,
               exclude_keys: set[str], as_of: date, window_months: int = WINDOW_MONTHS,
               min_peers: int = MIN_PEERS, exclude_parties: list[dict] | None = None) -> dict:
    """The peers one obligor is compared with.

    Out first: this transaction's own memos and any party of it, by customer
    identifier where both carry one and else by name (`exclude_parties`, each
    `{name, customer_ref}`; `exclude_keys` are names alone). Then each borrower's
    latest signed memo, and only if its audited year ended within the window:
    on the last day of the month its year ends in, December where no source
    stated one. The industry when it has `min_peers`, else the sector, else
    none."""
    start = window_start(as_of, window_months)
    parties = list(exclude_parties or [])
    kept = [r for r in rows if r.get("case_id") != case_id
            and party_key(r.get("party_name") or "") not in exclude_keys
            and not is_party_of(r, parties)]
    latest = [r for r in latest_per_borrower(kept)
              if (_year_end(r) or date.min) >= start]
    # a case filed at the first level names its industry as both codes (D-24):
    # its peers are the industry's, sub-industries and all
    first_level = bool(industry_code) and industry_code == sector_code
    in_industry = [r for r in latest if industry_code and not first_level
                   and r.get("industry_code") == industry_code]
    if len(in_industry) >= min_peers:
        return {"level": "industry", "candidates": in_industry, "reason": "",
                "eligible": len(in_industry)}
    in_sector = [r for r in latest if sector_code and r.get("sector_code") == sector_code]
    if len(in_sector) >= min_peers:
        return {"level": "sector", "candidates": in_sector, "reason": "",
                "eligible": len(in_sector)}
    return {"level": "", "candidates": [], "reason": "fewer_than_min", "eligible": 0}


def _decimal(value) -> Decimal | None:
    try:
        return Decimal(str(value))
    except Exception:
        return None


def listed_peers(candidates: list[dict], subject_revenue: Decimal | None,
                 max_listed: int = MAX_LISTED) -> list[dict]:
    """The peers the table lists: nearest in revenue first, else newest first."""
    ordered = sorted(candidates, key=lambda r: r.get("party_name") or "")
    ordered = sorted(ordered, key=lambda r: r.get("signed_at") or "", reverse=True)
    if subject_revenue is not None and subject_revenue > 0:
        def distance(row: dict) -> tuple[int, float]:
            revenue = _decimal((row.get("figures") or {}).get("revenue"))
            if revenue is None or revenue <= 0:
                return (1, 0.0)
            return (0, abs(math.log(float(revenue) / float(subject_revenue))))
        ordered = sorted(ordered, key=distance)
    return ordered[:max_listed]


def medians(listed: list[dict]) -> dict[str, tuple[Decimal, int]]:
    """`code -> (median, peers)` for each measure at least `MIN_PEERS` peers report."""
    out: dict[str, tuple[Decimal, int]] = {}
    for code, *_rest in METRICS:
        values = [v for v in (_decimal((p.get("figures") or {}).get(code)) for p in listed)
                  if v is not None]
        if len(values) >= MIN_PEERS:
            out[code] = (statistics.median(values), len(values))
    return out


# ------------------------------------------------------------------------ writing
def fmt(code: str, value) -> str:
    """A figure as the table prints it, and as every sentence quotes it."""
    number = _decimal(value)
    if number is None:
        return "–"
    unit = _UNIT.get(code, "amount")
    if unit == "x":
        return f"{number.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):.2f}x"
    if unit == "pct":
        return f"{number.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP):.1f}%"
    if unit == "days":
        return f"{number.quantize(Decimal('1'), rounding=ROUND_HALF_UP):.0f}"
    return f"{number.quantize(Decimal('0.1'), rounding=ROUND_HALF_UP):,.1f}"


def _fy(year, month=None, basis: str = "") -> str:
    """`FY24`, or `FY24 (Mar)` where a source stated a year ending other than in
    December."""
    try:
        label = f"FY{int(year) % 100:02d}"
    except (TypeError, ValueError):
        return "–"
    try:
        month = int(month or 12)
    except (TypeError, ValueError):
        month = 12
    if basis == "stated" and 1 <= month <= 11:
        label += f" ({MONTHS[month - 1][:3]})"
    return label


def _cell(text: str) -> str:
    return (text or "").replace("|", "/").replace("\n", " ").strip()


def _day(as_of: date) -> str:
    return f"{as_of.day} {MONTHS[as_of.month - 1]} {as_of.year}"


def _table(subject: str, reading: dict, listed: list[dict],
           med: dict[str, tuple[Decimal, int]], currency: str = "USD") -> str:
    head = [TABLE_HEAD, "FY"] + [f"Revenue ({currency}'M)" if code == "revenue" else column
                                 for code, column, *_r in METRICS]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]

    def line(name: str, row: dict) -> str:
        cells = [_cell(name), _fy(row.get("fiscal_year"), row.get("year_end_month"),
                                  row.get("year_end_basis") or "")]
        cells += [fmt(code, (row.get("figures") or {}).get(code)) for code, *_r in METRICS]
        return "| " + " | ".join(cells) + " |"

    lines.append(line(f"{subject} (this memo)", reading))
    for peer in listed:
        lines.append(line(peer.get("party_name") or "", peer))
    median_cells = [f"{fmt(code, med[code][0])} ({med[code][1]})" if code in med else "–"
                    for code, *_r in METRICS]
    lines.append("| " + " | ".join([MEDIAN_ROW, "–"] + median_cells) + " |")
    return "\n".join(lines)


def positions(figures: dict, med: dict[str, tuple[Decimal, int]]) -> list[dict]:
    """Where the obligor sits against the median on each measure both have."""
    out = []
    for code, _column, words, _unit, better in METRICS:
        mine = _decimal(figures.get(code))
        if mine is None or code not in med:
            continue
        median, count = med[code]
        shown_mine, shown_median = fmt(code, mine), fmt(code, median)
        if shown_mine == shown_median:
            side = "in line"
        elif better is None:
            side = "above" if mine > median else "below"
        elif (mine < median) == (better == "lower"):
            side = "stronger"
        else:
            side = "weaker"
        gap = float(abs(mine - median) / abs(median)) if median else float("inf")
        out.append({"code": code, "words": words, "value": shown_mine,
                    "median": shown_median, "peers": count, "side": side, "better": better,
                    "gap": gap})
    return out


_NUMBER_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight")


def _count(n: int, noun: str, capital: bool = False) -> str:
    """`one peer`, `Three peers`: a count written as a word, so it is no figure."""
    word = _NUMBER_WORDS[n] if 0 <= n < len(_NUMBER_WORDS) else str(n)
    return f"{word.capitalize() if capital else word} {noun}{'' if n == 1 else 's'}"


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _fallback(subject: str, listed: int, places: list[dict], missing: list[str],
              currency: str = "USD") -> str:
    ratios = [p for p in places if p["better"]]
    stronger = [p["words"] for p in ratios if p["side"] == "stronger"]
    weaker = [p for p in ratios if p["side"] == "weaker"]
    sentences = []
    if stronger and weaker:
        sentences.append(f"Against the {listed} portfolio peers listed, {subject} is stronger "
                         f"than the peer median on {_join(stronger)}, and weaker on "
                         f"{_join([p['words'] for p in weaker])}.")
    elif stronger:
        sentences.append(f"Against the {listed} portfolio peers listed, {subject} is stronger "
                         f"than the peer median on {_join(stronger)}.")
    elif weaker:
        sentences.append(f"Against the {listed} portfolio peers listed, {subject} is weaker "
                         f"than the peer median on {_join([p['words'] for p in weaker])}.")
    elif ratios:
        sentences.append(f"Against the {listed} portfolio peers listed, {subject} is in line "
                         f"with the peer median on every measure compared.")
    if weaker:
        widest = sorted(weaker, key=lambda p: p["gap"], reverse=True)[:3]
        details = [f"{p['words']} ({p['value']} against {p['median']})" for p in widest]
        sentences.append(f"The widest {'gaps' if len(details) > 1 else 'gap'} to the median "
                         f"{'are' if len(details) > 1 else 'is'} {_join(details)}.")
    scale = next((p for p in places if p["code"] == "revenue"), None)
    if scale:
        where = {"above": "above", "below": "below", "in line": "in line with"}[scale["side"]]
        sentences.append(f"Revenue of {currency} {scale['value']}M is {where} the peer median "
                         f"of {currency} {scale['median']}M.")
    if missing:
        sentences.append(f"Not compared, for want of {MIN_PEERS} peer figures or the "
                         f"obligor's own: {_join(missing)}.")
    return " ".join(sentences)


def build_block(subject: str, content: str, frozen: dict | None, *, as_of: date) -> dict:
    """Everything the block needs except its commentary.

    `frozen` is the obligor's entry in the run's frozen peer set, or None when the
    peers could not be read when the run started. `status` is `compared`,
    `few_peers`, `unavailable` or `no_figures`; every status carries the same keys,
    with an empty table and no peers where there is no comparison."""
    def without(status: str, line: str, reading: dict | None = None) -> dict:
        return {"status": status, "line": line, "reading": reading, "intro": "",
                "table": "", "positions": [], "fallback": "", "missing": [],
                "level": "", "eligible": 0, "listed": [], "peers": [], "currency": "",
                "subject": subject}

    if frozen is None:
        return without("unavailable", "Portfolio peers could not be read when this memo's "
                                      "run started, so no comparison is shown.")
    reading, reason = read_block(content)
    if reading is None:
        what = {"no_table": f"{subject}'s block above has no table of amounts headed by a "
                            f"currency and unit (such as USD'M)",
                "no_figures": f"{subject}'s table above gives no figures for its latest "
                              f"audited year"}.get(
                    reason, f"{subject}'s table above gives no audited year with figures")
        return without("no_figures", f"{what}, so it is not compared with portfolio peers.")
    # On screen and in the memo the taxonomy's two levels are Industry and
    # Sub-industry (D-24): the stored sector is the industry, the stored
    # industry the sub-industry.
    industry = frozen.get("industry_name") or frozen.get("industry_code") or ""
    sector = frozen.get("sector_name") or frozen.get("sector_code") or ""
    first_level = bool(frozen.get("industry_code")) and \
        frozen.get("industry_code") == frozen.get("sector_code")
    if not frozen.get("level"):
        if not industry and not sector:
            line = (f"{subject} has no industry recorded on this transaction, so it is not "
                    f"compared with portfolio peers.")
        elif first_level:
            line = (f"Fewer than {MIN_PEERS} borrowers with a signed memo in {subject}'s "
                    f"industry ({sector}) had an audited year ending within "
                    f"{WINDOW_MONTHS} months of {_day(as_of)}, so no comparison is shown.")
        elif sector:
            line = (f"Fewer than {MIN_PEERS} borrowers with a signed memo in {subject}'s "
                    f"sub-industry ({industry or 'not recorded'}) or its industry ({sector}) "
                    f"had an audited year ending within {WINDOW_MONTHS} months of "
                    f"{_day(as_of)}, so no comparison is shown.")
        else:
            line = (f"Fewer than {MIN_PEERS} borrowers with a signed memo in {subject}'s "
                    f"sub-industry ({industry}) had an audited year ending within "
                    f"{WINDOW_MONTHS} months of {_day(as_of)}, and the sub-industry has no "
                    f"industry to widen to, so no comparison is shown.")
        return without("few_peers", line, reading)
    currency = reading.get("currency") or "USD"
    candidates = []
    for row in frozen.get("candidates") or []:
        if (row.get("currency") or "USD") == currency:
            candidates.append(row)
        else:   # a ratio compares across currencies; an amount does not
            figures = {k: v for k, v in (row.get("figures") or {}).items() if k != "revenue"}
            candidates.append({**row, "figures": figures, "_other_currency": True})
    listed = listed_peers(candidates, _decimal(reading["figures"].get("revenue")))
    med = medians(listed)
    places = positions(reading["figures"], med)
    compared = {p["code"] for p in places}
    missing = [words for code, _c, words, _u, _b in METRICS if code not in compared]
    eligible = int(frozen.get("eligible") or len(candidates))
    who = (f"the {len(listed)} nearest in revenue of {eligible} borrowers"
           if eligible > len(listed) else f"{len(listed)} borrowers")
    where = (f"the same sub-industry ({industry})" if frozen["level"] == "industry" else
             f"the same industry ({sector})" if first_level else
             f"the same industry ({sector}), as fewer than {MIN_PEERS} were in its "
             f"sub-industry ({industry})")
    intro = (f"{subject} against {who} with a signed memo in {where}, taking each "
             f"borrower's latest signed memo and its latest audited year ending within "
             f"{WINDOW_MONTHS} months of {_day(as_of)}. Figures are as signed in each memo; "
             f"amounts in {currency}'M.")
    other = sum(1 for p in listed if p.get("_other_currency"))
    if other:
        intro += (f" {_count(other, 'peer', capital=True)} listed {'reports' if other == 1 else 'report'} in "
                  f"another currency, so {'its' if other == 1 else 'their'} revenue is not shown "
                  f"or compared.")
    assumed = sum(1 for p in listed if p.get("year_end_basis") != "stated")
    if assumed:
        intro += (f" For {_count(assumed, 'peer')} listed, neither the memo nor its documents "
                  f"say when the financial year ends, and it is taken to end in December.")
    return {"status": "compared", "line": "", "reading": reading, "intro": intro,
            "table": _table(subject, reading, listed, med, currency), "positions": places,
            "fallback": _fallback(subject, len(listed), places, missing, currency),
            "missing": missing, "level": frozen["level"], "eligible": eligible,
            "currency": currency, "subject": subject,
            "peers": [{"party_name": p.get("party_name") or "",
                       "figures": {code: fmt(code, (p.get("figures") or {}).get(code))
                                   for code, *_r in METRICS
                                   if (p.get("figures") or {}).get(code) is not None}}
                      for p in listed],
            "listed": [{"cam_id": p.get("cam_id") or "", "party_name": p.get("party_name") or ""}
                       for p in listed]}


def without_blocks(text: str | None) -> str:
    """Financial Analysis text without the comparisons the platform added: what a
    re-draft is compared with, what the reconcile reads and what the figure checks
    trace. One obligor's comparison ends its text; in a section joined from several
    obligors' blocks, each comparison runs to the next obligor's `### ` heading
    (the commentary is refused if it has a heading, so none starts inside it)."""
    text = text or ""
    marker, heading = f"\n\n**{HEADING}** — ", "\n\n### "
    kept: list[str] = []
    at = 0
    while True:
        start = text.find(marker, at)
        if start < 0:
            kept.append(text[at:])
            return "".join(kept)
        kept.append(text[at:start])
        at = text.find(heading, start + len(marker))
        if at < 0:
            return "".join(kept)


def compose_block(built: dict, commentary: str | None) -> str:
    """The block as the memo prints it."""
    if built.get("status") != "compared":
        return f"**{HEADING}** — {built.get('line', '')}"
    text = (commentary or "").strip() or built["fallback"]
    return f"**{HEADING}** — {built['intro']}\n\n{built['table']}\n\n{text}"


# --------------------------------------------------------------------- commentary
#: What the commentary call is asked. The table is its only source.
COMMENTARY_PROMPT = (
    "Write the commentary that follows a Portfolio Peer Comparison table in a credit "
    "memo. The source gives the table: the obligor's latest audited ratios beside named "
    "borrowers from the bank's own signed credit memos, the peer medians, and where the "
    "obligor sits against each median. Write three to five sentences of plain UK "
    "English in a neutral analytical register. Say where the obligor is stronger and "
    "where it is weaker than its peers on the measures that matter most for credit: "
    "leverage, interest and debt service cover, margin and working capital. Make the "
    "obligor the subject of each comparison and the peer median, or a named peer, what "
    "it is compared with, as in: \"<obligor>'s interest cover of <figure> is below the "
    "peer median of <figure>\". Say each comparison with above, below, higher, lower, "
    "stronger, weaker or in line with. Name a peer only where the comparison needs it. "
    "Use only figures printed in the source, exactly as printed; never compute, round or add a "
    "figure. Do not qualify a comparison with a word of degree such as slightly or "
    "materially, do not describe a change over time, and do not rank the obligor among "
    "the peers. Do not repeat the table. No heading, no bullets, no table.")


def commentary_source(built: dict) -> str:
    """The commentary call's one source: the table and the positions in words."""
    lines = [built["intro"], "", built["table"], "",
             "Where the obligor sits against the peer median:"]
    for p in built.get("positions") or []:
        if p["better"]:
            rule = "lower is stronger" if p["better"] == "lower" else "higher is stronger"
            lines.append(f"- {p['words']}: {p['value']} against a peer median of "
                         f"{p['median']} ({p['peers']} peers): {p['side']} ({rule}).")
        else:
            lines.append(f"- {p['words']}: {p['value']} against a peer median of "
                         f"{p['median']} ({p['peers']} peers): {p['side']} the median.")
    if built.get("missing"):
        lines += ["", f"Not compared: {_join(built['missing'])}."]
    return "\n".join(lines)


# ------------------------------------------------------------ the commentary's claims
#: How close to the median a figure must be for "in line with it" to be true: a
#: tenth of the median either way.
PARITY_BAND = Decimal("0.10")

#: The measures a sentence can name, longest first so `net debt / EBITDA` is net
#: leverage before `leverage` could make it both. A word that names two measures
#: (`leverage`, `cover`) is held to both.
_MEASURE_WORDS = (
    (("net_leverage",), r"net leverage|net debt\s*(?:/|to)\s*ebitda"),
    (("gross_leverage",), r"gross leverage|(?:gross |total )?debt\s*(?:/|to)\s*ebitda"),
    (("gross_leverage", "net_leverage"), r"leverage|indebtedness"),
    (("interest_cover",), r"interest cover(?:age)?(?: ratio)?|\bicr\b"),
    (("dscr",), r"debt service cover(?:age)?(?: ratio)?|\bdscr\b"),
    (("interest_cover", "dscr"), r"\bcover(?:age)?\b"),
    (("ebitda_margin",), r"ebitda margins?|\bmargins?\b|profitability"),
    (("gearing",), r"\bgearing\b"),
    (("wc_days",), r"working[- ]capital(?: days| cycle)?|\bwc days\b|cash conversion"),
    (("revenue",), r"\brevenues?\b|\bsales\b|\bturnover\b|top[- ]line|\bscale\b|\bsize\b"),
)
_MEASURE_RES = [(codes, re.compile(words, re.I)) for codes, words in _MEASURE_WORDS]

#: Words that compare: how good (`quality`), how big (`magnitude`), or the same
#: (`parity`), each with the way it points.
_DIRECTIONS = (
    ("quality", 1, r"stronger|better|healthier|more favourable|more comfortable|"
                   r"more conservative|superior to|outperform(?:s|ing)?|ahead of|"
                   r"compares? favourably|beats?|beating|edges? out|outdoes|outshines?"),
    ("quality", -1, r"weaker|worse|less favourable|less comfortable|more stretched|"
                    r"inferior to|underperform(?:s|ing)?|lags?|lagging|trails?|trailing|behind|"
                    r"compares? unfavourably"),
    ("magnitude", 1, r"higher|above|exceed(?:s|ing)?|greater|larger|bigger|more than|"
                     r"in excess of|outpac(?:e|es|ing)|outstrip(?:s|ping)?|surpass(?:es|ing)?"),
    ("magnitude", -1, r"lower|below|less than|smaller|under|falls? short of|short of"),
    ("parity", 0, r"in[- ]line|similar to|comparable|close to|on par|level with|matches|"
                  r"in step"),
)
_DIRECTION_RES = [(kind, sign, re.compile(r"\b(?:" + words + r")\b", re.I))
                  for kind, sign, words in _DIRECTIONS]
#: Claims the table cannot bear out, which the prompt forbids: degree, change over
#: time, rank. And a negation, which turns a comparison the checker reads into its
#: opposite.
_DEGREE = re.compile(r"\b(?:slightly|marginally|modestly|somewhat|materially|significantly|"
                     r"substantially|considerably|markedly|sharply|notably|meaningfully|"
                     r"comfortably|substantively|dramatically|far|much|well)\s+(?:above|below|"
                     r"higher|lower|stronger|weaker|better|worse|ahead|behind|greater|smaller|"
                     r"in line|more|less)\b|\b(?:slightly|marginally|materially|significantly|"
                     r"substantially|considerably|markedly)\b", re.I)
_TREND = re.compile(r"\b(?:improv(?:e|ed|es|ing|ement)|deteriorat(?:e|ed|es|ing|ion)|"
                    r"declin(?:e|ed|es|ing)|increas(?:e|ed|es|ing)|decreas(?:e|ed|es|ing)|"
                    r"rose|risen|rising|fell|fallen|falling|grew|grown|growing|growth|"
                    r"weakened|strengthened|widened|narrowed|worsened|eroded|recovered)\b", re.I)
_RANK = re.compile(r"\b(?:highest|lowest|best|worst|strongest|weakest|largest|smallest|"
                   r"biggest|rank(?:s|ed|ing)?|quartile|percentile|outlier)\b", re.I)
_NEGATION = re.compile(r"\b(?:not|no|never|neither|nor|without|cannot)\b|n't\b", re.I)
#: Where one comparison ends and another begins inside a sentence.
_CONTRAST = re.compile(r"[;:]|,?\s+\b(?:while|whereas|but|although|though|however|yet|"
                       r"against which)\b\s*,?", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\"'‘“])")
#: Words that set two figures side by side without saying which is the stronger:
#: "gearing (1.80x against 1.20x)". A clause that sets a measure against the peers
#: with neither these nor a comparing word compares in words the check cannot read.
_SIDE_BY_SIDE = re.compile(r"\b(?:against|compared (?:with|to)|versus|vs\.?|relative to|"
                           r"beside|alongside)\b", re.I)
_PEER_GENERIC = re.compile(r"\b(?:peer median|median|peers|peer group|peer|portfolio|"
                           r"the group|its peers)\b", re.I)
_OBLIGOR_GENERIC = re.compile(r"\b(?:the obligor|the borrower|the company|it|its|it's)\b",
                              re.I)


def _name_res(name: str) -> list[re.Pattern]:
    """Ways a sentence names a party: in full, without its legal form, or by its
    first word where that word is distinctive."""
    variants = {(name or "").strip(), party_key(name).strip()}
    first = (party_key(name).split() or [""])[0]
    if len(first) >= 4:
        variants.add(first)
    return [re.compile(r"(?<!\w)" + re.escape(v) + r"(?:['’]s)?(?!\w)", re.I)
            for v in variants if v]


def _spans(res: list[re.Pattern], text: str) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for r in res for m in r.finditer(text)]


def _printed(code: str, text: str) -> Decimal | None:
    number = _decimal(str(text).replace(",", "").rstrip("x%").strip())
    return number if text and text != "–" else None


class _Unverifiable(Exception):
    """A comparison the checker cannot hold to the table."""


def _comparisons(segment: str) -> list[tuple[str, int, int]]:
    out = []
    for kind, sign, regex in _DIRECTION_RES:
        out += [(kind, sign, m.start()) for m in regex.finditer(segment)]
    return out


def _measures(segment: str) -> list[tuple[str, ...]]:
    masked, found = segment, []
    for codes, regex in _MEASURE_RES:
        for m in regex.finditer(masked):
            found.append(codes)
        masked = regex.sub(lambda m: " " * len(m.group()), masked)
    return found


def claims_check(text: str, built: dict) -> str:
    """Whether each comparison a model's commentary makes is true of the table:
    `""` when every one is, else why not.

    Each sentence is cut where it turns (`while`, `but`, `;`) and then at its
    commas and `and`s. A part that names a measure and a word that compares is
    a claim: `stronger` or `weaker` is held to whether the measure is better high
    or low, `above` or `below` to the figures themselves, `in line` to a tenth of
    the median. What it is compared with is the peer median, or the peer it
    names; when the peers are its subject and the obligor its object, it is
    turned round. A part that names a measure and no comparing word takes the
    word of the part beside it ("weaker on gross leverage, net leverage and
    gearing").

    It refuses what it cannot hold to the table, so the platform's own sentences
    stand instead: a comparing word with no measure, or with a measure not
    compared, a measure set against the peers with no comparing word it reads
    (figures merely set side by side, "against" or "compared with", are not a
    comparison), a negation in a comparison, a word of degree, change over time
    or rank, a quality word on revenue, a peer compared with another peer, and a
    figure set beside a measure it is not the figure of. Refusing a true sentence
    costs a model's wording; passing a false one would put a wrong claim in a
    credit memo."""
    places = {p["code"]: p for p in built.get("positions") or []}
    subject = built.get("subject") or ""
    peers = built.get("peers") or []
    obligor_res = _name_res(subject) + [_OBLIGOR_GENERIC]
    peer_res = {p["party_name"]: _name_res(p["party_name"]) for p in peers}
    own_words = {w.pattern for w in _name_res(subject)}
    for name, res in list(peer_res.items()):   # a shared first word names neither
        peer_res[name] = [r for r in res if r.pattern not in own_words]
    values: dict[str, set[str]] = {}
    for code, place in places.items():
        values.setdefault(code, set()).update(
            {_norm_figure(place["value"]), _norm_figure(place["median"])})
    for peer in peers:
        for code, shown in (peer.get("figures") or {}).items():
            values.setdefault(code, set()).add(_norm_figure(shown))
    generic = {_norm_figure(f) for f in _figures_of(built.get("intro") or "")}
    generic |= {str(p.get("peers")) for p in places.values()}

    body = " ".join((text or "").split())
    for bad, reason in ((_DEGREE, "degree"), (_TREND, "change_over_time"), (_RANK, "rank")):
        if bad.search(_masked(body, obligor_res[:-1] + [r for res in peer_res.values()
                                                         for r in res])):
            return reason
    for sentence in _SENTENCE.split(body):
        for clause in _CONTRAST.split(sentence):
            try:
                reason = _check_clause(clause, places, peers, obligor_res, peer_res,
                                       values, generic)
            except _Unverifiable as exc:
                return str(exc) or "unverifiable"
            if reason:
                return reason
    return ""


def _norm_figure(text: str) -> str:
    from .numbers import normalise_number
    return normalise_number(str(text).replace("x", "").replace("USD", "").strip())


def _figures_of(text: str) -> list[str]:
    from .numbers import raw_figure_tokens
    return raw_figure_tokens(text or "")


def _masked(text: str, name_res: list[re.Pattern]) -> str:
    """The text with every party's name blanked out, same length: a borrower
    called `Higher Ground` or `Smith and Sons` must not read as a comparison or
    split a sentence."""
    chars = list(text)
    for start, end in _spans(name_res, text):
        chars[start:end] = "§" * (end - start)
    return "".join(chars)


_SEGMENT_CUT = re.compile(r",(?!\d)\s*(?:and\s+)?|\s+and\s+|\s+with\s+|\s+as\s+well\s+as\s+",
                          re.I)


def _parts(clause: str, masked: str) -> list[dict]:
    """The clause cut at its commas and `and`s, each part with its offset."""
    parts, at = [], 0
    for cut in list(_SEGMENT_CUT.finditer(masked)) + [None]:
        end = cut.start() if cut else len(masked)
        if masked[at:end].strip():
            piece = masked[at:end]
            parts.append({"start": at, "text": clause[at:end], "masked": piece,
                          "measures": _measures(piece),
                          "dirs": [(k, s, at + pos) for k, s, pos in _comparisons(piece)]})
        at = cut.end() if cut else end
    return parts


def _check_clause(clause, places, peers, obligor_res, peer_res, values, generic) -> str:
    names = obligor_res[:-1] + [r for res in peer_res.values() for r in res]
    masked = _masked(clause, names)
    parts = _parts(clause, masked)
    if not any(part["dirs"] for part in parts):
        # a measure set against the peers by a word the check does not read
        # ("outranks", "eclipses") is a comparison it cannot hold to the table
        peers_named = _PEER_GENERIC.search(masked) or any(
            _spans(res, clause) for res in peer_res.values())
        if (peers_named and any(part["measures"] for part in parts)
                and not _SIDE_BY_SIDE.search(masked)):
            raise _Unverifiable("comparison_not_read")
        for part in parts:          # no comparison: the figures are held to their measures
            _figures_fit(part, values, generic)
        return ""
    if _NEGATION.search(masked):
        raise _Unverifiable("negation")
    if not any(part["measures"] for part in parts):
        raise _Unverifiable("comparison_without_a_measure")
    first = next(part for part in parts if part["dirs"])
    clause_reading = _comparator(clause, first, first["dirs"], obligor_res, peer_res,
                                 whole=True)
    for index, part in enumerate(parts):
        dirs = part["dirs"]
        reading = None
        if dirs:
            reading = (_comparator(clause, part, dirs, obligor_res, peer_res)
                       if part is not first else clause_reading)
        elif part["measures"]:
            # a part with a measure and no comparing word takes its neighbour's
            near = [p for p in parts[:index][::-1] if p["dirs"]] + \
                   [p for p in parts[index + 1:] if p["dirs"]]
            if near:
                dirs = near[0]["dirs"]
                reading = (_comparator(clause, near[0], dirs, obligor_res, peer_res)
                           if near[0] is not first else clause_reading)
        if not part["measures"] or not dirs:
            _figures_fit(part, values, generic)
            continue
        kinds = {(kind, sign) for kind, sign, _at in dirs}
        if len(kinds) > 1:
            raise _Unverifiable("mixed_comparison")
        (kind, sign), = kinds
        against, turned = reading or clause_reading
        for codes in part["measures"]:
            compared = [code for code in codes if code in places]
            if not compared:
                raise _Unverifiable("measure_not_compared")
            for code in compared:   # `leverage` is held to each leverage compared
                if not _holds(code, kind, sign, turned, against, places, peers):
                    return "claim_contradicts_table"
        _figures_fit(part, values, generic)
    return ""


def _comparator(clause, part, dirs, obligor_res, peer_res, whole=False):
    """`(peer name or None for the median, turned)`: what the obligor is compared
    with, and whether the peers are the subject. Read in the part around its
    comparing word; a part that names no party at all reads as the clause's
    first comparison does (`whole` reads that one across the clause)."""
    at = min(position for _k, _s, position in dirs)
    lo = 0 if whole else part["start"]
    hi = len(clause) if whole else part["start"] + len(part["text"])

    def inside(spans):
        return [(s, e) for s, e in spans if lo <= s < hi]

    peer_spans = inside(_spans([_PEER_GENERIC], clause))
    obligor = [(s, e) for s, e in inside(_spans(obligor_res, clause))
               if not any(ps <= s < pe for ps, pe in peer_spans)]   # "its peers" is peers
    named = {name: inside(_spans(res, clause)) for name, res in peer_res.items()}
    named = {name: spans for name, spans in named.items() if spans}
    if not whole and not (peer_spans or obligor or named):
        return None   # the clause's reading stands
    if len(named) > 1:
        raise _Unverifiable("several_peers_named")
    name = next(iter(named), None)
    peer_all = peer_spans + [span for spans in named.values() for span in spans]
    obligor_before = any(s < at for s, _e in obligor)
    obligor_after = any(s > at for s, _e in obligor)
    peer_before = any(s < at for s, _e in peer_all)
    peer_after = any(s > at for s, _e in peer_all)
    if peer_after and not obligor_after:
        return name, False            # the obligor ... than the median / Beta
    if obligor_after and not peer_after:
        if peer_before:
            return name, True         # the median / Beta ... than the obligor
        raise _Unverifiable("comparison_unclear")
    if peer_after and obligor_after:
        raise _Unverifiable("comparison_unclear")
    # nothing after the comparing word: the nearest party before it is its subject
    nearest_obligor = max((e for _s, e in obligor if e <= at), default=-1)
    nearest_peer = max((e for _s, e in peer_all if e <= at), default=-1)
    if nearest_peer > nearest_obligor:
        if name is not None:
            raise _Unverifiable("peer_as_subject")
        return None, True
    return name, False


def _holds(code, kind, sign, turned, against, places, peers) -> bool:
    place = places[code]
    mine = _printed(code, place["value"])
    if against is None:
        other = _printed(code, place["median"])
    else:
        shown = next((p["figures"].get(code) for p in peers if p["party_name"] == against),
                     None)
        if shown is None:
            raise _Unverifiable("named_peer_has_no_figure")
        other = _printed(code, shown)
    if mine is None or other is None:
        raise _Unverifiable("figure_missing")
    if kind == "parity":
        return mine == other or (other != 0 and abs(mine - other) / abs(other) <= PARITY_BAND)
    if turned:
        sign = -sign
    if kind == "magnitude":
        return mine > other if sign > 0 else mine < other
    better = place["better"]
    if better is None:
        raise _Unverifiable("quality_of_revenue")
    stronger = mine < other if better == "lower" else mine > other
    return stronger if sign > 0 else (not stronger and mine != other)


def _figures_fit(part, values, generic) -> None:
    """Each figure of a part is the figure of a measure the part names, or a count
    from the intro; a part that names no measure may quote any figure of the
    table."""
    allowed = set(generic)
    codes = {code for group in part["measures"] for code in group}
    for code in (codes or values.keys()):
        allowed |= values.get(code, set())
    for figure in _figures_of(part["text"]):
        if _norm_figure(figure) not in allowed:
            raise _Unverifiable("figure_set_beside_another_measure")


def commentary_check(text: str, *, offline: bool, untraceable: list,
                     built: dict | None = None) -> str:
    """Why a model's commentary may not stand in the memo, or `""` when it may.

    Not from the offline stand-in, not one figure that the table does not print,
    prose (no heading, table or list) of at most 1,500 characters, and, given the
    block it follows, every comparison true of its table (`claims_check`).
    Anything else, and the platform's own sentences stand instead."""
    body = (text or "").strip()
    if offline:
        return "offline"
    if untraceable:
        return "untraceable_figures"
    if not body:
        return "empty"
    if len(body) > 1500:
        return "too_long"
    if any(_LIST_LINE.match(line) for line in body.split("\n")):
        return "not_prose"
    if built is not None:
        return claims_check(body, built)
    return ""


def commentary_ok(text: str, *, offline: bool, untraceable: list,
                  built: dict | None = None) -> bool:
    """Whether a model's commentary may stand in the memo (`commentary_check`)."""
    return commentary_check(text, offline=offline, untraceable=untraceable, built=built) == ""


# ------------------------------------------------- what an edit did to a comparison
def comparison_texts(text: str | None) -> list[tuple[str, str]]:
    """`[(obligor block before it, the comparison)]` for each comparison the
    platform wrote into a Financial Analysis text."""
    text = text or ""
    marker, heading = f"\n\n**{HEADING}** — ", "\n\n### "
    out, at = [], 0
    while True:
        start = text.find(marker, at)
        if start < 0:
            return out
        head = text.rfind(heading, 0, start)
        block_start = head + 2 if head >= 0 else 0
        end = text.find(heading, start + len(marker))
        end = len(text) if end < 0 else end
        out.append((text[block_start:start], text[start:end]))
        at = end


def comparison_figures(text: str | None) -> set[str]:
    """Every figure the comparisons of a text print, normalised."""
    from .numbers import figure_tokens
    return {figure for _block, comparison in comparison_texts(text)
            for figure in figure_tokens(comparison)}


def stale_comparisons(text: str | None) -> list[dict]:
    """Comparisons whose obligor row no longer shows what the obligor's own table
    above it says: `[{party_name, measures: [words]}]`. An analyst who changes the
    table after the comparison was written leaves the comparison behind."""
    out = []
    for block, comparison in comparison_texts(text):
        reading, _reason = read_block(block)
        table = next((t for t in structure.parse_tables(comparison)
                      if t["header"] and t["header"][0] == TABLE_HEAD), None)
        if reading is None or table is None:
            continue
        row = next((r for r in table["rows"] if r and r[0].endswith("(this memo)")), None)
        if row is None:
            continue
        changed = [words for index, (code, _c, words, _u, _b) in enumerate(METRICS)
                   if len(row) > index + 2
                   and row[index + 2] != fmt(code, reading["figures"].get(code))]
        if changed:
            name = row[0][: -len("(this memo)")].strip()
            out.append({"party_name": name, "measures": changed})
    return out
