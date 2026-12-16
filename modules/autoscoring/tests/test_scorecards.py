"""The tree path: scorecards, nodes, multipliers, reuse and the SME model.

Everything here is additive to the two-level group path. The first test is the
one that matters most -- that the shipped corporate model's rating has not
moved -- because a scorecard mechanism that changed an existing rating by a
hundredth would be a worse outcome than not having one.
"""
import copy
import json
import os
import unittest

from tests.helpers import ROOT, raw_config, tiny_config

from config.loader import ConfigError, config_hash, freeze, validate
from financials.accounts import ACCOUNTS
from financials.ratios import RATIOS
from rating_engine import compute
from rating_engine.models import ParameterAnswer, ParamState, ScorecardInputs

ACCOUNT_SET = set(ACCOUNTS)
FORMULAS = set(RATIOS)
SME_PATH = os.path.join(ROOT, "config", "models", "sme_manufacturing_v1.json")


def answered(config, pick=0, tweaks=None):
    """Answer every parameter with the option at `pick` (0 is the best)."""
    out = {}
    for _, param in config.all_parameters:
        opts = param.answer_options
        out[param.parameter_code] = ParameterAnswer(
            ParamState.ANSWERED, opts[min(pick, len(opts) - 1)].code)
    for code, index in (tweaks or {}).items():
        opts = config.parameter(code).answer_options
        out[code] = ParameterAnswer(ParamState.ANSWERED,
                                    opts[min(index, len(opts) - 1)].code)
    return out


class TheGroupPathIsUntouched(unittest.TestCase):
    def test_the_corporate_model_still_freezes_to_the_same_hash(self):
        """The hash is what a case freezes and what the golden snapshot pins."""
        raw = raw_config()
        self.assertEqual(config_hash(raw), "7e593936e468d68c")
        config = freeze(raw, ACCOUNT_SET, FORMULAS)
        self.assertEqual(config.scorecards, ())
        self.assertEqual(config.score_bound, "inclusive")

    def test_a_model_with_no_scorecards_computes_through_the_groups(self):
        config = freeze(raw_config(), ACCOUNT_SET, FORMULAS)
        result = compute(config, ScorecardInputs(answers=answered(config)))
        self.assertEqual(result.scorecard_scores, {})
        self.assertTrue(result.group_scores)
        self.assertEqual(result.base_score, 100.0)


def tree_model(**over):
    """A four-parameter model on the tree path, small enough to check by hand.

    Two silos of two parameters. Silo A scores 100/0 and silo B 100/0, so every
    intermediate value is a round number and an arithmetic slip is visible
    rather than plausible.
    """
    def param(code, weight):
        return {"parameter_code": code, "parameter_name": code,
                "parameter_type": "analyst", "weight": weight,
                "answer_options": [
                    {"code": "A", "description": "best", "score": 100},
                    {"code": "B", "description": "worst", "score": 0}]}

    raw = {
        "model_code": "TREE", "version": 1,
        "rating_scale": {"grades": [
            {"grade": "G1", "min_score": 75}, {"grade": "G2", "min_score": 50},
            {"grade": "G3", "min_score": 25}, {"grade": "G4", "min_score": 0}]},
        "aggregation": {"financial_weight": 0.0,
                        "non_financial_weight": 0.0},
        "silos": [
            {"code": "A", "name": "A", "group": "financial", "weight": 1.0,
             "na_treatment": "pro_rata", "min_answered_weight_pct": 0.0,
             "parameters": [param("A1", 0.5), param("A2", 0.5)]},
            {"code": "B", "name": "B", "group": "non_financial",
             "weight": 1.0, "na_treatment": "pro_rata",
             "min_answered_weight_pct": 0.0,
             "parameters": [param("B1", 0.5), param("B2", 0.5)]},
        ],
        "scorecards": [
            {"code": "MAIN", "root": {"weight": 1.0, "key": "ROOT",
                                      "children": [
                                          {"weight": 0.75, "silo": "A"},
                                          {"weight": 0.25, "silo": "B"}]}},
        ],
        "primary": {"select": "first_applicable", "of": ["MAIN"]},
    }
    raw.update(over)
    return raw


class TheTreeRollsUp(unittest.TestCase):
    def test_a_two_level_tree_weights_its_children(self):
        config = freeze(tree_model(), ACCOUNT_SET)
        # A = 100, B = 0 -> 0.75*100 + 0.25*0
        answers = answered(config, tweaks={"B1": 1, "B2": 1})
        result = compute(config, ScorecardInputs(answers=answers))
        self.assertEqual(result.silo_scores, {"A": 100.0, "B": 0.0})
        self.assertEqual(result.base_score, 75.0)
        self.assertEqual(result.scorecard_scores, {"MAIN": 75.0})

    def test_a_three_level_tree_weights_each_level_in_turn(self):
        """The level the group path could not express: a child that is itself a
        weighted set."""
        raw = tree_model()
        raw["scorecards"] = [{"code": "MAIN", "root": {
            "weight": 1.0, "key": "ROOT", "children": [
                {"weight": 0.5, "key": "MID", "children": [
                    {"weight": 0.5, "silo": "A"},
                    {"weight": 0.5, "silo": "B"}]},
                {"weight": 0.5, "silo": "A"}]}}]
        config = freeze(raw, ACCOUNT_SET)
        answers = answered(config, tweaks={"B1": 1, "B2": 1})
        result = compute(config, ScorecardInputs(answers=answers))
        # MID = (100 + 0)/2 = 50; ROOT = 0.5*50 + 0.5*100 = 75
        self.assertEqual(result.node_scores["MID"], 50.0)
        self.assertEqual(result.base_score, 75.0)

    def test_a_silo_that_scores_nothing_is_dropped_pro_rata(self):
        """Not treated as zero. "Redistribute pro rata" is what the REM asks
        for when future financials are unavailable, and scoring an absent
        component as zero would rate a borrower on data nobody had."""
        config = freeze(tree_model(), ACCOUNT_SET)
        answers = {"A1": ParameterAnswer(ParamState.ANSWERED, "A"),
                   "A2": ParameterAnswer(ParamState.ANSWERED, "A")}
        result = compute(config, ScorecardInputs(answers=answers))
        self.assertIsNone(result.silo_scores["B"])
        self.assertEqual(result.base_score, 100.0)

    def test_silo_and_node_values_are_exposed_to_rules(self):
        config = freeze(tree_model(), ACCOUNT_SET)
        result = compute(config, ScorecardInputs(
            answers=answered(config, tweaks={"B1": 1, "B2": 1})))
        self.assertEqual(result.variables["silo.A.score"], 100.0)
        self.assertEqual(result.variables["silo.A.grade"], "G1")
        self.assertEqual(result.variables["silo.B.notch"], 3)
        self.assertEqual(result.variables["scorecard.MAIN.score"], 75.0)
        self.assertEqual(result.variables["node.ROOT.score"], 75.0)


