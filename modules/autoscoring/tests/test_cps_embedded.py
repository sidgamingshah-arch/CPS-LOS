"""CPS embedded mode: X-Actor trust, and what it must not loosen.

Inside CPS the module sits behind the CPS gateway, and every CPS service takes
the acting human from `X-Actor`. Embedded mode mirrors that and nothing more:
the principal changes where it comes from, and every rule downstream of the
principal -- the router's role check, the four-eyes comparison on overrides,
the audit actor -- applies to it unchanged.

The first class is the one that matters most: with embedded mode OFF the
header does nothing at all, the CPS host name is refused, and the health
aliases do not exist. Embedded mode is a switch, never a relaxed default.
"""
import http.client
import json
import os
import sys
import threading
import unittest

from tests.helpers import ROOT, ApiClient, seed_users

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import audit_service, auth, db, repo, server  # noqa: E402
from seed_db import seed                                # noqa: E402


def _request(port, method, path, body=None, headers=None, multi=None):
    """Raw HTTP, so the test controls every header -- including Host, and
    including a header sent twice, which urllib cannot do."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        data = None if body is None else json.dumps(body).encode()
        conn.putrequest(method, path, skip_host=True,
                        skip_accept_encoding=True)
        hdrs = {"Host": "127.0.0.1:%d" % port}
        hdrs.update(headers or {})
        for key, value in hdrs.items():
            conn.putheader(key, value)
        for key, value in multi or ():
            conn.putheader(key, value)
        if data is not None:
            conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(len(data or b"")))
        conn.endheaders(data)
        response = conn.getresponse()
        raw = response.read().decode()
        try:
            return response.status, json.loads(raw)
        except json.JSONDecodeError:
            return response.status, {"raw": raw}
    finally:
        conn.close()


class _ServerCase(unittest.TestCase):
    DB_NAME = None
    EMBEDDED = False

    @classmethod
    def setUpClass(cls):
        cls.db_path = os.path.join(ROOT, "var", cls.DB_NAME)
        os.makedirs(os.path.dirname(cls.db_path), exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        cls.case_id = seed(conn)
        seed_users(conn)
        conn.close()
        auth.reset_throttle()
        if cls.EMBEDDED:
            server.set_cps_embedded()
        else:
            server.clear_cps_embedded()
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        # Module-level state: every other test in the process runs standalone.
        server.clear_cps_embedded()

    def call(self, method, path, body=None, headers=None, multi=None):
        return _request(self.port, method, path, body, headers, multi)

    def new_case(self, headers, borrower="Embedded Test Borrower Pvt Ltd"):
        return self.call("POST", "/api/cases", {
            "borrower_name": borrower, "model_code": "CORP_V1",
            "assessment_date": "2026-04-30", "entity_type": "corporate",
        }, headers=headers)


# ── embedded mode OFF: nothing changes ───────────────────────────────────────
class StandaloneIgnoresTheCpsHeaders(_ServerCase):
    DB_NAME = "test_cps_standalone.db"

    def test_it_is_off_by_default(self):
        self.assertIsNone(server.CPS_EMBEDDED)

    def test_x_actor_alone_is_not_authentication(self):
        status, body = self.new_case({"X-Actor": "analyst.user"})
        self.assertEqual(status, 401, body)
        self.assertEqual(body["error"]["code"], "not_authenticated")

    def test_x_actor_with_roles_is_not_authentication_either(self):
        status, _ = self.call("GET", "/api/cases", headers={
            "X-Actor": "analyst.user", "X-CPS-Roles": "admin"})
        self.assertEqual(status, 401)

    def test_the_cps_host_name_is_refused(self):
        status, body = self.call("GET", "/api/health",
                                 headers={"Host": "autoscoring:8093"})
        self.assertEqual(status, 421)
        self.assertEqual(body["error"]["code"], "bad_host")

    def test_health_carries_no_embedded_block(self):
        status, body = self.call("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertNotIn("cps_embedded", body)

    def test_the_health_aliases_do_not_exist(self):
        for path in ("/health", "/actuator/health"):
            status, _ = self.call("GET", path)
            self.assertNotEqual(status, 200, path)

    def test_a_session_still_ignores_the_header(self):
        client = ApiClient(self.port, "analyst.a")
        status, out = client.call("POST", "/api/cases", {
            "borrower_name": "Standalone Borrower", "model_code": "CORP_V1",
            "assessment_date": "2026-04-30"}, headers={"X-Actor": "head.b"})
        self.assertEqual(status, 200, out)
        conn = db.open_db(self.db_path)
        try:
            case = repo.get_case(conn, out["case"]["id"])
        finally:
            conn.close()
        self.assertEqual(case["created_by"], "analyst.a")


# ── embedded mode ON ─────────────────────────────────────────────────────────
class EmbeddedMode(_ServerCase):
    DB_NAME = "test_cps_embedded.db"
    EMBEDDED = True

    def audit_rows(self, case_id):
        conn = db.open_db(self.db_path)
        try:
            return repo.audit(conn, case_id)
        finally:
            conn.close()

    def system_rows(self):
        conn = db.open_db(self.db_path)
        try:
            return audit_service.search(conn, scope="system",
                                        action="auth.cps_principal",
                                        limit=1000)["events"]
        finally:
            conn.close()

    # -- hosts and health ---------------------------------------------------
    def test_the_configured_hosts_are_answered(self):
        for host in ("localhost:8093", "127.0.0.1:8093", "autoscoring:8093"):
            status, _ = self.call("GET", "/api/health", headers={"Host": host})
            self.assertEqual(status, 200, host)

    def test_a_foreign_host_is_still_refused(self):
        status, body = self.call("GET", "/api/health",
                                 headers={"Host": "attacker.example.com"})
        self.assertEqual(status, 421)
        self.assertEqual(body["error"]["code"], "bad_host")

    def test_health_says_it_is_embedded_and_the_aliases_answer(self):
        for path in ("/api/health", "/health", "/actuator/health"):
            status, body = self.call("GET", path)
            self.assertEqual(status, 200, path)
            self.assertEqual(body["status"], "ok")
            self.assertEqual(body["cps_embedded"]["default_roles"],
                             ["analyst"])

    # -- the principal -------------------------------------------------------
    def test_x_actor_alone_can_do_analyst_work_with_no_session_or_csrf(self):
        status, out = self.new_case({"X-Actor": "analyst.user"})
        self.assertEqual(status, 200, out)
        conn = db.open_db(self.db_path)
        try:
            case = repo.get_case(conn, out["case"]["id"])
        finally:
            conn.close()
        self.assertEqual(case["created_by"], "analyst.user")
        actors = {e["actor"] for e in self.audit_rows(out["case"]["id"])}
        self.assertEqual(actors, {"analyst.user"})

    def test_me_names_the_principal_and_how_it_was_established(self):
        status, body = self.call("GET", "/api/auth/me",
                                 headers={"X-Actor": "Analyst.User"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["user"]["username"], "analyst.user")
        self.assertEqual(body["user"]["roles"], ["analyst"])
        self.assertEqual(body["user"]["auth"], server.CPS_AUTH_VIA)
        self.assertEqual(body["user"]["roles_source"], "default")

    def test_the_trail_records_how_the_principal_was_established(self):
        self.call("GET", "/api/cases", headers={"X-Actor": "trail.reader"})
        rows = [e for e in self.system_rows()
                if e["action"] == "auth.cps_principal"
                and e["actor"] == "trail.reader"]
        self.assertEqual(len(rows), 1)
        # Once per principal and role set, not once per request.
        self.call("GET", "/api/cases", headers={"X-Actor": "trail.reader"})
        rows = [e for e in self.system_rows()
                if e["action"] == "auth.cps_principal"
                and e["actor"] == "trail.reader"]
        self.assertEqual(len(rows), 1)

    def test_without_x_actor_session_auth_still_applies(self):
        status, body = self.new_case({})
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "not_authenticated")
        client = ApiClient(self.port, "analyst.a")
        status, _ = client.call("POST", "/api/cases", {
            "borrower_name": "Session Borrower", "model_code": "CORP_V1",
            "assessment_date": "2026-04-30"})
        self.assertEqual(status, 200)
        status, body = client.call("POST", "/api/cases", {
            "borrower_name": "Session Borrower", "model_code": "CORP_V1",
            "assessment_date": "2026-04-30"}, csrf=False)
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "csrf_missing")

    # -- roles ---------------------------------------------------------------
    def test_the_default_role_cannot_publish(self):
        status, body = self.call("POST", "/api/cases/%s/publish" % self.case_id,
                                 headers={"X-Actor": "analyst.user"})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "forbidden")

    def test_the_default_role_cannot_read_the_cross_case_trail(self):
        status, _ = self.call("GET", "/api/audit",
                              headers={"X-Actor": "analyst.user"})
        self.assertEqual(status, 403)

    def test_an_admin_principal_can_read_it(self):
        status, _ = self.call("GET", "/api/audit", headers={
            "X-Actor": "cps.admin", "X-CPS-Roles": "admin"})
        self.assertEqual(status, 200)

    def test_an_unknown_role_is_refused_not_dropped(self):
        status, body = self.call("GET", "/api/cases", headers={
            "X-Actor": "analyst.user", "X-CPS-Roles": "analyst, aprover"})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "unknown_role")

    def test_an_empty_roles_header_is_refused(self):
        status, body = self.call("GET", "/api/cases", headers={
            "X-Actor": "analyst.user", "X-CPS-Roles": " , "})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "bad_roles")

    # -- four-eyes, on the header principal ------------------------------------
    def test_four_eyes_holds_for_header_principals(self):
        maker = {"X-Actor": "credit.maker", "X-CPS-Roles": "analyst,approver"}
        status, requested = self.call(
            "POST", "/api/cases/%s/overrides" % self.case_id,
            {"notches": -1, "reason_code": "POLICY",
             "rationale": "embedded four-eyes check"}, headers=maker)
        self.assertEqual(status, 200, requested)
        approve = "/api/cases/%s/overrides/%d/approve" % (
            self.case_id, requested["override_id"])

        # The same principal, even holding approver, cannot approve its own.
        status, body = self.call("POST", approve, headers=maker)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "not_four_eyes")
        # Case-folding cannot make the maker a second person.
        status, body = self.call("POST", approve, headers={
            "X-Actor": "Credit.Maker", "X-CPS-Roles": "approver"})
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "not_four_eyes")
        # A different principal without the approver role is refused by role.
        status, body = self.call("POST", approve,
                                 headers={"X-Actor": "credit.other"})
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "forbidden")
        # A different principal holding approver can.
        status, body = self.call("POST", approve, headers={
            "X-Actor": "credit.checker", "X-CPS-Roles": "approver"})
        self.assertEqual(status, 200, body)
        events = [(e["actor"], e["action"]) for e in self.audit_rows(self.case_id)
                  if e["action"].startswith("override.")]
        self.assertIn(("credit.maker", "override.requested"), events)
        self.assertIn(("credit.checker", "override.approved"), events)

    def test_a_session_maker_cannot_approve_through_the_header(self):
        """The header cannot be used to become a second person either."""
        approver = ApiClient(self.port, "head.b")
        status, requested = approver.call(
            "POST", "/api/cases/%s/overrides" % self.case_id,
            {"notches": -1, "reason_code": "POLICY",
             "rationale": "session maker"})
        self.assertEqual(status, 200, requested)
        status, body = self.call(
            "POST", "/api/cases/%s/overrides/%d/approve"
            % (self.case_id, requested["override_id"]),
            headers={"X-Actor": "head.b", "X-CPS-Roles": "approver"})
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "not_four_eyes")

    # -- the header and a session together --------------------------------------
    def test_a_header_that_disagrees_with_the_session_is_refused(self):
        client = ApiClient(self.port, "analyst.a")
        status, body = client.call("GET", "/api/cases",
                                   headers={"X-Actor": "head.b"})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "actor_conflict")

    def test_a_header_that_agrees_is_the_session_with_its_csrf(self):
        client = ApiClient(self.port, "analyst.a")
        status, body = client.call("GET", "/api/auth/me",
                                   headers={"X-Actor": "analyst.a"})
        self.assertEqual(status, 200)
        self.assertNotIn("auth", body["user"])          # the account, not a header
        status, body = client.call(
            "POST", "/api/cases", {"borrower_name": "x", "model_code": "CORP_V1",
                                   "assessment_date": "2026-04-30"},
            headers={"X-Actor": "analyst.a"}, csrf=False)
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "csrf_missing")

    # -- what a header principal cannot do -------------------------------------
    def test_a_header_admin_cannot_mint_a_password_credential(self):
        admin = {"X-Actor": "cps.admin", "X-CPS-Roles": "admin"}
        status, body = self.call("POST", "/api/users", {
            "username": "minted.user", "password": "long-enough-password",
            "roles": ["admin"]}, headers=admin)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "session_required")
        for path in ("/api/users/1/password", "/api/users/1/active"):
            status, body = self.call("POST", path, {"password": "x" * 20,
                                                    "active": False},
                                     headers=admin)
            self.assertEqual(status, 403, path)
            self.assertEqual(body["error"]["code"], "session_required")

    def test_malformed_and_reserved_actors_are_refused(self):
        for actor in ("", "   ", ".leading", "has space", "x" * 65,
                      "semi;colon", "system", "Anonymous"):
            status, body = self.call("GET", "/api/cases",
                                     headers={"X-Actor": actor})
            self.assertEqual(status, 400, repr(actor))
            self.assertEqual(body["error"]["code"], "bad_actor", repr(actor))

    def test_two_x_actor_headers_are_refused(self):
        status, body = self.call("GET", "/api/cases", multi=[
            ("X-Actor", "analyst.user"), ("X-Actor", "credit.checker")])
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "bad_actor")


class EmbeddedConfig(unittest.TestCase):
    def tearDown(self):
        server.clear_cps_embedded()

    def test_defaults(self):
        cps = server.set_cps_embedded()
        self.assertIn("autoscoring", cps.allowed_hosts)
        self.assertIn("localhost", cps.allowed_hosts)
        self.assertEqual(cps.default_roles, ("analyst",))

    def test_an_unknown_default_role_is_refused_at_startup(self):
        with self.assertRaises(ValueError):
            server.set_cps_embedded(default_roles=["superuser"])

    def test_an_empty_host_list_is_refused_at_startup(self):
        with self.assertRaises(ValueError):
            server.set_cps_embedded(allowed_hosts=[" "])


if __name__ == "__main__":
    unittest.main()
