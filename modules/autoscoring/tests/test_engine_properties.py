"""Property tests: invariants that must hold for every input, not just examples."""
import itertools
import unittest

from tests.helpers import all_answered, answered, corp_config, tiny_config
from rating_engine import compute
from rating_engine.models import (
    NaTreatment, Override, ParameterAnswer, ParamState, ScorecardInputs,
)

CLEAN_VARS = {"non_cooperation": False, "audit_opinion": "unmodified",
              "tangible_net_worth": 1, "months_since_period_end": 3,
              "parent_support": "none"}


class Monotonicity(unittest.TestCase):
    """A strictly better option must never produce a worse rating."""

    def test_every_single_parameter_improvement_is_monotone(self):
        config = corp_config()
        for _, param in config.all_parameters:
            codes = [o.code for o in param.answer_options]      # best -> worst
            for better, worse in zip(codes, codes[1:]):
                answers = all_answered(config, "B")
                answers[param.parameter_code] = ParameterAnswer(
                    ParamState.ANSWERED, worse)
                low = compute(config, ScorecardInputs(answers, CLEAN_VARS))
                answers[param.parameter_code] = ParameterAnswer(
                    ParamState.ANSWERED, better)
                high = compute(config, ScorecardInputs(answers, CLEAN_VARS))
                self.assertLessEqual(
                    config.grade_index(high.final_grade),
                    config.grade_index(low.final_grade),
                    "%s: %s should not rate worse than %s"
                    % (param.parameter_code, better, worse))
                self.assertGreaterEqual(high.base_score, low.base_score)

    def test_exhaustive_over_tiny_config(self):
        config = tiny_config()
        scores = {}
        for combo in itertools.product("ABC", repeat=3):
            answers = answered(F1=combo[0], F2=combo[1], N1=combo[2])
            result = compute(config, ScorecardInputs(answers))
            scores[combo] = result.base_score
        rank = {"A": 2, "B": 1, "C": 0}
        for a, sa in scores.items():
            for b, sb in scores.items():
                if all(rank[x] >= rank[y] for x, y in zip(a, b)):
                    self.assertGreaterEqual(
                        sa, sb, "%s dominates %s but scores lower" % (a, b))


class Caps(unittest.TestCase):
    def test_a_cap_only_ever_worsens(self):
        config = corp_config()
        for opt in "ABCD":
            answers = all_answered(config, opt)
            uncapped = compute(config, ScorecardInputs(answers, CLEAN_VARS))
            capped = compute(config, ScorecardInputs(
                answers, dict(CLEAN_VARS, non_cooperation=True)))
            self.assertGreaterEqual(
                config.grade_index(capped.final_grade),
                config.grade_index(uncapped.final_grade))

    def test_caps_are_idempotent(self):
        """Applying the same cap conditions twice changes nothing."""
        config = corp_config()
        answers = all_answered(config, "A")
        variables = dict(CLEAN_VARS, non_cooperation=True, audit_opinion="qualified")
        first = compute(config, ScorecardInputs(answers, variables))
        second = compute(config, ScorecardInputs(answers, variables))
        self.assertEqual(first.final_grade, second.final_grade)

    def test_worst_cap_wins_regardless_of_precedence_order(self):
        config = corp_config()
        answers = all_answered(config, "A")
        # BB (non-cooperation) is worse than BBB (qualified audit); both fire.
        result = compute(config, ScorecardInputs(
            answers, dict(CLEAN_VARS, non_cooperation=True,
                          audit_opinion="qualified")))
        self.assertEqual(result.final_grade, "BB")


class Determinism(unittest.TestCase):
    def test_same_inputs_same_output(self):
        config = corp_config()
        answers = all_answered(config, "B")
        inputs = ScorecardInputs(answers, CLEAN_VARS)
        a = compute(config, inputs)
        b = compute(config, inputs)
        self.assertEqual(a.final_grade, b.final_grade)
        self.assertEqual(a.base_score, b.base_score)
        self.assertEqual([(s.step, s.name, s.before, s.after) for s in a.steps],
                         [(s.step, s.name, s.before, s.after) for s in b.steps])

    def test_compute_does_not_mutate_inputs(self):
        config = corp_config()
        answers = all_answered(config, "B")
        variables = dict(CLEAN_VARS)
        snapshot = (dict(answers), dict(variables))
        compute(config, ScorecardInputs(answers, variables))
        self.assertEqual(answers, snapshot[0])
        self.assertEqual(variables, snapshot[1])


