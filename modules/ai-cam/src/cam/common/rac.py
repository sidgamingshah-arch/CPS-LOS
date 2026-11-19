"""Reading risk-acceptance criteria out of an UPLOADED document.

Credit policy is a master: bank-wide, rarely changed, and binding on people other
than the memo's author. Risk-acceptance criteria are not — they are negotiated per
obligor, so they arrive as a sheet a relationship team uploads against a party
(ADR-0010). That moves the criteria from a validated payload to free prose, and
this module is what closes the gap: it turns the sentences of a RAC sheet back
into the same criterion shape the master used, so everything downstream — the
deviation agent's prompt, the `ref` a finding quotes, the rendered section — is
unchanged by where the criteria came from.

The parse is deterministic and quotes its source. It is NOT the primary reader in
a live run: a real bank's sheet is a PDF table with its own house wording, and the
extraction agent handles that far better. This is the offline stand-in and the
fallback, and it is written to read a document composed for a human rather than a
serialisation of our own payload — a parser that only understood the format we
emit would prove nothing about the format a bank sends.

What a criterion needs to be assessable, and what happens when it is missing:

  metric      the subject. No metric, no criterion — the line is skipped.
  operator    lte / gte / eq / range / qualitative. Unrecognised comparison words
              fall to `qualitative`, which the agent still assesses in prose
              rather than silently dropping.
  threshold   the value. Read as WRITTEN, never normalised: "1.25x" is the bank's
              own precision and the agent quotes it back.
  basis       as_reported / annualised / ltm / forward_12m, or absent. Absent is
              recorded as absent, never guessed — a half-year cash flow tested
              against a full-year schedule turns a compliant 1.55x DSCR into
              0.78x, and inventing the basis is how that happens.
  severity    breach / deviation / advisory; defaults to `deviation`, the middle
              rung, because reading an unstated classification as `advisory`
              would quietly downgrade a real breach.
"""
from __future__ import annotations

import re

from .numbers import NUMBER_RE

# Comparison wording, longest phrase first so "no more than" is not read as the
# bare "than". A bank writes these a dozen ways; these are the ones that carry an
# unambiguous direction.
#
# Negation is part of the COMPARISON, never of the claim verb: "shall not exceed"
# is one lte, and letting the claim regex eat the "not" leaves a bare "exceed"
# that reads as the opposite bound.
_OPERATORS: list[tuple[str, str]] = [
    ("not be more than", "lte"), ("not be greater than", "lte"), ("not more than", "lte"),
    ("no more than", "lte"), ("not to exceed", "lte"), ("not exceed", "lte"),
    ("at most", "lte"), ("maximum of", "lte"), ("maximum", "lte"),
    ("capped at", "lte"), ("up to", "lte"), ("<=", "lte"),
    ("not be less than", "gte"), ("not less than", "gte"), ("no less than", "gte"),
    ("at least", "gte"), ("minimum of", "gte"), ("minimum", "gte"),
    ("not below", "gte"), ("not be below", "gte"), (">=", "gte"),
    ("equal to", "eq"), ("exactly", "eq"),
    ("between", "range"),
]

# Written the way orchestration._checklist_items renders it, so a sheet produced
# from a former master reads back to the same basis.
_BASES: list[tuple[str, str]] = [
    ("forward twelve-month", "forward_12m"), ("forward 12-month", "forward_12m"),
    ("trailing-twelve-month", "ltm"), ("trailing twelve month", "ltm"), ("ltm", "ltm"),
    ("annualised", "annualised"), ("annualized", "annualised"),
    ("as reported", "as_reported"),
]

_SEVERITIES = ("breach", "deviation", "advisory")

# A leading reference code, as a real RAC sheet carries one: "RAC_DSCR_01",
# "TM-RAC 4.2", "C-07". Used as the criterion code so a finding's ref survives a
# re-upload of the same sheet; without one the code is derived from the metric.
_REF_RE = re.compile(r"^\s*((?:[A-Z][A-Z0-9]*[_\-.])+[A-Z0-9]+"      # RAC_DSCR_01
                     r"|[A-Z]{2,}[_\- ]?\d+(?:\.\d+)*"              # TM-RAC 4.2
                     r"|\d+(?:\.\d+)+)\s+")                         # 4.1, 4.1.2
_SLUG_RE = re.compile(r"[^a-z0-9]+")

