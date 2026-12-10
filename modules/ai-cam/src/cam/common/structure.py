"""Deterministic structural verification of a drafted section.

Twelve of the twenty-six sections of the CREDIT APPLICATION — FULL REVIEW are
`fixed_format`: their contract is a shape, not an argument. "One table, eight rows
in this order, Sub-Total is the sum of the three rows above it, AED'M to one
decimal, decreases in brackets" is either satisfied or it is not, and a parser
answers that perfectly while a language model answers it unreliably and for money.

So this is NOT an agent. It costs no tokens, makes no network call, and returns
the same verdict every time — which is what a bank wants from the check that a
mandated table has all of its mandated rows. The generic materiality critic asks
"does this draft cover everything material to a credit decision?", which a table
transcription cannot meaningfully fail; asked of one anyway, its bounded revision
loop feeds back `{"omissions": [...]}` and invites the drafter to ADD to a format
whose whole contract is that nothing may be added.

What is checked is declared per section on the prompt master (`checks`), so it is
governed, versioned and maker-checker'd like every other master — the bank owns
the contract, not this module.

Everything here is total: a contract that declares nothing checks nothing, and the
verdict says so in `checked` rather than reporting a vacuous pass.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from .markdownish import BR

# A cell that stands for "the bank has no evidence for this". Not a violation —
# the prompts mandate it, because a fabricated figure is far worse than a gap.
NOT_PROVIDED = "[not provided]"
#: The first header cell of the table the platform appends to a Financial Analysis
#: block (ADR-0050, `cam.common.peers`). It is written after the section's checks
#: and is no part of the section's contract, so `verify` leaves it out of every
#: count: the contract still sees one table per obligor.
PEER_TABLE_HEAD = "Portfolio peer"
# Cells that are legitimately non-numeric where a number could have gone. `nil`
# is an ANSWER in this format ("no limits booked elsewhere"), not a blank.
_NON_NUMERIC_ANSWERS = {"nil", "n/a", "na", "none", "-", "–", "—"}

_NUMERIC = re.compile(r"^-?\d+(?:\.\d+)?$")

# Trailing units this format really uses. A KNOWN list, not "any letters": the old
# rule stripped whatever followed the digits, so the credit rating `3A` parsed as
# the number 3 and `USD5b` as 5. Harmless in the verifier only because no contract
# happens to decimal-check a ratings table — but `make structure` read three
# drafts of the risk-rating table and proposed pinning `decimals: 0` off the ORRs,
# a constraint that would fire the moment a rating or a comment carried a decimal.
# A rating is not a figure, and neither is a market cap the bank is told never to
# convert.
_TRAILING_UNIT = re.compile(r"\s*(?:x|bps|bp|pts?|AED|USD|EUR|GBP|INR|mn?|bn)$", re.I)


_BR = BR  # the one definition, in markdownish, which the renderers also use


def _norm(cell: str) -> str:
    """Compare cells the way a reader does.

    Bold markers, run-together whitespace and the spelling of a line break are
    presentation, not content: the sign-off grid's row labels are authored
    `RCO<br>Name:` and a drafter writing `<br/>` or `<BR />` has done nothing
    wrong. Without this, an exact row match on that grid could not be pinned at
    all — which is how a real constraint gets left unchecked over markup style.
    """
    return re.sub(r"\s+", " ", _BR.sub("<br>", cell).replace("*", "").strip())


def is_separator(line: str) -> bool:
    """`|---|:--:|---|` — markdown's header rule, not a row of data."""
    return bool(re.fullmatch(r"\|(?:\s*:?-{1,}:?\s*\|)+", line.strip()))


def _cells(line: str) -> list[str]:
    return [_norm(c) for c in line.strip().strip("|").split("|")]


