"""Rendering a KPI framework as prompt text.

One renderer, two callers, and that is the point:

  * the orchestration worker, when a bank has switched the central framework back
    on (``kpi_injection_enabled``) and a section prompt asks for it via
    ``{{industry_kpis}}``;
  * the seed migration that turns a curated KPI master INTO the industry-specific
    section prompt, which is where sector metrics live now.

If those two rendered differently, a bank comparing the prompt it can read
against the block the model used to receive would find them disagreeing about
metrics, benchmarks or — worst — the annualisation imperative.
"""
from __future__ import annotations

from .annualisation import annualisation_instruction

EMPTY = "(no industry KPIs configured for this section)"


def kpi_line(kpi: dict) -> str:
    """One metric as the prompt states it: name, unit, direction, benchmark,
    definition, and the annualisation rule DERIVED from the declared component
    natures rather than authored per metric — so the imperative can never
    contradict the definition printed beside it."""
    polarity = "higher is better" if kpi.get("polarity") == "higher_better" else "lower is better"
    benchmark = f"; benchmark {kpi['benchmark']}" if kpi.get("benchmark") else ""
    definition = f" — {kpi['definition']}" if kpi.get("definition") else ""
    basis = annualisation_instruction(kpi.get("numerator"), kpi.get("denominator"))
    return (f"- {kpi['name']} ({kpi.get('unit', 'n/a')}, {polarity}{benchmark})"
            f"{definition}{basis}")


def kpis_for_section(kpis: list[dict], section_code: str) -> list[dict]:
    """The metrics that apply to one section. A metric with no ``sections`` list
    applies everywhere — an unscoped metric is a framework-wide one, not a
    metric for nowhere."""
    return [k for k in kpis
            if not (k.get("sections") or []) or section_code in (k.get("sections") or [])]


def render_kpi_block(kpis: list[dict], section_code: str) -> str:
    """FR-A11: the ``{{industry_kpis}}`` block for one section."""
    lines = [kpi_line(k) for k in kpis_for_section(kpis, section_code)]
    return "\n".join(lines) if lines else EMPTY
