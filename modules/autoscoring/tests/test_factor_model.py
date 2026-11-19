"""The factor card's logic, actually executed.

Every other front-end test in this suite reads source: it can say a file
mentions `nextToDecide`, not that `nextToDecide` is right. For a review queue
that is the wrong place to be thin. The failure modes are an off-by-one at the
end of the list, a wrap that lands back on the factor you are deciding, a
"next" that offers a factor the server will refuse -- and none of them show in
a screenshot until a reviewer hits one on the sixty-third factor.

So `frontend/src/parts/factorModel.ts` holds that logic with no React in it and
no imports but types, and `frontend/tests/factorModel.test.mjs` runs it under
Node's built-in test runner. Node is already required to build the front end;
where it is missing (a Python-only CI box) the run is SKIPPED, loudly, rather
than failed -- the Python suite is stdlib-only and stays that way.
"""
import os
import re
import shutil
import subprocess
import unittest

from tests.helpers import ROOT

MODEL = os.path.join(ROOT, "frontend", "src", "parts", "factorModel.ts")
NODE_TESTS = os.path.join(ROOT, "frontend", "tests", "factorModel.test.mjs")


class TheLogicRunsUnderNode(unittest.TestCase):

    @unittest.skipUnless(shutil.which("node"),
                         "node is not installed, so the factor card's logic "
                         "was NOT executed")
    def test_the_node_tests_pass(self):
        done = subprocess.run(
            ["node", "--test", NODE_TESTS], cwd=ROOT, capture_output=True,
            text=True, timeout=120)
        self.assertEqual(
            done.returncode, 0,
            "the factor model's tests failed:\n%s\n%s"
            % (done.stdout[-3000:], done.stderr[-1500:]))
        passed = re.search(r"^# pass (\d+)", done.stdout, re.M)
        self.assertTrue(passed and int(passed.group(1)) >= 15,
                        "node reported too few passing tests to be running "
                        "the real file: %r" % done.stdout[-400:])


class TheModelStaysImportFree(unittest.TestCase):
    """What lets it run under Node with no bundler. An ordinary import of a
    value from `../tokens` would resolve under Vite and fail under Node, and
    the failure would look like a broken test rather than a broken boundary."""

    def test_it_imports_nothing_but_types(self):
        with open(MODEL, encoding="utf-8") as handle:
            text = handle.read()
        imports = re.findall(r"^import\s+(?!type\b)[^;]+;", text, re.M)
        self.assertEqual(imports, [],
                         "factorModel.ts imports a value, so it can no longer "
                         "be executed without a bundler: %s" % imports)

    def test_it_has_no_react_in_it(self):
        """About the IMPORT, not the word: this file's own header says "no
        React in them", and a check on the word matched the comment that
        explains the rule instead of the code that breaks it."""
        with open(MODEL, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIsNone(re.search(r"""from\s+["']react""", text),
                          "the model is meant to be plain functions")
        self.assertIsNone(re.search(r"\buse(State|Effect|Ref|Memo)\(", text),
                          "a hook in the model: it cannot run under Node")

    def test_it_uses_no_syntax_node_cannot_strip(self):
        """Type-stripping removes annotations. It does not transform enums,
        namespaces or constructor parameter properties, which would fail here
        and only here."""
        with open(MODEL, encoding="utf-8") as handle:
            text = handle.read()
        for construct, pattern in (("enum", r"^\s*(export\s+)?enum\s"),
                                   ("namespace", r"^\s*(export\s+)?namespace\s")):
            self.assertIsNone(re.search(pattern, text, re.M),
                              "%s cannot be type-stripped" % construct)


if __name__ == "__main__":
    unittest.main()
