"""The six past ratios, computed by the engine on DIRECT reported figures.

On the methodology owner's instruction -- ignore the REM's Annexure 1 adjusted
basis, use the numbers as reported -- these six stopped being a measurement a
model performs and became arithmetic the engine performs. That is a strict
improvement in reproducibility and it introduces exactly one new class of risk:
THE BAND BOUNDARY.

The REM states its thresholds in BOTH conventions, sometimes in the same silo:
interest cover as ">=4.5 and <6.95" -- [lower, upper) -- and operating margin
as ">1.84% and <=4.62%" -- (lower, upper]. Expressing the second with the first
puts a figure landing exactly ON a threshold one band out. It is invisible
except at the boundary, which is precisely where a figure rounded to two places
in a published statement lands. So every boundary is tested on the value
itself, not near it.

The other trap is FR_PAST_TD_TNW, whose worst band is ">=7.75 OR <0" -- two
disjoint ranges. A single ordered band list cannot say "or", so the negative
half is a leading band. Without it a borrower with NEGATIVE tangible net worth
falls into the first band and scores BEST, which is the worst arithmetic error
this parameter could make.
"""
import json
import os
import unittest
from decimal import Decimal

from tests.helpers import ROOT

from config.loader import freeze
from financials.accounts import ACCOUNTS
from financials.ratios import RATIOS, FLOW_RATIOS, resolve_numeric_parameter


def sme():
    with open(os.path.join(ROOT, "config", "models",
                           "sme_manufacturing_v1.json"), encoding="utf-8") as h:
        return freeze(json.load(h))


DERIVED = ("FR_PAST_OP_MARGIN", "FR_PAST_INT_COVER", "FR_PAST_ROCE",
           "FR_PAST_TD_TNW", "FR_PAST_NCA_TD", "FR_PAST_TNW")


class TheBoundariesAreTheRemsOwn(unittest.TestCase):
    def setUp(self):
        self.config = sme()

    def band(self, code, values):
        return resolve_numeric_parameter(
            self.config.parameter(code), values).option_code

    def test_operating_margin_closes_its_bands_inclusively(self):
        """The REM: '<=1.84%' is the worst band. So 1.84 itself is O6."""
        margin = lambda pct: self.band(
            "FR_PAST_OP_MARGIN", {"EBITDA": int(pct * 100), "REVENUE": 10000})
        self.assertEqual(margin(1.84), "O6", "1.84% must be O6, not O5")
        self.assertEqual(margin(1.85), "O5")
        self.assertEqual(margin(4.62), "O5", "the top of '>1.84 and <=4.62'")
        self.assertEqual(margin(4.63), "O4")
        self.assertEqual(margin(24.0), "O2", "24% is the top of O2, not O1")
        self.assertEqual(margin(24.01), "O1")

    def test_interest_cover_closes_its_bands_exclusively(self):
        """The REM: '>=6.95' is the best band. So 6.95 itself is O1."""
        cover = lambda x: self.band(
            "FR_PAST_INT_COVER",
            {"EBITDA": int(x * 100), "INTEREST_EXPENSE": 100})
        self.assertEqual(cover(6.95), "O1", "6.95 must be O1, not O2")
        self.assertEqual(cover(6.94), "O2")
        self.assertEqual(cover(0.96), "O5", "'>=0.96 and <1.5'")
        self.assertEqual(cover(0.95), "O6")

    def test_the_two_conventions_really_do_differ(self):
        """Guards the distinction itself: if Band ignored max_inclusive, this
        pair would come out the same and both tests above would still pass
        for the wrong reason."""
        margin_bands = self.config.parameter("FR_PAST_OP_MARGIN").bands
        cover_bands = self.config.parameter("FR_PAST_INT_COVER").bands
        self.assertTrue(any(b.max_inclusive is not None
                            for b in margin_bands))
        self.assertTrue(all(b.max_inclusive is None for b in cover_bands))

    def test_roce_boundaries(self):
        roce = lambda pct: self.band(
            "FR_PAST_ROCE",
            {"EBIT": int(pct * 100), "TOTAL_EQUITY": 10000, "TOTAL_DEBT": 0})
        self.assertEqual(roce(24.0), "O1", "'>=24%'")
        self.assertEqual(roce(23.99), "O2")
        self.assertEqual(roce(2.83), "O5", "'>=2.83% and <11.22%'")
        self.assertEqual(roce(2.82), "O6")

    def test_nca_to_debt_treats_exactly_zero_as_the_worst_band(self):
        """The REM: '<=0'. A borrower generating exactly no accruals is not
        marginally better than one generating slightly negative."""
        nca = lambda pat, dep: self.band(
            "FR_PAST_NCA_TD", {"PROFIT_AFTER_TAX": pat, "DEPRECIATION": dep,
                               "TOTAL_DEBT": 1000})
        self.assertEqual(nca(-100, 100), "O6", "zero accruals is O6")
        self.assertEqual(nca(-200, 100), "O6", "negative accruals is O6")
        # O5 is ">0 and <0.06"; O4 is ">=0.06 and <0.12". So 0.06 is the
        # BOTTOM of O4, not the top of O5 -- exclusive upper on this one.
        self.assertEqual(nca(-40, 100), "O4", "0.06 opens O4")
        self.assertEqual(nca(-41, 100), "O5", "0.059 is still O5")
        self.assertEqual(nca(460, 0), "O1", "'>=0.46'")

    def test_tangible_net_worth_converts_canonical_units_to_lakhs(self):
        """THE BUG A REAL CASE FOUND. Every other parameter here is a ratio,
        where the unit cancels and the canonical scale is invisible. This one
        is an ABSOLUTE amount banded by the REM in LAKHS, while the stored
        canonical_value is in minor units -- paise. Unconverted, a company
        with Rs 18.4 crore of net worth compared 18,420,000,000 against a
        threshold of 4,401 and got the BEST band, reserved for Rs 44 crore and
        above. Ten million times out, flattering the borrower, and invisible
        because the band label reads ">=4401 lakhs" either way.
        """
        LAKH = 10_000_000          # rupees -> paise: 100,000 x 100
        worth = lambda lakhs: self.band(
            "FR_PAST_TNW", {"TANGIBLE_NET_WORTH": lakhs * LAKH})
        self.assertEqual(worth(1842), "O2",
                         "Rs 18.4 crore is not the top band")
        self.assertEqual(worth(4401), "O1", "'>=4401 lakhs'")
        self.assertEqual(worth(4400), "O2")
        self.assertEqual(worth(165), "O4", "'>=165 and <501 lakhs'")
        self.assertEqual(worth(50), "O5", "'>=50 and <165 lakhs'")
        self.assertEqual(worth(49), "O6")

    def test_only_the_absolute_parameter_needs_the_conversion(self):
        """A ratio must NOT be scaled -- the unit cancels, and converting one
        would be the same bug in the other direction."""
        from financials.ratios import CANONICAL_PER_LAKH
        LAKH = int(CANONICAL_PER_LAKH)
        # 612 / 4820 = 12.7%, whatever the unit both sides are stated in.
        for unit in (1, LAKH):
            self.assertEqual(
                self.band("FR_PAST_OP_MARGIN",
                          {"EBITDA": 612 * unit, "REVENUE": 4820 * unit}),
                "O3", "a ratio must not depend on the unit")


