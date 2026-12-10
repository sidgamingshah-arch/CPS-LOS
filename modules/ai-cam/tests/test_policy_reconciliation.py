"""One policy assessment, two renderings (ADR-0011).

The memo used to carry two independent policy surfaces: the format's mandated
"Policy Exception / Breaches" table, drafted by a model reading the source
documents, and the Policy & RAC Deviations annexure, produced by an agent testing
the published checklist. Both were defensible on their own terms and neither
consulted the other, so the same transaction could be reported as clean in one and
in breach in the other.

They are reconciled by making the assessment happen ONCE — in the job that
produces the section — and rendering both surfaces from those verdicts. These
tests hold the three things that makes true: the table is rendered rather than
drafted, the annexure reuses rather than re-asks, and the objective test a check
carries reads the same whether the bank set it in policy or negotiated it per
obligor.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import cam.services.orchestration.main as orch
from cam.services.genai import agents
from cam.services.orchestration import resolver, worker
from cam.services.orchestration.main import _checklist_items, _test_phrase
from cam.services.orchestration.worker import (_facts_for_checklist,
                                               build_deviation_section,
                                               build_policy_exceptions_section,
                                               outcome_counts)
from tests.test_orchestration import DOCS, FIN_TEXT, _create_run, wired  # noqa: F401

POLICY_ITEMS = [
    {"code": "olmpl", "requirement": "Group exposure must remain within the OLMPL.",
     "metric": "Group exposure as a share of the OLMPL", "operator": "lte",
     "threshold": "100", "unit": "%", "basis": "as_reported", "severity": "breach",
     "exception_family": "credit_policy", "source": "country:in", "source_key": "in",
     "policy_name": "India policy", "guidance": "A de-risking plan is required."},
    {"code": "kyc", "requirement": "KYC must be complete for every borrower.",
     "severity": "breach", "exception_family": "documentation", "source": "generic",
     "source_key": "generic", "policy_name": "Group policy"},
]
RAC_CRITERIA = [
    {"code": "rac_dscr_01", "metric": "Debt Service Cover Ratio", "operator": "gte",
     "threshold": "1.25", "unit": "x", "basis": "forward_12m", "severity": "breach",
     "source": "document:rac_criteria:acme.txt", "source_key": "rac_criteria:acme.txt",
     "rac_name": "RAC — Acme Steel Ltd", "quote": "DSCR must be at least 1.25x."},
]
CHECKLIST = _checklist_items({"policy_items": POLICY_ITEMS, "rac_criteria": RAC_CRITERIA})


# ---- the objective checklist ---------------------------------------------

def test_a_measurable_policy_item_states_its_test_the_same_way_a_criterion_does():
    """A limit means the same thing whether the bank set it in policy or negotiated
    it per obligor, so it must READ the same — otherwise one breach is described
    two ways in one document."""
    by_ref = {c["ref"]: c for c in CHECKLIST}
    assert by_ref["policy:in:olmpl"]["statement"] == (
        "Group exposure as a share of the OLMPL must be at most 100% "
        "(tested as reported, without annualising)")
    assert by_ref["rac:all:rac_criteria:acme.txt:rac_dscr_01"]["statement"] == (
        "Debt Service Cover Ratio must be at least 1.25x "
        "(tested against the forward twelve-month schedule)")


def test_a_qualitative_requirement_is_not_dressed_up_as_a_measurement():
    """"KYC must be complete" has no threshold. Manufacturing one would invite a
    verdict reporting an observed value against a limit nobody set."""
    kyc = next(c for c in CHECKLIST if c["ref"] == "policy:generic:kyc")
    assert kyc["statement"] == "KYC must be complete for every borrower."
    assert kyc["operator"] in ("", "qualitative")
    assert _test_phrase({"operator": "qualitative", "threshold": "complete"}) == ""


def test_a_stated_basis_reaches_the_check_and_an_unstated_one_is_not_invented():
    assert "annualised basis" in _test_phrase(
        {"operator": "lte", "threshold": "5.0", "unit": "x", "basis": "annualised"})
    bare = _test_phrase({"operator": "lte", "threshold": "7", "unit": "years"})
    assert bare == "must be at most 7 years" and "tested" not in bare


def test_every_check_declares_which_row_of_the_format_it_reports_under():
    """The format's table has exactly three rows. A check with no family could not
    be rendered into it, so the family is what makes the table renderable at all."""
    families = {c["ref"]: c["exception_family"] for c in CHECKLIST}
    assert families == {"policy:in:olmpl": "credit_policy",
                        "policy:generic:kyc": "documentation",
                        "rac:all:rac_criteria:acme.txt:rac_dscr_01": "tmrac"}
    # a criterion from an uploaded sheet is always a TMRAC exception
    assert all(c["exception_family"] == "tmrac" for c in CHECKLIST if c["kind"] == "rac")


# ---- the rendered table --------------------------------------------------

def test_the_table_prints_all_three_rows_in_the_formats_order_whatever_the_verdicts():
    for findings in ([], [{"ref": c["ref"], "status": "compliant"} for c in CHECKLIST]):
        table = build_policy_exceptions_section(CHECKLIST, findings)
        rows = [ln for ln in table.splitlines() if ln.startswith("| ")]
        labels = [r.split("|")[1].strip() for r in rows[1:]]
        assert labels == ["Under Credit Policy", "TMRAC", "Documentation Standards"], labels


def test_a_deviation_is_reported_with_its_observed_value_against_the_limit():
    table = build_policy_exceptions_section(CHECKLIST, [
        {"ref": "policy:in:olmpl", "status": "deviation", "observed": "112% of limit",
         "rationale": "Exposure exceeds the OLMPL after the new money."},
        {"ref": "policy:generic:kyc", "status": "compliant"},
        {"ref": "rac:all:rac_criteria:acme.txt:rac_dscr_01", "status": "compliant"}])
    line = next(r for r in table.splitlines() if r.startswith("| Under Credit Policy"))
    assert "[BREACH]" in line and "at most 100%" in line and "112% of limit" in line
    # the Comments column carries the acceptance rationale, not a restatement
    assert "de-risking plan" in line.lower()


def test_none_identified_requires_every_control_to_have_been_assessed_and_met():
    """The format lets "None identified" be written only where a source evidences
    absence. For a CONTROL that means assessed AND met — reading an unassessed
    control as clean is the silent pass the agent is forbidden from making."""
    mixed = _checklist_items({"policy_items": [
        POLICY_ITEMS[0],
        {"code": "esg", "requirement": "A current ESG assessment must be on file.",
         "severity": "deviation", "exception_family": "credit_policy",
         "source": "generic", "source_key": "generic", "policy_name": "Group policy"}]})
    all_met = build_policy_exceptions_section(mixed, [
        {"ref": c["ref"], "status": "compliant"} for c in mixed])
    row = next(r for r in all_met.splitlines() if r.startswith("| Under Credit Policy"))
    assert "None identified" in row and "could not be assessed" not in row

    none_assessed = build_policy_exceptions_section(mixed, [
        {"ref": c["ref"], "status": "not_assessable"} for c in mixed])
    row = next(r for r in none_assessed.splitlines() if r.startswith("| Under Credit Policy"))
    assert "[not provided]" in row and "Absence of evidence is not compliance" in row

    partial = build_policy_exceptions_section(mixed, [
        {"ref": "policy:in:olmpl", "status": "compliant"},
        {"ref": "policy:generic:esg", "status": "not_assessable"}])
    row = next(r for r in partial.splitlines() if r.startswith("| Under Credit Policy"))
    assert "None identified in the 1 check(s) assessed; 1 could not be assessed" in row
    assert "annexure" in row


def test_the_tmrac_row_never_claims_parameters_were_met(client_free=None):
    """The format asks only for departures to be highlighted. It never mandates a
    confirmation that parameters are within TM-RAC, so the platform must not
    manufacture one — and an unpositioned parameter is not a missing control."""
    outside = build_policy_exceptions_section(CHECKLIST, [
        {"ref": "rac:all:rac_criteria:acme.txt:rac_dscr_01", "status": "outside",
         "observed": "0.96x", "rationale": "Below appetite on the forward schedule."}])
    row = next(r for r in outside.splitlines() if r.startswith("| TMRAC"))
    # the format's own idiom for that row, with the actual position
    assert "Credit Parameters:" in row and "actual: 0.96x" in row

    inside = build_policy_exceptions_section(CHECKLIST, [
        {"ref": "rac:all:rac_criteria:acme.txt:rac_dscr_01", "status": "within",
         "observed": "1.55x"}])
    row = next(r for r in inside.splitlines() if r.startswith("| TMRAC"))
    assert "None identified" in row
    # what it says is what was POSITIONED, not that appetite was satisfied
    assert "were positioned from the submitted documents; none fall outside" in row
    assert "compliant" not in row.lower() and "within TM-RAC" not in row

    unpositioned = build_policy_exceptions_section(CHECKLIST, [])
    row = next(r for r in unpositioned.splitlines() if r.startswith("| TMRAC"))
    assert "[not provided]" in row
    assert "no exception can be identified either way" in row
    # crucially NOT the control language, which would report a missing document
    assert "Absence of evidence is not compliance" not in row


def test_a_check_the_agent_never_answered_is_not_read_as_clean_in_either_surface():
    """The verdict is simply absent — the failure mode that would matter most if
    it silently became a pass, in either vocabulary."""
    table = build_policy_exceptions_section(CHECKLIST, [])
    assert "None identified" not in table
    annexure = build_deviation_section(CHECKLIST, [], "")
    assert "2 not assessable" in annexure      # the two policy controls
    assert "1 not positioned" in annexure      # the one parameter
    assert "no outcome was returned for this item" in annexure


def test_an_unresolvable_checklist_says_so_rather_than_printing_a_clean_table():
    table = build_policy_exceptions_section([], [], unavailable=True)
    assert "could not be resolved" in table and "not a clean opinion" in table


# ---- the two surfaces agree ---------------------------------------------

def _policy_configured(monkeypatch):
    monkeypatch.setattr(resolver, "fetch_checklist", lambda country, products, industry: {
        "policy_items": POLICY_ITEMS, "master_versions": {"policy": {"generic": 1, "in": 1}},
        "empty": False})


def test_the_annexure_renders_the_sections_assessment_rather_than_a_second_one(
        wired, analyst_headers, monkeypatch):
    """The reconciliation itself: ONE agent call, two renderings. A second call
    could return different verdicts on the same evidence, which is how the memo
    used to contradict itself."""
    _policy_configured(monkeypatch)
    calls: list[dict] = []

    def once(payload):
        calls.append(payload)
        return {"findings": [{"ref": "policy:in:olmpl", "status": "deviation",
                              "observed": "112% of limit", "rationale": "over the limit"},
                             {"ref": "policy:generic:kyc", "status": "compliant",
                              "observed": "", "rationale": "pack on file"}],
                "notes": "2 assessed", "model": "mock", "usage": {}}

    monkeypatch.setattr(resolver, "genai_deviations", once)
    # the demo template carries no p2_policy_exceptions section, so the annexure
    # takes its documented fallback: it assesses for itself, once
    with TestClient(orch.app) as c:
        _create_run(c, analyst_headers)
        worker.drain()
        cam = wired["cams"][-1]
        annexure = next(s for s in cam["sections"] if s["section_code"] == "_deviations")
    assert len(calls) == 1, f"{len(calls)} assessments for one memo"
    assert "1 deviation(s)" in annexure["content"]


def test_the_fallback_is_recorded_rather_than_silent(wired, analyst_headers, monkeypatch):
    """A template without the section means the annexure assessed for itself. That
    is fine, and it must be visible — otherwise there is no way to tell a shared
    assessment from two that happened to agree."""
    _policy_configured(monkeypatch)
    monkeypatch.setattr(resolver, "genai_deviations", lambda p: {
        "findings": [], "notes": "", "model": "mock", "usage": {}})
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        detail = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
    job = next(s for s in detail["sections"] if s["section_code"] == "_deviations")
    assert job["checks"]["deviation"]["reused_policy_assessment"] is False


def test_the_policy_section_is_generated_and_never_drafted(wired, analyst_headers,
                                                           monkeypatch):
    """A rendered section must not also be a prompted one: the format fixes its
    rows, and a model given the same documents would produce a table that could
    disagree with the annexure."""
    _policy_configured(monkeypatch)
    monkeypatch.setattr(resolver, "genai_deviations", lambda p: {
        "findings": [], "notes": "", "model": "mock", "usage": {}})
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        detail = c.get(f"/api/runs/{run['id']}", headers=analyst_headers).json()
    # this fixture's template has no policy section, so there is no policy job...
    assert not any(s.get("kind") == "policy" for s in detail["sections"])
    # ...and the section code is reserved for one, so nothing drafted it either
    assert not any(s["section_code"] == worker.POLICY_SECTION_CODE
                   for s in detail["sections"])


def test_the_shipped_format_routes_the_section_through_the_policy_job():
    """The bank's format DOES carry the section, so the wiring that matters is
    that it is claimed as a `policy` job whose dependencies are the sections that
    give it evidence."""
    import pathlib
    import sys
    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.prompts import TEMPLATES
    finally:
        sys.path.pop(0)
    codes = [s["section_code"] for s in TEMPLATES[0]["payload"]["sections"]]
    assert worker.POLICY_SECTION_CODE in codes
    # and the Part I sections that summarise it declare the dependency, so the
    # ordinary depends_on machinery releases them only once it is rendered
    dependents = [s["section_code"] for s in TEMPLATES[0]["payload"]["sections"]
                  if worker.POLICY_SECTION_CODE in (s.get("depends_on") or [])]
    # the three sections that cite it directly, the two summary sections that
    # depend on every Part II section, and Key Risks — which argues the basis of
    # risk acceptance and so must be drafted AFTER the assessment names it
    assert set(dependents) == {"p1_glcms_facts", "p1_material_exceptions",
                              "p1_proposal_request", "p1_credit_summary",
                              "p1_recommendation",
                              "p2_key_risks_mitigants"}, dependents


def test_the_policy_job_declares_the_evidence_it_is_assessed_on():
    """The assessment's inputs are a DECLARED dependency set, not "whatever
    happened to finish". Nothing tested this: the job could declare no
    dependencies at all and the run would still complete, having assessed the
    checklist against an arbitrary subset of the memo."""
    import pathlib
    import sys
    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.prompts import TEMPLATES
    finally:
        sys.path.pop(0)
    sections = TEMPLATES[0]["payload"]["sections"]
    policy = next(s for s in sections
                  if s["section_code"] == worker.POLICY_SECTION_CODE)
    deps = policy.get("depends_on") or []
    assert deps, "the policy job must declare the sections it is assessed on"
    # every Part II section that carries evidence, and nothing from Part I except
    # the economics the OLMPL headroom checks are tested against
    part_ii = [s["section_code"] for s in sections
               if s["section_code"].startswith("p2_")]
    expected = {c for c in part_ii
                if c not in (worker.POLICY_SECTION_CODE, "p2_key_risks_mitigants")}
    expected.add("p1_relationship_economics")
    assert set(deps) == expected, sorted(set(deps) ^ expected)
    # ...and the two sections it must NOT wait for: itself, and the one that waits
    # for it (either would be a cycle)
    assert worker.POLICY_SECTION_CODE not in deps
    assert "p2_key_risks_mitigants" not in deps


def test_the_shipped_dependency_graph_is_acyclic():
    """The graph is now hand-declared in BOTH directions — the policy job names its
    evidence, and Key Risks names the policy job — so a cycle is one edit away. A
    cycle does not fail loudly at run time: every job stays queued, nothing is
    claimable, and the run hangs. So it has to be caught here, by the same
    validator the master-config service applies on publish."""
    import pathlib
    import sys
    from cam.services.master_config.schemas import validate_payload
    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        import cam.baseline.content as fm
        from cam.baseline.prompts import SECTIONS, TEMPLATES
    finally:
        sys.path.pop(0)
    lists = {c["name"]: {e[0] for e in c["entries"]} for c in fm.CODELISTS}
    catalogue = dict(
        doctype_codes=set(fm.DOCTYPES),
        prompt_keys={s["section_code"] for s in SECTIONS},
        industry_codes={i[2] for i in fm.INDUSTRIES},
        segment_codes=lists["segment"],
        relationship_codes=lists["relationship"],
        codelist_codes=lists)
    for tpl in TEMPLATES:
        _, errors = validate_payload("template", tpl["key"], tpl["payload"],
                                    **catalogue)
        assert not errors, (tpl["key"], errors)
    # and the guard is live: reversing one declared edge is rejected, not shipped
    import copy
    broken = copy.deepcopy(TEMPLATES[0]["payload"])
    for section in broken["sections"]:
        if section["section_code"] == "p2_business_assessment":
            section["depends_on"] = [worker.POLICY_SECTION_CODE]
    _, errors = validate_payload("template", TEMPLATES[0]["key"], broken,
                                **catalogue)
    assert any("cycle" in e for e in errors), errors


def test_the_agent_is_told_to_answer_a_measurable_check_with_a_measurement():
    """The rule that makes the checklist objective in practice rather than only in
    the master: a stated limit must be answered with an observed value."""
    system = agents.DEVIATION_SYSTEM
    assert "must give the actual value against that limit" in system
    assert "Honour the basis a test names" in system
    # ...and told that the two halves are assessed differently at all
    assert "kind=policy" in system and "kind=rac" in system
    assert "not_positioned" in system and "DISCLOSURE, not a failed control" in system
    assert "never the favourable answer" in system.replace("Neither is ever", "never")


# ---- what the assessment is allowed to see -------------------------------

def test_the_facts_a_check_needs_are_not_lost_to_the_cap():
    """Found live. A memo makes several times the fact cap, and taking the first N
    in section order is arbitrary with respect to the checklist — the obligor's
    gearing sat past the cap, so a parameter it plainly breached came back "not
    positioned". A check can only be concluded on evidence the agent can see."""
    from cam.services.orchestration.worker import MAX_ASSESSMENT_FACTS
    padding = [{"item": f"Unrelated line {i}", "value": str(i), "quote": ""}
               for i in range(MAX_ASSESSMENT_FACTS + 20)]
    needle = {"item": "Gearing (TL incl cont./Equity)", "value": "3.1",
              "quote": "Gearing (TL incl cont./Equity) 3.1x 2.88x 2.85x"}
    facts = padding + [needle]          # the one that matters, last
    checklist = _checklist_items({"rac_criteria": [
        {"code": "gear", "metric": "Gearing (TL incl cont./Equity)", "operator": "lte",
         "threshold": "2.0", "unit": "x", "severity": "advisory",
         "source_key": "rac_criteria:acme.txt"}]})

    chosen = _facts_for_checklist(facts, checklist)
    assert len(chosen) == MAX_ASSESSMENT_FACTS
    assert needle in chosen, "the only fact bearing on the checklist was dropped"
    assert chosen[0] == needle, "relevance must order it first, not merely include it"

    # ...and with no checklist to rank against, the cap is applied plainly
    assert _facts_for_checklist(facts, []) == facts[:MAX_ASSESSMENT_FACTS]


