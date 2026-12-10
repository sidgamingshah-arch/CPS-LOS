"""Reading the statements off the document — the step that did not exist.

WHY THE FINANCIAL PARAMETERS NEVER SCORED. Six of the SME model's parameters
are `numeric_derived`: past operating margin, interest coverage, ROCE, total
debt to tangible net worth, NCA to total debt and tangible net worth. The
ENGINE computes those, from confirmed financials — so no model call, no
document and no re-run will ever answer them.

A case could acquire confirmed financials two ways, and neither was reachable
from the app. `--seed` wrote a submission straight into the database.
`financials/correct` SUPERSEDES an existing submission, and it was the only
`/financials` call the front end made. `financials/extraction.py` held the
prompt, the schema and a `ScriptedExtractor` used by `scripts/demo.py`, and no
live extractor at all.

So every case opened through New assessment had no financials, no way to get
any, and six parameters reporting `insufficient_evidence` with the rationale
"resolved from confirmed financials" — true of the mechanism, and silent about
the case.
"""
import unittest

from api import (
    assessment_service, db, financials_service, intake_service, repo, service,
)
from api.service import ServiceError
from assessment.llm import LLMResponse
from financials.extraction import page_statement_score, statement_pages

NOW = "2026-09-18T10:00:00Z"

PROSE = ("The Board is pleased to report that revenue grew 14.2 per cent "
         "during the year under review, and that demand across operations "
         "remained firm while finance costs eased. ") * 3
PL = ("Statement of Profit and Loss for the year ended 31 March 2026\n"
      "(Rs in lakhs)\n"
      "Revenue from operations 48,206 42,118\n"
      "Total income 48,618 42,506\n"
      "Finance costs 1,204 1,410\n"
      "Depreciation and amortisation 2,018 1,940\n"
      "Profit before tax 6,112 4,806\n"
      "Profit after tax 4,572 3,596\n")
BS = ("Balance Sheet as at 31 March 2026\n(Rs in lakhs)\n"
      "Equity share capital 960 960\nOther equity 28,412 24,980\n"
      "Total equity 29,372 25,940\nBorrowings 12,140 14,880\n"
      "Intangible assets 1,204 1,318\nTotal assets 71,178 65,060\n")

FIGURES = {"REVENUE": 48206.0, "EBITDA": 9334.0, "EBIT": 7316.0,
           "INTEREST_EXPENSE": 1204.0, "DEPRECIATION": 2018.0,
           "PROFIT_AFTER_TAX": 4572.0, "TOTAL_DEBT": 12140.0,
           "TOTAL_EQUITY": 29372.0, "TANGIBLE_NET_WORTH": 28168.0}


class Reader:
    """Maps statement lines onto the chart of accounts and cites the page.

    Deliberately obedient: what is under test is the pipeline, not model
    judgement. `omit` drops accounts so the missing-operand path can be
    driven; `error` drives the provider-failure path.
    """
    model_id = "scripted-reader"

    def __init__(self, omit=(), error="", scale=100000.0, cite=True):
        self.omit, self.error, self.scale, self.cite = set(omit), error, scale, cite
        self.prompts = []

    def complete_json(self, system, user, schema, phash, version):
        import re
        self.prompts.append(user)
        if self.error:
            return LLMResponse(None, "", self.model_id, version, phash,
                               error=self.error)
        refs = dict(re.findall(r'<page no="(\d+)" source_ref_id="([^"]+)"', user))
        if not refs:
            return LLMResponse({"periods": []}, "{}", self.model_id, version,
                               phash)
        ref = sorted(refs.values())[0]
        lines = [{"account_code": code, "value": value,
                  "source_ref_id": ref, "extracted_quote": "as printed"}
                 for code, value in FIGURES.items() if code not in self.omit]
        lines += [{"account_code": code, "value": None,
                   "not_reported_reason": "not shown on these pages"}
                  for code in sorted(self.omit)]
        declaration = {"kind": "header_citation", "quote": "(Rs in lakhs)"}
        if self.cite:
            declaration["source_ref_id"] = ref
        return LLMResponse({"periods": [{
            "period_start": "2025-04-01", "period_end": "2026-03-31",
            "period_type": "annual", "basis": "standalone",
            "audit_status": "audited", "currency": "INR",
            "scale": self.scale, "declaration_source": declaration,
            "lines": lines}]}, "{}", self.model_id, version, phash)


