"""Authentication, roles, and the rule that changes because of them.

The point of replacing `X-Actor` is not the login screen. It is that the
four-eyes rule on overrides is a comparison between the requester and the
approver, and while the actor was a client-asserted string that rule stopped an
accident rather than a person. The test that matters most here is the one that
sends the old header and shows it does nothing.
"""
import os
import re
import sys
import threading
import unittest

from tests.helpers import (
    ROOT, ApiClient, TEST_PASSWORD, TEST_USERS, seed_users,
)

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import auth, db, repo, server, service
from api.service import ServiceError
from seed_db import seed

NOW = "2026-08-29T09:00:00Z"


def fresh():
    conn = db.open_db(":memory:")
    case_id = seed(conn)
    seed_users(conn)
    auth.reset_throttle()
    return conn, case_id


# ── passwords ────────────────────────────────────────────────────────────────
class Passwords(unittest.TestCase):
    def setUp(self):
        self.conn, _ = fresh()

    def test_a_password_is_never_stored_in_plaintext(self):
        row = auth.by_username(self.conn, "analyst.a")
        self.assertNotIn(TEST_PASSWORD, row["password_hash"])
        self.assertNotIn(TEST_PASSWORD, row["password_salt"])
        blob = " ".join(str(v) for v in row.values())
        self.assertNotIn(TEST_PASSWORD, blob)

    def test_the_public_view_never_carries_the_hash(self):
        for user in auth.list_users(self.conn):
            self.assertNotIn("password_hash", user)
            self.assertNotIn("password_salt", user)
            self.assertNotIn("kdf", user)

    def test_two_users_with_the_same_password_get_different_hashes(self):
        a = auth.by_username(self.conn, "analyst.a")
        b = auth.by_username(self.conn, "analyst.b")
        self.assertNotEqual(a["password_hash"], b["password_hash"])
        self.assertNotEqual(a["password_salt"], b["password_salt"])

    def test_the_cost_parameters_are_stored_so_they_can_be_raised(self):
        row = auth.by_username(self.conn, "analyst.a")
        self.assertTrue(re.match(r"^scrypt\$\d+\$\d+\$\d+$", row["kdf"]))

    def test_a_short_password_is_refused(self):
        with self.assertRaises(ServiceError) as caught:
            auth.create_user(self.conn, "shorty", "tooshort", ["analyst"])
        self.assertEqual(caught.exception.code, "weak_password")

    def test_an_absurdly_long_password_is_refused(self):
        with self.assertRaises(ServiceError) as caught:
            auth.create_user(self.conn, "longy", "x" * 2000, ["analyst"])
        self.assertEqual(caught.exception.code, "password_too_long")


class Users(unittest.TestCase):
    def setUp(self):
        self.conn, _ = fresh()

    def test_usernames_are_canonicalised(self):
        """`alice` and `Alice` must not be two people -- one could approve the
        other's override and four-eyes would fall to a shift key."""
        auth.create_user(self.conn, "  Alice.Smith  ", TEST_PASSWORD,
                         ["analyst"])
        self.assertIsNotNone(auth.by_username(self.conn, "ALICE.SMITH"))
        with self.assertRaises(ServiceError) as caught:
            auth.create_user(self.conn, "alice.smith", TEST_PASSWORD,
                             ["analyst"])
        self.assertEqual(caught.exception.code, "username_taken")

    def test_an_unknown_role_is_refused(self):
        with self.assertRaises(ServiceError) as caught:
            auth.create_user(self.conn, "x.y", TEST_PASSWORD, ["superuser"])
        self.assertEqual(caught.exception.code, "unknown_role")

    def test_a_user_with_no_roles_is_refused(self):
        with self.assertRaises(ServiceError) as caught:
            auth.create_user(self.conn, "x.y", TEST_PASSWORD, [])
        self.assertEqual(caught.exception.code, "no_roles")

    def test_creating_a_user_is_audited(self):
        auth.create_user(self.conn, "new.person", TEST_PASSWORD, ["analyst"],
                         created_by="admin.a")
        actions = [r["action"] for r in db.rows(
            self.conn, "SELECT action FROM audit_event")]
        self.assertIn("user.created", actions)

    def test_deactivating_a_user_kills_their_live_sessions(self):
        """Otherwise the account keeps working until its token expires."""
        out = auth.login(self.conn, "analyst.a", TEST_PASSWORD)
        self.assertIsNotNone(auth.resolve(self.conn, out["token"]))
        user = auth.by_username(self.conn, "analyst.a")
        auth.set_active(self.conn, user["id"], False, "admin.a")
        self.assertIsNone(auth.resolve(self.conn, out["token"]))

    def test_changing_a_password_kills_every_session(self):
        """They belonged to whoever knew the old one."""
        out = auth.login(self.conn, "analyst.a", TEST_PASSWORD)
        user = auth.by_username(self.conn, "analyst.a")
        auth.set_password(self.conn, user["id"], "a-brand-new-password",
                          "admin.a")
        self.assertIsNone(auth.resolve(self.conn, out["token"]))


