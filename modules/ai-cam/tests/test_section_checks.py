"""Per-section checks: the verifier, the gates, and the seeded contracts.

One `materiality.md` asked "does this draft cover everything material to a credit
decision?" of all twenty-six sections, including the twelve whose contract is a
shape rather than an argument. A mandated eight-row table cannot meaningfully fail
that question, and on a `passed: false` the bounded revision loop feeds back
`{"omissions": [...]}` — inviting the drafter to ADD to a format whose whole
contract is that nothing may be added. The pipeline never read `fixed_format`.

Three things are pinned here:

  * the verifier is a PARSER and behaves like one — same verdict every time, no
    tokens, and every finding names the row, the column and the arithmetic;
  * the pipeline honours what a section asks for, and the bank's global switch
    stays a kill switch rather than becoming an override;
  * every contract the seed ships actually holds against the format's own tables,
    and none of them can pass vacuously.
"""
from __future__ import annotations

import copy
import json
import pathlib

import pytest
from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.common import structure
from cam.services.master_config.schemas import validate_payload

from tests.test_orchestration import RESOLVED_TEMPLATE, wired  # noqa: F401
from tests.test_orchestration import _create_run

ROOT = pathlib.Path(__file__).resolve().parents[1]

# The eight-row table this whole feature exists for: Sub-Total is the sum of the
# three rows above it, Grand Total of Sub-Total plus two more, AED'M to one
# decimal, decreases in brackets.
GCA_CONTRACT = {
    "structure": True, "materiality": False, "tables": 1,
    "table_specs": [{
        "columns": ["Limit Type", "Existing Approved Total Limits", "Proposed Total Limit (a)"],
        "rows": ["Funded Limit", "Unfunded Limit", "PSR Limit", "Sub-Total",
                 "Single Issuer Risk", "Debt Underwriting Limit", "Grand Total"],
        "totals": [
            {"row": "Sub-Total", "of": ["Funded Limit", "Unfunded Limit", "PSR Limit"]},
            {"row": "Grand Total",
             "of": ["Sub-Total", "Single Issuer Risk", "Debt Underwriting Limit"]},
        ],
        "decimals": 1, "no_empty_cells": True,
    }],
    "max_extra_lines": 1,
}

GCA_DRAFT = """| Limit Type | Existing Approved Total Limits | Proposed Total Limit (a) |
|---|---|---|
| Funded Limit | 100.0 | 120.0 |
| Unfunded Limit | 50.0 | 60.0 |
| PSR Limit | 10.0 | 20.0 |
| **Sub-Total** | 160.0 | 200.0 |
| Single Issuer Risk | 25.0 | 25.0 |
| Debt Underwriting Limit | 15.0 | [not provided] |
| **Grand Total** | 200.0 | [not provided] |
"""


# ------------------------------------------------------------------ the parser
def test_the_format_s_own_table_passes_its_own_contract():
    v = structure.verify(GCA_DRAFT, GCA_CONTRACT)
    assert v["passed"], v["violations"]
    # and it says WHAT it verified, so a pass cannot be read as more than it is
    assert "table 1 rows" in v["checked"]
    assert "table 1 'Sub-Total' arithmetic" in v["checked"]
    assert "table 1 decimal places" in v["checked"]


def test_a_wrong_total_names_the_row_the_column_and_the_arithmetic():
    """A finding a drafter can act on. "The table is wrong" is not one."""
    bad = GCA_DRAFT.replace("| **Sub-Total** | 160.0 |", "| **Sub-Total** | 165.0 |")
    v = structure.verify(bad, GCA_CONTRACT)
    assert not v["passed"]
    msg = next(m for m in v["violations"] if "'Sub-Total' states" in m)
    assert "Existing Approved Total Limits" in msg
    assert "165.0" in msg and "100.0 + 50.0 + 10.0 = 160.0" in msg


def test_a_broken_total_cascades_into_the_total_built_on_it():
    """Grand Total is Sub-Total plus two rows, so breaking Sub-Total breaks it
    too — and BOTH are reported. Each total is recomputed from the figures as
    WRITTEN, not from what they should have been, so the reader sees the whole
    extent of the damage rather than one symptom of it."""
    bad = GCA_DRAFT.replace("| **Sub-Total** | 160.0 |", "| **Sub-Total** | 165.0 |")
    v = structure.verify(bad, GCA_CONTRACT)
    assert len(v["violations"]) == 2, v["violations"]
    cascade = next(m for m in v["violations"] if "'Grand Total' states" in m)
    assert "165.0 + 25.0 + 15.0 = 205.0" in cascade


