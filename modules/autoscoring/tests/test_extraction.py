"""Call A: documents into evidence items, and the quote gate that guards it.

WHY THIS EXISTS. Uploading a document stored its pages and minted a
`source_ref` per page, and stopped. Nothing turned page text into EVIDENCE, so
the assessment offered the model an empty list, every citation was refused as
"not in the evidence supplied", `minimum_evidence_items` failed on every
parameter, and all 69 came back insufficient_evidence with a grade of None.
Each refusal was individually correct; the aggregate was a rating engine with
nothing to rate on. `--seed` hid it by inserting ready-made evidence items, so
every test and demo ran against a populated ledger.
"""
import os
import sys
import unittest

from tests.helpers import ROOT

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import db, extraction_service, intake_service, repo, service
from api.service import ServiceError
from assessment.llm import LLMResponse

NOW = "2026-09-16T10:00:00Z"
PAGE = ("TEST MANUFACTURING LIMITED\n"
        "Net sales were Rs 4,820 lakhs. Operating PBITDA was Rs 612 lakhs.\n"
        "Capacity utilisation averaged 81 per cent.\n"
        "The managing director has 22 years of experience in chemicals.")


class Scripted:
    """Returns exactly the items it is given, so a test controls the answer."""

    def __init__(self, items, error=""):
        self.items = items
        self.error = error
        self.calls = 0

    def complete_json(self, system, user, schema, phash, version):
        self.calls += 1
        if self.error:
            return LLMResponse(None, "", "scripted", version, phash,
                               error=self.error)
        return LLMResponse({"items": list(self.items)}, "{}", "scripted",
                           version, phash)


def a_case(conn, pages=None):
    out = intake_service.create_case(conn, {
        "borrower_name": "Test Manufacturing Limited",
        "model_code": "SME_MANUFACTURING_V1",
        "assessment_date": "2026-09-01"}, "analyst.a", NOW)
    case_id = out["case"]["id"]
    doc = intake_service.add_document(conn, case_id, {
        "doc_type": "annual_report", "filename": "ar.txt",
        "pages": pages or [{"page_no": 1, "text": PAGE}]}, "analyst.a", NOW)
    return case_id, doc


class TheQuoteGate(unittest.TestCase):
    """The reason this is a separate step rather than letting the assessment
    read raw pages: a paraphrase is refused BEFORE it can support a rating."""

    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id, self.doc = a_case(self.conn)

    def extract(self, items):
        return extraction_service.extract(
            self.conn, self.case_id, "analyst.a", NOW, client=Scripted(items))

    def test_a_verbatim_quote_is_kept(self):
        out = self.extract([{"page_no": 1, "kind": "figure",
                             "claim": "Utilisation was 81 per cent.",
                             "quote": "Capacity utilisation averaged 81 per "
                                      "cent."}])
        self.assertEqual(out["kept"], 1)
        self.assertEqual(out["discarded"], [])
        rows = db.rows(self.conn, "SELECT * FROM evidence_item WHERE case_id=?",
                       (self.case_id,))
        self.assertEqual(len(rows), 1)
        self.assertIn("81 per cent", rows[0]["verbatim_quote"])
        self.assertTrue(rows[0]["source_ref_id"],
                        "an item with no source_ref could never be cited")

    def test_a_paraphrase_is_discarded_with_the_reason(self):
        out = self.extract([{"page_no": 1, "kind": "fact",
                             "claim": "Revenue grew.",
                             "quote": "The company enjoyed strong revenue "
                                      "growth throughout the year."}])
        self.assertEqual(out["kept"], 0)
        self.assertEqual(len(out["discarded"]), 1)
        self.assertIn("paraphrase", out["discarded"][0]["reason"])
        self.assertEqual(
            db.rows(self.conn, "SELECT * FROM evidence_item WHERE case_id=?",
                    (self.case_id,)), [])

    def test_an_invented_figure_is_discarded(self):
        """The failure mode that matters most: a number the document does not
        contain, attached to a plausible claim."""
        out = self.extract([{"page_no": 1, "kind": "figure",
                             "claim": "Net sales were Rs 9,999 lakhs.",
                             "quote": "Net sales were Rs 9,999 lakhs."}])
        self.assertEqual(out["kept"], 0)
        self.assertIn("not in the stored page", out["discarded"][0]["reason"])

    def test_a_quote_on_the_wrong_page_is_discarded(self):
        """A real quote attributed to the wrong page makes the citation
        unresolvable, so it is no better than an invented one."""
        case_id, _ = a_case(self.conn, pages=[
            {"page_no": 1, "text": PAGE},
            {"page_no": 2, "text": "Signed on behalf of the Board."}])
        out = extraction_service.extract(
            self.conn, case_id, "analyst.a", NOW,
            client=Scripted([{"page_no": 2, "kind": "figure",
                              "claim": "Utilisation was 81 per cent.",
                              "quote": "Capacity utilisation averaged 81 per "
                                       "cent."}]))
        self.assertEqual(out["kept"], 0)
        self.assertTrue(out["discarded"])

    def test_the_report_says_how_many_were_discarded(self):
        """The discard count is the signal a reviewer watches -- a model that
        paraphrases produces a high one, and nothing else would show it."""
        out = self.extract([
            {"page_no": 1, "kind": "figure", "claim": "Real.",
             "quote": "Operating PBITDA was Rs 612 lakhs."},
            {"page_no": 1, "kind": "fact", "claim": "Invented.",
             "quote": "The outlook for the sector is positive."}])
        self.assertEqual(out["kept"], 1)
        self.assertEqual(len(out["discarded"]), 1)
        self.assertIn("1 discarded", out["note"])

    def test_an_unknown_kind_does_not_lose_a_verified_quote(self):
        out = self.extract([{"page_no": 1, "kind": "not_a_kind",
                             "claim": "Utilisation.",
                             "quote": "Capacity utilisation averaged 81 per "
                                      "cent."}])
        self.assertEqual(out["kept"], 1)
        self.assertEqual(out["items"][0]["kind"], "fact")

    def test_a_supplied_document_is_not_promoted_to_a_regulatory_tier(self):
        """Somebody uploading an annual report does not make it a filing."""
        self.extract([{"page_no": 1, "kind": "figure", "claim": "x",
                       "quote": "Operating PBITDA was Rs 612 lakhs."}])
        row = db.rows(self.conn, "SELECT * FROM evidence_item WHERE case_id=?",
                      (self.case_id,))[0]
        self.assertEqual(row["source_tier"], 2, "AUDITED, not REGULATORY")


