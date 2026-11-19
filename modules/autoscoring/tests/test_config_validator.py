"""Publish-time config validation.

Every rule here exists because breaking it produces a wrong rating that nothing
downstream notices. The validator reports every problem at once and never repairs:
a weight set that does not sum to 1.0 means the author believes something untrue
about their own model, and silently normalising it hides that.
"""
import copy
import unittest

from tests.helpers import raw_config
from config.loader import ConfigError, freeze, validate
from financials.accounts import ACCOUNTS

ACCOUNT_SET = set(ACCOUNTS)


def problems(mutate):
    raw = copy.deepcopy(raw_config())
    mutate(raw)
    return validate(raw, ACCOUNT_SET)


class Weights(unittest.TestCase):
    def test_the_shipped_model_is_valid(self):
        self.assertEqual(validate(raw_config(), ACCOUNT_SET), [])

    def test_parameter_weights_must_sum_to_one(self):
        def mutate(raw):
            raw["silos"][0]["parameters"][0]["weight"] = 0.39
        found = problems(mutate)
        self.assertTrue(any("parameter weights sum to" in p for p in found), found)

    def test_silo_weights_must_sum_to_one_per_group(self):
        def mutate(raw):
            raw["silos"][0]["weight"] = 0.40
        found = problems(mutate)
        self.assertTrue(any("silo weights sum to" in p for p in found), found)

    def test_group_weights_must_sum_to_one(self):
        def mutate(raw):
            raw["aggregation"]["financial_weight"] = 0.6
        found = problems(mutate)
        self.assertTrue(any("must be 1.0" in p for p in found), found)

    def test_bad_weights_are_rejected_not_normalised(self):
        raw = copy.deepcopy(raw_config())
        raw["silos"][0]["parameters"][0]["weight"] = 0.99
        with self.assertRaises(ConfigError):
            freeze(raw, ACCOUNT_SET)


class CapPrecedence(unittest.TestCase):
    def test_cap_without_precedence_is_rejected(self):
        def mutate(raw):
            for rule in raw["rule_pipeline"]:
                if rule["type"] == "cap":
                    del rule["precedence"]
                    break
        found = problems(mutate)
        self.assertTrue(any("no declared precedence" in p for p in found), found)

    def test_two_caps_sharing_precedence_is_rejected(self):
        def mutate(raw):
            caps = [r for r in raw["rule_pipeline"] if r["type"] == "cap"]
            caps[1]["precedence"] = caps[0]["precedence"]
        found = problems(mutate)
        self.assertTrue(any("ambiguous ordering" in p for p in found), found)

    def test_rule_targeting_a_grade_outside_the_scale_is_rejected(self):
        def mutate(raw):
            raw["rule_pipeline"][0]["action"]["force_grade"] = "ZZZ"
        found = problems(mutate)
        self.assertTrue(any("not in the rating scale" in p for p in found), found)

    def test_unknown_operator_is_rejected(self):
        def mutate(raw):
            raw["rule_pipeline"][0]["when"]["op"] = "approximately"
        found = problems(mutate)
        self.assertTrue(any("unknown operator" in p for p in found), found)


