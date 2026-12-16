"""The eval harness and its gate.

Two claims are load-bearing and both are tested here.

**A contaminated label is labelled as such.** If the analyst read "option B,
confidence 0.91" before deciding, agreement partly measures the model agreeing
with itself. The harness reports every metric twice -- all labels and the
blind-reviewed subset -- and says so in `caveats`, on the face of the report,
because a number whose limits are recorded elsewhere gets quoted without them.

**The gate fails.** A gate that passes on no data, on a tiny set, or on a
per-parameter collapse hidden by a flat overall figure would be worse than no
gate, because it would be believed.
"""
import os
import sys
import unittest

from tests.helpers import ROOT, seed_users

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import db, eval_service, service
from api.service import NotFound, ServiceError
from evals import Label, Outcome, build_report, compare_reports
from evals.metrics import AGREEMENT_TOLERANCE
from seed_db import seed

NOW = "2026-08-29T10:00:00Z"
DECISIONS = [("GOVERNANCE", "C"), ("COMPETITIVE_POSITION", "B"),
             ("ADVERSE_DEVELOPMENTS", "A"), ("MANAGEMENT_EXPERIENCE", "B"),
             ("CUSTOMER_CONCENTRATION", "B"), ("ACCOUNT_CONDUCT", "B")]
ORDER = ("A", "B", "C", "D")


def decided_case():
    conn = db.open_db(":memory:")
    case_id = seed(conn)
    seed_users(conn)
    for code, option in DECISIONS:
        service.record_decision(conn, case_id, code, "modify", option,
                                "analyst.sshah", "", NOW)
    return conn, case_id


def label(**overrides):
    base = dict(case_id="C1", parameter_code="GOVERNANCE",
                recommended_option="B", recommended_state="answered",
                decided_option="B", decided_state="answered",
                decision="accept", model_confidence=0.9,
                option_order=ORDER)
    base.update(overrides)
    return Label(**base)


# ── what a label means ───────────────────────────────────────────────────────
class Outcomes(unittest.TestCase):
    def test_the_same_option_is_agreement(self):
        self.assertIs(label().outcome, Outcome.AGREED)

    def test_a_different_option_is_a_change(self):
        self.assertIs(label(decided_option="D").outcome, Outcome.CHANGED)

    def test_a_model_decline_the_analyst_answered(self):
        self.assertIs(label(recommended_state="insufficient_evidence",
                            recommended_option=None).outcome,
                      Outcome.ANSWERED_A_DECLINE)

    def test_an_analyst_decline_of_a_recommendation(self):
        self.assertIs(label(decided_state="insufficient_evidence",
                            decided_option=None).outcome,
                      Outcome.DECLINED_A_RECOMMENDATION)

    def test_both_declining_is_its_own_outcome(self):
        self.assertIs(label(recommended_state="insufficient_evidence",
                            recommended_option=None,
                            decided_state="insufficient_evidence",
                            decided_option=None).outcome,
                      Outcome.BOTH_DECLINED)

    def test_no_recommendation_at_all(self):
        self.assertIs(label(recommended_state=None,
                            recommended_option=None).outcome,
                      Outcome.NO_RECOMMENDATION)

    def test_option_distance_uses_the_configured_order(self):
        """One step off is a different failure from three steps off."""
        self.assertEqual(label(decided_option="C").option_distance, 1)
        self.assertEqual(label(decided_option="D").option_distance, 2)
        self.assertIsNone(label().option_distance)

    def test_a_label_is_contaminated_by_default(self):
        """Never inferred. Assuming otherwise would overstate every agreement
        figure the harness reports."""
        self.assertFalse(label().blind_reviewed)


