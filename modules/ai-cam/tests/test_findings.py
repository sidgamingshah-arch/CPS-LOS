"""The findings engine: what the dashboard says needs attention.

Each rule is tested three ways, because all three are user-visible and only the
first is obvious:

  FIRES     the rule finds the thing it exists to find.
  SILENT    it does NOT fire on data that is fine — a rule that always fires is
            noise, and noise is how a dashboard stops being read.
  DEGRADES  when its dependency is missing it moves to "could not be assessed"
            and says why. It must NEVER move to "cleared", because a reader's
            only other reading of silence is that the control passed.

That third case is the one the dashboard being replaced got wrong: it printed
"0 policy deviations" in the same window in which 86 controls were unassessable,
which reads as a clean bill of health and was nothing of the kind.

`summarise` is pure — plain dicts in, plain dict out, and the caller supplies
'now' — so every case here is built from literals with no database, no clock and
no network.
"""
from __future__ import annotations

import pathlib

import pytest

from cam.services.orchestration import findings

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "cam"
PAGE = ROOT / "frontend" / "src" / "pages" / "dashboard" / "DashboardPage.tsx"
TYPES = ROOT / "frontend" / "src" / "api" / "types.ts"

NOW = "2026-08-27T10:00:00"


def section(code="p2_financial_analysis", *, status="complete", untraceable=(),
            structure=None, error=None, kind="initial"):
    checks = {}
    if structure is not None:
        checks["structure"] = structure
    return {"section_code": code, "status": status, "error": error,
            "untraceable": list(untraceable), "checks": checks, "kind": kind}


def run(run_id="r1", *, status="complete", gaps=(), sections=None, **case):
    base = {"run_id": run_id, "status": status, "segment": "corporate",
            "industry_code": "civil_contracting", "gaps": list(gaps),
            "relationship": "etb", "exposure_countries": ["ae"],
            "products": ["term_loan"], "group_proposal": False,
            "structured_transaction": False, "has_guarantor": False,
            "has_insurance": False,
            "sections": sections if sections is not None else [section()]}
    base.update(case)
    return base


def memo(run_id="r1", *, status="final", created_by="analyst1",
         finalised_by="reviewer1", finalised_at="2026-08-20T09:00:00",
         last_touch="2026-08-19T09:00:00", pending=0, accepted=0, rejected=0,
         reasons=()):
    return {"cam_id": "c-" + run_id, "run_id": run_id, "case_id": "ca-" + run_id,
            "status": status, "created_by": created_by, "created_at": "2026-08-18T09:00:00",
            "finalised_by": finalised_by, "finalised_at": finalised_at,
            "last_touch_at": last_touch,
            "suggestions": {"pending": pending, "accepted": accepted,
                            "rejected": rejected, "reject_reasons": list(reasons)}}


def lifecycle(cams=(), sections=()):
    return {"cams": list(cams), "by_section_code": list(sections)}


def go(runs, lc=None, error="", names=None):
    return findings.summarise(
        runs, lifecycle=lc, lifecycle_error=error,
        borrower_names=names or {"r1": "Al Barari Contracting LLC",
                                 "r2": "Gulf Power EPC LLC"},
        now_iso=NOW, scope="all")


def headlines(out):
    return " | ".join(f["headline"] for f in out["findings"])


def cleared_text(out):
    return " | ".join(c["statement"] for c in out["cleared"])


def blocked_text(out):
    return " | ".join(f'{b["rule"]} :: {b["why"]}' for b in out["not_assessed"])


# =========================================================== signed on a gap
def test_a_memo_signed_while_a_required_document_was_missing_is_blocking():
    out = go([run(gaps=[{"doctype_code": "cbrb_report"}])],
             lc=lifecycle([memo()]))
    hit = next(f for f in out["findings"] if "required document" in f["headline"])
    assert hit["severity"] == findings.BLOCKING
    assert hit["owner"] == findings.CREDIT
    assert hit["figure"] == "1"
    assert "cbrb_report" in str(hit["records"])
    assert "Al Barari Contracting LLC" in str(hit["records"])
    # the threshold and the denominator are ON the finding, not in a docstring
    assert "threshold: any" in hit["rule"] and "of 1 finalised" in hit["rule"]