class ItRefusesRatherThanPretending(unittest.TestCase):
    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id, _ = a_case(self.conn)

    def test_no_provider_is_a_501(self):
        with self.assertRaises(ServiceError) as caught:
            extraction_service.extract(self.conn, self.case_id, "analyst.a",
                                       NOW, client=None)
        self.assertEqual(caught.exception.status, 501)
        self.assertIn("--anthropic", str(caught.exception))

    def test_a_case_with_no_pages_says_so(self):
        out = intake_service.create_case(self.conn, {
            "borrower_name": "No Docs Ltd",
            "model_code": "SME_MANUFACTURING_V1",
            "assessment_date": "2026-09-01"}, "analyst.a", NOW)
        with self.assertRaises(ServiceError) as caught:
            extraction_service.extract(self.conn, out["case"]["id"],
                                       "analyst.a", NOW, client=Scripted([]))
        self.assertEqual(caught.exception.code, "no_pages")

    def test_a_model_error_is_reported_not_swallowed(self):
        out = extraction_service.extract(
            self.conn, self.case_id, "analyst.a", NOW,
            client=Scripted([], error="rate limited"))
        self.assertEqual(out["kept"], 0)
        self.assertTrue(out["errors"])
        self.assertIn("rate limited", out["errors"][0]["error"])

    def test_a_published_case_is_refused(self):
        self.conn.execute("UPDATE rating_case SET status='published' "
                          "WHERE id=?", (self.case_id,))
        with self.assertRaises(ServiceError):
            extraction_service.extract(self.conn, self.case_id, "analyst.a",
                                       NOW, client=Scripted([]))

    def test_the_run_is_audited(self):
        extraction_service.extract(
            self.conn, self.case_id, "analyst.a", NOW,
            client=Scripted([{"page_no": 1, "kind": "figure", "claim": "x",
                              "quote": "Operating PBITDA was Rs 612 lakhs."}]))
        actions = [r["action"] for r in repo.audit(self.conn, self.case_id)]
        self.assertIn("evidence.extracted", actions)


