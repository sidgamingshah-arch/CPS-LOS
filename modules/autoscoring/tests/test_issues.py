"""The validator's reasons, in words -- and a guarantee that none escapes raw.

WHAT WAS WRONG. The chain stores why it doubted an answer as machine text, and
the screen showed that text: "Downgraded by validation. citations: ... were not
in the evidence supplied". An analyst deciding whether to accept an answer had
to know the chain's internals to tell "the model made something up" from "the
plumbing broke", and those need opposite responses.

THE STRONGEST THING THESE TESTS DO is not compare wording. They run the REAL
validator into every failure and signal it can produce and assert that each
one comes out as a worded issue -- not as `other`, not as a provider error,
and not containing the machine tokens. A test that copied the strings would
keep passing after the validator changed them. This one cannot, because the
strings come from the validator.

And a second, structural net: the validator's own source is scanned for every
failure prefix and signal it can emit, so a NEW check added there fails here
until somebody words it, instead of reaching the screen as raw text.
"""
import os
import re
import sys
import unittest

from tests.helpers import ROOT

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import db, intake_service, issues, service  # noqa: E402
from api.view import case_payload  # noqa: E402
from assessment.validation import validate_assessment  # noqa: E402
from ledger.models import (  # noqa: E402
    Document, DocPage, EvidenceItem, EvidenceKind, SourceRef, SourceTier,
)
from ledger.store import LedgerStore  # noqa: E402

NOW = "2026-11-08T10:00:00Z"
CODE = "IR_GOV_POLICY"
PAGE = ("The Board comprises nine directors of whom four are independent. "
        "The Audit Committee met five times during the year under review.")
QUOTE = "The Board comprises nine directors of whom four are independent."

#: Words that exist only in the validator's output. If one is in the text a
#: person reads, the translation did not happen.
MACHINE_TOKENS = ("closed_enum", "quote_unverified", "source_policy",
                  "minimum_evidence", "sub_parameters", "stale_evidence",
                  "contradiction_flagged", "model_returned_insufficient",
                  "schema:", "citations:")


def a_parameter():
    conn = db.open_db(":memory:")
    case_id = intake_service.create_case(conn, {
        "borrower_name": "X Limited", "model_code": "SME_MANUFACTURING_V1",
        "assessment_date": "2026-11-08"}, "analyst.a", NOW)["case"]["id"]
    config, _ = service.frozen(conn, case_id)
    return config.parameter(CODE)


def a_ledger():
    """Three items: a good one, one of a forbidden type, one of a weak tier."""
    ledger = LedgerStore().for_case("C")
    ledger.add_document(Document(
        id="D", case_id="C", entity_id="E", doc_type="annual_report",
        filename="ar.pdf", content_hash="sha256:x",
        reporting_date="2026-03-31"))
    ledger.add_page(DocPage(id="P", document_id="D", page_no=1, text=PAGE))
    spec = (("EV-GOOD", "annual_report", SourceTier.AUDITED, "2026-03-31"),
            ("EV-TYPE", "social_post", SourceTier.AUDITED, "2026-03-31"),
            ("EV-TIER", "annual_report", SourceTier.UNVERIFIED, "2026-03-31"),
            ("EV-OLD", "annual_report", SourceTier.AUDITED, "2022-01-01"))
    for index, (item_id, doc_type, tier, observed) in enumerate(spec):
        ledger.add_source_ref(SourceRef(
            id="S%d" % index, case_id="C", kind="doc", document_id="D",
            page_no=1))
        ledger.add_evidence(EvidenceItem(
            id=item_id, case_id="C", entity_id="E", kind=EvidenceKind.FACT,
            claim_text="a fact", verbatim_quote=QUOTE,
            source_ref_id="S%d" % index, source_tier=tier, doc_type=doc_type,
            observed_date=observed))
    return ledger


EVIDENCE_CONFIG = {"allowed_sources": ["annual_report"], "min_source_tier": 2,
                   "lookback_period_months": 24, "minimum_evidence_items": 1}