class Login(unittest.TestCase):
    def setUp(self):
        self.conn, _ = fresh()

    def test_a_good_password_yields_a_session(self):
        out = auth.login(self.conn, "analyst.a", TEST_PASSWORD)
        session = auth.resolve(self.conn, out["token"])
        self.assertEqual(session["user"]["username"], "analyst.a")

    def test_an_unknown_user_and_a_wrong_password_are_indistinguishable(self):
        """A different message for each would enumerate accounts."""
        messages = []
        for username, password in [("analyst.a", "wrong-password-here"),
                                   ("nobody.at.all", "wrong-password-here")]:
            with self.assertRaises(ServiceError) as caught:
                auth.login(self.conn, username, password)
            messages.append((caught.exception.status, caught.exception.code,
                             caught.exception.message))
        self.assertEqual(messages[0], messages[1])

    def test_only_the_token_hash_is_stored(self):
        """A stolen database must not yield usable sessions."""
        out = auth.login(self.conn, "analyst.a", TEST_PASSWORD)
        rows = db.rows(self.conn, "SELECT * FROM user_session")
        blob = " ".join(str(v) for r in rows for v in r.values())
        self.assertNotIn(out["token"], blob)
        self.assertNotIn(out["csrf"], blob)

    def test_an_inactive_account_cannot_sign_in(self):
        user = auth.by_username(self.conn, "analyst.a")
        auth.set_active(self.conn, user["id"], False, "admin.a")
        with self.assertRaises(ServiceError) as caught:
            auth.login(self.conn, "analyst.a", TEST_PASSWORD)
        self.assertEqual(caught.exception.code, "account_inactive")

    def test_repeated_failures_are_throttled(self):
        for _ in range(auth.MAX_FAILURES):
            with self.assertRaises(ServiceError):
                auth.login(self.conn, "analyst.a", "wrong-password-here")
        with self.assertRaises(ServiceError) as caught:
            auth.login(self.conn, "analyst.a", TEST_PASSWORD)
        self.assertEqual(caught.exception.code, "too_many_attempts")

    def test_a_successful_login_clears_the_failure_count(self):
        for _ in range(auth.MAX_FAILURES - 1):
            with self.assertRaises(ServiceError):
                auth.login(self.conn, "analyst.a", "wrong-password-here")
        auth.login(self.conn, "analyst.a", TEST_PASSWORD)
        for _ in range(auth.MAX_FAILURES - 1):
            with self.assertRaises(ServiceError):
                auth.login(self.conn, "analyst.a", "wrong-password-here")
        auth.login(self.conn, "analyst.a", TEST_PASSWORD)

    def test_logout_revokes_the_session(self):
        out = auth.login(self.conn, "analyst.a", TEST_PASSWORD)
        auth.logout(self.conn, out["token"])
        self.assertIsNone(auth.resolve(self.conn, out["token"]))

    def test_logging_out_twice_is_not_an_error(self):
        out = auth.login(self.conn, "analyst.a", TEST_PASSWORD)
        auth.logout(self.conn, out["token"])
        self.assertEqual(auth.logout(self.conn, out["token"]),
                         {"signed_out": True})

    def test_an_expired_session_stops_working_without_a_sweep(self):
        out = auth.login(self.conn, "analyst.a", TEST_PASSWORD)
        self.conn.execute(
            "UPDATE user_session SET expires_at = ? WHERE token_hash = ?",
            ("2020-01-01T00:00:00Z", auth._digest(out["token"])))
        self.assertIsNone(auth.resolve(self.conn, out["token"]))

    def test_a_garbage_token_resolves_to_nothing(self):
        for token in (None, "", "not-a-token", "x" * 200):
            self.assertIsNone(auth.resolve(self.conn, token))