def parse_tables(text: str) -> list[dict]:
    """Every markdown table in the draft, in document order.

    A table is a run of consecutive pipe-led lines whose second line is the
    header rule. A run without one is not a table — a prose line that happens to
    contain a pipe must not become a one-column table and fail a column check.

    A header and its rule with NO rows beneath is still a table: that is exactly
    the draft a row check needs to see and report on, so it is parsed with an
    empty `rows` rather than discarded as not-a-table.
    """
    tables: list[dict] = []
    block: list[str] = []
    start = 0

    def flush() -> None:
        if len(block) >= 2 and is_separator(block[1]):
            tables.append({"header": _cells(block[0]),
                           "rows": [_cells(line) for line in block[2:]],
                           "line": start})

    for index, line in enumerate(text.split("\n")):
        if line.strip().startswith("|"):
            if not block:
                start = index + 1
            block.append(line)
            continue
        flush()
        block = []
    flush()
    return tables


def parse_number(cell: str) -> Decimal | None:
    """The number a cell states, or None when it states something else.

    Accounting conventions this format actually uses: `(50.0)` is negative fifty,
    `1,200.5` has a thousands separator, and a trailing `%` or `x` or a leading
    currency word does not stop a cell being a figure. `[not provided]`, `nil` and
    prose are not numbers and are NOT violations — returning None lets every
    caller skip them rather than guess.

    A trailing unit must be one this format USES (see `_TRAILING_UNIT`). Stripping
    any letters made the credit rating `3A` parse as 3 and the market cap `USD5b`
    as 5 — so a ratings table looked like a table of figures, and the tightening
    tool proposed a decimal-places constraint off it.
    """
    raw = _norm(cell)
    if not raw or raw.lower() in _NON_NUMERIC_ANSWERS or raw.lower() == NOT_PROVIDED:
        return None
    negative = raw.startswith("(") and raw.endswith(")")
    body = raw[1:-1] if negative else raw
    body = body.replace(",", "").replace("%", "").strip()
    body = re.sub(r"^[A-Za-z']*\s*", "", body)          # AED'M 12.0
    body = _TRAILING_UNIT.sub("", body).strip()         # 2.99x, 74bps, 12.0 AED
    if not _NUMERIC.fullmatch(body):
        return None
    try:
        value = Decimal(body)
    except InvalidOperation:
        return None
    return -value if negative else value


def decimal_places(cell: str) -> int | None:
    """How many decimals the cell is WRITTEN to — not what it is worth. `50.0` is
    one place and `50` is zero, which is the whole point of the check."""
    raw = _norm(cell)
    if parse_number(raw) is None:
        return None
    stripped = raw.strip("()").replace(",", "").replace("%", "").strip()
    stripped = re.sub(r"^[A-Za-z']*\s*", "", stripped)
    stripped = _TRAILING_UNIT.sub("", stripped).strip()   # same rule as parse_number
    _, _, fraction = stripped.partition(".")
    return len(fraction)


def _headings(text: str) -> list[str]:
    """Sub-headings, however this format writes them.

    Two conventions are in use and both are mandated by prompts: `### Facility
    Summary Table` in the credit-structure section, and a bold lead-in —
    `**Performance drivers** — explain material movements…` — for the six
    narrative sub-headings of the financial analysis. A checker that only knew
    about `#` would report every one of those six as missing.

    ONE pass, so both conventions come back in document order — the order check is
    most of the reason to collect them, and gathering all the hashes and then all
    the bolds would silently pass a section that sequenced its sub-headings wrong.
    """
    pattern = re.compile(r"^\s{0,3}(?:#{1,6}\s+(?P<hash>.+?)\s*$|\*\*(?P<bold>.+?)\*\*)",
                         re.M)
    return [_norm(m.group("hash") or m.group("bold")).rstrip(":")
            for m in pattern.finditer(text)]


def _row_labels(table: dict) -> list[str]:
    return [row[0] if row else "" for row in table["rows"]]


def _find_row(table: dict, label: str) -> list[str] | None:
    wanted = _norm(label).lower()
    for row in table["rows"]:
        if row and row[0].lower() == wanted:
            return row
    return None


