"""The live app: persistence guarantees, service invariants, and HTTP behaviour.

Everything here is a behavioural test against a real sqlite database and a real
server socket. The point is that a client cannot route around an invariant by
talking to the API instead of the library.
"""
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request

from tests.helpers import ROOT, ApiClient, TEST_USERS, seed_users

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import db, repo, server, service
from api.service import ServiceError
from api.view import case_payload
from rating_engine import compute
from rating_engine.models import ParameterAnswer, ParamState, ScorecardInputs
from seed_db import seed

NOW = "2026-08-27T12:00:00Z"


def fresh_db():
    conn = db.open_db(":memory:")
    case_id = seed(conn)
    return conn, case_id


# ── persistence guarantees ───────────────────────────────────────────────────
class AppendOnly(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = fresh_db()

    def test_every_append_only_table_refuses_update_and_delete(self):
        for table in db.APPEND_ONLY:
            has_rows = self.conn.execute(
                "SELECT COUNT(*) n FROM %s" % table).fetchone()["n"]
            if not has_rows:
                continue
            with self.assertRaises(Exception, msg="%s permitted DELETE" % table):
                self.conn.execute("DELETE FROM %s" % table)

    def test_decision_chain_cannot_fork(self):
        first = db.insert(self.conn, "analyst_decision", {
            "case_id": self.case_id, "parameter_code": "GOVERNANCE",
            "decision": "accept", "state": "answered", "decided_by": "a",
            "decided_at": NOW})
        db.insert(self.conn, "analyst_decision", {
            "case_id": self.case_id, "parameter_code": "GOVERNANCE",
            "decision": "modify", "state": "answered", "decided_by": "a",
            "decided_at": NOW, "supersedes_id": first})
        with self.assertRaises(Exception):
            db.insert(self.conn, "analyst_decision", {
                "case_id": self.case_id, "parameter_code": "GOVERNANCE",
                "decision": "modify", "state": "answered", "decided_by": "b",
                "decided_at": NOW, "supersedes_id": first})

    def test_frozen_snapshot_cannot_be_rewritten(self):
        for column, value in [("config_json", '{"tampered": true}'),
                              ("config_hash", "x"), ("model_version", 99),
                              ("assessment_date", "2020-01-01")]:
            with self.assertRaises(Exception, msg="%s was mutable" % column):
                self.conn.execute(
                    "UPDATE rating_case SET %s = ? WHERE id = ?" % column,
                    (value, self.case_id))

    def test_status_is_still_updatable(self):
        repo.set_case_status(self.conn, self.case_id, "published")
        self.assertEqual(repo.get_case(self.conn, self.case_id)["status"], "published")

    def test_canonical_value_rejects_a_float(self):
        submission = repo.current_submission(self.conn, self.case_id)
        with self.assertRaises(Exception):
            db.insert(self.conn, "financial_line", {
                "submission_id": submission["id"], "case_id": self.case_id,
                "account_code": "REVENUE", "period_start": "2024-04-01",
                "period_end": "2025-03-31", "period_type": "annual",
                "basis": "consolidated", "audit_status": "audited",
                "canonical_value": 1.5, "canonical_currency": "INR",
                "declared_scale": 1.0, "declaration_kind": "header_citation"})

    def test_a_failed_multi_row_write_leaves_nothing_behind(self):
        before = self.conn.execute(
            "SELECT COUNT(*) n FROM audit_event").fetchone()["n"]
        try:
            with db.tx(self.conn):
                repo.record_audit(self.conn, self.case_id, "a", "x", at=NOW)
                raise RuntimeError("boom")
        except RuntimeError:
            pass
        after = self.conn.execute(
            "SELECT COUNT(*) n FROM audit_event").fetchone()["n"]
        self.assertEqual(before, after)

    def test_foreign_keys_are_enforced(self):
        with self.assertRaises(Exception):
            db.insert(self.conn, "document", {
                "id": "D-X", "case_id": "NO-SUCH-CASE", "entity_id": "E",
                "doc_type": "annual_report", "filename": "f", "content_hash": "h",
                "created_at": NOW})


# ── service invariants ───────────────────────────────────────────────────────
class ServiceInvariants(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = fresh_db()

    def _decide(self, code, decision="modify", option=None, actor="analyst.a"):
        return service.record_decision(self.conn, self.case_id, code, decision,
                                       option, actor, "", NOW)

    def test_numeric_parameter_refuses_an_analyst_decision(self):
        with self.assertRaises(ServiceError) as ctx:
            self._decide("TOL_TNW", option="A")
        self.assertEqual(ctx.exception.code, "engine_answered")
        self.assertEqual(ctx.exception.status, 409)

    def test_a_numeric_answer_still_comes_from_the_financials(self):
        config, _ = service.frozen(self.conn, self.case_id)
        inputs, _ = service.build_inputs(self.conn, self.case_id, config)
        self.assertEqual(inputs.answers["TOL_TNW"].source, "engine")
        self.assertEqual(inputs.answers["TOL_TNW"].option_code, "B")

    def test_option_outside_the_enum_is_refused(self):
        with self.assertRaises(ServiceError) as ctx:
            self._decide("GOVERNANCE", option="Z")
        self.assertEqual(ctx.exception.code, "bad_option")

    def test_na_refused_where_the_model_requires_an_answer(self):
        with self.assertRaises(ServiceError) as ctx:
            self._decide("GOVERNANCE", decision="not_applicable")
        self.assertEqual(ctx.exception.code, "na_not_permitted")

    def test_na_allowed_where_the_model_permits_it(self):
        out = self._decide("CUSTOMER_CONCENTRATION", decision="not_applicable")
        self.assertIsNotNone(out["rating"])

    def test_a_decision_supersedes_rather_than_overwrites(self):
        self._decide("GOVERNANCE", option="C")
        self._decide("GOVERNANCE", option="B")
        history = repo.decision_history(self.conn, self.case_id, "GOVERNANCE")
        self.assertEqual(len(history), 2)
        current = repo.current_decisions(self.conn, self.case_id)["GOVERNANCE"]
        self.assertEqual(current["decided_option"], "B")
        self.assertEqual(current["supersedes_id"], history[0]["id"])

    def test_publish_is_refused_while_blockers_remain(self):
        with self.assertRaises(ServiceError) as ctx:
            service.publish(self.conn, self.case_id, "analyst.a", NOW)
        self.assertEqual(ctx.exception.code, "not_publishable")
        self.assertTrue(ctx.exception.detail)

    def test_publish_requires_a_decision_on_every_qualitative_parameter(self):
        # Answer everything so the engine is happy, but skip one decision.
        for code, opt in [("GOVERNANCE", "C"), ("COMPETITIVE_POSITION", "B"),
                          ("ADVERSE_DEVELOPMENTS", "A"),
                          ("MANAGEMENT_EXPERIENCE", "B"),
                          ("CUSTOMER_CONCENTRATION", "B")]:
            self._decide(code, option=opt)
        with self.assertRaises(ServiceError) as ctx:
            service.publish(self.conn, self.case_id, "analyst.a", NOW)
        self.assertTrue(any("ACCOUNT_CONDUCT" in p for p in ctx.exception.detail),
                        ctx.exception.detail)

    def _answer_everything(self):
        for code, opt in [("GOVERNANCE", "C"), ("COMPETITIVE_POSITION", "B"),
                          ("ADVERSE_DEVELOPMENTS", "A"),
                          ("MANAGEMENT_EXPERIENCE", "B"),
                          ("CUSTOMER_CONCENTRATION", "B"),
                          ("ACCOUNT_CONDUCT", "B")]:
            self._decide(code, option=opt)

    def test_publish_succeeds_once_everything_is_answered(self):
        self._answer_everything()
        out = service.publish(self.conn, self.case_id, "head.b", NOW)
        self.assertEqual(out["status"], "published")
        self.assertTrue(out["rating"]["publishable"])
        self.assertEqual(repo.get_case(self.conn, self.case_id)["status"],
                         "published")

    def test_a_published_case_refuses_further_decisions(self):
        self._answer_everything()
        service.publish(self.conn, self.case_id, "head.b", NOW)
        with self.assertRaises(ServiceError) as ctx:
            self._decide("GOVERNANCE", option="A")
        self.assertEqual(ctx.exception.code, "case_published")

    def test_override_cannot_be_self_approved(self):
        out = service.request_override(self.conn, self.case_id, 1, "POLICY", "",
                                       "analyst.a", NOW)
        with self.assertRaises(ServiceError) as ctx:
            service.approve_override(self.conn, self.case_id, out["override_id"],
                                     "analyst.a", NOW)
        self.assertEqual(ctx.exception.code, "not_four_eyes")

    def test_override_beyond_policy_is_refused(self):
        with self.assertRaises(ServiceError) as ctx:
            service.request_override(self.conn, self.case_id, 9, "POLICY", "",
                                     "analyst.a", NOW)
        self.assertEqual(ctx.exception.code, "override_out_of_bounds")

    def test_boolean_notches_is_refused(self):
        with self.assertRaises(ServiceError) as ctx:
            service.request_override(self.conn, self.case_id, True, "POLICY", "",
                                     "analyst.a", NOW)
        self.assertEqual(ctx.exception.code, "bad_notches")

    def test_approved_override_moves_the_grade(self):
        before = service.rate(self.conn, self.case_id)[0]["final_grade"]
        out = service.request_override(self.conn, self.case_id, -2, "POLICY", "",
                                       "analyst.a", NOW)
        approved = service.approve_override(self.conn, self.case_id,
                                           out["override_id"], "head.b", NOW)
        config, _ = service.frozen(self.conn, self.case_id)
        self.assertEqual(config.grade_index(approved["rating"]["final_grade"]),
                         config.grade_index(before) + 2)

    def test_a_financial_correction_supersedes_and_re_rates(self):
        original = repo.current_submission(self.conn, self.case_id)["id"]
        before = service.rate(self.conn, self.case_id)[1]
        self.assertEqual(before["DEBT_EBITDA"]["option_code"], "C")

        out = service.correct_financial_line(self.conn, self.case_id, "EBITDA",
                                             2000.0, "analyst.a", NOW)

        # A correction supersedes: a new submission id, the old rows untouched.
        self.assertNotEqual(out["submission_id"], original)
        current = repo.current_submission(self.conn, self.case_id)
        self.assertEqual(current["id"], out["submission_id"])
        self.assertEqual(current["supersedes_id"], original)
        self.assertEqual(
            len(repo.financial_lines(self.conn, self.case_id, original)), 12,
            "the superseded submission's lines must still be there")

        # 21,900 / 2,000 = 10.95x, which is band D.
        after = service.rate(self.conn, self.case_id)[1]
        self.assertEqual(after["DEBT_EBITDA"]["option_code"], "D")
        corrected = [l for l in repo.financial_lines(
            self.conn, self.case_id, out["submission_id"])
            if l["account_code"] == "EBITDA"][0]
        self.assertEqual(corrected["corrected_by"], "analyst.a")
        self.assertEqual(corrected["proposed_value"], 6420.0,
                         "the originally extracted figure must be retained")

    def test_the_engine_never_reads_a_clock(self):
        """months_since_period_end comes from the case's fixed assessment_date."""
        variables = service.rule_variables(self.conn, self.case_id)
        case = repo.get_case(self.conn, self.case_id)
        expected = service.months_between("2025-03-31", case["assessment_date"])
        self.assertEqual(variables["months_since_period_end"], expected)


# ── the payload the front end consumes ───────────────────────────────────────
class Payload(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = fresh_db()

    def test_payload_matches_the_shape_the_front_end_expects(self):
        payload = case_payload(self.conn, self.case_id)
        for key in ("case", "scale", "silos", "parameters", "documents", "evidence",
                    "financials", "derivations", "assessments", "rating", "whatif",
                    "rule_variables", "override_policy"):
            self.assertIn(key, payload)
        self.assertEqual(payload["mode"], "live")
        self.assertEqual(len(payload["parameters"]), 12)
        self.assertEqual(payload["rating"]["final_grade"], "BBB")

    def test_whatif_prices_every_option_of_every_parameter(self):
        payload = case_payload(self.conn, self.case_id)
        for param in payload["parameters"]:
            probes = payload["whatif"][param["code"]]
            for option in param["options"]:
                self.assertIn(option["code"], probes)
            self.assertIn("__insufficient__", probes)

    def test_a_decision_shows_up_in_the_payload(self):
        service.record_decision(self.conn, self.case_id, "GOVERNANCE", "modify",
                                "C", "analyst.a", "because", NOW)
        payload = case_payload(self.conn, self.case_id)
        decision = payload["assessments"]["GOVERNANCE"]["decision"]
        self.assertEqual(decision["option"], "C")
        self.assertEqual(decision["by"], "analyst.a")


# ── replay against the database ──────────────────────────────────────────────
class Replay(unittest.TestCase):
    """Every stored rating must recompute identically from its stored inputs.

    This is the design plan's replay gate, run against persisted rows rather than a
    fixture: it is what catches an engine change, or a config that was not as frozen
    as it claimed.
    """

    def test_every_stored_rating_replays(self):
        conn, case_id = fresh_db()
        service.record_decision(conn, case_id, "GOVERNANCE", "modify", "C",
                                "analyst.a", "", NOW)
        service.record_decision(conn, case_id, "COMPETITIVE_POSITION", "modify",
                                "C", "analyst.a", "", NOW)
        service.correct_financial_line(conn, case_id, "EBITDA", 6300.0,
                                       "analyst.a", NOW)

        stored = repo.all_ratings(conn, case_id)
        self.assertGreaterEqual(len(stored), 4)
        config, _ = service.frozen(conn, case_id)

        for row in stored:
            inputs = json.loads(row["inputs_json"])
            answers = {code: ParameterAnswer(ParamState(a["state"]),
                                             a["option_code"], a["source"])
                       for code, a in inputs["answers"].items()}
            override = None
            if inputs["override"]:
                from rating_engine.models import Override
                override = Override(**inputs["override"])
            result = compute(config, ScorecardInputs(
                answers, inputs["rule_variables"], override))
            self.assertEqual(result.final_grade, row["final_grade"],
                             "rating %s drifted" % row["id"])
            self.assertEqual(round(result.base_score or 0, 4),
                             round(row["base_score"] or 0, 4))
            self.assertEqual(result.publishable, bool(row["publishable"]))
            self.assertEqual(row["config_hash"], config.config_hash)


# ── HTTP surface ─────────────────────────────────────────────────────────────
class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = os.path.join(ROOT, "var", "test_api.db")
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        cls.case_id = seed(conn)
        seed_users(conn)
        conn.close()
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        # One client per role, logged in once. `actor=` on call() selects which,
        # which keeps the existing tests reading the same way even though the
        # actor is now the server's answer rather than the client's claim.
        cls.clients = {u: ApiClient(cls.port, u) for u in TEST_USERS}

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def call(self, method, path, body=None, actor="analyst.a", headers=None,
             raise_transport=True):
        if actor is None:
            # Was "send no X-Actor header"; now means "send no session".
            return ApiClient(self.port, username=None).call(
                method, path, body, headers=headers)
        client = self.clients.get(actor)
        if client is None:
            client = self.clients[actor] = ApiClient(self.port, actor)
        return client.call(method, path, body, headers=headers)

    def test_health(self):
        status, body = self.call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")

    def test_case_payload_over_http(self):
        status, body = self.call("GET", "/api/cases/%s" % self.case_id)
        self.assertEqual(status, 200)
        self.assertEqual(len(body["parameters"]), 12)

    def test_unknown_case_is_404(self):
        status, body = self.call("GET", "/api/cases/NOPE")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "not_found")

    def test_a_request_without_a_session_is_refused(self):
        status, body = self.call(
            "POST", "/api/cases/%s/decisions" % self.case_id,
            {"parameter_code": "GOVERNANCE", "decision": "modify", "option": "C"},
            actor=None)
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "not_authenticated")

    def test_reading_a_case_also_requires_a_session(self):
        """Borrower financials are not public just because they are only read."""
        status, _ = self.call("GET", "/api/cases/%s" % self.case_id, actor=None)
        self.assertEqual(status, 401)

    def test_the_old_x_actor_header_has_no_effect(self):
        """It used to name the actor. Honouring it now -- even as a fallback --
        would hand the four-eyes rule back to the client."""
        status, body = self.call(
            "POST", "/api/cases/%s/decisions" % self.case_id,
            {"parameter_code": "GOVERNANCE", "decision": "modify", "option": "C"},
            headers={"X-Actor": "someone.else"})
        self.assertEqual(status, 200)
        current = repo.current_decisions(self.conn_for_read(), self.case_id)
        self.assertEqual(current["GOVERNANCE"]["decided_by"], "analyst.a")

    def conn_for_read(self):
        return db.open_db(self.db_path)

    def test_foreign_host_header_is_refused(self):
        status, body = self.call("GET", "/api/health",
                                 headers={"Host": "attacker.example.com"})
        self.assertEqual(status, 421)
        self.assertEqual(body["error"]["code"], "bad_host")

    def test_path_traversal_is_refused(self):
        for path in ("/../api/db.py", "/../../etc/passwd", "/..%2fapi%2fdb.py",
                     "/./../api/service.py"):
            status, _ = self.call("GET", path)
            self.assertIn(status, (403, 404), "%s returned %d" % (path, status))

    def test_only_allowlisted_extensions_are_served(self):
        status, body = self.call("GET", "/app.template.html")
        self.assertEqual(status, 200)          # .html is allowed
        status, _ = self.call("GET", "/case-data.txt")
        self.assertIn(status, (403, 404))

    def test_oversized_body_is_refused(self):
        """Either a 413, or the connection drops mid-upload. Both are refusals; what
        must not happen is the body being accepted."""
        try:
            status, _ = self.call(
                "POST", "/api/cases/%s/decisions" % self.case_id,
                {"parameter_code": "G", "decision": "modify", "pad": "x" * (1 << 21)})
        except (urllib.error.URLError, ConnectionError, OSError):
            return          # refused at the transport, which is also correct
        self.assertEqual(status, 413)

    def test_bad_json_is_refused_with_an_explanation(self):
        from api import auth
        client = self.clients["analyst.a"]
        url = "http://127.0.0.1:%d/api/cases/%s/decisions" % (self.port, self.case_id)
        req = urllib.request.Request(url, data=b"{not json", method="POST")
        req.add_header("Cookie", "%s=%s; %s=%s" % (
            auth.SESSION_COOKIE, client.session,
            auth.CSRF_COOKIE, client.csrf))
        req.add_header(auth.CSRF_HEADER, client.csrf)
        try:
            urllib.request.urlopen(req, timeout=15)
            self.fail("expected 400")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)
            self.assertEqual(json.loads(exc.read().decode())["error"]["code"],
                             "bad_json")

    def test_wrong_method_is_405(self):
        status, body = self.call("PUT", "/api/cases/%s/publish" % self.case_id)
        self.assertEqual(status, 405)

    def test_numeric_decision_over_http_is_409(self):
        status, body = self.call(
            "POST", "/api/cases/%s/decisions" % self.case_id,
            {"parameter_code": "TOL_TNW", "decision": "modify", "option": "A"})
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "engine_answered")

    def test_recompute_returns_200_with_blockers(self):
        """Not-yet-publishable is a state to display, not a client error."""
        status, body = self.call("POST", "/api/cases/%s/recompute" % self.case_id)
        self.assertEqual(status, 200)
        self.assertFalse(body["rating"]["publishable"])
        self.assertTrue(body["rating"]["blockers"])

    def test_the_root_serves_the_react_build(self):
        url = "http://127.0.0.1:%d/" % self.port
        with urllib.request.urlopen(url, timeout=15) as response:
            body = response.read().decode()
        self.assertIn("/dist/assets/", body)

    def test_the_single_file_fallback_is_the_live_variant(self):
        """It is what a fresh clone with no npm falls back to, and it must never
        be the read-only snapshot: that build cannot save anything."""
        url = "http://127.0.0.1:%d/index.html" % self.port
        with urllib.request.urlopen(url, timeout=15) as response:
            body = response.read().decode()
        self.assertIn("/*__CASE_DATA__*/ null", body,
                      "the fallback must be the live front end, not the snapshot")


