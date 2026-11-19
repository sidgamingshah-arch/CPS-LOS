"""requirements.txt is empty, and this is why it can stay empty.

A comment saying "no third-party dependencies" is a wish. This walks every
`.py` file in the repository and fails on any import that is neither standard
library nor first-party, so the claim in requirements.txt is checked on every
run rather than believed.

WHY IT MATTERS HERE and not merely as tidiness: a rating has to be
reproducible years after it was published -- that is what the frozen config,
the stored prompt, the verbatim quote and the stored arithmetic are all for. A
dependency tree is the one part of that promise nobody controls. A transitive
minor release changes a float, a package is yanked, a wheel stops building for
the platform the auditor has.

tests/test_boundary.py already forbids imports inside `rating_engine`, but its
list is about PURITY -- no clock, no network, no randomness -- and it covers
one package. This is the repository-wide question, and it is a different one:
`urllib` is banned from the engine and perfectly fine in `assessment/llm.py`.
"""
import ast
import json
import os
import sys
import unittest

from tests.helpers import ROOT

#: Directories that are first-party but are imported by NAME rather than by
#: package path, because a script or a fixture is added to sys.path. Listed
#: explicitly: the alternative is inferring it, and an inference that goes
#: wrong here reads as "this repo has a dependency called seed_db".
PATH_IMPORTED = {"scripts", "fixtures"}

SKIP_DIRS = {"__pycache__", "node_modules", ".git", "var", "web"}


def _first_party():
    """Every name an import in this repo could legitimately resolve to."""
    names = set()
    for entry in sorted(os.listdir(ROOT)):
        path = os.path.join(ROOT, entry)
        if os.path.isdir(path) and os.path.exists(
                os.path.join(path, "__init__.py")):
            names.add(entry)
        if os.path.isdir(path) and entry in PATH_IMPORTED:
            names.add(entry)
            # The modules inside it, since they are imported bare.
            names.update(n[:-3] for n in os.listdir(path)
                         if n.endswith(".py") and n != "__init__.py")
    names.add("tests")
    return names


def _python_files():
    for base, dirs, files in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in sorted(files):
            if name.endswith(".py"):
                yield os.path.join(base, name)


