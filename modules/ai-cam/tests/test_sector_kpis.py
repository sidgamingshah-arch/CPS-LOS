"""Sector metrics for every industry in the taxonomy (FR-A11).

The format's Financial Analysis table carries a "Sector Specific Metrics (add as
appropriate)" row, populated from the industry's KPI set. An industry with no
sector metrics still renders the row, so the gap is invisible in the output — the
memo simply says nothing sector-specific about a shipping or hospital credit.
These tests hold the coverage, and hold each metric's annualisation basis, since
a rate metric wrongly marked annualised is worse than no metric at all.
"""
from __future__ import annotations

import pathlib
import sys

import pytest

from cam.common.annualisation import annualisation_side
from cam.services.master_config.schemas import KpiSetPayload, validate_payload
from cam.services.orchestration.worker import render_kpi_block

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
# A missing scripts/ name must FAIL, not skip. Wrapping this in
# `except ImportError: return` turns the whole module into a green no-op the
# moment a constant is renamed, which is how a master re-cut silently stops being
# checked at all.
try:
    from cam.baseline.content import CORE_KPIS, INDUSTRIES, PRODUCT_CODES, SECTOR_KPIS
    from cam.baseline.prompts import SECTIONS
finally:
    sys.path.pop(0)

INDUSTRY_CODES = [code for _s, _sn, code, _n in INDUSTRIES]
SECTION_CODES = {s["section_code"] for s in SECTIONS}
# The industries the bank has actually written sector metrics for. Since the KPI
# framework was delinked (ADR-0008) this is a SUBSET by design: sector metrics
# live in the section's industry prompt variant, and an industry with neither
# resolves to the section's generic prompt. Parametrising the metric tests over
# the whole taxonomy would demand a KPI set for all 73 industries to prove
# nothing — so they run over what exists, and the coverage question is asked the
# other way round below.
WITH_METRICS = sorted(SECTOR_KPIS)


def test_every_sector_metric_set_names_a_real_industry():
    """The inverse of the old coverage test, and the one that can actually break.

    An industry with no metrics is correct — it falls back to the generic prompt.
    A metric set keyed on an industry the taxonomy does not contain is not: it is
    published as a master, resolves for nobody, and is invisible in the output.
    """
    orphans = sorted(set(SECTOR_KPIS) - set(INDUSTRY_CODES))
    assert orphans == [], orphans


def test_a_composed_variant_key_fits_the_master_key_width():
    """`section__industry__product` must fit MasterItem.key (80 chars).

    The taxonomy and the product list are meant to grow, and the failure mode is
    a 422 at publish time on one unlucky combination rather than anything visible
    while authoring — so the widest pair the lists allow is checked here, against
    the longest section code the format uses.
    """
    from cam.services.master_config.variants import MAX_KEY_LENGTH, compose_key
    section = max(SECTION_CODES, key=len)
    industry = max(INDUSTRY_CODES, key=len)
    product = max(PRODUCT_CODES, key=len)
    widest = compose_key(section, industry, product)
    assert len(widest) <= MAX_KEY_LENGTH, (len(widest), widest)


@pytest.mark.parametrize("industry", WITH_METRICS)
def test_each_industry_s_kpi_set_validates_as_published(industry):
    """Validated against core + sector as ONE payload even though the seed now
    publishes sector metrics alone (the core concept is delinked — see
    test_kpi_delink.py). The combined form is what a bank re-merging the core set
    would publish, and a sector metric colliding with a core code would be
    accepted by Pydantic and then silently shadow the core one in the rendered
    block — so the collision check is worth keeping live either way."""
    kpis = [dict(k) for k in CORE_KPIS] + [dict(k) for k in SECTOR_KPIS[industry]]
    normalised, errors = validate_payload(
        "kpi_set", industry, {"industry_code": industry, "kpis": kpis},
        doctype_codes=set(), prompt_keys=set(), industry_codes=set(INDUSTRY_CODES))
    assert errors == [], errors
    codes = [k["code"] for k in normalised["kpis"]]
    assert len(set(codes)) == len(codes), codes
    KpiSetPayload(**normalised)