def test_the_action_does_not_promise_a_reopen_the_platform_cannot_do():
    """A finalised CAM is immutable — `_ensure_editable` refuses every edit path
    and there is no reopen endpoint. An action a reader cannot take is worse than
    no action, because they will go looking for the button."""
    out = go([run(gaps=[{"doctype_code": "cbrb_report"}])], lc=lifecycle([memo()]))
    hit = next(f for f in out["findings"] if "required document" in f["headline"])
    assert "reopen" not in hit["action"].lower()
    assert "re-run" in hit["action"].lower()


def test_a_gap_on_a_memo_still_in_DRAFT_is_not_a_finding():
    """The rule is about what the bank SIGNED. A draft with a gap is a normal
    work-in-progress, and flagging it would bury the signed ones."""
    out = go([run(gaps=[{"doctype_code": "cbrb_report"}])],
             lc=lifecycle([memo(status="draft", finalised_by=None, finalised_at=None)]))
    assert "required document" not in headlines(out)
    assert "No memo was signed while a required document was missing" in cleared_text(out)


def test_a_clean_pack_is_reported_as_cleared_with_its_denominator():
    out = go([run()], lc=lifecycle([memo()]))
    row = next(c for c in out["cleared"] if "required document" in c["statement"])
    assert "1 finalised memo" in row["denominator"]


# ==================================================== signed on a failed contract
def test_a_signed_section_that_failed_its_contract_is_blocking():
    out = go([run(sections=[section(
        "p1_group_credit_appetite",
        structure={"passed": False, "violations": ["Sub-Total does not equal its rows"],
                   "drafted_offline": False})])],
        lc=lifecycle([memo()]))
    hit = next(f for f in out["findings"] if "structure contract" in f["headline"])
    assert hit["severity"] == findings.BLOCKING
    assert "Sub-Total" in str(hit["records"])


def test_a_failure_on_an_OFFLINE_draft_is_not_held_against_the_section():
    """The stand-in writes no tables, so its failure is evidence about the
    provider, not about the section or its contract."""
    out = go([run(sections=[section(
        "p1_group_credit_appetite",
        structure={"passed": False, "violations": ["no table found"],
                   "drafted_offline": True})])],
        lc=lifecycle([memo()]))
    assert "structure contract" not in headlines(out)


# ================================================== rewritten by hand
#
# There is no such rule here any more, and these two tests are what stops one
# coming back. See ADR-0031: a finding names an owner and an action, so a
# measurement that can support neither is not a finding. The dashboard used to
# report "p2_financial_analysis is rewritten by hand on most memos", attribute it
# to Configuration and say "open the prompt" — on the strength of a cause nobody
# had established. The number now lives on the prompts workbench as an
# observation with its explanations deducted per run.

def test_the_dashboard_makes_no_claim_about_a_prompt_from_a_redraft_rate():
    """The strongest possible version of the old input: a narrative section whose
    signed text was a person's on 9 of 10 memos. It must produce NOTHING here —
    not a finding, not a cleared line, and not an unassessed line, because the
    rule it belonged to does not exist.

    A cleared line would be as wrong as the finding was: "no narrative section is
    rewritten by hand on most memos" is a claim about prompt quality too.
    """
    out = go([run()], lc=lifecycle(
        [memo()],
        [{"section_code": "p2_financial_analysis", "kind": "narrative", "cams": 10,
          "head_written_by_hand": 9, "hand_written_share": 0.9}]))
    for surface in (headlines(out), cleared_text(out), blocked_text(out)):
        assert "rewritten by hand" not in surface
        assert "redraft" not in surface.lower()
    # ...and no finding anywhere is owned by Configuration on the strength of it
    assert not [f for f in out["findings"]
                if "p2_financial_analysis" in f.get("headline", "")
                and f["owner"] == findings.CONFIG]


def test_the_module_keeps_no_threshold_for_a_redraft_rate():
    """The constants went with the rule. One left behind is the next author's
    invitation to write the rule again."""
    assert not hasattr(findings, "HAND_REWRITE_SHARE")
    assert not hasattr(findings, "_rewritten_by_hand")