class Roles(unittest.TestCase):
    def test_admin_satisfies_every_role_check(self):
        auth.require_roles({"roles": ["admin"]}, ["approver"])
        auth.require_roles({"roles": ["admin"]}, ["analyst"])

    def test_a_missing_role_is_forbidden_and_says_which(self):
        with self.assertRaises(ServiceError) as caught:
            auth.require_roles({"roles": ["analyst"]}, ["approver"])
        self.assertEqual(caught.exception.status, 403)
        self.assertIn("approver", caught.exception.message)

    def test_no_user_is_unauthenticated_not_forbidden(self):
        with self.assertRaises(ServiceError) as caught:
            auth.require_roles(None, ["analyst"])
        self.assertEqual(caught.exception.status, 401)


# ── the router is where the checks live ──────────────────────────────────────
class EveryMutatingRouteIsProtected(unittest.TestCase):
    """A route that forgets its role check is the failure this prevents. Asserted
    against the router's own table, so adding an unprotected mutating route fails
    the build rather than shipping."""

    # No session at all. Login has nowhere to get one from.
    PUBLIC = {("POST", "^/api/auth/login$")}

    # Authenticated, but no particular role: any signed-in user may end their
    # own session. Named explicitly so "authenticated, role-free" is a decision
    # rather than indistinguishable from a forgotten check.
    ANY_ROLE = {("POST", "^/api/auth/logout$")}

    def test_no_mutating_route_is_unprotected(self):
        unprotected = []
        for method, regex, _handler, roles, public in server.ROUTER.routes:
            if method not in server.MUTATING:
                continue
            key = (method, regex.pattern)
            if public:
                self.assertIn(key, self.PUBLIC,
                              "%s %s is public; add it to PUBLIC deliberately"
                              % key)
                continue
            if not roles and key not in self.ANY_ROLE:
                unprotected.append("%s %s" % key)
        self.assertEqual(unprotected, [], "mutating routes with no role: %s"
                         % unprotected)

    def test_the_exempt_lists_do_not_contain_routes_that_no_longer_exist(self):
        """A stale exemption is how a route quietly loses its check later."""
        live = {(m, r.pattern) for m, r, _h, _ro, _p in server.ROUTER.routes}
        for key in self.PUBLIC | self.ANY_ROLE:
            self.assertIn(key, live, "%s %s is exempted but does not exist" % key)

    def test_the_consequential_acts_require_an_approver(self):
        wanted = {"/api/cases/{case_id}/publish",
                  "/api/cases/{case_id}/overrides/{override_id}/approve"}
        found = set()
        for method, regex, _handler, roles, _public in server.ROUTER.routes:
            for pattern in wanted:
                as_regex = "^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)",
                                        pattern) + "$"
                if regex.pattern == as_regex:
                    self.assertIn(auth.APPROVER, roles, pattern)
                    found.add(pattern)
        self.assertEqual(found, wanted)

    def test_reads_are_not_public_either(self):
        """Borrower financials are not public just because they are only read."""
        for method, regex, _handler, roles, public in server.ROUTER.routes:
            if method == "GET" and regex.pattern.startswith("^/api/cases"):
                self.assertFalse(public, regex.pattern)