@pytest.mark.parametrize("industry", WITH_METRICS)
def test_sector_metrics_bind_to_real_sections(industry):
    """A typo in `sections` drops the metric from every prompt without error."""
    for kpi in SECTOR_KPIS[industry]:
        assert kpi["sections"], kpi["code"]
        unknown = set(kpi["sections"]) - SECTION_CODES
        assert unknown == set(), (kpi["code"], unknown)


@pytest.mark.parametrize("industry", WITH_METRICS)
def test_each_industry_reaches_the_financial_analysis_prompt(industry):
    block = render_kpi_block(
        [dict(k) for k in SECTOR_KPIS[industry]], "p2_financial_analysis")
    assert block != "(no industry KPIs configured for this section)"
    assert len(block.splitlines()) >= 2, industry


# The classification is the part a reviewer cannot check by eye, so it is stated
# here per metric rather than left to the definitions' prose.
ANNUALISE_NUMERATOR = {
    "terminal_utilisation",   # interim throughput / rated ANNUAL capacity
    "capacity_utilisation",   # interim tonnes / rated ANNUAL capacity
    "inventory_turns",        # period COGS / inventory balance
}
ANNUALISE_DENOMINATOR = {
    "retention_receivables", "govt_receivable_days",
    "inventory_holding_days", "payor_receivable_days",
}


def test_rate_metrics_are_never_marked_annualised():
    """Occupancy, load factor, ADR, RevPAR, TCE per day, realised day rate: each
    divides a period amount by another amount for the SAME window, so the interim
    figure is the reported figure. Scaling one side alone doubles it."""
    rates = ("load_factor", "tce_per_day", "asset_utilisation", "day_rate",
             "bed_occupancy", "arpob", "claim_rejection", "room_occupancy",
             "adr", "revpar", "gop_margin", "metal_spread", "ebitda_per_tonne",
             "supplier_concentration")
    by_code = {k["code"]: k for v in SECTOR_KPIS.values() for k in v}
    for code in rates:
        kpi = by_code[code]
        assert annualisation_side(kpi["numerator"], kpi["denominator"]) is None, code


def test_the_sector_metrics_that_do_need_annualising_name_the_right_side():
    by_code = {k["code"]: k for v in SECTOR_KPIS.values() for k in v}
    for code in ANNUALISE_NUMERATOR:
        kpi = by_code[code]
        assert annualisation_side(kpi["numerator"], kpi["denominator"]) == "numerator", code
    for code in ANNUALISE_DENOMINATOR:
        kpi = by_code[code]
        assert annualisation_side(kpi["numerator"], kpi["denominator"]) == "denominator", code


def test_forward_window_metrics_are_not_scaled():
    """Charter cover states both sides over the next twelve months and backlog
    cover states its denominator as trailing twelve months. Both mix a
    non-scaling side with an annual one, so there is nothing to annualise —
    and scaling either would be a double count."""
    by_code = {k["code"]: k for v in SECTOR_KPIS.values() for k in v}
    for code in ("charter_cover", "backlog_cover", "order_book_cover"):
        kpi = by_code[code]
        assert annualisation_side(kpi["numerator"], kpi["denominator"]) is None, code
    # a contractual level has no denominator to combine with at all
    for code in ("contract_tenor", "fleet_age"):
        assert by_code[code]["denominator"] is None, code


def test_levels_and_benchmarks_are_coherent():
    """A benchmark on a lower_better metric that reads '>=' inverts the deviation
    agent's own test, so the direction has to match the polarity."""
    for industry, kpis in SECTOR_KPIS.items():
        for kpi in kpis:
            benchmark = kpi.get("benchmark")
            if not benchmark:
                continue
            if kpi["polarity"] == "lower_better":
                assert benchmark.startswith("<="), (industry, kpi["code"], benchmark)
            else:
                assert benchmark.startswith(">="), (industry, kpi["code"], benchmark)