def test_a_fact_selected_for_a_check_is_not_cut_again_when_the_prompt_is_built():
    """Two caps in series, and only the first one knew about the checklist. The
    worker ranked facts for the checklist and cut to 60; the prompt builder then
    printed its own first 40, so a fact deliberately chosen for a check could be
    dropped after being chosen — the selection silently undone one layer down."""
    from cam.services.genai.agents import MAX_FACTS_IN_PROMPT, _facts_table
    from cam.services.orchestration.worker import MAX_ASSESSMENT_FACTS
    assert MAX_FACTS_IN_PROMPT >= MAX_ASSESSMENT_FACTS, (
        "the prompt must print every fact the worker selected for the checklist")

    selected = [{"item": f"Metric {i}", "value": str(i), "quote": "q"}
                for i in range(MAX_ASSESSMENT_FACTS)]
    table = _facts_table(selected)
    assert table.count("\n") + 1 == MAX_ASSESSMENT_FACTS
    assert "not shown" not in table
    # and where facts genuinely exceed the cap, the drop is stated, not silent
    over = _facts_table(selected + [{"item": "Extra", "value": "1", "quote": "q"}]
                        * (MAX_FACTS_IN_PROMPT - MAX_ASSESSMENT_FACTS + 5))
    assert "further fact(s) not shown" in over


