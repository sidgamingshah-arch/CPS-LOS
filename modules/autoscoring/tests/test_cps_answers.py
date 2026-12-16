"""POST /api/cps/answers: answers with evidence for a CPS deal, and nothing else.

CPS's risk-service calls this behind its rating questionnaire's auto-score.
Decision of record: Auto-scoring supplies ANSWERS ONLY. CPS's deterministic
engine holds the grade of record, and a named human in CPS adopts each answer.
So these tests pin, in order:

* the route exists only in CPS embedded mode;
* every refusal comes BEFORE anything is written -- a malformed package, an
  unknown parameter, a parameter that is a FIGURE (numeric_derived,
  ai_measurement) or a person's (analyst), and a scripted fixture that cannot
  answer the model;
* on the fixture's own probe text the answers are exactly cps_probe.EXPECTED,
  every citation is quote-verified against the stored page and names the CPS
  document it came from, and the run is reported as calling no model;
* NO rating is stored for the case, the portfolio shows none, and the module's
  rating, decision and write routes refuse the case;
* a repeat replays the issued run by id; a CPS case id cannot be created or
  written to any other way.
"""
import json
import os
import sys
import threading
import unittest

from tests.helpers import ROOT, ApiClient, seed_users
from tests.test_cps_embedded import _request

sys.path.insert(0, os.path.join(ROOT, "fixtures"))

import acme_case                                         # noqa: E402
import cps_probe                                         # noqa: E402
from api import auth, db, repo, server                   # noqa: E402
from assessment import GroundedScriptedClient            # noqa: E402

SERVICE_PRINCIPAL = "cps-risk-service"
HEADERS = {"X-Actor": SERVICE_PRINCIPAL}
MAPPED = ["COMPETITIVE_POSITION", "CUSTOMER_CONCENTRATION", "GOVERNANCE",
          "MANAGEMENT_EXPERIENCE"]


def package(reference="HLX-PROBE-1", parameters=None, documents=None, **extra):
    body = {
        "cps_reference": reference, "entity_ref": "CP-PROBE",
        "model_code": "CORP_V1", "borrower_name": "Probe Chemicals Ltd",
        "industry": "CHEMICALS", "assessment_date": "2026-08-27",
        "requested_by": "risk.analyst",
        "parameters": MAPPED if parameters is None else parameters,
        "documents": ([{"cps_document_id": "501", "doc_type": "annual_report",
                        "filename": "probe-annual-report-fy2025.txt",
                        "pages": [{"page_no": 1, "text": cps_probe.PROBE_TEXT}]}]
                      if documents is None else documents),
    }
    body.update(extra)
    return body