class Agreement(unittest.TestCase):
    """Declines are excluded from agreement and reported on their own.

    Counting a decline as disagreement would punish the model for the behaviour
    the design wants most. Counting it as agreement would hide an over-declining
    model, which is safe and useless.
    """

    def report(self, labels):
        return build_report("S", NOW, labels)

    def test_declines_do_not_count_either_way(self):
        report = self.report([
            label(), label(decided_option="D"),
            label(recommended_state="insufficient_evidence",
                  recommended_option=None),
        ])
        totals = report.overall_all
        self.assertEqual(totals.labels, 3)
        self.assertEqual(totals.comparable, 2)
        self.assertEqual(totals.agreement, 0.5)
        self.assertEqual(totals.answered_a_decline, 1)

    def test_an_over_declining_model_shows_up_as_a_decline_rate(self):
        labels = [label(decided_state="insufficient_evidence",
                        decided_option=None) for _ in range(4)]
        totals = self.report(labels).overall_all
        self.assertIsNone(totals.agreement)
        self.assertEqual(totals.decline_rate, 1.0)

    def test_agreement_is_none_rather_than_zero_when_nothing_compares(self):
        """Zero would read as a total failure. None reads as no measurement."""
        self.assertIsNone(self.report([]).overall_all.agreement)

    def test_citation_validity_aggregates_across_labels(self):
        totals = self.report([label(citations=4, citations_verified=3),
                              label(citations=2, citations_verified=2)]
                             ).overall_all
        self.assertEqual(totals.citations, 6)
        self.assertEqual(totals.citation_validity, round(5 / 6, 4))

    def test_downgrades_are_counted_per_label_not_per_failure(self):
        totals = self.report([
            label(validation_failures=("a", "b")), label(),
        ]).overall_all
        self.assertEqual(totals.labels_with_a_downgrade, 1)


class ContaminationIsStated(unittest.TestCase):
    def test_a_set_with_no_blind_labels_says_so_loudly(self):
        report = build_report("S", NOW, [label(), label()])
        self.assertTrue(any("NO LABEL IN THIS SET WAS BLIND-REVIEWED" in c
                            for c in report.caveats))
        self.assertTrue(any("upper bound" in c for c in report.caveats))

    def test_a_partly_blind_set_says_which_figures_are_defensible(self):
        report = build_report("S", NOW, [
            label(blind_reviewed=True), label(), label()])
        self.assertEqual(report.overall_blind.labels, 1)
        self.assertEqual(report.overall_all.labels, 3)
        self.assertTrue(any("1 of 3 labels were blind-reviewed" in c
                            for c in report.caveats))

    def test_blind_metrics_are_computed_over_the_subset_only(self):
        report = build_report("S", NOW, [
            label(blind_reviewed=True, decided_option="D"),   # a change
            label(), label(),                                  # agreements
        ])
        self.assertEqual(report.overall_all.agreement, round(2 / 3, 4))
        self.assertEqual(report.overall_blind.agreement, 0.0)

    def test_a_small_set_says_it_cannot_gate(self):
        report = build_report("S", NOW, [label() for _ in range(4)])
        self.assertTrue(any("too small to gate" in c for c in report.caveats))

    def test_a_set_spanning_config_versions_says_so(self):
        report = build_report("S", NOW, [label()],
                              config_hashes=["aaa", "bbb"])
        self.assertTrue(any("config versions" in c for c in report.caveats))

    def test_an_empty_set_says_nothing_can_be_gated_on_it(self):
        report = build_report("S", NOW, [])
        self.assertTrue(any("Nothing can be gated" in c for c in report.caveats))

    def test_a_thin_parameter_is_named(self):
        report = build_report("S", NOW, [label()])
        self.assertTrue(any("GOVERNANCE" in c and "noise" in c
                            for c in report.caveats))