class NumericCoverage(unittest.TestCase):
    def test_band_option_outside_the_enum_is_rejected(self):
        def mutate(raw):
            raw["silos"][0]["parameters"][0]["bands"][0]["option_code"] = "E"
        found = problems(mutate)
        self.assertTrue(any("not an active option" in p for p in found), found)

    def test_non_exhaustive_bands_are_rejected(self):
        def mutate(raw):
            raw["silos"][0]["parameters"][0]["bands"][-1]["max_exclusive"] = 99.0
        found = problems(mutate)
        self.assertTrue(any("not exhaustive" in p for p in found), found)

    def test_out_of_order_bands_are_rejected(self):
        def mutate(raw):
            bands = raw["silos"][0]["parameters"][0]["bands"]
            bands[0]["max_exclusive"], bands[1]["max_exclusive"] = (
                bands[1]["max_exclusive"], bands[0]["max_exclusive"])
        found = problems(mutate)
        self.assertTrue(any("ascending order" in p for p in found), found)

    def test_overlapping_bands_are_rejected(self):
        def mutate(raw):
            bands = raw["silos"][0]["parameters"][0]["bands"]
            bands[1]["max_exclusive"] = bands[0]["max_exclusive"]
        found = problems(mutate)
        self.assertTrue(any("overlap" in p for p in found), found)

    def test_required_account_outside_the_chart_is_rejected(self):
        def mutate(raw):
            raw["silos"][0]["parameters"][0]["required_accounts"] = ["MADE_UP"]
        found = problems(mutate)
        self.assertTrue(any("canonical account list" in p for p in found), found)

    def test_numeric_parameter_without_a_formula_is_rejected(self):
        def mutate(raw):
            del raw["silos"][0]["parameters"][0]["formula"]
        found = problems(mutate)
        self.assertTrue(any("no formula" in p for p in found), found)

    def test_bands_on_a_qualitative_parameter_are_rejected(self):
        def mutate(raw):
            raw["silos"][2]["parameters"][0]["bands"] = [
                {"max_exclusive": None, "option_code": "A"}]
        found = problems(mutate)
        self.assertTrue(any("not numeric_derived" in p for p in found), found)


class ScaleAndNa(unittest.TestCase):
    def test_scale_must_be_ordered_best_first(self):
        def mutate(raw):
            raw["rating_scale"]["grades"].reverse()
        found = problems(mutate)
        self.assertTrue(any("best first" in p for p in found), found)

    def test_neutral_score_treatment_requires_a_score(self):
        def mutate(raw):
            raw["silos"][0]["na_treatment"] = "neutral_score"
        found = problems(mutate)
        self.assertTrue(any("na_neutral_score is not set" in p for p in found), found)


class ReportsEverything(unittest.TestCase):
    def test_all_problems_are_reported_not_just_the_first(self):
        def mutate(raw):
            raw["silos"][0]["parameters"][0]["weight"] = 0.99
            raw["aggregation"]["financial_weight"] = 0.9
            raw["rule_pipeline"][0]["action"]["force_grade"] = "NOPE"
        found = problems(mutate)
        self.assertGreaterEqual(len(found), 3, found)


class Hashing(unittest.TestCase):
    def test_hash_is_stable_and_order_independent(self):
        from config.loader import config_hash

        raw = raw_config()
        reordered = dict(reversed(list(raw.items())))
        self.assertEqual(config_hash(raw), config_hash(reordered))

    def test_hash_changes_when_a_score_changes(self):
        from config.loader import config_hash

        raw = copy.deepcopy(raw_config())
        before = config_hash(raw)
        raw["silos"][0]["parameters"][0]["answer_options"][0]["score"] = 99
        self.assertNotEqual(before, config_hash(raw))


if __name__ == "__main__":
    unittest.main()


