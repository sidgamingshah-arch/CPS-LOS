"""Which consolidation basis a rating is computed on.

The rule: **consolidated when both columns are available, otherwise whichever
one is.** Before this, the basis the model declared was a hard gate and a
mismatch was rejected -- so a borrower whose statements only came standalone
could not be rated at all.

Changing that surfaced a latent bug worth its own tests. Every figure was read
by taking the latest `period_end` and then all lines for it. With both a
standalone and a consolidated column for the same period end, that reads both:
the values dictionary keeps whichever row comes last, so the rating is computed
from a mixture of the two columns with nothing on screen to say so. The basis
therefore has to be resolved BEFORE the period is picked, and the tests below
build a genuinely two-column submission to prove it is.
"""
import copy
import os
import sys
import unittest

from tests.helpers import ROOT, corp_config, seed_users

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import acme_case as fx

from api import db, repo, service
from financials.contract import Basis, parse_submission
from financials.gates import GateContext, Severity, run_gates
from seed_db import seed

NOW = "2026-09-09T09:00:00Z"


def with_both_bases(standalone_ebitda=1111.0):
    """The reference proposal plus a standalone column for the same period.

    Same period_end, a different EBITDA, so a rating computed from the wrong
    column is visibly different rather than coincidentally equal.
    """
    raw = copy.deepcopy(fx.EXTRACTED_PROPOSAL)
    standalone = copy.deepcopy(raw["periods"][0])
    standalone["basis"] = "standalone"
    for line in standalone["lines"]:
        if line["account_code"] == "EBITDA":
            line["value"] = standalone_ebitda
    raw["periods"].append(standalone)
    return raw


class SelectingTheBasis(unittest.TestCase):
    def test_consolidated_wins_when_both_are_present(self):
        submission = parse_submission(with_both_bases())
        self.assertEqual([b.value for b in submission.bases],
                         ["consolidated", "standalone"])
        self.assertIs(submission.select_basis(), Basis.CONSOLIDATED)

    def test_the_only_basis_available_is_taken(self):
        for basis in ("standalone", "consolidated"):
            raw = copy.deepcopy(fx.EXTRACTED_PROPOSAL)
            raw["periods"][0]["basis"] = basis
            submission = parse_submission(raw)
            self.assertEqual(submission.select_basis().value, basis)

    def test_the_latest_period_is_resolved_within_the_chosen_basis(self):
        submission = parse_submission(with_both_bases())
        chosen = submission.select_basis()
        latest = submission.latest_on(chosen)
        self.assertIsNotNone(latest)
        self.assertIs(latest.basis, chosen)

    def test_periods_on_the_discarded_basis_are_identifiable(self):
        submission = parse_submission(with_both_bases())
        self.assertEqual(len(submission.periods_on(Basis.STANDALONE)), 1)
        self.assertEqual(len(submission.periods_on(Basis.CONSOLIDATED)), 1)


class TheGateReportsRatherThanRefuses(unittest.TestCase):
    def gates(self, raw, expected="consolidated"):
        return run_gates(GateContext(
            submission=parse_submission(raw), case_entity=fx.CASE["entity"],
            required_accounts=set(), expected_basis=expected,
            known_source_refs={ref for _, _, ref, _ in fx.PAGES},
            assessment_date=fx.CASE["assessment_date"]))

    def basis_findings(self, raw, expected="consolidated"):
        return [f for f in self.gates(raw, expected) if f.gate == "7_basis"]

    def test_a_standalone_only_submission_is_never_rejected(self):
        raw = copy.deepcopy(fx.EXTRACTED_PROPOSAL)
        raw["periods"][0]["basis"] = "standalone"
        self.assertEqual(
            [f for f in self.basis_findings(raw) if f.severity is Severity.REJECT],
            [])

    def test_both_columns_present_says_which_was_taken(self):
        findings = self.basis_findings(with_both_bases())
        self.assertTrue(findings)
        self.assertTrue(any("consolidated was taken" in f.message
                            for f in findings), [f.message for f in findings])

    def test_the_discarded_periods_are_named_so_a_figure_does_not_just_vanish(self):
        findings = self.basis_findings(with_both_bases())
        self.assertTrue(any("not used" in f.message for f in findings),
                        [f.message for f in findings])

    def test_a_model_declaring_the_unavailable_basis_is_flagged(self):
        raw = copy.deepcopy(fx.EXTRACTED_PROPOSAL)
        raw["periods"][0]["basis"] = "standalone"
        findings = self.basis_findings(raw, expected="consolidated")
        self.assertTrue(any("declares consolidated" in f.message
                            for f in findings), [f.message for f in findings])

    def test_nothing_is_flagged_when_the_only_basis_is_the_declared_one(self):
        self.assertEqual(self.basis_findings(fx.EXTRACTED_PROPOSAL), [])

    def test_a_model_with_no_declared_basis_still_reports_the_choice(self):
        findings = self.basis_findings(with_both_bases(), expected=None)
        self.assertTrue(any("consolidated was taken" in f.message
                            for f in findings))