# Units written closed up against the number, so "1.25x" yields unit "x" rather
# than a unit-less 1.25 the agent cannot compare.
_CLOSED_UNITS = ("x", "%")

# A line short enough to be a heading, a page number or a signature block carries
# no criterion. Measured against the sample sheets: the shortest real criterion is
# 34 characters.
MIN_LINE = 20

# Criteria taken from one document. A sheet longer than this is a policy manual
# rather than a RAC sheet, and the deviation prompt cannot carry it anyway.
MAX_CRITERIA = 40


def _slug(text: str, fallback: str) -> str:
    out = _SLUG_RE.sub("_", text.strip().lower()).strip("_")[:40].strip("_")
    return out or fallback


def _severity(line: str) -> str:
    """`Classification: breach` if stated, else a bare severity word, else the
    middle rung. Never `advisory` by default — that downgrades a real breach."""
    stated = re.search(r"classification\s*[:\-]\s*([a-z]+)", line, re.I)
    if stated and stated.group(1).lower() in _SEVERITIES:
        return stated.group(1).lower()
    for word in _SEVERITIES:
        if re.search(rf"\b{word}\b", line, re.I):
            return word
    return "deviation"


def _basis(line: str) -> str:
    lowered = line.lower()
    for phrase, code in _BASES:
        if phrase in lowered:
            return code
    return ""


# The verb that turns a sentence into a requirement. A "required" form takes a
# PROSE complement ("is required: life of facility, capped at 5 years"), which is
# why the comparison has to be looked for next to the verb rather than anywhere in
# the line — "capped at" buried in that complement is not the criterion's test.
_CLAIM_RE = re.compile(r"\b(must be|must|shall be|shall|is required|are required|"
                       r"is set at)\b", re.I)

# How far past the claim verb a comparison phrase still counts as the criterion's
# own test. Measured against the sample sheets: the longest real gap is
# "must be at least" -> 1 character.
_OPERATOR_WINDOW = 16


def _operator(rest: str) -> tuple[str, int]:
    """The comparison and where it ends, looked for only NEXT TO the claim verb.

    Searching the whole line instead reads "capped at 5 years" out of a
    qualitative criterion's prose and reports a numeric threshold the credit
    committee never set.
    """
    lowered = rest.lower()
    best: tuple[str, int] = ("qualitative", -1)
    for phrase, code in _OPERATORS:
        at = lowered.find(phrase)
        if 0 <= at <= _OPERATOR_WINDOW and (best[1] < 0 or at < best[1]):
            best = (code, at + len(phrase))
    return best


def _threshold(rest: str, after: int) -> tuple[str, str]:
    """The value and its unit, as written — never normalised, because "1.25x" is
    the bank's own precision and the agent quotes it back."""
    match = NUMBER_RE.search(rest, max(after, 0))
    if not match:
        return "", ""
    raw = match.group()
    tail = rest[match.end():]
    if raw.endswith("%"):
        return raw[:-1], "%"
    for unit in _CLOSED_UNITS:
        if tail[:1].lower() == unit and not tail[1:2].isalpha():
            return raw, unit
    word = re.match(r"\s+([A-Za-z][A-Za-z'/.]{0,9})", tail)
    if word and word.group(1).strip(".'").lower() not in _NOT_A_UNIT:
        return raw, word.group(1).strip(".,;:'")
    return raw, ""


# Words that follow a figure without being its unit. Without this "7 years" reads
# correctly but "5.0 tested" would invent a unit called "tested".
_NOT_A_UNIT = ("and", "or", "of", "the", "in", "on", "to", "at", "for", "with",
               "tested", "classification", "as", "over", "per", "from")