class ClosedFields(unittest.TestCase):
    """Enums and ranges the freezer or the engine assumes.

    These exist because validate() is the publish-time gate and freeze() is what
    the engine runs on. A value validate() let through and freeze() rejected
    surfaced as a bare `ValueError: 'renormalise' is not a valid NaTreatment` --
    no file, no silo, and no list of what would have been valid. Authoring a
    SECOND model is exactly when a typo in one of these happens.
    """

    def test_an_unknown_na_treatment_is_reported_not_raised(self):
        found = problems(lambda raw: raw["silos"][0].update(
            {"na_treatment": "renormalise"}))
        self.assertTrue(any("na_treatment" in p and "pro_rata" in p
                            for p in found), found)

    def test_an_unknown_group_parameter_type_or_rule_type_is_reported(self):
        cases = (
            (lambda raw: raw["silos"][0].update({"group": "financials"}),
             "group"),
            (lambda raw: raw["silos"][0]["parameters"][0].update(
                {"parameter_type": "vibes"}), "parameter_type"),
            (lambda raw: raw["rule_pipeline"][0].update({"type": "kill"}),
             "type"),
        )
        for mutate, field in cases:
            found = problems(mutate)
            self.assertTrue(any(field in p and "is not one of" in p
                                for p in found), (field, found))

    def test_a_rem_spelling_is_renamed_rather_than_accepted(self):
        """A config converted from a methodology document says `qualitative`
        and `numeric`. Accepting both spellings would give one thing two names,
        which is how a config comes to mean what its author did not intend."""
        for wrote, means in (("qualitative", "ai_qualitative"),
                             ("numeric", "numeric_derived")):
            found = problems(lambda raw, w=wrote: raw["silos"][0][
                "parameters"][0].update({"parameter_type": w}))
            self.assertTrue(any(means in p for p in found), (wrote, found))

    def test_a_coverage_floor_written_as_a_percentage_is_caught(self):
        """The field is named _pct but the engine reads it as a fraction, so 60
        for "60%" produced "answered weight 100% is below the required 6000%" --
        which reads as an engine bug rather than a config typo."""
        found = problems(lambda raw: raw["silos"][0].update(
            {"min_answered_weight_pct": 60}))
        self.assertTrue(any("fraction" in p for p in found), found)

    def test_everything_the_freezer_turns_into_an_enum_is_validated(self):
        """A guard against the next enum: if the freezer gains one and the
        validator does not, the same class of raw ValueError comes back."""
        import re
        with open(__import__("os").path.join(
                __import__("tests.helpers", fromlist=["ROOT"]).ROOT,
                "config", "loader.py"), encoding="utf-8") as handle:
            source = handle.read()
        frozen = set(re.findall(r"\b(NaTreatment|ParamKind|Group|RuleType)\(",
                                source))
        body = source[source.index("def _validate_domains"):]
        checked = set(re.findall(r"\b(NaTreatment|ParamKind|Group|RuleType)\b",
                                 body))
        self.assertEqual(frozen - checked, set(),
                         "the freezer builds these enums but the validator does "
                         "not check them")


