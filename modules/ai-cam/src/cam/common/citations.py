"""Figure-level citations: every number in a drafted section, traced back to the
extracted facts that support it.

The extraction agent already records, for each fact, the source document and the
verbatim sentence it came from. That evidence was captured and then dropped at the
presentation layer — a reviewer reading "EBITDA margin was 18.2%" had no way to
reach the sentence behind it. This module closes that, deterministically: no model
is consulted, so a citation is a fact about arithmetic and string content rather
than a second opinion that can itself be wrong.

Three outcomes per figure, and the distinction between them is the point:

  QUOTED       the figure appears in an extracted fact — cite the fact, its source
               and its quote. This is most figures in a well-grounded section.

  DERIVED      the figure appears in NO source, but is reproduced exactly by
               arithmetic over extracted facts. This is what a credit memo is full
               of: leverage, cover, margins and days are computed, so they cannot
               be quoted. The citation names the operands and the arithmetic, so a
               reviewer checks the inputs and the sum rather than hunting for a
               number that was never in the file.

  UNATTRIBUTED nothing supports it. Kept as its own outcome rather than folded
               into "derived, probably" — an unsupported figure in a credit memo is
               the finding, not a gap in the tooling.

A derived citation says the figure is CONSISTENT WITH those operands, never that
the model computed it that way. With enough numbers on a page some combination
will reproduce some figure by coincidence; the honest claim is the arithmetic one,
and `ambiguous` marks a figure that more than one combination reproduces so a
reviewer knows to look rather than trust.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

# The same definition of "a figure" the no-fabrication backstop uses, so the two
# cannot disagree about what is worth tracing.
from .numbers import (extract_numbers, is_figure, normalise_number,
                      raw_figure_tokens)

# How many extracted facts are considered as derivation operands. The
# summarisation agent is handed at most 40 facts (see genai/assembly.py), so
# beyond that there is nothing a figure could honestly have come from.
MAX_OPERAND_FACTS = 40

# Distinct derivations reported for one figure. More than a handful is not
# evidence, it is noise — the count is reported separately so nothing is hidden.
MAX_DERIVATIONS = 3

# A bare four-digit integer in this range is a YEAR, not a measurement. Years are
# still cited — they are quoted from the sources like any other figure — but they
# are kept out of the arithmetic entirely, as operands and as targets. Without
# this the search happily reports "2024 = 2025 − 1.25", pairing a test date with a
# covenant strike: arithmetic that is true, dimensionally meaningless, and
# corrosive to a reviewer's trust in every other citation on the page.
YEAR_MIN, YEAR_MAX = 1900, 2100


def _is_year(raw: str, value: Decimal) -> bool:
    return "." not in raw and YEAR_MIN <= value <= YEAR_MAX and value == value.to_integral_value()


_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december",
           "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec")
_MONTH_ALT = "|".join(_MONTHS)


def _is_day_of_month(raw: str, item: str) -> bool:
    """A day of the month, recognised by the month standing next to it.

    The year guard catches "2024"; this catches the "31" in "year ended
    31 December 2024", which turned up as an operand in a live run and offered
    "(520 − 31) / 210" — total equity less a calendar day — as a second
    explanation for net leverage. Narrow on purpose: it needs a month name
    adjacent to the number, so a fact genuinely reporting 31.0 of something is
    unaffected.
    """
    if "." in raw:
        return False
    try:
        if not 1 <= int(raw) <= 31:
            return False
    except ValueError:
        return False
    text = item.lower()
    return bool(re.search(rf"\b{re.escape(raw)}\s+(?:{_MONTH_ALT})\b", text)
                or re.search(rf"\b(?:{_MONTH_ALT})\s+{re.escape(raw)}\b", text))


def _decimal(token: str) -> Decimal | None:
    """A figure token as a Decimal, or None when it is not a number."""
    try:
        return Decimal(normalise_number(token))
    except (InvalidOperation, ValueError):
        return None


def printed_places(raw_token: str) -> int:
    """Decimal places the figure was PRINTED to, from the token AS WRITTEN.

    This is the tolerance, and it is exact rather than an epsilon: "2.43x" claims
    three significant figures, so a candidate matches when it rounds to 2.43 at
    two decimal places. 705.0/290.0 = 2.43103… matches; 2.44 does not. No
    arbitrary relative tolerance to tune, and no false match from a figure that
    merely happens to be close.

    Read from the RAW token deliberately. The comparison key normalises "2.0" to
    "2" — correct for deciding that "4,210" and "4210.0" are one figure — but
    taking the precision from that would compare a figure printed to one decimal
    at whole-number precision, LOOSENING the tolerance and admitting a candidate
    of 2.4 as a match for a printed 2.0.
    """
    token = raw_token.replace(",", "").rstrip("%")
    return len(token.split(".")[1]) if "." in token else 0


def _matches_printed(candidate: Decimal, token: str, places: int) -> bool:
    target = _decimal(token)
    if target is None:
        return False
    quantum = Decimal(1).scaleb(-places)
    try:
        return candidate.quantize(quantum) == target.quantize(quantum)
    except InvalidOperation:  # candidate too large/small to quantise
        return False


# ------------------------------------------------------------------- operands

def _operands(facts: list[dict]) -> list[dict]:
    """The facts usable as derivation operands: those with a numeric value.

    Operands are FACTS, not loose numbers scraped from the text, so a derivation
    reads as "Total Debts (External) 705.0 / EBITDA 290.0" rather than
    "705 / 290" — the labels are what let a reviewer judge whether the arithmetic
    was the right arithmetic.
    """
    out = []
    for index, fact in enumerate(facts[:MAX_OPERAND_FACTS]):
        value = _decimal(str(fact.get("value", "")))
        if value is None or value == 0 and str(fact.get("value", "")).strip() in ("", "0"):
            continue
        raw = str(fact.get("value", "")).strip()
        item = str(fact.get("item", ""))
        if not is_figure(raw) or _is_year(raw, value) or _is_day_of_month(raw, item):
            continue
        out.append({"index": index, "value": value,
                    "item": str(fact.get("item", ""))[:120],
                    "unit": str(fact.get("unit", "") or ""),
                    "source": str(fact.get("source", "") or "")})
    return out


# The arithmetic a credit memo actually performs. Deliberately short: every extra
# operation multiplies the chance of a coincidental match, and these four cover
# leverage, cover, margin, share, net position and aggregate.
_PAIR_OPS: tuple[tuple[str, str], ...] = (
    ("ratio", "{a} / {b}"),
    ("percent", "{a} / {b} × 100"),
    ("difference", "{a} − {b}"),
    ("sum", "{a} + {b}"),
)


def _pair_value(op: str, a: Decimal, b: Decimal) -> Decimal | None:
    if op in ("ratio", "percent"):
        if b == 0:
            return None
        value = a / b
        return value * 100 if op == "percent" else value
    if op == "difference":
        return a - b
    return a + b


def _pairs(token: str, places: int, operands: list[dict]) -> list[dict]:
    """Two-operand combinations that reproduce the figure."""
    found: list[dict] = []
    for op, template in _PAIR_OPS:
        commutative = op == "sum"
        for first in operands:
            for second in operands:
                if first["index"] == second["index"]:
                    continue
                if commutative and second["index"] < first["index"]:
                    continue
                # A difference or a sum is only defined between like quantities.
                # For a ratio it is not: AED'M over tonnes is a real metric.
                if op in ("difference", "sum") and not _units_compatible([first, second]):
                    continue
                value = _pair_value(op, first["value"], second["value"])
                if value is None or not _matches_printed(value, token, places):
                    continue
                found.append(_derivation(op, template.format(
                    a=_plain(first["value"]), b=_plain(second["value"])), [first, second]))
    return found


def _net_ratios(token: str, places: int, operands: list[dict]) -> list[dict]:
    """``(a − b) / c`` — net leverage and net-of-cash cover, the computed figures a
    two-operand search cannot reach. The only three-operand form attempted: a
    search wide enough to explain any figure explains nothing."""
    found: list[dict] = []
    for a in operands:
        for b in operands:
            if a["index"] == b["index"]:
                continue
            if not _units_compatible([a, b]):
                continue  # (a − b) is only defined between like quantities
            net = a["value"] - b["value"]
            for c in operands:
                if c["index"] in (a["index"], b["index"]) or c["value"] == 0:
                    continue
                if not _matches_printed(net / c["value"], token, places):
                    continue
                found.append(_derivation(
                    "net_ratio",
                    f"({_plain(a['value'])} − {_plain(b['value'])}) / {_plain(c['value'])}",
                    [a, b, c]))
    return found


def _units_compatible(parts: list[dict]) -> bool:
    """Whether a difference or a sum between these operands is defined.

    False only when the operands state DIFFERENT units. An unstated unit cannot
    prove incompatibility, and requiring one blocks the arithmetic entirely
    whenever the extraction agent leaves the field empty — which killed net
    leverage, the single most common computed figure in a credit memo, on facts
    that were otherwise a perfect match.

    What stops the nonsense this rule was written for ("2024 = 2025 − 1.25",
    pairing a covenant date with a covenant strike) is the YEAR guard, which
    removes 2025 from the operand pool whatever its unit says.
    """
    stated = {p["unit"] for p in parts if p["unit"]}
    return len(stated) <= 1


def _all_agree(parts: list[dict], field: str) -> bool:
    """True when EVERY operand carries this field and they all carry the same one.

    Stated as "all present and all equal" rather than as a set-size comparison:
    the latter reads as though it says this and does not — a set of one source
    over two operands is 1 != 2, which made every genuine two-operand derivation
    report as crossing documents.
    """
    values = [p[field] for p in parts]
    return all(values) and len(set(values)) == 1


def _derivation(operation: str, expression: str, parts: list[dict]) -> dict:
    """One derivation, with what it crossed.

    Units have THREE states, not two: stated and equal, stated and different, or
    not stated. Reporting only "same_unit" collapsed the last two, so a reviewer
    was told operands "are stated in different units — check the basis" about
    facts that stated no unit at all. Not stated supports no claim either way.
    """
    stated = {p["unit"] for p in parts if p["unit"]}
    return {"operation": operation, "expression": expression,
            "fact_indexes": [p["index"] for p in parts],
            "same_unit": _all_agree(parts, "unit"),
            "units_differ": len(stated) > 1,
            "same_source": _all_agree(parts, "source")}


def _derivations(token: str, places: int, operands: list[dict]) -> list[dict]:
    """Arithmetic over extracted facts that reproduces the figure, searched in
    order of credibility.

    WITHIN one source document first, then across documents; pairs before the
    three-operand form. The first stage that yields anything wins, and that
    staging is not just a preference — it is what keeps the answer usable. A
    genuine ratio's inputs come off one statement, so the per-document operand
    pool is a fraction of the section's, and searching it first cuts coincidental
    matches by an order of magnitude. Searching everything at once and merely
    RANKING the results left a 40-fact section reporting nine combinations per
    figure: truthful, and useless to a reviewer.

    Cross-document derivations are still reached, because some are real — interim
    EBITDA over trailing revenue — but they are reported with ``same_source``
    false so the reviewer sees what was crossed.
    """
    by_source: dict[str, list[dict]] = {}
    for operand in operands:
        by_source.setdefault(operand["source"], []).append(operand)

    for stage in (_pairs, _net_ratios):
        found: list[dict] = []
        for group in by_source.values():
            if len(group) > 1:
                found += stage(token, places, group)
        if found:
            return _ranked(found)

    for stage in (_pairs, _net_ratios):
        found = stage(token, places, operands)
        if found:
            return _ranked(found)
    return []


def _plain(value: Decimal) -> str:
    """A Decimal as a person writes it: no exponent, no trailing zero noise."""
    text = format(value.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _dedupe(found: list[dict]) -> list[dict]:
    """One entry per distinct ARITHMETIC.

    Two facts carrying the same value are two sources for one operand, not two
    explanations of the figure — reporting them as "2 combinations reproduce this"
    would make the ambiguity warning cry wolf on its first outing.
    """
    out: list[dict] = []
    seen: set[str] = set()
    for d in found:
        if d["expression"] in seen:
            continue
        seen.add(d["expression"])
        out.append(d)
    return out


def _ranked(found: list[dict]) -> list[dict]:
    """Most credible derivation first.

    Operands drawn from ONE document and stated in the SAME unit are the credible
    ones — a ratio formed across two currencies or two reporting dates is
    arithmetic that happens to work, not a metric. Fewer operands beat more.
    """
    return _dedupe(sorted(found, key=lambda d: (not d["same_source"], not d["same_unit"],
                                                len(d["fact_indexes"]), d["operation"])))


# ------------------------------------------------------------------- the pass

def _figures_in_order(content: str) -> list[tuple[str, int]]:
    """``(comparison key, printed decimal places)`` per distinct figure, in order
    of first appearance.

    Where one figure is printed to different precisions in the same section, the
    TIGHTEST is kept: a section that says both "2.0x" and "2.00x" claims two
    decimals somewhere, and the looser tolerance would admit a candidate the
    tighter one rejects.
    """
    places: dict[str, int] = {}
    order: list[str] = []
    for raw in raw_figure_tokens(content):
        key = normalise_number(raw)
        if key not in places:
            order.append(key)
            places[key] = printed_places(raw)
        else:
            places[key] = max(places[key], printed_places(raw))
    return [(key, places[key]) for key in order]


def cite_figures(content: str, facts: list[dict],
                 grounding_numbers: set[str] | None = None,
                 external_numbers: set[str] | None = None) -> list[dict]:
    """Trace every figure in a drafted section back to the facts behind it.

    Returns one entry per DISTINCT figure, keyed by its normalised form, so the
    result survives editing: a reviewer's hover looks a figure up rather than
    trusting a character offset that the next edit invalidates. A figure the
    analyst types by hand simply has no entry, which is the truth about it.

    ``grounding_numbers`` (from the section's source documents) separates "in the
    file but not among the extracted facts" from "in no source at all" — the
    second is the fabrication signal the no-fabrication backstop already flags,
    and conflating them would make an extraction shortfall look like a fabrication.

    ``external_numbers`` is the third state: figures whose ONLY appearance is in
    material from outside the bank's own file — a news snippet, a web result. No
    fact can come from there (the extraction agent is not shown it, ADR-0026), so
    such a figure is never `quoted` or `derived`; without this it would land as
    unattributed-but-in-sources, which reads as "the extractor missed it" and is
    the wrong instruction to a reviewer. `in_external` says what actually
    happened: the number is in the file, and the file is a press summary.
    """
    external = external_numbers or set()
    quoted_index: dict[str, list[int]] = {}
    for index, fact in enumerate(facts or []):
        for token in extract_numbers(f"{fact.get('value', '')} {fact.get('quote', '')}"):
            quoted_index.setdefault(token, []).append(index)

    operands = _operands(facts or [])
    grounding = grounding_numbers or set()

    out: list[dict] = []
    for figure, places in _figures_in_order(content):
        if figure in quoted_index:
            out.append({"figure": figure, "kind": "quoted",
                        "fact_indexes": quoted_index[figure][:MAX_DERIVATIONS]})
            continue
        target = _decimal(figure)
        derivations = [] if (target is not None and _is_year(figure, target)) \
            else _derivations(figure, places, operands)
        if derivations:
            out.append({"figure": figure, "kind": "derived",
                        "derivations": derivations[:MAX_DERIVATIONS],
                        # more than one combination reproduces it: a reviewer must
                        # look, not trust
                        "ambiguous": len(derivations) > 1,
                        "derivation_count": len(derivations),
                        "fact_indexes": sorted({i for d in derivations[:MAX_DERIVATIONS]
                                                for i in d["fact_indexes"]})})
            continue
        out.append({"figure": figure, "kind": "unattributed",
                    # present in a source document but not extracted as a fact —
                    # an extraction shortfall, not a fabricated figure
                    "in_sources": figure in grounding,
                    # ...and this one is in an EXTERNAL source only, so it was
                    # never eligible to be a fact. Not a shortfall: policy.
                    "in_external": figure in external})
    return out


def citation_summary(citations: list[dict]) -> dict:
    """Counts for the run view: how much of a section is actually evidenced."""
    kinds = [c.get("kind") for c in citations or []]
    return {"figures": len(kinds),
            "quoted": kinds.count("quoted"),
            "derived": kinds.count("derived"),
            "unattributed": kinds.count("unattributed"),
            # the subset of `unattributed` whose only source is outside the bank's
            # own file. Counted separately because "we have no evidence for this"
            # and "our evidence for this is a press summary" are different things
            # to tell a credit committee.
            "external_only": sum(1 for c in citations or [] if c.get("in_external")),
            "ambiguous": sum(1 for c in citations or [] if c.get("ambiguous"))}


# ------------------------------------------------------------------ anchors
#
# WHERE IN THE DOCUMENT a fact's quote sits (CPS Theme A2: sentence-level
# traceability). A citation already names the fact it rests on, and the fact its
# source label and its verbatim quote; what a reviewer could not do was open the
# document AT that sentence. An anchor is found, never asserted: the quote is
# located in the text the section was drafted from, the page is the page whose
# span holds it (the document's own page map), and the paragraph the
# blank-line-separated block of that page it falls in. A quote that cannot be
# located gets no anchor, never a guessed page.

# A quote shorter than this, once normalised, locates too loosely to name a page.
MIN_ANCHOR_CHARS = 12
_ELLIPSIS_RE = re.compile(r"\.\.\.|…")
_PARA_BREAK_RE = re.compile(r"\n[ \t\r\f\v]*\n")
_TRIM = " \t\r\n\"'“”‘’-|.;:,"


def _normalised_with_map(text: str) -> tuple[str, list[int]]:
    """`text` with every run of whitespace folded to one space and case folded,
    and for each character kept the offset it came from in `text`."""
    out: list[str] = []
    where: list[int] = []
    in_space = False
    for i, ch in enumerate(text or ""):
        if ch.isspace():
            if not in_space and out:
                out.append(" ")
                where.append(i)
            in_space = True
            continue
        in_space = False
        for c in ch.casefold():
            out.append(c)
            where.append(i)
    return "".join(out), where


def _quote_core(quote: object) -> str:
    """The longest piece of a quote (an elided quote is cut at each ellipsis),
    normalised as `_normalised_with_map` normalises a document."""
    pieces = [p.strip(_TRIM) for p in _ELLIPSIS_RE.split(str(quote or ""))]
    best = max(pieces, key=len) if pieces else ""
    return " ".join(best.split()).casefold()


def _page_entries(page_map: list[dict], text_len: int) -> list[tuple[int, int, str]]:
    """(char_start, page number, label) of every usable page-map entry, by offset."""
    entries = []
    for entry in page_map or []:
        if not isinstance(entry, dict):
            continue
        n, start = entry.get("n"), entry.get("char_start")
        if isinstance(n, int) and isinstance(start, int) and n >= 1 \
                and 0 <= start < max(text_len, 1):
            entries.append((start, n, str(entry.get("label") or "")))
    return sorted(entries)


def _locate(text: str, page_map: list[dict], start: int) -> tuple[int | None, str, int | None]:
    """(page, page label, paragraph) of the character at `start`. The page is
    None for a document without a page map; the paragraph None when the page
    (or the document, without pages) has no paragraph breaks."""
    entries = _page_entries(page_map, len(text))
    page, label, page_start, page_end = None, "", 0, len(text)
    for i, (s, n, lab) in enumerate(entries):
        if s <= start:
            page, label, page_start = n, lab, s
            page_end = entries[i + 1][0] if i + 1 < len(entries) else len(text)
        else:
            break
    paragraph = None
    if _PARA_BREAK_RE.search(text[page_start:page_end]):
        paragraph = 1 + len(_PARA_BREAK_RE.findall(text[page_start:start]))
    return page, label, paragraph


def anchor_facts(facts: list[dict], docs: list[dict]) -> list[dict]:
    """Each fact with an `anchor` where its quote is found in one of `docs`.

    `docs`: ``[{doc_id, label, filename, kind, text, page_map}]``, the documents
    the section was drafted from, the CPS figures package among them (kind
    ``cps``, which has no pages: a figure of record is anchored to the package,
    never to a page). A fact whose source label names a document is looked for
    there first. The anchor: ``{doc_id, label, filename, kind, page,
    page_label, paragraph, char_start, char_end, basis}``. Facts are copied,
    never mutated in place.
    """
    prepared = []
    for doc in docs or []:
        text = str(doc.get("text") or "")
        if text.strip():
            norm, where = _normalised_with_map(text)
            prepared.append((doc, text, norm, where))
    out: list[dict] = []
    for fact in facts or []:
        fact = dict(fact)
        core = _quote_core(fact.get("quote"))
        if len(core) >= MIN_ANCHOR_CHARS and prepared:
            source = str(fact.get("source") or "")
            ordered = sorted(prepared,
                             key=lambda p: 0 if source and p[0].get("label") == source else 1)
            for doc, text, norm, where in ordered:
                at = norm.find(core)
                if at < 0:
                    continue
                start = where[at]
                end = where[min(at + len(core), len(where)) - 1] + 1
                page, page_label, paragraph = _locate(text, doc.get("page_map") or [], start)
                fact["anchor"] = {
                    "doc_id": doc.get("doc_id") or "", "label": doc.get("label") or "",
                    "filename": doc.get("filename") or "",
                    "kind": doc.get("kind") or "document",
                    "page": page, "page_label": page_label, "paragraph": paragraph,
                    "char_start": start, "char_end": end, "basis": "quote_located"}
                break
        out.append(fact)
    return out


def anchor_citations(citations: list[dict], facts: list[dict]) -> list[dict]:
    """Each citation with the `anchors` of the facts it rests on (deduplicated,
    in fact order). A citation with no anchored fact carries an empty list,
    which reads as "no page located", never as "no evidence"."""
    out = []
    for c in citations or []:
        c = dict(c)
        anchors, seen = [], set()
        for i in c.get("fact_indexes") or []:
            if not isinstance(i, int) or not 0 <= i < len(facts or []):
                continue
            a = (facts[i] or {}).get("anchor")
            if not a:
                continue
            key = (a.get("doc_id"), a.get("page"), a.get("paragraph"), a.get("char_start"))
            if key in seen:
                continue
            seen.add(key)
            anchors.append({**a, "fact_index": i,
                            "quote": str(facts[i].get("quote") or "")[:200]})
        c["anchors"] = anchors
        out.append(c)
    return out
