"""Ingest gates, including the scale error the whole contract exists to stop."""
import copy
import unittest

from tests.helpers import ROOT
from financials.contract import ContractError, parse_submission
from financials.gates import GateContext, Severity, run_gates
import sys, os
sys.path.insert(0, os.path.join(ROOT, "fixtures"))
import acme_case as fx


CASE_REFS = {ref for _, _, ref, _ in fx.PAGES}
REQUIRED = {"TOTAL_LIABILITIES", "TANGIBLE_NET_WORTH", "TOTAL_DEBT", "EBITDA",
            "CURRENT_ASSETS", "CURRENT_LIABILITIES", "EBIT", "INTEREST_EXPENSE",
            "TOTAL_EQUITY", "REVENUE"}


def proposal(**period_over):
    raw = copy.deepcopy(fx.EXTRACTED_PROPOSAL)
    raw["periods"][0].update(period_over)
    return raw


def gates(raw, **ctx_over):
    submission = parse_submission(raw)
    ctx = GateContext(submission=submission, case_entity=fx.CASE["entity"],
                      required_accounts=REQUIRED, expected_basis="consolidated",
                      known_source_refs=CASE_REFS,
                      assessment_date=fx.CASE["assessment_date"])
    for key, value in ctx_over.items():
        setattr(ctx, key, value)
    return run_gates(ctx)


def codes(findings, severity=None):
    return [f.gate for f in findings
            if severity is None or f.severity is severity]


class ContractParsing(unittest.TestCase):
    def test_the_reference_proposal_parses(self):
        submission = parse_submission(fx.EXTRACTED_PROPOSAL)
        self.assertEqual(submission.latest.period_end, "2025-03-31")
        self.assertEqual(submission.latest.months, 12)

    def test_missing_declaration_source_is_refused(self):
        raw = proposal()
        del raw["periods"][0]["declaration_source"]
        with self.assertRaises(ContractError) as ctx:
            parse_submission(raw)
        self.assertTrue(any("never inferred" in p for p in ctx.exception.problems))

    def test_missing_scale_is_refused(self):
        raw = proposal()
        del raw["periods"][0]["scale"]
        with self.assertRaises(ContractError) as ctx:
            parse_submission(raw)
        self.assertTrue(any("scale" in p for p in ctx.exception.problems))

    def test_line_with_neither_value_nor_reason_is_refused(self):
        raw = proposal()
        raw["periods"][0]["lines"].append({"account_code": "DEPRECIATION"})
        with self.assertRaises(ContractError) as ctx:
            parse_submission(raw)
        self.assertTrue(any("is not zero" in p for p in ctx.exception.problems))

    def test_line_with_both_value_and_reason_is_refused(self):
        raw = proposal()
        raw["periods"][0]["lines"].append(
            {"account_code": "DEPRECIATION", "value": 0,
             "not_reported_reason": "absent"})
        with self.assertRaises(ContractError) as ctx:
            parse_submission(raw)
        self.assertTrue(any("both" in p for p in ctx.exception.problems))

    def test_header_citation_without_a_page_is_refused(self):
        raw = proposal(declaration_source={"kind": "header_citation"})
        with self.assertRaises(ContractError):
            parse_submission(raw)

    def test_analyst_confirmation_is_an_accepted_declaration_path(self):
        raw = proposal(declaration_source={
            "kind": "analyst_confirmed", "confirmed_by": "analyst.sshah"})
        submission = parse_submission(raw)
        self.assertEqual(submission.latest.declaration_source.confirmed_by,
                         "analyst.sshah")


