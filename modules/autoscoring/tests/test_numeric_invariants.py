"""Invariants protecting the numeric path.

The single most likely silent-wrong-answer bug in a financial pipeline is treating
an absent account as zero. Zero is a legal value -- a company genuinely carrying no
debt -- so absent and zero must resolve differently, and absent must never score.
"""
import unittest
from decimal import Decimal

from tests.helpers import ROOT, corp_config
from financials.confirm import numeric_answers, numeric_derivations
from financials.normalise import from_canonical, to_canonical, CurrencyError
from financials.ratios import (
    RATIOS, ResolutionOutcome, band_for, resolve_numeric_parameter,
)
from rating_engine.models import ParamState

FULL = {
    "TOTAL_LIABILITIES": 4389_00_000000, "TANGIBLE_NET_WORTH": 1798_00_000000,
    "TOTAL_DEBT": 2190_00_000000, "EBITDA": 624_00_000000,
    "CURRENT_ASSETS": 2841_00_000000, "CURRENT_LIABILITIES": 2215_00_000000,
    "EBIT": 498_00_000000, "INTEREST_EXPENSE": 148_60_000000,
    "TOTAL_EQUITY": 1845_00_000000, "REVENUE": 4812_05_000000,
}


class AbsentIsNotZero(unittest.TestCase):
    def setUp(self):
        self.config = corp_config()
        self.params = [p for _, p in self.config.all_parameters]

    def test_absent_required_account_never_produces_an_option(self):
        for _, param in self.config.all_parameters:
            if param.kind.value != "numeric_derived":
                continue
            for account in param.required_accounts:
                values = dict(FULL)
                values.pop(account, None)
                resolution = resolve_numeric_parameter(param, values)
                self.assertIsNone(
                    resolution.option_code,
                    "%s produced an option with %s absent"
                    % (param.parameter_code, account))
                self.assertIs(resolution.state, ParamState.INSUFFICIENT_EVIDENCE)
                self.assertIs(resolution.outcome, ResolutionOutcome.MISSING_OPERAND)

    def test_explicit_none_is_treated_as_absent(self):
        param = self.config.parameter("TOL_TNW")
        values = dict(FULL, TANGIBLE_NET_WORTH=None)
        self.assertIs(resolve_numeric_parameter(param, values).outcome,
                      ResolutionOutcome.MISSING_OPERAND)

    def test_reported_zero_resolves_differently_from_absent(self):
        param = self.config.parameter("DEBT_EBITDA")
        absent = resolve_numeric_parameter(param, {k: v for k, v in FULL.items()
                                                   if k != "TOTAL_DEBT"})
        zero = resolve_numeric_parameter(param, dict(FULL, TOTAL_DEBT=0))
        self.assertIs(absent.outcome, ResolutionOutcome.MISSING_OPERAND)
        self.assertIs(zero.outcome, ResolutionOutcome.RESOLVED)
        self.assertEqual(zero.option_code, "A")     # no debt is the best band

    def test_zero_denominator_does_not_score(self):
        param = self.config.parameter("INTEREST_COVER")
        resolution = resolve_numeric_parameter(param, dict(FULL, INTEREST_EXPENSE=0))
        self.assertIs(resolution.outcome, ResolutionOutcome.DENOMINATOR_ZERO)
        self.assertIsNone(resolution.option_code)
        self.assertIs(resolution.state, ParamState.INSUFFICIENT_EVIDENCE)

    def test_numeric_answers_never_invents_an_option(self):
        answers = numeric_answers(self.params, {})       # nothing reported at all
        self.assertTrue(answers)
        for code, answer in answers.items():
            self.assertIs(answer.state, ParamState.INSUFFICIENT_EVIDENCE, code)
            self.assertIsNone(answer.option_code, code)


class Bands(unittest.TestCase):
    def setUp(self):
        self.config = corp_config()

    def test_bands_are_exhaustive_for_every_numeric_parameter(self):
        for _, param in self.config.all_parameters:
            if param.kind.value != "numeric_derived":
                continue
            for probe in ("-1e9", "-1", "0", "0.5", "1", "2", "5", "100", "1e9"):
                self.assertIsNotNone(
                    band_for(Decimal(probe), param.bands),
                    "%s has no band for %s" % (param.parameter_code, probe))

    def test_band_boundaries_are_inclusive_lower(self):
        param = self.config.parameter("TOL_TNW")
        self.assertEqual(band_for(Decimal("1.4999"), param.bands), "A")
        self.assertEqual(band_for(Decimal("1.5"), param.bands), "B")
        self.assertEqual(band_for(Decimal("2.4999"), param.bands), "B")
        self.assertEqual(band_for(Decimal("2.5"), param.bands), "C")

    def test_every_band_option_is_an_active_option(self):
        for _, param in self.config.all_parameters:
            for band in param.bands:
                self.assertIn(band.option_code, param.option_codes,
                              param.parameter_code)


class Normalisation(unittest.TestCase):
    def test_scale_is_applied_not_trusted(self):
        # The same printed figure under two declared scales must differ by 100x.
        lakhs = to_canonical(6240.0, 100000, "INR")
        thousands = to_canonical(6240.0, 1000, "INR")
        self.assertEqual(lakhs, thousands * 100)

    def test_round_trip_is_exact(self):
        for value in (0.0, 1.0, 6240.0, 48120.5, 0.01, 99999.99):
            minor = to_canonical(value, 100000, "INR")
            back = from_canonical(minor, "INR")
            self.assertEqual(back, Decimal(str(value)) * Decimal(100000))

    def test_no_float_drift_on_a_band_boundary(self):
        """0.1+0.2 style drift must not flip a band."""
        liabilities = to_canonical(1500.0, 100000, "INR")
        net_worth = to_canonical(1000.0, 100000, "INR")
        config = corp_config()
        param = config.parameter("TOL_TNW")
        resolution = resolve_numeric_parameter(
            param, {"TOTAL_LIABILITIES": liabilities,
                    "TANGIBLE_NET_WORTH": net_worth})
        self.assertEqual(resolution.value, Decimal("1.5"))
        self.assertEqual(resolution.option_code, "B")   # exactly 1.5 -> B, not A

    def test_unknown_currency_is_refused_rather_than_assumed(self):
        with self.assertRaises(CurrencyError):
            to_canonical(100.0, 1, "XYZ")

    def test_none_passes_through(self):
        self.assertIsNone(to_canonical(None, 100000, "INR"))


class RatioRegistry(unittest.TestCase):
    def test_every_configured_formula_exists(self):
        config = corp_config()
        for _, param in config.all_parameters:
            if param.formula:
                self.assertIn(param.formula, RATIOS, param.parameter_code)

    def test_unknown_formula_does_not_score(self):
        from dataclasses import replace
        config = corp_config()
        param = replace(config.parameter("TOL_TNW"), formula="ratio.nonexistent")
        resolution = resolve_numeric_parameter(param, FULL)
        self.assertIsNone(resolution.option_code)


if __name__ == "__main__":
    unittest.main()
