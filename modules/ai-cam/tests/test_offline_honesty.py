"""An offline result must not be readable as an assessed one.

The platform ships with an offline composer so it runs with no model configured.
That is a product capability, not demonstration scaffolding — but it means a
deployment that merely forgot to configure egress produces memos rather than
failing, so every offline verdict has to be legible as one. Most already said so.
These are the ones that did not, each of which reached a surface a credit officer
reads as a finding.
"""
from __future__ import annotations

from cam.common.config import get_settings
from cam.services.genai import agents
from cam.services.orchestration import resolver


# ------------------------------------------------- the checker verdicts
def test_the_offline_materiality_verdict_says_it_is_offline():
    """The run page renders this verdict as a green tick. "all material items
    covered" from a keyword scan was indistinguishable on screen from a model having
    read the draft and agreed.

    The tag alone did not fix that — `notes` reached no surface at all, which the
    tests below now pin. It is the `offline` FIELD that carries the signal; this tag
    is what a reader sees once the note is rendered.
    """
    out = agents.mock_materiality({"draft": "Revenue 100. EBITDA 20.",
                                   "facts": [{"value": "100"}],
                                   "industry_kpis": ""})
    assert out["passed"] is True
    assert agents.MOCK_TAG in out["notes"]
    # and the adverse verdict is tagged too — a reader must not learn to read the
    # tag as "this one is only a stand-in when it passes"
    miss = agents.mock_materiality({"draft": "no numbers", "facts": [],
                                    "industry_kpis": ""})
    assert miss["passed"] is False and agents.MOCK_TAG in miss["notes"]


def test_the_offline_consistency_verdict_says_it_is_offline():
    out = agents.mock_consistency({"draft": "Revenue 100.",
                                   "facts": [{"quote": "Revenue was 100", "value": "100"}],
                                   "context": ""})
    assert out["passed"] is True
    assert agents.MOCK_TAG in out["notes"]


def test_the_offline_compliant_verdict_says_what_it_actually_checked():
    """The favourable offline verdict needs to say it means the memo mentions the
    right words, not that a control was tested. It says so in credit language, and
    without naming the component: the rationale is printed into the Policy & RAC
    Deviations annexure, and a credit schedule does not describe the software that
    filled it in. `offline` on the check carries that, for the run view."""
    checklist = [{"ref": "policy:generic:kyc", "kind": "policy",
                  "statement": "customer identification documentation must be complete "
                               "for every borrowing entity"}]
    sections = [{"section_code": "s", "name": "S",
                 "content": "Customer identification documentation is complete for every "
                            "borrowing entity."}]
    out = agents.mock_deviations({"checklist": checklist, "sections": sections, "facts": []})
    finding = out["findings"][0]
    assert finding["status"] == "compliant"
    # it does not claim the control was tested...
    assert "the requirement's terms appear in the draft" in finding["rationale"]
    # ...and it names no agent, model or stand-in
    assert agents.MOCK_TAG not in finding["rationale"]
    for word in ("mock", "offline", "stand-in", "agent"):
        assert word not in finding["rationale"].lower(), word
    assert agents.MOCK_TAG not in (out.get("notes") or "")


# ------------------------------------------- the connector with no endpoint
def test_an_unconfigured_connector_discloses_rather_than_clears_the_obligor():
    """The worst of the set. Enabled with no endpoint, the news connector stated
    that no adverse regulatory action or default events were identified — the exact
    finding a negative-news screen exists to produce — having searched nothing. The
    MOCK-NEWS label travelled in the source field, where the analyst never saw it
    and the model can restate the clearance in prose without it.
    """
    items = resolver._mock_connector_items("news", "Acme Ltd", "steel")
    text = " ".join(i["text"] for i in items)
    # it must NOT clear the obligor
    assert "no adverse" not in text.lower()
    assert "no default" not in text.lower()
    # it must say plainly that nothing was searched, in the body the model reads
    assert "NO NEGATIVE-NEWS SEARCH WAS PERFORMED" in text
    assert "must not be reported as a clean screen" in text

    web = " ".join(i["text"] for i in resolver._mock_connector_items("web", "Acme Ltd", "steel"))
    assert "no contradicting" not in web.lower()
    assert "NO PUBLIC-SOURCE SEARCH WAS PERFORMED" in web
    assert "do not treat this as corroboration" in web.lower()


