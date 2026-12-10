"""A revision is checked the way the draft it revises was checked.

THE BUG. A model-drafted section passes two deterministic checks before it
reaches the memo: `structure.verify` recomputes every declared total from its own
printed constituents and enforces the section's declared shape (ADR-0018), and
`cite_figures` traces every printed figure to a fact extracted from that
section's own sources. Accepting a chat suggestion ran NEITHER. The one path a
person actually uses to change a memo was the one path with no arithmetic check
on it.

Concretely: a section whose contract mandates a table with a recomputed total, an
analyst asking "add FY2025 to the table", a model adding a column and a
plausible-looking total — accepted as a new version with the total never
re-summed, the new figures never traced, and the Data Gaps annexure (written at
generation from what the run actually had) still stating that FY2025 statements
were unavailable. The memo printed figures its own annexure denied existed.

Governing the assistant's prompt (ADR-0022) makes that much less likely. It is
not a check. See ADR-0024.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from cam.common import structure
from cam.services.output import main as out
from cam.services.output import verify as V

from .conftest import make_service_headers, make_user_headers

# A section that declares a recomputed total, which is what makes any of this
# checkable. Spelled out rather than loaded from the shipped prompts: a bank
# loosening its own contract must not quietly loosen this test.
CONTRACT = {"structure": True, "tables": 1, "decimals": 1,
            "table_specs": [{"totals": [{"row": "Sub-Total", "of": ["Revenue", "Other"]}]}]}
FACTS = [{"item": "Revenue", "value": "100.0", "quote": "Revenue of 100.0", "unit": "AEDmn"},
         {"item": "Other", "value": "50.0", "quote": "Other income 50.0", "unit": "AEDmn"}]

DRAFTED = ("| Item | FY24 |\n|---|---|\n| Revenue | 100.0 |\n| Other | 50.0 |\n"
           "| Sub-Total | 150.0 |")
# FY25 added, and the total is wrong: 110.0 + 55.0 is 165.0, not 180.0
TOTAL_WRONG = ("| Item | FY24 | FY25 |\n|---|---|---|\n| Revenue | 100.0 | 110.0 |\n"
               "| Other | 50.0 | 55.0 |\n| Sub-Total | 150.0 | 180.0 |")
TOTAL_RIGHT = TOTAL_WRONG.replace("180.0", "165.0")

#: What generation writes onto `_gaps` (FR-D05) — a snapshot of what the RUN did
#: not have. Never recomputed, which is the whole problem.
GENERATED_ANNEXURE = (
    "*This trailer is generated automatically and discloses the inputs that were "
    "missing or unusable for this AI-assisted draft.*\n\n"
    "**Missing required documents (analyst chose to proceed):**\n"
    "- `financial_spreads` — not supplied")


def _evidence(contract=None, facts=None) -> dict:
    return {"blocks": [{"structure_contract": contract if contract is not None else CONTRACT,
                        "facts": FACTS if facts is None else facts}]}


# ------------------------------------------- the verifier, on its own
class TestTheVerdict:
    def test_a_total_that_contradicts_its_own_figures_is_arithmetic(self):
        v = V.verify_revision(DRAFTED, TOTAL_WRONG, _evidence())
        assert v["assessed"] is True
        assert v["structure"]["passed"] is False
        assert len(v["arithmetic"]) == 1
        assert "180.0" in v["arithmetic"][0] and "165.0" in v["arithmetic"][0]
        assert V.blocking_reason(v)

    def test_the_same_revision_with_the_total_corrected_is_not_refused(self):
        v = V.verify_revision(DRAFTED, TOTAL_RIGHT, _evidence())
        assert v["structure"]["passed"] is True
        assert v["arithmetic"] == []
        assert V.blocking_reason(v) is None

    def test_a_missing_mandated_row_is_reported_and_not_refused(self):
        """A contract can legitimately be narrower than what the bank now wants a
        section to say. Refusing on it would make the assistant unusable on
        exactly the sections whose contracts are strictest, and would be the
        platform overruling the person accountable for the memo."""
        without_total = "| Item | FY24 |\n|---|---|\n| Revenue | 100.0 |\n| Other | 50.0 |"
        v = V.verify_revision(DRAFTED, without_total, _evidence())
        assert v["structure"]["passed"] is False
        assert v["structure"]["violations"], "the missing total row was not reported"
        assert v["arithmetic"] == [], "an absent row is not a false total"
        assert V.blocking_reason(v) is None

    def test_only_figures_the_revision_introduces_are_named(self):
        """A figure already in the text being revised is a pre-existing condition.
        Naming it here would blame this edit for it AND bury the figure that is
        actually new behind a list of ones that are not."""
        v = V.verify_revision(DRAFTED, TOTAL_RIGHT, _evidence())
        introduced = set(v["introduced_untraceable"])
        assert {"110", "55"} <= introduced, introduced
        # 100.0 and 50.0 were already there, and are facts besides
        assert "100" not in introduced and "50" not in introduced

    def test_a_figure_that_traces_to_a_fact_is_not_named(self):
        v = V.verify_revision("", "Revenue was 100.0 and other income 50.0.", _evidence())
        assert v["introduced_untraceable"] == []

    def test_a_ratio_computed_from_the_facts_is_not_named(self):
        """The figure-integrity arc traces a computed figure to the statements it
        is computed FROM. A revision that does arithmetic on real facts has
        introduced no unevidenced figure, and saying it has would train an analyst
        to ignore this panel."""
        v = V.verify_revision("", "Revenue is 2.0x other income.", _evidence())
        assert v["introduced_untraceable"] == []

    def test_a_section_with_no_contract_reports_no_structure_verdict(self):
        """Most sections declare no contract. `passed: True` over an empty one is
        an authoritative tick on a section nobody verified."""
        v = V.verify_revision(DRAFTED, TOTAL_WRONG, _evidence(contract={}))
        assert v["structure"] is None
        assert v["arithmetic"] == []

    def test_a_contract_of_only_switches_reports_no_structure_verdict(self):
        """`{"structure": true}` with nothing behind it declares no constraint.
        The master schema refuses to save one, but a job pinned before that guard
        can carry one."""
        v = V.verify_revision(DRAFTED, TOTAL_WRONG, _evidence(contract={"materiality": True}))
        assert v["structure"] is None

    def test_unreachable_evidence_is_unassessed_and_never_a_pass(self):
        v = V.verify_revision(DRAFTED, TOTAL_WRONG, None)
        assert v["assessed"] is False
        assert v["reason"]
        assert v["structure"] is None
        assert v["arithmetic"] == []
        assert V.blocking_reason(v) is None, "an unassessed revision must not be refused"

    def test_facts_are_pooled_across_a_per_entity_section_s_blocks(self):
        """A per-entity section (FR-D12) is drafted one block per party and merged
        under one heading, so the text a suggestion revises is the merged whole and
        its figures may trace to any party's facts."""
        evidence = {"blocks": [
            {"structure_contract": {}, "facts": [{"item": "A", "value": "11.0", "quote": "11.0"}]},
            {"structure_contract": {}, "facts": [{"item": "B", "value": "22.0", "quote": "22.0"}]}]}
        v = V.verify_revision("", "First 11.0 and second 22.0.", evidence)
        assert v["introduced_untraceable"] == []


