"""Part grouping: a template groups consecutive sections under a named part
(e.g. "PART I: CREDIT REQUEST"), and the part heading is rendered by the
platform — validated at publish time, carried through the run onto the CAM, and
printed once per part by the DOCX/PDF exporters and the chat document context.

The point of the design is that a part heading is configuration, not model
output: it survives regeneration and manual editing, and no prompt has to
remember to write it.
"""
from __future__ import annotations

import copy

from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.services.master_config import schemas
from cam.services.output.exports import _with_part_breaks, render_docx, render_pdf

# registers the shared orchestration fakes as fixtures
from tests.test_orchestration import (  # noqa: F401
    RESOLVED_TEMPLATE, _create_run, wired)


def _tmpl_errors(sections):
    payload = {"name": "Corp CAM", "segment": "corporate", "relationship": "etb",
               "sections": sections, "required_doc_types": []}
    codes = {s["section_code"] for s in sections}
    _, errors = schemas.validate_payload("template", "tmpl", payload,
                                         doctype_codes=set(), prompt_keys=codes,
                                         industry_codes=set())
    return errors


# ------------------------------------------------------------------ validation
def test_contiguous_parts_accepted():
    assert _tmpl_errors([
        {"order": 1, "section_code": "a", "part": "PART I"},
        {"order": 2, "section_code": "b", "part": "PART I"},
        {"order": 3, "section_code": "c", "part": "PART II"}]) == []


def test_interleaved_part_rejected():
    """I, II, I would print PART I's heading twice and split the part."""
    errs = _tmpl_errors([
        {"order": 1, "section_code": "a", "part": "PART I"},
        {"order": 2, "section_code": "b", "part": "PART II"},
        {"order": 3, "section_code": "c", "part": "PART I"}])
    assert any("not contiguous" in e for e in errs)


def test_interleaved_detected_by_order_not_list_position():
    """Rows may arrive in any order; contiguity is a property of `order`."""
    errs = _tmpl_errors([
        {"order": 3, "section_code": "c", "part": "PART I"},
        {"order": 1, "section_code": "a", "part": "PART I"},
        {"order": 2, "section_code": "b", "part": "PART II"}])
    assert any("not contiguous" in e for e in errs)


def test_part_is_optional():
    assert _tmpl_errors([{"order": 1, "section_code": "a"},
                         {"order": 2, "section_code": "b"}]) == []


def test_unparted_sections_cannot_bracket_a_part():
    """Blank is itself a group, so blank/PART I/blank is an interleaved blank."""
    errs = _tmpl_errors([
        {"order": 1, "section_code": "a"},
        {"order": 2, "section_code": "b", "part": "PART I"},
        {"order": 3, "section_code": "c"}])
    assert any("not contiguous" in e for e in errs)


# --------------------------------------------------------------- part breaks
def test_part_break_only_on_first_section_of_each_part():
    sections = [{"part": "PART I", "name": "a"}, {"part": "PART I", "name": "b"},
                {"part": "PART II", "name": "c"}, {"part": "", "name": "d"}]
    assert [p for p, _ in _with_part_breaks(sections)] == ["PART I", None, "PART II", None]


def test_part_break_tolerates_missing_and_whitespace_labels():
    sections = [{"name": "a"}, {"part": "  ", "name": "b"}, {"part": " PART I ", "name": "c"}]
    assert [p for p, _ in _with_part_breaks(sections)] == [None, None, "PART I"]


# ------------------------------------------------------------------- exporters
def _cam_with_parts() -> dict:
    return {
        "title": "CAM — Gulf Aviation", "template_key": "ca-full-review-wb-etb",
        "status": "final", "run_id": "r1",
        "sections": [
            {"section_code": "s1", "name": "Key Facts", "part": "PART I: CREDIT REQUEST",
             "content": "Body one."},
            {"section_code": "s2", "name": "Credit Summary", "part": "PART I: CREDIT REQUEST",
             "content": "Body two."},
            {"section_code": "s3", "name": "Financial Analysis",
             "part": "PART II: DUE DILIGENCE", "content": "Body three."},
        ],
    }


def test_docx_prints_each_part_heading_once_above_its_first_section():
    from docx import Document
    import io

    doc = Document(io.BytesIO(render_docx(_cam_with_parts())))
    headings = [p.text for p in doc.paragraphs if p.style.name.startswith("Heading")]
    assert headings.count("PART I: CREDIT REQUEST") == 1
    assert headings.count("PART II: DUE DILIGENCE") == 1
    # the part heading immediately precedes the first section of that part, and
    # section headings sit one level below it
    assert headings.index("PART I: CREDIT REQUEST") < headings.index("Key Facts")
    assert headings.index("Key Facts") < headings.index("PART II: DUE DILIGENCE")
    assert headings.index("PART II: DUE DILIGENCE") < headings.index("Financial Analysis")
    levels = {p.text: p.style.name for p in doc.paragraphs if p.style.name.startswith("Heading")}
    assert levels["PART I: CREDIT REQUEST"] == "Heading 1"
    assert levels["Key Facts"] == "Heading 2"


