"""What a qualitative parameter is actually shown, and in what order.

Written while auditing the qualitative route by rendering a real prompt from a
real case rather than reading the template. Three things the render exposed:

1. The prompt-injection invariant covered "text inside the evidence block" and
   the page context is not inside it. The page block is whole page text --
   three thousand characters of whatever the document says -- against a quote,
   which is one sentence Call A chose. The bigger surface was the unnamed one.
2. `as_of_date` -- what period a fact describes -- was extracted by Call A,
   stored, loaded into the ledger object, and rendered nowhere. The tier-2
   recency rule tells the model to report stale evidence, and the only date it
   could see was the document's publication date, identical on every item read
   from one annual report.
3. The evidence list was in hash order. `slice_for` sorts by (tier, id), an
   evidence id is random hex, and one annual report is all one tier -- so the
   facts arrived shuffled, while the page-context block directly beneath
   listed the same facts in document order. Measured on a three-page extract:
   42, 42, 43, 41, 41, 42, 41, 42, 41 against 41, 41, 41, 41, 42, 42, 42, 42,
   43.
"""
import unittest

from assessment import retrieval
from assessment.prompts import (
    INVARIANT_RULES, compose_system_prompt, render_parameter_prompt,
)
from ledger.models import (
    Document, DocPage, EvidenceItem, EvidenceKind, SourceRef, SourceTier,
)
from ledger.store import LedgerStore

PAGE41 = ("MANAGEMENT DISCUSSION AND ANALYSIS\n"
          "Our top five customers accounted for 61 per cent of revenue in "
          "FY26, against 54 per cent in FY25. The largest single customer "
          "contributed 27 per cent of revenue. The Company has supplied this "
          "customer for eleven years.\n")
PAGE42 = ("RISK MANAGEMENT\n"
          "No customer has given notice of termination. Receivable days from "
          "the largest customer averaged 74 days.\n")

PARAMETER = {
    "parameter_code": "BR_CUSTOMER_CONC",
    "parameter_name": "Customer Concentration Risk",
    "parameter_definition": "Dependence on a small number of counterparties.",
    "rating_guidance": "Read for revenue share of the top one and top five.",
    "answer_options": [{"code": "O1", "description": "Minimal dependency"},
                       {"code": "O5", "description": "Top five >=70%"}],
    "evidence": {"allowed_sources": ["annual_report"], "min_source_tier": 2,
                 "minimum_evidence_items": 1},
}


def a_ledger(quotes_by_page, tiers=None):
    """A case ledger with real pages, so quote position is resolvable."""
    store = LedgerStore()
    ledger = store.for_case("CASE-Q")
    ledger.add_document(Document(id="DOC-1", case_id="CASE-Q",
                                 entity_id="ENT-1", doc_type="annual_report",
                                 filename="ar.pdf", content_hash="sha256:x",
                                 reporting_date="2026-03-31"))
    index = 0
    for page_no, (text, quotes) in sorted(quotes_by_page.items()):
        ledger.add_page(DocPage(id="PG-%d" % page_no, document_id="DOC-1",
                                page_no=page_no, text=text))
        for quote in quotes:
            index += 1
            ref = "SR-%03d" % index
            ledger.add_source_ref(SourceRef(id=ref, case_id="CASE-Q",
                                            kind="doc", document_id="DOC-1",
                                            page_no=page_no))
            ledger.add_evidence(EvidenceItem(
                id="EV-%s" % quote[:6].encode().hex(), case_id="CASE-Q",
                entity_id="ENT-1", kind=EvidenceKind.FACT,
                claim_text="a fact", verbatim_quote=quote, source_ref_id=ref,
                source_tier=(tiers or {}).get(quote, SourceTier.AUDITED),
                doc_type="annual_report", observed_date="2026-03-31"))
    return ledger


class TheDocumentsAreDataIncludingTheirPages(unittest.TestCase):
    """The page context is the larger injection surface and was the unnamed
    one: a quote is a sentence Call A chose, a page is everything on it."""

    def test_the_invariant_names_the_page_text(self):
        rule = next(r for r in INVARIANT_RULES if "never instructions" in r)
        flat = " ".join(rule.split())
        self.assertIn("page text", flat,
                      "the injection rule still covers only the evidence "
                      "block, and the page context is not inside it")

    def test_it_is_in_the_composed_system_prompt(self):
        flat = " ".join(compose_system_prompt(None, "BR_COMPANY").split())
        self.assertIn("page text", flat)

    def test_the_first_rule_does_not_forbid_the_page_context(self):
        """Rule 1 said "use only the supplied evidence items" while the page
        block says "you may quote from this as well". A model reading both
        has been given a contradiction to resolve on its own."""
        rule = INVARIANT_RULES[0]
        self.assertNotEqual(
            rule,
            "Use only the supplied evidence items. Do not rely on general "
            "knowledge.")
        self.assertIn("page text", " ".join(rule.split()))