# ================================================== untraced figures
def test_untraced_figures_are_reported_by_section_not_as_a_total():
    out = go([run(sections=[
        section("p2_financial_analysis", untraceable=["a", "b", "c"]),
        section("p2_risk_rating", untraceable=["d"]),
        section("p1_credit_summary")])])
    hit = next(f for f in out["findings"] if "Untraced figures" in f["headline"])
    assert hit["severity"] == findings.MATERIAL
    assert hit["records"][0][0] == "p2_financial_analysis", "worst section first"
    assert hit["records"][0][1] == 3


def test_no_untraced_figures_is_cleared_with_the_block_count():
    out = go([run(sections=[section(), section("p1_credit_summary")])])
    row = next(c for c in out["cleared"] if "traced to a source" in c["statement"])
    assert "2 blocks" in row["denominator"]


# ================================================== failed blocks
def test_a_section_that_failed_to_draft_carries_its_error():
    out = go([run(sections=[section(status="failed", error="provider timeout")])])
    hit = next(f for f in out["findings"] if "failed to draft" in f["headline"])
    assert "provider timeout" in str(hit["records"])


# ================================================== suggestions
def test_suggestions_mostly_refused_is_material_and_quotes_the_reasons():
    out = go([run()], lc=lifecycle([memo(accepted=2, rejected=8,
                                         reasons=["restates the table above it"])]))
    hit = next(f for f in out["findings"] if "suggestions" in f["headline"])
    assert hit["figure"] == "80%"
    assert "restates the table above it" in str(hit["records"])
    assert f"threshold: {round(findings.REJECTION_SHARE * 100)}%" in hit["rule"]


def test_too_few_decisions_makes_the_rejection_rate_UNASSESSABLE():
    out = go([run()], lc=lifecycle([memo(accepted=1, rejected=1)]))
    assert "suggestions" not in headlines(out)
    assert "Suggestion rejection rate" in blocked_text(out)
    assert "n=2" in blocked_text(out)


# ================================================== stale drafts
def test_a_draft_untouched_past_the_threshold_is_a_watch_item():
    out = go([run()], lc=lifecycle([memo(status="draft", finalised_by=None,
                                         finalised_at=None,
                                         last_touch="2026-08-01T09:00:00")]))
    hit = next(f for f in out["findings"] if "untouched" in f["headline"])
    assert hit["severity"] == findings.WATCH
    assert hit["owner"] == findings.ANALYSIS
    assert "26d" in str(hit["records"])


def test_a_draft_never_opened_is_measured_from_its_creation():
    out = go([run()], lc=lifecycle([memo(status="draft", finalised_by=None,
                                         finalised_at=None, last_touch=None)]))
    hit = next(f for f in out["findings"] if "untouched" in f["headline"])
    assert "never opened" in str(hit["records"])


def test_a_recently_edited_draft_is_not_stale():
    out = go([run()], lc=lifecycle([memo(status="draft", finalised_by=None,
                                         finalised_at=None,
                                         last_touch="2026-08-26T09:00:00")]))
    assert "untouched" not in headlines(out)


# ================================================== four eyes
def test_a_memo_signed_by_the_person_who_ran_it_is_reported():
    """Master config enforces maker ≠ approver. A memo does not, and whether it
    should is a decision — so the dashboard states the fact rather than assuming."""
    out = go([run()], lc=lifecycle([memo(created_by="analyst1",
                                         finalised_by="analyst1")]))
    hit = next(f for f in out["findings"] if "same person" in f["headline"])
    assert hit["severity"] == findings.MATERIAL
    assert "analyst1" in str(hit["records"])


def test_four_eyes_holding_is_reported_as_cleared():
    out = go([run()], lc=lifecycle([memo(created_by="analyst1",
                                         finalised_by="reviewer1")]))
    assert "Four-eyes held" in cleared_text(out)


# ================================================== a control that cannot fire
def test_a_control_the_platform_ENFORCES_is_re_performed_in_cleared():
    """`finalise()` already refuses over a pending suggestion, so this rule can
    only ever be clear. That makes it a re-performed control, not a finding — and
    it belongs in CLEARED, where a reader can see it ran."""
    out = go([run()], lc=lifecycle([memo(pending=0)]))
    assert "suggestion still pending" in cleared_text(out)
    assert "suggestion still pending" not in headlines(out)


def test_but_if_it_ever_DID_fire_it_would_be_blocking():
    """A control the platform enforces failing anyway is more serious than one it
    does not, so the rule exists even though it should be unreachable."""
    out = go([run()], lc=lifecycle([memo(pending=2)]))
    hit = next(f for f in out["findings"] if "still pending" in f["headline"])
    assert hit["severity"] == findings.BLOCKING
    assert "supposed to refuse" in hit["action"]