class Multipliers(unittest.TestCase):
    def model(self, target, *factors):
        raw = tree_model()
        raw["silos"].append({
            "code": "M", "name": "M", "group": "financial", "weight": 1.0,
            "na_treatment": "pro_rata", "min_answered_weight_pct": 0.0,
            "parameters": [
                {"parameter_code": "M%d" % i, "parameter_name": "M%d" % i,
                 "parameter_type": "analyst", "multiplier_target": target,
                 "answer_options": [
                     {"code": "A", "description": "x", "score": f}]}
                for i, f in enumerate(factors)]})
        return raw

    def test_a_multiplier_scales_the_node_it_targets(self):
        config = freeze(self.model("A", 0.5), ACCOUNT_SET)
        result = compute(config, ScorecardInputs(
            answers=answered(config, tweaks={"B1": 1, "B2": 1})))
        # A is 100, halved to 50; ROOT = 0.75*50 + 0.25*0
        self.assertEqual(result.node_scores["A"], 50.0)
        self.assertEqual(result.base_score, 37.5)

    def test_multipliers_on_one_node_compose(self):
        config = freeze(self.model("A", 0.5, 2.0), ACCOUNT_SET)
        result = compute(config, ScorecardInputs(
            answers=answered(config, tweaks={"B1": 1, "B2": 1})))
        self.assertEqual(result.node_scores["A"], 100.0)

    def test_a_multiplier_carries_no_weight_in_its_own_silo(self):
        """Its silo has no scoring parameters at all, so it contributes no
        score and its coverage gate is not applicable rather than failed."""
        raw = self.model("A", 0.5)
        raw["silos"][-1]["min_answered_weight_pct"] = 0.9
        config = freeze(raw, ACCOUNT_SET)
        result = compute(config, ScorecardInputs(
            answers=answered(config, tweaks={"B1": 1, "B2": 1})))
        self.assertIsNone(result.silo_scores["M"])
        self.assertEqual([b.code for b in result.blockers], [])

    def test_an_unanswered_multiplier_blocks_publication(self):
        """There is no neutral default. Treating a missing multiplier as 1.0
        would silently drop a downward adjustment."""
        config = freeze(self.model("A", 0.5), ACCOUNT_SET)
        answers = answered(config, tweaks={"B1": 1, "B2": 1})
        answers.pop("M0")
        result = compute(config, ScorecardInputs(answers=answers))
        self.assertIn("unanswered", [b.code for b in result.blockers])
        self.assertTrue(any("no neutral default" in b.detail
                            for b in result.blockers))

    def test_multiplier_order_is_fixed_by_code_not_by_config_order(self):
        """Multiplication commutes; floating point does not associate. A
        replayed rating that differs in the last decimal is a replay failure."""
        forward = freeze(self.model("A", 0.3, 0.7), ACCOUNT_SET)
        raw = self.model("A", 0.7, 0.3)
        raw["silos"][-1]["parameters"].reverse()
        for i, param in enumerate(raw["silos"][-1]["parameters"]):
            param["parameter_code"] = param["parameter_name"] = "M%d" % i
        reverse = freeze(raw, ACCOUNT_SET)
        answers = {"A1": ParameterAnswer(ParamState.ANSWERED, "A"),
                   "A2": ParameterAnswer(ParamState.ANSWERED, "A"),
                   "M0": ParameterAnswer(ParamState.ANSWERED, "A"),
                   "M1": ParameterAnswer(ParamState.ANSWERED, "A")}
        a = compute(forward, ScorecardInputs(answers=answers))
        b = compute(reverse, ScorecardInputs(answers=answers))
        self.assertEqual(a.node_scores["A"], b.node_scores["A"])

    def test_a_score_above_the_scale_is_clamped_and_the_clamp_is_a_step(self):
        raw = self.model("A", 2.0)
        raw["score_max"] = 100.0
        config = freeze(raw, ACCOUNT_SET)
        result = compute(config, ScorecardInputs(answers=answered(config)))
        self.assertEqual(result.base_score, 100.0)
        self.assertIn("clamped_to_scale", [s.name for s in result.steps])


class ScorecardSelection(unittest.TestCase):
    def model(self, select):
        raw = tree_model()
        raw["scorecards"] = [
            {"code": "ONE", "root": {"weight": 1.0, "silo": "A"}},
            {"code": "TWO", "root": {"weight": 1.0, "silo": "B"},
             "when": {"op": "eq", "var": "two.applies", "value": True}},
        ]
        raw["primary"] = {"select": select, "of": ["ONE", "TWO"]}
        return freeze(raw, ACCOUNT_SET)

    def answers(self, config):
        return answered(config, tweaks={"B1": 1, "B2": 1})   # A=100, B=0

    def test_a_scorecard_whose_condition_is_false_does_not_apply(self):
        """It scores None, not zero. A project scorecard on a borrower with no
        project would otherwise drag the rating down by existing."""
        config = self.model("min")
        result = compute(config, ScorecardInputs(
            answers=self.answers(config),
            rule_variables={"two.applies": False}))
        self.assertIsNone(result.scorecard_scores["TWO"])
        self.assertEqual(result.base_score, 100.0)

    def test_min_takes_the_lower_of_the_scorecards_that_apply(self):
        config = self.model("min")
        result = compute(config, ScorecardInputs(
            answers=self.answers(config),
            rule_variables={"two.applies": True}))
        self.assertEqual(result.base_score, 0.0)

    def test_first_applicable_is_a_precedence_list(self):
        config = self.model("first_applicable")
        result = compute(config, ScorecardInputs(
            answers=self.answers(config),
            rule_variables={"two.applies": True}))
        self.assertEqual(result.base_score, 100.0)

    def test_an_unresolvable_condition_blocks_rather_than_omitting(self):
        """Leaving a scorecard out because its condition could not be
        evaluated would decide the question by omission."""
        config = self.model("min")
        result = compute(config, ScorecardInputs(answers=self.answers(config)))
        self.assertIn("unresolved_scorecard",
                      [b.code for b in result.blockers])

    def test_a_blend_may_read_a_scorecard_computed_before_it(self):
        raw = tree_model()
        raw["scorecards"] = [
            {"code": "ONE", "root": {"weight": 1.0, "silo": "A"}},
            {"code": "TWO", "root": {"weight": 1.0, "silo": "B"}},
            {"code": "BLEND", "root": {"weight": 1.0, "key": "BL", "children": [
                {"weight": 0.75, "scorecard": "ONE"},
                {"weight": 0.25, "scorecard": "TWO"}]}},
        ]
        raw["primary"] = {"select": "first_applicable", "of": ["BLEND"]}
        config = freeze(raw, ACCOUNT_SET)
        result = compute(config, ScorecardInputs(
            answers=answered(config, tweaks={"B1": 1, "B2": 1})))
        self.assertEqual(result.base_score, 75.0)

    def test_a_forward_reference_between_scorecards_is_refused(self):
        raw = tree_model()
        raw["scorecards"] = [
            {"code": "BLEND", "root": {"weight": 1.0, "key": "BL", "children": [
                {"weight": 1.0, "scorecard": "LATER"}]}},
            {"code": "LATER", "root": {"weight": 1.0, "silo": "A"}},
        ]
        raw["primary"] = {"select": "first_applicable", "of": ["BLEND"]}
        found = validate(raw, ACCOUNT_SET)
        self.assertTrue(any("before it is declared" in p for p in found), found)


