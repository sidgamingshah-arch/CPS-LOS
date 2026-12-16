"""A draft that does exactly what the prompt says must pass the contract.

This is the safety net for tightening a structural contract without a live model
in front of you. It synthesises, for each of the eleven contracted sections, the
draft the section's OWN prompt asks for — the prompt's table skeleton with its
cells filled, its relative labels resolved the way the prompt says to resolve them,
its mandated lines present — and asserts the contract passes it.

Getting a contract WRONG in the strict direction is not a stricter check, it is a
broken one: it fails a section that was drafted correctly and buys a pointless
redraft. Two of the first contracts shipped that way and this test is what found
them:

  * `p1_financials_at_a_glance` pinned five row labels the prompt calls "RELATIVE,
    not literal — replace them with the two latest audited years, the latest
    year-to-date period, then the two forecast years actually available", and
    pinned a first column the prompt says to "replace with the single presentation
    unit used throughout".
  * `p1_relationship_economics` pinned six period column headers the prompt says to
    "relabel with the evidenced periods".

Both would have failed every real draft, forever, silently costing a redraft each.
"""
from __future__ import annotations

import json
import pathlib

import pytest

from cam.common import structure

ROOT = pathlib.Path(__file__).resolve().parents[1]

SECTIONS = {s["section_code"]: s
            for s in json.loads((ROOT / "seed" / "sections.json").read_text())}
CONTRACTED = sorted(c for c, s in SECTIONS.items()
                    if (s.get("checks") or {}).get("structure"))


def prompt_tables(code: str) -> list[dict]:
    return structure.parse_tables((ROOT / "seed" / "prompts" / f"{code}.md").read_text())


def _fill(cell: str, decimals: int | None) -> str:
    """A plausible value for a data cell, honouring the declared decimal places.
    Deliberately NOT a number everywhere — a real draft carries `[not provided]`
    where the sources are silent, and the contract must accept that."""
    if decimals is None:
        return "Attached"
    return f"{12.5:.{decimals}f}" if decimals else "12"


def render(code: str, *, rows_override: dict[int, list[str]] | None = None,
           header_override: dict[int, list[str]] | None = None) -> str:
    """The draft this prompt asks for: its own tables, filled, plus every line the
    contract says must be there."""
    checks = SECTIONS[code]["checks"]
    specs = checks.get("table_specs") or []
    out: list[str] = []

    for line in checks.get("required_lines") or []:
        out.append(f"{line} 20 October 2024" if line.endswith(":**") else f"{line} none.")
        out.append("")

    for i, table in enumerate(prompt_tables(code)):
        spec = specs[i] if i < len(specs) else {}
        decimals = spec.get("decimals", checks.get("decimals"))
        header = (header_override or {}).get(i) or table["header"]
        labels = (rows_override or {}).get(i)
        if labels is None:
            labels = [r[0] for r in table["rows"]]
        out.append("| " + " | ".join(header) + " |")
        out.append("|" + "---|" * len(header))
        for label in labels:
            out.append("| " + " | ".join([label] + [_fill(label, decimals)] * (len(header) - 1)) + " |")
        out.append("")

    for heading in checks.get("headings") or []:
        out.append(f"**{heading}** — the driver, explained.")
        out.append("")
    return "\n".join(out)


