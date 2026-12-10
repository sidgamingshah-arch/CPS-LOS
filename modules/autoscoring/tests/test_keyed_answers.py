"""An analyst answering a numeric parameter the formula could not compute.

The standing rule is that numeric parameters are engine-answered only: hand-
picking an option would produce a scorecard entry indistinguishable from a
computed band while bypassing the formula, the contract and the override policy.
That argument holds wherever the formula CAN run, and these tests keep it.

Where the formula cannot run -- a figure the statements do not report, a zero
denominator -- it does not hold: blocking publication there means the rest of a
perfectly good scorecard is unpublishable because of one unreported line. So a
keyed answer is permitted for exactly those parameters, and the tests below
assert the four properties that keep it safe rather than merely convenient:

* it is impossible where the formula resolves;
* it requires a reason, and captures the engine's reason too;
* it is a different KIND of answer, never mistakable for a computed band;
* the formula takes the parameter back if the figure later arrives.
"""
import os
import sys
import unittest

from tests.helpers import ROOT, corp_config, seed_users

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import db, explain_service, repo, service
from api.service import ServiceError
from api.view import case_payload
from rating_engine import compute
from seed_db import seed

NOW = "2026-09-09T10:00:00Z"
LATER = "2026-09-09T11:00:00Z"
QUALITATIVE = [("GOVERNANCE", "C"), ("COMPETITIVE_POSITION", "B"),
               ("ADVERSE_DEVELOPMENTS", "A"), ("MANAGEMENT_EXPERIENCE", "B"),
               ("CUSTOMER_CONCENTRATION", "B"), ("ACCOUNT_CONDUCT", "B")]


def supersede_without(conn, case_id, account, submission_id, at=NOW,
                      source_id=None):
    """A confirmed submission in which `account` is simply not reported.

    Written as a real superseding submission rather than by deleting a row,
    because financial_line is append-only and the point is to exercise the path
    a genuine restatement takes.

    `source_id` is which submission's lines to copy. It defaults to the current
    one, but a RESTORE has to copy from a submission that still has the figure --
    copying from the current one, which is the submission the figure was dropped
    from, restores nothing.
    """
    previous = repo.current_submission(conn, case_id)
    lines = repo.financial_lines(conn, case_id, source_id or previous["id"])
    db.insert(conn, "financial_submission", {
        "id": submission_id, "case_id": case_id,
        "document_id": previous["document_id"],
        "extraction_run_id": previous["extraction_run_id"],
        "payload_hash": "hash-" + submission_id,
        "payload_json": previous["payload_json"], "status": "confirmed",
        "validation_report_json": "[]", "confirmed_by": "analyst.sshah",
        "confirmed_at": at, "supersedes_id": previous["id"], "created_at": at,
    })
    for line in lines:
        if account is not None and line["account_code"] == account:
            continue
        row = {key: line[key] for key in line.keys() if key != "id"}
        row["submission_id"] = submission_id
        db.insert(conn, "financial_line", row)


class Base(unittest.TestCase):
    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id = seed(self.conn)
        seed_users(self.conn)
        self.config, _ = service.frozen(self.conn, self.case_id)

    def derivations(self):
        return service.numeric_answers(self.conn, self.case_id, self.config)[1]

    def answers(self):
        return service.build_inputs(self.conn, self.case_id, self.config)[0].answers

    def drop_ebitda(self):
        self.original_submission = repo.current_submission(
            self.conn, self.case_id)["id"]
        supersede_without(self.conn, self.case_id, "EBITDA", "SUB-NO-EBITDA")

    def restore_ebitda(self):
        supersede_without(self.conn, self.case_id, None, "SUB-RESTORED",
                          at=LATER, source_id=self.original_submission)