def test_a_total_is_checked_column_by_column():
    """Right in one column and wrong in the next is the realistic failure, and
    naming the column is the difference between a usable finding and a shrug."""
    bad = GCA_DRAFT.replace("| **Sub-Total** | 160.0 | 200.0 |",
                            "| **Sub-Total** | 160.0 | 999.0 |")
    v = structure.verify(bad, GCA_CONTRACT)
    assert len(v["violations"]) == 1
    assert "Proposed Total Limit (a)" in v["violations"][0]


def test_an_unevidenced_constituent_makes_the_total_silent_not_wrong():
    """The prompts mandate `[not provided]` over a partial total, so a column with
    a gap in it must not be reported as an arithmetic error. Grand Total's proposed
    column is exactly this case in the fixture above, and it passes."""
    v = structure.verify(GCA_DRAFT, GCA_CONTRACT)
    assert v["passed"], v["violations"]
    assert any("Grand Total" in c for c in v["checked"])


@pytest.mark.parametrize("cell,expected", [
    ("(50.0)", "-50.0"), ("1,200.5", "1200.5"), ("74%", "74"), ("2.99x", "2.99"),
    ("74bps", "74"), ("AED'M 12.0", "12.0"), ("12.0 AED", "12.0"),
    ("[not provided]", None), ("nil", None), ("n/a", None),
    ("", None), ("see note 3", None), ("—", None),
    # NOT figures, however much they start with a digit
    ("3A", None), ("4B", None), ("USD5b", None), ("1/2/3", None), ("Ba1/Sta", None),
])
def test_the_conventions_this_format_actually_uses(cell, expected):
    got = structure.parse_number(cell)
    assert (str(got) if got is not None else None) == expected


def test_a_credit_rating_is_not_a_figure():
    """Found by running the tightening tool over three drafts of the risk-rating
    table: it proposed pinning `decimals: 0`, read off ORRs like `3A`. The old rule
    stripped ANY trailing letters, so a rating parsed as a number and a ratings
    table looked like a table of figures. A pinned `decimals: 0` there would fire
    the moment a rating or a comment carried a decimal."""
    ratings = ("3A", "4B", "2C", "USD5b", "H", "M", "L")
    assert all(structure.parse_number(r) is None for r in ratings)
    assert all(structure.decimal_places(r) is None for r in ratings)
    table = ("| Entity | Existing ORR | Proposed ORR |\n|---|---|---|\n"
             "| Group | 3A | 3A |\n| Sub | 4B | 4B |\n")
    # a decimals contract on such a table now checks nothing rather than failing it
    assert structure.verify(table, {"table_specs": [{"decimals": 1}]})["passed"]


def test_prose_containing_a_pipe_is_not_a_table():
    """A one-column table conjured out of a sentence would fail a column check on
    a draft that had done nothing wrong."""
    assert structure.parse_tables("Revenue | EBITDA grew.\nAnd more prose.") == []


def test_a_header_with_no_rows_is_still_a_table():
    """That is precisely the draft a row check needs to see and report on."""
    tables = structure.parse_tables("| A | B |\n|---|---|\n")
    assert len(tables) == 1 and tables[0]["rows"] == []


def test_decimals_polices_how_a_figure_is_WRITTEN():
    bad = GCA_DRAFT.replace("| Funded Limit | 100.0 | 120.0 |", "| Funded Limit | 100 | 120 |")
    v = structure.verify(bad, GCA_CONTRACT)
    assert any("decimal place" in m for m in v["violations"]), v["violations"]
    # ...and does not fire on the cells that are not figures
    assert not any("[not provided]" in m or "nil" in m for m in v["violations"])


def test_an_added_row_is_caught_even_when_the_arithmetic_still_works():
    bad = GCA_DRAFT.replace("| **Grand Total**", "| Settlement Limit | 5.0 | 5.0 |\n| **Grand Total**")
    v = structure.verify(bad, GCA_CONTRACT)
    assert any("Settlement Limit" in m for m in v["violations"]), v["violations"]


def test_bold_lead_ins_count_as_sub_headings_and_order_matters():
    """The financial analysis section mandates six BOLD sub-headings, not `###`
    ones. A checker that only knew about hashes would call all six missing."""
    draft = "**Performance drivers** — why.\n\n### Working capital cycle\n\ntext"
    assert structure.verify(draft, {"headings": ["Performance drivers",
                                                 "Working capital cycle"]})["passed"]
    out = structure.verify(draft, {"headings": ["Working capital cycle",
                                                "Performance drivers"]})
    assert not out["passed"]


