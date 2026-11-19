"""`arrived after` means INSERTED after, not "was not shown to the model".

THE BUG, found while designing the factor card rather than by any test. When
the prompt acquired an evidence budget, what a factor is shown became the 80
most relevant items of however many there are. The case payload and the
adjudication check both still defined "evidence that arrived after this
answer" as "available now, and not among what the model was shown" -- so on a
60-page report with 186 items per factor, EVERY factor announced that 106
pieces of evidence had arrived after it was assessed, when nothing had: they
were withheld by the budget. Re-running could not clear it, because a re-run
withholds the same 106. Adjudication raised a MEDIUM finding against each
factor -- "accepting it would accept an answer formed without it" -- which put
a review reason and an acknowledgement obligation on all of them.

Neither test suite noticed, because every fixture is smaller than the budget.
These build one that is not.
"""
import os
import re
import sys
import unittest

from tests.helpers import ROOT

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import (  # noqa: E402
    adjudication_service, assessment_service, db, extraction_service,
    intake_service, migrate, repo,
)
from api.view import arrived_after, case_payload  # noqa: E402
from assessment.llm import LLMResponse  # noqa: E402

NOW = "2026-11-08T10:00:00Z"
ACTOR = "analyst.a"


class Provider:
    """Extracts one item per long-enough sentence, and answers every factor
    from the first evidence item it was shown."""
    model_id = "scripted"

    def complete_json(self, system, user, schema, phash, version):
        if phash.startswith("extraction/"):
            items = []
            for block in user.split("--- PAGE ")[1:]:
                page = int(block.split(" ---")[0])
                body = block.split("---", 1)[1]
                for sentence in [s.strip() for s in body.split(".")
                                 if len(s.strip()) > 45]:
                    items.append({"page_no": page, "kind": "fact",
                                  "claim": sentence[:80], "quote": sentence})
            return LLMResponse({"items": items}, "{}", self.model_id, version,
                               phash)
        code = re.search(r"Parameter: .*?\(([A-Za-z0-9_.\-]+)\)", user)
        first = re.search(r'<evidence id="([^"]+)"[^>]*>\n(.*?)\n</evidence>',
                          user, re.S)
        tail = re.split(r"(?:Available answer options|Bands) "
                        r"\(you may return only one of these codes\):",
                        user)[-1]
        options = re.findall(r"^  ([A-Za-z0-9_.\-]+) — ", tail, re.M)
        if not (code and first and options):
            return LLMResponse(None, "", self.model_id, version, phash,
                               error="nothing to answer from")
        subs = re.findall(r"^  ([A-Za-z0-9_.\-]+) — .*\(weight ", user, re.M)
        return LLMResponse({
            "parameter_code": code.group(1), "status": "completed",
            "recommended_option": options[0], "confidence": 0.8,
            "rationale": "Supported by the disclosure.",
            "positive_evidence": [first.group(1)], "negative_evidence": [],
            "contradictions": [], "missing_information": [],
            "quotes": {first.group(1): first.group(2)},
            "sub_parameter_findings": [
                {"code": s, "addressed": True, "status": "AVAILABLE",
                 "finding": "Addressed."} for s in subs]},
            "{}", self.model_id, version, phash)


def pages(count, tag):
    """`count` pages of distinct sentences, so no quote repeats."""
    return [{"page_no": n, "text": "\n".join(
        "The %s section reports measure number %d-%d for the year, recorded "
        "against its own stated basis and period." % (tag, n, k)
        for k in range(6))} for n in range(1, count + 1)]


def a_big_assessed_case():
    """More than the 80-item budget, assessed, with nothing added since."""
    conn = db.open_db(":memory:")
    case_id = intake_service.create_case(conn, {
        "borrower_name": "Big Report Limited",
        "model_code": "SME_MANUFACTURING_V1",
        "assessment_date": "2026-11-08"}, ACTOR, NOW)["case"]["id"]
    intake_service.add_document(conn, case_id, {
        "doc_type": "annual_report", "filename": "ar.pdf",
        "reporting_date": "2026-03-31", "pages": pages(20, "first")},
        ACTOR, NOW)
    provider = Provider()
    extraction_service.extract(conn, case_id, ACTOR, NOW, client=provider)
    assessment_service.assess(conn, case_id, ACTOR, NOW, client=provider)
    return conn, case_id, provider


