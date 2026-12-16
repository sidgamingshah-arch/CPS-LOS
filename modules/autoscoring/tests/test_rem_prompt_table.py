"""The methodology owner's exported prompt table, and the corrections to it.

The export is the provenance for `config/models/sme_manufacturing_v1.json`, so
these tests do two jobs: they hold the generator's defects fixed so a re-export
that still has them is caught, and they check that correcting them changes only
what it claims to.
"""
import csv
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import fix_rem_prompt_table as fixer  # noqa: E402

# The six PAST ratios are engine-derived -- computed from the confirmed
# submission on the direct reported figures -- so the export renders no prompt
# for them and the column says `derived`. The six FUTURE ones still go to a
# model, because projections are not in the financial submission at all.
DERIVED_RATIOS = (
    "FR_PAST_OP_MARGIN", "FR_PAST_INT_COVER", "FR_PAST_ROCE",
    "FR_PAST_TD_TNW", "FR_PAST_NCA_TD", "FR_PAST_TNW",
)
MODEL_SCORED_RATIOS = (
    "FR_FUT_OP_MARGIN", "FR_FUT_INT_COVER", "FR_FUT_ROCE",
    "FR_FUT_TD_TNW", "FR_FUT_NCA_TD", "FR_FUT_TNW",
)
FINANCIAL_RATIOS = DERIVED_RATIOS + MODEL_SCORED_RATIOS

# Optional in the export with no applicability condition stated anywhere.
# The converter reported them rather than guessing; the methodology owner then
# settled it -- leave them non-mandatory -- so they now AGREE with the export
# and the divergence list is empty. What is still missing is the condition,
# which is recorded as an assumption in the config.
SETTLED_OPTIONAL = ("BR_TECHNOLOGY", "AC_CHURN_UTIL", "AC_CMR",
                    "PIR_COST_OVERRUN", "PIR_TIME_OVERRUN")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = fixer.read_table()
        cls.config = fixer.read_config()
        cls.index = fixer.config_index(cls.config)
        cls.fixed, cls.corrections, cls.divergences = fixer.fix(
            cls.rows, cls.config)
        cls.by_code = {r["parameter_code"]: r for r in cls.fixed}
        cls.before = {r["parameter_code"]: r for r in cls.rows}

    def defect(self, name):
        return [c for c in self.corrections if c.defect == name]


class ParseIsLossless(Base):
    """The safety property. A corrected prompt differs from the original only
    where a correction was applied, never because re-rendering drifted."""

    def test_every_prompt_round_trips_byte_for_byte(self):
        for row in self.rows:
            parsed = fixer.parse(row["prompt_text"])
            self.assertEqual(fixer.render(parsed), row["prompt_text"],
                             row["parameter_code"])

    def test_a_row_with_no_corrections_is_untouched(self):
        touched = {c.parameter_code for c in self.corrections}
        clean = [c for c in self.by_code if c not in touched]
        self.assertTrue(clean, "expected some rows to need nothing")
        for code in clean:
            self.assertEqual(self.by_code[code]["prompt_text"],
                             self.before[code]["prompt_text"], code)

    def test_an_unknown_block_order_raises(self):
        with self.assertRaises(ValueError):
            fixer.parse("SYSTEM ROLE\nx\nCONTROLS\nApplicability: a. "
                        "Optional=False. b")

    def test_text_before_the_first_heading_raises(self):
        with self.assertRaises(ValueError):
            fixer.parse("loose text\nSYSTEM ROLE\nx")

    def test_controls_without_an_optional_field_raises(self):
        text = self.rows[0]["prompt_text"].replace("Optional=False.", "")
        with self.assertRaises(ValueError):
            fixer.parse(text)