def test_a_contract_that_declares_nothing_reports_that_it_checked_nothing():
    """The failure mode this guards is a green tick nobody earned."""
    v = structure.verify(GCA_DRAFT, {})
    assert v["passed"] and v["checked"] == []
    assert not structure.declares_a_check({})
    assert not structure.declares_a_check({"materiality": False, "critic_prompt": "x"})
    assert structure.declares_a_check({"tables": 1})


def test_the_verifier_is_deterministic_and_reads_nothing_outside_its_arguments():
    first = structure.verify(GCA_DRAFT, GCA_CONTRACT)
    for _ in range(5):
        assert structure.verify(GCA_DRAFT, GCA_CONTRACT) == first
    source = (ROOT / "src" / "cam" / "common" / "structure.py").read_text()
    for forbidden in ("import httpx", "import requests", "gateway_client", "random",
                      "datetime", "open("):
        assert forbidden not in source, forbidden


# --------------------------------------------------------- the master's refusals
def _prompt(checks) -> list[str]:
    _, errors = validate_payload(
        "prompt", "p1_x",
        {"section_code": "p1_x", "section_name": "X", "prompt_text": "hello world here",
         "checks": checks},
        doctype_codes=set(), prompt_keys={"p1_x"}, industry_codes=set())
    return errors


def test_a_verifier_with_nothing_behind_it_cannot_be_published():
    assert any("declares nothing to check" in e for e in _prompt({"structure": True}))


def test_a_contract_nobody_would_run_cannot_be_published():
    assert any("checks.structure is off" in e for e in _prompt({"tables": 1}))


def test_a_table_spec_beyond_the_table_count_cannot_be_published():
    errors = _prompt({"structure": True, "tables": 1, "table_specs": [{}, {}]})
    assert any("can never match a table" in e for e in errors)


def test_a_total_must_name_rows_the_table_has():
    errors = _prompt({"structure": True, "table_specs": [
        {"rows": ["A", "B"], "totals": [{"row": "T", "of": ["A", "B"]}]}]})
    assert any("declared rows do not contain" in e for e in errors)


def test_a_total_cannot_be_its_own_operand():
    errors = _prompt({"structure": True, "table_specs": [
        {"rows": ["A", "T"], "totals": [{"row": "T", "of": ["A", "T"]}]}]})
    assert any("names itself" in e for e in errors)


def test_an_exact_list_refuses_the_weaker_forms_alongside_it():
    """`columns`/`rows` fix the header and labels completely, so anything weaker
    beside them is redundant or contradictory and a reader cannot tell which
    without running it."""
    for spec, expect in (
        ({"rows": ["A"], "rows_required": ["A"]}, "rows is exact"),
        ({"rows": ["A"], "row_count": 1}, "rows is exact"),
        ({"rows": ["A"], "min_rows": 1}, "rows is exact"),
        ({"rows": ["A"], "rows_prefixed": ["A"]}, "rows is exact"),
        ({"columns": ["A"], "columns_end": ["A"]}, "columns is exact"),
        ({"columns": ["A"], "columns_start": ["A"]}, "columns is exact"),
        ({"columns": ["A"], "column_count": 1}, "columns is exact"),
        ({"row_count": 3, "min_rows": 2}, "row_count is exact"),
    ):
        errors = _prompt({"structure": True, "table_specs": [spec]})
        assert any(expect in e for e in errors), (spec, errors)


def test_the_tolerant_forms_combine():
    """A count with the literal columns pinned at either end is the shape
    `p1_financials_at_a_glance` and `p2_financial_analysis` actually need."""
    assert _prompt({"structure": True, "table_specs": [
        {"column_count": 6, "columns_start": ["USD'M"], "columns_end": ["FY26 Forecast"],
         "rows_required": ["Sales Revenue"], "rows_prefixed": ["CBRB"]}]}) == []


def test_a_count_cannot_contradict_what_is_named():
    assert any("column_count is 2" in e for e in _prompt(
        {"structure": True, "table_specs": [
            {"column_count": 2, "columns_start": ["a"], "columns_end": ["b", "c"]}]}))
    assert any("row_count is 2" in e for e in _prompt(
        {"structure": True, "table_specs": [
            {"row_count": 2, "rows_required": ["a", "b", "c"]}]}))