class WithoutItNothingScores(unittest.TestCase):
    """The regression, asserted end to end: the same case scores nothing
    before extraction and scores after it."""

    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id, _ = a_case(self.conn)

    def run_assessment(self):
        from api import assessment_service
        from assessment.llm import ScriptedClient
        config, _ = service.frozen(self.conn, self.case_id)
        answers = {}
        for _, param in config.all_parameters:
            if param.kind.value == "numeric_derived":
                continue
            answers[param.parameter_code] = {
                "parameter_code": param.parameter_code,
                "status": "completed",
                "recommended_option": param.answer_options[0].code,
                "confidence": 0.8, "rationale": "On the cited evidence.",
                "positive_evidence": [], "negative_evidence": [],
                "contradictions": [], "missing_information": [], "quotes": {},
            }
        ids = [r["id"] for r in db.rows(
            self.conn, "SELECT id FROM evidence_item WHERE case_id=?",
            (self.case_id,))]
        quote = "Capacity utilisation averaged 81 per cent."
        for body in answers.values():
            body["positive_evidence"] = ids[:1]
            body["quotes"] = {i: quote for i in ids[:1]}
        assessment_service.assess(self.conn, self.case_id, "analyst.a", NOW,
                                  client=ScriptedClient(answers))
        run = repo.latest_run(self.conn, self.case_id)
        return repo.parameter_assessments(self.conn, self.case_id, run["id"])

    def test_before_extraction_every_citation_is_refused(self):
        rows = self.run_assessment()
        answered = [c for c, r in rows.items() if r["state"] == "answered"]
        # Only the engine-derived ones could answer, and not even those
        # without financials.
        self.assertEqual(answered, [], "nothing should answer with no evidence")

    def test_after_extraction_parameters_answer(self):
        extraction_service.extract(
            self.conn, self.case_id, "analyst.a", NOW,
            client=Scripted([{"page_no": 1, "kind": "figure",
                              "claim": "Utilisation was 81 per cent.",
                              "quote": "Capacity utilisation averaged 81 per "
                                       "cent."}]))
        rows = self.run_assessment()
        answered = [c for c, r in rows.items() if r["state"] == "answered"]
        self.assertTrue(answered,
                        "with evidence in the ledger, parameters must answer")


if __name__ == "__main__":
    unittest.main()


