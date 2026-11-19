"""The memo is a credit paper, not a record of how the platform made it.

Which documents grounded a section, which internal check produced a verdict, and
whether a model ran at all are all real and all recorded — on the job's
`input_docs`, in the figure-level citations, and as `offline` on each check. The
application surfaces them through the evidence panel, the citation markers and the
run view. None of it belongs in the text a credit committee reads.

Two guards, because the text arrives by two routes: the platform WRITES some of it
(the composer's preamble, the rendered exception table, the generated annexures),
and the prompts ASK A MODEL for the rest. Closing one route only would leave the
other open the moment a real provider is configured.
"""
from __future__ import annotations

import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Vocabulary that describes the PLATFORM rather than the obligor. Matched
# case-insensitively against generated section content.
PROVENANCE = [
    r"grounded on the following sources",
    r"\(source:",
    r"\(mock\b",
    r"mock provider",
    r"offline check",
    r"offline stand-in",
    r"check agent",
    r"stand-in",
    r"Sources not provided",
    r"per the consistency check",
    r"KPI framework applied",
    r"prescribed fixed format",
]

# Internal identifiers: a checklist ref, a doctype-qualified document key.
IDENTIFIERS = [
    r"\bpolicy:[a-z0-9_]+:[a-z0-9_]+",
    r"\brac:[a-z0-9_.]+:[a-z0-9_]+",
    r"\b[a-z_]+:[A-Za-z0-9_\-]+\.(txt|pdf|docx|csv|xlsx)\b",
]


def _offending(text: str, patterns: list[str]) -> list[str]:
    return [p for p in patterns if re.search(p, text or "", re.I)]


# ------------------------------------------------ what the platform writes
def test_the_offline_composer_writes_no_provenance_into_a_section():
    """It opened every section with sixteen source labels ahead of the first
    sentence of analysis, and closed fixed-format ones with a note about the
    format."""
    from cam.common.config import get_settings
    from cam.services.genai.providers import MockProvider

    provider = MockProvider(get_settings("tests"))
    for prefs in (None, {"table_usage": "prefer"}, {"structure_bias": "bullets"}):
        content = provider.generate({
            "placeholders": {"borrower_name": "Acme Steel Ltd",
                             "industry_name": "Steel",
                             "industry_kpis": "Leverage\nInterest cover"},
            "grounding_docs": [{"label": "annual_report:Acme_FY2024.txt",
                                "doctype_code": "annual_report",
                                "text": "Sales Revenue 1,240.0. EBITDA 210.0. "
                                        "Total Debts 640.0. Total Equity 520.0."}],
            "preferences": prefs, "fixed_format": True,
            "layers": {"section_prompt": "Analyse the KPI set."},
            "feedback": {"omissions": ["Interest cover"],
                         "inconsistencies": ["3.05x"]},
        }, "system", "user").content
        assert not _offending(content, PROVENANCE), (prefs, content)
        assert not _offending(content, IDENTIFIERS), (prefs, content)
        # the data gap itself is credit content and must survive
        assert "Interest cover" in content


def test_the_mandated_exception_table_carries_no_provenance():
    from cam.services.orchestration.worker import build_policy_exceptions_section
    checklist = [
        {"ref": "policy:generic:kyc", "kind": "policy", "severity": "breach",
         "exception_family": "credit_policy", "statement": "KYC must be complete",
         "source_name": "Group credit policy"},
        {"ref": "rac:generic:gearing", "kind": "rac", "severity": "advisory",
         "exception_family": "tmrac", "statement": "Gearing must be at most 2.0x",
         "source_name": "Group RAC"},
    ]
    findings = [
        {"ref": "policy:generic:kyc", "status": "compliant",
         "rationale": "the requirement's terms appear in the draft"},
        {"ref": "rac:generic:gearing", "status": "outside", "observed": "3.1x",
         "rationale": "above the negotiated ceiling"},
    ]
    table = build_policy_exceptions_section(checklist, findings)
    assert not _offending(table, PROVENANCE), table
    assert not _offending(table, IDENTIFIERS), table
    # the finding itself is intact
    assert "3.1x" in table and "Gearing must be at most 2.0x" in table