def test_turning_a_critic_off_needs_no_contract():
    assert _prompt({"materiality": False}) == []
    assert _prompt({"critic_prompt": "material means X here"}) == []


# ---------------------------------------------------------------- the pipeline
def _template_with(checks: dict, *, code: str = "exec_summary") -> dict:
    t = copy.deepcopy(RESOLVED_TEMPLATE)
    for s in t["sections"]:
        if s["section_code"] == code:
            s["prompt"]["payload"]["checks"] = checks
    return t


def _agents(wired) -> list[str]:
    return [name for name, _payload in wired["agents"]]


def _run(c, headers):
    r = _create_run(c, headers)
    assert r.status_code == 202, r.text
    return r.json()["id"]


def test_a_section_can_decline_the_materiality_critic(wired, analyst_headers, monkeypatch):
    """The point of the change. A mandated table stops being asked a question it
    cannot fail — and the other sections keep being asked."""
    from cam.services.orchestration import resolver
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_a: _template_with({"materiality": False}))
    with TestClient(orch.app) as c:
        _run(c, analyst_headers)
        from cam.services.orchestration import worker
        worker.drain()
    per_section = {}
    for name, payload in wired["agents"]:
        if name == "materiality":
            per_section.setdefault(payload["section_prompt"][:20], 0)
            per_section[payload["section_prompt"][:20]] += 1
    # exec_summary's prompt starts "Summarise {{borrower_name}}" -> resolved
    assert not any("Summarise" in k for k in per_section), per_section
    assert any("Analyse" in k for k in per_section), per_section


def test_the_banks_global_switch_stays_a_kill_switch(wired, analyst_headers, monkeypatch):
    """A section asking FOR a check must not be able to turn it back on when the
    administrator has turned it off platform-wide."""
    from cam.services.orchestration import resolver
    t = _template_with({"materiality": True})
    t["settings"] = {**t["settings"], "agents_materiality_enabled": False}
    monkeypatch.setattr(resolver, "fetch_resolved_template", lambda k, *_a: t)
    with TestClient(orch.app) as c:
        _run(c, analyst_headers)
        from cam.services.orchestration import worker
        worker.drain()
    assert "materiality" not in _agents(wired)


def test_a_real_run_pins_the_structural_contract(wired, analyst_headers, monkeypatch):
    """The contract a section was drafted under is stored on its job, and served
    with the evidence, so an accepted REVISION can be judged by it (ADR-0024).

    Driven through a real run rather than by reading the source: a grep passes
    with the assignment moved somewhere it never executes. The acceptance
    walkthrough cannot cover this either — the demonstrator template's sections
    declare no contract, so every job on it pins `{}`, correctly and pointlessly.
    """
    from cam.common.structure import verify
    from cam.services.orchestration import resolver, worker

    declared = {"structure": True, "materiality": False,
                "headings": ["Facilities", "Security"]}
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_a: _template_with(declared))
    with TestClient(orch.app) as c:
        run_id = _run(c, analyst_headers)
        worker.drain()
        evidence = c.get(f"/api/runs/{run_id}/sections/exec_summary/evidence",
                         headers=analyst_headers).json()

    assert evidence["blocks"], evidence
    block = evidence["blocks"][0]
    assert block["structure_contract"] == declared, block["structure_contract"]
    # the facts are still served beside it: re-verifying a revision needs both
    assert "facts" in block

    # ...and the contract that comes back is one that actually constrains text
    verdict = verify("## Facilities\n\ntext", block["structure_contract"])
    assert verdict["passed"] is False
    assert any("Security" in v for v in verdict["violations"])


def test_the_structure_verifier_runs_and_is_traced_with_no_tokens(wired, analyst_headers,
                                                                  monkeypatch):
    """A zero-token check that leaves no record answers "what verified this
    section" badly, so it is traced like an agent even though it is not one."""
    from cam.services.orchestration import resolver, worker
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_a: _template_with(
                            {"structure": True, "materiality": False,
                             "headings": ["Nowhere To Be Found"]}))
    with TestClient(orch.app) as c:
        run_id = _run(c, analyst_headers)
        worker.drain()
        detail = c.get(f"/api/runs/{run_id}", headers=analyst_headers).json()

    section = next(s for s in detail["sections"] if s["section_code"] == "exec_summary")
    verdict = section["checks"]["structure"]
    assert verdict["passed"] is False
    assert verdict["violations"] and "Nowhere To Be Found" in verdict["violations"][0]
    assert verdict["checked"] == ["sub-headings"]

    traced = [t for t in section["agent_trace"] if t["agent"].startswith("structure")]
    assert traced, [t["agent"] for t in section["agent_trace"]]
    assert all(t["tokens_in"] == 0 and t["tokens_out"] == 0 for t in traced)
    assert all(t.get("token_method") == "deterministic" for t in traced)