def test_pdf_renders_with_parts():
    assert render_pdf(_cam_with_parts())[:4] == b"%PDF"


def test_exports_unchanged_without_parts():
    """A template with no part structure renders exactly as it did before."""
    from docx import Document
    import io

    cam = _cam_with_parts()
    for s in cam["sections"]:
        s["part"] = ""
    doc = Document(io.BytesIO(render_docx(cam)))
    headings = [p.text for p in doc.paragraphs if p.style.name.startswith("Heading")]
    assert "Key Facts" in headings
    assert not any(h.startswith("PART ") for h in headings)


# ------------------------------------------------------- run -> CAM propagation
def test_part_is_carried_from_template_onto_the_section_jobs(wired, analyst_headers,
                                                            monkeypatch):
    """The part label a maker configured on the template must reach the CAM, since
    that is where the exporters read it from — no prompt is involved."""
    resolved = copy.deepcopy(RESOLVED_TEMPLATE)
    resolved["sections"][0]["part"] = "PART I: SUMMARY"
    resolved["sections"][1]["part"] = "PART II: ASSESSMENT"
    resolved["template"]["generated_sections_part"] = "ANNEXURES"
    monkeypatch.setattr(orch.resolver, "fetch_resolved_template", lambda k, *_axes: resolved)

    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        parts = {s["section_code"]: s["part"] for s in run["sections"]}
    assert parts["exec_summary"] == "PART I: SUMMARY"
    assert parts["financial_analysis"] == "PART II: ASSESSMENT"
    # a section the template left unlabelled stays unlabelled rather than
    # inheriting the previous section's part
    assert parts["project_review"] == ""


# ------------------------------------- no section owns its own heading
# The renderer prints "## <section name>" from the CAM section, so anything that
# produces section CONTENT — a prompt or a deterministic builder — must not emit a
# section heading of its own, or the reader sees it twice.
def test_deviation_section_does_not_emit_its_own_heading():
    from cam.services.orchestration.worker import build_deviation_section

    checklist = [{"ref": "policy:ae:olmpl", "text": "Stay within OLMPL.",
                  "severity": "deviation"},
                 {"ref": "rac:term_loan:leverage", "text": "Leverage at most 5x.",
                  "severity": "deviation"}]
    findings = [{"ref": "policy:ae:olmpl", "status": "deviation", "rationale": "breached"},
                {"ref": "rac:term_loan:leverage", "status": "compliant", "rationale": "3x"}]

    for content in (
        build_deviation_section(checklist, findings, "notes"),
        build_deviation_section(checklist, findings, "", unavailable=True),
        build_deviation_section([], [], ""),
    ):
        assert content.strip()
        assert not any(line.startswith("# ") or line.startswith("## ")
                       for line in content.splitlines()), content[:200]


def test_gap_trailer_does_not_emit_its_own_heading():
    from cam.services.orchestration.models import Run, SectionJob
    from cam.services.orchestration.worker import build_gap_trailer

    run = Run(case_id="c1", template_key="t1",
              gaps=[{"doctype_code": "audited_financials", "reason": "not supplied"}])
    jobs = [SectionJob(run_id="r1", section_code="a", name="A", status="skipped",
                       skip_reason="no such doctype"),
            SectionJob(run_id="r1", section_code="b", name="B", status="failed",
                       error="boom")]
    content = build_gap_trailer(run, jobs)
    assert content.strip()
    assert not any(line.startswith("# ") or line.startswith("## ")
                   for line in content.splitlines()), content[:200]


def test_authored_format_prompts_do_not_instruct_a_section_heading():
    """The 26 authored section prompts for the bank's Credit Application format
    must leave headings to the renderer (they may still use ### sub-headings)."""
    import pathlib
    import sys

    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.prompts import SECTIONS
    finally:
        sys.path.pop(0)

    offenders = {}
    for s in SECTIONS:
        bad = [ln for ln in s["prompt_text"].splitlines()
               if ln.lstrip().startswith(("# ", "## ", "`# ", "`## "))]
        if bad:
            offenders[s["section_code"]] = bad[:2]
    assert offenders == {}, offenders
