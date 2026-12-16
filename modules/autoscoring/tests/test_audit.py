"""The audit trail, read.

**The gap.** Fifteen `record_audit` call sites pass `case_id=None`, because a
published policy, a drafted scorecard revision, a frozen eval set, a created
account and a sign-in belong to no case. All fifteen wrote their events
correctly from the start. The only endpoint that read the table was
`GET /api/cases/{id}/audit`, whose query is `WHERE case_id = ?` -- and in SQL
that predicate excludes a NULL rather than matching it. So the trail was
write-only for exactly the administrative and methodology events, and the
failure was silent in both directions: the writes succeeded, the reads
returned rows, and nothing anywhere said "fifteen kinds of event are in here
and unreachable".

The test that matters most is `test_the_scopes_partition_the_trail_exactly`.
It is not a test of a feature; it is the statement that no event is
unreadable, arithmetically, and it would have failed before this change.
"""
import ast
import os
import re
import sys
import threading
import unittest

from tests.helpers import ROOT, ApiClient, seed_users

sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import audit_service, auth, db, repo, server
from api.service import ServiceError
from seed_db import seed

NOW = "2026-08-29T09:00:00Z"


def _literal_actions(node, tree) -> set:
    """Every action string a `record_audit` action argument can be.

    Three shapes occur, and all three have to be read or the enumeration below
    has a hole it cannot see:

    * a plain literal -- most sites;
    * `"user.activated" if active else "user.deactivated"` -- one site, two
      actions;
    * a parameter threaded through a shared helper. `shadow_service._execute`
      takes `audit_action`, and its two callers pass `"policy.shadow_ran"` and
      `"config.shadow_ran"` as keywords. Resolved by finding the callers,
      because "the action is a variable" is not a reason to stop checking.
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        body = _literal_actions(node.body, tree)
        orelse = _literal_actions(node.orelse, tree)
        return (body | orelse) if (body and orelse) else set()
    if isinstance(node, ast.Name):
        out = set()
        for other in ast.walk(tree):
            if not isinstance(other, ast.Call):
                continue
            for keyword in other.keywords:
                if keyword.arg == node.id:
                    out |= _literal_actions(keyword.value, tree)
        return out
    return set()


def fresh():
    conn = db.open_db(":memory:")
    case_id = seed(conn)
    seed_users(conn)
    auth.reset_throttle()
    return conn, case_id


def _event(conn, case_id, actor, action, entity_type="", entity_id="",
           after=None, at=NOW):
    repo.record_audit(conn, case_id, actor, action, entity_type, entity_id,
                      after=after, at=at)


# ── the gap itself ───────────────────────────────────────────────────────────
class TheWriteOnlyGap(unittest.TestCase):
    """What was written and could not be read."""

    @staticmethod
    def caseless_actions():
        """Read out of `api/*.py` rather than written down here.

        A hand-kept list was wrong on its first outing: it said
        `user.active_changed`, and the code writes `user.activated` and
        `user.deactivated`. A test that enumerates the call sites from memory
        tests the memory. This walks the AST for `record_audit(conn, None,
        ...)` and takes the action argument, so a sixteenth call site is
        covered the moment somebody adds it -- and one whose action is not a
        literal fails loudly instead of being skipped."""
        actions, dynamic = set(), []
        for name in sorted(os.listdir(os.path.join(ROOT, "api"))):
            if not name.endswith(".py"):
                continue
            path = os.path.join(ROOT, "api", name)
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), path)
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                target = node.func
                if not (isinstance(target, ast.Attribute)
                        and target.attr == "record_audit"):
                    continue
                if len(node.args) < 4:
                    continue
                case_arg, action_arg = node.args[1], node.args[3]
                caseless = (isinstance(case_arg, ast.Constant)
                            and case_arg.value is None)
                if not caseless:
                    continue
                found = _literal_actions(action_arg, tree)
                if found:
                    actions |= found
                else:
                    dynamic.append((name, node.lineno))
        return actions, dynamic

    def setUp(self):
        self.conn, self.case_id = fresh()
        self.actions, self.dynamic = self.caseless_actions()
        for action in sorted(self.actions):
            _event(self.conn, None, "admin.a", action,
                   action.split(".")[0], "X-1")

    def test_every_caseless_call_site_names_a_literal_action(self):
        """Otherwise the enumeration above has a hole it cannot see. The one
        computed action in the codebase is a two-branch conditional, and both
        branches are read."""
        self.assertEqual(self.dynamic, [],
                         "these call sites write an action this test cannot "
                         "read, so it cannot prove they are reachable: %s"
                         % self.dynamic)

    def test_there_are_caseless_call_sites_to_begin_with(self):
        """Guards the guard: an AST walk that silently matched nothing would
        make every test below pass vacuously."""
        self.assertGreaterEqual(len(self.actions), 15)
        self.assertIn("auth.login", self.actions)
        self.assertIn("policy.published", self.actions)

    def test_the_case_endpoint_returns_none_of_them(self):
        """The bug, pinned. `case_id = ?` does not match a NULL."""
        on_case = {e["action"] for e in repo.audit(self.conn, self.case_id)}
        for action in sorted(self.actions):
            self.assertNotIn(action, on_case)

    def test_no_case_id_whatsoever_reaches_them_either(self):
        """Not even asking for the NULL as a value: `= NULL` is never true, so
        there was no case id an operator could have passed to find them."""
        for candidate in ("", "NULL", "null", "None"):
            self.assertEqual(repo.audit(self.conn, candidate), [])

    def test_the_system_scope_returns_every_one_of_them(self):
        out = audit_service.search(self.conn, scope="system", limit=1000)
        found = {e["action"] for e in out["events"]}
        for action in sorted(self.actions):
            self.assertIn(action, found)
        for event in out["events"]:
            self.assertIsNone(event["case_id"])

    def test_the_scopes_partition_the_trail_exactly(self):
        """Every row is reachable through exactly one scope, and `all` is the
        sum. This is the arithmetic statement that nothing is write-only."""
        second = "CASE-AUDIT-2"
        db.insert(self.conn, "rating_case", {
            "id": second, "borrower_name": "Second Borrower Ltd",
            "entity_id": "ENT-AUDIT-2",
            "assessment_date": "2026-03-31", "model_code": "CORP_V1",
            "model_version": 1, "config_json": "{}", "config_hash": "h",
            "created_at": NOW, "created_by": "tests"})
        _event(self.conn, second, "analyst.b", "case.created", "case", second)

        total = self.conn.execute(
            "SELECT COUNT(*) n FROM audit_event").fetchone()["n"]
        every = audit_service.search(self.conn, scope="all", limit=1)["total"]
        caseless = audit_service.search(
            self.conn, scope="system", limit=1)["total"]
        per_case = sum(
            audit_service.search(self.conn, scope="case", case_id=cid,
                                 limit=1)["total"]
            for cid in (self.case_id, second))

        self.assertEqual(every, total)
        self.assertEqual(caseless + per_case, total,
                         "an event is reachable through no scope, or through "
                         "two")
        self.assertGreater(caseless, 0)
        self.assertGreater(per_case, 0)

    def test_a_caseless_event_still_carries_who_and_when(self):
        """The point of reading them: the identity events are the ones that
        exist nowhere else in the app, so a blank actor or time would make the
        endpoint pointless even though it returns rows."""
        out = audit_service.search(self.conn, scope="system",
                                   action="auth", limit=10)
        self.assertTrue(out["events"])
        for event in out["events"]:
            self.assertTrue(event["actor"])
            self.assertTrue(event["at"])


# ── the sentence is the product ──────────────────────────────────────────────
class TheTrailReadsAsEnglish(unittest.TestCase):
    """An audit view whose rows say `eval_set.frozen` has not been read by
    anybody who needed it. The screen renders a sentence, and the fallback
    (turning `.` and `_` into spaces) is a floor, not the intent -- so every
    action the backend can actually write is checked against the phrase map.

    Crossing the language boundary on purpose: the actions are Python string
    literals and the phrases are TypeScript ones, and nothing else connects
    them. Renaming an action on the server is exactly how the two drift.
    """

    def setUp(self):
        with open(os.path.join(ROOT, "frontend", "src", "screens",
                               "Audit.tsx"), encoding="utf-8") as handle:
            self.screen = handle.read()

    def all_actions(self):
        """Every action literal any `record_audit` call site can write, with a
        case or without one."""
        out = set()
        for name in sorted(os.listdir(os.path.join(ROOT, "api"))):
            if not name.endswith(".py"):
                continue
            path = os.path.join(ROOT, "api", name)
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), path)
            for node in ast.walk(tree):
                if (isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "record_audit"
                        and len(node.args) >= 4):
                    out |= _literal_actions(node.args[3], tree)
        return out

    def test_every_action_has_a_phrase(self):
        actions = self.all_actions()
        self.assertGreater(len(actions), 20)
        missing = sorted(a for a in actions
                         if '"%s":' % a not in self.screen)
        self.assertEqual(missing, [],
                         "these events would render as their action code: %s"
                         % missing)

    def test_the_phrase_map_names_only_real_actions(self):
        """The other direction: a stale phrase for an action nobody writes any
        more is a line in the map that can never appear, and hides that the
        real action has none."""
        mapped = set(re.findall(r'^    "([a-z_]+\.[a-z_]+)": "', self.screen,
                                re.M))
        self.assertTrue(mapped)
        stale = sorted(mapped - self.all_actions())
        self.assertEqual(stale, [],
                         "the screen has phrases for events nothing writes: "
                         "%s" % stale)

    def test_a_login_line_takes_no_object(self):
        """`auth.login` records the user row id, and the line read `admin.dev
        signed in 3`."""
        self.assertIn("INTRANSITIVE", self.screen)
        self.assertIn('"auth.login"', self.screen)

    def test_the_actor_chip_does_not_claim_a_role(self):
        """It said `analyst`, derived from nothing but the actor string, and
        chipped `admin.dev signed in` as ANALYST once the identity events
        became readable."""
        self.assertNotIn('return "analyst"', self.screen)
        self.assertIn('return "person"', self.screen)


# ── an event with no time is not a weaker record, it is an unusable one ───────
class TheTimestampIsRequired(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = fresh()

    def test_recording_without_a_time_is_refused(self):
        """A TypeError, because `at` is keyword-only with no default -- the
        call does not even reach the body. That is the stronger refusal: it
        fails at every call site at once rather than at runtime on one path."""
        with self.assertRaises(TypeError):
            repo.record_audit(self.conn, self.case_id, "a", "x")

    def test_an_empty_time_is_refused_too(self):
        with self.assertRaises(ValueError):
            repo.record_audit(self.conn, self.case_id, "a", "x", at="")

    def test_ordering_is_by_id_not_by_the_supplied_time(self):
        """`at` is caller-supplied so the engine stays clock-free, which makes
        it data rather than a sequence. A wrong clock must not reorder
        history."""
        _event(self.conn, self.case_id, "a", "first.event", at="2030-01-01T00:00:00Z")
        _event(self.conn, self.case_id, "a", "second.event", at="1999-01-01T00:00:00Z")
        out = audit_service.search(self.conn, scope="case",
                                   case_id=self.case_id, limit=2)
        self.assertEqual([e["action"] for e in out["events"]],
                         ["second.event", "first.event"])


# ── filters ──────────────────────────────────────────────────────────────────
class Filters(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = fresh()
        _event(self.conn, None, "admin.a", "policy.published", "prompt_policy",
               "PP-1")
        _event(self.conn, None, "admin.a", "shadow.policy.ran", "eval_run",
               "ER-1")
        _event(self.conn, None, "head.b", "eval_set.frozen", "eval_set", "EVS-1")
        _event(self.conn, self.case_id, "analyst.a", "decision.recorded",
               "parameter", "GOVERNANCE",
               after={"note": "exposure raised to 100% of limit"})

    def test_an_action_filter_is_a_namespace_not_a_substring(self):
        """`policy` means the `policy.*` namespace. A substring match would
        also return `shadow.policy.ran`, and an audit filter that quietly
        returns a superset is the failure mode that matters here."""
        out = audit_service.search(self.conn, scope="all", action="policy",
                                   limit=100)
        actions = {e["action"] for e in out["events"]}
        self.assertIn("policy.published", actions)
        self.assertNotIn("shadow.policy.ran", actions)

    def test_an_exact_action_still_matches_itself(self):
        out = audit_service.search(self.conn, scope="all",
                                   action="eval_set.frozen", limit=100)
        self.assertEqual([e["action"] for e in out["events"]],
                         ["eval_set.frozen"])

    def test_an_underscore_in_an_action_is_not_a_wildcard(self):
        """`eval_set` must not match `evalXset`. LIKE treats `_` as any single
        character unless it is escaped."""
        _event(self.conn, None, "admin.a", "evalXset.created", "eval_set", "E")
        out = audit_service.search(self.conn, scope="all", action="eval_set",
                                   limit=100)
        actions = {e["action"] for e in out["events"]}
        self.assertIn("eval_set.frozen", actions)
        self.assertNotIn("evalXset.created", actions)

    def test_a_bare_percent_searches_for_a_percent_sign(self):
        """Unescaped, `%` becomes the pattern `%%%`, which matches every row in
        the table -- a filter that answers "everything" to every question.

        Searched for with a term that is ONLY the wildcard, deliberately.
        `100%` would also have passed while unescaped, because `%100%%` still
        happens to match just the one row that contains "100" in this fixture.
        A guard that depends on the fixture not containing a coincidence is not
        a guard."""
        everything = audit_service.search(self.conn, scope="all",
                                          limit=1)["total"]
        self.assertGreater(everything, 1)
        out = audit_service.search(self.conn, scope="all", q="%", limit=1000)
        self.assertLess(out["total"], everything,
                        "the percent sign was treated as a wildcard")
        self.assertEqual([e["action"] for e in out["events"]],
                         ["decision.recorded"])

    def test_an_underscore_in_a_search_term_is_not_a_wildcard(self):
        """`_` is LIKE's single-character wildcard, so an unescaped `re_orded`
        matches `recorded`."""
        out = audit_service.search(self.conn, scope="all", q="re_orded",
                                   limit=1000)
        self.assertEqual(out["total"], 0,
                         "the underscore was treated as a wildcard")

    def test_a_search_term_finds_the_literal_characters(self):
        """The other half: escaping must not make a real percent sign
        unfindable."""
        out = audit_service.search(self.conn, scope="all", q="100% of limit",
                                   limit=1000)
        self.assertEqual([e["entity_id"] for e in out["events"]],
                         ["GOVERNANCE"])

    def test_the_search_reaches_into_the_json_payload(self):
        """"Find the event that raised the exposure" is a question about the
        after-state, not about an entity id."""
        out = audit_service.search(self.conn, scope="all", q="exposure raised",
                                   limit=100)
        self.assertEqual([e["entity_id"] for e in out["events"]],
                         ["GOVERNANCE"])

    def test_an_actor_filter_is_exact(self):
        out = audit_service.search(self.conn, scope="all", actor="head.b",
                                   limit=100)
        self.assertTrue(out["events"])
        for event in out["events"]:
            self.assertEqual(event["actor"], "head.b")

    def test_the_time_window_is_half_open(self):
        """So an hour-by-hour walk neither repeats an event nor drops one."""
        _event(self.conn, self.case_id, "a", "boundary.event",
               at="2026-08-29T10:00:00Z")
        inside = audit_service.search(
            self.conn, scope="all", since="2026-08-29T10:00:00Z",
            until="2026-08-29T11:00:00Z", limit=100)
        self.assertIn("boundary.event", {e["action"] for e in inside["events"]})
        outside = audit_service.search(
            self.conn, scope="all", since="2026-08-29T11:00:00Z", limit=100)
        self.assertNotIn("boundary.event",
                         {e["action"] for e in outside["events"]})

    def test_a_case_scope_without_a_case_is_refused(self):
        with self.assertRaises(ServiceError) as ctx:
            audit_service.search(self.conn, scope="case")
        self.assertEqual(ctx.exception.code, "case_id_required")

    def test_an_unknown_scope_is_refused(self):
        with self.assertRaises(ServiceError) as ctx:
            audit_service.search(self.conn, scope="everything")
        self.assertEqual(ctx.exception.code, "bad_scope")

    def test_an_unknown_filter_is_refused_rather_than_ignored(self):
        """A typo that silently widens an audit result set is how somebody
        concludes an event is not in the trail when it is."""
        with self.assertRaises(ServiceError) as ctx:
            audit_service.from_query(self.conn, {"actr": "admin.a"})
        self.assertEqual(ctx.exception.code, "unknown_filter")
        self.assertIn("actr", ctx.exception.message)

    def test_a_nonsense_limit_is_refused(self):
        for bad in ("nine", "0", "-1", str(audit_service.MAX_LIMIT + 1)):
            with self.assertRaises(ServiceError) as ctx:
                audit_service.search(self.conn, scope="all", limit=bad)
            self.assertEqual(ctx.exception.code, "bad_limit", bad)

    def test_the_count_and_the_page_agree_about_what_matches(self):
        """They are computed from one predicate for exactly this reason: a
        count from a second, separately written WHERE is a count of something
        else."""
        out = audit_service.search(self.conn, scope="all", actor="admin.a",
                                   limit=1000)
        self.assertEqual(out["total"], len(out["events"]))


# ── facets ───────────────────────────────────────────────────────────────────
class Facets(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = fresh()
        _event(self.conn, None, "admin.a", "policy.published", "prompt_policy",
               "PP-1")

    def test_the_pickers_come_from_the_data_not_from_a_list(self):
        """The screen used to hardcode the event types, and it had already
        gone stale -- `research.ran` and `evidence.extracted` were both
        missing, so neither could be filtered for."""
        _event(self.conn, self.case_id, "extractor", "evidence.extracted",
               "document", "DOC-1")
        out = audit_service.facets(self.conn, scope="all")
        spaces = {f["value"] for f in out["action_namespaces"]}
        self.assertIn("evidence", spaces)
        self.assertIn("policy", spaces)
        self.assertIn("extractor", {f["value"] for f in out["actors"]})

    def test_a_namespace_count_is_the_sum_of_its_actions(self):
        _event(self.conn, None, "admin.a", "policy.drafted", "prompt_policy",
               "PP-2")
        out = audit_service.facets(self.conn, scope="all")
        spaces = {f["value"]: f["count"] for f in out["action_namespaces"]}
        actions = {f["value"]: f["count"] for f in out["actions"]}
        self.assertEqual(
            spaces["policy"],
            sum(c for a, c in actions.items() if a.split(".")[0] == "policy"))

    def test_the_facets_are_scoped(self):
        case_only = audit_service.facets(self.conn, scope="case",
                                         case_id=self.case_id)
        self.assertNotIn("policy",
                         {f["value"] for f in case_only["action_namespaces"]})

    def test_an_empty_column_never_becomes_a_picker_option(self):
        _event(self.conn, self.case_id, "a", "bare.event")
        out = audit_service.facets(self.conn, scope="all")
        for key in ("actors", "actions", "entity_types"):
            self.assertNotIn("", {f["value"] for f in out[key]}, key)


# ── paging ───────────────────────────────────────────────────────────────────
class Paging(unittest.TestCase):
    def setUp(self):
        self.conn, self.case_id = fresh()
        # The table is append-only -- a DELETE is refused by a trigger, which
        # is exactly the property under test elsewhere. So the seeded events
        # stay and this class isolates its own 25 by their namespace.
        for i in range(25):
            _event(self.conn, self.case_id, "a", "paged.%02d" % i)

    def _walk(self, limit):
        seen, cursor = [], None
        while True:
            out = audit_service.search(self.conn, scope="case",
                                       case_id=self.case_id, action="paged",
                                       limit=limit, before_id=cursor)
            seen.extend(e["id"] for e in out["events"])
            cursor = out["next_before_id"]
            if cursor is None:
                return seen, out

    def test_walking_the_whole_trail_repeats_nothing_and_drops_nothing(self):
        seen, _ = self._walk(7)
        self.assertEqual(len(seen), 25)
        self.assertEqual(len(set(seen)), 25)
        self.assertEqual(seen, sorted(seen, reverse=True))

    def test_the_last_page_reports_no_cursor(self):
        _, last = self._walk(10)
        self.assertIsNone(last["next_before_id"])

    def test_a_page_that_exactly_empties_the_trail_still_ends(self):
        """The off-by-one: with 25 events and a limit of 25, a naive
        `len(page) == limit` check claims another page that does not exist."""
        out = audit_service.search(self.conn, scope="case",
                                   case_id=self.case_id, action="paged",
                                   limit=25)
        self.assertEqual(len(out["events"]), 25)
        self.assertIsNone(out["next_before_id"])

    def test_an_event_written_mid_walk_does_not_shift_the_pages(self):
        """Keyset, not OFFSET. The trail grows at the head, so a write between
        page one and page two would slide an OFFSET window and make a reader
        see one event twice and miss another."""
        page_one = audit_service.search(self.conn, scope="case",
                                        case_id=self.case_id, limit=10)
        _event(self.conn, self.case_id, "a", "written.mid.walk")
        page_two = audit_service.search(self.conn, scope="case",
                                        case_id=self.case_id, limit=10,
                                        before_id=page_one["next_before_id"])
        self.assertTrue(page_one["events"])
        ids = [e["id"] for e in page_one["events"]] \
            + [e["id"] for e in page_two["events"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertNotIn("written.mid.walk",
                         {e["action"] for e in page_two["events"]})

    def test_the_total_is_the_match_count_not_the_page_size(self):
        out = audit_service.search(self.conn, scope="case",
                                   case_id=self.case_id, action="paged",
                                   limit=5)
        self.assertEqual(out["returned"], 5)
        self.assertEqual(out["total"], 25)


# ── over HTTP ────────────────────────────────────────────────────────────────
class Http(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = os.path.join(ROOT, "var", "test_audit.db")
        os.makedirs(os.path.dirname(cls.db_path), exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        cls.case_id = seed(conn)
        seed_users(conn)
        repo.record_audit(conn, None, "admin.a", "policy.published",
                          "prompt_policy", "PP-1", at=NOW)
        conn.commit()
        conn.close()
        auth.reset_throttle()
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever,
                                      daemon=True)
        cls.thread.start()
        cls.analyst = ApiClient(cls.port, "analyst.a")
        cls.approver = ApiClient(cls.port, "head.b")
        cls.admin = ApiClient(cls.port, "admin.a")

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)

    def test_the_cross_case_trail_needs_admin(self):
        """Not because the methodology events are secret -- policy history,
        config history and eval runs each have their own read endpoint at
        analyst level -- but because the events that exist NOWHERE else are
        identity: who signed in, whose password changed."""
        for client in (self.analyst, self.approver):
            status, body = client.call("GET", "/api/audit")
            self.assertEqual(status, 403, client.username)
            self.assertEqual(body["error"]["code"], "forbidden")

    def test_an_admin_reads_the_caseless_events(self):
        status, body = self.admin.call("GET", "/api/audit?scope=system")
        self.assertEqual(status, 200, body)
        self.assertIn("policy.published",
                      {e["action"] for e in body["events"]})

    def test_the_per_case_trail_is_still_open_to_an_analyst(self):
        status, body = self.analyst.call(
            "GET", "/api/cases/%s/audit" % self.case_id)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["events"])

    def test_an_analyst_can_filter_their_own_case(self):
        status, body = self.analyst.call(
            "GET", "/api/cases/%s/audit/search?action=case" % self.case_id)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["scope"], "case")
        for event in body["events"]:
            self.assertEqual(event["case_id"], self.case_id)

    def test_the_case_route_cannot_be_widened_by_the_query_string(self):
        """The obvious way to turn a per-case endpoint into the admin one."""
        status, body = self.analyst.call(
            "GET", "/api/cases/%s/audit/search?scope=all" % self.case_id)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["scope"], "case")
        self.assertEqual(body["case_id"], self.case_id)
        self.assertNotIn("policy.published",
                         {e["action"] for e in body["events"]})

    def test_the_case_route_cannot_be_pointed_at_another_case(self):
        status, body = self.analyst.call(
            "GET",
            "/api/cases/%s/audit/search?case_id=CASE-OTHER" % self.case_id)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["case_id"], self.case_id)

    def test_an_unknown_filter_is_a_400_not_a_silent_widening(self):
        status, body = self.admin.call("GET", "/api/audit?actr=admin.a")
        self.assertEqual(status, 400, body)
        self.assertEqual(body["error"]["code"], "unknown_filter")

    def test_the_pickers_ride_along_with_the_page(self):
        """Rather than on a second endpoint: the screen needs the facets
        exactly when it needs a page, and a separate route with no caller is
        dead surface in an app whose whole point is what is reachable."""
        status, body = self.admin.call("GET", "/api/audit?scope=all")
        self.assertEqual(status, 200, body)
        self.assertIn("policy",
                      {f["value"] for f in body["facets"]["action_namespaces"]})

    def test_signing_in_is_itself_in_the_trail(self):
        """The whole loop: the login these tests performed wrote an event with
        no case id, and it is now readable."""
        status, body = self.admin.call(
            "GET", "/api/audit?scope=system&action=auth")
        self.assertEqual(status, 200, body)
        actors = {e["actor"] for e in body["events"]}
        self.assertIn("admin.a", actors)
        self.assertIn("analyst.a", actors)


if __name__ == "__main__":
    unittest.main()