def a_case(conn, pages=None):
    case_id = intake_service.create_case(conn, {
        "borrower_name": "Marigold Pipes Limited",
        "model_code": "SME_MANUFACTURING_V1",
        "assessment_date": "2026-09-18"}, "analyst.a", NOW)["case"]["id"]
    if pages is None:
        pages = [{"page_no": 1, "text": PL}, {"page_no": 2, "text": BS}]
    intake_service.add_document(conn, case_id, {
        "doc_type": "annual_report", "filename": "ar.pdf",
        "reporting_date": "2026-03-31", "pages": pages}, "analyst.a", NOW)
    return case_id


DERIVED = ("FR_PAST_OP_MARGIN", "FR_PAST_INT_COVER", "FR_PAST_ROCE",
           "FR_PAST_TD_TNW", "FR_PAST_NCA_TD", "FR_PAST_TNW")


class TheSixRatiosNowResolve(unittest.TestCase):

    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id = a_case(self.conn)

    def states(self):
        assessment_service.assess(self.conn, self.case_id, "analyst.a", NOW,
                                  mode="manual")
        rows = repo.parameter_assessments(
            self.conn, self.case_id,
            repo.latest_run(self.conn, self.case_id)["id"])
        return {code: rows[code]["state"] for code in DERIVED if code in rows}

    def test_without_financials_every_one_is_unanswered(self):
        self.assertEqual(set(self.states().values()),
                         {"insufficient_evidence"})

    def test_reading_and_confirming_answers_all_six(self):
        out = financials_service.propose(self.conn, self.case_id, "analyst.a",
                                         NOW, client=Reader())
        self.assertEqual(out["contract_problems"], [])
        self.assertEqual(out["gate_rejections"], [])
        self.assertEqual(out["missing_required_accounts"], [])
        intake_service.submit_financials(self.conn, self.case_id,
                                         out["proposal"], "analyst.a", NOW)
        self.assertEqual(set(self.states().values()), {"answered"})


class ProposingIsNotConfirming(unittest.TestCase):
    """A mis-mapped TOTAL_DEBT moves the grade without failing any check that
    exists, so a person confirms these figures."""

    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id = a_case(self.conn)

    def test_nothing_is_stored_by_proposing(self):
        out = financials_service.propose(self.conn, self.case_id, "analyst.a",
                                         NOW, client=Reader())
        self.assertFalse(out["confirmed"])
        self.assertIsNone(repo.current_submission(self.conn, self.case_id))
        self.assertEqual(
            db.one(self.conn, "SELECT COUNT(*) n FROM financial_line", ())["n"],
            0)

    def test_proposing_twice_proposes_twice(self):
        """It is a read. Running it again must not be refused or accumulate."""
        first = financials_service.propose(self.conn, self.case_id, "analyst.a",
                                           NOW, client=Reader())
        second = financials_service.propose(self.conn, self.case_id, "analyst.a",
                                            NOW, client=Reader())
        self.assertNotEqual(first["extraction_run_id"],
                            second["extraction_run_id"])
        self.assertIsNone(repo.current_submission(self.conn, self.case_id))

    def test_it_is_refused_once_a_submission_is_confirmed(self):
        out = financials_service.propose(self.conn, self.case_id, "analyst.a",
                                         NOW, client=Reader())
        intake_service.submit_financials(self.conn, self.case_id,
                                         out["proposal"], "analyst.a", NOW)
        with self.assertRaises(ServiceError) as caught:
            financials_service.propose(self.conn, self.case_id, "analyst.a",
                                       NOW, client=Reader())
        self.assertEqual(caught.exception.code, "already_submitted")
        self.assertIn("CORRECTION", caught.exception.message)

    def test_the_run_is_audited_even_though_nothing_was_stored(self):
        out = financials_service.propose(self.conn, self.case_id, "analyst.a",
                                         NOW, client=Reader())
        events = [e for e in repo.audit(self.conn, self.case_id)
                  if e["action"] == "financials.proposed"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["entity_id"], out["extraction_run_id"])


