"""The validation chain, driven by deliberately bad model output.

The property under test throughout: the chain can DOWNGRADE an answer to
insufficient_evidence, but never upgrade one. Scripted model responses are what
make the adversarial cases testable at all.
"""
import unittest

from tests.helpers import corp_config, raw_config
from assessment.validation import validate_assessment
from ledger import (
    DocPage, Document, EvidenceItem, EvidenceKind, LedgerStore, SourceRef, SourceTier,
)
from rating_engine.models import ParamState

QUOTE = "The Board comprises nine directors, of whom four are independent."
PAGE_TEXT = "Board of Directors. " + QUOTE + " The company was incorporated in 2009."


def _ledger():
    store = LedgerStore()
    case = store.for_case("C1")
    case.add_document(Document("D1", "C1", "E1", "annual_report", "ar.pdf", "h"))
    case.add_page(DocPage("P1", "D1", 34, PAGE_TEXT))
    case.add_source_ref(SourceRef("SR-1", "C1", "doc", document_id="D1", page_no=34))
    case.add_source_ref(SourceRef("SR-2", "C1", "doc", document_id="D1", page_no=34))
    case.add_evidence(EvidenceItem(
        "EV-1", "C1", "E1", EvidenceKind.FACT, "board composition", QUOTE,
        "SR-1", SourceTier.AUDITED, "annual_report", observed_date="2025-06-30"))
    case.add_evidence(EvidenceItem(
        "EV-2", "C1", "E1", EvidenceKind.FACT, "incorporation",
        "The company was incorporated in 2009.", "SR-2", SourceTier.AUDITED,
        "annual_report", observed_date="2025-06-30"))
    case.add_evidence(EvidenceItem(
        "EV-OLD", "C1", "E1", EvidenceKind.FACT, "stale fact",
        "The company was incorporated in 2009.", "SR-2", SourceTier.AUDITED,
        "annual_report", observed_date="2019-01-01"))
    case.add_evidence(EvidenceItem(
        "EV-TABLOID", "C1", "E1", EvidenceKind.OPINION, "rumour",
        "Sources say the firm is in trouble.", "SR-2", SourceTier.UNVERIFIED,
        "reputable_news", observed_date="2026-01-01"))
    return case


EV_CONFIG = {
    "allowed_sources": ["annual_report"],
    "min_source_tier": 2,
    "lookback_period_months": 24,
    "minimum_evidence_items": 2,
}


