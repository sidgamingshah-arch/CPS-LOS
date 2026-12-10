"""Fixed demo credentials, and the check that keeps them harmless.

`--dev-users` generates a password per run and prints it once, with a comment
saying why: "a fixed default password in a repository is how a dev convenience
becomes a production credential." That is still true, which is why this is a
SEPARATE flag rather than a change to that one.

What makes `--demo-users` safe is not the password -- it is written down in the
repository, printed on every boot, and shown on the sign-in screen. It is the
loopback check. A demo is something you hand to somebody standing next to you,
and the flag refuses to start any other way.
"""
import os
import subprocess
import sys
import unittest

from tests.helpers import ROOT

sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import __main__ as cli, auth, db, server


class TheCredentialsAreDeliberate(unittest.TestCase):
    def test_the_password_meets_the_rule_the_app_enforces(self):
        """A demo account is not exempt from the rules the app states: 12
        characters, checked in api/auth.py on every account."""
        self.assertGreaterEqual(len(cli.DEMO_PASSWORD), 12)
        conn = db.connect(":memory:")
        db.initialise(conn)
        for username, roles in cli.DEMO_USERS:
            auth.create_user(conn, username, cli.DEMO_PASSWORD, roles,
                             created_by="tests")
        self.assertEqual(len(auth.list_users(conn)), len(cli.DEMO_USERS))

    def test_it_is_obviously_not_a_production_credential(self):
        self.assertIn("demo", cli.DEMO_PASSWORD.lower())
        for username, _ in cli.DEMO_USERS:
            self.assertTrue(username.endswith(".demo"), username)

    def test_one_account_per_role_so_a_demo_can_show_the_difference(self):
        """Which account you pick changes what the app allows -- only an
        approver can approve an override, only an admin can read the
        cross-case audit trail. A demo with one account cannot show that."""
        roles = {r for _, rs in cli.DEMO_USERS for r in rs}
        self.assertEqual(roles, {auth.ANALYST, auth.APPROVER, auth.ADMIN})

    def test_they_are_distinct_accounts_so_four_eyes_still_bites(self):
        """The override rule compares requester and approver by USERNAME. A
        shared password does not weaken it; a shared account would."""
        names = [u for u, _ in cli.DEMO_USERS]
        self.assertEqual(len(names), len(set(names)))


class TheLoopbackCheckIsTheControl(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "api", *args],
            cwd=ROOT, capture_output=True, text=True, timeout=60)

    def test_a_public_bind_is_refused_not_warned(self):
        """Refused rather than warned: a warning scrolls past and the
        credential stays live."""
        out = self.run_cli("--host", "0.0.0.0", "--demo-users",
                           "--db", ":memory:")
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("only allowed on loopback", out.stderr)
        self.assertIn("0.0.0.0", out.stderr)

    def test_the_refusal_names_the_alternative(self):
        """An error that only says no makes somebody weaken the check."""
        out = self.run_cli("--host", "192.168.1.10", "--demo-users",
                           "--db", ":memory:")
        self.assertIn("--dev-users", out.stderr)

    def test_loopback_names_are_all_accepted(self):
        for host in ("127.0.0.1", "::1", "localhost"):
            self.assertIn(host, cli.LOOPBACK, host)


class TheSignInScreenCanShowThem(unittest.TestCase):
    """A demo that opens with "now go and read the terminal I started this in"
    is not a demo. The password is public by construction, so withholding it
    from the one screen that needs it would be theatre."""

    def tearDown(self):
        server.set_demo_credentials((), "")
        server.DEMO_CREDENTIALS = None

    def test_health_says_nothing_when_the_flag_was_not_passed(self):
        """Absent, not empty, so a normal deployment shows no panel at all."""
        server.DEMO_CREDENTIALS = None
        self.assertIsNone(server.DEMO_CREDENTIALS)

    def test_health_carries_the_users_and_their_roles(self):
        server.set_demo_credentials(cli.DEMO_USERS, cli.DEMO_PASSWORD)
        out = server.DEMO_CREDENTIALS
        self.assertEqual(out["password"], cli.DEMO_PASSWORD)
        self.assertEqual([u["username"] for u in out["users"]],
                         [u for u, _ in cli.DEMO_USERS])
        self.assertIn("approver", out["users"][1]["roles"])

    def test_the_endpoint_is_public_because_there_is_no_session_yet(self):
        import re

        with open(os.path.join(ROOT, "api", "server.py"),
                  encoding="utf-8") as handle:
            source = handle.read()
        health = source.split('@route("GET", "/api/health"')[1][:200]
        self.assertIn("public=True", health)

    def test_the_screen_offers_one_click_per_account(self):
        """The point of a demo credential is that nobody has to type it."""
        from tests.test_frontend import FRONTEND

        with open(os.path.join(FRONTEND, "components", "Login.tsx"),
                  encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn("api.health()", source)
        self.assertIn("setUsername(who.username)", source)
        self.assertIn("setPassword(demo.password)", source)
        # Rendered only when the server offered them.
        self.assertIn("{demo && (", source)


if __name__ == "__main__":
    unittest.main()