class ASecondModel(unittest.TestCase):
    """A model beside CORP_V1 has to validate, freeze and rate.

    Nothing about the engine is corporate-specific, and this is the test that
    says so -- a hardcoded assumption about silo names, four options, or a
    formula would fail here rather than on someone's first SME model.
    """

    def model(self):
        base = raw_config()
        return {
            "model_code": "SME_V1", "version": 1,
            "entity_types": ["sme"], "coa_version": 1,
            "rating_scale": base["rating_scale"],
            "aggregation": {"financial_weight": 0.6,
                            "non_financial_weight": 0.4},
            "silos": [
                {"code": "GEARING", "name": "Gearing", "group": "financial",
                 "weight": 1.0, "na_treatment": "pro_rata",
                 "min_answered_weight_pct": 0.6,
                 "parameters": [{
                     "parameter_code": "DE_RATIO",
                     "parameter_name": "Debt to equity",
                     "parameter_type": "numeric_derived", "weight": 1.0,
                     "formula": "ratio.debt_to_equity", "formula_version": 1,
                     "required_accounts": ["TOTAL_DEBT", "TOTAL_EQUITY"],
                     "basis": "standalone",
                     # Three options, not four: the engine must not assume a
                     # fixed option count anywhere.
                     "answer_options": [
                         {"code": "A", "description": "Below 1x", "score": 100},
                         {"code": "B", "description": "1x to 2x", "score": 60},
                         {"code": "C", "description": "Above 2x", "score": 0}],
                     "bands": [{"max_exclusive": 1.0, "option_code": "A"},
                               {"max_exclusive": 2.0, "option_code": "B"},
                               {"max_exclusive": None, "option_code": "C"}]}]},
                {"code": "PROMOTER", "name": "Promoter quality",
                 "group": "non_financial", "weight": 1.0,
                 "na_treatment": "pro_rata",
                 "parameters": [{
                     "parameter_code": "PROMOTER_TRACK",
                     "parameter_name": "Promoter track record",
                     "parameter_definition": "The promoter's demonstrated "
                                             "record in this line of business.",
                     "rating_guidance": "Absence of a filed track record caps "
                                        "this at B.",
                     "parameter_type": "ai_qualitative", "weight": 1.0,
                     "mandatory": True,
                     "answer_options": [
                         {"code": "A", "description": "Strong record",
                          "score": 100},
                         {"code": "B", "description": "Adequate record",
                          "score": 60},
                         {"code": "C", "description": "Concerns", "score": 0}],
                     "evidence": {"allowed_sources": ["credit_appraisal"],
                                  "preferred_sources": ["credit_appraisal"],
                                  "min_source_tier": 3,
                                  "lookback_period_months": 24,
                                  "minimum_evidence_items": 1,
                                  "web_search_enabled": False,
                                  "require_identity_corroboration": True},
                     "review": {"human_review_required": True,
                                "escalate_if_option_in": ["C"],
                                "self_consistency_samples": 1}}]}],
            # No caps, no coherence rules: both are optional, and a model that
            # needed them to validate would be a model that could not start
            # small.
            "rule_pipeline": [], "coherence_rules": [],
            "override_policy": base["override_policy"],
            "prompt_policy": {k: v for k, v in base["prompt_policy"].items()
                              if k != "silo_overrides"},
        }

    def test_it_validates_freezes_and_rates(self):
        from rating_engine import compute
        from rating_engine.models import (
            ParameterAnswer, ParamState, ScorecardInputs)
        raw = self.model()
        self.assertEqual(validate(raw, ACCOUNT_SET), [])
        config = freeze(raw, ACCOUNT_SET)
        self.assertEqual(config.model_code, "SME_V1")
        self.assertEqual(
            sorted(p.parameter_code for _, p in config.all_parameters),
            ["DE_RATIO", "PROMOTER_TRACK"])
        result = compute(config, ScorecardInputs(answers={
            "DE_RATIO": ParameterAnswer(ParamState.ANSWERED, "A"),
            "PROMOTER_TRACK": ParameterAnswer(ParamState.ANSWERED, "B")}))
        self.assertEqual(result.blockers, [])
        self.assertEqual(float(result.base_score), 84.0)
        self.assertTrue(result.final_grade)

    def test_a_policy_naming_a_silo_the_model_lacks_is_refused(self):
        """The cross-check that catches the likeliest authoring mistake: a
        prompt policy copied from another model."""
        raw = self.model()
        raw["prompt_policy"]["silo_overrides"] = {"MGMT": "extra guidance"}
        found = validate(raw, ACCOUNT_SET)
        self.assertTrue(any("MGMT" in p and "does not have" in p
                            for p in found), found)

    def test_its_parameter_prompt_composes_from_its_own_text(self):
        from assessment.prompts import render_parameter_prompt
        param = self.model()["silos"][1]["parameters"][0]
        prompt = render_parameter_prompt(param, "Widget Works", "2026-04-17", [])
        self.assertIn("Promoter track record (PROMOTER_TRACK)", prompt)
        self.assertIn("Absence of a filed track record caps this at B.", prompt)
        self.assertIn("A — Strong record", prompt)
        self.assertIn("Minimum distinct evidence items required: 1", prompt)


class TheValidatorNeverRaises(unittest.TestCase):
    """A malformed section must be REPORTED, not thrown.

    The one tool an author uses to find their mistakes crashed on the first one:
    a rating_scale authored as a bare list raised AttributeError from inside
    validate(), so nothing else was reported and the message named no field.
    """

    def test_a_rating_scale_as_a_bare_list_is_reported(self):
        found = problems(lambda raw: raw.__setitem__(
            "rating_scale", [{"grade": "A", "min_score": 100}]))
        self.assertTrue(any('"grades" list' in p for p in found), found)

    def test_a_partly_filled_pd_column_is_reported(self):
        """pd is optional -- a methodology may not publish one, and reporting
        null beats inventing a number. What is refused is SOME grades having
        one: a half-filled column reads as authoritative and is not."""
        found = problems(lambda raw: raw["rating_scale"]["grades"][0].pop("pd"))
        self.assertTrue(any("7 of 8 grades carry a pd" in p for p in found),
                        found)

    def test_a_scale_with_no_pd_at_all_is_accepted(self):
        def mutate(raw):
            for grade in raw["rating_scale"]["grades"]:
                grade.pop("pd")
        self.assertEqual(problems(mutate), [])

    def test_every_section_of_the_wrong_type_is_reported_not_raised(self):
        for key, value in (("silos", {}), ("aggregation", []),
                           ("rating_scale", "AAA"), ("override_policy", 3)):
            found = problems(lambda raw, k=key, v=value: raw.__setitem__(k, v))
            self.assertTrue(found, key)
            self.assertTrue(any(k in p for p in found for k in (key,)), (key, found))

    def test_a_parameter_or_option_of_the_wrong_type_is_reported(self):
        found = problems(lambda raw: raw["silos"][0]["parameters"].append("nope"))
        self.assertTrue(any("must be an object" in p for p in found), found)