# ------------------------------------------------- what leaves the building
def test_an_export_names_the_model_that_wrote_it():
    """A memo leaves this system as a DOCX or PDF and is read, circulated and
    signed there. The meta line named the template, the status, the export time and
    the run — and not what drafted it, so nothing downstream did either."""
    from cam.services.output.exports import _meta_line
    line = _meta_line({"template_key": "ca-full-review", "status": "draft",
                       "run_id": "r1", "model_identity": "mock-cam-composer-v1"})
    assert "Drafted by: mock-cam-composer-v1" in line
    # a blank reads as "no model was involved", so it is named as unrecorded
    assert "Drafted by: [model not recorded]" in _meta_line({"run_id": "r2"})


def test_the_model_identity_is_carried_on_the_cam_not_looked_up():
    """The export must name its model without the orchestration service being
    reachable: a memo is read and signed long after the run that produced it."""
    from cam.services.output.models import Cam
    cam = Cam(case_id="c", run_id="r", title="t", template_key="k",
              created_by="analyst1", model_identity="gpt-x")
    assert cam.to_dict()["model_identity"] == "gpt-x"
    assert Cam(case_id="c", run_id="r", title="t", template_key="k",
               created_by="a").to_dict()["model_identity"] == ""


def test_the_offline_provider_is_the_shipped_default_and_identifies_itself():
    """Not a defect — running with no model configured is a product capability. The
    requirement is that it is never anonymous."""
    from cam.services.genai.providers import MockProvider
    assert get_settings("tests").llm_provider == "mock"
    assert MockProvider(get_settings("tests")).model == "mock-cam-composer-v1"


# ------------------------------- offline is a FIELD, and it reaches the screen
def test_offline_is_reported_structurally_by_the_provider():
    """A tag in prose is not a signal. `MOCK_TAG` went into `notes`, and the run
    page built its tooltip from passed/omissions/inconsistencies — `notes` was
    declared in the SPA's types and rendered nowhere, so an offline pass looked
    exactly like an assessed one. Every provider now says whether it runs a model."""
    from cam.services.genai.providers import (AnthropicProvider, AzureOpenAIProvider,
                                              MockProvider, OpenAICompatibleProvider)
    assert MockProvider.offline is True
    for real in (AnthropicProvider, OpenAICompatibleProvider, AzureOpenAIProvider):
        assert real.offline is False, real.__name__


def test_every_genai_verdict_endpoint_reports_offline():
    """The flag has to be on the response, not inferred by the caller from a model
    name."""
    import inspect

    from cam.services.genai import main as genai_main
    source = inspect.getsource(genai_main)
    # one helper, used everywhere a model is named
    assert "def _provider_offline()" in source
    assert source.count('"offline": _provider_offline()') >= 8


def test_the_stored_check_carries_offline_and_the_reconcile_path_does_too():
    """Three of the five places a check is written are on the DEFAULT path
    (`consistency_scope=post_generation`), including the clean verdict stamped onto
    every unflagged section — which used to overwrite the tagged note outright."""
    import inspect

    from cam.services.orchestration import worker
    source = inspect.getsource(worker)
    assert source.count('"offline": bool(verdict.get("offline"))') == 5
    # ...and the policy assessment carries it too, through to the stored verdicts
    assert '"offline": bool(assessed.get("offline"))' in source
    assert '"offline": bool(stored.get("offline"))' in source