class Gates(unittest.TestCase):
    def test_the_reference_proposal_passes_every_gate(self):
        self.assertEqual(gates(fx.EXTRACTED_PROPOSAL), [])

    def test_unknown_account_code_is_rejected(self):
        raw = proposal()
        raw["periods"][0]["lines"].append(
            {"account_code": "GOODWILL_ISH", "value": 1, "source_ref_id": "SR-0059"})
        findings = gates(raw)
        self.assertIn("1_account_codes", codes(findings, Severity.REJECT))

    def test_figure_without_a_page_anchor_is_rejected(self):
        raw = proposal()
        raw["periods"][0]["lines"][0]["source_ref_id"] = None
        findings = gates(raw)
        self.assertIn("1a_page_anchor", codes(findings, Severity.REJECT))

    def test_anchor_pointing_outside_the_case_is_rejected(self):
        raw = proposal()
        raw["periods"][0]["lines"][0]["source_ref_id"] = "SR-9999"
        findings = gates(raw)
        self.assertIn("1a_page_anchor", codes(findings, Severity.REJECT))

    def test_wrong_entity_is_rejected(self):
        raw = proposal()
        raw["entity_ref"] = {"reg_no": "U99999XX0000XXX000000",
                             "legal_name": "Someone Else Limited"}
        findings = gates(raw)
        self.assertIn("3_entity", codes(findings, Severity.REJECT))

    def test_balance_sheet_that_does_not_balance_is_rejected(self):
        raw = proposal()
        for line in raw["periods"][0]["lines"]:
            if line["account_code"] == "TOTAL_EQUITY":
                line["value"] = 9999.0
        findings = gates(raw)
        self.assertIn("5_balance_sheet", codes(findings, Severity.REJECT))

    def test_a_standalone_only_submission_is_not_rejected(self):
        """This gate used to reject it, which meant a borrower whose statements
        only came standalone could not be rated at all."""
        findings = gates(proposal(basis="standalone"))
        self.assertNotIn("7_basis", codes(findings, Severity.REJECT))
        self.assertIn("7_basis", codes(findings, Severity.FLAG))

    def test_a_basis_that_differs_from_the_model_is_flagged_with_the_reason(self):
        findings = [f for f in gates(proposal(basis="standalone"))
                    if f.gate == "7_basis"]
        self.assertTrue(any("declares consolidated" in f.message
                            and "standalone was used" in f.message
                            for f in findings), [f.message for f in findings])

    def test_a_matching_basis_is_not_flagged_at_all(self):
        self.assertEqual([f for f in gates(proposal()) if f.gate == "7_basis"],
                         [])

    def test_part_year_declared_as_annual_is_rejected(self):
        """A six-month P&L against a period-end balance sheet distorts every flow."""
        findings = gates(proposal(period_start="2024-10-01"))
        self.assertIn("8_period_duration", codes(findings, Severity.REJECT))

    def test_a_missing_required_account_blocks_parameters_not_the_submission(self):
        raw = proposal()
        raw["periods"][0]["lines"] = [
            l for l in raw["periods"][0]["lines"] if l["account_code"] != "REVENUE"]
        findings = gates(raw)
        self.assertEqual(codes(findings, Severity.REJECT), [])
        self.assertIn("10_coverage", codes(findings, Severity.BLOCK_PARAMETER))

    def test_unaudited_period_is_flagged_not_rejected(self):
        findings = gates(proposal(audit_status="provisional"))
        self.assertEqual(codes(findings, Severity.REJECT), [])
        self.assertIn("12_audit_status", codes(findings, Severity.FLAG))

    def test_stale_period_is_flagged(self):
        findings = gates(proposal(period_start="2022-04-01",
                                  period_end="2023-03-31"))
        self.assertIn("11_staleness", codes(findings, Severity.FLAG))

    def test_period_ending_after_the_assessment_date_is_rejected(self):
        findings = gates(proposal(period_start="2026-10-01",
                                  period_end="2027-09-30"))
        self.assertIn("11_staleness", codes(findings, Severity.REJECT))

    def test_unexpected_sign_is_flagged(self):
        raw = proposal()
        for line in raw["periods"][0]["lines"]:
            if line["account_code"] == "REVENUE":
                line["value"] = -48120.50
        findings = gates(raw)
        self.assertIn("6_signs", codes(findings, Severity.FLAG))

    def test_silently_restated_prior_period_is_flagged(self):
        previous = {"2025-03-31": {"REVENUE": 4812_05_000000 + 500}}
        findings = gates(fx.EXTRACTED_PROPOSAL, previous_confirmed=previous)
        self.assertIn("9_continuity", codes(findings, Severity.FLAG))

    def test_restated_flag_suppresses_the_continuity_finding(self):
        previous = {"2025-03-31": {"REVENUE": 4812_05_000000 + 500}}
        findings = gates(proposal(audit_status="restated"),
                         previous_confirmed=previous)
        self.assertNotIn("9_continuity", codes(findings, Severity.FLAG))


class ScaleError(unittest.TestCase):
    """The 100x error, end to end."""

    def test_a_wrong_declared_scale_changes_every_ratio(self):
        from financials.confirm import confirm_submission, numeric_derivations
        from tests.helpers import corp_config

        config = corp_config()
        params = [p for _, p in config.all_parameters]

        correct = confirm_submission(parse_submission(fx.EXTRACTED_PROPOSAL), "a",
                                     fx.ANALYST_CORRECTIONS)
        wrong = confirm_submission(parse_submission(proposal(scale=1000)), "a",
                                   fx.ANALYST_CORRECTIONS)

        c_vals = correct.values("2025-03-31")
        w_vals = wrong.values("2025-03-31")
        self.assertEqual(c_vals["REVENUE"], w_vals["REVENUE"] * 100)

        # Pure ratios are scale-invariant, which is exactly why a declared-scale
        # error is dangerous: the ratios look fine and the absolute figures do not.
        c_der = numeric_derivations(params, c_vals)
        w_der = numeric_derivations(params, w_vals)
        self.assertEqual(c_der["TOL_TNW"].option_code, w_der["TOL_TNW"].option_code)

        # It is the rule pipeline, reading absolute values, that diverges.
        from financials.confirm import rule_variables_from
        c_rules = rule_variables_from(correct, "2025-03-31", "2026-08-27")
        w_rules = rule_variables_from(wrong, "2025-03-31", "2026-08-27")
        self.assertEqual(c_rules["tangible_net_worth"],
                         w_rules["tangible_net_worth"] * 100)


if __name__ == "__main__":
    unittest.main()