# ------------------------------------- the arithmetic subset, in the verifier
class TestTheArithmeticSubset:
    def test_a_wrong_total_lands_in_both_lists(self):
        v = structure.verify(TOTAL_WRONG, CONTRACT)
        assert len(v["violations"]) == 1
        assert v["arithmetic"] == v["violations"]

    def test_a_contract_violation_that_is_not_arithmetic_stays_out_of_it(self):
        v = structure.verify("no tables here at all", {"tables": 1})
        assert v["violations"], "an absent table was not reported"
        assert v["arithmetic"] == []

    def test_an_absent_total_row_is_not_arithmetic(self):
        v = structure.verify("| Item | FY24 |\n|---|---|\n| Revenue | 100.0 |", CONTRACT)
        assert any("absent" in x for x in v["violations"])
        assert v["arithmetic"] == []

    def test_a_clean_draft_reports_neither(self):
        v = structure.verify(DRAFTED, CONTRACT)
        assert v["passed"] is True
        assert v["arithmetic"] == []


# ------------------------------------------------ the routes actually run it
@pytest.fixture
def wired(monkeypatch):
    """The real chat and accept routes, with the two hops a unit test cannot make.

    Driving the ROUTES rather than `verify_revision` is the point: asserting on
    the verifier alone passes with the call removed from `accept_suggestion`,
    which is the whole feature. Only the gateway hops are stood in for.
    """
    monkeypatch.setattr(out, "fetch_section_evidence",
                        lambda settings, run_id, code: _evidence())
    monkeypatch.setattr(out, "fetch_standing_rules",
                        lambda: {"global_rules": None, "agent_rules": None,
                                 "global_rules_version": None, "agent_rules_version": None})
    proposal = {"text": ""}
    monkeypatch.setattr(out, "genai_edit",
                        lambda payload: {"proposed_content": proposal["text"],
                                         "rationale": "added FY25", "model": "test-model",
                                         "usage": {}})
    # `with` so the app's startup runs and creates its tables
    with TestClient(out.app) as client:
        yield _wire(client, proposal)