def test_a_structural_violation_is_fed_back_verbatim_for_revision(wired, analyst_headers,
                                                                  monkeypatch):
    """The violation IS the instruction — it names the row, the column and the
    arithmetic, which a generic "cover more ground" does not."""
    from cam.services.orchestration import resolver, worker
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_a: _template_with(
                            {"structure": True, "materiality": False,
                             "headings": ["Nowhere To Be Found"]}))
    with TestClient(orch.app) as c:
        _run(c, analyst_headers)
        worker.drain()

    revisions = [p for p in wired["genai"] if (p.get("feedback") or {}).get("structural_violations")]
    assert revisions, "no revision was triggered by the structural failure"
    fed = revisions[0]["feedback"]["structural_violations"]
    assert any("Nowhere To Be Found" in v for v in fed)


def test_a_verdict_says_whether_the_draft_it_judged_came_from_a_stand_in(
        wired, analyst_headers, monkeypatch):
    """The offline provider writes generic prose and no tables, so every
    mandated-table section fails its contract on a run with no model configured —
    truthfully, but about the STAND-IN. A red verdict that reads as "the bank's
    section is broken" when it means "there is no model" is a screen telling a lie,
    so the verdict records which it is, and no redraft is spent on a stand-in that
    reads only `feedback.omissions` and could not fix it anyway.
    """
    from cam.services.orchestration import resolver, worker
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_a: _template_with(
                            {"structure": True, "materiality": False,
                             "headings": ["Nowhere To Be Found"]}))

    real = resolver.genai_generate

    def offline_generate(payload):
        return {**real(payload), "offline": True}

    monkeypatch.setattr(resolver, "genai_generate", offline_generate)
    with TestClient(orch.app) as c:
        run_id = _run(c, analyst_headers)
        worker.drain()
        detail = c.get(f"/api/runs/{run_id}", headers=analyst_headers).json()

    verdict = next(s for s in detail["sections"]
                   if s["section_code"] == "exec_summary")["checks"]["structure"]
    assert verdict["passed"] is False
    assert verdict["drafted_offline"] is True
    assert "offline stand-in provider" in verdict["notes"]
    assert verdict["revisions"] == 0, "a redraft was spent on a provider that cannot fix it"
    assert not [p for p in wired["genai"] if (p.get("feedback") or {}).get("structural_violations")]


def test_a_real_provider_still_gets_its_bounded_redraft(wired, analyst_headers, monkeypatch):
    """The skip is conditioned on the stand-in, not on failing."""
    from cam.services.orchestration import resolver, worker
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_a: _template_with(
                            {"structure": True, "materiality": False,
                             "headings": ["Nowhere To Be Found"]}))
    with TestClient(orch.app) as c:
        run_id = _run(c, analyst_headers)
        worker.drain()
        detail = c.get(f"/api/runs/{run_id}", headers=analyst_headers).json()
    verdict = next(s for s in detail["sections"]
                   if s["section_code"] == "exec_summary")["checks"]["structure"]
    assert verdict["drafted_offline"] is False
    assert verdict["revisions"] == 1, verdict


def test_the_section_critic_addendum_reaches_the_materiality_agent(wired, analyst_headers,
                                                                   monkeypatch):
    from cam.services.orchestration import resolver, worker
    monkeypatch.setattr(resolver, "fetch_resolved_template",
                        lambda k, *_a: _template_with(
                            {"critic_prompt": "For THIS section, material means solvency."}))
    with TestClient(orch.app) as c:
        _run(c, analyst_headers)
        worker.drain()
    rules = [p.get("agent_rules") or "" for name, p in wired["agents"] if name == "materiality"]
    assert any("material means solvency" in r for r in rules), rules
    # ...and only for that section
    assert not all("material means solvency" in r for r in rules), rules


def test_a_section_with_no_checks_block_behaves_exactly_as_before(wired, analyst_headers):
    """Every prompt master published before `checks` existed has none, and must
    keep getting both critics and no structural verification."""
    with TestClient(orch.app) as c:
        run_id = _run(c, analyst_headers)
        from cam.services.orchestration import worker
        worker.drain()
        detail = c.get(f"/api/runs/{run_id}", headers=analyst_headers).json()
    for section in detail["sections"]:
        if section["status"] != "complete":
            continue
        assert "structure" not in (section["checks"] or {})
    assert "materiality" in _agents(wired)
    assert "consistency" in _agents(wired)