# ── over HTTP ────────────────────────────────────────────────────────────────
class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = os.path.join(ROOT, "var", "test_auth.db")
        os.makedirs(os.path.dirname(cls.db_path), exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        cls.case_id = seed(conn)
        seed_users(conn)
        conn.close()
        auth.reset_throttle()
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.analyst = ApiClient(cls.port, "analyst.a")
        cls.approver = ApiClient(cls.port, "head.b")
        cls.admin = ApiClient(cls.port, "admin.a")

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def anon(self):
        return ApiClient(self.port, username=None)

    # -- the session --------------------------------------------------------
    def test_health_is_the_only_public_read(self):
        status, _ = self.anon().call("GET", "/api/health")
        self.assertEqual(status, 200)
        status, _ = self.anon().call("GET", "/api/cases")
        self.assertEqual(status, 401)

    def test_login_sets_an_http_only_session_cookie(self):
        client = self.anon()
        client.login("analyst.a")
        self.assertTrue(client.session)
        self.assertTrue(client.csrf)
        self.assertNotEqual(client.session, client.csrf)

    def test_whoami_reports_the_session_user_and_roles(self):
        status, body = self.approver.call("GET", "/api/auth/me")
        self.assertEqual(status, 200)
        self.assertEqual(body["user"]["username"], "head.b")
        self.assertIn("approver", body["user"]["roles"])

    def test_a_bad_password_over_http_is_401(self):
        client = self.anon()
        status, body = client._raw("POST", "/api/auth/login",
                                   {"username": "analyst.a",
                                    "password": "definitely-wrong"},
                                   use_session=False)[:2]
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "bad_credentials")

    # -- CSRF ---------------------------------------------------------------
    def test_a_mutating_request_without_the_csrf_header_is_refused(self):
        """SameSite=Strict already blocks the cross-site POST. This is the second
        control, because the mutating surface writes an append-only audit trail
        that cannot be tidied up afterwards."""
        status, body = self.analyst.call(
            "POST", "/api/cases/%s/recompute" % self.case_id, csrf=False)
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "csrf_missing")

    def test_a_mutating_request_with_the_wrong_csrf_token_is_refused(self):
        from api import auth as auth_module
        status, body = self.analyst.call(
            "POST", "/api/cases/%s/recompute" % self.case_id, csrf=False,
            headers={auth_module.CSRF_HEADER: "not-the-token"})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "csrf_invalid")

    def test_one_sessions_csrf_token_does_not_work_for_another(self):
        from api import auth as auth_module
        status, body = self.analyst.call(
            "POST", "/api/cases/%s/recompute" % self.case_id, csrf=False,
            headers={auth_module.CSRF_HEADER: self.approver.csrf})
        self.assertEqual(status, 403)

    def test_a_read_needs_no_csrf_token(self):
        status, _ = self.analyst.call("GET", "/api/cases/%s" % self.case_id,
                                      csrf=False)
        self.assertEqual(status, 200)

    # -- roles --------------------------------------------------------------
    def test_an_analyst_cannot_publish(self):
        status, body = self.analyst.call(
            "POST", "/api/cases/%s/publish" % self.case_id)
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "forbidden")
        self.assertIn("approver", body["error"]["message"])

    def test_an_analyst_cannot_manage_users(self):
        for method, path, body in [("GET", "/api/users", None),
                                   ("POST", "/api/users",
                                    {"username": "x.y", "password": "x" * 14,
                                     "roles": ["admin"]})]:
            status, _ = self.analyst.call(method, path, body)
            self.assertEqual(status, 403, path)

    def test_an_admin_can_manage_users(self):
        status, body = self.admin.call("GET", "/api/users")
        self.assertEqual(status, 200)
        self.assertTrue(body["users"])

    def test_an_analyst_can_do_analyst_work(self):
        status, _ = self.analyst.call(
            "POST", "/api/cases/%s/decisions" % self.case_id,
            {"parameter_code": "COMPETITIVE_POSITION", "decision": "modify",
             "option": "B"})
        self.assertEqual(status, 200)

    # -- the header that used to matter -------------------------------------
    def test_the_x_actor_header_cannot_choose_the_actor(self):
        """The whole point. Honouring it -- even as a fallback -- would hand the
        four-eyes rule back to the client."""
        status, _ = self.analyst.call(
            "POST", "/api/cases/%s/decisions" % self.case_id,
            {"parameter_code": "CUSTOMER_CONCENTRATION", "decision": "modify",
             "option": "B"},
            headers={"X-Actor": "head.b"})
        self.assertEqual(status, 200)
        conn = db.open_db(self.db_path)
        try:
            row = repo.current_decisions(conn, self.case_id)[
                "CUSTOMER_CONCENTRATION"]
        finally:
            conn.close()
        self.assertEqual(row["decided_by"], "analyst.a")

    def test_the_x_actor_header_cannot_defeat_four_eyes(self):
        """An approver requesting an override cannot approve it by claiming to be
        somebody else."""
        status, requested = self.approver.call(
            "POST", "/api/cases/%s/overrides" % self.case_id,
            {"notches": -1, "reason_code": "POLICY",
             "justification": "committee view on receivables concentration"})
        self.assertEqual(status, 200, requested)
        override_id = requested["override_id"]
        status, body = self.approver.call(
            "POST", "/api/cases/%s/overrides/%d/approve"
            % (self.case_id, override_id),
            headers={"X-Actor": "head.c"})
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "not_four_eyes")

    def test_a_different_approver_can_approve_it(self):
        status, requested = self.approver.call(
            "POST", "/api/cases/%s/overrides" % self.case_id,
            {"notches": -1, "reason_code": "POLICY",
             "justification": "committee view, second request"})
        self.assertEqual(status, 200, requested)
        other = ApiClient(self.port, "head.c")
        status, body = other.call(
            "POST", "/api/cases/%s/overrides/%d/approve"
            % (self.case_id, requested["override_id"]))
        self.assertEqual(status, 200, body)

    # -- logout -------------------------------------------------------------
    def test_a_revoked_session_stops_working_immediately(self):
        client = ApiClient(self.port, "analyst.b")
        self.assertEqual(client.call("GET", "/api/cases")[0], 200)
        self.assertEqual(client.call("POST", "/api/auth/logout")[0], 200)
        self.assertEqual(client.call("GET", "/api/cases")[0], 401)