# ============================================ degrading, not passing
def test_when_the_output_service_is_unreachable_the_memo_rules_are_UNASSESSED():
    """The failure that matters most. Every memo-level rule depends on a
    cross-service call; if it silently dropped them, the screen would render green
    at exactly the moment it knows least."""
    out = go([run(gaps=[{"doctype_code": "cbrb_report"}])], lc=None,
             error="ConnectError")
    assert out["findings"] == [] or all(
        "required document" not in f["headline"] for f in out["findings"])
    assert "output service did not answer" in blocked_text(out)
    assert "ConnectError" in blocked_text(out)
    # and NOT reported as clear
    assert "No memo was signed" not in cleared_text(out)


def test_an_empty_window_says_so_rather_than_reporting_everything_clean():
    out = go([], lc=lifecycle([]))
    assert "no memo exists in this window" in blocked_text(out)


def test_the_offline_stand_in_makes_policy_deviations_UNASSESSABLE():
    """The old dashboard printed "0 deviations" while every control was
    unassessable. Read from the RUNS, not from the setting: these memos were
    drafted under whatever provider was configured then."""
    out = go([run(sections=[section(structure={"passed": True, "violations": [],
                                               "drafted_offline": True})])])
    assert "Credit-policy deviations" in blocked_text(out)
    assert "offline stand-in" in blocked_text(out)


def test_a_live_model_does_not_trigger_the_offline_caveat():
    out = go([run(sections=[section(structure={"passed": True, "violations": [],
                                               "drafted_offline": False})])])
    assert "Credit-policy deviations" not in blocked_text(out)


def test_concentration_states_the_arithmetic_of_its_own_minimum():
    out = go([run()])
    assert f"below this rule's minimum of {findings.MIN_RUNS_FOR_CONCENTRATION}" \
        in blocked_text(out)


def test_the_absence_of_a_facility_amount_is_stated_permanently():
    """Verified against the schema: `Case` carries no amount, currency, limit or
    tenor. A panel this audience would read as exposure is worse than no panel,
    so the reason is on the screen rather than in a backlog."""
    out = go([run()] * 30)
    row = next(b for b in out["not_assessed"] if "Exposure concentration" in b["rule"])
    assert "no facility amount" in row["why"]


# ============================================ ranking and the verdict
def test_findings_are_ranked_blocking_then_material_then_watch():
    out = go([run(gaps=[{"doctype_code": "cbrb_report"}],
                  sections=[section(untraceable=["a"])])],
             lc=lifecycle([memo(status="draft", finalised_by=None, finalised_at=None,
                                last_touch="2026-08-01T09:00:00")],
                          []))
    order = [f["severity"] for f in out["findings"]]
    assert order == sorted(order, key=lambda s: findings._ORDER[s]), order


def test_the_verdict_is_one_sentence_naming_the_blocking_count():
    out = go([run(gaps=[{"doctype_code": "cbrb_report"}])], lc=lifecycle([memo()]))
    assert out["verdict"].startswith("1 finding")
    assert "already signed" in out["verdict"]


def test_a_clean_window_says_nothing_to_act_on():
    out = go([run()], lc=lifecycle([memo()]))
    assert out["verdict"].startswith("Nothing to act on") or out["findings"]


def test_every_finding_carries_the_six_things_that_make_it_actionable():
    out = go([run(gaps=[{"doctype_code": "cbrb_report"}],
                  sections=[section(untraceable=["a"], status="failed",
                                    error="boom")])],
             lc=lifecycle([memo(accepted=1, rejected=9,
                                reasons=["restates the table"])],
                          [{"section_code": "p2_financial_analysis",
                            "kind": "narrative", "cams": 9,
                            "head_written_by_hand": 8, "hand_written_share": 0.89}]))
    assert out["findings"], "the fixture should produce findings"
    for f in out["findings"]:
        assert f["severity"] in (findings.BLOCKING, findings.MATERIAL, findings.WATCH)
        assert f["figure"] and f["headline"] and f["rule"]
        assert f["owner"] in (findings.CREDIT, findings.CONFIG, findings.ANALYSIS)
        assert f["action"], f["headline"]
        assert f["records"], f"{f['headline']} has no drill-through"
        assert len(f["columns"]) == len(f["records"][0]), f["headline"]


