"""What happens when a preference contradicts the section's own instructions.

A section prompt is bank-governed configuration, published as a prompt master
under maker-checker. A preference profile is one analyst's display choice,
changed at will and binding on nobody. So the section wins — but that was never
stated anywhere, and both reached the model in the same request:

    system  …OUTPUT STYLE: Avoid tables; keep quantitative data inline.
                           Keep the section concise (roughly 100-150 words).
    user    …| Facility | Entity | Limit |  … Target 250-400 words.

Four of the bank's twenty-six sections hit this. Which instruction won was
whatever the model decided that day, and on a fixed-format schedule a credit
committee reads, "the model chose" is not an answer.

The resolution is to WITHHOLD the conflicting directive rather than send it with
a note saying to ignore it, so the prompt is internally consistent.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

from cam.common.rules_engine import (LENGTH, PRECEDENCE, TABLES, mandates_a_table,
                                     states_its_own_length, style_directives)

ROOT = pathlib.Path(__file__).resolve().parents[1]

PREFS = {"tonality": "crisp", "structure_bias": "bullets",
         "table_usage": "avoid", "length": "concise"}


@pytest.fixture(scope="module")
def sections():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import cam.baseline.prompts as fp
        rows = {r["section_code"]: r for r in fp.TEMPLATE["payload"]["sections"]}
        yield [(s, rows[s["section_code"]]) for s in fp.SECTIONS]
    finally:
        sys.path.pop(0)


# --------------------------------------------------------------- the detectors
@pytest.mark.parametrize("text,expected", [
    ("| Facility | Limit |\n|---|---|\n| A | 1 |", True),
    ("Emit exactly the following table and nothing else.", True),
    ("Present the covenant tests in a table.", True),
    ("Write three short paragraphs on the obligor's standing.", False),
    ("Mention the table of contents in the annexure list.", False),
])
def test_a_mandated_table_is_recognised(text, expected):
    assert mandates_a_table(text) is expected


@pytest.mark.parametrize("text,expected", [
    ("Target 250-400 words; keep block 3 to two sentences.", True),
    ("roughly 150-250 words per entity for an annual review", True),
    ("250-400 words excluding the table", True),
    ("Keep it short and analytical.", False),
    ("Quote the 2024 figure and the 2023 comparative.", False),
])
def test_a_section_stating_its_own_length_is_recognised(text, expected):
    assert states_its_own_length(text) is expected


def test_the_detectors_tolerate_an_absent_prompt():
    """`layers` need not carry a section prompt — the chat and edit paths call the
    same composer."""
    assert mandates_a_table("") is False and mandates_a_table(None) is False  # type: ignore[arg-type]
    assert states_its_own_length("") is False


# ------------------------------------------------------- the conflict is gone
def test_the_table_preference_is_withheld_where_the_section_mandates_one():
    out = style_directives(PREFS, False, None, "| Facility | Limit |\n|---|---|")
    assert TABLES["avoid"] not in out
    assert "sets its own table structure" in out
    # the rest of the profile still applies — this is a targeted withholding
    assert "crisp, analytical banking tone" in out
    assert LENGTH["concise"] in out


def test_the_length_preference_is_withheld_where_the_section_states_its_own():
    out = style_directives(PREFS, False, None, "Target 250-400 words.")
    assert LENGTH["concise"] not in out
    assert "sets its own length" in out
    assert TABLES["avoid"] in out


def test_both_can_be_withheld_at_once():
    out = style_directives(PREFS, False, None,
                           "| A | B |\n|---|---|\nTarget 250-400 words.")
    assert TABLES["avoid"] not in out and LENGTH["concise"] not in out
    assert "sets its own table structure and length" in out
    assert "applied to either" in out


def test_a_section_that_decides_nothing_still_gets_the_whole_profile():
    """The point is not to disarm preferences — it is to stop them arguing with a
    governed instruction. Where the section is silent, the analyst's choice stands."""
    out = style_directives(PREFS, False, None, "Write on the obligor's standing.")
    for directive in (TABLES["avoid"], LENGTH["concise"],
                      "crisp, analytical banking tone", "Prefer bullet points"):
        assert directive in out
    assert "sets its own" not in out


def test_the_precedence_rule_is_stated_wherever_preferences_apply():
    """A model resolving a residual conflict should know which way to resolve it,
    and a person reading the assembled prompt should see the rule."""
    out = style_directives(PREFS, False, None, "Write on the obligor.")
    assert PRECEDENCE in out


def test_a_fixed_format_section_still_ignores_preferences_outright():
    """FR-B04, unchanged: a fixed-format section takes no preference at all, so
    there is nothing to reconcile."""
    out = style_directives(PREFS, True, None, "| A |\n|---|")
    assert "standard fixed format" in out
    for directive in (TABLES["avoid"], LENGTH["concise"], PRECEDENCE):
        assert directive not in out


# ------------------------------------------------- against the shipped format
def test_no_shipped_section_receives_a_directive_that_contradicts_it(sections):
    """The regression that matters. Every section of the bank's format, against
    the most adversarial profile: avoid tables and be concise."""
    broken = []
    for section, row in sections:
        out = style_directives(PREFS, row["fixed_format"], row["length_guidance"],
                               section["prompt_text"])
        if TABLES["avoid"] in out and mandates_a_table(section["prompt_text"]):
            broken.append((section["section_code"], "told to avoid a mandated table"))
        if LENGTH["concise"] in out and states_its_own_length(section["prompt_text"]):
            broken.append((section["section_code"], "given a word count it already sets"))
    assert broken == [], broken


def test_the_conflict_is_real_and_the_count_is_known(sections):
    """A guard that would pass on a format with no conflicts in it proves nothing.
    Four sections genuinely collide; if that number moves, the format changed and
    this should be re-read rather than silently re-baselined."""
    colliding = [s["section_code"] for s, row in sections
                 if not row["fixed_format"]
                 and (mandates_a_table(s["prompt_text"])
                      or states_its_own_length(s["prompt_text"]))]
    assert sorted(colliding) == ["p1_relationship_strategy", "p2_business_assessment",
                                 "p2_ownership_management", "p2_security_collateral"]


# --------------------------------------------- both composers stay in step
def test_the_section_prompt_reaches_the_composer_through_the_existing_layers():
    """`build_system` reads it off `layers`, which the rules service already
    passes through verbatim — so the standalone service and the in-process
    library compose the same string with no contract change."""
    from cam.common.rules_engine import build_system
    layers = {"section_prompt": "| A |\n|---|", "global_rules": "", }
    out = build_system(layers, PREFS, False, None)
    assert TABLES["avoid"] not in out
    assert "sets its own table structure" in out
    # and with no section prompt on the layers, nothing is withheld
    assert TABLES["avoid"] in build_system({}, PREFS, False, None)


def test_the_rules_service_publishes_the_precedence_rule():
    """`/api/rules/house` is the declared fixed rule surface — MRM reads it to
    know what a generation is bound by. A precedence rule that is not published
    there is not part of the model risk story."""
    import inspect

    from cam.services.rules import main as rules_main
    source = inspect.getsource(rules_main)
    assert '"precedence": rules_engine.PRECEDENCE' in source