def test_the_run_page_renders_the_offline_marker_without_a_hover():
    """A tooltip is not enough for an integrity signal: a green tick beside an agent
    name is read as "a model checked this and agreed"."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1]
    page = (root / "frontend" / "src" / "pages" / "runs" / "RunPage.tsx").read_text()
    assert "check.offline ? <span className=\"chip-suffix\"> offline</span>" in page
    # notes are shown too, now that something reads them
    assert "...(check.notes ? [check.notes] : [])" in page
    types = (root / "frontend" / "src" / "api" / "types.ts").read_text()
    assert "offline?: boolean;" in types


# ------------------------------- affirmative statements in EXPORTED prose
def test_the_mandated_table_carries_no_platform_provenance():
    """The format's Policy Exception table is read by a credit committee. A
    qualifier naming the offline stand-in stopped an affirmative row reading as an
    assessed pass — and put the platform's internals into the bank's own exception
    table to do it. The signal lives one layer out instead: the assessment records
    `offline`, every check carries it, and the run view marks the verdict."""
    from cam.services.orchestration.worker import build_policy_exceptions_section
    checklist = [{"ref": "policy:generic:kyc", "kind": "policy",
                  "exception_family": "credit_policy", "statement": "KYC complete"}]
    findings = [{"ref": "policy:generic:kyc", "status": "compliant",
                 "rationale": "the requirement's terms appear in the draft"}]

    table = build_policy_exceptions_section(checklist, findings)
    assert "None identified" in table
    for word in ("offline", "stand-in", "mock", "unverified", "model"):
        assert word not in table.lower(), word

    # the renderer no longer takes an `offline` argument at all — there is nowhere
    # for it to end up in the memo by accident
    import inspect
    assert "offline" not in inspect.signature(build_policy_exceptions_section).parameters


def test_the_gap_trailer_names_findings_not_the_agents_that_found_them():
    """"All sections passed the materiality and consistency check agents" describes
    the platform; "these figures do not reconcile" describes the credit. The trailer
    keeps every finding and drops every mention of what produced it."""
    from types import SimpleNamespace

    from cam.services.orchestration.worker import build_gap_trailer

    run = SimpleNamespace(gaps=[], resolution={})
    clean = SimpleNamespace(
        name="Financial Analysis", status="complete", skip_reason=None, error=None,
        untraceable=[], facts=[], citations=[],
        checks={"materiality": {"passed": True, "offline": True},
                "consistency": {"passed": True, "offline": True}})
    trailer = build_gap_trailer(run, [clean])
    assert "No data gaps were identified" in trailer
    for word in ("agent", "offline", "stand-in", "model"):
        assert word not in trailer.lower(), word

    # and a REAL finding still reaches the memo, in the reader's terms
    flagged = SimpleNamespace(
        name="Financial Analysis", status="complete", skip_reason=None, error=None,
        untraceable=["16.9"], facts=[], citations=[],
        checks={"materiality": {"passed": False, "offline": True,
                                "omissions": ["Interest cover"]},
                "consistency": {"passed": False, "offline": True,
                                "inconsistencies": ["3.05x appears in no fact"]}})
    told = build_gap_trailer(run, [flagged])
    assert "Interest cover" in told
    assert "3.05x appears in no fact" in told
    assert "16.9" in told
    assert "Material items not covered by the draft" in told
    assert "Figures that do not reconcile across sections" in told
    for word in ("agent", "offline", "stand-in"):
        assert word not in told.lower(), word


def test_a_document_the_offline_extractor_cannot_quantify_is_still_reported():
    """The extraction filter requires a digit, so a purely qualitative document
    contributed no fact and went unmentioned while still being listed as a source.
    That guaranteed the one disclosure that must reach a reader — "no search was
    performed" — was the one thing dropped."""
    from cam.services.genai.agents import mock_extract
    from cam.services.orchestration.resolver import _mock_connector_items

    disclosure = _mock_connector_items("news", "Acme Ltd", "steel")[0]["text"]
    facts = mock_extract({"grounding_docs": [
        {"label": "NEWS:NOT-PERFORMED n/a", "text": disclosure},
        {"label": "Audited FS", "text": "Sales Revenue 1,240.0. EBITDA 210.0."}]})["facts"]
    sources = {f["source"] for f in facts}
    assert "NEWS:NOT-PERFORMED n/a" in sources
    assert any("SEARCH WAS PERFORMED" in f["quote"] for f in facts)
    # the quantified document still yields its figures
    assert any(f["source"] == "Audited FS" and f["value"] for f in facts)