class Categories(unittest.TestCase):
    def scale(self, bound="inclusive"):
        raw = tree_model()
        raw["score_bound"] = bound
        raw["rating_scale"] = {"grades": [
            {"grade": "G1", "min_score": 75, "category": "Investment"},
            {"grade": "G2", "min_score": 50, "category": "Investment"},
            {"grade": "G3", "min_score": 25, "category": "Sub"},
            {"grade": "G4", "min_score": 0, "category": "Default"}]}
        return raw

    def test_an_exclusive_lower_bound_moves_every_boundary(self):
        """The REM writes min_score_exclusive, and the boundaries are the round
        numbers scores actually land on."""
        inclusive = freeze(self.scale("inclusive"), ACCOUNT_SET)
        exclusive = freeze(self.scale("exclusive"), ACCOUNT_SET)
        self.assertEqual(inclusive.grade_for_score(75), "G1")
        self.assertEqual(exclusive.grade_for_score(75), "G2")
        self.assertEqual(exclusive.grade_for_score(75.01), "G1")
        self.assertEqual(exclusive.grade_for_score(0), "G4")

    def test_a_cap_may_target_a_category(self):
        """"No better than sub-investment" is how a methodology states it, and
        naming the grade at the top of that band would have to be restated
        every time the scale moves."""
        raw = self.scale()
        raw["rule_pipeline"] = [{
            "id": "SUBINV", "type": "cap", "precedence": 1,
            "when": {"op": "eq", "var": "trigger", "value": True},
            "action": {"max_category": "Sub"}}]
        config = freeze(raw, ACCOUNT_SET)
        result = compute(config, ScorecardInputs(
            answers=answered(config), rule_variables={"trigger": True}))
        self.assertEqual(result.base_grade, "G1")
        self.assertEqual(result.final_grade, "G3")

    def test_a_cap_on_a_category_no_grade_carries_blocks(self):
        raw = self.scale()
        raw["rule_pipeline"] = [{
            "id": "NOPE", "type": "cap", "precedence": 1,
            "when": {"op": "eq", "var": "trigger", "value": True},
            "action": {"max_category": "Imaginary"}}]
        config = freeze(raw, ACCOUNT_SET)
        result = compute(config, ScorecardInputs(
            answers=answered(config), rule_variables={"trigger": True}))
        self.assertIn("unknown_category", [b.code for b in result.blockers])

    def test_a_scale_with_no_pd_reports_no_pd(self):
        config = freeze(self.scale(), ACCOUNT_SET)
        result = compute(config, ScorecardInputs(answers=answered(config)))
        self.assertIsNone(result.pd)


class ParameterReuse(unittest.TestCase):
    def model(self):
        raw = tree_model()
        raw["silos"].append({
            "code": "REUSE", "name": "REUSE", "group": "non_financial",
            "weight": 1.0, "na_treatment": "pro_rata",
            "min_answered_weight_pct": 0.0, "parameters": [],
            "parameter_refs": [{"code": "A1", "weight": 0.4},
                               {"code": "B1", "weight": 0.3},
                               {"code": "B2", "weight": 0.3}]})
        raw["scorecards"] = [{"code": "MAIN", "root": {
            "weight": 1.0, "key": "ROOT", "children": [
                {"weight": 0.5, "silo": "A"},
                {"weight": 0.5, "silo": "REUSE"}]}}]
        return freeze(raw, ACCOUNT_SET)

    def test_one_decision_answers_both_slots(self):
        config = self.model()
        answers = {"A1": ParameterAnswer(ParamState.ANSWERED, "A"),
                   "A2": ParameterAnswer(ParamState.ANSWERED, "A"),
                   "B1": ParameterAnswer(ParamState.ANSWERED, "B"),
                   "B2": ParameterAnswer(ParamState.ANSWERED, "B")}
        result = compute(config, ScorecardInputs(answers=answers))
        # REUSE = 0.4*100 + 0.3*0 + 0.3*0 = 40; ROOT = 0.5*100 + 0.5*40
        self.assertEqual(result.silo_scores["REUSE"], 40.0)
        self.assertEqual(result.base_score, 70.0)

    def test_a_reused_parameter_is_listed_once_for_the_analyst(self):
        """all_parameters drives the review queue, the what-if matrix and
        materiality. A parameter listed twice would be asked twice."""
        config = self.model()
        codes = [p.parameter_code for _, p in config.all_parameters]
        self.assertEqual(sorted(codes), ["A1", "A2", "B1", "B2"])
        self.assertEqual(len(list(config.scoring_slots)), 7)

    def test_a_reused_slot_raises_no_second_blocker(self):
        config = self.model()
        result = compute(config, ScorecardInputs(answers={}))
        unanswered = [b.detail for b in result.blockers
                      if b.code == "unanswered"]
        self.assertEqual(sorted(unanswered), ["A1", "A2", "B1", "B2"])

    def test_the_definition_is_what_parameter_returns(self):
        config = self.model()
        self.assertIsNone(config.parameter("A1").referenced_from)
        self.assertEqual(config.parameter("A1").weight, 0.5)

    def test_a_reference_to_a_parameter_nothing_defines_is_refused(self):
        raw = tree_model()
        raw["silos"][0]["parameter_refs"] = [{"code": "NOPE", "weight": 1.0}]
        found = validate(raw, ACCOUNT_SET)
        self.assertTrue(any("which no silo defines" in p for p in found), found)

    def test_a_silo_cannot_reference_what_it_defines(self):
        raw = tree_model()
        raw["silos"][0]["parameter_refs"] = [{"code": "A1", "weight": 1.0}]
        found = validate(raw, ACCOUNT_SET)
        self.assertTrue(any("this same silo also defines" in p for p in found),
                        found)