class ANegativeNetWorthIsTheWorstBandNotTheBest(unittest.TestCase):
    """The disjoint band, and the single most dangerous arithmetic error this
    parameter could make."""

    def setUp(self):
        self.config = sme()

    def band(self, debt, worth):
        return resolve_numeric_parameter(
            self.config.parameter("FR_PAST_TD_TNW"),
            {"TOTAL_DEBT": debt, "TANGIBLE_NET_WORTH": worth}).option_code

    def test_a_negative_ratio_lands_in_the_worst_band(self):
        self.assertEqual(self.band(1000, -500), "O6")
        self.assertEqual(self.band(1, -10000), "O6",
                         "a barely-negative ratio is still O6")

    def test_the_high_end_of_the_same_band(self):
        self.assertEqual(self.band(7750, 1000), "O6", "'>=7.75'")
        self.assertEqual(self.band(7749, 1000), "O5")

    def test_the_good_end_is_unaffected(self):
        self.assertEqual(self.band(100, 1000), "O1", "0.10 is O1")
        self.assertEqual(self.band(0, 1000), "O1", "no debt is O1")
        self.assertEqual(self.band(600, 1000), "O2", "'>=0.6 and <1.5'")

    def test_the_negative_guard_is_a_leading_band(self):
        """Structural: the guard has to come FIRST or the lookup reaches the
        0.6 band before it and returns O1."""
        bands = self.config.parameter("FR_PAST_TD_TNW").bands
        self.assertEqual(bands[0].max_exclusive, 0)
        self.assertEqual(bands[0].option_code, "O6")
        self.assertEqual(bands[-1].option_code, "O6")


