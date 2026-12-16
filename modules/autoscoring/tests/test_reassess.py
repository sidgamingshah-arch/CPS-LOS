"""Re-running Call B, for the whole case or one parameter.

Three things a re-run must not do, and they are the tests:

It must not lose the other parameters. Readers resolve "the current assessment"
through the latest run, so a one-parameter run would blank the other eleven.

It must not launder AI output into analyst input. Manual mode passes every
non-numeric parameter through as analyst-answered, so feeding it the merged
answers -- which layer AI recommendations underneath decisions -- would make the
AI-off reproduction stand on the model it exists to exclude.

It must not touch a published case, and it must not silently leave an analyst
decision looking settled when the recommendation it was taken against is gone.
"""
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request

from tests.helpers import ROOT, ApiClient, seed_users

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import acme_case as fx

from api import (
    assessment_service, db, ledger_bridge, repo, server, service,
)
from api.service import NotFound, ServiceError
from api.view import case_payload
from assessment import ScriptedClient
from seed_db import seed

NOW = "2026-08-28T14:00:00Z"
LATER = "2026-08-28T15:00:00Z"


def client():
    return ScriptedClient(fx.MODEL_RESPONSES, model_id="scripted-b")


def fresh():
    conn = db.open_db(":memory:")
    return conn, seed(conn)


class LedgerBridge(unittest.TestCase):
    """The orchestrator and the validation chain take a CaseLedger, so the rows
    have to load back into one. Quote verification needs the page text."""

    def setUp(self):
        self.conn, self.case_id = fresh()
        self.ledger = ledger_bridge.case_ledger(self.conn, self.case_id)

    def test_every_current_evidence_item_is_present(self):
        stored = {e["id"] for e in repo.evidence(self.conn, self.case_id)}
        self.assertEqual({e.id for e in self.ledger.all_evidence()}, stored)

    def test_page_text_is_available_at_a_cited_anchor(self):
        item = self.ledger.evidence("EV-02")
        self.assertIn("nine directors",
                      self.ledger.page_text(item.source_ref_id) or "")

    def test_a_superseded_item_is_not_loaded(self):
        db.insert(self.conn, "evidence_item", {
            "id": "EV-90", "case_id": self.case_id, "entity_id": "ENT-ACME",
            "kind": "fact", "claim_text": "restated",
            "verbatim_quote": "Replaced.", "source_ref_id": "SR-0034",
            "source_tier": 2, "doc_type": "annual_report",
            "supersedes_id": "EV-02", "created_at": NOW})
        fresh_ledger = ledger_bridge.case_ledger(self.conn, self.case_id)
        ids = {e.id for e in fresh_ledger.all_evidence()}
        self.assertIn("EV-90", ids)
        self.assertNotIn("EV-02", ids)

    def test_the_ledger_is_scoped_to_one_case(self):
        self.assertEqual(self.ledger.case_id, self.case_id)