class TheGatesRunOnThePreview(unittest.TestCase):
    """A preview that disagrees with what happens on confirm is worse than no
    preview, because it is trusted. One implementation --
    `intake_service.validate_financials` -- serves both."""

    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id = a_case(self.conn)

    def test_an_uncited_scale_is_reported_not_raised(self):
        """The contract refuses a scale nobody cited. The preview has to SHOW
        that rather than throw it away: the figures are still worth seeing."""
        out = financials_service.propose(self.conn, self.case_id, "analyst.a",
                                         NOW, client=Reader(cite=False))
        self.assertTrue(out["contract_problems"])
        self.assertIn("source_ref_id", " ".join(out["contract_problems"]))
        self.assertTrue(out["proposal"]["periods"],
                        "the proposal was discarded, so nobody can correct it")

    def test_a_proposal_missing_an_account_names_it(self):
        out = financials_service.propose(self.conn, self.case_id, "analyst.a",
                                         NOW, client=Reader(omit=["TOTAL_DEBT"]))
        self.assertIn("TOTAL_DEBT", out["missing_required_accounts"])

    def test_the_same_validation_serves_both_paths(self):
        import inspect
        for function in (intake_service.submit_financials,
                         financials_service.propose):
            self.assertIn("validate_financials(", inspect.getsource(function),
                          "%s validates its own way, so a preview can "
                          "disagree with the submission" % function.__name__)


class AProviderFailureIsNotAnEmptyStatement(unittest.TestCase):

    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id = a_case(self.conn)

    def test_an_error_is_refused_by_name(self):
        with self.assertRaises(ServiceError) as caught:
            financials_service.propose(self.conn, self.case_id, "analyst.a",
                                       NOW, client=Reader(error="429 slow down"))
        self.assertEqual(caught.exception.code, "extraction_failed")
        self.assertIn("429", caught.exception.message)

    def test_no_provider_says_so_rather_than_finding_nothing(self):
        with self.assertRaises(ServiceError) as caught:
            financials_service.propose(self.conn, self.case_id, "analyst.a",
                                       NOW, client=None)
        self.assertEqual(caught.exception.code, "no_model_provider")

    def test_a_case_with_no_pages_says_so(self):
        case_id = intake_service.create_case(self.conn, {
            "borrower_name": "No Documents Limited",
            "model_code": "SME_MANUFACTURING_V1",
            "assessment_date": "2026-09-18"}, "analyst.a", NOW)["case"]["id"]
        with self.assertRaises(ServiceError) as caught:
            financials_service.propose(self.conn, case_id, "analyst.a", NOW,
                                       client=Reader())
        self.assertEqual(caught.exception.code, "no_pages")