# ── the gate ─────────────────────────────────────────────────────────────────
def synthetic(agreement, comparable=60, citation=0.95, blind=True,
              per_parameter=None, notch=None):
    """A report shaped like the real one, so compare_reports is tested against
    the structure it actually receives."""
    totals = {
        "labels": comparable, "comparable": comparable,
        "agreed": int(agreement * comparable),
        "changed": comparable - int(agreement * comparable),
        "answered_a_decline": 0, "declined_a_recommendation": 0,
        "both_declined": 0, "no_recommendation": 0,
        "agreement": agreement, "citations": 100, "citations_verified": 95,
        "citation_validity": citation, "mean_option_distance": 1.0,
        "decline_rate": 0.0, "labels_with_a_downgrade": 0,
    }
    empty = dict(totals, labels=0, comparable=0, agreement=None,
                 citation_validity=None)
    return {
        "set_id": "S", "generated_at": NOW, "config_hashes": ["h"],
        "prompt_versions": ["assess.v1"], "model_ids": ["m"],
        "overall": {"all": totals, "blind": totals if blind else empty},
        "per_parameter": per_parameter or [],
        "notch_impact": notch or {"mean_abs_notches": 0.2,
                                  "cases_moving_a_grade": 1,
                                  "cases_measured": 20},
        "caveats": [],
    }


class TheGateFails(unittest.TestCase):
    def test_an_unchanged_report_passes(self):
        result = compare_reports(synthetic(0.80), synthetic(0.80))
        self.assertTrue(result.passed)
        self.assertEqual(result.regressions, [])

    def test_a_drop_in_agreement_past_tolerance_fails(self):
        result = compare_reports(synthetic(0.80), synthetic(0.70))
        self.assertFalse(result.passed)
        self.assertTrue(any("agreement" in r for r in result.regressions))

    def test_a_drop_inside_tolerance_passes(self):
        """A set of 40 moves 2.5% when one label flips. A gate that fires on
        that gets switched off within a week."""
        result = compare_reports(
            synthetic(0.80), synthetic(0.80 - AGREEMENT_TOLERANCE / 2))
        self.assertTrue(result.passed)

    def test_an_improvement_is_reported_not_gated(self):
        result = compare_reports(synthetic(0.80), synthetic(0.90))
        self.assertTrue(result.passed)
        self.assertTrue(result.improvements)

    def test_a_drop_in_citation_validity_fails(self):
        result = compare_reports(synthetic(0.80, citation=0.95),
                                 synthetic(0.80, citation=0.80))
        self.assertFalse(result.passed)
        self.assertTrue(any("citation" in r for r in result.regressions))

    def test_a_candidate_with_no_comparable_labels_fails(self):
        """A gate that passes on no data is not a gate."""
        result = compare_reports(synthetic(0.80), synthetic(0.80, comparable=0,
                                                            blind=False))
        self.assertFalse(result.passed)
        self.assertTrue(any("nothing was measured" in r
                            for r in result.regressions))

    def test_more_cases_moving_a_grade_fails_even_at_flat_agreement(self):
        """The whole reason notch impact is measured: per-parameter agreement can
        look unchanged while the rating moves."""
        result = compare_reports(
            synthetic(0.80, notch={"mean_abs_notches": 0.2,
                                   "cases_moving_a_grade": 1,
                                   "cases_measured": 20}),
            synthetic(0.80, notch={"mean_abs_notches": 0.2,
                                   "cases_moving_a_grade": 6,
                                   "cases_measured": 20}))
        self.assertFalse(result.passed)
        self.assertTrue(any("different grade" in r for r in result.regressions))

    def test_a_worse_mean_notch_impact_fails(self):
        result = compare_reports(
            synthetic(0.80, notch={"mean_abs_notches": 0.2,
                                   "cases_moving_a_grade": 1,
                                   "cases_measured": 20}),
            synthetic(0.80, notch={"mean_abs_notches": 0.9,
                                   "cases_moving_a_grade": 1,
                                   "cases_measured": 20}))
        self.assertFalse(result.passed)
        self.assertTrue(any("notch" in r for r in result.regressions))

    def test_a_per_parameter_collapse_hidden_by_a_flat_overall_fails(self):
        def params(agreement):
            block = {"labels": 20, "comparable": 20, "agreement": agreement,
                     "agreed": 0, "changed": 0, "answered_a_decline": 0,
                     "declined_a_recommendation": 0, "both_declined": 0,
                     "no_recommendation": 0, "citations": 0,
                     "citations_verified": 0, "citation_validity": None,
                     "mean_option_distance": None, "decline_rate": 0.0,
                     "labels_with_a_downgrade": 0}
            return [{"parameter_code": "GOVERNANCE", "all": block,
                     "blind": block}]
        result = compare_reports(
            synthetic(0.80, per_parameter=params(0.90)),
            synthetic(0.80, per_parameter=params(0.60)))
        self.assertFalse(result.passed)
        self.assertTrue(any("GOVERNANCE agreement fell" in r
                            for r in result.regressions))

    def test_a_thin_parameter_does_not_trip_the_collapse_check(self):
        def params(agreement, comparable):
            block = {"labels": comparable, "comparable": comparable,
                     "agreement": agreement, "agreed": 0, "changed": 0,
                     "answered_a_decline": 0, "declined_a_recommendation": 0,
                     "both_declined": 0, "no_recommendation": 0,
                     "citations": 0, "citations_verified": 0,
                     "citation_validity": None, "mean_option_distance": None,
                     "decline_rate": 0.0, "labels_with_a_downgrade": 0}
            return [{"parameter_code": "GOVERNANCE", "all": block,
                     "blind": block}]
        result = compare_reports(
            synthetic(0.80, per_parameter=params(1.0, 3)),
            synthetic(0.80, per_parameter=params(0.0, 3)))
        self.assertTrue(result.passed)

    def test_the_gate_says_when_it_had_to_use_contaminated_labels(self):
        result = compare_reports(synthetic(0.80, blind=False),
                                 synthetic(0.80, blind=False))
        self.assertTrue(any("no blind-reviewed labels" in n
                            for n in result.notes))