def _wire(client, proposal: dict) -> dict:
    analyst = make_user_headers("analyst1", ["analyst"])
    cam = client.post("/api/cams", headers=make_service_headers(), json={
        "case_id": "case-rev", "run_id": "run-rev", "title": "CAM — Revision Checks",
        "template_key": "ca-full-review", "created_by": "analyst1",
        "sections": [{"section_code": "p4_financial_analysis", "name": "Financial Analysis",
                      "order": 1, "content": DRAFTED, "fixed_format": True,
                      "generated": True}]}).json()

    def ask(text: str) -> dict:
        proposal["text"] = text
        r = client.post(f"/api/cams/{cam['id']}/chat", headers=analyst,
                        json={"scope": "section", "section_id": cam["sections"][0]["id"],
                              "message": "add FY2025 to the table"})
        assert r.status_code == 200, r.text
        return r.json()["suggestion"]

    def accept(suggestion_id: str):
        return client.post(f"/api/cams/{cam['id']}/suggestions/{suggestion_id}/accept",
                           headers=analyst)

    return {"client": client, "cam": cam, "analyst": analyst, "ask": ask, "accept": accept}


class TestTheRoutesActuallyCheck:
    def test_the_card_carries_the_verdict_before_the_analyst_decides(self, wired):
        """A verdict recorded only after the accept is archaeology, not a control.
        The analyst is the only person who can act on it, and only beforehand."""
        s = wired["ask"](TOTAL_WRONG)
        assert s["verification"]["assessed"] is True
        assert s["verification"]["arithmetic"], "the card would show no arithmetic finding"
        assert set(s["verification"]["introduced_untraceable"]) >= {"110", "55"}

    def test_accepting_a_revision_whose_total_is_false_is_refused(self, wired):
        s = wired["ask"](TOTAL_WRONG)
        r = wired["accept"](s["id"])
        assert r.status_code == 422, r.text
        message = r.json()["error"]["message"]
        assert "180.0" in message and "165.0" in message
        # ...and the section is untouched
        cam = wired["client"].get(f"/api/cams/{wired['cam']['id']}",
                                  headers=wired["analyst"]).json()
        assert cam["sections"][0]["content"] == DRAFTED
        assert cam["sections"][0]["current_version_no"] == 1

    def test_the_refused_proposal_stays_pending_so_it_can_be_rejected(self, wired):
        """A refusal is not a decision. Leaving it accepted-or-nothing would
        strand it: finalise is blocked while a suggestion is pending, and reject
        is the way out."""
        s = wired["ask"](TOTAL_WRONG)
        wired["accept"](s["id"])
        pending = wired["client"].get(
            f"/api/cams/{wired['cam']['id']}/suggestions?status=pending",
            headers=wired["analyst"]).json()
        assert [x["id"] for x in pending] == [s["id"]]
        r = wired["client"].post(
            f"/api/cams/{wired['cam']['id']}/suggestions/{s['id']}/reject",
            headers=wired["analyst"], json={"reason": "the total is wrong"})
        assert r.status_code == 200

    def test_a_correct_revision_is_accepted_and_the_version_records_the_check(self, wired):
        s = wired["ask"](TOTAL_RIGHT)
        r = wired["accept"](s["id"])
        assert r.status_code == 200, r.text
        version = r.json()["new_version"]
        assert version["version_no"] == 2
        assert version["verification"]["assessed"] is True
        assert version["verification"]["structure"]["passed"] is True
        # the figures it introduced are on the record even though it was accepted
        assert set(version["verification"]["introduced_untraceable"]) >= {"110", "55"}

    def test_the_trail_says_whether_the_accepted_text_was_checked(self, wired, captured_audit):
        wired["accept"](wired["ask"](TOTAL_RIGHT)["id"])
        accepted = [e for e in captured_audit if e["action"] == "cam.suggestion_accepted"]
        assert len(accepted) == 1
        detail = accepted[0]["detail"]
        assert detail["verification_assessed"] is True
        assert detail["structure_passed"] is True
        assert "introduced_untraceable" in detail

    def test_an_unreachable_orchestration_does_not_block_the_edit(self, wired, monkeypatch):
        """An analyst must still be able to edit a memo when a service blinks. The
        version then records `assessed: false`, so the gap is visible rather than
        inferred — and is never rendered as a pass."""
        monkeypatch.setattr(out, "fetch_section_evidence",
                            lambda settings, run_id, code: None)
        s = wired["ask"](TOTAL_WRONG)
        assert s["verification"]["assessed"] is False
        r = wired["accept"](s["id"])
        assert r.status_code == 200, r.text
        assert r.json()["new_version"]["verification"]["assessed"] is False

    def test_the_check_reads_the_text_being_revised_not_the_original_draft(self, wired):
        """The baseline is the section's CURRENT text, on BOTH paths.

        An analyst who has edited by hand since the draft must not have their own
        figures reported as introduced by the assistant's revision. Asserted on
        the accepted VERSION as well as on the card, because the two are computed
        at different call sites and only the version's is what the memo keeps.
        """
        section_id = wired["cam"]["sections"][0]["id"]
        edited = DRAFTED + "\n\nManagement guides to 777.0mn for FY25."
        r = wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": edited, "base_version_no": 1})
        assert r.status_code == 200, r.text

        s = wired["ask"](edited + " Interest cover is fine.")
        assert "777" not in s["verification"]["introduced_untraceable"], \
            "the card blamed the analyst's own figure on the assistant"

        r = wired["accept"](s["id"])
        assert r.status_code == 200, r.text
        assert "777" not in r.json()["new_version"]["verification"]["introduced_untraceable"], \
            "the accepted version blamed the analyst's own figure on the assistant"

    def test_accept_re_checks_rather_than_trusting_the_stored_verdict(self, wired, monkeypatch):
        """The verdict on the row describes the proposal when it was MADE. Accept
        must describe the text at the moment it enters the memo: a section
        regenerated in between changes both the baseline and the pinned contract,
        and the memo has to record what was true when it was signed.

        Proposed while the section declared no contract — so the card's verdict
        says `structure: None` and nothing is refusable — then the contract
        arrives, and accepting the same text must now be refused.
        """
        monkeypatch.setattr(out, "fetch_section_evidence",
                            lambda settings, run_id, code: _evidence(contract={}))
        s = wired["ask"](TOTAL_WRONG)
        assert s["verification"]["structure"] is None
        assert s["verification"]["arithmetic"] == []

        monkeypatch.setattr(out, "fetch_section_evidence",
                            lambda settings, run_id, code: _evidence())
        r = wired["accept"](s["id"])
        assert r.status_code == 422, (
            "accept trusted the verdict stored on the row instead of re-checking")
        assert "180.0" in r.json()["error"]["message"]