class TreeValidation(unittest.TestCase):
    def test_a_parameter_no_scorecard_can_reach_is_refused(self):
        raw = tree_model()
        raw["scorecards"] = [{"code": "MAIN",
                              "root": {"weight": 1.0, "silo": "A"}}]
        found = validate(raw, ACCOUNT_SET)
        self.assertTrue(any("contribute nothing" in p for p in found), found)
        self.assertTrue(any("B1" in p for p in found), found)

    def test_a_parameter_reached_only_by_reuse_is_accepted(self):
        """A silo can be in no scorecard and still contribute: the post-project
        view reads the company's industry and management parameters."""
        raw = tree_model()
        raw["silos"].append({
            "code": "BORROWER", "name": "BORROWER", "group": "non_financial",
            "weight": 1.0, "na_treatment": "pro_rata",
            "min_answered_weight_pct": 0.0, "parameters": [],
            "parameter_refs": [{"code": "B1", "weight": 0.5},
                               {"code": "B2", "weight": 0.5}]})
        raw["scorecards"] = [{"code": "MAIN", "root": {
            "weight": 1.0, "key": "R", "children": [
                {"weight": 0.5, "silo": "A"},
                {"weight": 0.5, "silo": "BORROWER"}]}}]
        self.assertEqual(validate(raw, ACCOUNT_SET), [])

    def test_child_weights_must_sum_to_one(self):
        raw = tree_model()
        raw["scorecards"][0]["root"]["children"][0]["weight"] = 0.9
        found = validate(raw, ACCOUNT_SET)
        self.assertTrue(any("child weights sum to" in p for p in found), found)

    def test_a_node_that_is_both_leaf_and_parent_is_refused(self):
        raw = tree_model()
        raw["scorecards"][0]["root"]["children"][0]["children"] = [
            {"weight": 1.0, "silo": "B"}]
        found = validate(raw, ACCOUNT_SET)
        self.assertTrue(any("either a leaf or a parent" in p for p in found),
                        found)

    def test_a_leaf_naming_an_unknown_silo_is_refused(self):
        raw = tree_model()
        raw["scorecards"][0]["root"]["children"][0]["silo"] = "GHOST"
        found = validate(raw, ACCOUNT_SET)
        self.assertTrue(any("not defined by this model" in p for p in found),
                        found)

    def test_a_multiplier_aimed_at_nothing_is_refused(self):
        raw = tree_model()
        raw["silos"][0]["parameters"][0].pop("weight")
        raw["silos"][0]["parameters"][0]["multiplier_target"] = "GHOST"
        raw["silos"][0]["parameters"][1]["weight"] = 1.0
        found = validate(raw, ACCOUNT_SET)
        self.assertTrue(any("neither a node key nor a scorecard code" in p
                            for p in found), found)

    def test_a_multiplier_with_a_weight_is_refused(self):
        raw = tree_model()
        raw["silos"][0]["parameters"][0]["multiplier_target"] = "A"
        found = validate(raw, ACCOUNT_SET)
        self.assertTrue(any("would be silently ignored" in p for p in found),
                        found)

    def test_primary_may_only_name_declared_scorecards(self):
        raw = tree_model()
        raw["primary"] = {"select": "min", "of": ["MAIN", "GHOST"]}
        found = validate(raw, ACCOUNT_SET)
        self.assertTrue(any("not a declared scorecard" in p for p in found),
                        found)

    def test_an_unknown_selection_is_refused(self):
        raw = tree_model()
        raw["primary"] = {"select": "average", "of": ["MAIN"]}
        found = validate(raw, ACCOUNT_SET)
        self.assertTrue(any("select 'average'" in p for p in found), found)


