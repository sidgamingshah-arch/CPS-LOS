"""End-to-end regression over the Acme fixture, plus the replay guarantee.

The replay test is the one that catches an accidental engine change: it recomputes
a stored rating from stored inputs and fails on any drift. In CI it would run over
every persisted rating_result; here it runs over the fixture case and a stored
golden snapshot.
"""
import json
import os
import unittest

from tests.helpers import ROOT, corp_config, raw_config
import sys
sys.path.insert(0, os.path.join(ROOT, "fixtures"))
import acme_case as fx

from assessment import AssessmentMode, ScriptedClient, assess_case
from financials.accounts import ACCOUNTS
from financials.confirm import (
    confirm_submission, numeric_answers, numeric_derivations, rule_variables_from,
)
from financials.contract import parse_submission
from financials.gates import GateContext, Severity, run_gates
from ledger import (
    DocPage, Document, EvidenceItem, EvidenceKind, LedgerStore, SourceRef, SourceTier,
)
from rating_engine import compute
from rating_engine.models import ParameterAnswer, ParamState, ScorecardInputs

SNAPSHOT = os.path.join(ROOT, "tests", "golden", "acme_rating.json")


def build_case():
    store = LedgerStore()
    case = store.for_case(fx.CASE["case_id"])
    for doc in fx.DOCUMENTS:
        case.add_document(Document(
            doc["id"], fx.CASE["case_id"], fx.CASE["entity_id"], doc["doc_type"],
            doc["filename"], "h:%s" % doc["id"]))
    for doc_id, page_no, ref_id, text in fx.PAGES:
        case.add_page(DocPage("PG-%s-%d" % (doc_id, page_no), doc_id, page_no, text))
        case.add_source_ref(SourceRef(ref_id, fx.CASE["case_id"], "doc",
                                      document_id=doc_id, page_no=page_no))
    for eid, kind, claim, quote, ref, tier, doc_type, observed in fx.EVIDENCE:
        case.add_evidence(EvidenceItem(
            eid, fx.CASE["case_id"], fx.CASE["entity_id"], EvidenceKind(kind),
            claim, quote, ref, SourceTier(tier), doc_type, observed_date=observed))
    return case


def run_pipeline(manual=False):
    config = corp_config()
    raw = raw_config()
    case = build_case()

    submission = parse_submission(fx.EXTRACTED_PROPOSAL)
    period = submission.latest

    required = set()
    for _, p in config.all_parameters:
        required |= set(p.required_accounts)
    findings = run_gates(GateContext(
        submission=submission, case_entity=fx.CASE["entity"],
        required_accounts=required, expected_basis="consolidated",
        known_source_refs=case.source_ref_ids(),
        assessment_date=fx.CASE["assessment_date"]))

    confirmation = confirm_submission(submission, "analyst.sshah",
                                      fx.ANALYST_CORRECTIONS)
    values = confirmation.values(period.period_end)
    rule_vars = dict(fx.RULE_VARIABLES)
    rule_vars.update(rule_variables_from(confirmation, period.period_end,
                                         fx.CASE["assessment_date"]))

    params = [p for _, p in config.all_parameters]
    num = numeric_answers(params, values)
    analyst = {c: ParameterAnswer(ParamState.ANSWERED, o)
               for c, o in fx.ANALYST_ANSWERS.items()}

    assessments = assess_case(
        config=config, raw_config=raw, case_ledger=case,
        borrower_name=fx.CASE["borrower_name"],
        assessment_date=fx.CASE["assessment_date"],
        client=None if manual else ScriptedClient(fx.MODEL_RESPONSES),
        mode=AssessmentMode.MANUAL if manual else AssessmentMode.AI_ASSISTED,
        numeric_answers=num, analyst_answers=analyst, rule_variables=rule_vars)

    answers = {c: a.as_answer() for c, a in assessments.items()}
    result = compute(config, ScorecardInputs(answers, rule_vars))
    return {"findings": findings, "confirmation": confirmation,
            "derivations": numeric_derivations(params, values),
            "assessments": assessments, "result": result, "config": config,
            "rule_vars": rule_vars}


class Pipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pipe = run_pipeline()

    def test_gates_pass_on_the_reference_case(self):
        self.assertEqual([f for f in self.pipe["findings"]
                          if f.severity is Severity.REJECT], [])

    def test_the_extraction_error_is_corrected_at_confirmation(self):
        corrections = self.pipe["confirmation"].corrections
        self.assertEqual(len(corrections), 1)
        self.assertIn("EBITDA", corrections[0])
        line = next(l for l in self.pipe["confirmation"].lines
                    if l.account_code == "EBITDA")
        self.assertEqual(line.proposed_value, 6420.0)
        self.assertEqual(line.corrected_by, "analyst.sshah")
        # both figures retained -- this is what makes accuracy measurable
        self.assertEqual(line.canonical_value, 624_00_000000)

    def test_every_confirmed_figure_is_page_anchored(self):
        for line in self.pipe["confirmation"].lines:
            if line.reported:
                self.assertTrue(line.source_ref_id, line.account_code)

    def test_numeric_parameters_resolve_from_confirmed_values(self):
        derivations = self.pipe["derivations"]
        self.assertEqual(derivations["TOL_TNW"].option_code, "B")
        self.assertEqual(derivations["DEBT_EBITDA"].option_code, "C")
        self.assertEqual(derivations["CURRENT_RATIO"].option_code, "B")
        for code, res in derivations.items():
            self.assertEqual(res.outcome.value, "resolved", code)

    def test_the_fabricated_quote_is_caught(self):
        governance = self.pipe["assessments"]["GOVERNANCE"]
        self.assertIs(governance.state, ParamState.INSUFFICIENT_EVIDENCE)
        self.assertTrue(any("quote_unverified" in s for s in governance.signals))
        self.assertTrue(governance.review_required)

    def test_high_model_confidence_does_not_rescue_a_bad_answer(self):
        """0.91 confidence, and the chain still downgrades it."""
        governance = self.pipe["assessments"]["GOVERNANCE"]
        self.assertEqual(governance.model_confidence, 0.91)
        self.assertIsNone(governance.recommended_option)

    def test_model_declining_is_honoured(self):
        adverse = self.pipe["assessments"]["ADVERSE_DEVELOPMENTS"]
        self.assertIs(adverse.state, ParamState.INSUFFICIENT_EVIDENCE)
        self.assertIn("model_returned_insufficient", adverse.signals)

    def test_a_clean_parameter_passes(self):
        mgmt = self.pipe["assessments"]["MANAGEMENT_EXPERIENCE"]
        self.assertIs(mgmt.state, ParamState.ANSWERED)
        self.assertEqual(mgmt.recommended_option, "B")
        self.assertEqual(sorted(mgmt.cited_evidence_ids), ["EV-01", "EV-02"])

    def test_knockout_operand_is_supplied_from_the_financials(self):
        self.assertIn("tangible_net_worth", self.pipe["rule_vars"])
        self.assertFalse(any(b.code == "unresolved_rule"
                             for b in self.pipe["result"].blockers),
                         self.pipe["result"].blockers)

    def test_rating_is_computed_but_not_publishable(self):
        result = self.pipe["result"]
        self.assertEqual(result.final_grade, "BBB")
        self.assertFalse(result.publishable)
        codes = {b.code for b in result.blockers}
        self.assertIn("insufficient_evidence", codes)
        self.assertIn("insufficient_coverage", codes)

    def test_materiality_is_computed_for_answered_parameters(self):
        materialities = {c: a.materiality_notches
                         for c, a in self.pipe["assessments"].items()
                         if a.state is ParamState.ANSWERED}
        self.assertTrue(materialities)
        self.assertTrue(any(v > 0 for v in materialities.values()),
                        "no parameter moves the rating; materiality is not working")

    def test_audit_trail_covers_every_applied_step(self):
        steps = self.pipe["result"].steps
        self.assertTrue(any(s.step == 2 for s in steps))
        self.assertTrue(any(s.step == 5 for s in steps))
        self.assertTrue(any(s.step == 10 for s in steps))
        for step in steps:
            self.assertIsNotNone(step.name)


class ManualMode(unittest.TestCase):
    def test_manual_mode_makes_no_llm_call_and_still_rates(self):
        client = ScriptedClient(fx.MODEL_RESPONSES)
        config = corp_config()
        case = build_case()
        submission = parse_submission(fx.EXTRACTED_PROPOSAL)
        confirmation = confirm_submission(submission, "a", fx.ANALYST_CORRECTIONS)
        values = confirmation.values("2025-03-31")
        params = [p for _, p in config.all_parameters]
        analyst = {c: ParameterAnswer(ParamState.ANSWERED, "B")
                   for _, p in config.all_parameters
                   for c in [p.parameter_code]
                   if p.kind.value != "numeric_derived"}
        rule_vars = dict(fx.RULE_VARIABLES)
        rule_vars.update(rule_variables_from(confirmation, "2025-03-31",
                                             fx.CASE["assessment_date"]))
        assessments = assess_case(
            config=config, raw_config=raw_config(), case_ledger=case,
            borrower_name=fx.CASE["borrower_name"],
            assessment_date=fx.CASE["assessment_date"], client=client,
            mode=AssessmentMode.MANUAL,
            numeric_answers=numeric_answers(params, values),
            analyst_answers=analyst, rule_variables=rule_vars)

        self.assertEqual(client.calls, [], "manual mode must not call the model")
        result = compute(config, ScorecardInputs(
            {c: a.as_answer() for c, a in assessments.items()}, rule_vars))
        self.assertIsNotNone(result.final_grade)
        self.assertTrue(result.publishable, result.blockers)