class NoThirdPartyImports(unittest.TestCase):
    def setUp(self):
        self.first_party = _first_party()
        self.stdlib = set(sys.stdlib_module_names)

    def imports(self):
        """(root module, where) for every import in the repository."""
        for path in _python_files():
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read(), path)
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                for name in names:
                    root = name.split(".")[0]
                    if root:
                        yield root, "%s:%d" % (
                            os.path.relpath(path, ROOT), node.lineno)

    def test_every_import_is_stdlib_or_first_party(self):
        offences = sorted(
            "%s (%s)" % (root, where) for root, where in self.imports()
            if root not in self.stdlib and root not in self.first_party)
        self.assertEqual(
            offences, [],
            "requirements.txt says this project has no third-party "
            "dependencies. These imports say otherwise:\n  "
            + "\n  ".join(offences)
            + "\n\nAdding one is a decision, not an accident: put it in "
              "requirements.txt with a reason, and say in the README what a "
              "reproducible rating now depends on.")

    def test_the_scan_actually_reaches_the_codebase(self):
        """Guards the guard. A walk that silently matched nothing -- a wrong
        ROOT, an over-eager skip list -- would make the assertion above pass
        vacuously, which is the failure shape this codebase keeps finding."""
        files = list(_python_files())
        self.assertGreater(len(files), 100, "the scan found almost no files")
        roots = {root for root, _ in self.imports()}
        for expected in ("sqlite3", "urllib", "hashlib", "decimal",
                         "concurrent", "rating_engine", "assessment"):
            self.assertIn(expected, roots, expected)

    def test_it_would_catch_a_real_dependency(self):
        """The check is only worth having if it fires. Asserted against a
        synthetic file rather than by adding a package, so the proof does not
        depend on what happens to be installed."""
        source = "import requests\nfrom pandas import DataFrame\n"
        tree = ast.parse(source)
        found = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found += [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                found.append((node.module or "").split(".")[0])
        offences = [r for r in found
                    if r not in self.stdlib and r not in self.first_party]
        self.assertEqual(sorted(offences), ["pandas", "requests"])


class TheDocumentedVersionsAreReal(unittest.TestCase):
    """Exact versions in a comment go stale silently.

    requirements.txt names the seven front-end packages and the interpreter
    with exact versions, which is more useful than a range and more dangerous:
    a range that drifts is still true, a pin that drifts is a lie. Every number
    written there is checked against package-lock.json, package.json and the
    running interpreter.
    """

    def setUp(self):
        with open(os.path.join(ROOT, "requirements.txt"),
                  encoding="utf-8") as handle:
            self.text = handle.read()
        with open(os.path.join(ROOT, "frontend", "package.json"),
                  encoding="utf-8") as handle:
            self.manifest = json.load(handle)
        with open(os.path.join(ROOT, "frontend", "package-lock.json"),
                  encoding="utf-8") as handle:
            self.lock = json.load(handle)

    def direct(self):
        out = {}
        for section in ("dependencies", "devDependencies"):
            out.update(self.manifest.get(section) or {})
        return out

    def test_the_manifest_pins_exactly_with_no_ranges(self):
        """`^18.3.1` makes `npm install` resolve to whatever 18.x exists that
        day. The lockfile protects `npm ci`, but the two commands should not
        disagree about what this project is."""
        for name, spec in sorted(self.direct().items()):
            self.assertRegex(spec, r"^\d+\.\d+\.\d+$",
                             "%s is a range, not a pin: %s" % (name, spec))

    def test_every_pin_matches_what_the_lockfile_resolved(self):
        for name, spec in sorted(self.direct().items()):
            entry = self.lock["packages"].get("node_modules/" + name)
            self.assertIsNotNone(entry, "%s is not in the lockfile" % name)
            self.assertEqual(entry["version"], spec, name)

    def test_requirements_names_every_direct_dependency_and_its_version(self):
        """So the file is the answer to "what do I install", not a pointer to
        another file that is the answer."""
        for name, spec in sorted(self.direct().items()):
            self.assertIn(name, self.text, name)
            line = next((l for l in self.text.splitlines()
                         if l.strip().lstrip("#").strip().startswith(name)),
                        "")
            self.assertIn(spec, line,
                          "%s is listed without its exact version: %r"
                          % (name, line))

    def test_it_lists_no_package_that_is_not_installed(self):
        """The other direction: a package removed from the manifest but left
        in this file reads as a dependency somebody has to find."""
        import re

        listed = set(re.findall(r"^#   (@?[a-z0-9@/-]+)\s+\d+\.\d+\.\d+",
                                self.text, re.M))
        self.assertTrue(listed, "no version table found in requirements.txt")
        self.assertEqual(listed - set(self.direct()), set())

    def test_the_verified_python_version_is_the_one_running(self):
        import platform

        self.assertIn(platform.python_version(), self.text)

    def test_the_python_version_file_agrees(self):
        with open(os.path.join(ROOT, ".python-version"),
                  encoding="utf-8") as handle:
            pinned = handle.read().strip()
        self.assertIn(pinned, self.text)

    def test_the_audit_state_is_stated_either_way(self):
        """This asserted four GHSA ids, which was right while they existed --
        vite 5 carried one high and three moderate dev-server issues, and not
        patching them was defensible while not SAYING so was not. The vite 8
        migration cleared them, so the assertion changes with the fact: the
        file has to make a claim about audit state, and if advisories come
        back it has to name them.

        Not run against live `npm audit`: that needs the network and the
        registry's answer changes daily, so a test that called it would fail
        for reasons unrelated to this repository."""
        flat = " ".join(self.text.split())
        clean = "reports ZERO vulnerabilities" in flat
        named = "GHSA-" in flat
        self.assertTrue(
            clean or named,
            "requirements.txt says nothing about npm audit. Either it is "
            "clean and the file should say so, or there are advisories and "
            "the file must name them.")
        if clean:
            self.assertNotIn("GHSA-", flat,
                             "the file claims a clean audit and also lists "
                             "advisory ids")


class RequirementsSaysWhy(unittest.TestCase):
    """An empty requirements.txt reads as unfinished. This one has to say it is
    empty on purpose, or the next person adds a package to 'fix' it."""

    def setUp(self):
        with open(os.path.join(ROOT, "requirements.txt"),
                  encoding="utf-8") as handle:
            self.text = handle.read()

    def test_it_declares_no_dependencies_rather_than_being_blank(self):
        # The claim, not one phrasing of it. This pinned an exact sentence and
        # failed when the file was reworded while still saying the same thing.
        flat = " ".join(self.text.lower().split())
        self.assertTrue(
            "no third-party python packages" in flat
            or "no third-party python dependencies" in flat,
            "requirements.txt no longer says it is empty on purpose, so the "
            "next reader will add a package to fix it")
        self.assertIn("installs nothing", flat)
        lines = [line.strip() for line in self.text.splitlines()
                 if line.strip() and not line.strip().startswith("#")]
        self.assertEqual(lines, [], "a requirement was added: %s" % lines)

    def test_it_names_the_test_that_enforces_it(self):
        """So somebody reading the file can check the claim instead of
        trusting it."""
        self.assertIn("tests/test_dependencies.py", self.text)

    def test_it_points_the_front_end_elsewhere(self):
        """The front end has real dependencies. A reader who does not find
        them here has to be told where they are, or concludes there are
        none."""
        self.assertIn("frontend/package.json", self.text)

    def test_it_states_the_python_version_that_was_actually_run(self):
        self.assertIn("3.11", self.text)


if __name__ == "__main__":
    unittest.main()