class TheSmeModel(unittest.TestCase):
    """The converted REM, exercised end to end.

    A config that validates proves the shape is legal. These prove the numbers
    move the way the methodology says they do, which is the part a config
    cannot assert about itself.
    """

    @classmethod
    def setUpClass(cls):
        with open(SME_PATH, encoding="utf-8") as handle:
            cls.raw = json.load(handle)
        cls.config = freeze(cls.raw, ACCOUNT_SET, FORMULAS)

    def facts(self, **over):
        base = {"project.under_implementation": False,
                "borrower.has_parent": False,
                "borrower.government_owned": False,
                "account.days_past_due": 0,
                "account.stress_restructuring": False,
                "modifiers.count": 0, "modifiers.cap_triggers": 0,
                "borrower.defaulted": False}
        base.update(over)
        return base

    def rate(self, pick=1, tweaks=None, **facts):
        return compute(self.config, ScorecardInputs(
            answers=answered(self.config, pick, tweaks),
            rule_variables=self.facts(**facts)))

    def test_it_validates(self):
        self.assertEqual(validate(self.raw, ACCOUNT_SET, FORMULAS), [])

    def test_the_shape_the_rem_describes_survived_conversion(self):
        """Counts as SCORED, with the project branch hidden. The file still
        carries all 84 parameters and all 7 scorecards -- see
        TheProjectBranchIsHiddenNotDeleted."""
        self.assertEqual(len(list(self.config.all_parameters)), 69)
        self.assertEqual(len(list(self.config.scoring_slots)), 69)
        self.assertEqual(len(self.config.scorecards), 3)
        multipliers = [p for _, p in self.config.all_parameters
                       if p.is_multiplier]
        self.assertEqual(len(multipliers), 8)
        subs = sum(len(p.sub_parameters)
                   for _, p in self.config.all_parameters)
        self.assertEqual(subs, 160)

    def test_nothing_in_the_scored_model_is_answered_by_a_person_first(self):
        """The methodology owner's decision: everything is AI-scored and a
        human only overrides. An `analyst` parameter would be a person
        answering first, which is the thing that is not allowed."""
        kinds = {p.kind.value for _, p in self.config.all_parameters}
        self.assertEqual(kinds, {"ai_qualitative", "ai_measurement",
                                 "numeric_derived"})
        # `numeric_derived` does not breach the rule: the ENGINE answers it
        # from the confirmed submission, nobody waits on a person, and an
        # override is still available. `analyst` would breach it.
        self.assertNotIn("analyst", kinds)
        for _, param in self.config.all_parameters:
            if param.kind.value == "numeric_derived":
                continue
            self.assertTrue(param.kind.ai_scored, param.parameter_code)

    def test_a_past_ratio_is_computed_by_the_engine(self):
        """Direct reported figures, on the methodology owner's instruction.
        A known formula over known accounts is arithmetic, and arithmetic does
        not belong in a model call."""
        param = self.config.parameter("FR_PAST_TD_TNW")
        self.assertEqual(param.kind.value, "numeric_derived")
        self.assertEqual(param.formula,
                         "ratio.sme_total_debt_to_tangible_net_worth")
        self.assertEqual(tuple(param.required_accounts),
                         ("TOTAL_DEBT", "TANGIBLE_NET_WORTH"))
        self.assertTrue(param.bands)
        self.assertIsNone(param.bands[-1].max_exclusive)
        self.assertIsNone(param.bands[-1].max_inclusive)

    def test_a_measurement_that_no_account_carries_stays_a_measurement(self):
        """Capacity utilisation is not in any chart of accounts, so it remains
        a measurement task and keeps the prose describing it."""
        param = self.config.parameter("BR_CAPACITY_UTIL")
        self.assertEqual(param.kind.value, "ai_measurement")
        self.assertTrue(param.measurement.formula)
        self.assertEqual(tuple(param.required_accounts), ())

    def test_the_measurement_fields_are_not_the_engine_resolved_ones(self):
        """`required_accounts` is demanded of the financial submission by the
        extraction gates, and `basis` means standalone versus consolidated.
        Putting the REM's own account names and time bases in those fields
        would have made every one a hard requirement of the submission and
        turned nine time bases into nine conflicting consolidation bases."""
        for _, param in self.config.all_parameters:
            if param.kind.value == "numeric_derived":
                # These DO demand accounts of the submission -- that is the
                # point of them, and the accounts are the engine's canonical
                # ones, not the REM's prose names.
                from financials.accounts import ACCOUNTS
                for account in param.required_accounts:
                    self.assertIn(account, ACCOUNTS, param.parameter_code)
                continue
            self.assertEqual(tuple(param.required_accounts), (),
                             param.parameter_code)
            self.assertIsNone(param.basis, param.parameter_code)

    def test_option_one_is_the_best_option_on_every_parameter(self):
        """The REM keys options by score and writes some parameters worst
        first. If O1 were the best on one and the worst on the next, an
        escalation list written for one parameter would mean the opposite on
        another."""
        for _, param in self.config.all_parameters:
            scores = [o.score for o in param.answer_options]
            self.assertEqual(scores, sorted(scores, reverse=True),
                             param.parameter_code)

    def test_best_and_worst_answers_reach_the_ends_of_the_scale(self):
        best = self.rate(0)
        worst = self.rate(99)
        self.assertEqual(best.final_grade, "SME1")
        self.assertEqual(worst.final_grade, "SME13")
        self.assertEqual(best.base_score, 10.0)
        self.assertEqual(worst.base_score, 0.0)

    def test_the_financial_component_is_three_levels_deep(self):
        result = self.rate(1)
        self.assertIn("FINANCIAL", result.node_scores)
        for silo in ("FR_PAST", "FR_FUTURE", "FR_FLEX"):
            self.assertIn(silo, result.silo_scores)

    def test_the_rating_comes_from_the_company_scorecard(self):
        result = self.rate(1)
        self.assertEqual(sorted(result.scorecard_scores),
                         ["COMPANY", "GOVERNMENT", "PARENT"])
        chosen = [s.inputs["chosen"] for s in result.steps
                  if s.name == "scorecards_to_base_score"]
        self.assertEqual(chosen, ["COMPANY"])

    def test_a_project_under_implementation_changes_nothing_while_hidden(self):
        """The project branch is hidden, so the facts that used to select a
        project blend now select nothing. Asserted rather than assumed,
        because a fact that silently stopped mattering is exactly what a
        hidden branch could hide."""
        plain = self.rate(1)
        early = self.rate(1, **{"project.under_implementation": True,
                                "project.completion_pct": 0.4})
        late = self.rate(1, **{"project.under_implementation": True,
                               "project.completion_pct": 0.95})
        self.assertEqual(plain.final_grade, early.final_grade)
        self.assertEqual(plain.final_grade, late.final_grade)
        self.assertEqual(plain.base_score, late.base_score)

    def test_ninety_days_past_due_caps_at_default(self):
        result = self.rate(0, **{"account.days_past_due": 120})
        self.assertEqual(result.base_grade, "SME1")
        self.assertEqual(result.final_grade, "SME13")

    def test_a_cap_modifier_holds_it_out_of_the_investment_grades(self):
        result = self.rate(0, **{"modifiers.cap_triggers": 1})
        self.assertEqual(self.config.category_of(result.final_grade),
                         "Sub-Investment")

    def test_modifier_count_notches_down_once_then_twice(self):
        one = self.rate(1, **{"modifiers.count": 2})
        two = self.rate(1, **{"modifiers.count": 3})
        plain = self.rate(1)
        self.assertEqual(
            self.config.grade_index(one.final_grade)
            - self.config.grade_index(plain.final_grade), 1)
        self.assertEqual(
            self.config.grade_index(two.final_grade)
            - self.config.grade_index(plain.final_grade), 2)

    def test_a_support_notch_up_needs_the_parent_to_be_rated(self):
        """The REM requires the parent to be the stronger side. This system
        holds only the borrower's rating, so an unsupplied parent rating leaves
        the notch unfired rather than granted on no evidence."""
        strong = {p.parameter_code: 0 for _, p in self.config.all_parameters
                  if p.parameter_code.startswith("PN_")}
        silent = self.rate(1, strong, **{"borrower.has_parent": True})
        better = self.rate(1, strong, **{"borrower.has_parent": True,
                                         "parent.notch": 1})
        worse = self.rate(1, strong, **{"borrower.has_parent": True,
                                        "parent.notch": 11})
        self.assertEqual(silent.final_grade, worse.final_grade)
        self.assertEqual(
            self.config.grade_index(silent.final_grade)
            - self.config.grade_index(better.final_grade), 1)
        self.assertIn("notch_unresolved", [s.name for s in silent.steps])

    def test_the_support_scorecards_are_never_the_rating(self):
        """Support adjusts a rating. A support scorecard scores 0-4 and cannot
        be a rating on a 0-10 scale, so it is absent from primary.of."""
        self.assertNotIn("PARENT", self.raw["primary"]["of"])
        self.assertNotIn("GOVERNMENT", self.raw["primary"]["of"])

    def test_no_grade_carries_an_invented_pd(self):
        self.assertIsNone(self.rate(1).pd)
        self.assertTrue(all(g.pd is None for g in self.config.scale))

    def test_every_multiplier_target_resolves_to_something_computed(self):
        # With a project, so the post-project nodes are computed too.
        result = self.rate(1, **{"project.under_implementation": True,
                                 "project.completion_pct": 0.5})
        addressable = (set(result.node_scores)
                       | set(result.scorecard_scores))
        for _, param in self.config.all_parameters:
            if param.is_multiplier:
                self.assertIn(param.multiplier_target, addressable,
                              param.parameter_code)

    def test_the_assumptions_are_recorded_in_the_file(self):
        """Eight choices the source did not make. A converted model that did
        not carry them would read as a faithful transcription."""
        self.assertGreaterEqual(len(self.raw["_assumptions"]), 8)
        joined = " ".join(self.raw["_assumptions"])
        for topic in ("MULTIPLIER TARGETS", "PROBABILITY OF DEFAULT",
                      "DIRECT FIGURES", "OPTION CODES"):
            self.assertIn(topic, joined)

    def test_the_converter_reproduces_the_shipped_file(self):
        """The file is generated. If it has been hand-edited, the next run of
        the converter would silently revert the edit."""
        import sys
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import convert_sme_rem
        self.assertEqual(config_hash(convert_sme_rem.build()),
                         config_hash(self.raw))