class Replay(unittest.TestCase):
    """Recompute a stored rating from stored inputs; any drift fails the build."""

    def test_stored_rating_replays_identically(self):
        run = run_pipeline()
        result = run["result"]
        config = run["config"]
        actual = {
            "config_hash": config.config_hash,
            "base_score": round(result.base_score, 9),
            "base_grade": result.base_grade,
            "final_grade": result.final_grade,
            "pd": result.pd,
            "silo_scores": {k: (None if v is None else round(v, 9))
                            for k, v in result.silo_scores.items()},
            "blocker_codes": sorted(b.code for b in result.blockers),
            "steps": [[s.step, s.name, str(s.before), str(s.after)]
                      for s in result.steps],
        }
        if not os.path.exists(SNAPSHOT):
            os.makedirs(os.path.dirname(SNAPSHOT), exist_ok=True)
            with open(SNAPSHOT, "w", encoding="utf-8") as fh:
                json.dump(actual, fh, indent=2, sort_keys=True)
            self.skipTest("golden snapshot created; re-run to assert against it")
        with open(SNAPSHOT, encoding="utf-8") as fh:
            expected = json.load(fh)
        self.assertEqual(actual, expected,
                         "rating drifted from the stored golden snapshot")

    def test_repeated_runs_are_byte_identical(self):
        a, b = run_pipeline()["result"], run_pipeline()["result"]
        self.assertEqual(a.base_score, b.base_score)
        self.assertEqual(a.final_grade, b.final_grade)
        self.assertEqual([(s.step, s.before, s.after) for s in a.steps],
                         [(s.step, s.before, s.after) for s in b.steps])


if __name__ == "__main__":
    unittest.main()


class Materiality(unittest.TestCase):
    """The two materiality numbers answer two different questions.

    Reporting 0 materiality for an unanswered parameter would say the opposite of
    the truth: those are exactly the parameters the rating is waiting on.
    """

    @classmethod
    def setUpClass(cls):
        cls.pipe = run_pipeline()

    def test_answered_parameters_carry_adjacent_step_risk(self):
        answered = {c: a for c, a in self.pipe["assessments"].items()
                    if a.state is ParamState.ANSWERED}
        self.assertTrue(answered)
        for code, a in answered.items():
            self.assertEqual(a.resolution_span_notches, 0, code)
        self.assertTrue(any(a.materiality_notches > 0 for a in answered.values()),
                        "no answered parameter moves the rating")

    def test_unanswered_parameters_carry_a_resolution_span(self):
        unanswered = {c: a for c, a in self.pipe["assessments"].items()
                      if a.state is not ParamState.ANSWERED}
        self.assertTrue(unanswered, "the fixture should leave some unanswered")
        for code, a in unanswered.items():
            self.assertEqual(a.materiality_notches, 0, code)
            self.assertGreater(
                a.resolution_span_notches, 0,
                "%s is unanswered but reports a zero span, which would tell the "
                "analyst it does not matter" % code)

    def test_span_is_the_best_to_worst_grade_distance(self):
        """Checked against an independent recomputation."""
        config = self.pipe["config"]
        rule_vars = self.pipe["rule_vars"]
        baseline = {c: a.as_answer() for c, a in self.pipe["assessments"].items()}
        for code, a in self.pipe["assessments"].items():
            if a.state is ParamState.ANSWERED:
                continue
            param = config.parameter(code)
            indices = []
            for opt in param.answer_options:
                probe = dict(baseline)
                probe[code] = ParameterAnswer(ParamState.ANSWERED, opt.code)
                result = compute(config, ScorecardInputs(probe, rule_vars))
                if result.final_grade is not None:
                    indices.append(config.grade_index(result.final_grade))
            self.assertEqual(a.resolution_span_notches,
                             max(indices) - min(indices), code)


class SnapshotMatchesTheLivePayload(unittest.TestCase):
    """One payload builder, not two.

    scripts/export_case.py used to build the payload a second way, and the two had
    already drifted: the snapshot carried no identity or web-candidate fields, so
    the page told a reader the borrower identity was unconfirmed on a case where
    the live app said otherwise.
    """

    def test_the_snapshot_uses_the_live_builder(self):
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        from build_frontend import snapshot_payload

        payload = snapshot_payload()
        for key in ("case", "parameters", "evidence", "assessments", "rating",
                    "whatif", "publish_readiness", "identity", "web_candidates"):
            self.assertIn(key, payload)

    def test_the_snapshot_carries_research_so_the_page_can_show_it(self):
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        from build_frontend import snapshot_payload

        payload = snapshot_payload()
        self.assertTrue(payload["identity"]["confirmed"])
        self.assertTrue(payload["web_candidates"])
        self.assertTrue(any(e["source_kind"] == "web"
                            for e in payload["evidence"]))

    def test_research_can_be_omitted(self):
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        from build_frontend import snapshot_payload

        payload = snapshot_payload(with_research=False)
        self.assertEqual(payload["web_candidates"], [])