def _totals_consistent(code: str, draft: str) -> str:
    """Make every declared total actually equal its constituents.

    Resolved by DEPENDENCY, not in declaration order: `Grand Total` is the sum of
    `Sub-Total` plus two more rows, so summing its operands' filler values gives
    the wrong answer — `Sub-Total` is itself already a sum. Writing it naively is
    exactly the arithmetic error the verifier is for, and it caught this fixture
    before the fixture could accuse a correct contract of being broken.
    """
    checks = SECTIONS[code]["checks"]
    lines = draft.split("\n")
    decimals = None
    totals = []
    for spec in checks.get("table_specs") or []:
        decimals = spec.get("decimals", checks.get("decimals"))
        totals += [(t["row"], t["of"]) for t in spec.get("totals") or []]
    if not totals:
        return draft

    def fmt(v: float) -> str:
        return f"{v:.{decimals}f}" if decimals else str(int(v))

    base = 12.5 if decimals else 12.0
    values: dict[str, float] = {}

    def value_of(label: str) -> float:
        if label in values:
            return values[label]
        operands = next((of for row, of in totals if row == label), None)
        values[label] = base if operands is None else sum(value_of(o) for o in operands)
        return values[label]

    for row, _of in totals:
        value_of(row)
    for j, line in enumerate(lines):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells and cells[0].replace("*", "") in values:
            want = fmt(values[cells[0].replace("*", "")])
            lines[j] = "| " + " | ".join([cells[0]] + [want] * (len(cells) - 1)) + " |"
    return "\n".join(lines)


# The two sections whose labels the prompt calls relative, resolved the way the
# prompt says to resolve them. A contract that fails THESE is a wrong contract.
RESOLVED = {
    "p1_financials_at_a_glance": {
        "rows": {0: ["2023 A", "2024 A", "2025 (YTD)", "2025 F", "2026 F"]},
        # "Replace the top-left cell with the single presentation unit used"
        "header": {0: ["USD'M", *prompt_tables("p1_financials_at_a_glance")[0]["header"][1:]]},
    },
    "p1_relationship_economics": {
        # "keep the same six-period sequence ... and relabel with the evidenced periods"
        "header": {0: ["Products", "Jan-Dec 2023 Actual", "Jan-Dec 2023 Projected Per KAP",
                       "YTD June 2024 Actual", "Jan-Dec 2024 Projected",
                       "Jan-Dec 2025 Projected", "Timeline of Path to 15%",
                       "Mandatory Comments (bullet points)"]},
    },
    "p2_financial_analysis": {
        # "FYxx Audited" with the years the sources actually state
        "header": {0: ["USD'M", "FY22 Audited", "FY23 Audited",
                       "FY24 Audited / Latest Interim", "FY25 Forecast", "FY26 Forecast"]},
        # the placeholder row resolves to the real rate; sub-rows are permitted
        "rows": {0: ["Currency @ Exchange Rate: USD/AED 3.6725",
                     *[r[0] for r in prompt_tables("p2_financial_analysis")[0]["rows"]][1:],
                     "  EBITDA per available seat km"]},
    },
    "p2_banking_relationships": {
        # one column per real bank; the two date-suffixed labels carry real dates
        "header": {0: ["Bank", "Emirates NBD", "FAB", "Mashreq", "Total", "SOTL"]},
        "rows": {0: ["Total Limits (AEDM)", "Security offered",
                     "CBRB 30-Jun-2025", "AECB 30-Jun-2025"]},
    },
    "p2_risk_rating": {
        # one row per entity — the prompt's skeleton has none
        "rows": {0: ["Gulf Aviation Services Group PJSC", "Gulf Aviation Technic LLC"]},
        "header": {0: ["Entity Name", "Existing ORR", "Model Output ORR (1H25)",
                       "Proposed ORR", "Comments"]},
    },
    "p2_credit_structure": {
        # one row per facility, then the mandatory Total
        "rows": {0: ["Term Loan", "Working Capital", "Total"]},
    },
    "p1_signoff": {
        # a drafter's own markup style for the line break
        "rows": {0: ["RCO<br/>Name:", "Product RM (GTB/GM)<br />Name:", "Site CEO<br>Name:"]},
    },
}


def compliant_draft(code: str) -> str:
    resolved = RESOLVED.get(code, {})
    draft = render(code, rows_override=resolved.get("rows"),
                   header_override=resolved.get("header"))
    return _totals_consistent(code, draft)


@pytest.mark.parametrize("code", CONTRACTED)
def test_a_compliant_draft_passes_the_contract(code):
    """The whole point. If this fails, the CONTRACT is wrong, not the draft."""
    draft = compliant_draft(code)
    verdict = structure.verify(draft, SECTIONS[code]["checks"])
    assert verdict["passed"], (code, verdict["violations"], draft[:600])