class SubParametersAreScaffolding(unittest.TestCase):
    """They shape the prompt and can downgrade an answer. Nothing per
    dimension is stored and nothing about them is overridable."""

    def parameter(self):
        from rating_engine.models import Parameter, ParamKind, SubParameter
        return Parameter(
            parameter_code="P", parameter_name="P",
            kind=ParamKind.AI_QUALITATIVE, weight=1.0,
            answer_options=(),
            sub_parameters=(
                SubParameter("D1", "First", 0.5, "measure one"),
                SubParameter("D2", "Second", 0.5, "measure two")))

    def test_the_prompt_names_each_dimension_with_its_weight(self):
        from assessment.prompts import render_parameter_prompt
        raw = {"parameter_code": "P", "parameter_name": "P",
               "answer_options": [{"code": "A", "description": "yes"}],
               "objective_sub_parameters": [
                   {"code": "D1", "name": "First", "weight": 0.5,
                    "measurement": "measure one"},
                   {"code": "D2", "name": "Second", "weight": 0.5,
                    "measurement": "measure two"}]}
        prompt = render_parameter_prompt(raw, "Acme", "2026-04-17", [])
        self.assertIn("First (weight 0.5) -- measure one", prompt)
        self.assertIn("Second (weight 0.5) -- measure two", prompt)
        self.assertIn("not scores to compute", prompt)
        self.assertIn("sub_parameter_findings", prompt)

    def test_the_prompt_names_the_dimension_CODE(self):
        """The response is keyed by code and the validator checks it against
        the closed list, so the code has to be on the page. Printing only the
        name would refuse every finding as invented."""
        from assessment.prompts import render_parameter_prompt
        raw = {"parameter_code": "P", "parameter_name": "P",
               "answer_options": [{"code": "A", "description": "yes"}],
               "objective_sub_parameters": [
                   {"code": "POLICY_DIRECTION", "name": "Policy direction",
                    "weight": 1.0, "measurement": "what it does"}]}
        prompt = render_parameter_prompt(raw, "Acme", "2026-04-17", [])
        self.assertIn("POLICY_DIRECTION", prompt)

    def test_the_prompt_uses_the_rems_four_class_vocabulary(self):
        from assessment.prompts import render_parameter_prompt
        raw = {"parameter_code": "P", "parameter_name": "P",
               "answer_options": [{"code": "A", "description": "yes"}],
               "objective_sub_parameters": [
                   {"code": "D1", "name": "First", "weight": 1.0,
                    "measurement": "one"}]}
        prompt = render_parameter_prompt(raw, "Acme", "2026-04-17", [])
        for word in ("AVAILABLE", "UNAVAILABLE", "NOT_APPLICABLE",
                     "CONTRADICTORY"):
            self.assertIn(word, prompt)
        # and the arithmetic the REM states is declined, not echoed
        self.assertIn("Do not weight, average or otherwise combine", prompt)

    def test_a_parameter_with_no_dimensions_gets_no_block(self):
        from assessment.prompts import render_parameter_prompt
        raw = {"parameter_code": "P", "parameter_name": "P",
               "answer_options": [{"code": "A", "description": "yes"}]}
        prompt = render_parameter_prompt(raw, "Acme", "2026-04-17", [])
        self.assertNotIn("dimension", prompt)

    def test_the_schema_takes_findings_and_still_takes_quotes(self):
        from assessment.prompts import RESPONSE_SCHEMA
        props = RESPONSE_SCHEMA["properties"]
        self.assertIn("sub_parameter_findings", props)
        self.assertEqual(props["sub_parameter_findings"]["type"], "array")
        self.assertIn("quotes", props)

    def test_the_findings_carry_the_rems_four_classes(self):
        """AVAILABLE and UNAVAILABLE / NOT_APPLICABLE are the two sides of
        `addressed`. CONTRADICTORY is the fourth and needs its own field: the
        REM keeps a contradicted dimension in and routes it to a human."""
        from assessment.prompts import RESPONSE_SCHEMA
        item = RESPONSE_SCHEMA["properties"][
            "sub_parameter_findings"]["items"]["properties"]
        self.assertIn("addressed", item)
        self.assertIn("contradicted", item)

    def test_the_prompt_asks_for_the_contradicted_reading(self):
        from assessment.prompts import render_parameter_prompt
        raw = {"parameter_code": "P", "parameter_name": "P",
               "answer_options": [{"code": "A", "description": "yes"}],
               "objective_sub_parameters": [
                   {"code": "D1", "name": "First", "weight": 1.0,
                    "measurement": "measure one"}]}
        prompt = render_parameter_prompt(raw, "Acme", "2026-04-17", [])
        self.assertIn("disagrees with itself", prompt)
        self.assertIn("CONTRADICTORY", prompt)

    def test_nothing_stores_a_sub_parameter(self):
        """The constraint, asserted where it can be: no table, no column and no
        API field carries one, so there is nothing to override."""
        import re
        from api import db
        self.assertNotIn("sub_parameter", db.SCHEMA)
        for name in ("view.py", "service.py", "repo.py"):
            with open(os.path.join(ROOT, "api", name),
                      encoding="utf-8") as handle:
                text = handle.read()
            self.assertIsNone(re.search(r"sub_parameter", text), name)

    def test_the_validation_outcome_carries_no_dimension_data(self):
        from assessment.validation import ValidationOutcome
        fields = set(ValidationOutcome.__dataclass_fields__)
        self.assertFalse({f for f in fields if "sub" in f}, fields)


