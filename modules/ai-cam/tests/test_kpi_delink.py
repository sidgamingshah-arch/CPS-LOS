"""The central KPI framework is delinked from generation.

Sector metrics used to reach a section through {{industry_kpis}} — one generic
prompt made sector-aware at runtime. They now live in that section's own
industry-specific prompt, where the credit-policy team versions the metrics
together with the wording that uses them.

Nothing behind the old path was deleted, so these tests hold both halves: that
the injection is OFF by default, and that turning it back on still works — a
switch nobody exercises is a switch that has quietly rotted.
"""
from __future__ import annotations

import pathlib
import sys

from cam.common.kpis import kpi_line, kpis_for_section, render_kpi_block
from cam.services.orchestration import worker
from cam.services.orchestration.models import Run, SectionJob

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import cam.baseline.variants as fpv
    from cam.baseline.content import CORE_KPIS, SECTOR_KPIS
finally:
    sys.path.pop(0)

KPIS = [
    {"code": "gross_leverage", "name": "Gross Leverage", "unit": "x",
     "definition": "Debt over EBITDA", "polarity": "lower_better", "benchmark": "<= 3.5x",
     "sections": ["financial_analysis"], "numerator": "stock", "denominator": "flow"},
]


def _payload(*, injection: bool, uses_kpis: bool = True) -> dict:
    run = Run(id="r1", case_id="c1", borrower_name="Acme Steel Ltd",
              template_key="t", status="running", created_by="analyst1",
              resolution={
                  "template": {"template_instructions": ""},
                  "settings": {"kpi_injection_enabled": injection},
                  "kpis": KPIS,
                  "industry_name": "Steel and Metals",
                  "sections": [{"section_code": "financial_analysis", "order": 1,
                                "prompt": {"key": "financial_analysis", "version": 1,
                                           "payload": {
                                               "section_code": "financial_analysis",
                                               "section_name": "Financial Analysis",
                                               "prompt_text": "Assess {{borrower_name}} "
                                                              "against {{industry_kpis}}.",
                                               "uses_industry_kpis": uses_kpis,
                                               "source_doc_types": []}}}],
              })
    job = SectionJob(run_id="r1", section_code="financial_analysis", name="Financial Analysis",
                     order_no=1, input_docs=[], depends_on=[])
    return worker._section_payload(run, job)


def test_the_framework_is_not_injected_by_default():
    placeholders = _payload(injection=False)["placeholders"]
    assert placeholders["industry_kpis"] == worker.KPI_INJECTION_OFF
    # not empty: three of the bank's prompts introduce the token mid-sentence
    # ("selecting only from this framework: ..."), and a blank tail there reads as
    # a framework the model failed to receive
    assert "Gross Leverage" not in placeholders["industry_kpis"]
    assert placeholders["industry_kpis"].strip() != ""


def test_a_prompt_asking_for_the_framework_still_gets_nothing_while_delinked():
    """The prompt's own uses_industry_kpis flag is the BANK's configuration and is
    left alone; the platform setting is what gates the injection. So a section
    that still asks for the framework is told there is none rather than silently
    receiving one."""
    assert _payload(injection=False, uses_kpis=True)["placeholders"]["industry_kpis"] \
        == worker.KPI_INJECTION_OFF


def test_the_injection_still_works_when_a_bank_switches_it_back_on():
    block = _payload(injection=True)["placeholders"]["industry_kpis"]
    assert "Gross Leverage (x, lower is better; benchmark <= 3.5x)" in block
    # the annualisation imperative travels with the metric, derived from the
    # declared component natures rather than restated per metric
    assert "ANNUALISE the denominator" in block


def test_a_section_that_never_asked_for_the_framework_is_unaffected():
    assert _payload(injection=True, uses_kpis=False)["placeholders"]["industry_kpis"] \
        == worker.KPI_INJECTION_OFF


# ------------------------------------------- the masters behind it are retained