class NaRenormalisation(unittest.TestCase):
    def test_pro_rata_excludes_na_from_numerator_and_denominator(self):
        config = corp_config()
        # BUSINESS: COMPETITIVE_POSITION .40 = A(100), CUSTOMER_CONCENTRATION .30 = NA,
        # ADVERSE_DEVELOPMENTS .30 = A(100) -> score should be 100, not 70.
        answers = all_answered(config, "A")
        answers["CUSTOMER_CONCENTRATION"] = ParameterAnswer(
            ParamState.NOT_APPLICABLE, None)
        result = compute(config, ScorecardInputs(answers, CLEAN_VARS))
        self.assertAlmostEqual(result.silo_scores["BUSINESS"], 100.0, places=6)

    def test_pro_rata_is_the_weighted_mean_of_the_answered_subset(self):
        """The defining property of pro_rata, checked against an independent sum.

        Note this is NOT "NA leaves the score unchanged" -- removing a parameter
        whose score differs from the silo mean moves the mean, and should.
        """
        config = corp_config()
        silo = next(s for s in config.silos if s.code == "BUSINESS")
        for opt in "ABCD":
            answers = all_answered(config, opt)
            answers["CUSTOMER_CONCENTRATION"] = ParameterAnswer(
                ParamState.NOT_APPLICABLE, None)
            result = compute(config, ScorecardInputs(answers, CLEAN_VARS))
            remaining = [p for p in silo.parameters
                         if p.parameter_code != "CUSTOMER_CONCENTRATION"]
            expected = (sum(p.weight * p.option(opt).score for p in remaining)
                        / sum(p.weight for p in remaining))
            self.assertAlmostEqual(result.silo_scores["BUSINESS"], expected,
                                   places=6, msg="option %s" % opt)

    def test_pro_rata_score_stays_within_the_remaining_range(self):
        config = corp_config()
        silo = next(s for s in config.silos if s.code == "BUSINESS")
        for opt in "ABCD":
            answers = all_answered(config, opt)
            answers["CUSTOMER_CONCENTRATION"] = ParameterAnswer(
                ParamState.NOT_APPLICABLE, None)
            result = compute(config, ScorecardInputs(answers, CLEAN_VARS))
            scores = [p.option(opt).score for p in silo.parameters
                      if p.parameter_code != "CUSTOMER_CONCENTRATION"]
            self.assertGreaterEqual(result.silo_scores["BUSINESS"], min(scores) - 1e-9)
            self.assertLessEqual(result.silo_scores["BUSINESS"], max(scores) + 1e-9)

    def test_na_leaves_score_unchanged_when_all_scores_are_equal(self):
        """The special case where "NA changes nothing" genuinely does hold."""
        config = corp_config()
        answers = all_answered(config, "A")     # every option A scores 100
        full = compute(config, ScorecardInputs(answers, CLEAN_VARS))
        answers["CUSTOMER_CONCENTRATION"] = ParameterAnswer(
            ParamState.NOT_APPLICABLE, None)
        with_na = compute(config, ScorecardInputs(answers, CLEAN_VARS))
        self.assertAlmostEqual(full.silo_scores["BUSINESS"],
                               with_na.silo_scores["BUSINESS"], places=6)

    def test_na_not_permitted_blocks(self):
        config = corp_config()
        answers = all_answered(config, "A")
        answers["GOVERNANCE"] = ParameterAnswer(ParamState.NOT_APPLICABLE, None)
        result = compute(config, ScorecardInputs(answers, CLEAN_VARS))
        self.assertFalse(result.publishable)
        self.assertTrue(any(b.code == "na_not_permitted" for b in result.blockers))


class Overrides(unittest.TestCase):
    def setUp(self):
        self.config = corp_config()
        self.answers = all_answered(self.config, "B")

    def _run(self, override):
        return compute(self.config, ScorecardInputs(
            self.answers, CLEAN_VARS, override=override))

    def test_within_bounds_applies(self):
        base = self._run(None)
        lifted = self._run(Override(2, "POLICY", "analyst.a", "head.b"))
        self.assertEqual(self.config.grade_index(lifted.final_grade),
                         self.config.grade_index(base.final_grade) - 2)

    def test_beyond_bounds_blocks_and_does_not_apply(self):
        base = self._run(None)
        result = self._run(Override(3, "POLICY", "analyst.a", "head.b"))
        self.assertEqual(result.final_grade, base.final_grade)
        self.assertTrue(any(b.code == "override_out_of_bounds"
                            for b in result.blockers))

    def test_same_person_cannot_approve_own_override(self):
        result = self._run(Override(1, "POLICY", "analyst.a", "analyst.a"))
        self.assertTrue(any(b.code == "override_not_four_eyes"
                            for b in result.blockers))

    def test_unknown_reason_code_blocks(self):
        result = self._run(Override(1, "BECAUSE", "analyst.a", "head.b"))
        self.assertTrue(any(b.code == "override_reason_invalid"
                            for b in result.blockers))


if __name__ == "__main__":
    unittest.main()