def test_the_counts_never_pool_a_control_with_a_parameter():
    """"3 compliant" used to mean either three controls met or one control met and
    two parameters sitting inside an envelope nobody asked about."""
    counts = outcome_counts(CHECKLIST, [
        {"ref": "policy:in:olmpl", "status": "compliant"},
        {"ref": "rac:all:rac_criteria:acme.txt:rac_dscr_01", "status": "within"}])
    assert counts["policy"] == {"items": 2, "deviation": 0, "compliant": 1,
                                "not_assessable": 1}
    assert counts["rac"] == {"items": 1, "outside": 0, "within": 1, "not_positioned": 0}


def test_an_unknown_outcome_counts_as_that_halfs_own_inconclusive():
    """Never the favourable end: a control falls to not_assessable, a parameter to
    not_positioned, and nothing is silently uncounted."""
    counts = outcome_counts(CHECKLIST, [
        {"ref": c["ref"], "status": "nonsense"} for c in CHECKLIST])
    assert counts["policy"]["not_assessable"] == 2 and counts["policy"]["compliant"] == 0
    assert counts["rac"]["not_positioned"] == 1 and counts["rac"]["within"] == 0


def test_a_section_drafted_before_the_assessment_is_handed_the_parameters():
    """A section that draws its own figures is drafted BEFORE the assessment, so it
    is handed the envelope rather than a verdict: it positions its own figures and
    argues, which is what "utilised for commentary" means. `p2_financial_analysis`
    is that case — it is evidence FOR the assessment, so it cannot see it."""
    from cam.common.rac import render_parameters
    block = render_parameters([c for c in CHECKLIST if c["kind"] == "rac"])
    assert "not pass/fail controls" in block
    assert "exception to state and justify" in block
    assert "Debt Service Cover Ratio must be at least 1.25x" in block
    # No OUTCOME on any parameter line, because no outcome exists yet — the
    # explanatory header may say "outside"/"inside"; a parameter line may not.
    lines = [ln for ln in block.splitlines() if ln.startswith("- ")]
    assert lines
    for line in lines:
        for verdict in ("compliant", "deviation", "not_assessable", "outside",
                        "within", "not_positioned"):
            assert verdict not in line.lower(), (verdict, line)