def parse_criteria(text: str, source: str = "") -> list[dict]:
    """Every criterion stated in one RAC document, in the order the sheet states
    them.

    Each carries `quote` — the line it was read from — so a deviation can be
    traced to the sentence in the uploaded sheet that imposed it, the same way a
    figure is traced to the statement behind it.
    """
    out: list[dict] = []
    seen: set[str] = set()
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if len(line) < MIN_LINE or len(out) >= MAX_CRITERIA:
            continue
        ref = _REF_RE.match(line)
        body = line[ref.end():] if ref else line
        claim = _CLAIM_RE.search(body)
        if not claim:
            # Neither a comparison nor a requirement verb: this is narrative — a
            # covering note, an approval line, a heading. Inventing a criterion
            # from it would put words in the credit committee's mouth.
            continue
        metric = body[:claim.start()].strip(" .,:;-—")
        if len(metric) < 3:
            continue
        # the criterion's own test and value, before any guidance sentence
        rest = body[claim.end():].strip(" :,-—")
        rest = re.split(r"\.\s+Classification\b", rest, 1, flags=re.I)[0]
        # A sheet that prints the classification as a bare trailing word
        # ("... at all times. Advisory.") would otherwise carry it into the
        # threshold as if the committee had set "Advisory" as the bound.
        rest = re.sub(rf"[.,;]?\s*\b({'|'.join(_SEVERITIES)})\b\s*\.?\s*$", "",
                      rest, flags=re.I).strip(" .,;:")
        operator, after = _operator(rest)
        # A qualitative criterion states its condition in words, and those words
        # routinely contain a number: "life of facility, capped at 5 years" is a
        # horizon rule, not a 5-year threshold. Reading a figure out of it invents
        # a numeric test the credit committee never set, which the agent would
        # then report an obligor as breaching.
        threshold, unit = _threshold(rest, after) if operator != "qualitative" else ("", "")
        if not threshold:
            # An explicit comparison with a non-numeric bound is still that
            # comparison — "at least facility tenor" is a gte the agent can test.
            # Only the VALUE is prose, so the operator is kept, not overwritten.
            threshold = rest[after if after > 0 else 0:].strip(" .:,")[:120]
        out.append({"code": _code(ref, metric, seen, len(out)),
                    "metric": metric, "operator": operator,
                    "threshold": threshold, "unit": unit,
                    "severity": _severity(body), "basis": _basis(body),
                    "guidance": "", "quote": line, "source": source})
    return out


def _code(ref: re.Match | None, metric: str, seen: set[str], index: int) -> str:
    """The criterion's stable identity. A sheet's own reference code is preferred
    so a finding's `ref` survives a re-upload of the same sheet; a sheet without
    one gets a slug of the metric, which is stable for as long as the wording is.
    """
    code = _slug(ref.group(1), "") if ref else ""
    code = code or _slug(metric, f"rac_{index + 1:02d}")
    if code in seen:
        code = f"{code}_{index + 1:02d}"
    seen.add(code)
    return code


# ---------------------------------------------------------------- commentary

# The parameters a section is handed for commentary. Enough to position a figure
# against, and no more: a section is told where the bank's appetite lies, not what
# the assessment concluded, because the assessment runs after Part II is drafted
# and a section cannot be given a verdict that does not exist yet.
MAX_PARAMETERS_IN_BLOCK = 40


def render_parameters(criteria: list[dict]) -> str:
    """The obligor's negotiated target market, as commentary material.

    A section receiving this can observe its own figures against the parameters
    and say where the transaction sits — which is what makes a TM-RAC departure
    something the memo ARGUES rather than something a table asserts. It is
    deliberately not the verdicts: those are reached later, and a section handed a
    verdict it cannot see the evidence for would restate rather than reason.
    """
    if not criteria:
        return ""
    lines = ["RISK ACCEPTANCE CRITERIA (TM-RAC) NEGOTIATED FOR THIS OBLIGOR",
             "These are the bank's appetite parameters, not pass/fail controls. Where the "
             "transaction sits outside one, that is an exception to state and justify; where "
             "it sits inside, there is nothing to report.",
             ""]
    for c in criteria[:MAX_PARAMETERS_IN_BLOCK]:
        statement = c.get("statement") or c.get("metric") or c.get("code", "")
        bits = [f"- {statement}"]
        if c.get("severity"):
            bits.append(f"[classified {c['severity']}]")
        if c.get("party_name"):
            bits.append(f"(governs {c['party_name']})")
        lines.append(" ".join(bits))
        if c.get("guidance"):
            lines.append(f"    Basis on which acceptance is normally sought: {c['guidance']}")
    dropped = len(criteria) - MAX_PARAMETERS_IN_BLOCK
    if dropped > 0:
        # a silent truncation would read as a shorter sheet than the bank sent
        lines.append(f"- [{dropped} further parameter(s) not shown here; the full set is "
                     f"assessed in the Policy & RAC Deviations annexure]")
    return "\n".join(lines)