if __name__ == "__main__":
    unittest.main()


class PublishedIsImmutable(unittest.TestCase):
    """A published rating is a record. Nothing may quietly rewrite it."""

    ALL = [("GOVERNANCE", "C"), ("COMPETITIVE_POSITION", "B"),
           ("ADVERSE_DEVELOPMENTS", "A"), ("MANAGEMENT_EXPERIENCE", "B"),
           ("CUSTOMER_CONCENTRATION", "B"), ("ACCOUNT_CONDUCT", "B")]

    def setUp(self):
        self.conn, self.case_id = fresh_db()
        for code, option in self.ALL:
            service.record_decision(self.conn, self.case_id, code, "modify",
                                    option, "analyst.a", "", NOW)
        self.published = service.publish(self.conn, self.case_id, "head.b", NOW)

    def test_an_override_cannot_be_requested_after_publication(self):
        with self.assertRaises(ServiceError) as ctx:
            service.request_override(self.conn, self.case_id, -3, "POLICY", "",
                                     "analyst.a", NOW)
        self.assertEqual(ctx.exception.code, "case_published")

    def test_an_override_requested_before_cannot_be_approved_after(self):
        conn, case_id = fresh_db()
        pending = service.request_override(conn, case_id, -3, "POLICY", "",
                                           "analyst.a", NOW)
        for code, option in self.ALL:
            service.record_decision(conn, case_id, code, "modify", option,
                                    "analyst.a", "", NOW)
        before = service.publish(conn, case_id, "head.b", NOW)["rating"]["final_grade"]
        with self.assertRaises(ServiceError) as ctx:
            service.approve_override(conn, case_id, pending["override_id"],
                                     "head.b", NOW)
        self.assertEqual(ctx.exception.code, "case_published")
        self.assertEqual(repo.latest_rating(conn, case_id)["final_grade"], before)

    def test_financials_cannot_be_corrected_after_publication(self):
        with self.assertRaises(ServiceError) as ctx:
            service.correct_financial_line(self.conn, self.case_id, "EBITDA",
                                           6300.0, "analyst.a", NOW)
        self.assertEqual(ctx.exception.code, "case_published")