def test_the_section_that_must_comment_on_a_departure_is_opted_in_and_told_how():
    """The format asks Key Risks and Mitigants for the basis of risk acceptance,
    and that section already has a Risk / Mitigant / Residual pattern — but nothing
    connected TM-RAC to it, so a departure could appear as a table row and be
    absent from the risk narrative entirely."""
    import pathlib
    import sys
    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.prompts import SECTIONS
    finally:
        sys.path.pop(0)
    opted = {s["section_code"] for s in SECTIONS if s.get("uses_rac_parameters")}
    assert "p2_key_risks_mitigants" in opted and "p2_financial_analysis" in opted
    risks = next(s for s in SECTIONS if s["section_code"] == "p2_key_risks_mitigants")
    text = risks["prompt_text"]
    assert "sits OUTSIDE one of" in text
    assert "basis on which acceptance is sought" in text
    # ...and told NOT to frame it as a compliance failure, or to report a
    # parameter the transaction sits inside
    assert "not a breach" in text and "do not describe it as non-compliance" in text
    assert "do not report a parameter the transaction sits inside" in text



def test_key_risks_is_drafted_after_the_assessment_and_consumes_it():
    """The ordering the memo actually needs, and what ADR-0012 left unaddressed: the
    format asks Key Risks for "the basis of risk acceptance", which is an argument
    about the exceptions the assessment names. Handed only the parameters it had to
    re-derive them; declaring the edge makes the assessment's own rendered table
    grounding for the section that must justify it.

    Both halves of the arrangement are asserted, because either alone is wrong:
    the section must WAIT for the policy job (an edge in the graph), and the policy
    job must NOT wait for the section (which would be a cycle, i.e. a silent hang).
    """
    import pathlib
    import sys
    root = pathlib.Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from cam.baseline.prompts import SECTIONS, TEMPLATES
    finally:
        sys.path.pop(0)
    sections = {s["section_code"]: s for s in TEMPLATES[0]["payload"]["sections"]}
    risks, policy = sections["p2_key_risks_mitigants"], sections["p2_policy_exceptions"]

    assert worker.POLICY_SECTION_CODE in (risks.get("depends_on") or [])
    assert "p2_key_risks_mitigants" not in (policy.get("depends_on") or [])
    # the sections it argues from are its dependencies too, so it sees the figures
    # AND the verdicts drawn on them rather than one without the other
    assert {"p2_business_assessment", "p2_financial_analysis",
            "p2_cashflow_projections"} <= set(risks["depends_on"])

    # and it still receives the parameters, because the table names departures but
    # not the criteria a departure was measured against
    prompt = next(s for s in SECTIONS
                  if s["section_code"] == "p2_key_risks_mitigants")
    assert prompt.get("uses_rac_parameters") is True