class TheDefectsAreFixed(Base):
    def test_no_corrected_prompt_presents_a_formula_as_an_optionality_flag(self):
        """The headline defect: `Optional=Operating PBITDA / Net Sales`."""
        for code, row in self.by_code.items():
            controls = fixer.parse(row["prompt_text"])["controls"]
            self.assertIn(controls["optional"], ("True", "False"), code)

    def test_the_transposed_triple_is_put_back(self):
        codes = {c.parameter_code for c in self.defect("TRANSPOSED_TRIPLE")}
        self.assertEqual(len(codes), 15)
        row = self.by_code["FR_PAST_OP_MARGIN"]
        fields = fixer.parse(row["prompt_text"])["task_fields"]
        self.assertEqual(fields["Formula"], "Operating PBITDA / Net Sales")
        self.assertEqual(fields["Required accounts"],
                         "['Operating PBITDA', 'Net Sales']")
        self.assertEqual(fields["Basis"],
                         "past 3 years weighted 3:2:1 with conservative cap")

    def test_the_basis_placeholder_is_gone_everywhere(self):
        for code, row in self.by_code.items():
            self.assertNotIn(fixer.BASIS_PLACEHOLDER, row["prompt_text"], code)

    def test_the_formula_placeholder_is_gone_everywhere(self):
        for code, row in self.by_code.items():
            self.assertNotIn(fixer.FORMULA_PLACEHOLDER, row["prompt_text"],
                             code)

    def test_a_recovered_formula_reaches_the_formula_line(self):
        for row in self.rows:
            formula = row["optional"].strip()
            if formula in ("TRUE", "FALSE", ""):
                continue
            fields = fixer.parse(
                self.by_code[row["parameter_code"]]["prompt_text"])[
                    "task_fields"]
            self.assertEqual(fields["Formula"], formula,
                             row["parameter_code"])

    def test_two_competing_formulas_raise_rather_than_pick_one(self):
        row = dict(self.before["FF_BANK_REL"])
        row["prompt_text"] = row["prompt_text"].replace(
            "Formula: " + fixer.FORMULA_PLACEHOLDER,
            "Formula: something else entirely")
        with self.assertRaises(AssertionError):
            fixer.fix([row], self.config)

    def test_no_definition_merely_repeats_the_parameter_name(self):
        for code, row in self.by_code.items():
            fields = fixer.parse(row["prompt_text"])["task_fields"]
            if "Definition" not in fields:
                continue
            self.assertNotEqual(fields["Definition"].strip(),
                                row["parameter_name"].strip(), code)

    def test_the_definitions_come_from_the_shipped_config(self):
        self.assertEqual(len(self.defect("DEFINITION")), 49)
        for correction in self.defect("DEFINITION"):
            self.assertEqual(
                correction.after,
                self.index[correction.parameter_code][
                    "parameter_definition"].strip())

    def test_one_condition_is_spelled_one_way(self):
        spellings = set()
        for row in self.by_code.values():
            spellings.add(
                fixer.parse(row["prompt_text"])["controls"]["applicability"])
        self.assertNotIn("review case only", spellings)
        self.assertIn("review cases only", spellings)

    def test_the_optional_flag_matches_the_engines_own_notion(self):
        for code, row in self.by_code.items():
            expected = bool(self.index[code].get("allow_not_applicable"))
            controls = fixer.parse(row["prompt_text"])["controls"]
            self.assertEqual(controls["optional"] == "True", expected, code)
            self.assertEqual(row["optional"] == "TRUE", expected, code)

    def test_a_conditional_parameter_is_optional_again(self):
        """The export contradicted itself: an applicability condition with
        Optional=False. A parameter that applies only to review cases has to
        be answerable as not applicable."""
        for code in ("FR_FOREX", "FR_MEET_PROJ", "PPIR_MEET_PROJ"):
            self.assertEqual(self.before[code]["optional"], "FALSE", code)
            self.assertEqual(self.by_code[code]["optional"], "TRUE", code)


class WhoActuallyScoresIt(Base):
    def test_the_past_ratios_are_engine_derived_and_the_future_ones_are_not(self):
        """The methodology owner's direct-numbers instruction moved the six
        PAST ratios to the engine: a known formula over reported accounts is
        arithmetic, and arithmetic does not belong in a model call. The six
        FUTURE ones could not move -- the submission carries no projections --
        so they stay a measurement task, which is the honest split."""
        for code in DERIVED_RATIOS:
            self.assertEqual(self.by_code[code]["scored_by"], "derived", code)
            self.assertEqual(self.index[code]["parameter_type"],
                             "numeric_derived", code)
            self.assertTrue(self.index[code].get("formula"), code)
            self.assertTrue(self.index[code].get("required_accounts"), code)
        for code in MODEL_SCORED_RATIOS:
            self.assertEqual(self.by_code[code]["scored_by"], "llm", code)
            self.assertEqual(self.index[code]["parameter_type"],
                             "ai_measurement", code)

    def test_the_column_says_who_scores_each_one(self):
        """`scored_by` exists so a prompt is not run against a parameter that
        never reaches a model. Six now do not."""
        by = {r["scored_by"] for r in self.by_code.values()}
        self.assertEqual(by, {"llm", "derived"})
        derived = {c for c, r in self.by_code.items()
                   if r["scored_by"] == "derived"}
        self.assertEqual(derived, set(DERIVED_RATIOS))

    def test_a_measurement_parameter_is_not_called_qualitative(self):
        """A leverage ratio and a judgement about competition are both
        AI-scored and are not the same task. The prompt differs, and so does
        what the screen says about it."""
        kinds = {p["parameter_type"] for p in self.index.values()}
        self.assertEqual(kinds, {"ai_qualitative", "ai_measurement",
                                 "numeric_derived"})

    def test_the_hidden_column_names_the_parameters_nothing_scores(self):
        hidden = {c for c, r in self.by_code.items() if r["hidden"] == "TRUE"}
        expected = {p["parameter_code"]
                    for s in self.config["silos"] if s.get("hidden")
                    for p in s["parameters"]}
        self.assertEqual(hidden, expected)
        self.assertTrue(hidden, "the project branch should be hidden")
        self.assertTrue(all(c.startswith(("PIR_", "PPIR_")) for c in hidden),
                        sorted(hidden))


