"""Golden scorecards: hand-computed expected values.

These are the fixtures that catch an accidental engine change. Each expected
number below was computed by hand from the weights in config/models/corp_v1.json,
not by running the engine and recording what it said.
"""
import unittest

from tests.helpers import all_answered, answered, corp_config, tiny_config
from rating_engine import compute
from rating_engine.models import ParameterAnswer, ParamState, ScorecardInputs, Override


class TinyGolden(unittest.TestCase):
    def setUp(self):
        self.config = tiny_config()

    def test_all_best_is_top_grade(self):
        # F silo = (0.5*100 + 0.5*100)/1.0 = 100; N silo = 100
        # base = 0.5*100 + 0.5*100 = 100 -> A
        result = compute(self.config, ScorecardInputs(
            all_answered(self.config, "A")))
        self.assertEqual(result.base_score, 100.0)
        self.assertEqual(result.final_grade, "A")
        self.assertTrue(result.publishable)

    def test_all_worst_is_bottom_grade(self):
        result = compute(self.config, ScorecardInputs(
            all_answered(self.config, "C")))
        self.assertEqual(result.base_score, 0.0)
        self.assertEqual(result.final_grade, "D")

    def test_mixed_weighted_mean(self):
        # F = (0.5*100 + 0.5*0)/1.0 = 50 ; N = 50
        # base = 0.5*50 + 0.5*50 = 50 -> B
        result = compute(self.config, ScorecardInputs(
            answered(F1="A", F2="C", N1="B")))
        self.assertEqual(result.silo_scores["F"], 50.0)
        self.assertEqual(result.silo_scores["N"], 50.0)
        self.assertEqual(result.base_score, 50.0)
        self.assertEqual(result.final_grade, "B")

    def test_group_weights_are_not_equal_when_configured(self):
        cfg = tiny_config(aggregation={"financial_weight": 0.75,
                                       "non_financial_weight": 0.25})
        # F = 100, N = 0 -> base = 0.75*100 = 75 -> B
        result = compute(cfg, ScorecardInputs(answered(F1="A", F2="A", N1="C")))
        self.assertEqual(result.base_score, 75.0)
        self.assertEqual(result.final_grade, "B")

    def test_boundary_is_inclusive_lower(self):
        # score exactly 80 must be grade A, not B
        cfg = tiny_config()
        result = compute(cfg, ScorecardInputs(
            {"F1": ParameterAnswer(ParamState.ANSWERED, "A"),
             "F2": ParameterAnswer(ParamState.ANSWERED, "B"),
             "N1": ParameterAnswer(ParamState.ANSWERED, "A")}))
        # F = 75, N = 100 -> base = 87.5 -> A
        self.assertEqual(result.base_score, 87.5)
        self.assertEqual(result.final_grade, "A")
        self.assertEqual(cfg.grade_for_score(80.0), "A")
        self.assertEqual(cfg.grade_for_score(79.999), "B")


