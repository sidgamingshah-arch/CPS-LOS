"""The stored explanation of a published rating.

Model risk governance asks one question of an AI-assisted rating: for this
specific decision, what drove it? The tests here assert the two properties that
make the stored document an answer rather than a gesture.

IT IS A SNAPSHOT, NOT A VIEW. Reading it back must not depend on live tables, so
superseding the evidence a rating cited cannot change what the rating appears to
rest on.

IT IS NOT HOLLOW. A document full of correctly-named but empty fields would pass
any structural check while telling an auditor nothing. Three fields were silently
empty on the first cut -- `kind` read a config key that does not exist, `claim`
and `url` read column names that repo aliases -- so the field-level assertions
below check real values from the fixture, not just presence.
"""
import json
import os
import sys
import unittest

from tests.helpers import ROOT

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import db, explain_service, repo, service
from api.service import NotFound, ServiceError
from explain import DOCUMENT_VERSION
from explain.build import build_explanation
from seed_db import seed

NOW = "2026-08-28T12:00:00Z"
DECISIONS = [("GOVERNANCE", "C"), ("COMPETITIVE_POSITION", "B"),
             ("ADVERSE_DEVELOPMENTS", "A"), ("MANAGEMENT_EXPERIENCE", "B"),
             ("CUSTOMER_CONCENTRATION", "B"), ("ACCOUNT_CONDUCT", "B")]


def published_case():
    conn = db.open_db(":memory:")
    case_id = seed(conn)
    for code, option in DECISIONS:
        service.record_decision(conn, case_id, code, "modify", option,
                                "analyst.sshah", "", NOW)
    service.publish(conn, case_id, "head.b", NOW)
    return conn, case_id


class WrittenAtPublish(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = published_case()

    def test_publishing_stores_exactly_one_explanation(self):
        rows = explain_service.index(self.conn, self.case_id)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["document_version"], DOCUMENT_VERSION)
        self.assertEqual(rows[0]["final_grade"], "BBB")

    def test_a_second_explanation_for_one_rating_is_refused(self):
        """"The" explanation has to be unambiguous."""
        rating = repo.latest_rating(self.conn, self.case_id)
        document = explain_service.read(self.conn, self.case_id)["document"]
        with self.assertRaises(Exception):
            explain_service.store(self.conn, self.case_id, rating["id"],
                                  document, "head.b", NOW)

    def test_the_stored_document_cannot_be_edited_or_deleted(self):
        for sql in ("UPDATE rating_explanation SET document_json = '{}'",
                    "DELETE FROM rating_explanation"):
            with self.assertRaises(Exception, msg=sql):
                self.conn.execute(sql)

    def test_an_unpublished_case_has_no_explanation(self):
        conn = db.open_db(":memory:")
        case_id = seed(conn)
        self.assertEqual(explain_service.index(conn, case_id), [])
        with self.assertRaises(NotFound):
            explain_service.read(conn, case_id)

    def test_a_failure_to_build_the_document_aborts_the_publish(self):
        """The two writes share a transaction, because a published rating with no
        explanation is the gap the explanation exists to close."""
        conn = db.open_db(":memory:")
        case_id = seed(conn)
        for code, option in DECISIONS:
            service.record_decision(conn, case_id, code, "modify", option,
                                    "analyst.sshah", "", NOW)
        original = explain_service.build
        explain_service.build = lambda *a, **k: (_ for _ in ()).throw(
            RuntimeError("boom"))
        try:
            with self.assertRaises(RuntimeError):
                service.publish(conn, case_id, "head.b", NOW)
        finally:
            explain_service.build = original
        self.assertEqual(repo.get_case(conn, case_id)["status"], "in_assessment")
        published = [r for r in repo.all_ratings(conn, case_id)
                     if r["reason"] == "publish"]
        self.assertEqual(published, [], "the publish rating survived the rollback")
        self.assertEqual(explain_service.index(conn, case_id), [])