def test_the_seed_publishes_every_prompt_flag_the_format_declares():
    """Found live. `uses_rac_parameters` was set on two sections in
    cam/baseline/prompts.py and never appeared in the install payload, so the flag
    never left the file: the masters were published with the default False and the
    two opted-in sections were drafted without the envelope. The prompt payload
    accepts unknown-to-the-seed fields by defaulting them, so nothing failed —
    which is exactly why this needs asserting rather than observing.

    The check is general: any behavioural flag the format sets on a section must be
    named in the body the seed publishes, or it is authored and discarded.
    """
    from cam.baseline.install import baseline_masters
    from cam.baseline.prompts import SECTIONS
    from cam.services.master_config.schemas import PromptPayload

    # The published payload itself, not the source of whatever builds it. The
    # earlier version read `scripts/seed_cbuae_format.py` for the field NAMES,
    # which stopped meaning anything once the payloads moved into
    # cam.baseline.install and the seeder started iterating them — it went on
    # passing while asserting on a file that no longer built a payload at all.
    published = {key: payload for mtype, key, payload in baseline_masters()
                 if mtype == "prompt"}
    missing: set[str] = set()
    for section in SECTIONS:
        payload = published.get(section["section_code"])
        assert payload, f"the format declares '{section['section_code']}' and it ships no prompt"
        for field, value in section.items():
            if field not in PromptPayload.model_fields:
                continue
            if value in (None, "", False, []):
                continue
            if payload.get(field) != value:
                missing.add(field)
    assert sorted(missing) == [], sorted(missing)