def test_the_kpi_masters_and_renderer_are_still_there():
    """Retained, not deleted: a bank that wants the central framework back has
    the data, the renderer and the switch."""
    assert len(CORE_KPIS) >= 8
    assert render_kpi_block(KPIS, "financial_analysis").startswith("- Gross Leverage")
    assert render_kpi_block([], "x").startswith("(no industry KPIs")
    # section scoping still applies: a metric bound elsewhere does not leak in
    assert kpis_for_section(KPIS, "other_section") == []


def test_the_core_kpi_concept_is_no_longer_merged_into_the_published_sets():
    """The seed publishes SECTOR metrics only. If a future edit re-merges the core
    set, the delink has silently reversed for every industry."""
    seed = (ROOT / "scripts" / "seed_cbuae_format.py").read_text()
    active = [line for line in seed.splitlines()
              if "fm.CORE_KPIS" in line and not line.strip().startswith("#")]
    assert active == [], active


# ------------------------------------------------- where the metrics went instead

def test_the_sector_metrics_reached_the_industry_prompts():
    """The migration's whole claim: what used to be injected is now IN the prompt,
    rendered by the same code, so the wording a bank reads is the wording the
    model receives."""
    variants = {v["key"]: v["payload"] for v in fpv.industry_variants()}
    steel = variants["p2_financial_analysis__steel__any"]
    for kpi in kpis_for_section(SECTOR_KPIS["steel"], "p2_financial_analysis"):
        assert kpi_line(kpi) in steel["prompt_text"], kpi["code"]
    # the token is consumed, and the variant no longer asks for an injection
    assert "{{industry_kpis}}" not in steel["prompt_text"]
    assert steel["uses_industry_kpis"] is False
    # a section keeps its identity: the memo heading and the section code are the
    # base section's, only the wording differs
    assert steel["section_code"] == "p2_financial_analysis"


def test_a_variant_is_only_built_where_the_industry_has_metrics_for_that_section():
    """An empty framework would produce a prompt that says "select only from this
    framework" and then shows nothing — worse than falling back to the base."""
    keys = {v["key"] for v in fpv.industry_variants()}
    # every sector defines financial-analysis metrics
    assert "p2_financial_analysis__steel__any" in keys
    # only shipping binds a metric to the business assessment
    assert "p2_business_assessment__shipping__any" in keys
    assert not any(k.startswith("p2_business_assessment__steel") for k in keys)
    # key risks asks for the framework but no sector binds metrics to it
    assert not any(k.startswith("p2_key_risks_mitigants__") for k in keys)


def test_the_product_variant_is_a_prompt_in_its_own_right():
    """A variant is a different prompt, not a different paragraph: its own text and
    its own source list, declared rather than inherited.

    Its extra source used to be a document the base had no reason to read. Re-cutting
    the document list (ADR-0010) folded that code into the credit-administration
    report, which the base already reads, so the shipped variant's list is now a
    superset by equality — the capability is unchanged, the shipped instance no
    longer exercises it. Asserting the superset says what is true; asserting a
    difference would only be restored by inventing a source the section does not
    need."""
    variant = fpv.product_variants()[0]
    assert variant["key"] == "p2_credit_structure__any__trade_unfunded"
    base = fpv._base("p2_credit_structure")
    # the crystallisation look-back reads the credit-administration record
    assert "cad_report" in variant["payload"]["source_doc_types"]
    assert set(base["source_doc_types"]) <= set(variant["payload"]["source_doc_types"])
    assert variant["payload"]["prompt_text"] != base["prompt_text"]
    assert "2.5x" in variant["payload"]["prompt_text"]          # the RAC's cap
    assert "24 months" in variant["payload"]["prompt_text"]     # the look-back
    # the output contract still closes the prompt — the insertion went above it
    assert variant["payload"]["prompt_text"].rstrip().endswith(
        "Never omit a mandated row and never infer a figure.")