class TheStatementsAreAtTheBack(unittest.TestCase):
    """A 320-page annual report cannot go in one prompt, and its audited
    statements are behind the directors' report, the MD&A and governance. The
    FIRST pages are the wrong pages, which is the opposite of the mistake the
    evidence list made."""

    def test_prose_about_revenue_scores_nothing(self):
        self.assertEqual(page_statement_score(PROSE), 0.0)

    def test_a_statement_outscores_prose_by_an_order_of_magnitude(self):
        self.assertGreater(page_statement_score(BS),
                           10 * max(page_statement_score(PROSE), 0.01))

    def test_a_note_carrying_a_split_is_kept(self):
        """The band the metric has to get right: dropping the notes loses
        TOTAL_DEBT, which is an operand of two ratios."""
        note = ("Note 14 Borrowings\nTerm loans from banks 8,140 10,220\n"
                "Working capital borrowings 4,000 4,660\n"
                "Total borrowings 12,140 14,880\n"
                "The term loans carry interest at 8.9 per cent.\n")
        self.assertGreater(page_statement_score(note),
                           page_statement_score(PROSE))

    def test_only_the_statement_pages_are_sent(self):
        pages = ([{"page_no": n, "text": PROSE} for n in range(1, 199)]
                 + [{"page_no": 199, "text": PL}, {"page_no": 200, "text": BS}])
        self.assertEqual([p["page_no"] for p in statement_pages(pages)],
                         [199, 200])

    def test_it_does_not_pad_to_the_limit(self):
        """An earlier version filled the spare slots with anything scoring
        above zero, which put twelve pages of prose in front of the model."""
        pages = ([{"page_no": 1, "text": PL}]
                 + [{"page_no": n, "text": PROSE} for n in range(2, 60)])
        self.assertEqual([p["page_no"] for p in statement_pages(pages)], [1])

    def test_pages_are_sent_in_document_order(self):
        pages = [{"page_no": 200, "text": BS}, {"page_no": 199, "text": PL}]
        self.assertEqual([p["page_no"] for p in statement_pages(pages)],
                         [199, 200])

    def test_a_document_with_no_statements_falls_back_rather_than_empty(self):
        """An empty list cannot be told apart from a broken selector. The
        extractor's own "no periods" is the honest way to say it."""
        pages = [{"page_no": n, "text": PROSE} for n in range(1, 40)]
        chosen = statement_pages(pages, limit=5)
        self.assertEqual([p["page_no"] for p in chosen], [1, 2, 3, 4, 5])

    def test_the_prompt_carries_the_source_refs_to_cite(self):
        conn = db.open_db(":memory:")
        case_id = a_case(conn, [{"page_no": n, "text": PROSE}
                                for n in range(1, 40)]
                         + [{"page_no": 40, "text": PL}])
        reader = Reader()
        financials_service.propose(conn, case_id, "analyst.a", NOW,
                                   client=reader)
        self.assertEqual(len(reader.prompts), 1)
        self.assertIn('<page no="40" source_ref_id="', reader.prompts[0])
        self.assertNotIn("pleased to report", reader.prompts[0],
                         "the prose pages were sent as well")


class TheRunSaysWhyTheRatiosDidNotResolve(unittest.TestCase):
    """The complaint this answers: "it is not even scoring the financial
    parameters." `diagnose` returns nothing the moment one parameter answers,
    so a run where sixty qualitative factors scored and all six ratios did not
    was reported as healthy."""

    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id = a_case(self.conn)
        self.config, _ = service.frozen(self.conn, self.case_id)

    def gap(self):
        return assessment_service.derived_gap(
            self.conn, self.case_id, self.config, {})

    def test_no_submission_is_named_as_the_cause(self):
        gap = self.gap()
        self.assertEqual(gap["cause"], "no_confirmed_financials")
        self.assertEqual(len(gap["unanswered"]), 6)
        for account in ("EBITDA", "TOTAL_DEBT", "TANGIBLE_NET_WORTH"):
            self.assertIn(account, gap["required_accounts"])
        self.assertIn("financials/extract", gap["message"])

    def test_a_missing_account_is_a_different_cause(self):
        """Two causes worth telling apart: a step nobody ran, and a figure the
        extractor could not map. One needs a person to run extraction, the
        other needs a correction."""
        out = financials_service.propose(self.conn, self.case_id, "analyst.a",
                                         NOW, client=Reader(omit=["TOTAL_DEBT"]))
        intake_service.submit_financials(self.conn, self.case_id,
                                         out["proposal"], "analyst.a", NOW)
        gap = self.gap()
        self.assertEqual(gap["cause"], "missing_required_accounts")
        self.assertEqual(gap["missing_accounts"], ["TOTAL_DEBT"])
        self.assertIn("correct the figure", gap["message"])

    def test_it_is_silent_once_they_all_resolve(self):
        out = financials_service.propose(self.conn, self.case_id, "analyst.a",
                                         NOW, client=Reader())
        intake_service.submit_financials(self.conn, self.case_id,
                                         out["proposal"], "analyst.a", NOW)
        result = assessment_service.assess(self.conn, self.case_id, "analyst.a",
                                           NOW, mode="manual")
        self.assertNotIn("derived_gap", result)

    def test_it_reports_even_when_other_parameters_answered(self):
        """The whole reason it is separate from `diagnosis`."""
        result = assessment_service.assess(self.conn, self.case_id, "analyst.a",
                                           NOW, mode="manual")
        self.assertEqual(result["derived_gap"]["cause"],
                         "no_confirmed_financials")


if __name__ == "__main__":
    unittest.main()