def _template_with_policy_section():
    """The demonstrator template plus the format's policy section, so the run
    carries a `policy` job to try to regenerate."""
    import copy

    from tests.test_orchestration import RESOLVED_TEMPLATE
    tmpl = copy.deepcopy(RESOLVED_TEMPLATE)
    tmpl["sections"].append({
        "order": len(tmpl["sections"]) + 1,
        "section_code": worker.POLICY_SECTION_CODE,
        "mandatory": True, "include_if_doctype": None, "length_guidance": "",
        "fixed_format": True,
        "prompt": {"key": worker.POLICY_SECTION_CODE, "version": 1, "payload": {
            "section_code": worker.POLICY_SECTION_CODE,
            "section_name": "Policy Exception / Breaches",
            "prompt_text": "generated; never sent to a model",
            "source_doc_types": [], "uses_industry_kpis": False}}})
    return tmpl


def test_regenerating_a_rendered_section_is_refused_for_the_right_reason(wired,
                                                                        analyst_headers,
                                                                        monkeypatch):
    """Found by reading the showcase. `regenerate_section` filters sources on
    `kind == "initial"`, and the policy section's job is `kind == "policy"` — so it
    returned "section not found" for a section plainly present in the memo, on a
    button the UI offered. It is section 23 of 28 in the bank's format.

    Cloning it as a drafting job would be worse than the 404: the format's rows,
    their order and their labels come from the masters, which is the whole argument
    for rendering rather than prompting a mandated structure.
    """
    import cam.services.orchestration.main as orch
    from fastapi.testclient import TestClient
    from tests.test_orchestration import _create_run

    _policy_configured(monkeypatch)
    monkeypatch.setattr(resolver, "genai_deviations", lambda p: {
        "findings": [], "notes": "", "model": "mock", "usage": {}})
    monkeypatch.setattr(orch.resolver, "fetch_resolved_template",
                        lambda k, *_axes: _template_with_policy_section())
    with TestClient(orch.app) as c:
        run = _create_run(c, analyst_headers).json()
        worker.drain()
        r = c.post(f"/api/runs/{run['id']}/sections/"
                   f"{worker.POLICY_SECTION_CODE}/regenerate", headers=analyst_headers)
        assert r.status_code == 409, r.text
        body = r.text
        assert "rendered from the policy assessment" in body
        assert "generate the transaction again" in body
        # and a section that genuinely is not on the run still reads as absent
        r404 = c.post(f"/api/runs/{run['id']}/sections/no_such_section/regenerate",
                      headers=analyst_headers)
        assert r404.status_code == 404, r404.text