class UnknownKeys(unittest.TestCase):
    """A key this engine does not read is refused, not ignored.

    The case that motivated it: a hand-authored model wrote `lookback_months`
    for `lookback_period_months`. It validated cleanly, and every evidence
    lookback silently fell back to the default. Nothing downstream notices a
    window that was never applied.
    """

    def test_a_misspelt_evidence_key_is_caught(self):
        def mutate(raw):
            evidence = raw["silos"][2]["parameters"][0]["evidence"]
            evidence["lookback_months"] = evidence.pop("lookback_period_months")
        found = problems(mutate)
        self.assertTrue(any("lookback_months" in p and "lookback_period_months"
                            in p for p in found), found)

    def test_an_option_keyed_on_option_code_is_caught_twice_over(self):
        """Once as an unknown key, once as a missing one -- the second is the
        message that says which spelling the rest of the system depends on."""
        def mutate(raw):
            option = raw["silos"][0]["parameters"][0]["answer_options"][0]
            option["option_code"] = option.pop("code")
        found = problems(mutate)
        self.assertTrue(any("unknown key 'option_code'" in p for p in found),
                        found)
        self.assertTrue(any("not \"option_code\"" in p for p in found), found)

    def test_a_sub_parameter_field_the_engine_does_not_read_is_caught(self):
        found = problems(lambda raw: raw["silos"][2]["parameters"][0].update(
            {"objective_sub_parameters": [{"sub_parameter_name": "x",
                                           "weight": 1.0}]}))
        self.assertTrue(any("sub_parameter_name" in p for p in found), found)

    def test_a_sub_parameter_scoring_rule_is_refused_with_where_it_belongs(self):
        """The REM states one. It is not arithmetic here -- the parameter's own
        option is what is scored -- so the rule belongs in rating_guidance,
        where the model actually reads it."""
        found = problems(lambda raw: raw["silos"][2]["parameters"][0].update(
            {"sub_parameter_scoring_rule": "aggregate weighted score"}))
        self.assertTrue(any("rating_guidance" in p for p in found), found)

    def test_a_second_weight_on_a_parameter_is_refused(self):
        found = problems(lambda raw: raw["silos"][2]["parameters"][0].update(
            {"rem_weight": 0.35}))
        self.assertTrue(any("which one is real" in p for p in found), found)

    def test_an_underscored_key_is_allowed_as_a_comment(self):
        self.assertEqual(problems(lambda raw: raw.update(
            {"_notes": ["authored from the methodology workbook"]})), [])

    def test_an_override_policy_with_no_notch_bounds_is_caught(self):
        """It defaults to 0/0, which refuses every override -- and the refusal
        would look like a bug rather than a policy."""
        found = problems(lambda raw: raw.__setitem__(
            "override_policy", {"approver_role": "credit_head"}))
        self.assertTrue(any("every override would be refused" in p
                            for p in found), found)