class TheProjectBranchIsHiddenNotDeleted(unittest.TestCase):
    """The methodology owner asked for the project parameters to be hidden,
    explicitly not deleted. The test of that is not that they are absent from
    the rating -- it is that clearing one flag brings the whole branch back,
    unchanged."""

    @classmethod
    def setUpClass(cls):
        with open(SME_PATH, encoding="utf-8") as handle:
            cls.raw = json.load(handle)
        cls.config = freeze(cls.raw, ACCOUNT_SET, FORMULAS)
        cls.shown = copy.deepcopy(cls.raw)
        for silo in cls.shown["silos"]:
            silo.pop("hidden", None)
        cls.shown_config = freeze(cls.shown, ACCOUNT_SET, FORMULAS)

    HIDDEN = ("PIR_CONSTRUCTION", "PIR_FUNDING", "PPIR_FIN_SILO",
              "PPIR_IR", "PPIR_BR", "PPIR_MR")

    def test_the_file_still_carries_every_project_silo(self):
        codes = [s["code"] for s in self.raw["silos"]]
        for code in self.HIDDEN:
            self.assertIn(code, codes)
        self.assertEqual(len(self.raw["silos"]), 16)

    def test_the_file_still_carries_every_project_scorecard(self):
        codes = [c["code"] for c in self.raw["scorecards"]]
        for code in ("PIR", "PPIR", "PROJECT_EARLY", "PROJECT_LATE"):
            self.assertIn(code, codes)
        self.assertEqual(len(self.raw["scorecards"]), 7)
        # And `primary` in the FILE still names all four, untouched. Only the
        # frozen config drops them.
        self.assertEqual(self.raw["primary"]["of"],
                         ["COMPANY", "PROJECT_EARLY", "PROJECT_LATE", "PPIR"])

    def test_the_frozen_config_reports_what_it_is_not_scoring(self):
        """An invisible omission is worse than a visible one, so the codes and
        the reason travel with the frozen config."""
        self.assertEqual(sorted(self.config.hidden_silos),
                         sorted(self.HIDDEN))
        self.assertIn("hidden", self.config.hidden_note)
        self.assertIn("clearing the `hidden` flag", self.config.hidden_note)

    def test_clearing_the_flag_restores_the_whole_branch(self):
        """One flag, and nothing else edited: the scorecards, the blends and
        `primary` all come back because they are derived from it rather than
        kept in step by hand."""
        self.assertEqual(validate(self.shown, ACCOUNT_SET, FORMULAS), [])
        self.assertEqual(len(self.shown_config.silos), 16)
        self.assertEqual(len(self.shown_config.scorecards), 7)
        self.assertEqual(self.shown_config.primary["of"],
                         ["COMPANY", "PROJECT_EARLY", "PROJECT_LATE", "PPIR"])
        self.assertEqual(len(list(self.shown_config.all_parameters)), 84)
        self.assertEqual(len(list(self.shown_config.scoring_slots)), 103)

    def test_and_the_project_blends_work_again(self):
        facts = {"project.under_implementation": True,
                 "project.completion_pct": 0.4,
                 "borrower.has_parent": False,
                 "borrower.government_owned": False,
                 "account.days_past_due": 0,
                 "account.stress_restructuring": False,
                 "modifiers.count": 0, "modifiers.cap_triggers": 0,
                 "borrower.defaulted": False}
        result = compute(self.shown_config, ScorecardInputs(
            answers=answered(self.shown_config, 1),
            rule_variables=facts))
        self.assertIsNotNone(result.scorecard_scores["PROJECT_EARLY"])
        self.assertIsNone(result.scorecard_scores["PROJECT_LATE"])

    def test_a_hidden_silo_still_defines_parameters_a_visible_one_reuses(self):
        """Only the silo is hidden, not the parameter. The company silos are
        visible and the hidden PPIR silos are the ones that borrowed FROM
        them, so nothing here is orphaned -- but the freezer has to define
        every parameter before pruning, or a reference into a hidden silo
        would fail to resolve."""
        self.assertEqual(validate(self.raw, ACCOUNT_SET, FORMULAS), [])
        self.assertIsNotNone(self.config.parameter("IR_GOV_POLICY"))

    def test_hiding_part_of_a_node_is_refused(self):
        """The rule that keeps hiding from becoming a methodology change.
        BR_COMPANY is one of five children of the company root: hiding it
        alone would leave the other four summing to 0.75, and the only ways
        on are to renormalise -- silently changing every remaining silo's
        influence -- or to score a node that does not add up."""
        partial = copy.deepcopy(self.raw)
        for silo in partial["silos"]:
            if silo["code"] == "BR_COMPANY":
                silo["hidden"] = True
        problems = validate(partial, ACCOUNT_SET, FORMULAS)
        self.assertTrue(any("loses all of its children or none" in p
                            for p in problems), problems)
        self.assertTrue(any("0.7500" in p for p in problems), problems)

    def test_hiding_everything_primary_selects_from_is_refused(self):
        everything = copy.deepcopy(self.raw)
        for silo in everything["silos"]:
            silo["hidden"] = True
        problems = validate(everything, ACCOUNT_SET, FORMULAS)
        self.assertTrue(any("no scorecard could produce a base score" in p
                            for p in problems), problems)

    def test_hiding_half_a_blend_is_refused(self):
        """PROJECT_EARLY blends PIR and PPIR. Removing one of the two would
        leave a 0.75/0.25 blend running on one input."""
        half = copy.deepcopy(self.raw)
        for silo in half["silos"]:
            silo["hidden"] = silo["code"] in ("PIR_CONSTRUCTION",
                                              "PIR_FUNDING")
        problems = validate(half, ACCOUNT_SET, FORMULAS)
        self.assertTrue(any("cannot run on half its inputs" in p
                            for p in problems), problems)

    def test_a_hidden_flag_that_is_not_a_boolean_is_refused(self):
        odd = copy.deepcopy(self.raw)
        odd["silos"][0]["hidden"] = "yes"
        problems = validate(odd, ACCOUNT_SET, FORMULAS)
        self.assertTrue(any("hidden must be true or false" in p
                            for p in problems), problems)


class ConditionalParameters(unittest.TestCase):
    """The REM applies some parameters only to review cases, or only where
    exports exceed 40% of sales. Those have to be answerable as not
    applicable, or a conditional adjustment becomes unconditional."""

    @classmethod
    def setUpClass(cls):
        with open(SME_PATH, encoding="utf-8") as handle:
            cls.raw = json.load(handle)
        cls.config = freeze(cls.raw, ACCOUNT_SET, FORMULAS)

    def test_the_review_only_parameters_permit_not_applicable(self):
        # PPIR_MEET_PROJ is in the hidden project branch, so it is not among
        # the scored parameters at all -- see the hidden-branch tests.
        for code in ("FR_MEET_PROJ", "FR_FOREX",
                     "AC_COVENANTS", "AC_ADHOC", "AC_LCBG"):
            self.assertTrue(self.config.parameter(code).allow_not_applicable,
                            code)

    def test_the_unconditional_ones_do_not(self):
        for code in ("FR_ACCOUNTING_QUALITY", "AC_PAYMENT", "AC_CHEQUE"):
            self.assertFalse(self.config.parameter(code).allow_not_applicable,
                             code)

    def test_a_conditional_multiplier_marked_na_contributes_nothing(self):
        answers = answered(self.config, 1)
        answers["FR_FOREX"] = ParameterAnswer(ParamState.NOT_APPLICABLE)
        facts = {"project.under_implementation": False,
                 "borrower.has_parent": False,
                 "borrower.government_owned": False,
                 "account.days_past_due": 0,
                 "account.stress_restructuring": False,
                 "modifiers.count": 0, "modifiers.cap_triggers": 0,
                 "borrower.defaulted": False}
        result = compute(self.config, ScorecardInputs(answers=answers,
                                                      rule_variables=facts))
        self.assertEqual([b for b in result.blockers
                          if "FR_FOREX" in b.detail], [])
        applied = [s.rule_id for s in result.steps if s.name == "multiplier"]
        self.assertNotIn("FR_FOREX", applied)

    def test_an_unconditional_multiplier_marked_na_still_blocks(self):
        answers = answered(self.config, 1)
        answers["FR_ACCOUNTING_QUALITY"] = ParameterAnswer(
            ParamState.NOT_APPLICABLE)
        result = compute(self.config, ScorecardInputs(
            answers=answers,
            rule_variables={"project.under_implementation": False,
                            "borrower.has_parent": False,
                            "borrower.government_owned": False,
                            "account.days_past_due": 0,
                            "account.stress_restructuring": False,
                            "modifiers.count": 0, "modifiers.cap_triggers": 0,
                            "borrower.defaulted": False}))
        self.assertTrue(any("FR_ACCOUNTING_QUALITY" in b.detail
                            for b in result.blockers))


