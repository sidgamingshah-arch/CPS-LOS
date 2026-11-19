"""`make structure` — what a live model's drafts say a contract could pin.

The tool is only useful if its verdicts are trustworthy, and there are three ways
to make them untrustworthy: propose a constraint the drafts do not support, emit
JSON the API would reject, or report a thin result without saying the model was not
configured. All three are pinned here.

No live model is needed to test it: the inputs are draft bodies, so synthetic
bodies exercise every path. What cannot be faked — whether a real model actually
produces stable tables — is exactly what the tool is for, and exactly what a test
must not pretend to know.
"""
from __future__ import annotations

import json
import pathlib
import sys

import pytest

from cam.common import structure
from cam.services.master_config.schemas import validate_payload

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import analyse_structure as tool  # noqa: E402

SECTIONS = {s["section_code"]: s
            for s in json.loads((ROOT / "seed" / "sections.json").read_text())}


def draft(rows: list[str], header: list[str] = None, *, cells: str = "12.5",
          prose: int = 0) -> str:
    header = header or ["Metric", "Existing", "Proposed"]
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for r in rows:
        out.append("| " + " | ".join([r] + [cells] * (len(header) - 1)) + " |")
    out += [f"A line of commentary, number {i}." for i in range(prose)]
    return "\n".join(out)


# --------------------------------------------------------------- the verdicts
def test_agreement_across_enough_drafts_is_a_pin():
    bodies = [draft(["A", "B"]) for _ in range(3)]
    rows = tool.propose("x", bodies, {})
    pin = next(f for f in rows if f.name == "table 1 rows")
    assert pin.verdict == "PIN" and pin.value == ["A", "B"]
    assert pin.field == "rows" and pin.table == 0


def test_disagreement_is_never_a_pin():
    """The failure that matters most: proposing a constraint that would fire on
    correct output. One dissenting draft is enough to stop it."""
    bodies = [draft(["A", "B"]), draft(["A", "B"]), draft(["A", "B", "C"])]
    rows = tool.propose("x", bodies, {})
    row_finding = next(f for f in rows if f.name == "table 1 rows")
    assert row_finding.verdict == "VARIES"
    assert row_finding.field == "" and row_finding.value is None
    assert "3 distinct" not in row_finding.detail  # two distinct values, not three
    assert tool.as_checks(rows, {}).get("table_specs", [{}])[0].get("rows") is None


def test_too_few_drafts_is_not_agreement():
    """Two drafts agreeing is a coincidence, not evidence — and the floor is the
    whole reason the first contracts were left loose."""
    rows = tool.propose("x", [draft(["A"]), draft(["A"])], {})
    assert all(f.verdict == "NO EVIDENCE" for f in rows), rows
    assert tool.as_checks(rows, {}) == {}


def test_the_floor_is_adjustable_but_defaults_to_three():
    assert tool.MIN_DRAFTS == 3
    two = [draft(["A"]), draft(["A"])]
    assert any(f.verdict == "PIN" for f in tool.propose("x", two, {}, min_drafts=2))
    assert all(f.verdict == "NO EVIDENCE" for f in tool.propose("x", two, {}))


def test_a_constraint_already_declared_is_not_re_proposed():
    declared = {"structure": True, "tables": 1,
                "table_specs": [{"rows": ["A", "B"]}]}
    names = [f.name for f in tool.propose("x", [draft(["A", "B"])] * 3, declared)]
    assert "tables" not in names
    assert "table 1 rows" not in names
    assert "table 1 columns" in names        # this one is still open


def test_a_cap_takes_the_ceiling_rather_than_needing_agreement():
    """A prose cap is satisfied by a bound the drafts stay under, which is a
    weaker and more useful claim than every draft writing the same number."""
    bodies = [draft(["A"], prose=1), draft(["A"], prose=3), draft(["A"], prose=2)]
    cap = next(f for f in tool.propose("x", bodies, {}) if f.name == "max_extra_lines")
    assert cap.verdict == "PIN" and cap.value == 3
    assert "range 1-3" in cap.detail


def test_a_table_of_no_figures_raises_no_decimals_candidate():
    """A ratings or attachments table holds no figures, so the candidate does not
    apply rather than agreeing vacuously — "PIN: []" told the reader nothing."""
    bodies = [draft(["Group", "Sub"], cells="3A") for _ in range(3)]
    names = [f.name for f in tool.propose("x", bodies, {})]
    assert "table 1 decimals" not in names, names


def test_mixed_decimals_in_one_table_is_not_pinnable():
    """Two decimal placings in one table means the column mixes units, so there is
    no single value to pin — and proposing one would fail correct output."""
    bodies = [draft(["A", "B"], cells="12.5") for _ in range(3)]
    bodies = [b.replace("| B | 12.5 | 12.5 |", "| B | 12 | 12 |") for b in bodies]
    dec = next(f for f in tool.propose("x", bodies, {}) if f.name == "table 1 decimals")
    assert dec.verdict == "PIN"          # the drafts DO agree with each other...
    assert dec.field == ""               # ...but there is no single placing to set
    assert "decimals" not in tool.as_checks([dec], {}).get("table_specs", [{}])[0]