class TheFormulasUseAccountsThatExist(unittest.TestCase):
    def setUp(self):
        self.config = sme()

    def test_every_derived_parameter_names_a_real_formula(self):
        for code in DERIVED:
            param = self.config.parameter(code)
            self.assertEqual(param.kind.value, "numeric_derived", code)
            self.assertIn(param.formula, RATIOS, code)

    def test_every_required_account_is_in_the_chart_of_accounts(self):
        """A formula asking for an account the submission cannot carry would
        resolve as missing on every case, forever."""
        for code in DERIVED:
            for account in self.config.parameter(code).required_accounts:
                self.assertIn(account, ACCOUNTS, "%s: %s" % (code, account))

    def test_the_declared_accounts_are_the_ones_the_formula_reads(self):
        """A stale `required_accounts` would let the gates pass a submission
        that the formula then cannot compute from."""
        for code in DERIVED:
            param = self.config.parameter(code)
            values = {a: 1000 for a in param.required_accounts}
            result = resolve_numeric_parameter(param, values)
            self.assertIsNotNone(
                result.value,
                "%s could not compute from its own declared accounts: %s"
                % (code, result.detail))

    def test_a_flow_ratio_is_marked_as_one(self):
        """A part-year numerator understates every flow ratio, and the gate
        checks the period span for exactly these."""
        for code in ("FR_PAST_OP_MARGIN", "FR_PAST_INT_COVER",
                     "FR_PAST_ROCE", "FR_PAST_NCA_TD"):
            self.assertIn(self.config.parameter(code).formula, FLOW_RATIOS,
                          code)
        # Tangible net worth is a pure stock -- a balance at a date.
        self.assertNotIn(self.config.parameter("FR_PAST_TNW").formula,
                         FLOW_RATIOS)

    def test_interest_cover_is_pbitda_based_not_ebit_based(self):
        """The corporate model divides EBIT by interest; the REM states this
        one on PBITDA. Reusing the corporate ratio would have understated
        coverage on every depreciation-heavy manufacturer."""
        param = self.config.parameter("FR_PAST_INT_COVER")
        self.assertEqual(param.formula, "ratio.sme_interest_coverage")
        self.assertIn("EBITDA", param.required_accounts)
        self.assertNotIn("EBIT", param.required_accounts)
        got = RATIOS["ratio.sme_interest_coverage"](
            lambda code: Decimal({"EBITDA": 500, "INTEREST_EXPENSE": 100}[code]))
        self.assertEqual(got, Decimal(5))


class WhatCouldNotMoveSaysSo(unittest.TestCase):
    def setUp(self):
        self.config = sme()

    def test_the_future_ratios_stay_a_measurement(self):
        """Projections are not in the financial submission at all."""
        for code in ("FR_FUT_OP_MARGIN", "FR_FUT_INT_COVER", "FR_FUT_ROCE",
                     "FR_FUT_TD_TNW", "FR_FUT_NCA_TD", "FR_FUT_TNW"):
            self.assertEqual(self.config.parameter(code).kind.value,
                             "ai_measurement", code)

    def test_the_three_that_no_account_can_supply_stay_a_measurement(self):
        for code in ("FR_LIQUIDITY_MULT", "FR_WC_TREND_MULT", "FF_BANK_REL"):
            self.assertEqual(self.config.parameter(code).kind.value,
                             "ai_measurement", code)

    def test_the_decision_and_its_cost_are_on_the_record(self):
        with open(os.path.join(ROOT, "config", "models",
                               "sme_manufacturing_v1.json"),
                  encoding="utf-8") as handle:
            raw = json.load(handle)
        joined = " ".join(raw["_assumptions"])
        self.assertIn("DIRECT FIGURES", joined)
        self.assertIn("WHAT IT COSTS", joined)
        self.assertIn("3:2:1 weighted average is also NOT implemented", joined)
        entry = next(e for e in raw["_sign_offs"]
                     if "DIRECT FIGURES" in e["assumption"])
        self.assertTrue(entry["signed_off_by"])

    def test_the_guidance_says_the_engine_computes_it(self):
        """An analyst reading the factor must not think a model judged it, or
        that an override is the way to fix a wrong figure."""
        # rating_guidance is tier-3 text read from the RAW config, not a
        # field on the frozen Parameter -- the engine never reads it.
        with open(os.path.join(ROOT, "config", "models",
                               "sme_manufacturing_v1.json"),
                  encoding="utf-8") as handle:
            raw = json.load(handle)
        index = {p["parameter_code"]: p
                 for s in raw["silos"] for p in s["parameters"]}
        for code in DERIVED:
            guidance = index[code].get("rating_guidance") or ""
            self.assertIn("COMPUTED BY THE ENGINE", guidance, code)
            self.assertIn("financial correction", guidance, code)
            self.assertIn("adjusted", guidance.lower(), code)


if __name__ == "__main__":
    unittest.main()