# ------------------------------------------------------ the pinned contract
class TestTheContractIsPinned:
    """That a REAL RUN pins it, and that the evidence endpoint serves it, is
    `test_section_checks.test_a_real_run_pins_the_structural_contract` — it lives
    beside the pipeline's own harness, which is where a run can be driven.
    """

    def test_the_column_is_added_to_databases_that_predate_it(self):
        """`create_all` never alters an existing table (ADR-0002), so a database
        seeded before this column exists would 500 on every job write."""
        import pathlib
        src = (pathlib.Path(__file__).resolve().parents[1] / "src" / "cam" / "services"
               / "orchestration" / "main.py").read_text()
        assert '"structure_contract": "TEXT"' in src


# ------------------------------------------------- the fetch itself fails open
class TestTheFetchFailsOpen:
    def test_an_unreachable_gateway_returns_none_rather_than_raising(self, monkeypatch):
        """Exercises the REAL fetch, not a stand-in for it.

        The route-level test above patches `fetch_section_evidence` to return
        None, which proves the caller handles None — and passes just as happily
        with the try/except removed from the fetch. Then an orchestration blip
        would propagate a 500 out of a chat turn and an analyst could not edit
        their memo.
        """
        def boom(*a, **kw):
            raise ConnectionError("orchestration is down")

        monkeypatch.setattr(V, "gateway_client", boom)
        assert V.fetch_section_evidence(out.settings, "run-1", "p4") is None

    def test_an_error_response_returns_none_too(self, monkeypatch):
        """A 503 from orchestration is the same situation as an unreachable one:
        nothing was checked. `raise_for_error` turns it into an exception, which
        must not escape either."""
        class Resp:
            status_code = 503
            text = "unavailable"
            def json(self):
                return {}

        class Client:
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                return False
            def get(self, *a, **kw):
                return Resp()

        monkeypatch.setattr(V, "gateway_client", lambda *a, **kw: Client())
        assert V.fetch_section_evidence(out.settings, "run-1", "p4") is None