class AnAnswerIsNotOutOfDateBecauseTheBudgetLeftItemsOut(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.conn, cls.case_id, cls.provider = a_big_assessed_case()
        cls.payload = case_payload(cls.conn, cls.case_id)

    def test_the_case_really_exceeds_the_budget(self):
        """Otherwise nothing below proves anything: this is the condition the
        old definition got wrong, and no smaller fixture can reach it."""
        a = self.payload["assessments"]["IR_GOV_POLICY"]
        self.assertGreater(a["evidence_withheld"], 0,
                           "the fixture fits inside the budget, so it cannot "
                           "show the bug it exists to show")
        self.assertGreater(len(a["available_ids"]), a["evidence_offered"])

    def test_no_factor_claims_evidence_arrived_when_none_did(self):
        wrong = {code: len(a["new_since_assessment"])
                 for code, a in self.payload["assessments"].items()
                 if a["new_since_assessment"]}
        self.assertEqual(wrong, {},
                         "factors report evidence arriving after their "
                         "assessment when nothing was added: %s" % wrong)

    def test_adjudication_raises_no_out_of_date_finding(self):
        """The same set difference fed this, and a MEDIUM finding on every
        factor is a review obligation on every factor."""
        adjudication_service.run(self.conn, self.case_id, ACTOR, NOW,
                                 client=None, include_model=False)
        found = adjudication_service.payload(self.conn, self.case_id)
        out_of_date = [f for f in found["findings"]
                       if f["kind"] == "assessment_out_of_date"]
        self.assertEqual(out_of_date, [])

    def test_a_rerun_agrees_that_nothing_is_new(self):
        """The alarm used to be unclearable: re-running withholds the same
        items again. It has to read the same after a re-run as before."""
        assessment_service.assess(self.conn, self.case_id, ACTOR, NOW,
                                  client=self.provider,
                                  parameter_code="IR_GOV_POLICY")
        again = case_payload(self.conn, self.case_id)
        self.assertEqual(
            again["assessments"]["IR_GOV_POLICY"]["new_since_assessment"], [])


class EvidenceThatDidArriveIsStillFlagged(unittest.TestCase):
    """The other half. Fixing the false alarm by never alarming would pass the
    class above, so this is what stops that."""

    def setUp(self):
        self.conn, self.case_id, self.provider = a_big_assessed_case()
        before = {i["id"] for i in repo.evidence(self.conn, self.case_id)}
        doc = intake_service.add_document(self.conn, self.case_id, {
            "doc_type": "annual_report", "filename": "supplement.pdf",
            "reporting_date": "2026-03-31", "pages": pages(2, "second")},
            ACTOR, NOW)["document"]
        extraction_service.extract(self.conn, self.case_id, ACTOR, NOW,
                                   client=self.provider,
                                   document_id=doc["id"])
        self.arrived = {i["id"] for i in repo.evidence(self.conn, self.case_id)
                        } - before

    def test_something_really_arrived(self):
        self.assertTrue(self.arrived)

    def test_exactly_the_new_items_are_flagged(self):
        a = case_payload(self.conn, self.case_id)["assessments"][
            "IR_GOV_POLICY"]
        flagged = set(a["new_since_assessment"])
        self.assertEqual(flagged, self.arrived,
                         "flagged: %d, arrived: %d; anything beyond the "
                         "arrivals is a budget-withheld item mislabelled, and "
                         "anything short is evidence the answer never saw"
                         % (len(flagged), len(self.arrived)))

    def test_adjudication_does_raise_it(self):
        adjudication_service.run(self.conn, self.case_id, ACTOR, NOW,
                                 client=None, include_model=False)
        found = adjudication_service.payload(self.conn, self.case_id)
        out_of_date = [f for f in found["findings"]
                       if f["kind"] == "assessment_out_of_date"
                       and "IR_GOV_POLICY" in f["parameters"]]
        self.assertTrue(out_of_date)
        self.assertEqual(set(out_of_date[0]["evidence_ids"]), self.arrived)

    def test_a_rerun_of_that_factor_clears_it(self):
        assessment_service.assess(self.conn, self.case_id, ACTOR, NOW,
                                  client=self.provider,
                                  parameter_code="IR_GOV_POLICY")
        a = case_payload(self.conn, self.case_id)["assessments"][
            "IR_GOV_POLICY"]
        self.assertEqual(a["new_since_assessment"], [])

    def test_a_carried_forward_answer_keeps_its_own_horizon(self):
        """THE SUBTLE ONE. Re-running one factor writes a new run and carries
        every other factor's answer across. If the carry stamped the new run's
        horizon on them, re-running ANY factor would silently declare ALL the
        others up to date against evidence they never saw.
        """
        assessment_service.assess(self.conn, self.case_id, ACTOR, NOW,
                                  client=self.provider,
                                  parameter_code="IR_GOV_POLICY")
        payload = case_payload(self.conn, self.case_id)
        other = payload["assessments"]["IR_TECH_CHANGE"]
        self.assertEqual(
            set(other["new_since_assessment"]), self.arrived,
            "a different factor was carried forward past the new evidence "
            "and now reads as current, which it is not")
        self.assertEqual(
            payload["assessments"]["IR_GOV_POLICY"]["new_since_assessment"],
            [])


class TheDefinitionItself(unittest.TestCase):

    def test_an_item_inserted_past_the_horizon_is_new(self):
        self.assertEqual(
            arrived_after({"a": 5, "b": 9}, ["a", "b"], [], horizon=7), ["b"])

    def test_an_item_at_or_before_the_horizon_was_there(self):
        """At: the horizon IS the last rowid that existed."""
        self.assertEqual(
            arrived_after({"a": 5, "b": 7}, ["a", "b"], [], horizon=7), [])

    def test_what_was_shown_is_never_new(self):
        self.assertEqual(
            arrived_after({"a": 9}, ["a"], ["a"], horizon=7), [])

    def test_no_horizon_means_not_shown_is_new(self):
        """A row from before the budget existed. Offered WAS everything
        available then, so the original rule is exact for it."""
        self.assertEqual(
            arrived_after({"a": 1, "b": 2}, ["a", "b"], ["a"], horizon=None),
            ["b"])

    def test_an_item_with_no_known_position_is_treated_as_new(self):
        """Conservative: an unplaceable item is flagged, never hidden."""
        self.assertEqual(arrived_after({}, ["ghost"], [], horizon=7),
                         ["ghost"])


class TheColumn(unittest.TestCase):

    def test_the_schema_has_it(self):
        conn = db.open_db(":memory:")
        columns = {r["name"] for r in conn.execute(
            "PRAGMA table_info(parameter_assessment)")}
        self.assertIn("evidence_horizon", columns)

    def test_the_migration_adds_it_without_inventing_a_value(self):
        """NULL is the correct backfill, not a gap: see migrate._to_16."""
        conn = db.open_db(":memory:")
        conn.execute("ALTER TABLE parameter_assessment "
                     "DROP COLUMN evidence_horizon")
        self.assertEqual(len(migrate._to_16(conn)), 1)
        self.assertEqual(migrate._to_16(conn), [], "not idempotent")
        columns = {r["name"]: r for r in conn.execute(
            "PRAGMA table_info(parameter_assessment)")}
        self.assertIn("evidence_horizon", columns)
        self.assertIsNone(columns["evidence_horizon"]["dflt_value"])


if __name__ == "__main__":
    unittest.main()