def test_the_annexure_names_the_policy_not_its_key():
    from cam.services.orchestration.worker import build_deviation_section
    checklist = [{"ref": "policy:ae:security_perfection", "kind": "policy",
                  "severity": "breach", "source_name": "UAE country credit policy",
                  "statement": "Security must be perfected and registered",
                  "guidance": "Register the charge"}]
    findings = [{"ref": "policy:ae:security_perfection", "status": "deviation",
                 "observed": "unregistered", "rationale": "no filing evidenced"}]
    md = build_deviation_section(checklist, findings, "assessed 1 item")
    assert not _offending(md, PROVENANCE), md
    assert not _offending(md, IDENTIFIERS), md
    # a committee needs to know WHICH appetite an exception is against
    assert "UAE country credit policy" in md
    assert "Security must be perfected and registered" in md
    assert "Register the charge" in md


def test_the_gap_trailer_carries_no_provenance():
    from types import SimpleNamespace

    from cam.services.orchestration.worker import build_gap_trailer

    run = SimpleNamespace(gaps=[], resolution={})
    flagged = SimpleNamespace(
        name="Financial Analysis", status="complete", skip_reason=None, error=None,
        untraceable=["16.9"], facts=[], citations=[],
        checks={"materiality": {"passed": False, "offline": True,
                                "omissions": ["Interest cover"]},
                "consistency": {"passed": False, "offline": True,
                                "inconsistencies": ["3.05x appears in no fact"]}})
    trailer = build_gap_trailer(run, [flagged])
    assert not _offending(trailer, PROVENANCE), trailer
    assert "Interest cover" in trailer and "16.9" in trailer


# ------------------------------------------------ what the prompts ask for
def test_no_shipped_prompt_asks_a_model_to_print_its_sources():
    """The other route into the memo. Four prompts asked for it — a
    `Sources not provided: <list>` line beneath two tables, "cite the source
    document", and "with the evidencing source" — so with a real provider
    configured the provenance would be back in the text however clean the offline
    composer is."""
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        from cam.baseline.prompts import SECTIONS
        import cam.baseline.variants as fpv
        prompts = [(s["section_code"], s["prompt_text"]) for s in SECTIONS] + \
                  [(v["key"], v["payload"]["prompt_text"]) for v in fpv.all_variants()]
    finally:
        sys.path.pop(0)

    asks = [r"Sources not provided", r"cite the source", r"evidencing source",
            r"name the source", r"state the source", r"\(source:"]
    offenders = {key: _offending(text, asks) for key, text in prompts
                 if _offending(text, asks)}
    assert not offenders, offenders

    # ...while the prompts still MAP sections to their sources, which is an
    # instruction to the model and never reaches the page
    assert sum(1 for _k, t in prompts if "{{doc:" in t) > 20


@pytest.mark.parametrize("pattern", PROVENANCE + IDENTIFIERS)
def test_the_guard_patterns_actually_match_something(pattern):
    """A guard made of patterns that match nothing passes forever. Each one is
    checked against the string it was written for."""
    samples = {
        r"grounded on the following sources": "X, grounded on the following sources: a.",
        r"\(source:": "- Revenue rose *(source: annual_report)*",
        r"\(mock\b": "inside the parameter (mock)",
        r"mock provider": "without altering figures (mock provider).",
        r"offline check": "covered (offline check, not a model judgement)",
        r"offline stand-in": "Assessed by the offline stand-in.",
        r"check agent": "Materiality-check agent — omissions:",
        r"stand-in": "the offline stand-in",
        r"Sources not provided": "Sources not provided: term sheet",
        r"per the consistency check": "Figures realigned per the consistency check.",
        r"KPI framework applied": "**Industry KPI framework applied:** Leverage",
        r"prescribed fixed format": "Prepared in the bank's prescribed fixed format.",
        r"\bpolicy:[a-z0-9_]+:[a-z0-9_]+": "(`policy:ae:security_perfection`)",
        r"\brac:[a-z0-9_.]+:[a-z0-9_]+": "(`rac:rac_criteria.txt:gear_03`)",
        r"\b[a-z_]+:[A-Za-z0-9_\-]+\.(txt|pdf|docx|csv|xlsx)\b":
            "cad_report:GASG_CAD_report_2024.txt",
    }
    assert re.search(pattern, samples[pattern], re.I), pattern