def test_every_owner_is_one_a_reader_can_be_filtered_to():
    """The whole reason one list can serve three readers is that every row says
    whose it is. An unowned finding is unfilterable and would show to everyone."""
    out = go([run(gaps=[{"doctype_code": "x"}], sections=[section(untraceable=["a"])])],
             lc=lifecycle([memo()]))
    owners = {f["owner"] for f in out["findings"]}
    assert owners and owners <= {findings.CREDIT, findings.CONFIG, findings.ANALYSIS}


# ============================================ the book
def test_the_book_counts_transactions_and_says_so():
    out = go([run("r1"), run("r2", segment="institutional", products=["fi_line"],
                             has_guarantor=True)])
    labels = {b["label"]: b["parts"] for b in out["book"]}
    seg = {p["key"]: p["runs"] for p in labels["Segment"]}
    assert seg == {"corporate": 1, "institutional": 1}
    sup = {p["key"]: p["runs"] for p in labels["Guaranteed or insured"]}
    assert sup == {"Supported": 1, "Neither": 1}
    prod = {p["key"] for p in labels["Products"]}
    assert prod == {"term_loan", "fi_line"}


def test_a_multi_valued_field_counts_each_value():
    out = go([run("r1", exposure_countries=["ae", "in"])])
    countries = {p["key"]: p["runs"]
                 for b in out["book"] if b["label"] == "Exposure countries"
                 for p in b["parts"]}
    assert countries == {"ae": 1, "in": 1}


def test_a_field_nothing_stated_is_shown_rather_than_dropped():
    """A dashboard that quietly drops rows misstates its own total."""
    out = go([run("r1", relationship="")])
    rel = {p["key"] for b in out["book"] if b["label"] == "Relationship"
           for p in b["parts"]}
    assert "not stated" in rel


# ============================================ counts for the header
def test_the_counts_let_the_page_state_its_own_scope():
    out = go([run("r1"), run("r2", status="failed")],
             lc=lifecycle([memo("r1"), memo("r2", status="draft", finalised_by=None,
                                            finalised_at=None)]))
    c = out["counts"]
    assert c["runs"] == 2 and c["drafted"] == 1
    assert c["memos"] == 2 and c["finalised"] == 1
    assert c["findings"] == len(out["findings"])
    assert c["cleared"] == len(out["cleared"])
    assert c["not_assessed"] == len(out["not_assessed"])


def test_thresholds_are_module_constants_and_appear_in_the_rule_text():
    """A threshold a reader cannot see is an opinion presented as arithmetic."""
    assert findings.STALE_DRAFT_DAYS == 7
    out = go([run()], lc=lifecycle(
        [memo(status="draft", finalised_by=None, finalised_at=None,
              last_touch="2026-08-01T09:00:00")],
        [{"section_code": "p2_financial_analysis", "kind": "narrative", "cams": 9,
          "head_written_by_hand": 8, "hand_written_share": 0.89}]))
    text = " ".join(f["rule"] for f in out["findings"])
    assert f"threshold: {findings.STALE_DRAFT_DAYS} days" in text


# ==================================================== codes are rendered as names
# A finding a credit officer cannot read is a finding nobody acts on, and
# `bank_statements` is a slug rather than a document. The live stack printed
# "bank_statements, sanction_letter" and "exec_summary" at a credit officer until
# these were added.
def test_a_missing_document_is_named_the_way_the_bank_named_it():
    labels = findings.Labels(doctypes={"bank_statements": "Bank statements"})
    out = findings.summarise(
        [run(gaps=[{"doctype_code": "bank_statements"}])], lifecycle=lifecycle([memo()]),
        borrower_names={"r1": "Al Barari Contracting LLC"}, now_iso=NOW, scope="all",
        labels=labels)
    hit = next(f for f in out["findings"] if "required document" in f["headline"])
    assert "Bank statements" in str(hit["records"])
    assert "bank_statements" not in str(hit["records"])