class CorpGolden(unittest.TestCase):
    def setUp(self):
        self.config = corp_config()

    def test_all_option_a_is_aaa(self):
        result = compute(self.config, ScorecardInputs(
            all_answered(self.config, "A"),
            {"non_cooperation": False, "audit_opinion": "unmodified",
             "tangible_net_worth": 1, "months_since_period_end": 3}))
        self.assertEqual(result.base_score, 100.0)
        self.assertEqual(result.final_grade, "AAA")
        self.assertTrue(result.publishable, result.blockers)

    def test_known_mixed_scorecard(self):
        # LEVERAGE  = .40*75 + .35*35 + .25*70 = 30 + 12.25 + 17.5 = 59.75
        # PROFIT    = .45*72 + .30*70 + .25*70 = 32.4 + 21 + 17.5  = 70.90
        # financial = (.45*59.75 + .55*70.90)/1.0                  = 65.8825
        # MGMT      = .35*75 + .35*75 + .30*70 = 26.25+26.25+21     = 73.50
        # BUSINESS  = .40*72 + .30*70 + .30*100 = 28.8+21+30        = 79.80
        # non_fin   = .55*73.50 + .45*79.80                        = 76.335
        # base      = .55*65.8825 + .45*76.335
        #           = 36.235375 + 34.35075                        = 70.586125
        answers = answered(
            TOL_TNW="B", DEBT_EBITDA="C", CURRENT_RATIO="B",
            INTEREST_COVER="B", EBITDA_MARGIN="B", ROCE="B",
            MANAGEMENT_EXPERIENCE="B", GOVERNANCE="B", ACCOUNT_CONDUCT="B",
            COMPETITIVE_POSITION="B", CUSTOMER_CONCENTRATION="B",
            ADVERSE_DEVELOPMENTS="A")
        result = compute(self.config, ScorecardInputs(answers, {
            "non_cooperation": False, "audit_opinion": "unmodified",
            "tangible_net_worth": 1, "months_since_period_end": 3}))
        self.assertAlmostEqual(result.silo_scores["LEVERAGE"], 59.75, places=6)
        self.assertAlmostEqual(result.silo_scores["PROFITABILITY"], 70.90, places=6)
        self.assertAlmostEqual(result.silo_scores["MGMT"], 73.50, places=6)
        self.assertAlmostEqual(result.silo_scores["BUSINESS"], 79.80, places=6)
        self.assertAlmostEqual(result.group_scores["financial"], 65.8825, places=6)
        self.assertAlmostEqual(result.group_scores["non_financial"], 76.335, places=6)
        self.assertAlmostEqual(result.base_score, 70.586125, places=6)
        self.assertEqual(result.base_grade, "BBB")
        self.assertTrue(result.publishable, result.blockers)

    def test_audit_qualification_caps_at_bbb(self):
        result = compute(self.config, ScorecardInputs(
            all_answered(self.config, "A"),
            {"non_cooperation": False, "audit_opinion": "qualified",
             "tangible_net_worth": 1, "months_since_period_end": 3}))
        self.assertEqual(result.base_grade, "AAA")
        self.assertEqual(result.final_grade, "BBB")
        cap_steps = [s for s in result.steps if s.rule_id == "CAP_AUDIT_QUALIFIED"]
        self.assertEqual(len(cap_steps), 1)
        self.assertEqual((cap_steps[0].before, cap_steps[0].after), ("AAA", "BBB"))

    def test_negative_net_worth_knocks_out_to_d(self):
        result = compute(self.config, ScorecardInputs(
            all_answered(self.config, "A"),
            {"non_cooperation": False, "audit_opinion": "unmodified",
             "tangible_net_worth": -1, "months_since_period_end": 3}))
        self.assertEqual(result.final_grade, "D")
        self.assertEqual(result.pd, 1.0)

    def test_stale_financials_cap(self):
        result = compute(self.config, ScorecardInputs(
            all_answered(self.config, "A"),
            {"non_cooperation": False, "audit_opinion": "unmodified",
             "tangible_net_worth": 1, "months_since_period_end": 25}))
        self.assertEqual(result.final_grade, "BBB")

    def test_parent_support_notches_up_one(self):
        answers = all_answered(self.config, "B")
        base = compute(self.config, ScorecardInputs(answers, {
            "non_cooperation": False, "audit_opinion": "unmodified",
            "tangible_net_worth": 1, "months_since_period_end": 3,
            "parent_support": "none"}))
        lifted = compute(self.config, ScorecardInputs(answers, {
            "non_cooperation": False, "audit_opinion": "unmodified",
            "tangible_net_worth": 1, "months_since_period_end": 3,
            "parent_support": "strong"}))
        self.assertEqual(
            self.config.grade_index(lifted.final_grade),
            self.config.grade_index(base.final_grade) - 1)


if __name__ == "__main__":
    unittest.main()