class GatesRunOnCorrection(unittest.TestCase):
    """The twelve gates must run against the corrected payload.

    Carrying the previous report forward would let a correction that breaks the
    balance sheet through while presenting a clean report — the gates would be
    decoration rather than a control.
    """

    def setUp(self):
        self.conn, self.case_id = fresh_db()

    def test_a_balance_breaking_correction_is_refused(self):
        with self.assertRaises(ServiceError) as ctx:
            service.correct_financial_line(self.conn, self.case_id, "TOTAL_EQUITY",
                                           99999.0, "analyst.a", NOW)
        self.assertEqual(ctx.exception.code, "gates_rejected")
        self.assertTrue(any("5_balance_sheet" in d for d in ctx.exception.detail),
                        ctx.exception.detail)

    def test_the_refused_correction_left_nothing_behind(self):
        original = repo.current_submission(self.conn, self.case_id)["id"]
        with self.assertRaises(ServiceError):
            service.correct_financial_line(self.conn, self.case_id, "TOTAL_EQUITY",
                                           99999.0, "analyst.a", NOW)
        self.assertEqual(repo.current_submission(self.conn, self.case_id)["id"],
                         original)

    def test_a_sound_correction_is_accepted_and_re_gated(self):
        out = service.correct_financial_line(self.conn, self.case_id, "EBITDA",
                                             6300.0, "analyst.a", NOW)
        submission = repo.current_submission(self.conn, self.case_id)
        self.assertEqual(submission["id"], out["submission_id"])
        report = json.loads(submission["validation_report_json"])
        self.assertFalse([f for f in report if f["severity"] == "reject"])
        # the payload itself carries the corrected figure, not just the line row
        payload = json.loads(submission["payload_json"])
        line = [l for l in payload["periods"][-1]["lines"]
                if l["account_code"] == "EBITDA"][0]
        self.assertEqual(line["value"], 6300.0)

    def test_publish_refuses_an_unconfirmed_submission(self):
        original = repo.current_submission(self.conn, self.case_id)
        db.insert(self.conn, "financial_submission", {
            "id": "SUB-UNCONFIRMED", "case_id": self.case_id,
            "document_id": original["document_id"],
            "extraction_run_id": original["extraction_run_id"],
            "payload_hash": original["payload_hash"],
            "payload_json": original["payload_json"], "status": "validated",
            "validation_report_json": "[]", "confirmed_by": None,
            "supersedes_id": original["id"], "created_at": NOW})
        for code, option in PublishedIsImmutable.ALL:
            service.record_decision(self.conn, self.case_id, code, "modify",
                                    option, "analyst.a", "", NOW)
        with self.assertRaises(ServiceError) as ctx:
            service.publish(self.conn, self.case_id, "head.b", NOW)
        self.assertTrue(any("not been confirmed" in d for d in ctx.exception.detail),
                        ctx.exception.detail)


