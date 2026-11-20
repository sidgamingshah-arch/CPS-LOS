"""The front end, from the server's side.

Three things are asserted here rather than left to a build step.

**The front end never computes a rating.** Scoring logic in a second place
would break the single-source guarantee the whole design rests on, so the
TypeScript source is checked for the shapes that logic would take. It is a
heuristic, not a proof -- but it fails loudly if someone starts multiplying
weights in the client.

**The design system has one implementation.** The handoff's own instruction is
that gradeColour, scoreColour and confColour are helpers and never hard-coded
per row. Eight screens colour the same grade; eight copies of the ramp is
eight chances for them to disagree about the same entity.

**An unbuilt front end must not look like a broken app.** A fresh clone has no
node_modules, so `/` falls back to the single-file build rather than 404ing.
"""
import os
import re
import threading
import unittest

from tests.helpers import ROOT, ApiClient, seed_users

import sys
sys.path.insert(0, os.path.join(ROOT, "fixtures"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from api import db, server                                      # noqa: E402
from seed_db import seed                                        # noqa: E402

FRONTEND = os.path.join(ROOT, "frontend", "src")
DIST = os.path.join(ROOT, "web", "dist")


def sources():
    out = {}
    for base, _dirs, files in os.walk(FRONTEND):
        for name in files:
            if name.endswith((".ts", ".tsx")):
                path = os.path.join(base, name)
                with open(path, encoding="utf-8") as handle:
                    out[os.path.relpath(path, FRONTEND)] = handle.read()
    return out


class TheClientDoesNotScore(unittest.TestCase):
    """Every rating on screen is the engine's answer, fetched."""

    def setUp(self):
        self.sources = sources()
        self.assertTrue(self.sources, "no TypeScript sources found")

    def test_no_source_multiplies_a_weight(self):
        r"""`[ \t]*` rather than `\s*`: allowing newlines matched a line break
        followed by a JSDoc continuation asterisk, which is a comment."""
        for name, text in self.sources.items():
            for pattern in (r"weight[ \t]*\*", r"\*[ \t]*weight",
                            r"score[ \t]*\*[ \t]*[A-Za-z0-9_(]",
                            r"[A-Za-z0-9_)][ \t]*\*[ \t]*score"):
                found = re.search(pattern, text)
                self.assertIsNone(
                    found,
                    "%s looks like it multiplies a weight or a score: %r"
                    % (name, found.group(0) if found else ""))

    def test_only_the_type_declaration_names_the_grade_thresholds(self):
        """Declaring the shape of what the server sends is not scoring.
        Comparing a score against the threshold would be -- that is step 5 of
        the engine -- so the field may appear in types.ts and nowhere else."""
        users = sorted(name for name, text in self.sources.items()
                       if "min_score" in text)
        self.assertEqual(users, ["types.ts"], users)

    def test_the_scale_is_only_ever_searched_by_the_server(self):
        """`payload.scale` may be rendered; it must not be searched for a
        grade. The server sends `grade_ordinal` with every grade precisely so
        the client never needs to -- see grade_position in
        api/portfolio_service.py."""
        for name, text in self.sources.items():
            self.assertIsNone(re.search(r"scale\s*\.\s*(find|filter|reduce)",
                                        text),
                              "%s searches the rating scale" % name)
            self.assertIsNone(re.search(r"\bscale\.findIndex", text),
                              "%s searches the rating scale" % name)

    def test_the_what_if_matrix_is_read_not_computed(self):
        """What the rating becomes under each band is the engine's own answer,
        precomputed per request. A client deriving it would be scoring, so the
        only thing any source may do with the matrix is INDEX it.

        Read from CODE, with comments stripped. This matched a comment that
        merely named `payload.whatif` while explaining where the matrix is
        rendered -- the same mistake as a test that asserts on the note
        describing a rule rather than on the rule.
        """
        code = {name: _strip_comments(text)
                for name, text in self.sources.items()}
        readers = sorted(name for name, text in code.items()
                         if "payload.whatif" in text)
        # The factor card only: the choice it offers is where "what would the
        # rating become" is asked, so it is where the answer is printed. It
        # used to be printed twice -- a table in the evidence panel and a
        # column on the band buttons -- and the copy cost the evidence its
        # room.
        self.assertEqual(readers, ["parts/FactorCard.tsx"], readers)
        for name in readers:
            text = code[name]
            for use in re.findall(r"payload\.whatif[^;\n]*", text):
                self.assertRegex(
                    use, r"payload\.whatif\[[a-zA-Z.]+\]",
                    "%s does something other than index the matrix: %r"
                    % (name, use))

    def test_the_colour_ramps_have_one_implementation(self):
        """The handoff: implement as helpers, do not hard-code per row."""
        for name, text in self.sources.items():
            if name == "tokens.ts":
                continue
            for literal in ("#8A7B2E", "#C2662B", "#B3261E", "#0B6A6A"):
                self.assertNotIn(
                    literal, text,
                    "%s hard-codes %s; the ramps live in tokens.ts"
                    % (name, literal))

    def test_the_letter_ramp_is_never_called_directly(self):
        """gradeTone handles a scale that is not lettered. Calling
        gradeColour straight would render all thirteen SME grades red."""
        for name, text in self.sources.items():
            if name == "tokens.ts":
                continue
            self.assertNotIn("gradeColour(", text, name)


class TheClientSendsCsrf(unittest.TestCase):
    def setUp(self):
        self.sources = sources()

    def test_one_place_knows_about_the_csrf_header(self):
        holders = sorted(name for name, text in self.sources.items()
                         if "X-CSRF-Token" in text)
        self.assertEqual(holders, ["api.ts"], holders)

    def test_no_component_calls_fetch_directly(self):
        """A component with its own fetch would be a second place that has to
        remember the CSRF header and the credentials mode."""
        callers = sorted(name for name, text in self.sources.items()
                         if re.search(r"\bfetch\(", text))
        self.assertEqual(callers, ["api.ts"], callers)

    def test_only_the_api_client_builds_a_download(self):
        makers = [name for name, text in self.sources.items()
                  if "createObjectURL" in text]
        self.assertEqual(makers, ["api.ts"], makers)

    def test_every_file_picker_reads_the_file_before_clearing_anything(self):
        """Clearing the input empties event.target.files. Doing it first lost
        the file silently and left the Check button disabled forever, which the
        unit tests could not see.

        The rule is ORDER, not absence. A multi-file picker legitimately
        resets the input at the END of its handler -- a browser will not fire
        `change` again for the same filename, so without the reset a file
        removed from the queue could never be re-added. So this finds BOTH
        positions inside the whole handler body and compares them.

        An earlier version of this test searched only the text AFTER the read,
        which meant a reset placed BEFORE the read was not in the searched
        span at all and the check silently passed -- it stopped catching the
        exact bug it exists for. Verified by reintroducing that bug.
        """
        for name in ("screens/Intake.tsx", "screens/Scorecard.tsx"):
            text = self.sources[name]
            # The handler is the function containing the file read. Found from
            # the read backwards to its `function` keyword, then forwards to
            # the first line that closes at function indentation.
            read = re.search(
                r"const (file|files|chosen) = [A-Za-z.]*\(?"
                r"e(vent)?\.target\.files", text)
            self.assertIsNotNone(read, "%s has no file picker" % name)
            # A picker handler comes in two shapes and both are in use here:
            # a named function (Intake) and an inline JSX arrow on the input
            # itself (Scorecard). So the window starts at whichever of the two
            # openers is NEAREST the read, and ends at the first thing that
            # closes either shape. Getting this wrong is not academic -- a
            # window that ran into a later function made this test fail on
            # correct code, because Scorecard legitimately resets the input in
            # publish().
            opened = max(text.rfind("function", 0, read.start()),
                         text.rfind("onChange", 0, read.start()))
            self.assertGreater(opened, 0, "%s: no enclosing handler" % name)
            ends = [i for i in (text.find("}} />", read.end()),
                                text.find("\n  }", read.end()),
                                text.find("\n  function", read.end()),
                                text.find("\n  async function", read.end()))
                    if i > 0]
            body = text[opened:min(ends) if ends else len(text)]

            # The read's position comes from the REGEX MATCH, not from
            # searching the text again: `pick()` explains this very rule in a
            # comment that contains the words "event.target.files", so a
            # second search matched the prose and put the read before the
            # reset no matter where the code actually was.
            read_at = read.start() - opened
            reset_at = body.find("picker.current")
            if reset_at >= 0:
                self.assertLess(
                    read_at, reset_at,
                    "%s resets the file input BEFORE reading it, which "
                    "empties event.target.files and loses the file silently"
                    % name)


class TheRoutesAreReal(unittest.TestCase):
    """The handoff's reason, kept in view: an evidence citation that cannot be
    pasted into an email loses most of its value."""

    def setUp(self):
        self.sources = sources()

    def test_the_url_is_the_source_of_truth_for_the_screen(self):
        app = self.sources["App.tsx"]
        self.assertIn("popstate", app)
        self.assertIn("current()", app)
        # No tab state: a `setTab` would mean the URL and the screen could
        # disagree, and a pasted link would land on the wrong one.
        self.assertNotIn("setTab(", app)

    def test_the_selected_factor_is_in_the_url(self):
        app = self.sources["App.tsx"]
        self.assertIn("factor:", app)
        route = self.sources["route.ts"]
        self.assertIn('q.get("factor")', route)

    def test_the_server_serves_the_shell_for_every_client_route(self):
        """A route the client can produce but the server will not serve is a
        404 on a pasted link."""
        route = self.sources["route.ts"]
        emitted = set(re.findall(r'return "(/[a-z-]+)"', route))
        emitted |= {"/" + m for m in
                    re.findall(r'return `/([a-z-]+)/', route)}
        with open(os.path.join(ROOT, "api", "server.py"),
                  encoding="utf-8") as handle:
            served = set(re.findall(r'"(/[a-z-]+)"',
                                    re.search(r"APP_ROUTES = \((.*?)\)",
                                              handle.read(), re.S).group(1)))
        self.assertTrue(emitted, "no routes found in route.ts")
        self.assertEqual(emitted - served, set(),
                         "client routes the server will not serve")


class TheIntakeScreen(unittest.TestCase):
    def setUp(self):
        self.sources = sources()

    def test_page_numbers_are_never_renumbered_after_a_blank_page(self):
        """A page number is a citation coordinate. Re-indexing after dropping
        a blank page would move every quote on every page after it, and the
        browser and the server would disagree about where a quote is."""
        text = self.sources["screens/Intake.tsx"]
        split = text.index("function splitPages")
        body = text[split:text.index("}", text.index("filter", split))]
        self.assertLess(body.index("page_no: index + 1"), body.index("filter"))

    def test_the_screen_states_why_the_date_is_not_todays(self):
        # Matched on the claim, not on where the line happens to wrap. This
        # asserted an exact "never read from\n                the clock" --
        # sixteen spaces of indentation -- so reflowing the sentence broke it
        # while the screen still said the same thing.
        text = _flat(self.sources["screens/Intake.tsx"])
        self.assertIn("never read from the clock", text)
        self.assertIn("lookback", text)

    def test_the_upload_says_a_scan_is_refused(self):
        """The one limitation a person has to know BEFORE picking a file, so it
        is checked here rather than left to the failure.

        Matched case-insensitively and on the claim rather than the wording:
        the prose around it was cut down deliberately (it was five paragraphs
        above the queue) and a guard that pins the wording would make every
        such edit look like a regression."""
        text = _flat(self.sources["screens/Intake.tsx"]).lower()
        self.assertIn("no ocr", text)
        self.assertIn("scan", text)

    def test_the_upload_limits_come_from_the_server(self):
        """The fuller explanation -- text layers, the old binary Office
        formats, table structure -- is the server's own list, rendered rather
        than restated, so the screen cannot promise something the extractor
        refuses. It moved into a disclosure; it did not go away."""
        text = self.sources["screens/Intake.tsx"]
        self.assertIn("not_available", text)
        self.assertIn("formats.formats", text)
        self.assertIn("refused", text)


def _is_inside(source: str, container: str, needle: str) -> bool:
    """Whether `needle` sits inside the <div> whose opening tag contains
    `container`, by balancing div tags.

    Order in the file is not nesting, which is the trap. A first attempt
    checked that the case-level panels appeared before the working column's
    style, and that passes whether they are inside the left pane or merely
    between the two panes -- proved by moving them out, which the check did
    not notice. With the document locked to the viewport, "between the panes"
    means invisible, so the difference is the whole point.
    """
    at = source.index(container)
    at = source.index(">", source.index("}}", at)) + 1
    depth, i, end = 1, at, source.index(needle, at)
    while i < end:
        if source.startswith("<div", i):
            close = source.index(">", i)
            if source[close - 1] != "/":
                depth += 1
            i = close + 1
        elif source.startswith("</div>", i):
            depth -= 1
            if depth == 0:
                return False
            i += 6
        else:
            i += 1
    return depth > 0


def _strip_comments(source: str) -> str:
    """Source with `//` and `/* */` comments removed.

    A structural assertion is about the code. Reading prose as code is how a
    test comes to pass because somebody wrote the right sentence, or fail
    because somebody explained the right thing.
    """
    source = re.sub(r"/\*.*?\*/", " ", source, flags=re.S)
    return re.sub(r"(?<![:\w])//[^\n]*", " ", source)


def _flat(source: str) -> str:
    """Source with runs of whitespace collapsed, so a prose assertion is about
    the words and not about where JSX happened to wrap them."""
    return re.sub(r"\s+", " ", source)


class NothingIsInvented(unittest.TestCase):
    """The design's sample data has an outlook on every grade and a Gini on
    every scorecard. This system has neither. A screen that showed a
    fabricated one would be worse than one that shows a gap, so every
    cross-case endpoint carries a `not_available` list and every screen that
    reads one renders it."""

    def setUp(self):
        self.sources = sources()

    def test_every_screen_with_gaps_renders_them(self):
        for name in ("screens/Portfolio.tsx", "screens/Peers.tsx",
                     "screens/Admin.tsx"):
            self.assertIn("not_available", self.sources[name], name)
            self.assertIn("<Gaps", self.sources[name], name)

    def test_no_screen_invents_an_outlook(self):
        """Outlook is a rating opinion this engine does not produce."""
        for name, text in self.sources.items():
            for invented in ("Stable outlook", "Positive outlook",
                             "Negative outlook"):
                self.assertNotIn(invented, text, name)

    def test_no_screen_invents_a_discriminatory_power_statistic(self):
        """Gini, KS and PSI need realised defaults. There is no outcome table
        here, so there is no honest number to show."""
        for name, text in self.sources.items():
            if name == "screens/Admin.tsx":
                continue            # names them to say they are unavailable
            for invented in ("Gini", "KS statistic", "PSI"):
                self.assertNotIn(invented, text, name)

    def test_the_admin_screen_only_names_them_to_refuse_them(self):
        governance = os.path.join(ROOT, "api", "portfolio_service.py")
        with open(governance, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("is computable", text)
        self.assertIn("realised defaults", text)


class NothingIsUnreachable(unittest.TestCase):
    """The regression this catches, having happened once: rebuilding the UI to
    a new design deleted the components that called eight working
    capabilities, and nothing failed -- the endpoints were still there, the
    tests still passed, and the override, the coherence checks, the financial
    corrections, the evidence pack and the web research had simply become
    unreachable from the app.

    So: every client method must have a caller, and every mutating endpoint
    must have a client method."""

    def setUp(self):
        self.sources = sources()
        with open(os.path.join(FRONTEND, "api.ts"), encoding="utf-8") as h:
            self.client = h.read()
        with open(os.path.join(ROOT, "api", "server.py"),
                  encoding="utf-8") as h:
            self.server = h.read()

    # Endpoints with no UI, deliberately. Named individually so adding one is
    # a decision somebody writes down rather than an omission.
    NO_UI = {
        # Admin user management is a different product surface from the
        # analyst workbench this design covers.
        "/api/users", "/api/users/{user_id}/active",
        "/api/users/{user_id}/password",
        # Liveness, for a load balancer.
        "/api/health",
        # Called server-to-server by CPS's risk-service (embedded mode only);
        # this front end never sends it.
        "/api/cps/answers",
        # The eval harness's authoring calls. The Evals screen READS runs and
        # reports; freezing a set and setting a gate are done by script,
        # because a labelled set is assembled from past decisions rather than
        # typed in.
        "/api/evals/sets/{set_id}/freeze", "/api/evals/sets/{set_id}/members",
        "/api/evals/sets/{set_id}/gate", "/api/evals/sets",
        "/api/evals/sets/{set_id}", "/api/evals/sets/{set_id}/runs",
        # Read by the Policy screen through its own helpers.
        "/api/models/{model_code}/policy/templates",
        "/api/prompt-templates/{template_id}",
        # An index the explanation screen does not need: the payload already
        # carries `explanations`.
        "/api/cases/{case_id}/explanations",
        "/api/cases/{case_id}/explanation/{rating_id}",
        # The plain per-case trail. The Audit screen uses the filtered, paged
        # sibling (`/audit/search`) for everything it shows, so this one has
        # no UI caller -- kept because it is the simple, stable read an
        # operator or a script wants, and because removing it would break a
        # published endpoint to save nothing.
        "/api/cases/{case_id}/audit",
        # Superseded decision history; the payload carries the current one.
        "/api/cases/{case_id}/decisions",
        "/api/cases/{case_id}/ratings", "/api/cases/{case_id}/research",
        "/api/cases/{case_id}/policy",
        "/api/models/{model_code}/config/{config_id}/upload",
        "/api/models/{model_code}/config/workbook",
        "/api/models/{model_code}/config/history",
        "/api/models/{model_code}/policy/history",
        "/api/models/{model_code}/policy/drafts/{draft_id}/diff",
        "/api/models/{model_code}/config/drafts/{draft_id}/diff",
        "/api/evals/runs/{run_id}",
    }

    def test_every_client_method_has_a_caller(self):
        """The substring trap, found while adding `auditSearch`: a plain
        `"api.audit" in called` is satisfied by `api.auditSearch(`, so the
        moment one method's name is a prefix of another's the shorter one
        becomes permanently unorphanable. Matched on a word boundary
        instead."""
        import re
        methods = set(re.findall(r"^  ([a-zA-Z]+):", self.client, re.M))
        methods -= {"method", "path"}            # request()'s own parameters
        called = "\n".join(text for name, text in self.sources.items()
                            if name != "api.ts")
        orphans = sorted(
            m for m in methods
            if not re.search(r"\bapi\.%s\b" % re.escape(m), called))
        self.assertEqual(orphans, [],
                         "these capabilities exist and no screen reaches "
                         "them: %s" % orphans)

    def test_every_mutating_endpoint_has_a_client_method(self):
        """A POST or PUT nothing can send is a feature with no way in."""
        import re
        routes = set(re.findall(
            r'@route\("(?:POST|PUT)", "(/api/[^"]+)"', self.server))
        missing = []
        for route in sorted(routes - self.NO_UI):
            literal = route.split("{")[0].rstrip("/")
            if literal not in self.client:
                missing.append(route)
        self.assertEqual(missing, [], missing)

    def test_the_no_ui_list_names_only_real_routes(self):
        """A stale exemption would hide a route that has since appeared."""
        import re
        routes = set(re.findall(r'@route\("[A-Z]+", "(/api/[^"]+)"',
                                self.server))
        self.assertEqual(sorted(self.NO_UI - routes), [],
                         "the exemption list names routes that no longer "
                         "exist")

    def test_every_decision_the_server_accepts_can_be_made_from_the_card(self):
        """Asked for explicitly, and the thing the rebuild dropped first --
        and stated against the SERVER's own list rather than a copy of it, so
        a fifth decision added there and given no way in fails here instead of
        becoming a capability nobody can reach."""
        with open(os.path.join(ROOT, "api", "service.py"),
                  encoding="utf-8") as handle:
            declared = re.search(r"^DECISIONS = \{([^}]*)\}", handle.read(),
                                 re.M)
        self.assertIsNotNone(declared, "the server no longer declares its "
                                       "decisions in one place")
        decisions = set(re.findall(r'"([a-z_]+)"', declared.group(1)))
        self.assertEqual(decisions, {"accept", "modify", "not_applicable",
                                     "request_info"},
                         "the server's decisions changed; the card needs to "
                         "say what it does about the new one")
        card = _strip_comments(self.sources["parts/FactorCard.tsx"])
        for decision in sorted(decisions):
            self.assertIn('"%s"' % decision, card,
                          "the factor card has no way to record %r" % decision)
        app = self.sources["App.tsx"]
        self.assertIn("api.decide(", app)
        self.assertIn("api.requestOverride(", app)
        self.assertIn("api.approveOverride(", app)

    def test_the_override_panel_states_the_four_eyes_rule(self):
        override = self.sources["parts/Override.tsx"]
        self.assertIn("you cannot", override.lower())
        self.assertIn("four-eyes", override)

    def test_a_human_still_cannot_answer_first(self):
        """The stance the decision must not quietly undo: a model-scored
        factor nobody has asked the model about has nothing to override, and
        an answer keyed in first would sit in the scorecard looking like a
        model answer somebody reviewed.

        The RULE is executed, not read -- `canChoose` and `primaryOf` run under
        Node in frontend/tests/factorModel.test.mjs, including that the footer
        never asks for a band the card would not offer. What is pinned here is
        that the card goes THROUGH it: the picker is gated on `canChoose`, so
        there is no second, forgotten way to open it, and the only thing an
        unassessed factor offers is to be run.
        """
        card = _strip_comments(self.sources["parts/FactorCard.tsx"])
        self.assertRegex(card, r"const canChange\s*=[^;]*canChoose\(mode\)")
        self.assertRegex(card, r"const picking\s*=\s*canChange\s*&&",
                         "the picker can open without going through "
                         "canChange, so it can be offered where the server "
                         "would refuse it")
        self.assertIn('data-action="run"', card,
                      "an unassessed factor has nothing to offer but a run, "
                      "and the card no longer offers that")


class EveryClassNameIsDefined(unittest.TestCase):
    """The rebuild's second unreachability bug, and the one nothing caught.

    Deleting `app.css` and `tokens.css` left three components -- Login, Policy
    and Evals -- still asking for class names that no longer existed anywhere.
    Nothing failed: TypeScript does not know what a stylesheet defines, the
    build succeeded, every test passed, and the screens rendered as bare
    browser defaults inside the new shell. The sign-in screen was raw inputs
    on a white page.

    It is the same shape as an orphaned client method -- a caller whose callee
    was deleted -- so it gets the same kind of guard.

    A className is only checked when it is a literal. A computed one
    (`"pill " + status`) is not, and cannot be: its value is not in the source.
    """
    IGNORE = frozenset({
        # Structural hooks, not styling: `.mermaid` and friends do not appear
        # here, but if one ever does it belongs in this list with a reason.
    })

    # A comparison or a string method takes a VALUE, not a class list:
    # `severity === "critical"` inside a className expression is not asking
    # for a `.critical` rule. Stripped before the literals are read, so the
    # test does not need an ignore list for them.
    COMPARISON = re.compile(
        r'(?:[=!]==?|\.(?:startsWith|endsWith|includes|indexOf)\s*\()\s*"[^"]*"')
    CLASSNAME = re.compile(r'className=(?:"([^"]*)"|\{((?:[^{}]|\{[^{}]*\})*)\})')
    WORD = re.compile(r"[A-Za-z][A-Za-z0-9_-]*$")

    def setUp(self):
        self.sources = sources()
        with open(os.path.join(FRONTEND, "theme.css"), encoding="utf-8") as fh:
            self.css = fh.read()

    def used(self):
        """Every literal class name in the source, with where it came from."""
        out = {}
        for name, text in sorted(self.sources.items()):
            for match in self.CLASSNAME.finditer(text):
                if match.group(1) is not None:
                    literals = [match.group(1)]
                else:
                    literals = re.findall(
                        r'"([^"]*)"',
                        self.COMPARISON.sub("", match.group(2) or ""))
                for literal in literals:
                    for token in literal.split():
                        if self.WORD.match(token):
                            out.setdefault(token, set()).add(name)
        return out

    def test_the_probe_finds_the_classes_that_are_there(self):
        """Guards the test itself: a regex that matched nothing would pass."""
        used = self.used()
        self.assertGreater(len(used), 60, "the className probe stopped working")
        for expected in ("panel", "btn", "mono", "signin", "side-row"):
            self.assertIn(expected, used, expected)

    def test_every_class_name_used_has_a_rule(self):
        defined = set(re.findall(r"\.([A-Za-z][A-Za-z0-9_-]*)", self.css))
        orphans = {name: sorted(files)
                   for name, files in sorted(self.used().items())
                   if name not in defined and name not in self.IGNORE}
        self.assertEqual(
            orphans, {},
            "class names no stylesheet defines -- these render as bare "
            "browser defaults and nothing else fails: %s" % orphans)

    def test_the_deleted_stylesheets_are_not_referenced(self):
        """`app.css` and `tokens.css` went with the rebuild."""
        for name, text in self.sources.items():
            for gone in ("app.css", "tokens.css"):
                self.assertNotIn(gone, text, "%s imports %s" % (name, gone))

    def test_the_sign_in_screen_is_styled(self):
        """It was raw browser defaults: bare inputs, no card, no centring."""
        login = self.sources["components/Login.tsx"]
        # Asked of the class names in use, not of the file: the component's own
        # docstring names the dead classes to explain what went wrong, and a
        # substring search over the source would match the explanation.
        classes = {name for name, files in self.used().items()
                   if "components/Login.tsx" in files}
        for gone in ("loginwrap", "logincard", "loginerr"):
            self.assertNotIn(gone, classes,
                             "%s was defined in the deleted stylesheets" % gone)
        self.assertIn("signin", classes)
        self.assertIn("btn cta", login, "the submit button is unstyled")
        self.assertIn(".signin", self.css)


class TheBuildIsServed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.db_path = os.path.join(ROOT, "var", "test_frontend.db")
        os.makedirs(os.path.dirname(cls.db_path), exist_ok=True)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(cls.db_path + suffix):
                os.remove(cls.db_path + suffix)
        conn = db.open_db(cls.db_path)
        seed(conn)
        seed_users(conn)
        conn.close()
        cls.httpd = server.make_server("127.0.0.1", 0, cls.db_path)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_the_bundle_is_committed(self):
        """Committed deliberately: the README promises no dependencies to
        install, and a fresh clone with no npm would otherwise never see the
        front end this project actually ships."""
        self.assertTrue(os.path.isfile(os.path.join(DIST, "index.html")),
                        "web/dist/index.html is missing -- run npm run build")

    def test_the_root_serves_the_react_build_when_present(self):
        client = ApiClient(self.port, username=None)
        status, body = client.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("/dist/assets/", body["raw"])

    def test_the_bundle_assets_are_served(self):
        with open(os.path.join(DIST, "index.html"), encoding="utf-8") as handle:
            html = handle.read()
        assets = re.findall(r'"(/dist/assets/[^"]+)"', html)
        self.assertTrue(assets, "no hashed assets referenced")
        client = ApiClient(self.port, username=None)
        for asset in assets:
            status, _ = client.call("GET", asset)
            self.assertEqual(status, 200, asset)

    def test_the_bundle_is_public_but_the_api_is_not(self):
        """The page has to load before anyone can sign in; the data does not."""
        client = ApiClient(self.port, username=None)
        self.assertEqual(client.call("GET", "/")[0], 200)
        self.assertEqual(client.call("GET", "/api/cases")[0], 401)

    def bundle_text(self) -> str:
        names = [n for n in os.listdir(os.path.join(DIST, "assets"))
                 if n.endswith(".js")]
        self.assertTrue(names, "no bundle in web/dist/assets")
        out = []
        for name in names:
            with open(os.path.join(DIST, "assets", name),
                      encoding="utf-8") as handle:
                out.append(handle.read())
        return "\n".join(out)

    def test_every_screen_is_in_the_bundle(self):
        """The committed bundle is what a fresh clone serves, so a screen that
        exists only in the source would be invisible."""
        text = self.bundle_text()
        for marker, screen in (
            ("Needs analyst attention", "portfolio"),
            ("Factor breakdown", "result"),
            ("never read from", "intake"),
            ("Factor position vs peer set", "peers"),
            ("Scoring bands", "scorecard"),
            ("append-only, enforced by database triggers", "audit"),
            ("Scorecard versions", "admin"),
            ("Score history", "entity"),
        ):
            self.assertIn(marker, text,
                          "the built bundle predates the %s screen -- run "
                          "`npm run build` in frontend/" % screen)

    def test_the_bundle_carries_the_gap_renderer_and_its_copy(self):
        """The gaps are the point: a shipped bundle that had dropped them
        would show plausible blanks instead of named absences. Most gap TEXT
        is generated server-side and travels in `not_available`; what has to
        be in the bundle is the renderer and the client-side copy."""
        text = self.bundle_text()
        self.assertIn("Outlook is a rating opinion", text)
        self.assertIn("Not measured", text)
        self.assertIn("not a rendered PDF page", text.replace("\u2014", "-")
                      .replace("Not a rendered", "not a rendered"))

    def test_the_single_file_build_is_still_reachable_at_its_own_path(self):
        """It still works and still renders a real case. What it is no longer
        is a stand-in for this app: it carries the previous tabbed interface,
        so it is reachable deliberately and never substituted."""
        client = ApiClient(self.port, username=None)
        status, body = client.call("GET", "/index.html")
        self.assertEqual(status, 200)
        self.assertIn("__CASE_DATA__", body["raw"])

    def test_a_missing_bundle_says_so_instead_of_serving_the_old_ui(self):
        """The failure this prevents: somebody deletes web/dist, opens the
        app, and is handed a different application that looks plausible."""
        from api import server as srv
        page = srv.NO_BUNDLE.decode("utf-8")
        self.assertIn("not built", page)
        self.assertIn("npm run build", page)
        self.assertIn("previous", page)
        self.assertIn("/index.html", page)
        # And the handler reaches for it rather than for the old build.
        with open(os.path.join(ROOT, "api", "server.py"),
                  encoding="utf-8") as handle:
            source = handle.read()
        body = source[source.index("def _serve_static"):]
        body = body[:body.index("def _send_json")]
        self.assertIn("NO_BUNDLE", body)
        self.assertNotIn('else "/index.html"', body)

    def test_traversal_out_of_dist_is_still_refused(self):
        client = ApiClient(self.port, username=None)
        for path in ("/dist/../../api/db.py", "/dist/..%2f..%2fapi%2fdb.py"):
            status, _ = client.call("GET", path)
            self.assertIn(status, (403, 404), path)


if __name__ == "__main__":
    unittest.main()


class ReadingAndDecidingAreOneColumn(unittest.TestCase):
    """The assessment screen made you scroll to the bottom to act -- and when
    that was fixed, the right-hand side was still two panels.

    MEASURED IN A REAL BROWSER before the first fix, at 1440x900 on an SME case
    scored across all 69 factors: the page was 9,076px tall and the decision
    editor was rendered BELOW the whole grid, so clicking the FIRST factor put
    its editor at y=4,814 -- 4,314px, or 4.8 screens, between choosing a
    factor and being able to act on it.

    Moving the editor beside the evidence fixed the distance and left the
    task: an Evidence panel and an Override panel, each a fixed percentage of
    the column, each scrolling on its own, with the quote the answer rests on
    in a thumbnail nobody could read, no way to AGREE with the model, and
    every band button committing the moment it was clicked. It is one card
    now (parts/FactorCard.tsx): a header that says where you are, a body that
    is the thing being judged, and a footer that is the thing to do about it.

    These are structural assertions about the properties that fix it, not
    pixel ones -- a browser measurement cannot run in this suite. The things
    pinned are the ones whose loss would put the decision back out of reach:
    the card lives in the screen, its two ends do not scroll, and nothing is
    recorded by choosing.
    """

    def setUp(self):
        self.src = sources()
        self.result = self.src["screens/Result.tsx"]
        self.app = self.src["App.tsx"]
        self.card = _strip_comments(self.src["parts/FactorCard.tsx"])
        with open(os.path.join(FRONTEND, "theme.css"), encoding="utf-8") as fh:
            self.css = fh.read()

    def rule(self, selector):
        """The declarations of the first rule for exactly `selector`."""
        match = re.search(r"(?:^|\n)%s\s*\{([^}]*)\}" % re.escape(selector),
                          self.css)
        self.assertIsNotNone(match, "no rule for %s" % selector)
        return match.group(1)

    def test_the_card_belongs_to_the_result_screen(self):
        """It is rendered by the screen, in the working column. A card App
        rendered after the screen would be below the whole factor list again,
        which is the original defect."""
        users = sorted(name for name, text in self.src.items()
                       if "<FactorCard" in text)
        self.assertEqual(users, ["screens/Result.tsx"], users)
        self.assertIn("actions={", self.app,
                      "App no longer hands the screen the things a decision "
                      "does, so the card cannot decide anything")
        self.assertNotIn("OverridePanel", "".join(self.src.values()),
                         "the retired per-factor panel is back")

    def test_the_working_column_gives_the_card_a_height(self):
        flat = _flat(self.result)
        self.assertIn('height: "100%", minHeight: 0', flat,
                      "the working column no longer fills its cell, so the "
                      "card either overflows the lock or collapses")
        self.assertIn('overflowY: "auto"', flat,
                      "the case pane on the left no longer scrolls")

    def test_only_the_middle_of_the_card_scrolls(self):
        """THE PROPERTY, in the stylesheet. The header says where you are and
        the footer is what you do; if either scrolls away, a long rationale
        puts the Accept button below the fold -- which is exactly how a button
        ended up at y=728 on a 720px screen once. A column, a flexible middle
        that can shrink below its content, and two ends that cannot shrink."""
        card = self.rule(".fc")
        self.assertIn("flex-direction: column", card)
        self.assertIn("min-height: 0", card)
        body = self.rule(".fc-body")
        self.assertIn("flex: 1", body)
        self.assertIn("min-height: 0", body,
                      "without this a flex child cannot shrink below its "
                      "content and the footer is pushed out of the card")
        self.assertIn("overflow-y: auto", body)
        for end in (".fc-head", ".fc-foot"):
            self.assertIn("flex: none", self.rule(end),
                          "%s can be squeezed or scrolled away" % end)
            self.assertNotIn("overflow", self.rule(end))

    def test_the_what_if_is_shown_once_and_on_the_choice(self):
        """Both panels used to print the same `payload.whatif` entry -- the
        engine's grade under each band. It was 236px, the tallest block in the
        evidence panel, and the copy that cost the evidence its room. What the
        rating becomes is a question asked while choosing, so it is answered
        on the choice and nowhere else."""
        for name, text in self.src.items():
            self.assertNotIn("If this factor were banded", text, name)
        self.assertEqual(self.card.count("whatIf[o.code]"), 1)

    def test_choosing_a_band_records_nothing(self):
        """The old band buttons committed on click, carrying whatever was in
        the reason box at that instant, so a reason typed after picking was
        silently lost and a misclick was a decision on the audit trail.

        Now there are exactly two ways a decision leaves the card -- Accept and
        Record -- and every radio only changes what is PENDING."""
        self.assertEqual(self.card.count("actions.decide("), 1,
                         "more than one place records a decision")
        self.assertEqual(len(re.findall(r"\bvoid submit\(", self.card)), 2,
                         "a decision is recorded from somewhere other than "
                         "accept() and record()")
        handlers = re.findall(r"type=\"radio\"[^>]*?onChange=\{\(\) => (\w+)\(",
                              self.card, re.S)
        self.assertGreaterEqual(len(handlers), 3)
        self.assertEqual(set(handlers), {"setPick"},
                         "choosing a band does something other than choose: "
                         "%s" % handlers)

    def test_the_reason_comes_before_the_button_that_records_it(self):
        flat = _flat(self.card)
        self.assertLess(flat.index('className="fc-reason"'),
                        flat.index('data-action="record"'),
                        "the reason field sits below the button that "
                        "consumes it")

    def test_a_factor_can_be_found_without_scrolling_the_list(self):
        """Sixty-nine rows over ten pillars is around 3,600px of list, and the
        only route to a named factor was the scroll bar."""
        flat = _flat(_strip_comments(self.result))
        # The MECHANISM, not the button captions. This pinned the caption
        # "needs attention" and broke when it was shortened to fit the row on
        # one line -- a test about wording dressed up as a test about
        # behaviour, which is the mistake this suite keeps having to unlearn.
        self.assertIn("Filter factors by name or code", flat,
                      "there is no way to search the factor list")
        self.assertIn("setQuery", flat)
        for key in ('"undecided"', '"review"', '"unanswered"', '"flagged"'):
            self.assertIn(key, flat, "the %s quick filter is gone" % key)
        self.assertIn("setOnly", flat)

    def test_the_list_follows_the_selection(self):
        """Stepping through the queue from the card changes the selection from
        the OTHER column. A list that does not follow lets the highlighted row
        walk off the bottom of its own pane, and the two halves of the screen
        stop agreeing about where you are."""
        flat = _flat(_strip_comments(self.result))
        self.assertRegex(flat, r"scrollTop \+=")
        self.assertIn("[current?.code]", flat)

    def test_needs_attention_excludes_the_blanket_policy_reason(self):
        """A review reason every factor carries is not a filter. The model
        sets `human_review_required` on all of them, so filtering on any
        review reason matched 69 of 69 -- measured in the browser, which is
        how it was caught."""
        flat = _flat(self.result)
        self.assertIn('startsWith("policy:")', flat,
                      "the attention filter counts the blanket policy reason "
                      "again, so it matches every factor and narrows nothing")


class TheAssessmentScreenOwnsTheViewport(unittest.TestCase):
    """The page does not scroll. The factor list scrolls inside its pane.

    MEASURED, at 1440x900 on a 69-factor case: the document is 900px against a
    900px viewport, `window.scrollTo(0, 5000)` leaves `scrollY` at 0, the left
    pane holds 8,753px of content in 714px and scrolls, and the working column
    does not move while it does (its top stays at 162px). Before this the
    document was 8,866px and everything below the fold was reached by moving
    the page, which is what dragged the working column out of view.

    THE THING THAT MAKES THIS A DESIGN RATHER THAN A CSS TRICK: with the
    document locked to the viewport there is no "below the screen" any more,
    so every case-level panel had to be given a home INSIDE a pane. Blockers,
    the grade override and the readiness gaps are in the left one. A panel
    left outside would not look broken -- it would simply be unreachable.
    """

    def setUp(self):
        self.src = sources()
        self.result = _strip_comments(self.src["screens/Result.tsx"])
        self.app = _strip_comments(self.src["App.tsx"])
        with open(os.path.join(FRONTEND, "theme.css"), encoding="utf-8") as fh:
            self.css = fh.read()

    def test_the_lock_is_opt_in_and_only_this_screen_asks(self):
        """Every other screen is a document that legitimately scrolls.
        Making them all panes would be a redesign nobody asked for."""
        self.assertIn(".app.locked", self.css)
        self.assertIn(".content.locked", self.css)
        self.assertIn('route.screen === "result"', self.app,
                      "the viewport lock is no longer tied to the assessment "
                      "screen, so some other screen is a pane by accident")

    def test_the_lock_pins_the_document_to_the_viewport(self):
        rule = self.css.split(".app.locked", 1)[1].split("}", 1)[0]
        self.assertIn("height: 100vh", rule)
        self.assertIn("overflow: hidden", rule)

    def test_the_content_row_is_flexible_not_a_subtracted_constant(self):
        """The header is sticky and wraps at narrow widths, so its height is
        not a constant to subtract. `flex: 1` over `min-height: 0` takes
        exactly what it leaves, whatever that is."""
        rule = self.css.split(".content.locked", 1)[1].split("}", 1)[0]
        self.assertIn("flex: 1", rule)
        self.assertIn("min-height: 0", rule)
        self.assertNotIn("calc(100vh", rule,
                         "the content row subtracts a guessed header height "
                         "again, which is wrong the moment the header wraps")

    def test_the_left_column_is_the_scroll_pane(self):
        flat = _flat(self.result)
        self.assertIn("minHeight: 0, overflowY: \"auto\"", flat.replace("  ", " "),
                      "the left column no longer scrolls on its own")

    def test_the_working_column_is_no_longer_stuck_to_the_page(self):
        """`position: sticky` with a viewport-height calc is what a pinned
        column needs while the DOCUMENT scrolls past it. The document does not
        scroll any more, so the column is a pane that fills its cell -- and
        the calc, which was only correct once stuck, goes with it."""
        flat = _flat(self.result)
        self.assertNotIn('position: "sticky", top: 96', flat)
        self.assertNotIn('calc(100vh - 112px)', flat)

    def test_every_case_level_panel_has_a_home_inside_a_pane(self):
        """With no "below the screen" left, a panel outside the panes is not
        ugly -- it is unreachable."""
        # NESTING, not order. See _is_inside: a check on position in the
        # file passes whether these are in the pane or merely between the
        # panes, and between the panes means invisible here.
        for marker, what in (("Blockers", "the blockers panel"),
                             ("{extras}", "the case-level panels App passes "
                                          "down")):
            self.assertTrue(
                _is_inside(self.result, 'paddingRight: 4', marker),
                "%s renders outside the left scroll pane, and with the "
                "document locked to the viewport there is nothing below the "
                "screen to scroll to" % what)
        self.assertIn("extras={", self.app,
                      "App no longer hands the case-level panels to the "
                      "screen, so they render nowhere or below the lock")
        for name in ("GradeOverride", "Gaps"):
            self.assertIn(name, self.app.split("extras={", 1)[1],
                          "%s is not inside the extras it needs to be in"
                          % name)

    def test_filtering_takes_the_pane_back_to_the_top(self):
        """FOUND BY SCREENSHOTTING IT. Filter a list you have scrolled into
        and the matches are above the viewport, while what you are looking at
        is whatever now occupies that scroll offset -- on a 69-factor case,
        the readiness gaps at the bottom of the pane. The list got shorter;
        the scroll position did not.
        """
        flat = _flat(self.result)
        self.assertIn("scrollTop = 0", flat,
                      "filtering leaves the pane where it was, so the "
                      "matches can be off screen")
        effect = flat.split("scrollTop = 0", 1)[1][:60]
        self.assertIn("[query, only]", effect,
                      "the reset does not run when the filter changes")

    def test_the_filter_stays_put_while_the_list_moves(self):
        """Having to scroll back up to narrow a list is the same complaint one
        level down. Measured: the filter row moves 435 -> 172 as the pane
        scrolls 2,000px, and leaves only once the factor panel itself has
        scrolled past, which is correct."""
        flat = _flat(self.result)
        head = flat.split("Filter factors by name or code", 1)[0]
        self.assertIn('position: "sticky", top: 0', head,
                      "the filter scrolls away with the list")