class OnlyWhereTheFormulaCannotRun(Base):
    def test_a_resolvable_parameter_is_not_keyable(self):
        self.assertFalse(self.derivations()["TOL_TNW"]["keyable"])

    def test_a_resolvable_parameter_still_refuses_a_hand_picked_option(self):
        """The original invariant, untouched."""
        with self.assertRaises(ServiceError) as caught:
            service.record_decision(self.conn, self.case_id, "TOL_TNW",
                                    "modify", "A", "analyst.sshah",
                                    "I disagree with the band", NOW)
        self.assertEqual(caught.exception.code, "engine_answered")
        self.assertIn("the formula resolves", caught.exception.message)

    def test_a_missing_operand_makes_a_parameter_keyable(self):
        self.drop_ebitda()
        derivations = self.derivations()
        self.assertTrue(derivations["DEBT_EBITDA"]["keyable"])
        self.assertEqual(derivations["DEBT_EBITDA"]["outcome"],
                         "missing_operand")
        self.assertIn("EBITDA", derivations["DEBT_EBITDA"]["detail"])

    def test_only_the_affected_parameters_become_keyable(self):
        self.drop_ebitda()
        derivations = self.derivations()
        keyable = sorted(c for c, d in derivations.items() if d["keyable"])
        self.assertEqual(keyable, ["DEBT_EBITDA", "EBITDA_MARGIN"])
        self.assertFalse(derivations["TOL_TNW"]["keyable"])
        self.assertFalse(derivations["CURRENT_RATIO"]["keyable"])

    def test_no_band_is_deliberately_not_keyable(self):
        """It means the value computed fine but the configured bands do not
        cover it -- a config defect to fix, not a gap for a person to paper
        over. Permitting it would recreate the fallback option codes the design
        forbids."""
        self.assertNotIn("no_band", service.KEYABLE_OUTCOMES)


class ItRequiresAReason(Base):
    def setUp(self):
        super().setUp()
        self.drop_ebitda()

    def key(self, option="C", reason="EBITDA not separately disclosed"):
        return service.record_decision(
            self.conn, self.case_id, "DEBT_EBITDA", "modify", option,
            "analyst.sshah", reason, NOW)

    def test_keying_without_a_reason_is_refused(self):
        for blank in ("", "   "):
            with self.assertRaises(ServiceError) as caught:
                self.key(reason=blank)
            self.assertEqual(caught.exception.code, "reason_required")

    def test_the_refusal_names_why_the_formula_could_not_run(self):
        with self.assertRaises(ServiceError) as caught:
            self.key(reason="")
        self.assertIn("EBITDA is not reported", caught.exception.message)

    def test_the_engines_reason_is_captured_alongside_the_analysts(self):
        """Either alone leaves the record unreadable later: the analyst's words
        do not say what the gap was, and the outcome code does not say what was
        done about it."""
        self.key(reason="taken from the MD&A commentary")
        row = repo.current_decisions(self.conn, self.case_id)["DEBT_EBITDA"]
        self.assertEqual(row["keyed_outcome"], "missing_operand")
        self.assertIn("EBITDA", row["keyed_detail"])
        self.assertEqual(row["keyed_reason"], "taken from the MD&A commentary")

    def test_an_ordinary_qualitative_decision_carries_no_keyed_fields(self):
        service.record_decision(self.conn, self.case_id, "GOVERNANCE",
                                "modify", "C", "analyst.sshah", "", NOW)
        row = repo.current_decisions(self.conn, self.case_id)["GOVERNANCE"]
        self.assertIsNone(row["keyed_outcome"])
        self.assertEqual(row["keyed_reason"], "")

    def test_accept_is_refused_because_there_is_nothing_to_accept(self):
        with self.assertRaises(ServiceError) as caught:
            service.record_decision(self.conn, self.case_id, "DEBT_EBITDA",
                                    "accept", "C", "analyst.sshah", "why", NOW)
        self.assertEqual(caught.exception.code, "bad_decision")

    def test_request_info_needs_no_reason_because_it_scores_nothing(self):
        service.record_decision(self.conn, self.case_id, "DEBT_EBITDA",
                                "request_info", None, "analyst.sshah", "", NOW)
        self.assertEqual(self.answers()["DEBT_EBITDA"].state.value,
                         "insufficient_evidence")

    def test_an_option_outside_the_parameter_is_still_refused(self):
        with self.assertRaises(ServiceError) as caught:
            self.key(option="Z")
        self.assertEqual(caught.exception.code, "bad_option")

    def test_a_keyed_answer_is_never_recorded_as_accepting_anything(self):
        """There was no recommendation to agree with. A numeric parameter's
        assessment row still carries the option the formula produced on an
        earlier submission, and the accept/modify derivation matched it -- so
        the audit trail said the analyst accepted a recommendation that did not
        exist."""
        self.key(option="C")
        row = repo.current_decisions(self.conn, self.case_id)["DEBT_EBITDA"]
        self.assertEqual(row["decision"], "modify")

    def test_keying_is_audited_as_a_keyed_decision(self):
        self.key()
        actions = [r["action"] for r in repo.audit(self.conn, self.case_id)]
        self.assertIn("decision.keyed", actions)
        self.assertNotIn("decision.recorded", actions)