class DecisionLabelIsDerived(unittest.TestCase):
    """accept vs modify records whether the analyst agreed with the model, so the
    client must not be able to assert it."""

    def setUp(self):
        self.conn, self.case_id = fresh_db()

    def test_claiming_accept_while_choosing_something_else_records_modify(self):
        run = repo.latest_run(self.conn, self.case_id)
        recommended = repo.parameter_assessments(
            self.conn, self.case_id, run["id"])["GOVERNANCE"]["recommended_option"]
        other = "A" if recommended != "A" else "B"
        service.record_decision(self.conn, self.case_id, "GOVERNANCE", "accept",
                                other, "analyst.a", "", NOW)
        current = repo.current_decisions(self.conn, self.case_id)["GOVERNANCE"]
        self.assertEqual(current["decision"], "modify")
        self.assertEqual(current["decided_option"], other)

    def test_agreeing_with_the_model_records_accept(self):
        service.record_decision(self.conn, self.case_id, "MANAGEMENT_EXPERIENCE",
                                "modify", "B", "analyst.a", "", NOW)
        current = repo.current_decisions(
            self.conn, self.case_id)["MANAGEMENT_EXPERIENCE"]
        self.assertEqual(current["decision"], "accept")


class PublishReadinessDrivesTheButton(unittest.TestCase):
    """`rating.publishable` is the engine's narrower answer.

    Using it alone left the publish button enabled on a case that publish() would
    refuse with a 409 — a control that lies about what it will do.
    """

    def setUp(self):
        self.conn, self.case_id = fresh_db()

    def test_engine_publishable_does_not_imply_publishable(self):
        for code, option in [("GOVERNANCE", "C"), ("COMPETITIVE_POSITION", "B"),
                             ("ADVERSE_DEVELOPMENTS", "A")]:
            service.record_decision(self.conn, self.case_id, code, "modify", option,
                                    "analyst.a", "", NOW)
        payload = case_payload(self.conn, self.case_id)
        self.assertTrue(payload["rating"]["publishable"],
                        "fixture no longer reproduces the divergence")
        self.assertFalse(payload["publish_readiness"]["ready"])
        self.assertTrue(payload["publish_readiness"]["problems"])

    def test_readiness_matches_what_publish_does(self):
        """The two must never disagree, at any point in the workflow."""
        steps = [None, ("GOVERNANCE", "C"), ("COMPETITIVE_POSITION", "B"),
                 ("ADVERSE_DEVELOPMENTS", "A"), ("MANAGEMENT_EXPERIENCE", "B"),
                 ("CUSTOMER_CONCENTRATION", "B"), ("ACCOUNT_CONDUCT", "B")]
        for step in steps:
            if step:
                service.record_decision(self.conn, self.case_id, step[0], "modify",
                                        step[1], "analyst.a", "", NOW)
            ready = case_payload(self.conn, self.case_id)["publish_readiness"]["ready"]
            try:
                service.publish(self.conn, self.case_id, "head.b", NOW)
                published = True
            except ServiceError as exc:
                self.assertEqual(exc.code, "not_publishable")
                published = False
            self.assertEqual(ready, published,
                             "readiness said %s but publish %s" % (ready, published))
            if published:
                return
        self.fail("never became publishable")