# ---- party attribution ----------------------------------------------------

def test_two_parties_criteria_do_not_collapse_onto_one_ref():
    """The document label is not unique. Two obligors each uploading a sheet
    called RAC.pdf with a criterion GEAR-01 used to produce ONE ref — so the
    checklist carried one of them, and the memo printed that verdict under both
    parties' names. The ref is scoped by party."""
    criteria = [
        {"code": "GEAR-01", "metric": "Gearing", "operator": "lte", "threshold": "3.0",
         "unit": "x", "severity": "breach", "source": "document:RAC.pdf",
         "source_key": "RAC.pdf", "party_id": "p-a", "party_name": "Obligor A"},
        {"code": "GEAR-01", "metric": "Gearing", "operator": "lte", "threshold": "5.0",
         "unit": "x", "severity": "breach", "source": "document:RAC.pdf",
         "source_key": "RAC.pdf", "party_id": "p-b", "party_name": "Obligor B"},
    ]
    items = _checklist_items({"policy_items": [], "rac_criteria": criteria})
    refs = [i["ref"] for i in items]
    assert len(set(refs)) == 2, refs
    assert set(refs) == {"rac:p-a:RAC.pdf:GEAR-01", "rac:p-b:RAC.pdf:GEAR-01"}
    # and each keeps its own threshold, which is the reason the collision mattered
    by_ref = {i["ref"]: i for i in items}
    assert "3.0x" in by_ref["rac:p-a:RAC.pdf:GEAR-01"]["statement"]
    assert "5.0x" in by_ref["rac:p-b:RAC.pdf:GEAR-01"]["statement"]