class TheLoginOverlayActuallyHides(unittest.TestCase):
    """A class rule with `display` beats the browser's own [hidden] rule, so
    `<div hidden class="loginwrap">` stayed full-viewport over the page after
    sign-in, invisible and swallowing every click. The page looked correct and
    was completely unusable. Only driving it in a browser found this, so the
    guard is asserted here too."""

    def setUp(self):
        with open(os.path.join(ROOT, "web", "app.template.html"),
                  encoding="utf-8") as handle:
            self.template = handle.read()

    def test_the_template_neutralises_hidden_itself(self):
        self.assertIn("[hidden] { display:none !important; }", self.template)

    def test_the_guard_wins_regardless_of_rule_order(self):
        """The guard sits in the reset near the top and `.loginwrap` is declared
        200 lines later, so cascade order is against it. `!important` is the only
        reason it wins, and dropping that would silently restore the bug."""
        guard = self.template.index("[hidden] { display:none !important; }")
        overlay = self.template.index(".loginwrap {")
        self.assertLess(guard, overlay)
        self.assertIn("display:flex", self.template[overlay:overlay + 200],
                      "the overlay sets display, which is what beat [hidden]")

    def test_both_builds_carry_the_guard(self):
        for name in ("index.html", "snapshot.html"):
            path = os.path.join(ROOT, "web", name)
            if not os.path.exists(path):
                continue
            with open(path, encoding="utf-8") as handle:
                self.assertIn("[hidden] { display:none !important; }",
                              handle.read(), name)


if __name__ == "__main__":
    unittest.main()