# --------------------------------------------------- the sign-off sweep
class TestTheSignOffSweep:
    """The hole the accept path CANNOT see: text a person typed.

    Autosave fires 1.2 seconds after a keystroke stops, so a check per save is
    not on — and a total an analyst typed by hand reached a signed memo with
    nothing anywhere having looked at it. Sign-off is where one pass over the
    whole memo is both cheap and exactly right.
    """

    def test_a_hand_typed_total_that_does_not_sum_blocks_sign_off(self, wired):
        section_id = wired["cam"]["sections"][0]["id"]
        r = wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": TOTAL_WRONG, "base_version_no": 1})
        assert r.status_code == 200, r.text

        r = wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                                 headers=wired["analyst"])
        assert r.status_code == 409, r.text
        message = r.json()["error"]["message"]
        assert "180.0" in message and "165.0" in message
        # ...and it names WHICH section, because "a section is wrong" is not
        # something the signer can act on
        assert "Financial Analysis" in message

        cam = wired["client"].get(f"/api/cams/{wired['cam']['id']}",
                                  headers=wired["analyst"]).json()
        assert cam["status"] == "draft"

    def test_the_same_text_with_the_total_corrected_signs(self, wired):
        section_id = wired["cam"]["sections"][0]["id"]
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": TOTAL_RIGHT, "base_version_no": 1})
        r = wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                                 headers=wired["analyst"])
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "final"

    def test_a_contract_violation_is_recorded_and_signed(self, wired):
        """Stated, never blocked. A contract can legitimately be narrower than
        what a section now needs, and a platform that refuses to let a committee
        sign its own memo over that has stopped being a tool."""
        section_id = wired["cam"]["sections"][0]["id"]
        # drops the mandated total row entirely, and adds a free-floating figure
        loose = "| Item | FY24 |\n|---|---|\n| Revenue | 100.0 |\n\nGuidance: 4321.0mn."
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": loose, "base_version_no": 1})

        r = wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                                 headers=wired["analyst"])
        assert r.status_code == 200, r.text
        report = r.json()["verification"]
        assert report["checked"] == ["p4_financial_analysis"]
        assert report["blocking"] == []
        finding = report["findings"][0]
        assert finding["structure_violations"], "the missing total row was not recorded"
        assert "4321" in finding["untraceable"]

    def test_a_generated_head_is_left_to_the_pipeline_s_own_verdict(self, wired):
        """Generation already verified those and recorded its verdict on the run,
        including a FAILED one it chose not to block on — generation's decision to
        have made, not this sweep's to overturn. Re-checking them here would also
        fail every mandated-table section on a run with no model configured,
        truthfully but about the offline stand-in."""
        r = wired["client"].get(f"/api/cams/{wired['cam']['id']}/pre-finalise",
                                headers=wired["analyst"]).json()
        assert r["report"]["checked"] == [], r["report"]
        assert r["blocking_reason"] is None

    def test_the_signer_can_read_the_finding_before_committing(self, wired):
        """A finding recorded on a version is not a finding the SIGNER sees."""
        section_id = wired["cam"]["sections"][0]["id"]
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": TOTAL_WRONG, "base_version_no": 1})

        r = wired["client"].get(f"/api/cams/{wired['cam']['id']}/pre-finalise",
                                headers=wired["analyst"])
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["blocking_reason"] and "180.0" in body["blocking_reason"]
        assert [x["section_code"] for x in body["report"]["blocking"]] == \
            ["p4_financial_analysis"]
        # reading it changes nothing
        assert body["status"] == "draft"

    def test_the_report_is_stored_on_the_signed_memo(self, wired):
        """"Was this checked when it was signed, and what did it find" is asked of
        a signed memo long after the response that carried the answer is gone."""
        section_id = wired["cam"]["sections"][0]["id"]
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": TOTAL_RIGHT, "base_version_no": 1})
        wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                             headers=wired["analyst"])

        cam = wired["client"].get(f"/api/cams/{wired['cam']['id']}",
                                  headers=wired["analyst"]).json()
        assert cam["verification"]["checked"] == ["p4_financial_analysis"]
        assert cam["verification"]["assessed"] is True

    def test_the_trail_records_what_the_sign_off_checked(self, wired, captured_audit):
        section_id = wired["cam"]["sections"][0]["id"]
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": TOTAL_RIGHT, "base_version_no": 1})
        wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                             headers=wired["analyst"])
        final = [e for e in captured_audit if e["action"] == "cam.finalised"]
        assert len(final) == 1
        assert final[0]["detail"]["sections_checked"] == 1
        assert final[0]["detail"]["sections_unassessed"] == []

    def test_an_unreachable_check_does_not_block_sign_off(self, wired, monkeypatch):
        """A memo must still be signable when a service blinks — but the memo then
        records that its sign-off was not fully checked, rather than implying it
        was."""
        section_id = wired["cam"]["sections"][0]["id"]
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": TOTAL_WRONG, "base_version_no": 1})
        monkeypatch.setattr(out, "fetch_section_evidence",
                            lambda settings, run_id, code: None)

        r = wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                                 headers=wired["analyst"])
        assert r.status_code == 200, r.text
        report = r.json()["verification"]
        assert report["assessed"] is False
        assert report["unassessed"] == ["p4_financial_analysis"]
        assert report["blocking"] == []

    def test_the_pending_suggestion_gate_still_comes_first(self, wired):
        """Sweeping a memo whose proposals are undecided would report on text that
        is still being argued about."""
        wired["ask"](TOTAL_RIGHT)
        r = wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                                 headers=wired["analyst"])
        assert r.status_code == 409
        assert "pending" in r.json()["error"]["message"]

    def test_a_section_the_sweep_skips_costs_no_evidence_hop(self, wired, monkeypatch):
        """Sign-off is one pass, and it must stay cheap: a memo is 26+ sections and
        most of them were verified at generation. Fetching evidence for those too
        would multiply every sign-off by the size of the memo to ask a question
        already answered on the run."""
        calls: list[str] = []

        def counting(settings, run_id, code):
            calls.append(code)
            return _evidence()

        monkeypatch.setattr(out, "fetch_section_evidence", counting)
        # nothing edited yet: the only section's head is `generated`
        wired["client"].get(f"/api/cams/{wired['cam']['id']}/pre-finalise",
                            headers=wired["analyst"])
        assert calls == [], calls

        section_id = wired["cam"]["sections"][0]["id"]
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": TOTAL_RIGHT, "base_version_no": 1})
        calls.clear()
        wired["client"].get(f"/api/cams/{wired['cam']['id']}/pre-finalise",
                            headers=wired["analyst"])
        assert calls == ["p4_financial_analysis"], calls