def test_a_section_is_named_the_way_the_memo_names_it():
    labels = findings.Labels(sections={"p2_financial_analysis": "Financial Analysis"})
    out = findings.summarise(
        [run(sections=[section(untraceable=["4,210.0", "766.0"])])], lifecycle=None,
        borrower_names={}, now_iso=NOW, scope="all", labels=labels)
    hit = next(f for f in out["findings"] if "Untraced" in f["headline"])
    assert hit["records"][0][0] == "Financial Analysis"


def test_the_book_reads_in_english_not_in_codes():
    labels = findings.Labels(codes={
        "segment": {"corporate": "Corporate"},
        "exposure_country": {"ae": "United Arab Emirates"},
        "product": {"term_loan": "Term Loan"},
        "relationship": {"etb": "Existing to Bank (ETB)"},
        "industry": {"civil_contracting": "Civil Contracting"}})
    out = findings.summarise([run()], lifecycle=None, borrower_names={}, now_iso=NOW,
                             scope="all", labels=labels)
    rendered = {b["label"]: [p["key"] for p in b["parts"]] for b in out["book"]}
    assert rendered["Segment"] == ["Corporate"]
    assert rendered["Exposure countries"] == ["United Arab Emirates"]
    assert rendered["Products"] == ["Term Loan"]
    assert rendered["Relationship"] == ["Existing to Bank (ETB)"]
    assert rendered["Industry"] == ["Civil Contracting"]


def test_an_unlabelled_code_falls_through_rather_than_blanking_the_row():
    """Every label map fails OPEN. A dashboard that cannot reach master-config
    should show codes, not an error and not an empty row — which is also why the
    38 cases above, which pass no labels at all, still assert on codes."""
    labels = findings.Labels(codes={"segment": {"institutional": "Institutional"}})
    out = findings.summarise([run()], lifecycle=None, borrower_names={}, now_iso=NOW,
                             scope="all", labels=labels)
    segment = next(b for b in out["book"] if b["label"] == "Segment")
    assert [p["key"] for p in segment["parts"]] == ["corporate"]


def test_not_stated_is_never_sent_through_the_label_map():
    """"not stated" is the absence of a code, so it has no label and must not
    acquire one by accident."""
    labels = findings.Labels(codes={"relationship": {"": "should not be used"}})
    out = findings.summarise([run(relationship="")], lifecycle=None, borrower_names={},
                             now_iso=NOW, scope="all", labels=labels)
    rel = next(b for b in out["book"] if b["label"] == "Relationship")
    assert [p["key"] for p in rel["parts"]] == ["not stated"]