class ItIsADifferentKindOfAnswer(Base):
    def setUp(self):
        super().setUp()
        self.drop_ebitda()
        service.record_decision(self.conn, self.case_id, "DEBT_EBITDA",
                                "modify", "C", "analyst.sshah",
                                "EBITDA taken from the MD&A", NOW)

    def test_the_source_is_neither_engine_nor_plain_analyst(self):
        """A keyed entry must not be mistakable for a computed band, and must
        not look like an ordinary qualitative decision either."""
        answer = self.answers()["DEBT_EBITDA"]
        self.assertEqual(answer.source, "analyst_keyed")
        self.assertEqual(answer.option_code, "C")
        self.assertEqual(self.answers()["TOL_TNW"].source, "engine")

    def test_the_derivation_records_that_it_was_keyed(self):
        derivation = self.derivations()["DEBT_EBITDA"]
        self.assertTrue(derivation["keyed"])
        self.assertEqual(derivation["keyed_by"], "analyst.sshah")
        self.assertIn("MD&A", derivation["keyed_reason"])
        # The formula's own outcome is still recorded; keying does not erase it.
        self.assertEqual(derivation["outcome"], "missing_operand")
        self.assertIsNone(derivation["option_code"])

    def test_the_payload_marks_it_and_forces_review(self):
        block = case_payload(self.conn, self.case_id)["assessments"]["DEBT_EBITDA"]
        self.assertTrue(block["keyed"])
        self.assertTrue(block["review_required"])
        self.assertTrue(any("answered by hand" in r
                            for r in block["review_reasons"]))

    def test_the_case_reports_how_much_was_answered_by_hand(self):
        """A rating standing on several of these is a different thing from one
        that computed cleanly, so the count is not left to be inferred from
        twelve parameter blocks."""
        summary = case_payload(self.conn, self.case_id)["keyed_summary"]
        self.assertEqual(summary["keyed"], ["DEBT_EBITDA"])
        self.assertEqual(summary["awaiting_a_keyed_answer"], ["EBITDA_MARGIN"])
        # Weight, not just a count.
        self.assertEqual(summary["keyed_weight"], 0.35)

    def test_an_unanswered_keyable_parameter_is_flagged_for_attention(self):
        block = case_payload(
            self.conn, self.case_id)["assessments"]["EBITDA_MARGIN"]
        self.assertTrue(block["keyable"])
        self.assertFalse(block["keyed"])
        self.assertTrue(any("cannot resolve this" in r
                            for r in block["review_reasons"]))


class TheFormulaTakesItBack(Base):
    """A hand-entered answer outliving the reason it was needed is the failure
    mode this ordering prevents."""

    def setUp(self):
        super().setUp()
        self.drop_ebitda()
        service.record_decision(self.conn, self.case_id, "DEBT_EBITDA",
                                "modify", "A", "analyst.sshah",
                                "EBITDA taken from the MD&A", NOW)

    def test_the_keyed_answer_drives_the_rating_while_the_gap_remains(self):
        self.assertEqual(self.answers()["DEBT_EBITDA"].option_code, "A")

    def test_the_computed_band_wins_once_the_figure_is_reported(self):
        self.restore_ebitda()
        answer = self.answers()["DEBT_EBITDA"]
        self.assertEqual(answer.source, "engine")
        self.assertEqual(answer.option_code, "C",
                         "the formula's band, not the keyed A")

    def test_the_superseded_keyed_answer_is_surfaced_not_silently_dropped(self):
        self.restore_ebitda()
        derivation = self.derivations()["DEBT_EBITDA"]
        self.assertTrue(derivation["keyed_answer_superseded"])
        block = case_payload(
            self.conn, self.case_id)["assessments"]["DEBT_EBITDA"]
        self.assertTrue(block["keyed_answer_superseded"])
        self.assertTrue(any("set aside" in r for r in block["review_reasons"]))

    def test_the_decision_row_survives_for_the_audit_trail(self):
        self.restore_ebitda()
        row = repo.current_decisions(self.conn, self.case_id)["DEBT_EBITDA"]
        self.assertEqual(row["decided_option"], "A")
        self.assertEqual(row["keyed_outcome"], "missing_operand")