class TheSignOffsAreCheckedNotTrusted(unittest.TestCase):
    """An assumption records WHAT was assumed; a sign-off records that somebody
    accountable accepted it. Both are needed, and the second is worthless if it
    does not pin what it covered."""

    def setUp(self):
        import json, os
        from tests.helpers import ROOT
        with open(os.path.join(ROOT, "config", "models",
                               "sme_manufacturing_v1.json"),
                  encoding="utf-8") as handle:
            self.raw = json.load(handle)

    def test_the_signed_and_the_open_are_counted_separately(self):
        """The count is read from the file rather than hardcoded -- what
        matters is that signed plus stale plus open accounts for every
        assumption, with no double-counting."""
        from api.intake_service import assumption_status
        status = assumption_status(self.raw)
        self.assertEqual(status["assumption_count"], len(self.raw["_assumptions"]))
        self.assertEqual(
            len(status["assumptions_signed_off"])
            + len(status["assumptions_signed_off_stale"])
            + status["assumptions_open"],
            status["assumption_count"])
        # Signed PLUS stale accounts for every sign-off. Split by which
        # bucket is wrong: `assumption_status` has always detected staleness
        # -- its docstring calls it "exactly the situation a sign-off exists
        # to catch" -- and the converter was defeating it by restamping every
        # sign-off with the hash of whatever it had just produced, so the
        # stale bucket could never fill.
        self.assertEqual(
            sorted([x["index"] for x in status["assumptions_signed_off"]]
                   + [x["index"] for x in
                      status["assumptions_signed_off_stale"]]),
            sorted(e["assumption_index"] for e in self.raw["_sign_offs"]))
        for record in status["assumptions_signed_off_stale"]:
            self.assertNotEqual(record["covered_hash"], status["signed_hash"])
        self.assertGreater(status["assumptions_open"], 0,
                           "some assumptions are still nobody's decision")

    def test_the_assumption_text_is_not_overwritten_by_the_sign_off(self):
        """An auditor asks what was assumed before asking who signed it."""
        joined = " ".join(self.raw["_assumptions"])
        self.assertIn("PUBLIC WEB", joined)
        self.assertIn("AUTHORED CREDIT PRACTICE", joined)
        # And the invented thresholds are still named, not summarised away.
        self.assertIn("letter of comfort", joined)
        self.assertIn("red-category", joined)

    def test_the_status_claim_no_longer_says_it_needs_signing(self):
        signed = [a for a in self.raw["_assumptions"] if "SIGNED OFF" in a]
        self.assertEqual(len(signed), len(self.raw["_sign_offs"]),
                         "every signed assumption's text must say so")
        for text in signed:
            # The text must not ALSO claim it is still awaiting confirmation.
            # It did both for a moment, which is worse than either.
            self.assertNotIn("HAS TO CONFIRM", text)
            for stale in ("needs their sign-off", "needs the methodology",
                          "has to confirm"):
                self.assertNotIn(stale, text.lower().replace("'", "'"),
                                 "the text still asks for a sign-off it has")
            self.assertIn("_sign_offs", text,
                          "the text must point at the record")

    def test_each_sign_off_names_a_person_a_date_and_a_scope(self):
        for entry in self.raw["_sign_offs"]:
            self.assertTrue(entry["signed_off_by"])
            self.assertRegex(entry["signed_off_at"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertGreater(len(entry["scope"]), 80,
                               "a scope that says nothing pins nothing")
            self.assertTrue(entry["how"], "how it was given must be recorded")

    def test_the_pinned_hash_is_recomputable_from_the_file(self):
        """A sign-off cannot carry the hash of the file it lives in, so it
        carries the hash of the config WITHOUT the sign-off block. That has to
        be reproducible or it pins nothing."""
        from api.intake_service import _signed_hash
        current = _signed_hash(self.raw)
        for entry in self.raw["_sign_offs"]:
            # NOT equal to the current hash, deliberately. This asserted
            # equality, and equality was the bug: build() stamped every
            # sign-off with the hash of whatever it had just produced, so
            # populating the evidence filters moved the hash and all three
            # sign-offs silently followed it -- asserting that somebody had
            # approved a config they never saw. A pinned hash whose whole job
            # is to go stale cannot be recomputed.
            self.assertTrue(entry["covers_config_hash_at_signing"])
            if entry["covers_config_hash_at_signing"] == current:
                self.assertFalse(entry.get("stale"))
            else:
                self.assertTrue(entry.get("stale"),
                                "the config moved and the sign-off does not "
                                "say so")
                self.assertIn("has changed since", entry["stale_because"])

    def test_an_edit_after_signing_shows_the_sign_off_as_stale(self):
        """The failure a sign-off exists to catch: text changing underneath it.

        This is the whole value of pinning the hash, so it is exercised rather
        than assumed.
        """
        import copy
        from api.intake_service import assumption_status
        edited = copy.deepcopy(self.raw)
        live = next(s for s in edited["silos"] if not s.get("hidden"))
        live["parameters"][0]["rating_guidance"] = "Something else entirely."
        status = assumption_status(edited)
        self.assertEqual(len(status["assumptions_signed_off"]), 0)
        self.assertEqual(len(status["assumptions_signed_off_stale"]),
                         len(self.raw["_sign_offs"]))
        self.assertEqual(status["assumptions_open"],
                         len(self.raw["_assumptions"])
                         - len(self.raw["_sign_offs"]))

    def test_a_model_with_no_assumptions_reports_none(self):
        import json, os
        from tests.helpers import ROOT
        from api.intake_service import assumption_status
        with open(os.path.join(ROOT, "config", "models", "corp_v1.json"),
                  encoding="utf-8") as handle:
            corp = json.load(handle)
        status = assumption_status(corp)
        self.assertEqual(status["assumption_count"], 0)
        self.assertEqual(status["assumptions_signed_off"], [])

    def test_the_sign_off_is_visible_where_a_model_is_chosen(self):
        import os
        from tests.helpers import ROOT
        with open(os.path.join(ROOT, "frontend", "src", "screens",
                               "Intake.tsx"), encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn("assumptions_signed_off", source)
        self.assertIn("assumptions_open", source)
        self.assertIn("STALE", source)