class AnAnnualReportSizedRun(unittest.TestCase):
    """Extraction that cannot finish is indistinguishable from extraction
    that finds nothing, and both end in a case that scores nothing.

    Four pages a call, serially, is eighty round trips on a 320-page annual
    report -- ten to fifteen minutes, during which the run held the server's
    single write lock, so nothing else in the application worked and any
    client with a timeout gave up before the first evidence item existed.
    """

    def setUp(self):
        self.conn = db.open_db(":memory:")
        # 320 pages, which is an ordinary listed-company annual report.
        self.pages = [{"page_no": n, "text": "Page %d. %s" % (n, PAGE)}
                      for n in range(1, 321)]
        self.case_id, _ = a_case(self.conn, self.pages)

    def test_the_calls_run_concurrently(self):
        """Measured, not assumed: a serial run of 80 calls at 20ms each takes
        1.6s, and ten at a time takes a fifth of that."""
        import threading
        import time

        live, peak = [0], [0]
        guard = threading.Lock()

        class Slow(Scripted):
            def complete_json(self, system, user, schema, phash, version):
                with guard:
                    live[0] += 1
                    peak[0] = max(peak[0], live[0])
                time.sleep(0.02)
                with guard:
                    live[0] -= 1
                return super().complete_json(system, user, schema, phash,
                                             version)

        client = Slow([])
        started = time.monotonic()
        out = extraction_service.extract(
            self.conn, self.case_id, "analyst.a", NOW, client=client)
        elapsed = time.monotonic() - started

        self.assertEqual(client.calls, 80, "320 pages, four to a call")
        self.assertGreater(peak[0], 1, "the calls ran one after another")
        self.assertLessEqual(peak[0], extraction_service.DEFAULT_CONCURRENCY)
        self.assertLess(elapsed, 80 * 0.02,
                        "no faster than serial, so nothing was overlapped")
        self.assertEqual(out["pages"], 320)

    def test_evidence_ids_follow_the_document_not_the_network(self):
        """Stored in chunk order, so which call returned first cannot decide
        the ledger's own ordering. A re-run has to mint the same sequence."""
        import random
        import time

        class Jittery(Scripted):
            def complete_json(self, system, user, schema, phash, version):
                time.sleep(random.uniform(0, 0.01))
                page = int(user.split("--- PAGE ")[1].split(" ---")[0])
                return LLMResponse(
                    {"items": [{"page_no": page, "kind": "figure",
                                "claim": "Utilisation on page %d." % page,
                                "quote": "Capacity utilisation averaged 81 "
                                         "per cent."}]},
                    "{}", "scripted", version, phash)

        out = extraction_service.extract(
            self.conn, self.case_id, "analyst.a", NOW, client=Jittery([]))
        self.assertEqual(out["kept"], 80, "one item per call, 80 calls")
        pages = [item["page_no"] for item in out["items"]]
        self.assertEqual(pages, sorted(pages),
                         "the report's evidence is ordered by whichever HTTPS "
                         "call came back first")

    def test_the_model_calls_do_not_hold_the_write_lock(self):
        """The whole point of handing the lock down instead of wrapping the
        call. A held lock here froze every other request for the run."""
        import threading

        lock = threading.Lock()
        held_during_calls = []

        class Watching(Scripted):
            def complete_json(self, system, user, schema, phash, version):
                held_during_calls.append(lock.locked())
                return super().complete_json(system, user, schema, phash,
                                             version)

        extraction_service.extract(
            self.conn, self.case_id, "analyst.a", NOW, client=Watching([]),
            write_lock=lock)
        self.assertTrue(held_during_calls)
        self.assertNotIn(True, held_during_calls,
                         "the write lock was held while the model was being "
                         "called, so the server was frozen for the run")
        self.assertFalse(lock.locked(), "the lock was not given back")

    def test_the_writes_do_take_the_lock(self):
        """The other half: reads and calls outside it, writes inside it."""
        import threading

        lock = threading.Lock()
        seen = []
        real_insert = db.insert

        def watched(conn, table, row):
            if table == "evidence_item":
                seen.append(lock.locked())
            return real_insert(conn, table, row)

        db.insert = watched
        try:
            extraction_service.extract(
                self.conn, self.case_id, "analyst.a", NOW,
                client=Scripted([{"page_no": 1, "kind": "figure",
                                  "claim": "Utilisation was 81 per cent.",
                                  "quote": "Capacity utilisation averaged 81 "
                                           "per cent."}]),
                write_lock=lock)
        finally:
            db.insert = real_insert
        self.assertTrue(seen, "no evidence item was written")
        self.assertNotIn(False, seen,
                         "an evidence item was written without the write lock")


class OnePageIsReadOnce(unittest.TestCase):
    """MAX_ITEMS_PER_PAGE was declared and never applied.

    On a fixture that is a dead constant. On a 320-page annual report it is
    the difference between a ledger and a flood: thousands of items, all
    `annual_report` at tier 2, and 78 of the SME model's 84 parameters admit
    exactly that -- so every one of them would be shown every one of them.
    A page that yields thirty "items" has been summarised rather than read.
    """

    def setUp(self):
        self.conn = db.open_db(":memory:")
        self.case_id, _ = a_case(self.conn)

    def test_a_page_yields_at_most_the_cap(self):
        quote = "Capacity utilisation averaged 81 per cent."
        out = extraction_service.extract(
            self.conn, self.case_id, "analyst.a", NOW,
            client=Scripted([{"page_no": 1, "kind": "figure",
                              "claim": "Item %d." % n, "quote": quote}
                             for n in range(40)]))
        self.assertEqual(out["kept"], extraction_service.MAX_ITEMS_PER_PAGE)
        self.assertEqual(len(out["discarded"]),
                         40 - extraction_service.MAX_ITEMS_PER_PAGE)
        self.assertIn("as many as one page is read for",
                      out["discarded"][0]["reason"])

    def test_the_cap_is_spent_on_verified_quotes_not_paraphrases(self):
        """Counted after the quote gate. A page whose first twelve items are
        paraphrases must not then drop its verified facts."""
        items = [{"page_no": 1, "kind": "fact", "claim": "Paraphrase %d." % n,
                  "quote": "The company performed well in the year."}
                 for n in range(20)]
        items.append({"page_no": 1, "kind": "figure",
                      "claim": "Utilisation was 81 per cent.",
                      "quote": "Capacity utilisation averaged 81 per cent."})
        out = extraction_service.extract(
            self.conn, self.case_id, "analyst.a", NOW, client=Scripted(items))
        self.assertEqual(out["kept"], 1)
        self.assertEqual([item["claim"] for item in out["items"]],
                         ["Utilisation was 81 per cent."])