class BandsMustDiscriminate(unittest.TestCase):
    """The most dangerous config this validator can accept is one that always
    answers A.

    A bands list carrying only option codes and no thresholds passed validation.
    The lookup is `max_exclusive is None or value < max_exclusive`, so the first
    band matched everything: a borrower at 99x leverage scored the best option,
    at full marks, silently.
    """

    def bands(self, bands):
        return problems(lambda raw: raw["silos"][0]["parameters"][0].update(
            {"bands": bands}))

    def test_a_band_list_with_no_thresholds_at_all_is_refused(self):
        found = self.bands([{"option_code": c} for c in "ABCD"])
        self.assertEqual(len([p for p in found if "no upper bound" in p]), 3,
                         found)

    def test_the_scoring_consequence_is_what_the_message_names(self):
        found = self.bands([{"option_code": c} for c in "ABCD"])
        self.assertTrue(any("would match every value" in p for p in found),
                        found)

    def test_a_threshold_that_is_not_a_number_is_refused(self):
        found = self.bands([{"max_exclusive": "Below 1.5x", "option_code": "A"},
                            {"max_exclusive": None, "option_code": "B"}])
        self.assertTrue(any("not a number" in p for p in found), found)

    def test_a_middle_band_left_open_is_refused_even_when_the_last_is_open(self):
        found = self.bands([{"max_exclusive": 1.5, "option_code": "A"},
                            {"option_code": "B"},
                            {"max_exclusive": None, "option_code": "C"}])
        self.assertTrue(any("no upper bound" in p and "band 2" in p
                            for p in found), found)

    def test_a_correct_band_list_is_still_accepted(self):
        self.assertEqual(self.bands(
            [{"max_exclusive": 1.5, "option_code": "A"},
             {"max_exclusive": 2.5, "option_code": "B"},
             {"max_exclusive": 4.0, "option_code": "C"},
             {"max_exclusive": None, "option_code": "D"}]), [])


class NumericPlumbing(unittest.TestCase):
    def test_an_unimplemented_formula_is_refused_and_lists_what_exists(self):
        from financials.ratios import RATIOS
        raw = copy.deepcopy(raw_config())
        raw["silos"][0]["parameters"][0]["formula"] = "UNSPECIFIED_IN_SOURCE"
        found = validate(raw, ACCOUNT_SET, set(RATIOS))
        self.assertTrue(any("is not implemented" in p
                            and "ratio.debt_to_ebitda" in p for p in found),
                        found)

    def test_the_formula_check_is_skipped_when_no_registry_is_supplied(self):
        """It is injected, like the account list: config must not import
        financials, and a caller without it still gets every other rule."""
        raw = copy.deepcopy(raw_config())
        raw["silos"][0]["parameters"][0]["formula"] = "ratio.invented"
        self.assertEqual(validate(raw, ACCOUNT_SET), [])

    def test_a_numeric_parameter_requiring_no_accounts_is_refused(self):
        found = problems(lambda raw: raw["silos"][0]["parameters"][0].update(
            {"required_accounts": []}))
        self.assertTrue(any("requires no accounts" in p for p in found), found)

    def test_an_unknown_basis_is_refused(self):
        found = problems(lambda raw: raw["silos"][0]["parameters"][0].update(
            {"basis": "UNSPECIFIED_IN_SOURCE"}))
        self.assertTrue(any("basis" in p and "consolidated" in p
                            for p in found), found)


class TheInventoryStaysHonest(unittest.TestCase):
    """The unknown-key check is only as good as the key lists behind it."""

    def test_the_shipped_model_uses_only_known_keys(self):
        """If it did not, the lists would be wrong rather than the model."""
        self.assertEqual(validate(raw_config(), ACCOUNT_SET), [])

    def test_every_key_the_freezer_reads_is_in_an_inventory(self):
        import os
        import re
        from config import loader
        with open(os.path.join(os.path.dirname(loader.__file__),
                               "loader.py"), encoding="utf-8") as handle:
            source = handle.read()
        body = source[source.index("def freeze("):]
        read = set(re.findall(r'(?:p|s|o|b|g|r|op|raw)\.get\("([a-z_]+)"',
                              body))
        read |= set(re.findall(r'(?:p|s|o|b|g|r|op|raw)\["([a-z_]+)"\]', body))
        known = (loader.TOP_KEYS | loader.SILO_KEYS | loader.PARAM_KEYS
                 | loader.OPTION_KEYS | loader.BAND_KEYS | loader.GRADE_KEYS
                 | loader.OVERRIDE_KEYS | loader.RULE_KEYS
                 | loader.AGGREGATION_KEYS | loader.SUB_PARAM_KEYS
                 | loader.NODE_KEYS | loader.SCORECARD_KEYS | loader.REF_KEYS)
        self.assertEqual(read - known, set(),
                         "the freezer reads keys no inventory lists, so the "
                         "unknown-key check would refuse a valid config")