class TheExportAndTheConfigNowAgree(Base):
    def test_there_is_nothing_left_to_report(self):
        """Every optionality disagreement is settled, so the divergence list
        is empty. It is asserted empty rather than deleted: a re-export that
        disagrees again has to surface."""
        self.assertEqual([d.parameter_code for d in self.divergences], [])

    def test_the_five_are_optional_on_the_methodology_owners_decision(self):
        for code in SETTLED_OPTIONAL:
            self.assertTrue(self.index[code].get("allow_not_applicable"),
                            code)
            self.assertFalse(self.index[code]["mandatory"], code)

    def test_the_optional_flag_is_no_longer_corrected_on_those_five(self):
        flips = {c.parameter_code for c in self.corrections
                 if c.defect == "OPTIONAL_FLAG"}
        self.assertEqual(flips & set(SETTLED_OPTIONAL), set())

    def test_the_missing_condition_is_recorded_as_an_assumption(self):
        """They are optional and nothing says WHEN. An analyst deciding one is
        not applicable has nothing to point at, so the gap is on the record
        rather than only in a conversation."""
        joined = " ".join(self.config["_assumptions"])
        self.assertIn("FIVE PARAMETERS ARE OPTIONAL", joined)
        for code in SETTLED_OPTIONAL:
            self.assertIn(code, joined)

    def test_mandatory_and_allow_not_applicable_never_disagree(self):
        """They are one fact stated twice. Nothing in the engine reads
        `mandatory`, so a config claiming a parameter was mandatory while the
        engine accepted "not applicable" for it would show the claim on the
        screen and in the workbook and be wrong in both."""
        for code, param in self.index.items():
            self.assertNotEqual(bool(param["mandatory"]),
                                bool(param.get("allow_not_applicable")),
                                code)


class TheExportStillAgreesWithTheConfig(Base):
    """84 of 84 on both, when the table arrived. A re-export that disagrees is
    a change in methodology and should be looked at, not merged."""

    def test_the_same_84_parameters_in_the_same_silos(self):
        self.assertEqual(len(self.rows), 84)
        self.assertEqual(sorted(self.by_code), sorted(self.index))

    def test_every_sub_parameter_set_is_identical(self):
        for row in self.rows:
            theirs = json.loads(row["objective_sub_parameters_json"] or "[]")
            mine = self.index[row["parameter_code"]].get(
                "objective_sub_parameters") or []
            self.assertEqual(
                [(s["code"], s["name"], round(s["weight"], 6),
                  s.get("measurement", "")) for s in theirs],
                [(s["code"], s["name"], round(s["weight"], 6),
                  s.get("measurement", "")) for s in mine],
                row["parameter_code"])

    def test_every_option_set_is_identical(self):
        for row in self.rows:
            theirs = json.loads(row["answer_options_json"] or "[]")
            mine = self.index[row["parameter_code"]].get("answer_options") or []
            self.assertEqual(
                sorted((float(o["score"]), o["value_statement"])
                       for o in theirs),
                sorted((float(o["score"]), o["description"]) for o in mine),
                row["parameter_code"])


class TheWrittenTable(Base):
    def test_it_writes_the_extra_columns_after_optional(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "out.tsv")
            fixer.write_table(self.fixed, path)
            with open(path, encoding="utf-8", newline="") as handle:
                header = next(csv.reader(handle, delimiter="\t"))
        after = header.index("optional") + 1
        self.assertEqual(header[after:after + len(fixer.EXTRA_COLUMNS)],
                         list(fixer.EXTRA_COLUMNS))
        for name in fixer.COLUMNS:
            self.assertIn(name, header)

    def test_the_shipped_corrected_file_matches_what_the_script_produces(self):
        """It is generated. A hand-edit would be reverted by the next run."""
        import tempfile
        shipped = os.path.join(
            ROOT, "config", "models",
            "sme_manufacturing_v1.rem_prompts.corrected.tsv")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "out.tsv")
            fixer.write_table(self.fixed, path)
            with open(path, encoding="utf-8") as handle:
                produced = handle.read()
        with open(shipped, encoding="utf-8") as handle:
            self.assertEqual(handle.read(), produced)

    def test_the_report_names_every_defect_and_no_divergence(self):
        text = fixer.report(self.corrections, self.divergences)
        for defect in ("TRANSPOSED_TRIPLE", "MISPLACED_FORMULA",
                       "OPTIONAL_FLAG", "DEFINITION", "APPLICABILITY"):
            self.assertIn(defect, text)
        # The divergence SECTION is empty. The codes still appear elsewhere
        # in the report -- they have definition corrections like everything
        # else -- so the section is sliced out rather than searched whole.
        section = text.split("## Divergences")[1]
        self.assertIn("none", section)
        for code in SETTLED_OPTIONAL:
            self.assertNotIn(code, section)


if __name__ == "__main__":
    unittest.main()