class ValidationChain(unittest.TestCase):
    def setUp(self):
        self.case = _ledger()
        self.config = corp_config()
        self.param = self.config.parameter("GOVERNANCE")
        self.admissible = ["EV-1", "EV-2", "EV-OLD", "EV-TABLOID"]

    def _run(self, payload, ev_config=None):
        return validate_assessment(
            payload, self.param, ev_config or EV_CONFIG, self.admissible,
            self.case, assessment_date="2026-08-27")

    def _good(self, **over):
        payload = {
            "parameter_code": "GOVERNANCE", "status": "completed",
            "recommended_option": "B", "confidence": 0.8,
            "rationale": "Adequate.",
            "positive_evidence": ["EV-1", "EV-2"],
            "quotes": {"EV-1": QUOTE,
                       "EV-2": "The company was incorporated in 2009."},
        }
        payload.update(over)
        return payload

    # -- happy path -------------------------------------------------------
    def test_valid_assessment_passes(self):
        outcome = self._run(self._good())
        self.assertIs(outcome.state, ParamState.ANSWERED)
        self.assertEqual(outcome.option_code, "B")
        self.assertEqual(outcome.failures, [])

    # -- step 1: schema ---------------------------------------------------
    def test_no_payload_is_insufficient(self):
        outcome = self._run(None)
        self.assertIs(outcome.state, ParamState.INSUFFICIENT_EVIDENCE)

    def test_payload_for_the_wrong_parameter_is_refused(self):
        outcome = self._run(self._good(parameter_code="SOMETHING_ELSE"))
        self.assertIs(outcome.state, ParamState.INSUFFICIENT_EVIDENCE)
        self.assertTrue(any("expected" in f for f in outcome.failures))

    # -- step 2: closed enum ----------------------------------------------
    def test_option_outside_the_enum_is_refused(self):
        outcome = self._run(self._good(recommended_option="E"))
        self.assertIs(outcome.state, ParamState.INSUFFICIENT_EVIDENCE)
        self.assertTrue(any("closed_enum" in f for f in outcome.failures))

    def test_model_supplied_score_is_flagged(self):
        outcome = self._run(self._good(recommended_score=99))
        self.assertTrue(any("returned a score" in f for f in outcome.failures))
        self.assertIs(outcome.state, ParamState.INSUFFICIENT_EVIDENCE)

    # -- step 3: citation existence ---------------------------------------
    def test_citation_not_in_the_supplied_evidence_is_refused(self):
        outcome = self._run(self._good(
            positive_evidence=["EV-1", "EV-999"],
            quotes={"EV-1": QUOTE, "EV-999": "invented"}))
        self.assertTrue(any("were not in the evidence supplied" in f
                            for f in outcome.failures))

    # -- step 4: verbatim quote verification ------------------------------
    def test_fabricated_quote_fails_verification(self):
        outcome = self._run(self._good(quotes={
            "EV-1": "The auditors issued an unmodified opinion with no qualifications.",
            "EV-2": "The company was incorporated in 2009."}))
        self.assertIn("EV-1", outcome.unverified_quotes)
        self.assertIs(outcome.state, ParamState.INSUFFICIENT_EVIDENCE)

    def test_quote_matching_is_whitespace_tolerant(self):
        outcome = self._run(self._good(quotes={
            "EV-1": "The  Board   comprises nine directors,\n of whom four are independent.",
            "EV-2": "The company was incorporated in 2009."}))
        self.assertEqual(outcome.unverified_quotes, [])
        self.assertIs(outcome.state, ParamState.ANSWERED)

    def test_a_quote_found_on_the_page_but_not_the_item_still_verifies(self):
        outcome = self._run(self._good(quotes={
            "EV-1": "The company was incorporated in 2009.",
            "EV-2": "The company was incorporated in 2009."}))
        self.assertEqual(outcome.unverified_quotes, [])

    def test_missing_quote_counts_as_unverified(self):
        outcome = self._run(self._good(quotes={"EV-1": QUOTE}))
        # EV-2 cited via positive_evidence but no quote supplied
        self.assertIn("EV-2", outcome.unverified_quotes)

    # -- step 5: source policy --------------------------------------------
    def test_source_below_the_required_tier_is_refused(self):
        outcome = self._run(self._good(
            positive_evidence=["EV-1", "EV-TABLOID"],
            quotes={"EV-1": QUOTE,
                    "EV-TABLOID": "Sources say the firm is in trouble."}))
        self.assertTrue(any("below the required tier" in f for f in outcome.failures))
        self.assertIs(outcome.state, ParamState.INSUFFICIENT_EVIDENCE)

    def test_disallowed_doc_type_is_refused(self):
        outcome = self._run(
            self._good(),
            ev_config=dict(EV_CONFIG, allowed_sources=["regulatory_filing"]))
        self.assertTrue(any("not permitted here" in f for f in outcome.failures))

    def test_stale_evidence_raises_a_signal_not_a_failure(self):
        outcome = self._run(self._good(
            positive_evidence=["EV-1", "EV-OLD"],
            quotes={"EV-1": QUOTE,
                    "EV-OLD": "The company was incorporated in 2009."}))
        self.assertTrue(any(s.startswith("stale_evidence") for s in outcome.signals))

    # -- step 6: minimum evidence -----------------------------------------
    def test_below_minimum_verified_items_is_downgraded(self):
        outcome = self._run(self._good(
            positive_evidence=["EV-1"], quotes={"EV-1": QUOTE}))
        self.assertIs(outcome.state, ParamState.INSUFFICIENT_EVIDENCE)
        self.assertTrue(any("minimum_evidence" in f for f in outcome.failures))

    def test_one_item_is_enough_when_the_config_says_so(self):
        outcome = self._run(
            self._good(positive_evidence=["EV-1"], quotes={"EV-1": QUOTE}),
            ev_config=dict(EV_CONFIG, minimum_evidence_items=1))
        self.assertIs(outcome.state, ParamState.ANSWERED)

    # -- the asymmetry ----------------------------------------------------
    def test_model_insufficient_is_always_honoured(self):
        """The chain never upgrades. A model declining is final."""
        outcome = self._run({
            "parameter_code": "GOVERNANCE", "status": "insufficient_evidence",
            "recommended_option": None, "confidence": 0.4,
            "rationale": "Not enough.",
            "positive_evidence": ["EV-1", "EV-2"],
            "quotes": {"EV-1": QUOTE,
                       "EV-2": "The company was incorporated in 2009."}})
        self.assertIs(outcome.state, ParamState.INSUFFICIENT_EVIDENCE)
        self.assertIsNone(outcome.option_code)
        self.assertIn("model_returned_insufficient", outcome.signals)

    def test_every_failure_path_yields_insufficient_never_answered(self):
        bad_payloads = [
            self._good(recommended_option="Z"),
            self._good(parameter_code="OTHER"),
            self._good(positive_evidence=["EV-1"], quotes={"EV-1": QUOTE}),
            self._good(quotes={"EV-1": "fabricated", "EV-2": "also fabricated"}),
            None,
            {},
        ]
        for payload in bad_payloads:
            outcome = self._run(payload)
            self.assertIs(outcome.state, ParamState.INSUFFICIENT_EVIDENCE,
                          "payload %r was not downgraded" % (payload,))
            self.assertIsNone(outcome.option_code)