# ------------------------------------------------------------ the seeded format
def _seed_sections() -> list[dict]:
    return json.loads((ROOT / "seed" / "sections.json").read_text())


def _template_rows() -> dict[str, dict]:
    t = json.loads((ROOT / "seed" / "template.json").read_text())
    rows = t["sections"] if isinstance(t, dict) else t
    return {r["section_code"]: r for r in rows}


def test_every_seeded_contract_holds_against_the_prompt_it_came_from():
    """Each contract was derived from its section's own authored prompt, which
    contains the mandated table verbatim. If the two disagree, one of them has
    been edited without the other — which is the whole failure this catches."""
    mismatches = {}
    for s in _seed_sections():
        checks = s.get("checks")
        if not (checks or {}).get("structure"):
            continue
        prompt = (ROOT / "seed" / "prompts" / f"{s['section_code']}.md").read_text()
        specs = checks.get("table_specs") or []
        tables = structure.parse_tables(prompt)
        for i, spec in enumerate(specs):
            if i >= len(tables):
                continue
            got_rows = [r[0] for r in tables[i]["rows"]]
            if spec.get("rows") and spec["rows"] != got_rows:
                mismatches[f"{s['section_code']}[{i}].rows"] = (spec["rows"], got_rows)
            if spec.get("columns") and spec["columns"] != tables[i]["header"]:
                mismatches[f"{s['section_code']}[{i}].columns"] = (
                    spec["columns"], tables[i]["header"])
    assert mismatches == {}, mismatches


def test_no_seeded_contract_can_pass_vacuously():
    for s in _seed_sections():
        checks = s.get("checks") or {}
        if checks.get("structure"):
            assert structure.declares_a_check(checks), s["section_code"]


def test_only_sections_the_template_fixes_carry_a_structural_contract():
    rows = _template_rows()
    for s in _seed_sections():
        if (s.get("checks") or {}).get("structure"):
            assert rows[s["section_code"]]["fixed_format"], s["section_code"]


def test_every_model_drafted_fixed_format_section_has_a_contract():
    """A mandated shape with nobody checking it. The seed loader refuses this too;
    asserted here so the count is visible and a silent drop is not possible."""
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        from cam.baseline.prompts import WORKER_BUILT_SECTIONS
    finally:
        sys.path.pop(0)
    checked = {s["section_code"] for s in _seed_sections()
               if (s.get("checks") or {}).get("structure")}
    fixed = {c for c, r in _template_rows().items() if r.get("fixed_format")}
    assert fixed - WORKER_BUILT_SECTIONS == checked
    assert len(checked) == 11, sorted(checked)
    # p2_policy_exceptions is composed by the worker, never drafted by a model
    assert WORKER_BUILT_SECTIONS == frozenset({"p2_policy_exceptions"})


def test_the_table_sections_decline_the_materiality_critic():
    """The concrete outcome: a section whose contract is a shape is no longer
    asked whether it covers everything material to a credit decision."""
    declined = {s["section_code"] for s in _seed_sections()
                if (s.get("checks") or {}).get("materiality") is False}
    assert "p1_group_credit_appetite" in declined
    assert "p3_attachments" in declined
    # ...and the sections that ARGUE keep it
    for code in ("p2_financial_analysis", "p2_credit_structure", "p2_business_assessment"):
        section = next(s for s in _seed_sections() if s["section_code"] == code)
        assert (section.get("checks") or {}).get("materiality", True) is True, code


def test_the_seeded_contracts_are_accepted_by_the_real_validator():
    """`scripts/check_seed.py` covers the whole tree; this pins the `checks` half
    so a schema change that breaks them fails here with the section named."""
    doctypes = {d["code"] for d in json.loads(
        (ROOT / "seed" / "doctypes.json").read_text())["doctypes"]}
    for s in _seed_sections():
        if not s.get("checks"):
            continue
        _, errors = validate_payload(
            "prompt", s["section_code"],
            {"section_code": s["section_code"], "section_name": s["section_name"],
             "prompt_text": (ROOT / "seed" / "prompts" / f"{s['section_code']}.md").read_text(),
             "source_doc_types": s.get("source_doc_types") or [],
             "checks": s["checks"]},
            doctype_codes=doctypes, prompt_keys={s["section_code"]}, industry_codes=set())
        assert errors == [], (s["section_code"], errors)