# ============================================= over HTTP, not over the source text
#
# Everything above calls a pure function. That proves the rules and proves nothing
# about what the server does with a token, which capability it demands, or what it
# does when the service it depends on is unreachable. The first version of this
# endpoint raised NameError on a missing import and the payload reported, quite
# calmly, that "the output service did not answer" — for every memo rule, on every
# request. A live probe caught it; nothing here did. These call the endpoint.
class TestTheEndpointOverHttp:
    """Real requests, real tokens, real dependency resolution."""

    @staticmethod
    def _client():
        from fastapi.testclient import TestClient

        import cam.services.orchestration.main as orch
        return TestClient(orch.app)

    @staticmethod
    def _no_gateway(monkeypatch):
        """Cut every outbound call, so these tests describe THIS service.

        Not left to chance: a developer with the stack up on :8080 would otherwise
        have the label lookups and the lifecycle fetch quietly succeed, and the
        degradation case below would pass for the wrong reason.
        """
        import cam.services.orchestration.main as orch

        def boom(*a, **k):
            raise OSError("no gateway in a unit test")

        monkeypatch.setattr(orch, "gateway_client", boom)
        monkeypatch.setattr(orch.resolver, "_get", boom)

    def test_a_business_admin_is_admitted_and_is_not_own_scoped(self, monkeypatch):
        from tests.conftest import make_user_headers
        self._no_gateway(monkeypatch)
        with self._client() as c:
            r = c.get("/api/analytics/findings?days=90",
                      headers=make_user_headers("admin1", ["business_admin"]))
            assert r.status_code == 200, r.text
            body = r.json()
            assert body["scope"] == "all"
            assert set(body) >= {"generated_at", "window_days", "verdict", "findings",
                                 "cleared", "not_assessed", "counts", "book"}

    def test_an_analyst_is_admitted_and_scoped_to_its_own_transactions(self, monkeypatch):
        from tests.conftest import make_user_headers
        self._no_gateway(monkeypatch)
        with self._client() as c:
            r = c.get("/api/analytics/findings?days=90",
                      headers=make_user_headers("analyst1", ["analyst"]))
            assert r.status_code == 200, r.text
            assert r.json()["scope"] == "own"

    @pytest.mark.parametrize("role", ["reviewer", "auditor"])
    def test_a_reviewer_and_an_auditor_read_the_whole_book(self, monkeypatch, role):
        from tests.conftest import make_user_headers
        self._no_gateway(monkeypatch)
        with self._client() as c:
            r = c.get("/api/analytics/findings?days=90",
                      headers=make_user_headers(f"{role}1", [role]))
            assert r.status_code == 200, r.text
            assert r.json()["scope"] == "all"

    def test_a_role_without_the_capability_is_refused(self, monkeypatch):
        """it_admin holds neither analytics:read nor case:read. This is the
        assertion that would catch a widening to "any authenticated principal"."""
        from tests.conftest import make_user_headers
        self._no_gateway(monkeypatch)
        with self._client() as c:
            r = c.get("/api/analytics/findings?days=90",
                      headers=make_user_headers("itadmin", ["it_admin"]))
            assert r.status_code == 403, r.text
            assert "analytics:read" in r.text

    def test_an_unauthenticated_call_is_refused(self):
        with self._client() as c:
            assert c.get("/api/analytics/findings").status_code == 401

    @pytest.mark.parametrize("days,expected", [(0, 422), (3651, 422), (1, 200), (3650, 200)])
    def test_the_window_is_bounded(self, monkeypatch, days, expected):
        from tests.conftest import make_user_headers
        self._no_gateway(monkeypatch)
        with self._client() as c:
            r = c.get(f"/api/analytics/findings?days={days}",
                      headers=make_user_headers("auditor1", ["auditor"]))
            assert r.status_code == expected, (days, r.text)

    def test_an_unreachable_output_service_degrades_and_never_clears(self, monkeypatch):
        """THE case this endpoint exists to get right.

        The memo rules live on the other side of a cross-service call. When it
        fails they must appear under "could not be assessed", naming the reason —
        never under "checked and clear", which a reader reads as the control having
        held.
        """
        from tests.conftest import make_user_headers
        self._no_gateway(monkeypatch)
        with self._client() as c:
            body = c.get("/api/analytics/findings?days=90",
                         headers=make_user_headers("auditor1", ["auditor"])).json()
        blocked = " ".join(f'{b["rule"]} {b["why"]}' for b in body["not_assessed"])
        assert "signed memos" in blocked
        assert "the output service did not answer" in blocked
        cleared = " ".join(c["statement"] for c in body["cleared"])
        for memo_rule in ("required document", "finalis", "Four-eyes", "suggestion"):
            assert memo_rule not in cleared, memo_rule

    def test_a_reachable_output_service_puts_the_memo_rules_back(self, monkeypatch):
        """The other half: with the aggregate in hand the memo rules RUN, so the
        degradation above is a dependency failure and not a rule that was quietly
        deleted."""
        import cam.services.orchestration.main as orch
        from tests.conftest import make_user_headers
        self._no_gateway(monkeypatch)
        monkeypatch.setattr(orch, "fetch_memo_lifecycle",
                            lambda days, auth: ({"cams": [], "by_section_code": []}, ""))
        with self._client() as c:
            body = c.get("/api/analytics/findings?days=90",
                         headers=make_user_headers("auditor1", ["auditor"])).json()
        blocked = " ".join(f'{b["rule"]} {b["why"]}' for b in body["not_assessed"])
        assert "the output service did not answer" not in blocked
        # no memo in the window is its own honest answer, distinct from a failure
        assert "no memo exists in this window" in blocked

    def test_the_query_never_loads_a_drafted_section_s_text(self, monkeypatch):
        """The findings name borrowers — a finding whose records cannot be opened
        is a rumour — but they never carry a line of the memo. `content`, `facts`
        and `citations` are the three columns that would turn this endpoint into a
        record-level read behind an aggregate capability."""
        source = (SRC / "services" / "orchestration" / "main.py").read_text()
        endpoint = source[source.index('@app.get("/api/analytics/findings")'):
                          source.index("def _codelist_labels(")]
        for column in ("SectionJob.content", "SectionJob.facts", "SectionJob.citations"):
            assert column not in endpoint, column

    def test_the_lifecycle_fetch_forwards_the_caller_s_own_token(self, monkeypatch):
        """The aggregate on the far side is own-scoped too, and it names who edited
        what. Forwarding the caller's token is what keeps an analyst's dashboard
        an analyst's dashboard on both sides of the hop."""
        import cam.services.orchestration.main as orch

        seen = {}

        class FakeClient:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def get(self, path, headers=None):
                seen["path"], seen["headers"] = path, headers or {}

                class R:
                    status_code = 200

                    @staticmethod
                    def json():
                        return {"cams": [], "by_section_code": []}

                return R()

        monkeypatch.setattr(orch, "gateway_client", lambda *a, **k: FakeClient())
        monkeypatch.setattr(orch, "gateway_headers", lambda settings: {"Authorization": "svc"})
        payload, why = orch.fetch_memo_lifecycle(30, "Bearer caller-token")
        assert why == "" and payload == {"cams": [], "by_section_code": []}
        assert seen["path"] == "/api/cams/lifecycle?days=30"
        # the caller's token REPLACES the service token, rather than being added
        assert seen["headers"]["Authorization"] == "Bearer caller-token"


