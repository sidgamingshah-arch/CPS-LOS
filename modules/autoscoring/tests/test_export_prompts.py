"""The prompt export renders every parameter of every shipped model.

Why a test for a reporting script: "give me the exact prompts" is a
methodology-review request, and the answer is only worth anything if it
covers every parameter and comes from the code that sends them. A silent
gap -- one silo skipped, one parameter type unhandled -- would be a review
of 83 prompts presented as a review of 84.
"""
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from export_prompts import render

MODELS = ("CORP_V1", "SME_MANUFACTURING_V1")


class EveryParameterIsCovered(unittest.TestCase):
    def config(self, code):
        with open(os.path.join(ROOT, "config", "models", code.lower() + ".json"),
                  encoding="utf-8") as handle:
            return json.load(handle)

    def test_every_parameter_in_the_file_appears(self):
        for code in MODELS:
            raw = self.config(code)
            expected = [p["parameter_code"] for silo in raw["silos"]
                        for p in silo["parameters"]]
            text, records = render(code)
            self.assertEqual(
                [r["parameter_code"] for r in records["parameters"]],
                expected, code)
            for parameter_code in expected:
                self.assertIn(parameter_code, text, "%s/%s" % (code, parameter_code))

    def test_a_model_scored_parameter_always_has_a_prompt(self):
        """And a derived one never does -- it is computed, so a prompt for it
        would be a model call nobody asked for."""
        for code in MODELS:
            _, records = render(code)
            for row in records["parameters"]:
                if row["parameter_type"] == "numeric_derived":
                    self.assertIsNone(row["user_prompt"], row["parameter_code"])
                else:
                    self.assertTrue(row["user_prompt"], row["parameter_code"])

    def test_the_prompt_names_its_own_parameter_and_options(self):
        for code in MODELS:
            raw = self.config(code)
            options = {p["parameter_code"]: [o["code"] for o
                                             in p.get("answer_options", [])]
                       for silo in raw["silos"] for p in silo["parameters"]}
            _, records = render(code)
            for row in records["parameters"]:
                if not row["user_prompt"]:
                    continue
                self.assertIn(row["parameter_code"], row["user_prompt"])
                for option in options[row["parameter_code"]]:
                    self.assertIn(option, row["user_prompt"],
                                  "%s is missing option %s"
                                  % (row["parameter_code"], option))

    def test_the_system_prompt_carries_the_invariants(self):
        """Asserted as the RULES, not as their wording.

        This pinned the phrase "only the supplied evidence" and broke when the
        first invariant was reworded to stop forbidding the page context it
        now ships with. The rules are what must be present; their prose is
        allowed to improve.
        """
        from assessment.prompts import INVARIANT_RULES, invariants_intact

        for code in MODELS:
            _, records = render(code)
            system = records["system_prompt"]
            self.assertTrue(system)
            # Returns what is MISSING; empty means intact.
            self.assertEqual(invariants_intact(system), [],
                             "%s composed a system prompt missing a tier-1 "
                             "invariant" % code)
            for rule in INVARIANT_RULES:
                self.assertIn(" ".join(rule.split()),
                              " ".join(system.split()), rule[:48])
            self.assertIn("insufficient_evidence", system)

    def test_the_placeholder_is_unmistakable(self):
        """It stands where a real citation goes. Rendered with ordinary-looking
        ids it would read as a real evidence item, and somebody would quote it
        back as one."""
        text, _ = render("SME_MANUFACTURING_V1")
        self.assertIn("«id»", text)
        self.assertIn("EVIDENCE BLOCK IS CASE-SPECIFIC", text)

    def test_the_scored_count_comes_from_the_aggregation(self):
        """Not from the file: the SME model keeps six hidden project silos, and
        counting rows in the file would report 84 parameters as live."""
        raw = self.config("SME_MANUFACTURING_V1")
        in_file = sum(len(s["parameters"]) for s in raw["silos"])
        _, records = render("SME_MANUFACTURING_V1")
        live = sum(1 for r in records["parameters"] if r["scored"])
        self.assertEqual(in_file, 84)
        self.assertEqual(live, 69)
        self.assertEqual(len(records["parameters"]), in_file,
                         "a hidden parameter must still be rendered, marked")


if __name__ == "__main__":
    unittest.main()