def dimensions(parameter, how="addressed", count=None):
    """sub_parameter_findings for the parameter's own declared dimensions."""
    codes = [s.code for s in parameter.sub_parameters]
    chosen = codes if count is None else codes[:count]
    return [{"code": c, "status": "AVAILABLE", "finding": "x",
             "addressed": how != "contradicted",
             "contradicted": how == "contradicted"} for c in chosen]


def good(parameter, **over):
    payload = {
        "parameter_code": CODE, "status": "completed",
        "recommended_option": sorted(parameter.option_codes)[0],
        "confidence": 0.9, "rationale": "Supported.",
        "positive_evidence": ["EV-GOOD"], "negative_evidence": [],
        "contradictions": [], "quotes": {"EV-GOOD": QUOTE},
        "sub_parameter_findings": dimensions(parameter),
    }
    payload.update(over)
    return payload


def run(payload, parameter, ledger):
    admissible = [i.id for i in ledger.all_evidence()]
    return validate_assessment(payload, parameter, EVIDENCE_CONFIG,
                               admissible, ledger, "2026-11-08")


def explained(outcome):
    return issues.explain({"failures": outcome.failures,
                           "signals": outcome.signals, "review_reasons": []})


class EveryFailureTheValidatorCanProduceIsWorded(unittest.TestCase):
    """Driven through the real validator, one scenario per failure kind."""

    @classmethod
    def setUpClass(cls):
        cls.parameter = a_parameter()
        cls.ledger = a_ledger()
        p = cls.parameter
        cls.scenarios = {
            "schema_no_payload": (None, "schema"),
            "schema_missing": ({"parameter_code": CODE, "rationale": "x"},
                               "schema"),
            "schema_wrong_factor": (good(p, parameter_code="OTHER"),
                                    "schema"),
            "closed_enum_option": (good(p, recommended_option="O99"),
                                   "closed_enum"),
            "closed_enum_score": (good(p, recommended_score=7),
                                  "closed_enum"),
            "closed_enum_dimension": (
                good(p, sub_parameter_findings=[
                    {"code": "NOT_A_DIMENSION", "addressed": True}]),
                "closed_enum"),
            "citations_unknown": (good(
                p, positive_evidence=["EV-GOOD", "EV-GHOST"]), "citations"),
            "source_type": (good(
                p, positive_evidence=["EV-GOOD", "EV-TYPE"],
                quotes={"EV-GOOD": QUOTE, "EV-TYPE": QUOTE}),
                "source_policy"),
            "source_tier": (good(
                p, positive_evidence=["EV-GOOD", "EV-TIER"],
                quotes={"EV-GOOD": QUOTE, "EV-TIER": QUOTE}),
                "source_policy"),
            "minimum_evidence": (good(
                p, positive_evidence=[], quotes={}), "minimum_evidence"),
            "no_dimension_addressed": (good(p, sub_parameter_findings=[]),
                                       "sub_parameters"),
        }

    def test_every_scenario_is_a_rejection_the_validator_really_produces(self):
        """Guards the guard: a scenario that stopped failing would make the
        assertions below vacuous."""
        for name, (payload, _kind) in self.scenarios.items():
            outcome = run(payload, self.parameter, self.ledger)
            self.assertTrue(outcome.failures,
                            "%s no longer produces a failure, so it proves "
                            "nothing" % name)

    def test_each_failure_becomes_a_worded_rejection(self):
        for name, (payload, kind) in self.scenarios.items():
            outcome = run(payload, self.parameter, self.ledger)
            found = [i for i in explained(outcome) if i["kind"] == kind]
            self.assertTrue(
                found, "%s: %r came out as %s, not %r"
                % (name, outcome.failures,
                   [i["kind"] for i in explained(outcome)], kind))
            for issue in found:
                self.assertEqual(issue["severity"], "rejected", name)

    def test_no_failure_text_contains_the_machine_vocabulary(self):
        for name, (payload, _kind) in self.scenarios.items():
            for issue in explained(run(payload, self.parameter,
                                       self.ledger)):
                for token in MACHINE_TOKENS:
                    self.assertNotIn(
                        token, issue["text"],
                        "%s: the person reading this sees %r" %
                        (name, issue["text"]))

    def test_nothing_the_validator_rejects_is_called_a_model_error(self):
        """`model_error` is for the PROVIDER's text. A validation failure
        landing there would be worded as "the model did not give a usable
        answer", which blames the wrong party and suggests a re-run for a
        problem a re-run will not fix."""
        for name, (payload, _kind) in self.scenarios.items():
            kinds = {i["kind"] for i in explained(
                run(payload, self.parameter, self.ledger))}
            self.assertNotIn("model_error", kinds, name)
            self.assertNotIn("other", kinds, name)

    def test_the_unknown_citation_names_what_was_invented(self):
        """The one place ids ARE in the text: they match no citation card, and
        somebody deciding how far to trust the rest wants to see what the
        model reached for."""
        payload, _ = self.scenarios["citations_unknown"]
        text = [i["text"] for i in explained(run(
            payload, self.parameter, self.ledger))
            if i["kind"] == "citations"][0]
        self.assertIn("EV-GHOST", text)

    def test_source_policy_issues_point_at_the_offending_citation(self):
        for name in ("source_type", "source_tier"):
            payload, _ = self.scenarios[name]
            found = [i for i in explained(run(
                payload, self.parameter, self.ledger))
                if i["kind"] == "source_policy"]
            self.assertEqual(found[0]["evidence_ids"],
                             ["EV-TYPE" if name == "source_type"
                              else "EV-TIER"])


