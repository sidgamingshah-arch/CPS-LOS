"""The type system does not depend on reaching a third party.

`theme.css` used to `@import` IBM Plex from fonts.googleapis.com, and
`frontend/index.html` carried a second `<link>` to it. Both work on a laptop
and fail SILENTLY exactly where this product is meant to run: inside a bank,
behind a proxy that does not trust an external CA or does not allow the host.
The browser falls back to the system stack, every number stops being tabular,
and the whole design degrades with nothing in the console anyone would act on.
Found by driving the app in a container whose proxy Chromium does not trust --
which is the same condition as the deployment.

There is a second reason beyond robustness: that request told a third party
which pages of a credit file were being opened, on every page load.
"""
import os
import re
import unittest

from tests.helpers import ROOT

FRONTEND = os.path.join(ROOT, "frontend", "src")
FONT_DIR = os.path.join(FRONTEND, "fonts")
FONTS_CSS = os.path.join(FRONTEND, "fonts.css")

# Every file a browser could be served. `web/dist` is the built bundle and is
# committed, so it is checked too: a stale build would still leak.
SCANNED = (".html", ".css", ".ts", ".tsx", ".js")
THIRD_PARTY = re.compile(r"fonts\.(?:googleapis|gstatic)\.com")


def served_files():
    out = {}
    for root in (os.path.join(ROOT, "frontend"), os.path.join(ROOT, "web")):
        for base, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d != "node_modules"]
            for name in files:
                if name.endswith(SCANNED):
                    path = os.path.join(base, name)
                    with open(path, encoding="utf-8", errors="replace") as fh:
                        out[os.path.relpath(path, ROOT)] = fh.read()
    return out


class NothingReachesAFontCdn(unittest.TestCase):
    def setUp(self):
        self.files = served_files()

    def test_the_scan_sees_the_real_files(self):
        """Guards the test: an empty walk would pass everything."""
        self.assertIn(os.path.join("frontend", "src", "theme.css"), self.files)
        self.assertIn(os.path.join("frontend", "index.html"), self.files)
        self.assertGreater(len(self.files), 10, self.files.keys())

    def test_no_served_file_references_a_font_cdn(self):
        leaks = {}
        for name, text in sorted(self.files.items()):
            # theme.css explains in a comment WHY the import was removed, and
            # naming the host is the clearest way to say it. Comments are not
            # requests, so only real url()/href occurrences count.
            for match in THIRD_PARTY.finditer(text):
                window = text[max(0, match.start() - 60):match.start()]
                if re.search(r'(?:url\(|href=|src=)["\']?[^"\']*$', window):
                    leaks.setdefault(name, []).append(match.group(0))
        self.assertEqual(leaks, {},
                         "these files still fetch type from a third party, "
                         "which fails silently behind a proxy: %s" % leaks)

    def test_the_leak_detector_would_catch_one(self):
        """The window test above is subtle enough to be worth proving."""
        for sample in ('@import url("https://fonts.googleapis.com/css2?x");',
                       '<link href="https://fonts.googleapis.com/css2">'):
            found = []
            for match in THIRD_PARTY.finditer(sample):
                window = sample[max(0, match.start() - 60):match.start()]
                if re.search(r'(?:url\(|href=|src=)["\']?[^"\']*$', window):
                    found.append(match.group(0))
            self.assertTrue(found, sample)


class TheFontsAreCommitted(unittest.TestCase):
    """`fetch_fonts.py` needs the network; the app must not."""

    def setUp(self):
        with open(FONTS_CSS, encoding="utf-8") as handle:
            self.css = handle.read()

    def test_theme_imports_the_local_sheet(self):
        with open(os.path.join(FRONTEND, "theme.css"), encoding="utf-8") as fh:
            theme = fh.read()
        self.assertIn("@import url('./fonts.css')", theme)

    def test_every_face_points_at_a_file_that_exists(self):
        wanted = re.findall(r"url\('\./fonts/([^']+)'\)", self.css)
        self.assertTrue(wanted, "fonts.css declares no faces")
        for name in wanted:
            path = os.path.join(FONT_DIR, name)
            self.assertTrue(os.path.isfile(path), "missing %s" % name)
            self.assertGreater(os.path.getsize(path), 4096, name)
            with open(path, "rb") as handle:
                self.assertEqual(handle.read(4), b"wOF2",
                                 "%s is not a woff2 file" % name)

    def test_no_font_file_is_unreferenced(self):
        """A rename in fetch_fonts.py would otherwise leave dead weight."""
        wanted = set(re.findall(r"url\('\./fonts/([^']+)'\)", self.css))
        present = {n for n in os.listdir(FONT_DIR) if n.endswith(".woff2")}
        self.assertEqual(present - wanted, set(),
                         "font files nothing references")

    def test_the_variable_family_is_not_stored_four_times(self):
        """IBM Plex Sans comes back as ONE variable file per subset, and css2
        emits a face per requested weight pointing at the same bytes. Written
        out naively that is the same 45KB four times."""
        import hashlib
        digests = {}
        for name in os.listdir(FONT_DIR):
            if not name.endswith(".woff2"):
                continue
            with open(os.path.join(FONT_DIR, name), "rb") as handle:
                digests.setdefault(
                    hashlib.sha256(handle.read()).hexdigest(), []).append(name)
        dupes = {d: sorted(n) for d, n in digests.items() if len(n) > 1}
        self.assertEqual(dupes, {}, "byte-identical font files: %s" % dupes)

    def test_both_families_of_the_design_are_present(self):
        for family in ("IBM Plex Sans", "IBM Plex Mono"):
            self.assertIn("font-family: '%s'" % family, self.css, family)

    def test_the_server_will_serve_woff2(self):
        from api.server import STATIC_TYPES
        self.assertEqual(STATIC_TYPES.get(".woff2"), "font/woff2")


class TheFetchScriptNeedsNoNetworkToBeRead(unittest.TestCase):
    def test_it_does_not_run_on_import(self):
        """Importing it must not reach out; only main() fetches.

        Walked with `ast` rather than by scanning lines: the fetch lives inside
        a function, so a text search finds it wherever it is and says nothing
        about whether it RUNS at import.
        """
        import ast
        path = os.path.join(ROOT, "scripts", "fetch_fonts.py")
        with open(path, encoding="utf-8") as handle:
            source = handle.read()
        self.assertIn('if __name__ == "__main__":', source)
        tree = ast.parse(source)
        # Module-level statements only: a def or class body does not run on
        # import, and the __main__ guard is where the work is supposed to be.
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                                 ast.ClassDef, ast.If)):
                continue
            for inner in ast.walk(node):
                if isinstance(inner, ast.Call):
                    rendered = ast.dump(inner)
                    self.assertNotIn("urlopen", rendered,
                                     "a fetch runs at import time")


if __name__ == "__main__":
    unittest.main()