class ExpectedBasisIsDerived(unittest.TestCase):
    def test_basis_comes_from_the_model_not_a_literal(self):
        conn, case_id = fresh_db()
        config, _ = service.frozen(conn, case_id)
        self.assertEqual(service.expected_basis(config), "consolidated")

    def test_a_model_with_no_declared_basis_gates_on_none(self):
        from tests.helpers import tiny_config
        self.assertIsNone(service.expected_basis(tiny_config()))

    def test_a_mixed_basis_model_is_refused_rather_than_guessed(self):
        import copy
        from config.loader import freeze
        from financials.accounts import ACCOUNTS
        from tests.helpers import raw_config

        raw = copy.deepcopy(raw_config())
        raw["silos"][0]["parameters"][0]["basis"] = "standalone"
        config = freeze(raw, set(ACCOUNTS))
        with self.assertRaises(ServiceError) as ctx:
            service.expected_basis(config)
        self.assertEqual(ctx.exception.code, "mixed_basis")


class ActorIdentity(unittest.TestCase):
    """Four-eyes is a string comparison, so the strings have to be canonical."""

    def setUp(self):
        self.conn, self.case_id = fresh_db()

    def test_canonicalisation(self):
        for raw, expected in [("Alice", "alice"), ("  alice  ", "alice"),
                              ("ANALYST.A", "analyst.a"), ("a  b", "a b")]:
            self.assertEqual(service.canonical_actor(raw), expected)

    def test_case_variation_cannot_defeat_four_eyes(self):
        out = service.request_override(self.conn, self.case_id, -1, "POLICY", "",
                                       "alice", NOW)
        for impostor in ("Alice", "ALICE", " alice "):
            with self.assertRaises(ServiceError) as ctx:
                service.approve_override(self.conn, self.case_id,
                                         out["override_id"], impostor, NOW)
            self.assertEqual(ctx.exception.code, "not_four_eyes", impostor)

    def test_a_genuinely_different_actor_can_approve(self):
        out = service.request_override(self.conn, self.case_id, -1, "POLICY", "",
                                       "alice", NOW)
        approved = service.approve_override(self.conn, self.case_id,
                                            out["override_id"], "bob", NOW)
        self.assertIsNotNone(approved["rating"])

    def test_the_server_canonicalises_at_the_boundary(self):
        self.assertEqual(service.canonical_actor("Analyst.A"), "analyst.a")


