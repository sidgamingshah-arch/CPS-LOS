"""A master is configuration a bank has to be able to read without us.

Every master version was rendered as `JSON.stringify(payload, null, 2)`. That is
the exact stored artefact — still one click away, and needed for diffing versions
and reporting a validation error verbatim — but nobody reads a 26-row template, a
50-entry product list or a 9-item policy checklist that way, and the audience for
these masters is a credit-policy team and an MRM reviewer.

There is no JS test runner in this repo, so these are structural checks over the
component: that every master type the API serves has a view, that the fields each
view names actually exist in the declared payload types, and that the raw JSON is
still reachable. The rendering itself was verified in a browser against the live
stack — 26 template rows, 50 code-list entries, 9 policy items, and the prompt.
"""
from __future__ import annotations

import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend" / "src"
VIEW = (FRONTEND / "pages" / "masters" / "PayloadView.tsx").read_text()


def test_every_master_type_the_api_serves_has_a_view():
    """`MTYPES` is the authority on what exists. A type with no branch falls back
    to JSON, which is the state this replaced — so a new master type must either
    get a view or be a deliberate, visible omission."""
    from cam.services.master_config.models import MTYPES

    handled = set(re.findall(r"case '([a-z-]+)':", VIEW))
    assert handled == set(MTYPES), {"handled": sorted(handled), "MTYPES": sorted(MTYPES)}


def test_the_raw_payload_is_still_reachable():
    """It is the artefact of record. An admin comparing versions or quoting a
    validation error needs it exactly as stored."""
    assert "JSON.stringify(payload, null, 2)" in VIEW
    assert "setRaw(!raw)" in VIEW
    # and an unknown type falls back to it rather than rendering blank
    assert "!supported || raw" in VIEW


@pytest.mark.parametrize("mtype,fields", [
    ("doctypes", ["code", "name", "description", "synonyms", "keywords", "active"]),
    ("codelists", ["name", "description", "parent_list", "entries"]),
    ("industries", ["sector_code", "sector_name", "industry_code", "industry_name"]),
    ("kpi-sets", ["industry_code", "kpis"]),
    ("policies", ["country_code", "name", "description", "items"]),
    ("templates", ["name", "segment", "relationship", "products", "sections",
                   "required_doc_types"]),
    ("prompts", ["section_code", "section_name", "scope", "prompt_text",
                 "source_doc_types", "uses_industry_kpis"]),
    ("validities", ["doctype_code", "valid_for", "unit", "measured_from", "note"]),
])
def test_each_view_renders_the_payloads_own_fields(mtype, fields):
    """A view that silently drops a field is worse than JSON: JSON at least showed
    everything. Each payload's declared fields must appear in its branch."""
    component = {"doctypes": "DoctypeView", "codelists": "CodeListView",
                 "industries": "IndustryView", "kpi-sets": "KpiSetView",
                 "policies": "PolicyView", "templates": "TemplateView",
                 "prompts": "PromptView", "validities": "ValidityView"}[mtype]
    start = VIEW.index(f"function {component}(")
    end = VIEW.index("function ", start + 10)
    body = VIEW[start:end]
    missing = [f for f in fields if f"p.{f}" not in body and f"{f}:" not in body]
    assert missing == [], {mtype: missing}


def test_the_severity_chips_use_the_house_colours():
    """A breach and an advisory must not read the same, and must not read
    differently here from the run and CAM views."""
    assert "breach: 'chip-red'" in VIEW
    assert "deviation: 'chip-amber'" in VIEW
    assert "advisory: 'chip-blue'" in VIEW


def test_the_template_grid_prints_each_part_once():
    """26 rows repeating a 45-character PART label pushed the last two columns off
    the modal. The renderer prints a part heading once above its first section;
    this grid does the same."""
    assert "grid-group" in VIEW
    assert "rows[i - 1]?.part" in VIEW
    styles = (FRONTEND / "styles.css").read_text()
    assert ".payload-grid tr.grid-group th" in styles


def test_a_data_dense_payload_gets_the_wider_modal():
    """At `wide`'s 860px the policy checklist's last column clipped."""
    modal = (FRONTEND / "components" / "Modal.tsx").read_text()
    assert "xwide?: boolean;" in modal
    assert "modal-xwide" in modal
    assert ".modal-xwide" in (FRONTEND / "styles.css").read_text()
    for page in ("MasterDetail.tsx", "PromptEditor.tsx"):
        text = (FRONTEND / "pages" / "masters" / page).read_text()
        assert "<PayloadView" in text, page
        assert "JSON.stringify" not in text, f"{page} still dumps JSON itself"


def test_the_policy_item_type_carries_the_objective_test():
    """The TS type had drifted: it declared code/requirement/category/severity/
    guidance/evidence_doc_types and omitted the whole test — metric, operator,
    threshold, unit, basis — plus the exception-table row. A view built on the
    type would have rendered a checklist with its limits missing."""
    from cam.services.master_config.schemas import PolicyItem

    types = (FRONTEND / "api" / "types.ts").read_text()
    block = types[types.index("export interface PolicyItemRow {"):]
    block = block[:block.index("}")]
    declared = set(re.findall(r"^\s*(\w+)\??:", block, re.M))
    assert set(PolicyItem.model_fields) == declared, {
        "python": sorted(set(PolicyItem.model_fields) - declared),
        "typescript": sorted(declared - set(PolicyItem.model_fields))}


# ---------------------------------------------------- RAC is not a master
def test_rac_is_not_a_master_anywhere():
    """ADR-0010. The master type is gone, so there is no CRUD surface, no
    lifecycle and — checked here — no form, no view branch and no tab."""
    from cam.services.master_config.models import MTYPES
    assert "racs" not in MTYPES and "rac" not in MTYPES

    forms = {p.name for p in (FRONTEND / "pages" / "masters" / "forms").glob("*.tsx")}
    assert not any("rac" in n.lower() for n in forms), forms
    assert "'racs'" not in VIEW

    # the masters workbench offers no RAC tab
    page = (FRONTEND / "pages" / "masters" / "MastersPage.tsx").read_text()
    tabs = set(re.findall(r"mtype: '([a-z-]+)'", page)) or set(re.findall(r"'([a-z-]+)'", page))
    assert "racs" not in tabs

    # criteria are read from an uploaded document instead
    from cam.services.master_config.models import MTYPES as _m  # noqa: F811
    assert "rac_criteria" in {d["code"] for d in __import__("json").loads(
        (ROOT / "seed" / "doctypes.json").read_text())["doctypes"]}