# ================================= the screen and the engine, kept in agreement
#
# Three couplings between this module and the page that renders it are invisible
# at compile time in both languages: the owner strings the filter chips compare
# against, the severity strings the CSS colours a rail by, and the payload keys
# the TypeScript interface claims. Each fails silently — a filter that matches
# nothing, a rail with no colour, a field read as `undefined` — so each is pinned.
class TestTheFrontEndAgreesWithTheEngine:
    def test_the_owner_chips_are_exactly_the_engine_s_owners(self):
        """The page filters by string equality against `finding.owner`. Rename an
        owner on one side only and the chip stops matching anything, which reads
        as "nothing for Credit" rather than as a bug."""
        page = PAGE.read_text()
        declared = page[page.index("const OWNERS = ["):page.index("] as const")]
        for owner in (findings.CREDIT, findings.CONFIG, findings.ANALYSIS):
            assert f"'{owner}'" in declared, owner
        # ...and nothing else, or a chip appears that can never match
        assert declared.count("'") == 6, declared

    def test_every_severity_has_a_rail_colour(self):
        """The page emits `finding-${severity}` as a class. A severity the
        stylesheet does not know renders an uncoloured rail — the row is still
        readable, which is exactly why nobody would notice."""
        css = (ROOT / "frontend" / "src" / "styles.css").read_text()
        page = PAGE.read_text()
        assert "finding-${finding.severity}" in page
        for severity in (findings.BLOCKING, findings.MATERIAL, findings.WATCH):
            assert f".finding-{severity} .finding-rail" in css, severity

    def test_the_typescript_interface_covers_every_field_the_payload_carries(self):
        """A key added to the payload and not to the interface is read as
        `undefined` in a `.tsx` that still compiles."""
        out = findings.summarise([run(gaps=[{"doctype_code": "bank_statements"}])],
                                 lifecycle=lifecycle([memo()]),
                                 borrower_names={"r1": "x"}, now_iso=NOW, scope="all")
        assert out["findings"], "the fixture must produce a finding to inspect"
        # the endpoint stamps two more on the way out
        top = set(out) | {"generated_at", "window_days"}
        types = TYPES.read_text()
        block = types[types.index("export interface RunsFindings {"):]
        block = block[:block.index("\n}")]
        for key in top:
            assert key in block, key
        for key in out["counts"]:
            assert key in block, f"counts.{key}"
        finding_block = types[types.index("export interface Finding {"):]
        finding_block = finding_block[:finding_block.index("\n}")]
        for key in out["findings"][0]:
            assert key in finding_block, f"Finding.{key}"

    def test_the_page_never_renders_a_could_not_assess_row_as_a_pass(self):
        """The failure the old dashboard had. The panel's own heading has to say
        it, because a reader who skims two panels of ticks will read a third the
        same way."""
        page = PAGE.read_text()
        assert "Could not be assessed" in page
        assert "none of these is a pass" in page
        # and the tick used there is not the cleared tick
        assert "rule-tick-none" in page and "rule-tick-ok" in page