class PublicationIsNoLongerBlocked(Base):
    def test_an_unreported_figure_blocks_publication_until_it_is_answered(self):
        self.drop_ebitda()
        for code, option in QUALITATIVE:
            service.record_decision(self.conn, self.case_id, code, "modify",
                                    option, "analyst.sshah", "", NOW)
        problems = service.publish_readiness(self.conn, self.case_id)
        self.assertTrue(problems, "an unanswered gap should still block")

    def test_keying_the_gap_makes_the_case_publishable(self):
        """The point of the change: the rest of a good scorecard should not be
        unpublishable because of one unreported line."""
        self.drop_ebitda()
        for code, option in QUALITATIVE:
            service.record_decision(self.conn, self.case_id, code, "modify",
                                    option, "analyst.sshah", "", NOW)
        for code, option in (("DEBT_EBITDA", "C"), ("EBITDA_MARGIN", "B")):
            service.record_decision(self.conn, self.case_id, code, "modify",
                                    option, "analyst.sshah",
                                    "EBITDA not disclosed; from the MD&A", NOW)
        self.assertEqual(service.publish_readiness(self.conn, self.case_id), [])
        out = service.publish(self.conn, self.case_id, "head.b", NOW)
        self.assertEqual(out["status"], "published")

    def test_the_computed_parameters_are_unaffected_by_the_gap(self):
        """"Run it to the possible extent": everything the formula can still
        resolve is still resolved by the formula."""
        self.drop_ebitda()
        answers = self.answers()
        for code in ("TOL_TNW", "CURRENT_RATIO", "INTEREST_COVER", "ROCE"):
            self.assertEqual(answers[code].source, "engine", code)
            self.assertEqual(answers[code].state.value, "answered", code)

    def test_the_engine_no_longer_blocks_on_the_keyed_parameter(self):
        self.drop_ebitda()
        before = compute(self.config, service.build_inputs(
            self.conn, self.case_id, self.config)[0])
        service.record_decision(self.conn, self.case_id, "DEBT_EBITDA",
                                "modify", "C", "analyst.sshah", "why", NOW)
        after = compute(self.config, service.build_inputs(
            self.conn, self.case_id, self.config)[0])
        blocked_before = [b.detail for b in before.blockers
                          if b.detail == "DEBT_EBITDA"]
        blocked_after = [b.detail for b in after.blockers
                         if b.detail == "DEBT_EBITDA"]
        self.assertTrue(blocked_before)
        self.assertEqual(blocked_after, [])


class TheExplanationRecordsIt(Base):
    def setUp(self):
        super().setUp()
        self.drop_ebitda()
        for code, option in QUALITATIVE:
            service.record_decision(self.conn, self.case_id, code, "modify",
                                    option, "analyst.sshah", "", NOW)
        for code, option in (("DEBT_EBITDA", "C"), ("EBITDA_MARGIN", "B")):
            service.record_decision(self.conn, self.case_id, code, "modify",
                                    option, "analyst.sshah",
                                    "EBITDA not disclosed; from the MD&A", NOW)
        service.publish(self.conn, self.case_id, "head.b", NOW)
        self.document = explain_service.read(
            self.conn, self.case_id)["document"]

    def test_the_document_lists_what_was_answered_by_hand(self):
        by_hand = self.document["answered_by_hand"]
        self.assertEqual(sorted(e["parameter_code"] for e in by_hand),
                         ["DEBT_EBITDA", "EBITDA_MARGIN"])

    def test_each_entry_carries_both_reasons_and_who_keyed_it(self):
        for entry in self.document["answered_by_hand"]:
            self.assertEqual(entry["outcome"], "missing_operand")
            self.assertIn("EBITDA", entry["why_the_formula_could_not_run"])
            self.assertIn("MD&A", entry["reason"])
            self.assertEqual(entry["keyed_by"], "analyst.sshah")
            self.assertIsNotNone(entry["weight"])
            self.assertIsNotNone(entry["score"])

    def test_the_parameter_block_does_not_look_like_a_computed_band(self):
        block = [p for p in self.document["parameters"]
                 if p["parameter_code"] == "DEBT_EBITDA"][0]
        self.assertEqual(block["final"]["source"], "analyst_keyed")
        self.assertEqual(block["analyst_decision"]["keyed_outcome"],
                         "missing_operand")

    def test_a_computed_parameter_is_not_listed_as_answered_by_hand(self):
        codes = [e["parameter_code"] for e in self.document["answered_by_hand"]]
        self.assertNotIn("TOL_TNW", codes)


if __name__ == "__main__":
    unittest.main()