class EverySignalTheValidatorCanProduceIsWorded(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.parameter = a_parameter()
        cls.ledger = a_ledger()
        p = cls.parameter
        cls.scenarios = {
            "quote_unverified": (good(
                p, quotes={"EV-GOOD": "A sentence that is on no page."}),
                "quote_unverified", "check"),
            "stale_evidence": (good(
                p, positive_evidence=["EV-GOOD", "EV-OLD"],
                quotes={"EV-GOOD": QUOTE, "EV-OLD": QUOTE}),
                "stale_evidence", "check"),
            "partial": (good(p, sub_parameter_findings=dimensions(p, count=2)),
                        "sub_parameters_partial", "note"),
            "contradicted": (good(
                p, sub_parameter_findings=dimensions(p, "contradicted")),
                "sub_parameters_contradicted", "check"),
            "contradiction_flagged": (good(p, contradictions=["EV-GOOD"]),
                                      "contradiction_flagged", "check"),
            "declined": (good(p, status="insufficient_evidence",
                              recommended_option=None),
                         "model_declined", "note"),
        }

    def test_each_signal_is_a_worded_issue_of_the_right_weight(self):
        for name, (payload, kind, severity) in self.scenarios.items():
            outcome = run(payload, self.parameter, self.ledger)
            self.assertTrue(outcome.signals,
                            "%s no longer emits a signal" % name)
            found = [i for i in explained(outcome) if i["kind"] == kind]
            self.assertTrue(
                found, "%s: signals %r came out as %s"
                % (name, outcome.signals,
                   [i["kind"] for i in explained(outcome)]))
            self.assertEqual(found[0]["severity"], severity, name)

    def test_no_signal_is_dropped_or_left_raw(self):
        for name, (payload, _k, _s) in self.scenarios.items():
            outcome = run(payload, self.parameter, self.ledger)
            result = explained(outcome)
            self.assertGreaterEqual(len(result), len(outcome.signals), name)
            for issue in result:
                self.assertNotEqual(issue["kind"], "other", name)
                for token in MACHINE_TOKENS:
                    self.assertNotIn(token, issue["text"], name)

    def test_an_unverified_quote_points_at_its_citation(self):
        payload, *_ = self.scenarios["quote_unverified"]
        found = [i for i in explained(run(
            payload, self.parameter, self.ledger))
            if i["kind"] == "quote_unverified"][0]
        self.assertEqual(found["evidence_ids"], ["EV-GOOD"])
        self.assertEqual(found["resolve"], "review_evidence")

    def test_a_clean_answer_has_nothing_to_say(self):
        outcome = run(good(self.parameter), self.parameter, self.ledger)
        self.assertEqual(outcome.failures, [])
        self.assertEqual(explained(outcome), [])


class ANewCheckCannotReachTheScreenRaw(unittest.TestCase):
    """The structural net. Scans the validator's own source."""

    def source(self, relative):
        with open(os.path.join(ROOT, relative), encoding="utf-8") as handle:
            return handle.read()

    def test_every_failure_prefix_the_validator_uses_is_known(self):
        used = set(re.findall(r'failures\.append\(\s*"([a-z_]+):',
                              self.source("assessment/validation.py")))
        used |= set(re.findall(r'failures=\["([a-z_]+):',
                               self.source("assessment/validation.py")))
        self.assertTrue(used, "the scan found nothing, so it protects nothing")
        missing = used - set(issues.VALIDATION_PREFIXES)
        self.assertFalse(
            missing, "validation.py now emits failures prefixed %s that "
            "api/issues.py has no wording for, so they would reach the "
            "screen as raw provider-style text" % sorted(missing))

    def test_every_signal_the_validator_emits_is_known(self):
        text = self.source("assessment/validation.py")
        used = set(re.findall(r'signals\.append\(\s*"([a-z_]+)', text))
        used |= set(re.findall(r'signals=\["([a-z_]+)"', text))
        self.assertTrue(used)
        missing = used - set(issues.SIGNAL_KINDS)
        self.assertFalse(
            missing, "validation.py now emits signals %s that api/issues.py "
            "does not know" % sorted(missing))

    def test_no_known_prefix_is_stale(self):
        """The reverse: a prefix listed here that the validator no longer
        uses is wording nobody will ever see, and a list that only grows is a
        list nobody trusts."""
        text = self.source("assessment/validation.py")
        for prefix in issues.VALIDATION_PREFIXES:
            self.assertIn('"%s:' % prefix, text, prefix)
        for kind in issues.SIGNAL_KINDS:
            self.assertIn(kind, text, kind)

    def test_every_review_reason_the_orchestrator_emits_is_handled(self):
        """Review reasons are free-form in the orchestrator. Each literal one
        has to be either worded or on the explicit duplicates list."""
        text = self.source("assessment/orchestrator.py")
        literals = re.findall(r'reasons\.append\(\s*"([^"]+)"', text)
        self.assertGreaterEqual(len(literals), 5)
        samples = {
            "policy: human review required": None,
            "insufficient evidence": None,
            "quote not verified: %s": "quote not verified: EV-1",
            "stale evidence (%s)": "stale evidence (EV-1(30m))",
            "contradictory evidence flagged": None,
            "contradictory evidence on dimension(s) %s":
                "contradictory evidence on dimension(s) A",
            "option %s requires senior review":
                "option O6 requires senior review",
            "only %d admissible item(s), %d required":
                "only 1 admissible item(s), 3 required",
        }
        for literal in literals:
            self.assertIn(literal, samples,
                          "a new review reason %r has no entry here; word "
                          "it in api/issues.py or list it as a duplicate"
                          % literal)
        for literal, sample in samples.items():
            raw = sample or literal
            found = issues._from_review_reason(raw)
            if literal.startswith(("policy:", "insufficient evidence",
                                   "quote not verified", "stale evidence",
                                   "contradictory evidence")):
                self.assertIsNone(found, "%r should be a duplicate" % raw)
            else:
                self.assertIsNotNone(found, "%r is dropped" % raw)
                self.assertNotEqual(found["kind"], "other", raw)


class ReviewReasonsAndFlags(unittest.TestCase):

    def test_the_blanket_policy_reason_is_not_an_issue(self):
        """True of every factor, so listing it would put "needs attention" on
        all sixty-nine and make the list mean nothing."""
        self.assertEqual(issues.explain({
            "failures": [], "signals": [],
            "review_reasons": ["policy: human review required",
                               "insufficient evidence"]}), [])

    def test_an_unrecognised_reason_is_shown_not_dropped(self):
        found = issues.explain({"failures": [], "signals": [],
                                "review_reasons": ["a reason nobody wrote"]})
        self.assertEqual(found[0]["text"], "a reason nobody wrote")
        self.assertEqual(found[0]["kind"], "other")

    def test_new_evidence_names_the_arrivals_and_says_to_rerun(self):
        found = issues.explain({"failures": [], "signals": [],
                                "review_reasons": [],
                                "new_since_assessment": ["EV-1", "EV-2"]})
        self.assertEqual(found[0]["kind"], "new_evidence")
        self.assertEqual(found[0]["evidence_ids"], ["EV-1", "EV-2"])
        self.assertEqual(found[0]["resolve"], "rerun")
        self.assertIn("2 pieces of evidence", found[0]["text"])

    def test_a_stale_decision_is_an_issue(self):
        found = issues.explain({"failures": [], "signals": [],
                                "review_reasons": [],
                                "decision_is_stale": True})
        self.assertEqual(found[0]["kind"], "decision_stale")

    def test_a_provider_error_is_not_blamed_on_the_answer(self):
        found = issues.explain({
            "failures": ["HTTP 429: rate limit exceeded"], "signals": [],
            "review_reasons": []})[0]
        self.assertEqual(found["kind"], "model_error")
        self.assertEqual(found["resolve"], "rerun")
        self.assertIn("429", found["text"])

    def test_a_truncated_reply_says_so(self):
        found = issues.explain({
            "failures": ["the answer was cut off at max_tokens (4096)."],
            "signals": [], "review_reasons": []})[0]
        self.assertEqual(found["kind"], "model_error")
        self.assertIn("cut off", found["text"])

    def test_most_serious_first_and_stable_within_a_severity(self):
        found = issues.explain({
            "failures": ["minimum_evidence: 0 quote-verified item(s), 1 "
                         "required"],
            "signals": ["sub_parameters_partial:1/4",
                        "quote_unverified:EV-1"],
            "review_reasons": ["option O6 requires senior review"]})
        self.assertEqual([i["severity"] for i in found],
                         ["rejected", "check", "check", "note"])
        self.assertEqual([i["kind"] for i in found[1:3]],
                         ["quote_unverified", "senior_review"])

    def test_it_does_not_mutate_what_it_is_given(self):
        source = {"failures": ["unanswered"], "signals": [],
                  "review_reasons": []}
        before = {k: list(v) for k, v in source.items()}
        issues.explain(source)
        self.assertEqual(source, before)

    def test_zero_counts_read_naturally(self):
        text = issues.explain({"failures": [
            "minimum_evidence: 0 quote-verified item(s), 2 required"],
            "signals": [], "review_reasons": []})[0]["text"]
        self.assertNotIn("Only 0", text)
        self.assertTrue(text.startswith("None of the model's citations"))


class TheCasePayloadCarriesThem(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import seed_db
        cls.conn = db.open_db(":memory:")
        cls.case_id = seed_db.seed(cls.conn)
        cls.payload = case_payload(cls.conn, cls.case_id)

    def test_every_assessment_has_an_issues_list(self):
        self.assertTrue(self.payload["assessments"])
        for code, assessment in self.payload["assessments"].items():
            self.assertIsInstance(assessment["issues"], list, code)

    def test_the_raw_strings_are_still_there_for_the_audit(self):
        """`issues` is a reading of these, not a replacement."""
        for code, assessment in self.payload["assessments"].items():
            for key in ("failures", "signals", "review_reasons"):
                self.assertIn(key, assessment, "%s lost %s" % (code, key))

    def test_every_issue_has_the_shape_the_screen_reads(self):
        for code, assessment in self.payload["assessments"].items():
            for issue in assessment["issues"]:
                self.assertEqual(
                    set(issue), {"kind", "severity", "text", "evidence_ids",
                                 "resolve"}, code)
                self.assertIn(issue["severity"],
                              ("rejected", "check", "note"), code)
                self.assertTrue(issue["text"].strip(), code)


if __name__ == "__main__":
    unittest.main()