class _Server(unittest.TestCase):
    DB_NAME = None
    EMBEDDED = True

    @classmethod
    def setUpClass(cls):
        cls.db_path = os.path.join(ROOT, "var", cls.DB_NAME)
        os.makedirs(os.path.dirname(cls.db_path), exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        seed_users(conn)
        conn.close()
        auth.reset_throttle()
        if cls.EMBEDDED:
            server.set_cps_embedded()
        else:
            server.clear_cps_embedded()
        server.set_assessment_client(GroundedScriptedClient(
            acme_case.MODEL_RESPONSES, model_id="scripted-fixture"))
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        server.clear_cps_embedded()
        server.set_assessment_client(None)

    def call(self, method, path, body=None, headers=HEADERS):
        return _request(self.port, method, path, body, headers)

    def rows(self, sql, args=()):
        conn = db.open_db(self.db_path)
        try:
            return db.rows(conn, sql, args)
        finally:
            conn.close()

    def cps_cases(self):
        return self.rows("SELECT id FROM rating_case WHERE id LIKE 'CPS-%'")


class OnlyWhenEmbedded(_Server):
    DB_NAME = "test_cps_answers_off.db"
    EMBEDDED = False

    def test_the_route_does_not_exist_standalone(self):
        client = ApiClient(self.port, "analyst.a")
        status, body = client.call("POST", "/api/cps/answers", package())
        self.assertEqual(status, 404, body)
        self.assertEqual(body["error"]["code"], "no_route")

    def test_health_carries_no_answers_endpoint_standalone(self):
        status, body = self.call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertNotIn("cps_embedded", body)


class Refusals(_Server):
    """Every refusal leaves no CPS case behind."""
    DB_NAME = "test_cps_answers_refusals.db"

    def assertRefused(self, body, status, code, expect_status):
        self.assertEqual(status, expect_status, body)
        self.assertEqual(body["error"]["code"], code, body)
        self.assertEqual(self.cps_cases(), [])

    def test_a_malformed_package_names_every_problem(self):
        status, body = self.call("POST", "/api/cps/answers", {})
        self.assertRefused(body, status, "invalid", 400)
        detail = " ".join(body["error"]["detail"])
        for field in ("cps_reference", "model_code", "borrower_name",
                      "assessment_date", "parameters"):
            self.assertIn(field, detail)

    def test_an_unknown_parameter(self):
        status, body = self.call("POST", "/api/cps/answers",
                                 package(parameters=["NO_SUCH_PARAMETER"]))
        self.assertRefused(body, status, "unknown_parameter", 400)

    def test_an_engine_computed_ratio_is_cps_own_figure(self):
        status, body = self.call("POST", "/api/cps/answers",
                                 package(parameters=["TOL_TNW"]))
        self.assertRefused(body, status, "not_answerable_here", 400)
        self.assertEqual(body["error"]["detail"], {"TOL_TNW": "numeric_derived"})

    def test_an_analyst_parameter_is_a_persons(self):
        status, body = self.call("POST", "/api/cps/answers",
                                 package(parameters=["ACCOUNT_CONDUCT"]))
        self.assertRefused(body, status, "not_answerable_here", 400)

    def test_a_model_measured_figure_is_refused_too(self):
        # ai_measurement: a model extracts figures and bands the computed ratio.
        # In CPS that would be a second, model-derived figure beside a
        # deterministic one, so it is refused like a numeric parameter.
        status, body = self.call("POST", "/api/cps/answers", package(
            model_code="SME_MANUFACTURING_V1", parameters=["BR_CAPACITY_UTIL"]))
        self.assertRefused(body, status, "not_answerable_here", 400)
        self.assertEqual(body["error"]["detail"],
                         {"BR_CAPACITY_UTIL": "ai_measurement"})

    def test_a_fixture_that_cannot_answer_the_model_is_refused_up_front(self):
        status, body = self.call("POST", "/api/cps/answers", package(
            model_code="SME_MANUFACTURING_V1", parameters=["IR_GOV_POLICY"]))
        self.assertRefused(body, status, "client_cannot_answer_this_model", 409)

    def test_no_model_provider(self):
        server.set_assessment_client(None)
        try:
            status, body = self.call("POST", "/api/cps/answers", package())
        finally:
            server.set_assessment_client(GroundedScriptedClient(
                acme_case.MODEL_RESPONSES, model_id="scripted-fixture"))
        self.assertRefused(body, status, "no_model_provider", 501)

    def test_a_cps_case_id_cannot_be_opened_through_the_case_route(self):
        status, body = self.call("POST", "/api/cases", {
            "case_id": "CPS-0123456789abcdef01234567", "borrower_name": "Planted",
            "model_code": "CORP_V1", "assessment_date": "2026-08-27"})
        self.assertRefused(body, status, "reserved_case_id", 400)


class TheProbeAnswers(_Server):
    DB_NAME = "test_cps_answers_probe.db"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        status, cls.out = _request(cls.port, "POST", "/api/cps/answers",
                                   package(), HEADERS)
        assert status == 200, cls.out
        cls.case_id = cls.out["case_id"]
        cls.answers = {a["parameter_code"]: a for a in cls.out["answers"]}

    def test_the_case_id_is_derived_from_the_package(self):
        self.assertTrue(self.case_id.startswith("CPS-"))
        self.assertEqual(self.case_id, "CPS-" + self.out["package_sha256"][:24])
        self.assertFalse(self.out["replayed"])
        self.assertTrue(self.out["assessment_run_id"].startswith("RUN-"))
        self.assertTrue(self.out["extraction_run_id"].startswith("EXR-"))

    def test_only_the_requested_parameters_are_answered(self):
        self.assertEqual(sorted(self.answers), MAPPED)
        assessed = self.rows(
            "SELECT DISTINCT parameter_code FROM parameter_assessment "
            "WHERE case_id = ?", (self.case_id,))
        self.assertEqual(sorted(r["parameter_code"] for r in assessed), MAPPED)

    def test_the_answers_are_the_fixture_expectations(self):
        for code in MAPPED:
            state, option, verified = cps_probe.EXPECTED[code]
            answer = self.answers[code]
            self.assertEqual(answer["state"], state, (code, answer))
            self.assertEqual(answer["option_code"], option, code)
            self.assertEqual(len([c for c in answer["citations"]
                                  if c["quote_verified"]]), verified, code)

    def test_every_citation_is_a_verbatim_span_of_the_sent_document(self):
        normalised = " ".join(cps_probe.PROBE_TEXT.split())
        for answer in self.answers.values():
            for c in answer["citations"]:
                self.assertTrue(c["quote_verified"], c)
                self.assertIn(" ".join(c["quote"].split()), normalised)
                self.assertEqual(c["cps_document_id"], "501")
                self.assertEqual(c["doc_type"], "annual_report")
                self.assertEqual(c["page_no"], 1)

    def test_a_refusal_says_why(self):
        self.assertTrue(any("minimum_evidence" in f for f in
                            self.answers["COMPETITIVE_POSITION"]["failures"]))
        self.assertTrue(any("were not in the evidence supplied" in f for f in
                            self.answers["GOVERNANCE"]["failures"]))

    def test_no_model_was_called_and_the_client_says_which_it_was(self):
        self.assertEqual(self.out["assessment_client"], "scripted-fixture")
        self.assertIs(self.out["client_calls_a_model"], False)
        self.assertIs(self.out["model_called"], False)
        self.assertTrue(all(a["model_called"] is False
                            for a in self.answers.values()))

    def test_an_undated_document_is_flagged_rather_than_read_as_recent(self):
        reasons = self.answers["MANAGEMENT_EXPERIENCE"]["review_reasons"]
        self.assertIn(
            "recency_unverified: no reporting date supplied for "
            "probe-annual-report-fy2025.txt", reasons)

    def test_answers_only_no_rating_is_stored_or_returned(self):
        self.assertEqual(self.rows("SELECT id FROM rating_result WHERE case_id = ?",
                                   (self.case_id,)), [])
        status, body = self.call("GET", "/api/cases/%s/ratings" % self.case_id)
        self.assertEqual((status, body), (200, {"ratings": []}))
        flat = json.dumps(self.out).lower()
        for key in ('"rating"', '"grade"', '"final_grade"', '"base_grade"', '"pd"'):
            self.assertNotIn(key, flat)

    def test_the_portfolio_lists_no_grade_for_it(self):
        status, body = self.call("GET", "/api/portfolio")
        self.assertEqual(status, 200, body)
        row = next(r for r in body["rows"] if r["case_id"] == self.case_id)
        self.assertIsNone(row["grade"])
        reasons = {r["case_id"]: r["reason"] for r in body["attention"]}
        if self.case_id in reasons:       # the list is capped at eight rows
            self.assertEqual(reasons[self.case_id],
                             "answers only: CPS holds the grade of record")

    def test_the_module_takes_no_decision_the_human_gate_is_cps(self):
        self.assertEqual(self.rows("SELECT id FROM analyst_decision WHERE case_id = ?",
                                   (self.case_id,)), [])
        status, body = self.call("GET", "/api/cases/%s/decisions" % self.case_id)
        self.assertEqual((status, body), (200, {"decisions": []}))

    def test_the_module_trail_names_the_principal_and_the_steps(self):
        status, body = self.call("GET", "/api/cases/%s/audit" % self.case_id)
        self.assertEqual(status, 200, body)
        actions = {e["action"] for e in body["events"]}
        for action in ("case.created", "document.added", "evidence.extracted",
                       "assessment.ran", "cps.package_received",
                       "cps.answers_issued"):
            self.assertIn(action, actions)
        self.assertEqual({e["actor"] for e in body["events"]}, {SERVICE_PRINCIPAL})
        issued = next(e for e in body["events"] if e["action"] == "cps.answers_issued")
        self.assertEqual(json.loads(issued["after_json"])["requested_by"],
                         "risk.analyst")

    def test_the_rating_and_write_routes_refuse_a_cps_case(self):
        for method, path, body in (
                ("GET", "/api/cases/%s" % self.case_id, None),
                ("POST", "/api/cases/%s/recompute" % self.case_id, {}),
                ("POST", "/api/cases/%s/assess" % self.case_id, {}),
                ("POST", "/api/cases/%s/documents" % self.case_id,
                 {"doc_type": "annual_report", "filename": "planted.txt",
                  "pages": [{"page_no": 1, "text": "Planted evidence."}]}),
                ("POST", "/api/cases/%s/decisions" % self.case_id,
                 {"parameter_code": "GOVERNANCE", "decision": "accept"}),
                ("POST", "/api/cases/%s/publish" % self.case_id, {})):
            status, out = self.call(method, path, body,
                                    headers={"X-Actor": "analyst.user",
                                             "X-CPS-Roles": "analyst,approver"})
            self.assertEqual(status, 409, (method, path, out))
            self.assertEqual(out["error"]["code"], "cps_answers_only", path)

    def test_a_repeat_replays_the_issued_run(self):
        runs_before = self.rows("SELECT id FROM assessment_run WHERE case_id = ?",
                                (self.case_id,))
        status, again = self.call("POST", "/api/cps/answers", package())
        self.assertEqual(status, 200, again)
        self.assertTrue(again["replayed"])
        self.assertEqual(again["case_id"], self.case_id)
        self.assertEqual(again["assessment_run_id"], self.out["assessment_run_id"])
        self.assertEqual(again["answers"], self.out["answers"])
        self.assertEqual(self.rows("SELECT id FROM assessment_run WHERE case_id = ?",
                                   (self.case_id,)), runs_before)

    def test_a_dated_document_is_not_flagged(self):
        docs = [{"cps_document_id": "502", "doc_type": "annual_report",
                 "filename": "dated.txt", "reporting_date": "2026-03-31",
                 "pages": [{"page_no": 1, "text": cps_probe.PROBE_TEXT}]}]
        status, out = self.call("POST", "/api/cps/answers",
                                package(reference="HLX-PROBE-2", documents=docs))
        self.assertEqual(status, 200, out)
        answer = next(a for a in out["answers"]
                      if a["parameter_code"] == "MANAGEMENT_EXPERIENCE")
        self.assertFalse(any(r.startswith("recency_unverified")
                             for r in answer["review_reasons"]))


if __name__ == "__main__":
    unittest.main()