class ContradictionSignal(unittest.TestCase):
    def test_contradiction_is_surfaced(self):
        case = _ledger()
        config = corp_config()
        outcome = validate_assessment(
            {"parameter_code": "GOVERNANCE", "status": "completed",
             "recommended_option": "B", "rationale": "x",
             "positive_evidence": ["EV-1", "EV-2"],
             "contradictions": ["EV-2"],
             "quotes": {"EV-1": QUOTE,
                        "EV-2": "The company was incorporated in 2009."}},
            config.parameter("GOVERNANCE"), EV_CONFIG,
            ["EV-1", "EV-2"], case, "2026-08-27")
        self.assertIn("contradiction_flagged", outcome.signals)


class DimensionCoverage(unittest.TestCase):
    """Step 7. The dimensions are prompt scaffolding, so the only thing that
    may come out of them is a verdict on the answer as a whole: a downgrade, a
    partial-coverage signal, or a route to a human. Never a stored number."""

    def setUp(self):
        import dataclasses
        from rating_engine.models import SubParameter
        self.case = _ledger()
        base = corp_config().parameter("GOVERNANCE")
        self.param = dataclasses.replace(base, sub_parameters=(
            SubParameter("D1", "First", 0.6, "measure one"),
            SubParameter("D2", "Second", 0.4, "measure two")))

    def _run(self, findings):
        payload = {
            "parameter_code": "GOVERNANCE", "status": "completed",
            "recommended_option": "B", "rationale": "Adequate.",
            "positive_evidence": ["EV-1", "EV-2"],
            "quotes": {"EV-1": QUOTE,
                       "EV-2": "The company was incorporated in 2009."},
            "sub_parameter_findings": findings,
        }
        return validate_assessment(payload, self.param, EV_CONFIG,
                                   ["EV-1", "EV-2"], self.case, "2026-08-27")

    def test_every_dimension_addressed_is_clean(self):
        outcome = self._run([{"code": "D1", "addressed": True},
                             {"code": "D2", "addressed": True}])
        self.assertIs(outcome.state, ParamState.ANSWERED)
        self.assertEqual([s for s in outcome.signals
                          if s.startswith("sub_parameters")], [])

    def test_partial_coverage_signals_without_downgrading(self):
        outcome = self._run([{"code": "D1", "addressed": True},
                             {"code": "D2", "addressed": False}])
        self.assertIs(outcome.state, ParamState.ANSWERED)
        self.assertIn("sub_parameters_partial:1/2", outcome.signals)

    def test_no_dimension_addressed_downgrades(self):
        outcome = self._run([{"code": "D1", "addressed": False},
                             {"code": "D2", "addressed": False}])
        self.assertIs(outcome.state, ParamState.INSUFFICIENT_EVIDENCE)
        self.assertTrue(any(f.startswith("sub_parameters:")
                            for f in outcome.failures), outcome.failures)

    def test_an_invented_dimension_is_a_closed_enum_failure(self):
        outcome = self._run([{"code": "D1", "addressed": True},
                             {"code": "D9", "addressed": True}])
        self.assertIs(outcome.state, ParamState.INSUFFICIENT_EVIDENCE)
        self.assertTrue(any("closed_enum" in f for f in outcome.failures),
                        outcome.failures)

    # -- the REM's fourth class ------------------------------------------
    def test_a_contradicted_dimension_signals_but_does_not_downgrade(self):
        """The REM excludes only the unavailable and the not-applicable. A
        contradiction stays in and triggers review."""
        outcome = self._run([{"code": "D1", "addressed": True},
                             {"code": "D2", "contradicted": True}])
        self.assertIs(outcome.state, ParamState.ANSWERED)
        self.assertIn("sub_parameters_contradicted:D2", outcome.signals)

    def test_a_contradicted_dimension_counts_as_covered(self):
        """Evidence that disagrees with itself still bears on the dimension.
        Counting it as uncovered would return insufficient_evidence for a
        parameter the evidence speaks to loudly, just inconsistently."""
        outcome = self._run([{"code": "D1", "contradicted": True},
                             {"code": "D2", "contradicted": True}])
        self.assertIs(outcome.state, ParamState.ANSWERED)
        self.assertEqual([s for s in outcome.signals
                          if s.startswith("sub_parameters_partial")], [])
        self.assertIn("sub_parameters_contradicted:D1,D2", outcome.signals)

    def test_contradiction_on_one_dimension_still_reports_partial_coverage(self):
        import dataclasses
        from rating_engine.models import SubParameter
        self.param = dataclasses.replace(self.param, sub_parameters=(
            SubParameter("D1", "First", 0.4, "one"),
            SubParameter("D2", "Second", 0.3, "two"),
            SubParameter("D3", "Third", 0.3, "three")))
        outcome = self._run([{"code": "D1", "addressed": True},
                             {"code": "D2", "contradicted": True},
                             {"code": "D3", "addressed": False}])
        self.assertIs(outcome.state, ParamState.ANSWERED)
        self.assertIn("sub_parameters_partial:2/3", outcome.signals)
        self.assertIn("sub_parameters_contradicted:D2", outcome.signals)

    def test_the_signal_routes_the_parameter_to_a_human(self):
        from assessment.orchestrator import _review_decision
        outcome = self._run([{"code": "D1", "addressed": True},
                             {"code": "D2", "contradicted": True}])
        required, reasons = _review_decision(
            type("A", (), {"state": ParamState.ANSWERED,
                           "recommended_option": "B"})(),
            {"review": {"human_review_required": False}}, outcome, 2)
        self.assertTrue(required)
        self.assertTrue(any("dimension(s) D2" in r for r in reasons), reasons)


if __name__ == "__main__":
    unittest.main()