# ── the frozen set ───────────────────────────────────────────────────────────
class FrozenSets(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = decided_case()
        self.set_id = eval_service.create_set(
            self.conn, "corp v1", "", "admin.a", NOW)["id"]

    def test_membership_is_recorded_with_who_added_it(self):
        out = eval_service.add_members(self.conn, self.set_id, self.case_id,
                                       "admin.a", NOW)
        self.assertEqual(len(out["members"]), len(DECISIONS))
        self.assertEqual(out["members"][0]["added_by"], "admin.a")

    def test_only_decided_parameters_can_be_labelled(self):
        with self.assertRaises(ServiceError) as caught:
            eval_service.add_members(self.conn, self.set_id, self.case_id,
                                     "admin.a", NOW,
                                     parameter_codes=["TOL_TNW"])
        self.assertEqual(caught.exception.code, "no_decision")

    def test_a_blind_label_must_name_its_reviewer(self):
        """An unattributed claim that a review was blind is not evidence that it
        was."""
        with self.assertRaises(ServiceError) as caught:
            eval_service.add_members(self.conn, self.set_id, self.case_id,
                                     "admin.a", NOW, blind_reviewed=True)
        self.assertEqual(caught.exception.code, "reviewer_required")

    def test_a_blind_label_is_recorded_as_blind(self):
        out = eval_service.add_members(
            self.conn, self.set_id, self.case_id, "admin.a", NOW,
            blind_reviewed=True, reviewed_by="head.c")
        self.assertEqual(out["blind_count"], len(DECISIONS))
        labels = eval_service.labels_for(self.conn, self.set_id)
        self.assertTrue(all(l.blind_reviewed for l in labels))

    def test_freezing_an_empty_set_is_refused(self):
        """It would create a gate that always passes."""
        with self.assertRaises(ServiceError) as caught:
            eval_service.freeze_set(self.conn, self.set_id, "admin.a", NOW)
        self.assertEqual(caught.exception.code, "empty_set")

    def test_a_frozen_set_refuses_new_members(self):
        """A set that moves under a gate cannot tell a worse model from a harder
        set."""
        eval_service.add_members(self.conn, self.set_id, self.case_id,
                                 "admin.a", NOW)
        eval_service.freeze_set(self.conn, self.set_id, "admin.a", NOW)
        conn2 = self.conn
        case2 = seed(conn2) if False else self.case_id
        with self.assertRaises(ServiceError) as caught:
            eval_service.add_members(conn2, self.set_id, case2, "admin.a", NOW,
                                     parameter_codes=["GOVERNANCE"])
        self.assertEqual(caught.exception.code, "set_frozen")

    def test_a_frozen_set_refuses_deletion_at_the_database(self):
        eval_service.add_members(self.conn, self.set_id, self.case_id,
                                 "admin.a", NOW)
        eval_service.freeze_set(self.conn, self.set_id, "admin.a", NOW)
        with self.assertRaises(Exception):
            self.conn.execute("DELETE FROM eval_set_member WHERE set_id = ?",
                              (self.set_id,))

    def test_a_frozen_set_cannot_be_unfrozen(self):
        eval_service.add_members(self.conn, self.set_id, self.case_id,
                                 "admin.a", NOW)
        eval_service.freeze_set(self.conn, self.set_id, "admin.a", NOW)
        with self.assertRaises(Exception):
            self.conn.execute("UPDATE eval_set SET frozen_at = NULL WHERE id = ?",
                              (self.set_id,))

    def test_freezing_twice_is_refused(self):
        eval_service.add_members(self.conn, self.set_id, self.case_id,
                                 "admin.a", NOW)
        eval_service.freeze_set(self.conn, self.set_id, "admin.a", NOW)
        with self.assertRaises(ServiceError) as caught:
            eval_service.freeze_set(self.conn, self.set_id, "admin.a", NOW)
        self.assertEqual(caught.exception.code, "already_frozen")

    def test_an_unknown_set_is_not_found(self):
        with self.assertRaises(NotFound):
            eval_service.get_set(self.conn, "EVS-nope")


class RunsAndTheBaseline(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = decided_case()
        self.set_id = eval_service.create_set(
            self.conn, "corp v1", "", "admin.a", NOW)["id"]
        eval_service.add_members(self.conn, self.set_id, self.case_id,
                                 "admin.a", NOW)

    def test_a_run_reports_labels_from_stored_state(self):
        out = eval_service.run(self.conn, self.set_id, "admin.a", NOW)
        self.assertEqual(out["report"]["overall"]["all"]["labels"],
                         len(DECISIONS))

    def test_a_run_is_append_only(self):
        eval_service.run(self.conn, self.set_id, "admin.a", NOW)
        with self.assertRaises(Exception):
            self.conn.execute("UPDATE eval_run SET report_json = '{}'")

    def test_only_one_baseline_at_a_time(self):
        first = eval_service.run(self.conn, self.set_id, "admin.a", NOW,
                                 as_baseline=True)["run_id"]
        second = eval_service.run(self.conn, self.set_id, "admin.a",
                                  "2026-08-29T11:00:00Z",
                                  as_baseline=True)["run_id"]
        self.assertEqual(eval_service.baseline(self.conn, self.set_id)["run_id"],
                         second)
        self.assertNotEqual(first, second)

    def test_the_gate_needs_a_baseline(self):
        candidate = eval_service.run(self.conn, self.set_id, "admin.a", NOW)
        with self.assertRaises(ServiceError) as caught:
            eval_service.gate(self.conn, self.set_id, candidate["run_id"])
        self.assertEqual(caught.exception.code, "no_baseline")

    def test_the_gate_compares_a_candidate_to_the_baseline(self):
        eval_service.run(self.conn, self.set_id, "admin.a", NOW,
                         as_baseline=True)
        candidate = eval_service.run(self.conn, self.set_id, "admin.a",
                                     "2026-08-29T11:00:00Z")
        result = eval_service.gate(self.conn, self.set_id, candidate["run_id"])
        self.assertTrue(result["passed"])
        self.assertEqual(result["candidate_run_id"], candidate["run_id"])

    def test_a_run_from_another_set_is_refused(self):
        eval_service.run(self.conn, self.set_id, "admin.a", NOW,
                         as_baseline=True)
        other = eval_service.create_set(self.conn, "other", "", "admin.a",
                                        NOW)["id"]
        eval_service.add_members(self.conn, other, self.case_id, "admin.a", NOW)
        stranger = eval_service.run(self.conn, other, "admin.a", NOW)
        with self.assertRaises(ServiceError) as caught:
            eval_service.gate(self.conn, self.set_id, stranger["run_id"])
        self.assertEqual(caught.exception.code, "wrong_set")


class NotchImpact(unittest.TestCase):
    """The number that matters. Per-parameter agreement can look fine while the
    rating moves."""

    def setUp(self):
        self.conn, self.case_id = decided_case()
        self.set_id = eval_service.create_set(
            self.conn, "corp v1", "", "admin.a", NOW)["id"]
        eval_service.add_members(self.conn, self.set_id, self.case_id,
                                 "admin.a", NOW)

    def test_it_compares_the_ai_answers_against_the_analyst_answers(self):
        impact = eval_service.notch_impact(self.conn, self.set_id)
        self.assertEqual(impact["cases_measured"], 1)
        case = impact["cases"][0]
        self.assertEqual(case["case_id"], self.case_id)
        self.assertIsNotNone(case["analyst_grade"])

    def test_numeric_parameters_are_not_attributed_to_the_model(self):
        """They never came from a model, so swapping in "the AI's answer" for
        them would measure the engine against itself."""
        import inspect
        source = inspect.getsource(eval_service.notch_impact)
        self.assertIn("numeric_derived", source)

    def test_the_two_sides_are_computed_from_different_answers(self):
        """The measurement has to be live rather than comparing a case to itself.

        The grade cannot be used for this on the fixture: CAP_AUDIT_QUALIFIED
        pins both sides to BBB whatever the qualitative answers are, which is
        exactly why the report carries the base score as well.
        """
        case = eval_service.notch_impact(self.conn, self.set_id)["cases"][0]
        self.assertIsNotNone(case["analyst_base_score"])
        self.assertNotEqual(case["analyst_base_score"], case["ai_base_score"],
                            "the AI side is reading the analyst's answers")

    def test_a_changed_analyst_decision_moves_the_analyst_side(self):
        before = eval_service.notch_impact(self.conn, self.set_id)["cases"][0]
        service.record_decision(self.conn, self.case_id, "GOVERNANCE", "modify",
                                "A", "analyst.sshah", "",
                                "2026-08-29T12:00:00Z")
        after = eval_service.notch_impact(self.conn, self.set_id)["cases"][0]
        self.assertNotEqual(before["analyst_base_score"],
                            after["analyst_base_score"])
        self.assertEqual(before["ai_base_score"], after["ai_base_score"],
                         "the AI side must not move when a decision changes")

    def test_a_grade_pinned_by_a_cap_still_reports_its_score_gap(self):
        case = eval_service.notch_impact(self.conn, self.set_id)["cases"][0]
        self.assertEqual(case["notches"], 0)
        self.assertNotEqual(case["analyst_base_score"], case["ai_base_score"])


class TheScriptDoesNotShadowThePackage(unittest.TestCase):
    """`scripts/` is on sys.path for the seeder and the tests, so a module there
    called `evals` shadows the `evals` package and every import of it fails.
    That happened on the first run."""

    def test_no_script_shares_a_name_with_a_top_level_package(self):
        packages = {name for name in os.listdir(ROOT)
                    if os.path.isdir(os.path.join(ROOT, name))
                    and os.path.exists(os.path.join(ROOT, name, "__init__.py"))}
        scripts = {name[:-3] for name in os.listdir(os.path.join(ROOT, "scripts"))
                   if name.endswith(".py")}
        clash = packages & scripts
        self.assertEqual(clash, set(), "scripts shadowing packages: %s" % clash)


if __name__ == "__main__":
    unittest.main()