class FiguresAreReadFromOneColumnOnly(unittest.TestCase):
    """The latent bug. A rating computed from a mixture of the two columns is
    both wrong and invisible, so these assert on a real persisted submission
    rather than on the parser."""

    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id = seed(self.conn)
        seed_users(self.conn)
        self.submission_id = repo.current_submission(
            self.conn, self.case_id)["id"]
        # Add a standalone row for the same period and account, with a value
        # that would change the rating if it were read.
        db.insert(self.conn, "financial_line", {
            "submission_id": self.submission_id, "case_id": self.case_id,
            "account_code": "EBITDA", "period_start": "2024-04-01",
            "period_end": "2025-03-31", "period_type": "annual",
            "basis": "standalone", "audit_status": "audited",
            "canonical_value": 999, "canonical_currency": "INR",
            "declared_scale": 100000.0, "declaration_kind": "header_citation",
            "source_ref_id": "SR-0058",
        })

    def test_the_basis_resolves_to_consolidated(self):
        self.assertEqual(
            repo.basis_for(self.conn, self.case_id, self.submission_id),
            "consolidated")

    def test_confirmed_values_ignores_the_discarded_column(self):
        values = repo.confirmed_values(
            self.conn, self.case_id, self.submission_id, "2025-03-31",
            "consolidated")
        self.assertNotEqual(values["EBITDA"], 999)
        self.assertEqual(values["EBITDA"], 62400000000)

    def test_confirmed_values_can_be_asked_for_the_other_column(self):
        values = repo.confirmed_values(
            self.conn, self.case_id, self.submission_id, "2025-03-31",
            "standalone")
        self.assertEqual(values["EBITDA"], 999)

    def test_the_rule_variables_handed_to_the_engine_use_one_column(self):
        variables = service.rule_variables(self.conn, self.case_id)
        self.assertEqual(variables["ebitda"], 62400000000)

    def test_the_numeric_answers_use_one_column(self):
        config = corp_config()
        _answers, derivations = service.numeric_answers(
            self.conn, self.case_id, config)
        operands = derivations["DEBT_EBITDA"]["operands"]
        self.assertEqual(operands["EBITDA"], 62400000000)

    def test_the_rating_is_unchanged_by_the_extra_column(self):
        """The strongest form: adding a standalone column must not move the
        rating at all, because it is not the column being scored."""
        from rating_engine import compute
        config, _ = service.frozen(self.conn, self.case_id)
        inputs, _ = service.build_inputs(self.conn, self.case_id, config)
        with_extra = compute(config, inputs)

        clean = db.open_db(":memory:")
        clean_case = seed(clean)
        clean_config, _ = service.frozen(clean, clean_case)
        clean_inputs, _ = service.build_inputs(clean, clean_case, clean_config)
        baseline = compute(clean_config, clean_inputs)

        self.assertEqual(with_extra.base_score, baseline.base_score)
        self.assertEqual(with_extra.final_grade, baseline.final_grade)


class TheExplanationSaysWhichColumnWasUsed(unittest.TestCase):
    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id = seed(self.conn)
        seed_users(self.conn)
        submission_id = repo.current_submission(self.conn, self.case_id)["id"]
        db.insert(self.conn, "financial_line", {
            "submission_id": submission_id, "case_id": self.case_id,
            "account_code": "EBITDA", "period_start": "2024-04-01",
            "period_end": "2025-03-31", "period_type": "annual",
            "basis": "standalone", "audit_status": "audited",
            "canonical_value": 999, "canonical_currency": "INR",
            "declared_scale": 100000.0, "declaration_kind": "header_citation",
            "source_ref_id": "SR-0058",
        })
        for code, option in [("GOVERNANCE", "C"), ("COMPETITIVE_POSITION", "B"),
                             ("ADVERSE_DEVELOPMENTS", "A"),
                             ("MANAGEMENT_EXPERIENCE", "B"),
                             ("CUSTOMER_CONCENTRATION", "B"),
                             ("ACCOUNT_CONDUCT", "B")]:
            service.record_decision(self.conn, self.case_id, code, "modify",
                                    option, "analyst.sshah", "", NOW)
        service.publish(self.conn, self.case_id, "head.b", NOW)
        from api import explain_service
        self.document = explain_service.read(
            self.conn, self.case_id)["document"]

    def test_it_names_the_basis_scored_on(self):
        financials = self.document["financials"]
        self.assertEqual(financials["basis_scored_on"], "consolidated")
        self.assertEqual(financials["bases_available"],
                         ["consolidated", "standalone"])
        self.assertTrue(financials["basis_was_a_choice"])

    def test_the_discarded_row_is_kept_and_marked_rather_than_dropped(self):
        """An auditor should be able to see that the other column existed and
        was not used."""
        rows = [a for a in self.document["financials"]["accounts"]
                if a["account_code"] == "EBITDA"]
        self.assertEqual(len(rows), 2)
        used = [a for a in rows if a["used_in_scoring"]]
        unused = [a for a in rows if not a["used_in_scoring"]]
        self.assertEqual(len(used), 1)
        self.assertEqual(len(unused), 1)
        self.assertEqual(used[0]["basis"], "consolidated")
        self.assertEqual(unused[0]["basis"], "standalone")

    def test_the_period_end_comes_from_the_scored_basis(self):
        self.assertEqual(self.document["financials"]["period_end"],
                         "2025-03-31")


if __name__ == "__main__":
    unittest.main()
