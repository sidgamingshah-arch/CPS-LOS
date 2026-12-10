"""Purity boundary.

With engine and assessment code in one repository from week one, nothing except
this test prevents someone importing a database session or an LLM client into
rating_engine/. That is what the discarded AI-free build phase used to provide for
free, so it has to be enforced statically instead.
"""
import ast
import os
import unittest

from tests.helpers import ROOT

FORBIDDEN_MODULES = {
    # network / io
    "socket", "http", "urllib", "requests", "httpx", "urllib3", "asyncio",
    # persistence
    "sqlalchemy", "psycopg", "psycopg2", "sqlite3", "redis", "boto3",
    # nondeterminism
    "random", "secrets", "uuid", "time", "datetime", "calendar",
    # model access
    "anthropic", "openai",
}

# Packages the engine is allowed to know about. Notably not: assessment, ledger,
# financials, config, api.
ALLOWED_FIRST_PARTY = {"rating_engine"}


def _engine_files():
    engine_dir = os.path.join(ROOT, "rating_engine")
    for name in sorted(os.listdir(engine_dir)):
        if name.endswith(".py"):
            yield os.path.join(engine_dir, name)


class EnginePurity(unittest.TestCase):
    def test_no_forbidden_imports(self):
        offences = []
        for path in _engine_files():
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=path)
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    names = [node.module or ""]
                for name in names:
                    root = name.split(".")[0]
                    if root in FORBIDDEN_MODULES:
                        offences.append("%s:%d imports %s"
                                        % (os.path.basename(path), node.lineno, name))
        self.assertEqual(offences, [], "rating_engine must stay pure:\n" +
                         "\n".join(offences))

    def test_no_first_party_imports_outside_the_engine(self):
        offences = []
        for path in _engine_files():
            with open(path, encoding="utf-8") as fh:
                tree = ast.parse(fh.read(), filename=path)
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    root = node.module.split(".")[0]
                    if root in {"assessment", "ledger", "financials", "config", "api"}:
                        offences.append("%s:%d imports %s"
                                        % (os.path.basename(path), node.lineno,
                                           node.module))
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        root = alias.name.split(".")[0]
                        if root in {"assessment", "ledger", "financials", "config", "api"}:
                            offences.append("%s:%d imports %s"
                                            % (os.path.basename(path), node.lineno,
                                               alias.name))
        self.assertEqual(offences, [],
                         "the engine must not depend on any outer layer:\n" +
                         "\n".join(offences))

    def test_engine_defines_no_clock_access(self):
        """Belt and braces: no now()/today() call anywhere in the engine."""
        offences = []
        for path in _engine_files():
            with open(path, encoding="utf-8") as fh:
                source = fh.read()
            for needle in ("now()", "today()", "time()", "utcnow"):
                if needle in source:
                    offences.append("%s contains %s" % (os.path.basename(path), needle))
        self.assertEqual(offences, [], "\n".join(offences))


class LedgerScoping(unittest.TestCase):
    """Cross-case contamination is prevented by the shape of the API.

    Tested behaviourally rather than by scraping source: what matters is that a
    ledger bound to one case cannot see or write another's evidence.
    """

    def _two_cases(self):
        from ledger import (
            EvidenceItem, EvidenceKind, LedgerStore, SourceRef, SourceTier,
        )
        store = LedgerStore()
        a, b = store.for_case("CASE-A"), store.for_case("CASE-B")
        a.add_source_ref(SourceRef("SR-A", "CASE-A", "doc",
                                   document_id="DA", page_no=1))
        b.add_source_ref(SourceRef("SR-B", "CASE-B", "doc",
                                   document_id="DB", page_no=1))
        a.add_evidence(EvidenceItem(
            "EV-A", "CASE-A", "ENT-A", EvidenceKind.FACT, "a claim", "a quote",
            "SR-A", SourceTier.AUDITED, "annual_report"))
        b.add_evidence(EvidenceItem(
            "EV-B", "CASE-B", "ENT-B", EvidenceKind.FACT, "b claim", "b quote",
            "SR-B", SourceTier.AUDITED, "annual_report"))
        return a, b

    def test_store_exposes_only_a_case_scoped_entry_point(self):
        import inspect

        from ledger.store import LedgerStore

        public = sorted(name for name, _ in inspect.getmembers(
            LedgerStore, predicate=inspect.isfunction) if not name.startswith("_"))
        self.assertEqual(public, ["for_case"],
                         "LedgerStore must expose only for_case(); found %s" % public)

    def test_a_case_ledger_lists_only_its_own_evidence(self):
        a, b = self._two_cases()
        self.assertEqual([e.id for e in a.all_evidence()], ["EV-A"])
        self.assertEqual([e.id for e in b.all_evidence()], ["EV-B"])
        self.assertEqual(a.source_ref_ids(), {"SR-A"})

    def test_reading_another_cases_evidence_by_id_is_refused(self):
        a, b = self._two_cases()
        with self.assertRaises(ValueError):
            a.evidence("EV-B")
        with self.assertRaises(ValueError):
            b.source_ref("SR-A")

    def test_writing_another_cases_evidence_is_refused(self):
        from ledger import EvidenceItem, EvidenceKind, SourceTier

        a, b = self._two_cases()
        with self.assertRaises(ValueError):
            a.add_evidence(EvidenceItem(
                "EV-X", "CASE-B", "ENT-B", EvidenceKind.FACT, "x", "x",
                "SR-B", SourceTier.AUDITED, "annual_report"))

    def test_evidence_cannot_cite_another_cases_source_ref(self):
        from ledger import EvidenceItem, EvidenceKind, SourceTier

        a, _ = self._two_cases()
        with self.assertRaises(ValueError):
            a.add_evidence(EvidenceItem(
                "EV-Y", "CASE-A", "ENT-A", EvidenceKind.FACT, "y", "y",
                "SR-B", SourceTier.AUDITED, "annual_report"))

    def test_ledger_is_append_only(self):
        from ledger import EvidenceItem, EvidenceKind, SourceTier

        a, _ = self._two_cases()
        with self.assertRaises(ValueError):
            a.add_evidence(EvidenceItem(
                "EV-A", "CASE-A", "ENT-A", EvidenceKind.FACT, "changed", "changed",
                "SR-A", SourceTier.AUDITED, "annual_report"))

    def test_supersede_hides_the_old_item_without_deleting_it(self):
        from ledger import EvidenceItem, EvidenceKind, SourceTier

        a, _ = self._two_cases()
        a.supersede("EV-A", EvidenceItem(
            "EV-A2", "CASE-A", "ENT-A", EvidenceKind.FACT, "corrected", "corrected",
            "SR-A", SourceTier.AUDITED, "annual_report"))
        self.assertEqual([e.id for e in a.all_evidence()], ["EV-A2"])
        self.assertEqual(a.evidence("EV-A").superseded_by, "EV-A2")


if __name__ == "__main__":
    unittest.main()