class WholeCase(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = fresh()

    def test_a_run_assesses_every_parameter(self):
        out = assessment_service.assess(self.conn, self.case_id, "analyst.sshah",
                                        NOW, client=client())
        self.assertIsNone(out["scope"])
        self.assertEqual(out["carried_forward"], [])
        self.assertEqual(len(out["assessed"]), 12)

    def test_a_run_is_appended_not_overwritten(self):
        first = assessment_service.assess(self.conn, self.case_id, "a", NOW,
                                          client=client())["run_id"]
        second = assessment_service.assess(self.conn, self.case_id, "a", LATER,
                                           client=client())["run_id"]
        self.assertNotEqual(first, second)
        runs = db.rows(self.conn, "SELECT id FROM assessment_run WHERE case_id = ?",
                       (self.case_id,))
        self.assertEqual(len(runs), 3)      # the seed's run, plus these two
        self.assertEqual(repo.latest_run(self.conn, self.case_id)["id"], second)

    def test_the_run_records_who_ran_it_and_in_what_mode(self):
        assessment_service.assess(self.conn, self.case_id, "Analyst.SShah", NOW,
                                  client=client())
        run = repo.latest_run(self.conn, self.case_id)
        self.assertEqual(run["started_by"], "analyst.sshah")
        self.assertEqual(run["mode"], "ai_assisted")
        self.assertIsNone(run["scope"])

    def test_it_is_audited(self):
        assessment_service.assess(self.conn, self.case_id, "a", NOW,
                                  client=client())
        actions = [r["action"] for r in repo.audit(self.conn, self.case_id)]
        self.assertIn("assessment.ran", actions)

    def test_no_provider_refuses_rather_than_inventing_recommendations(self):
        with self.assertRaises(ServiceError) as caught:
            assessment_service.assess(self.conn, self.case_id, "a", NOW,
                                      client=None)
        self.assertEqual(caught.exception.code, "no_model_provider")
        self.assertEqual(caught.exception.status, 501)

    def test_a_bad_mode_is_refused(self):
        with self.assertRaises(ServiceError) as caught:
            assessment_service.assess(self.conn, self.case_id, "a", NOW,
                                      client=client(), mode="turbo")
        self.assertEqual(caught.exception.code, "bad_mode")

    def test_a_published_case_refuses_a_re_run(self):
        for code, option in [("GOVERNANCE", "C"), ("COMPETITIVE_POSITION", "B"),
                             ("ADVERSE_DEVELOPMENTS", "A"),
                             ("MANAGEMENT_EXPERIENCE", "B"),
                             ("CUSTOMER_CONCENTRATION", "B"),
                             ("ACCOUNT_CONDUCT", "B")]:
            service.record_decision(self.conn, self.case_id, code, "modify",
                                    option, "analyst.sshah", "", NOW)
        service.publish(self.conn, self.case_id, "head.b", NOW)
        with self.assertRaises(ServiceError) as caught:
            assessment_service.assess(self.conn, self.case_id, "a", LATER,
                                      client=client())
        self.assertEqual(caught.exception.code, "case_published")

    def test_an_unknown_case_is_not_found(self):
        with self.assertRaises(NotFound):
            assessment_service.assess(self.conn, "CASE-nope", "a", NOW,
                                      client=client())


class OneParameter(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = fresh()

    def test_a_scoped_run_keeps_every_other_parameter(self):
        """The failure this exists to prevent: readers resolve the current
        assessment through the latest run, so a one-parameter run would blank the
        other eleven."""
        out = assessment_service.assess(self.conn, self.case_id, "a", NOW,
                                        client=client(),
                                        parameter_code="GOVERNANCE")
        self.assertEqual(out["scope"], "GOVERNANCE")
        self.assertEqual(out["assessed"], ["GOVERNANCE"])
        self.assertEqual(len(out["carried_forward"]), 11)
        run = repo.latest_run(self.conn, self.case_id)
        stored = repo.parameter_assessments(self.conn, self.case_id, run["id"])
        self.assertEqual(len(stored), 12)
        self.assertEqual(len(case_payload(self.conn, self.case_id)["assessments"]),
                         12)

    def test_a_carried_row_names_the_run_it_came_from(self):
        """Carrying forward keeps the run complete; naming the source keeps it
        honest about what was actually re-assessed."""
        original = repo.latest_run(self.conn, self.case_id)["id"]
        assessment_service.assess(self.conn, self.case_id, "a", NOW,
                                  client=client(), parameter_code="GOVERNANCE")
        run = repo.latest_run(self.conn, self.case_id)
        stored = repo.parameter_assessments(self.conn, self.case_id, run["id"])
        self.assertIsNone(stored["GOVERNANCE"]["carried_from_run_id"])
        self.assertEqual(stored["MANAGEMENT_EXPERIENCE"]["carried_from_run_id"],
                         original)

    def test_carried_citations_travel_with_the_row(self):
        """Otherwise a scoped re-run would silently strip the evidence behind
        every parameter it did not touch."""
        before = repo.parameter_assessments(
            self.conn, self.case_id,
            repo.latest_run(self.conn, self.case_id)["id"])
        assessment_service.assess(self.conn, self.case_id, "a", NOW,
                                  client=client(), parameter_code="GOVERNANCE")
        after = repo.parameter_assessments(
            self.conn, self.case_id,
            repo.latest_run(self.conn, self.case_id)["id"])
        for code in before:
            if code == "GOVERNANCE":
                continue
            self.assertEqual(sorted(after[code]["cited"]),
                             sorted(before[code]["cited"]), code)

    def test_a_numeric_parameter_is_refused(self):
        with self.assertRaises(ServiceError) as caught:
            assessment_service.assess(self.conn, self.case_id, "a", NOW,
                                      client=client(), parameter_code="TOL_TNW")
        self.assertEqual(caught.exception.code, "engine_answered")

    def test_an_unknown_parameter_is_not_found(self):
        with self.assertRaises(NotFound):
            assessment_service.assess(self.conn, self.case_id, "a", NOW,
                                      client=client(),
                                      parameter_code="LIQUIDITY_HEADROOM")

    def test_only_the_scoped_parameter_gets_a_fresh_llm_call(self):
        before = len(repo.llm_calls(self.conn, self.case_id))
        assessment_service.assess(self.conn, self.case_id, "a", NOW,
                                  client=client(), parameter_code="GOVERNANCE")
        self.assertEqual(len(repo.llm_calls(self.conn, self.case_id)), before + 1)


class AnalystDecisionsSurvive(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = fresh()
        service.record_decision(self.conn, self.case_id, "GOVERNANCE", "modify",
                                "C", "analyst.sshah", "reviewed", NOW)

    def test_a_re_run_does_not_change_the_answer_the_engine_uses(self):
        config, _ = service.frozen(self.conn, self.case_id)
        before = service.build_inputs(self.conn, self.case_id, config)[0]
        assessment_service.assess(self.conn, self.case_id, "a", LATER,
                                  client=client())
        after = service.build_inputs(self.conn, self.case_id, config)[0]
        self.assertEqual(after.answers["GOVERNANCE"].option_code, "C")
        self.assertEqual(after.answers["GOVERNANCE"].source, "analyst")
        self.assertEqual(before.answers["GOVERNANCE"],
                         after.answers["GOVERNANCE"])

    def test_a_decision_taken_before_the_run_is_flagged_stale(self):
        """It still stands, but it was taken against a recommendation that has
        since been replaced, and would otherwise look settled."""
        self.assertEqual(assessment_service.stale_decisions(
            self.conn, self.case_id), {})
        assessment_service.assess(self.conn, self.case_id, "a", LATER,
                                  client=client())
        stale = assessment_service.stale_decisions(self.conn, self.case_id)
        self.assertIn("GOVERNANCE", stale)

    def test_the_stale_flag_reaches_the_payload_as_a_review_reason(self):
        assessment_service.assess(self.conn, self.case_id, "a", LATER,
                                  client=client())
        block = case_payload(self.conn, self.case_id)["assessments"]["GOVERNANCE"]
        self.assertTrue(block["decision_is_stale"])
        self.assertTrue(block["review_required"])
        self.assertTrue(any("decision is stale" in r
                            for r in block["review_reasons"]))

    def test_a_carried_forward_parameter_is_not_flagged_stale(self):
        """Its recommendation did not move, so nothing about the decision changed."""
        service.record_decision(self.conn, self.case_id, "MANAGEMENT_EXPERIENCE",
                                "modify", "B", "analyst.sshah", "", NOW)
        assessment_service.assess(self.conn, self.case_id, "a", LATER,
                                  client=client(), parameter_code="GOVERNANCE")
        stale = assessment_service.stale_decisions(self.conn, self.case_id)
        self.assertIn("GOVERNANCE", stale)
        self.assertNotIn("MANAGEMENT_EXPERIENCE", stale)

    def test_deciding_again_after_the_run_clears_the_flag(self):
        assessment_service.assess(self.conn, self.case_id, "a", LATER,
                                  client=client())
        service.record_decision(self.conn, self.case_id, "GOVERNANCE", "modify",
                                "C", "analyst.sshah", "re-reviewed",
                                "2026-08-28T16:00:00Z")
        self.assertNotIn("GOVERNANCE", assessment_service.stale_decisions(
            self.conn, self.case_id))


class ManualModeIsGenuinelyAiOff(unittest.TestCase):
    """The claim model risk is offered: a repeatable reproduction of any rating
    with the AI switched off. It only holds if manual mode uses nothing the model
    produced."""

    def setUp(self):
        self.conn, self.case_id = fresh()

    def manual(self):
        return assessment_service.assess(self.conn, self.case_id, "a", NOW,
                                         client=client(), mode="manual")

    def stored(self):
        run = repo.latest_run(self.conn, self.case_id)
        return repo.parameter_assessments(self.conn, self.case_id, run["id"])

    def test_manual_mode_makes_no_model_call(self):
        before = len(repo.llm_calls(self.conn, self.case_id))
        self.manual()
        self.assertEqual(len(repo.llm_calls(self.conn, self.case_id)), before)

    def test_manual_mode_runs_without_any_provider_at_all(self):
        out = assessment_service.assess(self.conn, self.case_id, "a", NOW,
                                        client=None, mode="manual")
        self.assertEqual(out["mode"], "manual")

    def test_an_undecided_parameter_comes_out_insufficient_not_recommended(self):
        """The laundering bug: passing the merged answers here would re-persist
        every AI recommendation as an analyst-answered passthrough, and the
        reproduction would still be resting on the model."""
        self.manual()
        stored = self.stored()
        self.assertEqual(stored["GOVERNANCE"]["state"], "insufficient_evidence")
        self.assertIsNone(stored["GOVERNANCE"]["recommended_option"])
        self.assertEqual(stored["COMPETITIVE_POSITION"]["state"],
                         "insufficient_evidence")

    def test_a_decided_parameter_keeps_the_analysts_own_answer(self):
        service.record_decision(self.conn, self.case_id, "GOVERNANCE", "modify",
                                "C", "analyst.sshah", "", NOW)
        self.manual()
        stored = self.stored()
        self.assertEqual(stored["GOVERNANCE"]["state"], "answered")
        self.assertEqual(stored["GOVERNANCE"]["recommended_option"], "C")

    def test_numeric_parameters_still_resolve_from_the_financials(self):
        """They never involved a model, so switching the AI off changes nothing
        about them."""
        self.manual()
        stored = self.stored()
        for code in ("TOL_TNW", "DEBT_EBITDA", "CURRENT_RATIO", "ROCE"):
            self.assertEqual(stored[code]["state"], "answered", code)
            self.assertIsNotNone(stored[code]["recommended_option"], code)

    def test_an_ai_off_reproduction_of_an_undecided_case_cannot_publish(self):
        """The honest answer. You cannot reproduce a rating with the AI switched
        off if the AI was the only thing that answered half the scorecard, and
        the result says so rather than quietly substituting its output."""
        self.manual()
        problems = service.publish_readiness(self.conn, self.case_id)
        self.assertTrue(problems)


class SeederSharesOnePath(unittest.TestCase):
    def test_the_seeder_persists_through_the_same_service(self):
        """A second copy of this logic in the seeder is how two payload builders
        drifted once already."""
        with open(os.path.join(ROOT, "scripts", "seed_db.py"),
                  encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn("assessment_service.persist_run", source)
        self.assertNotIn('db.insert(conn, "parameter_assessment"', source)
        self.assertNotIn('db.insert(conn, "assessment_run"', source)


# ── over HTTP ────────────────────────────────────────────────────────────────
class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = os.path.join(ROOT, "var", "test_reassess.db")
        os.makedirs(os.path.dirname(cls.db_path), exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        cls.case_id = seed(conn)
        seed_users(conn)
        conn.close()
        server.set_assessment_client(client())
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.set_assessment_client(None)

    def call(self, method, path, body=None, actor="analyst.a"):
        if actor is None:
            return ApiClient(self.port, username=None).call(method, path, body)
        if not hasattr(type(self), "_clients"):
            type(self)._clients = {}
        if actor not in self._clients:
            self._clients[actor] = ApiClient(self.port, actor)
        return self._clients[actor].call(method, path, body)

    def test_whole_case_re_assessment_over_http(self):
        status, body = self.call("POST", "/api/cases/%s/assess" % self.case_id)
        self.assertEqual(status, 200)
        self.assertEqual(len(body["assessed"]), 12)
        self.assertIsNone(body["scope"])

    def test_parameter_re_assessment_over_http_keeps_the_rest(self):
        status, body = self.call(
            "POST", "/api/cases/%s/assess/GOVERNANCE" % self.case_id)
        self.assertEqual(status, 200)
        self.assertEqual(body["assessed"], ["GOVERNANCE"])
        self.assertEqual(len(body["carried_forward"]), 11)
        _, payload = self.call("GET", "/api/cases/%s" % self.case_id)
        self.assertEqual(len(payload["assessments"]), 12)

    def test_manual_mode_over_http(self):
        status, body = self.call("POST", "/api/cases/%s/assess" % self.case_id,
                                 {"mode": "manual"})
        self.assertEqual(status, 200)
        self.assertEqual(body["mode"], "manual")

    def test_a_numeric_parameter_over_http_is_409(self):
        status, body = self.call(
            "POST", "/api/cases/%s/assess/TOL_TNW" % self.case_id)
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "engine_answered")

    def test_an_unknown_parameter_over_http_is_404(self):
        status, _ = self.call("POST", "/api/cases/%s/assess/NOPE" % self.case_id)
        self.assertEqual(status, 404)

    def test_a_bad_mode_over_http_is_400(self):
        status, body = self.call("POST", "/api/cases/%s/assess" % self.case_id,
                                 {"mode": "turbo"})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "bad_mode")

    def test_re_assessment_requires_a_session(self):
        status, body = self.call("POST", "/api/cases/%s/assess" % self.case_id,
                                 actor=None)
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "not_authenticated")

    def test_wrong_method_is_405(self):
        status, _ = self.call("GET", "/api/cases/%s/assess" % self.case_id)
        self.assertEqual(status, 405)


if __name__ == "__main__":
    unittest.main()