def _ordered_subset(present: list[str], required: list[str]) -> list[str]:
    """The required labels that are missing or out of order.

    Extras are allowed — `p2_financial_analysis` mandates eighteen rows and
    explicitly permits indented sub-rows under two of them, so an exact match
    would fail a draft that did exactly as it was told.
    """
    missing: list[str] = []
    cursor = 0
    lowered = [p.lower() for p in present]
    for label in required:
        wanted = _norm(label).lower()
        try:
            cursor = lowered.index(wanted, cursor) + 1
        except ValueError:
            missing.append(label)
    return missing


def _check_columns(spec: dict, table: dict, where: str, out: list[str], checked: list[str]) -> None:
    """Exact headers, or — where this format GENERATES some of them — a count with
    the literal ones pinned at either end.

    `p2_financial_analysis` authors `FYxx Audited` and the drafter substitutes real
    years; `p1_financials_at_a_glance` authors `AED / USD / Other ccy` and the
    drafter replaces it with the presentation unit actually used. Pinning those
    literally is not a strict check, it is a WRONG one: a draft that did exactly as
    instructed would fail. So the count and the literal columns are pinned instead,
    which is the part the format really mandates.
    """
    header = table["header"]
    exact = [_norm(c) for c in spec.get("columns") or []]
    if exact:
        checked.append(f"{where} columns")
        if [c.lower() for c in header] != [c.lower() for c in exact]:
            out.append(f"{where}: columns are {header}, the contract requires {exact}")
        return

    count = spec.get("column_count")
    if count is not None:
        checked.append(f"{where} column count")
        if len(header) != count:
            out.append(f"{where}: {len(header)} column(s), the contract requires {count}")
    head = [_norm(c) for c in spec.get("columns_start") or []]
    if head:
        checked.append(f"{where} leading columns")
        got = [c.lower() for c in header[:len(head)]]
        if got != [c.lower() for c in head]:
            out.append(f"{where}: the first {len(head)} column(s) are {header[:len(head)]}, "
                       f"the contract requires {head} first")
    tail = [_norm(c) for c in spec.get("columns_end") or []]
    if tail:
        checked.append(f"{where} trailing columns")
        got = [c.lower() for c in header[-len(tail):]]
        if got != [c.lower() for c in tail]:
            out.append(f"{where}: the last {len(tail)} column(s) are {header[-len(tail):]}, "
                       f"the contract requires {tail} last")


def _check_rows(spec: dict, table: dict, where: str, out: list[str], checked: list[str]) -> None:
    labels = _row_labels(table)
    exact = [_norm(r) for r in spec.get("rows") or []]
    if exact:
        checked.append(f"{where} rows")
        if [r.lower() for r in labels] != [r.lower() for r in exact]:
            extra = [r for r in labels if r.lower() not in {e.lower() for e in exact}]
            missing = [r for r in exact if r.lower() not in {a.lower() for a in labels}]
            detail = []
            if missing:
                detail.append(f"missing {missing}")
            if extra:
                detail.append(f"unexpected {extra}")
            if not detail:
                detail.append(f"out of order — found {labels}, contract order {exact}")
            out.append(f"{where}: {'; '.join(detail)}")
        return
    required = [_norm(r) for r in spec.get("rows_required") or []]
    if required:
        checked.append(f"{where} required rows")
        missing = _ordered_subset(labels, required)
        if missing:
            out.append(f"{where}: required row(s) missing or out of order: {missing}")

    # A row label the drafter completes: the banking-relationships table authors
    # `CBRB [Date]` and the draft carries a real date, so the LABEL is a prefix and
    # only the prefix can be pinned. Ordered, like the other row checks.
    prefixed = [_norm(r) for r in spec.get("rows_prefixed") or []]
    if prefixed:
        checked.append(f"{where} prefixed rows")
        cursor, missing = 0, []
        lowered = [label.lower() for label in labels]
        for prefix in prefixed:
            needle = prefix.lower()
            found = next((i for i in range(cursor, len(lowered))
                          if lowered[i].startswith(needle)), None)
            if found is None:
                missing.append(prefix)
            else:
                cursor = found + 1
        if missing:
            out.append(f"{where}: no row (in order) beginning {missing} — found {labels}")

    # A count, where the LABELS are relative but the number of them is mandated:
    # "exactly five rows — the two latest audited years, the latest year-to-date
    # period, then the two forecast years actually available".
    exact_count = spec.get("row_count")
    if exact_count is not None:
        checked.append(f"{where} row count")
        if len(labels) != exact_count:
            out.append(f"{where}: {len(labels)} row(s), the contract requires exactly "
                       f"{exact_count}")
    floor = spec.get("min_rows")
    if floor is not None:
        checked.append(f"{where} minimum rows")
        if len(labels) < floor:
            out.append(f"{where}: {len(labels)} row(s), the contract requires at least "
                       f"{floor}")