def test_the_agent_is_told_which_party_each_criterion_and_block_belongs_to():
    """ADR-0010 claims a guarantor is never judged against the borrower's
    parameters. That held for the per-entity commentary and not for the
    assessment that produces the verdict: the payload carried section_code,
    name and content, and dropped the subject."""
    from cam.services.genai.agents import build_deviation_user
    prompt = build_deviation_user(
        checklist=[{"ref": "rac:p-b:RAC.pdf:GEAR-01", "kind": "rac",
                    "severity": "breach", "source": "document:RAC.pdf",
                    "party_name": "Obligor B", "statement": "Gearing at most 5.0x"}],
        sections=[{"section_code": "7", "name": "Financial Analysis",
                   "subject_name": "Obligor A", "content": "Gearing 4.1x."},
                  {"section_code": "7", "name": "Financial Analysis",
                   "subject_name": "Obligor B", "content": "Gearing 5.6x."}],
        facts=[{"source": "AR24", "party": "Obligor B", "item": "Gearing",
                "value": "5.6", "unit": "x", "quote": "net debt / equity 5.6x"}],
        transaction={"borrower": "Obligor A", "parties": "Obligor A, Obligor B"})
    assert "party=Obligor B" in prompt
    assert "### SECTION 7 — Financial Analysis — Obligor A" in prompt
    assert "### SECTION 7 — Financial Analysis — Obligor B" in prompt
    assert "[Obligor B] Gearing" in prompt
    assert "parties=Obligor A, Obligor B" in prompt