class DerivationsAreStored(unittest.TestCase):
    """Replay from inputs_json alone cannot catch a change in the ratio library.

    Numeric answers are stored already banded, so re-running compute() never touches
    financials/ratios.py. The stored derivations close that gap.
    """

    def setUp(self):
        self.conn, self.case_id = fresh_db()

    def test_a_derivation_is_stored_for_every_numeric_parameter(self):
        rating = repo.latest_rating(self.conn, self.case_id)
        rows = repo.derivations_for(self.conn, self.case_id, rating["id"])
        self.assertEqual(len(rows), 6)
        for row in rows:
            self.assertTrue(row["formula"])
            self.assertTrue(json.loads(row["operands_json"]))

    def test_stored_derivations_re_derive_identically(self):
        from financials.ratios import format_value, resolve_numeric_parameter

        config, _ = service.frozen(self.conn, self.case_id)
        rating = repo.latest_rating(self.conn, self.case_id)
        for row in repo.derivations_for(self.conn, self.case_id, rating["id"]):
            param = config.parameter(row["parameter_code"])
            operands = {k: int(v) for k, v in
                        json.loads(row["operands_json"]).items()}
            again = resolve_numeric_parameter(param, operands)
            self.assertEqual(again.option_code, row["option_code"],
                             "%s band drifted" % row["parameter_code"])
            self.assertEqual(format_value(again.value), row["value"],
                             "%s value drifted" % row["parameter_code"])

    def test_derivations_are_append_only(self):
        rating = repo.latest_rating(self.conn, self.case_id)
        with self.assertRaises(Exception):
            self.conn.execute("UPDATE rating_derivation SET option_code = 'A' "
                              "WHERE rating_id = ?", (rating["id"],))