def _check_totals(spec: dict, table: dict, where: str, decimals: int | None,
                  out: list[str], checked: list[str],
                  arithmetic: list[str] | None = None) -> None:
    """Recompute each declared total from its own named constituents.

    Violations are recorded TWICE where `arithmetic` is passed: once in the
    ordinary violation list, and once in a list of their own. A total that
    disagrees with the constituents printed beside it is wrong on the page, in a
    way no opinion about the contract changes — so a caller that must decide
    whether to refuse a change can tell that apart from "this table is missing a
    row the contract names", which may equally mean the contract is narrower than
    what the bank now wants the section to say. Both stay in `violations`; nothing
    that reads only `violations` sees any difference.
    """
    def fail(message: str) -> None:
        out.append(message)
        if arithmetic is not None:
            arithmetic.append(message)

    for total in spec.get("totals") or []:
        label, operands = total.get("row", ""), total.get("of") or []
        if not label or not operands:
            continue
        checked.append(f"{where} '{label}' arithmetic")
        total_row = _find_row(table, label)
        if total_row is None:
            # An absent total row is a MISSING row, not a false one: nothing on the
            # page contradicts itself, so this is not arithmetic.
            out.append(f"{where}: total row '{label}' is absent, so its arithmetic "
                       "cannot be checked")
            continue
        operand_rows = {name: _find_row(table, name) for name in operands}
        absent = [name for name, row in operand_rows.items() if row is None]
        if absent:
            # Same: the constituents are missing, so no sum is being claimed
            # wrongly. Refusing a revision over this would be refusing it for
            # failing a check that could not run.
            out.append(f"{where}: '{label}' should be the sum of {operands}, but "
                       f"{absent} are absent")
            continue
        # Column by column: a total can be right in one column and wrong in the
        # next, and naming the column is the difference between a usable finding
        # and "the table is wrong somewhere".
        for col in range(1, len(table["header"])):
            stated = parse_number(total_row[col]) if col < len(total_row) else None
            if stated is None:
                continue  # [not provided] / nil / prose — nothing claimed here
            parts = [parse_number(operand_rows[n][col]) if col < len(operand_rows[n]) else None
                     for n in operands]
            if any(p is None for p in parts):
                continue  # an unevidenced constituent: the prompts mandate
                          # [not provided] over a partial total, so this is silent
            expected = sum(parts, Decimal(0))
            if abs(stated - expected) > _tolerance(decimals, len(parts)):
                column = table["header"][col] if col < len(table["header"]) else f"column {col}"
                fail(f"{where}: under '{column}', '{label}' states {stated} but "
                     f"{' + '.join(str(p) for p in parts)} = {expected}")


def _tolerance(decimals: int | None, operands: int) -> Decimal:
    """How far a stated total may sit from the recomputed one.

    Each constituent is itself rounded, so n of them can drift by up to n/2 units
    in the last place. One full unit per operand is that bound with room to spare,
    which keeps the check about ARITHMETIC rather than about rounding policy — the
    decimal-places check is what polices rounding, separately and explicitly.
    """
    unit = Decimal(10) ** -decimals if decimals is not None else Decimal("0.05")
    return unit * operands