class ItIsASnapshot(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = published_case()
        self.document = explain_service.read(
            self.conn, self.case_id)["document"]

    def test_reading_it_back_is_byte_identical(self):
        again = explain_service.read(self.conn, self.case_id)["document"]
        self.assertEqual(json.dumps(self.document, sort_keys=True),
                         json.dumps(again, sort_keys=True))

    def test_superseding_the_cited_evidence_does_not_change_the_document(self):
        """A join would show the auditor the replacement quote. The snapshot shows
        what the rating actually rested on."""
        before = json.dumps(self.document, sort_keys=True)
        db.insert(self.conn, "evidence_item", {
            "id": "EV-99", "case_id": self.case_id, "entity_id": "ENT-ACME",
            "kind": "fact", "claim_text": "restated",
            "verbatim_quote": "A completely different sentence.",
            "source_ref_id": "SR-0034", "source_tier": 2,
            "doc_type": "annual_report", "observed_date": "2025-06-30",
            "supersedes_id": "EV-02", "created_at": NOW})
        after = explain_service.read(self.conn, self.case_id)["document"]
        self.assertEqual(before, json.dumps(after, sort_keys=True))
        self.assertIn("The Board comprises nine directors",
                      json.dumps(after))

    def test_the_builder_reads_no_database(self):
        """It is pure over its arguments, which is what makes the snapshot
        property enforceable rather than aspirational."""
        import inspect
        source = inspect.getsource(build_explanation)
        for banned in ("conn", "db.", "repo.", "compute("):
            self.assertNotIn(banned, source, banned)


class ItIsNotHollow(unittest.TestCase):
    """Every field asserted here was silently empty at some point, or would be if
    a column were renamed. Presence is not the test; a real value is."""

    @classmethod
    def setUpClass(cls):
        conn, case_id = published_case()
        cls.document = explain_service.read(conn, case_id)["document"]
        cls.by_code = {p["parameter_code"]: p
                       for p in cls.document["parameters"]}

    def test_the_case_header_identifies_the_frozen_model(self):
        case = self.document["case"]
        self.assertEqual(case["model_code"], "CORP_V1")
        self.assertTrue(case["config_hash"])
        self.assertEqual(case["assessment_date"], "2026-08-27")

    def test_every_engine_step_is_present_in_order(self):
        steps = self.document["steps"]
        self.assertTrue(steps)
        self.assertEqual([s["step"] for s in steps],
                         sorted(s["step"] for s in steps))
        self.assertIn("base_score_to_grade", [s["name"] for s in steps])

    def test_the_arithmetic_can_be_rechecked_by_hand(self):
        """Weights and per-option scores are copied in, so a reviewer can
        recompute a silo score with a calculator and no access to the config."""
        self.assertTrue(self.document["aggregation"])
        for silo in self.document["silos"]:
            self.assertIsNotNone(silo["weight"], silo["code"])
        for code, block in self.by_code.items():
            self.assertIsNotNone(block["weight"], code)
            self.assertTrue(block["options_offered"], code)
            for option in block["options_offered"]:
                self.assertIsNotNone(option["score"], code)

    def test_every_parameter_carries_its_type_and_definition(self):
        for code, block in self.by_code.items():
            self.assertIn(block["parameter_type"],
                          ("ai_qualitative", "numeric_derived", "analyst"), code)
            self.assertTrue(block["parameter_name"], code)

    def test_the_recommendation_and_the_decision_are_kept_apart(self):
        """Merging them into one answer would erase the only thing model risk
        actually asks: where a person overruled the model."""
        governance = self.by_code["GOVERNANCE"]
        self.assertEqual(governance["ai_recommendation"]["state"],
                         "insufficient_evidence")
        self.assertEqual(governance["analyst_decision"]["decision"], "modify")
        self.assertEqual(governance["analyst_decision"]["option_code"], "C")
        self.assertEqual(governance["final"]["option_code"], "C")
        self.assertEqual(governance["final"]["source"], "analyst")
        self.assertEqual(governance["final"]["score"], 40)

    def test_every_validation_downgrade_is_recorded_with_its_reason(self):
        """The chain can only downgrade, so these are the reasons an answer is
        weaker than the model claimed."""
        governance = self.by_code["GOVERNANCE"]
        failures = governance["ai_recommendation"]["validation_failures"]
        self.assertTrue(failures)
        self.assertTrue(any("minimum_evidence" in f for f in failures))
        self.assertTrue(any("quote not verified" in r for r in
                            governance["ai_recommendation"]["review_reasons"]))

    def test_citations_carry_the_quote_and_its_anchor_not_just_an_id(self):
        citations = self.by_code["GOVERNANCE"]["citations"]
        self.assertTrue(citations)
        for citation in citations:
            self.assertTrue(citation["verbatim_quote"], citation["evidence_id"])
            self.assertIsNotNone(citation["source_tier"])
            self.assertIn(citation["source_kind"], ("doc", "web"))
            if citation["source_kind"] == "doc":
                self.assertIsNotNone(citation["page_no"])
                self.assertTrue(citation["document_id"])
            self.assertIn("admissible", citation)

    def test_an_unverified_quote_is_flagged_on_the_citation(self):
        citations = self.by_code["GOVERNANCE"]["citations"]
        self.assertIn(False, [c["quote_verified"] for c in citations],
                      "the fixture cites an unverifiable quote on purpose")

    def test_the_model_calls_behind_the_rating_are_named(self):
        calls = self.document["provenance"]["llm_calls"]
        self.assertTrue(calls)
        for call in calls:
            self.assertTrue(call["model_id"])
            self.assertTrue(call["prompt_hash"])
        self.assertEqual(self.document["provenance"]["published_by"], "head.b")

    def test_numeric_derivations_carry_their_operands(self):
        derivations = self.document["numeric_derivations"]
        self.assertTrue(derivations)
        for derivation in derivations:
            self.assertTrue(derivation["formula"], derivation["parameter_code"])
            if derivation["outcome"] == "ok":
                self.assertTrue(derivation["operands"],
                                derivation["parameter_code"])

    def test_the_financials_show_extracted_against_confirmed(self):
        """The gap between them is the audit question: which figures did a person
        have to correct, and against what page."""
        financials = self.document["financials"]
        self.assertTrue(financials["accounts"])
        self.assertTrue(financials["confirmed_by"])
        self.assertTrue(financials["period_end"])
        corrected = [a for a in financials["accounts"] if a["corrected"]]
        self.assertTrue(corrected, "the fixture corrects a mis-extracted figure")
        for account in corrected:
            self.assertIsNotNone(account["extracted_minor_units"])
            self.assertNotEqual(account["extracted_minor_units"],
                                account["confirmed_minor_units"])

    def test_extracted_and_confirmed_are_compared_in_the_same_units(self):
        """Printing 6420.0 lakhs next to 62400000000 minor units invites the
        reader to conclude the analyst moved the figure by seven orders of
        magnitude. The comparable pair is the normalised one."""
        ebitda = [a for a in self.document["financials"]["accounts"]
                  if a["account_code"] == "EBITDA"][0]
        self.assertEqual(ebitda["extracted_as_declared"], "6420.0")
        self.assertEqual(ebitda["extracted_minor_units"], "64200000000")
        self.assertEqual(ebitda["confirmed_minor_units"], "62400000000")
        self.assertTrue(ebitda["corrected"])
        self.assertEqual(ebitda["declared_scale"], 100000.0)

    def test_an_uncorrected_figure_is_not_flagged(self):
        untouched = [a for a in self.document["financials"]["accounts"]
                     if not a["corrected_by"]]
        self.assertTrue(untouched)
        for account in untouched:
            self.assertIn(account["corrected"], (False, None),
                          account["account_code"])

    def test_values_are_text_so_no_float_round_trip_can_alter_them(self):
        for account in self.document["financials"]["accounts"]:
            for key in ("confirmed_minor_units", "extracted_as_declared",
                        "extracted_minor_units"):
                self.assertIsInstance(account[key], (str, type(None)),
                                      "%s %s" % (account["account_code"], key))

    def test_the_declaration_travels_with_every_figure(self):
        for account in self.document["financials"]["accounts"]:
            self.assertTrue(account["declaration_kind"], account["account_code"])
            self.assertTrue(account["currency"], account["account_code"])
            self.assertIsNotNone(account["declared_scale"],
                                 account["account_code"])

    def test_the_gate_report_travels_with_the_rating(self):
        """Empty on this fixture, and correctly so -- its payload passes all
        twelve gates, and the mis-extracted EBITDA is internally consistent so no
        gate can catch it. What matters is that the field is the stored report and
        not a recomputed one."""
        self.assertEqual(self.document["financials"]["validation_report"], [])

    def test_a_real_gate_finding_reaches_the_document(self):
        conn, case_id = published_case()
        # Rewrite history is impossible, so assert against the stored report the
        # builder reads rather than trying to mutate the confirmed submission.
        from explain.build import _financials_block
        block = _financials_block(
            {"id": "SUB-1", "validation_report": [
                {"gate": "balance_sheet_identity", "severity": "reject",
                 "message": "assets do not equal liabilities plus equity"}]},
            [{"account_code": "revenue", "period_start": "2024-04-01",
              "period_end": "2025-03-31", "period_type": "annual",
              "basis": "consolidated", "audit_status": "audited",
              "canonical_value": 1, "canonical_currency": "INR",
              "declared_scale": 1.0, "declaration_kind": "explicit",
              "proposed_value": None, "corrected_by": None}])
        self.assertEqual(block["validation_report"][0]["severity"], "reject")

    def test_no_string_field_is_a_stringified_none(self):
        """`str(None)` reaching a document would render as the word "None" to an
        auditor. This has bitten the UI before ("None p.None")."""
        blob = json.dumps(self.document)
        self.assertNotIn('"None"', blob)
        self.assertNotIn("p.None", blob)

    def test_the_sections_that_must_never_be_empty_are_populated(self):
        """The hollow-document failure mode, checked where it would actually
        matter. Sections that are legitimately empty on a clean case -- blockers,
        coherence, override -- are excluded by name rather than by accident."""
        for section in ("steps", "silos", "parameters", "aggregation",
                        "numeric_derivations", "rule_variables"):
            self.assertTrue(self.document[section], section)
        self.assertTrue(self.document["provenance"]["llm_calls"])
        self.assertTrue(self.document["financials"]["accounts"])

    def test_every_ai_assessed_parameter_carries_its_reasoning(self):
        """Scoped to the parameters an LLM actually answered. A numeric parameter
        having no citations is correct, not hollow."""
        ai_assessed = [b for b in self.by_code.values()
                       if b["parameter_type"] == "ai_qualitative"]
        self.assertTrue(ai_assessed)
        for block in ai_assessed:
            code = block["parameter_code"]
            recommendation = block["ai_recommendation"]
            self.assertIsNotNone(recommendation, code)
            self.assertTrue(recommendation["rationale"], code)
            self.assertTrue(recommendation["offered_ids"], code)
            self.assertTrue(recommendation["review_reasons"], code)
            self.assertTrue(block["definition"], code)

    def test_numeric_parameters_carry_no_citations_and_claim_none(self):
        numeric = [b for b in self.by_code.values()
                   if b["parameter_type"] == "numeric_derived"]
        self.assertTrue(numeric)
        for block in numeric:
            self.assertEqual(block["citations"], [], block["parameter_code"])
            self.assertEqual(block["final"]["source"], "engine",
                             block["parameter_code"])


class Endpoints(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = published_case()

    def test_reading_a_specific_rating_by_id(self):
        rating = repo.latest_rating(self.conn, self.case_id)
        out = explain_service.read(self.conn, self.case_id, rating["id"])
        self.assertEqual(out["rating_id"], rating["id"])

    def test_an_unknown_rating_id_is_not_found(self):
        with self.assertRaises(NotFound):
            explain_service.read(self.conn, self.case_id, 999999)


if __name__ == "__main__":
    unittest.main()