@pytest.mark.parametrize("code", CONTRACTED)
def test_the_contract_actually_checked_something(code):
    """A pass over nothing is worse than no check. Every contract must evaluate at
    least three constraints — the count is what the tightening pass bought."""
    verdict = structure.verify(compliant_draft(code), SECTIONS[code]["checks"])
    assert len(verdict["checked"]) >= 3, (code, verdict["checked"])


def _drop_a_mandated_row(code: str, draft: str) -> str | None:
    """Remove a row the contract actually mandates, or None if it mandates none.

    Contract-aware on purpose. Deleting the LAST row would have deleted the
    optional sub-row that `p2_financial_analysis` expressly permits, and would
    have left `p2_risk_rating` still above its floor of one — in both cases the
    contract was right to stay quiet and the test would have been accusing it.
    """
    checks = SECTIONS[code]["checks"]
    spec = (checks.get("table_specs") or [{}])[0]
    mandated: list[str] = list(spec.get("rows") or spec.get("rows_required") or [])
    if mandated:
        target = mandated[-1]
        return "\n".join(line for line in draft.split("\n")
                         if structure._norm(line.strip().strip("|").split("|")[0]) != target)
    lines = draft.split("\n")
    body = [i for i, line in enumerate(lines)
            if line.strip().startswith("|") and not structure.is_separator(line)]
    floor = spec.get("row_count") or spec.get("min_rows")
    if floor is None:
        return None
    # drop down to one below whatever the contract will tolerate
    keep = max(0, floor - 1)
    doomed = set(body[1 + keep:])           # body[0] is the header row
    return "\n".join(line for i, line in enumerate(lines) if i not in doomed)


@pytest.mark.parametrize("code", CONTRACTED)
def test_the_contract_still_catches_a_dropped_row(code):
    """Passing a compliant draft is half the job; the other half is failing a
    non-compliant one. Every contract here mandates rows one way or another —
    exactly, by requirement, by count, or by floor — so removing what it mandates
    must be noticed."""
    broken = _drop_a_mandated_row(code, compliant_draft(code))
    assert broken is not None, f"{code} mandates no rows at all — is its contract worth having?"
    verdict = structure.verify(broken, SECTIONS[code]["checks"])
    assert not verdict["passed"], (code, "a dropped row went unnoticed", verdict["checked"])


@pytest.mark.parametrize("code", CONTRACTED)
def test_the_contract_catches_loose_prose_where_it_caps_it(code):
    checks = SECTIONS[code]["checks"]
    if checks.get("max_extra_lines") is None:
        pytest.skip("this section's narrative is its content; no cap declared")
    draft = compliant_draft(code)
    padded = draft + "\n" + "\n".join(
        f"An extra paragraph of commentary, number {i}." for i in range(12))
    assert not structure.verify(padded, checks)["passed"], code


def test_a_relative_label_is_never_pinned_literally():
    """The defect class this whole file exists for: a prompt that tells the drafter
    to REPLACE a label, against a contract that requires it verbatim.

    Detected from the prompt itself rather than from a list, so a future prompt
    that starts generating a label is caught even if nobody remembers to look.
    """
    signals = ("relative, not literal", "replace them with", "replace the top-left",
               "relabel with the evidenced", "substituting the actual")
    offenders = {}
    for code in CONTRACTED:
        text = (ROOT / "seed" / "prompts" / f"{code}.md").read_text().lower()
        if not any(s in text for s in signals):
            continue
        for i, spec in enumerate(SECTIONS[code]["checks"].get("table_specs") or []):
            if spec.get("rows") and spec.get("columns"):
                offenders[f"{code}[{i}]"] = "pins BOTH rows and columns exactly"
    assert offenders == {}, offenders


def test_every_contracted_section_is_covered_here():
    """A twelfth contract added without a compliant-draft case would be untested,
    and this file is the only thing standing between a tightening and a silent
    false failure in production."""
    assert len(CONTRACTED) == 11, CONTRACTED