def _check_decimals(table: dict, where: str, decimals: int,
                    out: list[str], checked: list[str]) -> None:
    checked.append(f"{where} decimal places")
    offenders: list[str] = []
    for row in table["rows"]:
        label = row[0] if row else ""
        for col in range(1, len(row)):
            places = decimal_places(row[col])
            if places is not None and places != decimals:
                column = table["header"][col] if col < len(table["header"]) else f"col {col}"
                offenders.append(f"'{label}' / '{column}' = {row[col]}")
    if offenders:
        out.append(f"{where}: {len(offenders)} figure(s) not written to {decimals} decimal "
                   f"place(s): {'; '.join(offenders[:6])}"
                   f"{'…' if len(offenders) > 6 else ''}")


def _check_empty_cells(table: dict, where: str, out: list[str], checked: list[str]) -> None:
    checked.append(f"{where} no empty cells")
    blanks: list[str] = []
    for row in table["rows"]:
        label = row[0] if row else ""
        for col in range(1, len(row)):
            if not row[col]:
                column = table["header"][col] if col < len(table["header"]) else f"col {col}"
                blanks.append(f"'{label}' / '{column}'")
    if blanks:
        out.append(f"{where}: {len(blanks)} empty cell(s) — the contract requires a value "
                   f"or {NOT_PROVIDED} in every cell: {', '.join(blanks[:6])}"
                   f"{'…' if len(blanks) > 6 else ''}")


def _check_headings(text: str, required: list[str], out: list[str], checked: list[str]) -> None:
    checked.append("sub-headings")
    present = [h.lower() for h in _headings(text)]
    cursor, missing = 0, []
    for wanted in required:
        needle = _norm(wanted).rstrip(":").lower()
        found = next((i for i in range(cursor, len(present)) if needle in present[i]), None)
        if found is None:
            missing.append(wanted)
        else:
            cursor = found + 1
    if missing:
        out.append(f"required sub-heading(s) missing or out of order: {missing}")


def _check_required_lines(text: str, required: list[str],
                          out: list[str], checked: list[str]) -> None:
    """Lines the section must carry that are not tables or sub-headings.

    `p1_glcms_facts` is told to "open the section with exactly these two lines":
    `**Proposal Date:** …` and `**Next Review Date:** …`. `p3_attachments` must end
    with a `Pack gaps:` line. Those are mandated CONTENT, and before this they were
    invisible to the contract — worse, they counted against the prose cap, so the
    only way to let a compliant draft through was to widen the cap and stop
    checking prose at all. Pinning them instead checks more, not less.

    Prefix-matched and ordered: the line's remainder is a date the drafter supplies.
    """
    checked.append("required lines")
    present = [line.strip() for line in text.split("\n") if line.strip()]
    cursor, missing = 0, []
    lowered = [line.lower() for line in present]
    for wanted in required:
        needle = _norm(wanted).lower()
        found = next((i for i in range(cursor, len(lowered))
                      if _norm(present[i]).lower().startswith(needle)), None)
        if found is None:
            missing.append(wanted)
        else:
            cursor = found + 1
    if missing:
        out.append(f"required line(s) missing or out of order: {missing}")


def _accounted_for(line: str, contract: dict) -> bool:
    """Whether the contract already covers this line elsewhere.

    A line checked by `headings` or `required_lines` must not ALSO count against
    `max_extra_lines`; charging it twice is what forced the cap to be widened until
    it stopped meaning anything. Bold lead-ins are how this format writes half its
    sub-headings, so they are recognised the same way `_headings` recognises them.
    """
    stripped = _norm(line).lower()
    for wanted in contract.get("required_lines") or []:
        if stripped.startswith(_norm(wanted).lower()):
            return True
    for wanted in contract.get("headings") or []:
        if _norm(wanted).rstrip(":").lower() in stripped:
            return True
    return False