# ------------------------------------------------------- the pasteable proposal
def test_the_emitted_json_is_accepted_by_the_real_validator():
    """Emitting JSON the API would reject is worse than emitting none: it reads as
    a proposal and behaves as a trap."""
    bodies = [draft(["A", "B"], prose=2) for _ in range(3)]
    proposal = tool.as_checks(tool.propose("x", bodies, {}), {})
    _, errors = validate_payload(
        "prompt", "p1_x",
        {"section_code": "p1_x", "section_name": "X", "prompt_text": "hello world here",
         "checks": proposal},
        doctype_codes=set(), prompt_keys={"p1_x"}, industry_codes=set())
    assert errors == [], (errors, proposal)


def test_the_emitted_json_turns_the_verifier_on():
    """The API refuses a contract declared with `structure` off, so a proposal
    that omitted it could never be saved."""
    proposal = tool.as_checks(tool.propose("x", [draft(["A"])] * 3, {}), {})
    assert proposal["structure"] is True


def test_an_empty_proposal_declares_nothing_rather_than_an_empty_shell():
    assert tool.as_checks([], {}) == {}
    assert "table_specs" not in tool.as_checks([], {})


def test_the_proposal_never_overwrites_what_the_bank_declared():
    declared = {"structure": True, "materiality": False,
                "table_specs": [{"rows": ["Funded", "Total"]}]}
    proposal = tool.as_checks(tool.propose("x", [draft(["A", "B"])] * 3, declared), declared)
    assert proposal["table_specs"][0]["rows"] == ["Funded", "Total"]
    assert proposal["materiality"] is False
    assert declared["table_specs"][0] == {"rows": ["Funded", "Total"]}, "mutated the input"


def test_the_proposal_merges_onto_a_real_seeded_contract():
    """The realistic use: a section that already pins rows, gaining a column pin."""
    declared = SECTIONS["p2_risk_rating"]["checks"]
    header = ["Entity Name", "Existing ORR", "Model Output ORR (1H25)", "Proposed ORR",
              "Comments"]
    bodies = [draft(["Group", "Sub"], header, cells="3A") for _ in range(3)]
    proposal = tool.as_checks(tool.propose("p2_risk_rating", bodies, declared), declared)
    _, errors = validate_payload(
        "prompt", "p2_risk_rating",
        {"section_code": "p2_risk_rating", "section_name": "Risk rating",
         "prompt_text": "hello world here", "checks": proposal},
        doctype_codes=set(), prompt_keys={"p2_risk_rating"}, industry_codes=set())
    assert errors == [], (errors, proposal)
    # and the merged contract still passes the drafts it was derived from
    assert structure.verify(bodies[0], proposal)["passed"], proposal


# ------------------------------------------------------------- offline drafts
def test_an_offline_draft_is_excluded_from_the_evidence():
    """The stand-in writes no tables, so counting its drafts would report every
    table section as unpinnable. It is skipped, and the reason is tallied."""
    class FakeApi:
        def __call__(self, path, method="GET", body=None):
            if path == "/api/runs":
                return [{"id": "r1", "cam_id": "c1"}]
            if path.startswith("/api/runs/"):
                return {"sections": [
                    {"section_code": "a", "checks": {"structure": {"drafted_offline": True}}},
                    {"section_code": "b", "checks": {"structure": {"drafted_offline": False}}},
                    {"section_code": "c", "checks": {}},
                ]}
            return {"sections": [{"section_code": "a", "content": draft(["A"])},
                                 {"section_code": "b", "content": draft(["B"])},
                                 {"section_code": "c", "content": draft(["C"])}]}

    bodies, skipped = tool.collect(FakeApi(), 10)
    assert set(bodies) == {"b"}, bodies
    assert skipped["draft came from the offline stand-in"] == 1


def test_the_default_invocation_needs_no_arguments():
    """`make structure` runs it bare, so every argument must have a working
    default — including the credentials."""
    import argparse
    import contextlib
    import io
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured), pytest.raises(SystemExit):
        tool.main.__globals__["argparse"] = argparse
        sys.argv = ["analyse_structure.py", "--help"]
        tool.main()
    help_text = captured.getvalue()
    for flag in ("--base", "--user", "--password", "--min-drafts", "--no-json"):
        assert flag in help_text, flag
    assert "required" not in help_text.lower()


def test_the_make_target_exists_and_passes_no_arguments():
    """A default workflow means `make structure`, not a remembered invocation."""
    makefile = (ROOT / "Makefile").read_text()
    assert "structure:" in makefile
    line = next(ln for ln in makefile.split("\n")
                if "scripts/analyse_structure.py" in ln)
    assert line.strip().endswith("scripts/analyse_structure.py"), line
    assert "structure" in makefile.split("\n")[0]  # declared .PHONY


def test_the_tool_never_proposes_removing_a_constraint():
    """What the bank mandates is not a thing a sample of drafts can license. Every
    finding is additive by construction — asserted over the real seeded contracts
    rather than trusted from the docstring."""
    for code, section in SECTIONS.items():
        declared = (section.get("checks") or {})
        if not declared.get("structure"):
            continue
        bodies = [draft(["A", "B"], prose=1) for _ in range(3)]
        proposal = tool.as_checks(tool.propose(code, bodies, declared), declared)
        # every declared LEAF survives. Not list equality: adding a field inside a
        # table spec legitimately changes `table_specs`, and asserting the list is
        # byte-identical would forbid the tool doing its job.
        for key, value in declared.items():
            if key != "table_specs":
                assert proposal.get(key) == value, (code, key)
        for i, spec in enumerate(declared.get("table_specs") or []):
            for field, value in spec.items():
                assert proposal["table_specs"][i].get(field) == value, (code, i, field)