# ------------------------------------ the annexure stops contradicting the memo
class TestTheAnnexureIsAmended:
    """The Data Gaps annexure describes what the RUN did not have, and it is never
    recomputed — so a memo could be signed asserting figures the same memo said
    were unavailable. Not a wrong statement about the run: a statement that had
    stopped describing the document it sits in.
    """

    def _with_annexure(self, wired):
        """Give this memo a `_gaps` trailer, as generation would have."""
        r = wired["client"].post(f"/api/cams/{wired['cam']['id']}/sections",
                                 headers=make_service_headers(),
                                 json={"section_code": "_gaps",
                                       "name": "Data Gaps & Disclosures", "order": 9999,
                                       "content": GENERATED_ANNEXURE,
                                       "fixed_format": True})
        assert r.status_code in (200, 201), r.text
        # the route returns {section_id, version_no, created}, not a section
        return r.json()["section_id"]

    def _annexure(self, wired) -> dict:
        cam = wired["client"].get(f"/api/cams/{wired['cam']['id']}",
                                  headers=wired["analyst"]).json()
        return next(s for s in cam["sections"] if s["section_code"] == "_gaps")

    def test_a_figure_added_after_drafting_is_disclosed(self, wired):
        self._with_annexure(wired)
        section_id = wired["cam"]["sections"][0]["id"]
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": TOTAL_RIGHT, "base_version_no": 1})

        r = wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                                 headers=wired["analyst"])
        assert r.status_code == 200, r.text

        gaps = self._annexure(wired)
        assert "Figures added after this draft was written" in gaps["content"]
        assert "Financial Analysis" in gaps["content"]
        assert "110" in gaps["content"]

    def test_the_run_s_own_record_is_kept_word_for_word(self, wired):
        """APPENDED, never rewritten. The original text is what the run honestly
        disclosed and stays exactly as it was written."""
        self._with_annexure(wired)
        section_id = wired["cam"]["sections"][0]["id"]
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": TOTAL_RIGHT, "base_version_no": 1})
        wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                             headers=wired["analyst"])

        gaps = self._annexure(wired)
        assert gaps["content"].startswith(GENERATED_ANNEXURE)
        assert "Amended at sign-off" in gaps["content"]

    def test_the_amendment_is_a_version_so_the_history_says_when_and_why(self, wired):
        self._with_annexure(wired)
        section_id = wired["cam"]["sections"][0]["id"]
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": TOTAL_RIGHT, "base_version_no": 1})
        wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                             headers=wired["analyst"])

        gaps = self._annexure(wired)
        versions = wired["client"].get(
            f"/api/cams/{wired['cam']['id']}/sections/{gaps['id']}/versions",
            headers=wired["analyst"]).json()
        # sorted here rather than trusting the endpoint's order, which this test
        # is not about
        assert sorted((v["version_no"], v["source"]) for v in versions) == [
            (1, "generated"), (2, V.AMENDMENT_SOURCE)]
        amendment = next(v for v in versions if v["version_no"] == 2)
        assert amendment["name"] == V.AMENDMENT_NAME

    def test_a_memo_nobody_edited_leaves_the_annexure_exactly_as_written(self, wired):
        """Nothing to disclose, nothing appended — and no spurious version on a
        section the product tells everyone is never editable."""
        self._with_annexure(wired)
        r = wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                                 headers=wired["analyst"])
        assert r.status_code == 200, r.text
        gaps = self._annexure(wired)
        assert gaps["content"] == GENERATED_ANNEXURE
        assert gaps["current_version_no"] == 1

    def test_a_section_that_could_not_be_re_checked_is_disclosed_too(self, wired,
                                                                    monkeypatch):
        """"Neither verified nor known to be wrong" is the annexure's own subject:
        what this memo does not have behind it."""
        self._with_annexure(wired)
        section_id = wired["cam"]["sections"][0]["id"]
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": TOTAL_RIGHT, "base_version_no": 1})
        monkeypatch.setattr(out, "fetch_section_evidence",
                            lambda settings, run_id, code: None)

        wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                             headers=wired["analyst"])
        gaps = self._annexure(wired)
        assert "could not be re-checked at sign-off" in gaps["content"]
        assert "p4_financial_analysis" in gaps["content"]

    def test_a_structural_finding_is_kept_OUT_of_the_annexure(self, wired):
        """A table that no longer matches its declared shape is a formatting
        matter. Putting it here would make the annexure about two things and
        dilute the one thing a reviewer reads it for."""
        self._with_annexure(wired)
        section_id = wired["cam"]["sections"][0]["id"]
        # breaks the contract (no total row) and introduces no figure at all
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"],
            json={"content": "| Item | FY24 |\n|---|---|\n| Revenue | 100.0 |",
                  "base_version_no": 1})

        r = wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                                 headers=wired["analyst"])
        assert r.status_code == 200, r.text
        # the finding IS on the memo's record...
        assert r.json()["verification"]["findings"][0]["structure_violations"]
        # ...and NOT in the annexure
        gaps = self._annexure(wired)
        assert gaps["content"] == GENERATED_ANNEXURE

    def test_the_trail_says_whether_the_annexure_was_amended(self, wired, captured_audit):
        self._with_annexure(wired)
        section_id = wired["cam"]["sections"][0]["id"]
        wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{section_id}",
            headers=wired["analyst"], json={"content": TOTAL_RIGHT, "base_version_no": 1})
        wired["client"].post(f"/api/cams/{wired['cam']['id']}/finalise",
                             headers=wired["analyst"])
        final = [e for e in captured_audit if e["action"] == "cam.finalised"]
        assert final[0]["detail"]["annexure_amended"] is True

    def test_the_amendment_source_is_neither_a_person_nor_the_model(self):
        """It must be DISTINCT from every source that existed before it.

        `manual` would put it in the sweep's own scope and have it verify its own
        output. `generated` would claim the pipeline drafted it — the history
        drawer would print "Drafted by the model" over text no model wrote, and
        the lifecycle roll-up would count it as machine drafting.

        The four are spelled out rather than read from a constant, so re-pointing
        AMENDMENT_SOURCE at one of them fails here instead of quietly agreeing
        with itself.
        """
        from cam.services.output import lifecycle
        assert V.AMENDMENT_SOURCE not in ("generated", "manual", "chat_suggestion",
                                          "regeneration")
        assert V.AMENDMENT_SOURCE not in V.UNVERIFIED_SOURCES
        assert V.AMENDMENT_SOURCE not in lifecycle.HUMAN_SOURCES
        # ...but the roll-up must still count it: a source absent from SOURCES is
        # counted in `versions_total` and dropped from the per-source breakdown,
        # so the two silently stop adding up
        assert V.AMENDMENT_SOURCE in lifecycle.SOURCES

    def test_the_annexure_is_still_never_editable_by_a_person(self, wired):
        """The platform writing it is not a human edit, and the refusal that says
        so must not have been loosened to make room for this."""
        gaps_id = self._with_annexure(wired)
        r = wired["client"].put(
            f"/api/cams/{wired['cam']['id']}/sections/{gaps_id}",
            headers=wired["analyst"], json={"content": "rewritten", "base_version_no": 1})
        assert r.status_code == 422, r.text
        assert "never editable" in r.json()["error"]["message"]


# --------------------------------------------- what is deliberately not covered
class TestTheBoundary:
    def test_typing_is_not_checked_ON_EVERY_KEYSTROKE_and_that_is_deliberate(self):
        """Autosave fires 1.2 seconds after typing stops; a gateway hop per save
        would be absurd. Hand-typed text is covered at SIGN-OFF instead — once,
        over the whole memo, at the moment the text is final. See
        TestTheSignOffSweep."""
        import pathlib
        src = (pathlib.Path(__file__).resolve().parents[1] / "src" / "cam" / "services"
               / "output" / "main.py").read_text()
        edit = src[src.index("def edit_section("):src.index("def restore_version(")]
        assert "verify_revision" not in edit
        # ...and the reason is written down where someone would look for it
        assert "1.2" in (pathlib.Path(__file__).resolve().parents[1] / "src" / "cam"
                         / "services" / "output" / "verify.py").read_text()
