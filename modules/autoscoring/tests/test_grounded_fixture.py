"""The grounded scripted fixture: answers a new case where its documents carry
the script's words, and changes nothing on the seeded case.

ScriptedClient's Call B answers cite the seeded evidence ids (EV-01..EV-07), so
on any new case every citation was refused and nothing was answered; and it had
no Call A answer at all. GroundedScriptedClient reads Call A at sentence level
and resolves a scripted citation to the offered item whose quote holds the
scripted words. These tests pin both halves of that and the one property that
makes it safe to wire by default: on the seeded case its run is IDENTICAL to
ScriptedClient's, parameter by parameter.
"""
import os
import sys
import unittest

from tests.helpers import ROOT

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import acme_case                                            # noqa: E402
import cps_probe                                            # noqa: E402
from api import assessment_service, db, extraction_service, intake_service, repo  # noqa: E402
from assessment import (AnthropicClient, GroundedScriptedClient,  # noqa: E402
                        LLMClient, OpenRouterClient, ScriptedClient)
from assessment.llm import ground_citations, sentence_items  # noqa: E402
from assessment.validation import _quote_matches            # noqa: E402
from seed_db import seed                                    # noqa: E402

NOW = "2026-08-27T10:00:00Z"


def _fresh_db(name):
    path = os.path.join(ROOT, "var", name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(path + suffix):
            os.remove(path + suffix)
    return db.open_db(path)


class WhoCallsAModel(unittest.TestCase):
    def test_only_a_live_provider_calls_a_model(self):
        self.assertIs(LLMClient.calls_a_model, False)
        self.assertIs(ScriptedClient.calls_a_model, False)
        self.assertIs(GroundedScriptedClient.calls_a_model, False)
        self.assertIs(AnthropicClient.calls_a_model, True)
        self.assertIs(OpenRouterClient.calls_a_model, True)

    def test_it_keeps_the_fixture_coverage_so_sme_is_still_refused(self):
        client = GroundedScriptedClient(acme_case.MODEL_RESPONSES)
        self.assertEqual(client.answerable_codes(),
                         frozenset(acme_case.MODEL_RESPONSES))
        self.assertEqual(client.model_id, "scripted-fixture")


class CallA(unittest.TestCase):
    PROMPT = ("Borrower: X\nAssessment date: 2026-08-27\nDocument type: annual_report\n\n"
              "Extract evidence.\n\n--- PAGE 3 ---\n" + cps_probe.PROBE_TEXT + "\n\n"
              "--- PAGE 4 ---\nShort. The plant ran three shifts through the whole year.\n")

    def test_one_item_per_sentence_and_every_quote_is_on_its_page(self):
        items = sentence_items(self.PROMPT)
        by_page = {3: cps_probe.PROBE_TEXT,
                   4: "Short. The plant ran three shifts through the whole year."}
        self.assertEqual([i["page_no"] for i in items].count(3), 5)
        self.assertEqual([i["page_no"] for i in items].count(4), 1)
        for item in items:
            self.assertEqual(item["quote"], item["claim"])
            self.assertEqual(item["kind"], "fact")
            self.assertTrue(_quote_matches(item["quote"], by_page[item["page_no"]]))
            self.assertIn(item["quote"], by_page[item["page_no"]])

    def test_headings_are_not_facts(self):
        quotes = [i["quote"] for i in sentence_items(self.PROMPT)]
        self.assertNotIn("Board of Directors.", quotes)
        self.assertNotIn("Short.", quotes)

    def test_the_extraction_schema_is_what_routes_a_call_to_call_a(self):
        client = GroundedScriptedClient(acme_case.MODEL_RESPONSES)
        r = client.complete_json("s", self.PROMPT, extraction_service.SCHEMA, "h", "v")
        self.assertTrue(r.ok)
        self.assertEqual(len(r.payload["items"]), 6)


class CallB(unittest.TestCase):
    def test_an_unoffered_id_is_renamed_only_when_the_quote_matches(self):
        prompt = ("Parameter: Management (MANAGEMENT_EXPERIENCE)\n"
                  '<evidence id="EV-new1" kind="fact" tier="2" doc_type="annual_report" '
                  'observed="unknown">\nMr R Venkataraman, has 18 years of experience in '
                  "speciality chemicals manufacturing and has led the Company since 2016.\n"
                  "</evidence>\n")
        payload = ground_citations({
            "positive_evidence": ["EV-01", "EV-02"],
            "quotes": {"EV-01": "has 18 years of experience in speciality chemicals "
                                "manufacturing",
                       "EV-02": "The Board comprises nine directors"}}, prompt)
        self.assertEqual(payload["positive_evidence"], ["EV-new1", "EV-02"])
        self.assertEqual(sorted(payload["quotes"]), ["EV-02", "EV-new1"])

    def test_an_offered_id_is_never_renamed(self):
        prompt = ('<evidence id="EV-01" kind="fact" tier="2" doc_type="x" '
                  'observed="unknown">\nanything at all here\n</evidence>\n')
        payload = {"positive_evidence": ["EV-01"], "quotes": {"EV-01": "other words"}}
        self.assertEqual(ground_citations(dict(payload), prompt), payload)


class TheSeededCaseIsUnchanged(unittest.TestCase):
    """On CASE-2026-0417 every scripted id is offered, so nothing is renamed and
    the grounded run equals the scripted run for all twelve parameters."""

    @classmethod
    def setUpClass(cls):
        cls.conn = _fresh_db("test_grounded_seeded.db")
        cls.case_id = seed(cls.conn)

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def run_with(self, client):
        out = assessment_service.assess(self.conn, self.case_id, "analyst.a", NOW,
                                        client=client, max_workers=1)
        rows = repo.parameter_assessments(self.conn, self.case_id, out["run_id"])
        return {code: (r["state"], r["recommended_option"], sorted(r["cited"]),
                       r["failures"], r["signals"]) for code, r in rows.items()}

    def test_identical_parameter_by_parameter(self):
        scripted = self.run_with(ScriptedClient(acme_case.MODEL_RESPONSES,
                                                model_id="scripted-fixture"))
        grounded = self.run_with(GroundedScriptedClient(acme_case.MODEL_RESPONSES))
        self.assertEqual(len(scripted), 12)
        self.assertEqual(grounded, scripted)
        # The deliberate governance defect in the fixture survives grounding.
        self.assertTrue(any(s.startswith("quote_unverified") and "EV-03" in s
                            for s in grounded["GOVERNANCE"][4]))


class ChunkingFeedsMoreEvidence(unittest.TestCase):
    """Why CPS splits a long document into chunks before sending it: Call A
    keeps at most MAX_ITEMS_PER_PAGE items per page, so one 30-sentence page
    yields twelve, and the same text as three pages yields all thirty."""

    SENTENCES = ["Fact number %d about the borrower is stated here plainly." % n
                 for n in range(1, 31)]

    def extract(self, name, pages):
        conn = _fresh_db(name)
        try:
            case = intake_service.create_case(conn, {
                "borrower_name": "Chunk Probe Ltd", "model_code": "CORP_V1",
                "assessment_date": "2026-08-27"}, "analyst.a", NOW)["case"]
            intake_service.add_document(conn, case["id"], {
                "doc_type": "annual_report", "filename": "long.txt",
                "pages": pages}, "analyst.a", NOW)
            return extraction_service.extract(
                conn, case["id"], "analyst.a", NOW,
                client=GroundedScriptedClient(acme_case.MODEL_RESPONSES),
                max_workers=1)
        finally:
            conn.close()

    def test_one_page_is_capped(self):
        out = self.extract("test_chunk_one.db",
                           [{"page_no": 1, "text": " ".join(self.SENTENCES)}])
        self.assertEqual(out["kept"], extraction_service.MAX_ITEMS_PER_PAGE)

    def test_three_chunks_keep_every_sentence(self):
        pages = [{"page_no": n + 1, "text": " ".join(self.SENTENCES[n * 10:(n + 1) * 10])}
                 for n in range(3)]
        out = self.extract("test_chunk_three.db", pages)
        self.assertEqual(out["kept"], 30)
        self.assertGreater(out["kept"], extraction_service.MAX_ITEMS_PER_PAGE)


if __name__ == "__main__":
    unittest.main()