def _check_extra_lines(text: str, allowed: int, contract: dict,
                       out: list[str], checked: list[str]) -> None:
    checked.append("prose outside the structure")
    extra = [line.strip() for line in text.split("\n")
             if line.strip() and not line.strip().startswith("|")
             and not line.strip().startswith("#") and not is_separator(line)
             and not _accounted_for(line, contract)]
    if len(extra) > allowed:
        out.append(f"{len(extra)} line(s) of text outside the tables, headings and "
                   f"required lines, the contract allows {allowed}: "
                   f"{' / '.join(line[:60] for line in extra[:3])}"
                   f"{' …' if len(extra) > 3 else ''}")


def verify(draft: str, contract: dict | None) -> dict:
    """Check one drafted section against its declared structural contract.

    Returns `{passed, violations, checked, arithmetic}`. `checked` names every constraint that
    was actually evaluated, because a contract declaring nothing would otherwise
    report an authoritative-looking pass over an empty check — and a pass nobody
    earned is worse than no check at all. `passed` is True with an empty `checked`
    only if the caller ran a contract that says nothing; the master schema forbids
    saving one.

    `arithmetic` is the subset of `violations` in which a stated total contradicts
    the constituents printed beside it. It exists so a caller deciding whether to
    REFUSE a change can separate that from a contract disagreement — see ADR-0024.
    """
    contract = contract or {}
    violations: list[str] = []
    checked: list[str] = []
    # The subset of `violations` that is arithmetic: a stated total its own printed
    # constituents contradict. Additive — a caller reading `violations` is
    # unaffected. See _check_totals and ADR-0024.
    arithmetic: list[str] = []
    tables = [t for t in parse_tables(draft)
              if not (t["header"] and t["header"][0] == PEER_TABLE_HEAD)]

    expected = contract.get("tables")
    if expected is not None:
        checked.append("table count")
        if len(tables) != expected:
            violations.append(f"expected {expected} table(s), found {len(tables)}")

    section_decimals = contract.get("decimals")
    for index, spec in enumerate(contract.get("table_specs") or []):
        where = f"table {index + 1}"
        if index >= len(tables):
            # already reported by the count check when the contract declared one;
            # say it anyway when it did not, or the spec would evaluate to nothing
            if expected is None:
                violations.append(f"{where} is absent, so its contract could not be checked")
                checked.append(f"{where} present")
            continue
        table = tables[index]
        decimals = spec.get("decimals", section_decimals)
        _check_columns(spec, table, where, violations, checked)
        _check_rows(spec, table, where, violations, checked)
        _check_totals(spec, table, where, decimals, violations, checked, arithmetic)
        if decimals is not None:
            _check_decimals(table, where, int(decimals), violations, checked)
        if spec.get("no_empty_cells", contract.get("no_empty_cells", False)):
            _check_empty_cells(table, where, violations, checked)

    if contract.get("headings"):
        _check_headings(draft, list(contract["headings"]), violations, checked)
    if contract.get("required_lines"):
        _check_required_lines(draft, list(contract["required_lines"]), violations, checked)
    if contract.get("max_extra_lines") is not None:
        _check_extra_lines(draft, int(contract["max_extra_lines"]), contract,
                           violations, checked)

    return {"passed": not violations, "violations": violations, "checked": checked,
            "arithmetic": arithmetic}


def declares_a_check(contract: dict | None) -> bool:
    """Whether a contract asks for anything at all. Used by the master schema to
    refuse `structure: true` with nothing behind it — a check that checks nothing
    still reports `passed` on every screen that reads it."""
    contract = contract or {}
    if contract.get("tables") is not None or contract.get("headings") \
            or contract.get("required_lines") \
            or contract.get("max_extra_lines") is not None \
            or contract.get("decimals") is not None or contract.get("no_empty_cells"):
        return True
    for spec in contract.get("table_specs") or []:
        if any(spec.get(k) for k in ("columns", "columns_start", "columns_end", "rows",
                                     "rows_required", "rows_prefixed", "totals",
                                     "no_empty_cells")) \
                or any(spec.get(k) is not None for k in ("decimals", "column_count",
                                                         "row_count", "min_rows")):
            return True
    return False