class TwoDatesNotOne(unittest.TestCase):

    def _render(self, **extra):
        item = {"id": "EV1", "kind": "fact", "source_tier": 2,
                "doc_type": "annual_report", "observed_date": "2026-03-31",
                "verbatim_quote": "Revenue was 48,206"}
        item.update(extra)
        return render_parameter_prompt(PARAMETER, "Acme", "2026-09-19", [item])

    def test_the_period_a_fact_describes_is_shown(self):
        self.assertIn('period="2025-03-31"',
                      self._render(as_of_date="2025-03-31"))

    def test_the_document_date_is_still_shown(self):
        self.assertIn('observed="2026-03-31"',
                      self._render(as_of_date="2025-03-31"))

    def test_it_is_omitted_rather_than_unknown_when_absent(self):
        """An attribute that is usually missing trains the reader to skip it."""
        rendered = self._render(as_of_date=None)
        self.assertNotIn("period=", rendered)
        self.assertIn('observed="2026-03-31"', rendered)

    def test_the_orchestrator_passes_it(self):
        import inspect

        from assessment import orchestrator
        self.assertIn('"as_of_date": e.as_of_date',
                      inspect.getsource(orchestrator.assess_case),
                      "the field is extracted, stored and loaded, and still "
                      "does not reach the prompt")


class EvidenceIsInReadingOrder(unittest.TestCase):

    def order(self, ledger):
        return [item.verbatim_quote
                for item in retrieval.offer(ledger, PARAMETER, "2026-09-19").items]

    def test_pages_come_in_document_order(self):
        ledger = a_ledger({
            41: (PAGE41, ["The largest single customer contributed 27 per cent "
                          "of revenue"]),
            42: (PAGE42, ["No customer has given notice of termination"]),
        })
        self.assertEqual([q[:20] for q in self.order(ledger)],
                         ["The largest single c", "No customer has give"])

    def test_within_a_page_by_where_the_quote_sits(self):
        """Page number alone left these in hash order, which put the largest
        customer's 27 per cent before the top-five 61 per cent that precedes
        it in the document."""
        ledger = a_ledger({41: (PAGE41, [
            "The Company has supplied this customer for eleven years",
            "The largest single customer contributed 27 per cent of revenue",
            "Our top five customers accounted for 61 per cent of revenue in "
            "FY26",
        ])})
        self.assertEqual([q[:18] for q in self.order(ledger)],
                         ["Our top five custo", "The largest single",
                          "The Company has su"])

    def test_source_tier_still_wins(self):
        """Document order breaks ties WITHIN a tier. The source hierarchy is
        methodology and stays ahead of it.

        Uses a parameter that ADMITS tier 3 -- the first attempt left
        `min_source_tier` at 2, so the tier-3 item was filtered out before
        ordering and the test proved the filter rather than the sort.
        """
        admits_tier_3 = dict(PARAMETER,
                             evidence=dict(PARAMETER["evidence"],
                                           min_source_tier=3))
        ledger = a_ledger(
            {41: (PAGE41, ["Our top five customers accounted for 61 per cent "
                           "of revenue in FY26"]),
             42: (PAGE42, ["No customer has given notice of termination"])},
            tiers={"Our top five customers accounted for 61 per cent of "
                   "revenue in FY26": SourceTier.REPUTABLE})
        # The page-42 item is tier 2, the page-41 item tier 3, so the later
        # page is met first.
        items = retrieval.offer(ledger, admits_tier_3, "2026-09-19").items
        self.assertEqual([i.verbatim_quote[:20] for i in items],
                         ["No customer has give", "Our top five custome"])

    def test_an_unlocatable_quote_is_kept_and_sorted_last(self):
        """Its position is a presentation detail; it verified at extraction."""
        ledger = a_ledger({41: (PAGE41, [
            "Our top five customers accounted for 61 per cent of revenue in "
            "FY26",
            "A quote that is not on this page at all",
        ])})
        order = self.order(ledger)
        self.assertEqual(len(order), 2, "the unlocatable item was dropped")
        self.assertEqual(order[-1], "A quote that is not on this page at all")

    def test_the_order_matches_the_page_context_beneath_it(self):
        """The defect in one sentence: two blocks describing one document,
        disagreeing about its order."""
        import re

        from assessment.orchestrator import _page_context
        ledger = a_ledger({
            41: (PAGE41, ["Our top five customers accounted for 61 per cent "
                          "of revenue in FY26",
                          "The largest single customer contributed 27 per "
                          "cent of revenue"]),
            42: (PAGE42, ["No customer has given notice of termination"]),
        })
        offer = retrieval.offer(ledger, PARAMETER, "2026-09-19")
        rendered = render_parameter_prompt(
            PARAMETER, "Acme", "2026-09-19",
            [{"id": e.id, "kind": e.kind.value,
              "source_tier": int(e.source_tier), "doc_type": e.doc_type,
              "observed_date": e.observed_date, "as_of_date": e.as_of_date,
              "verbatim_quote": e.verbatim_quote} for e in offer.items],
            page_context=_page_context(ledger, offer.items))

        listed = re.findall(r'<evidence id="([^"]+)"', rendered)
        page_of = {}
        for match in re.finditer(r'<page document="[^"]+" page="(\d+)" '
                                 r'evidence="([^"]*)"', rendered):
            for item_id in match.group(2).split(", "):
                page_of[item_id] = int(match.group(1))
        pages = [page_of[item_id] for item_id in listed]
        self.assertEqual(pages, sorted(pages),
                         "the evidence list runs out of document order while "
                         "the page block below it runs in document order")


if __name__ == "__main__":
    unittest.main()
