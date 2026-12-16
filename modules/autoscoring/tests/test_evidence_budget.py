"""The evidence list is budgeted, which it was not.

THE CASE THAT FOUND IT. A 46 MB annual report, and "hardly any scoring at
all". Two separate walls, one behind the other.

The first refused the upload: the HTTP layer capped a binary file at 16 MiB
using a limit derived from a CHARACTER count, in front of readers built for
64 MiB. See `tests/test_intake.py` for that one.

The second is here, and it is the one that would have survived fixing the
first. Nothing bounded the evidence list. Call A mints evidence items page by
page, so a 320-page report produces thousands; they are all `annual_report` at
tier 2, and 78 of the SME model's 84 parameters admit exactly that. So the
same few thousand quotes were pasted into every parameter's prompt --
measured at ~144k tokens per parameter for short quotes, with stored quotes
running to 2,000 characters each. Past the window every call errors, the
payload is empty, and every parameter comes back unanswered in a way that
reads like thin evidence and is actually prompt size.

The page context sitting directly under that list had been budgeted from the
day it was written. The list had not. That asymmetry is the whole bug.
"""
import unittest

from assessment import retrieval
from assessment.prompts import (
    EVIDENCE_TOTAL_CHARS, MAX_EVIDENCE_ITEMS, query_terms,
    render_parameter_prompt, select_evidence,
)
from ledger.models import EvidenceItem, EvidenceKind, SourceRef, SourceTier
from ledger.store import LedgerStore

PARAMETER = {
    "parameter_code": "OPS01",
    "parameter_name": "Capacity utilisation and operating efficiency",
    "parameter_definition": "Utilisation of installed manufacturing capacity "
                            "and the efficiency of plant operations.",
    "rating_guidance": "Consider installed capacity, utilisation rates, plant "
                       "downtime and yield.",
    "answer_options": [{"code": "O1", "description": "High utilisation"},
                       {"code": "O2", "description": "Low utilisation"}],
    "evidence": {"allowed_sources": ["annual_report"], "min_source_tier": 2,
                 "minimum_evidence_items": 1},
}

FILLER = ("The Board places on record its appreciation of the co-operation "
          "extended by the Company's bankers during the year under review.")
SIGNAL = ("Capacity utilisation at the Rohtak plant averaged 81.4 per cent, "
          "with unplanned downtime of 11 days and a yield of 96.2 per cent.")


def add(ledger, index, quote, tier=SourceTier.AUDITED,
        doc_type="annual_report", item_id=None):
    """One evidence item with the source_ref it has to cite.

    No page text: these tests are about how MANY items reach the prompt, and
    the page-context budget beside it is covered in tests/test_page_context.py.
    """
    ledger.add_source_ref(SourceRef(
        id="SR%05d" % index, case_id=ledger.case_id, kind="doc"))
    return ledger.add_evidence(EvidenceItem(
        id=item_id or ("EV%05d" % index), case_id=ledger.case_id,
        entity_id="ENT-1", kind=EvidenceKind.FACT, claim_text="a fact",
        verbatim_quote=quote, source_ref_id="SR%05d" % index,
        source_tier=tier, doc_type=doc_type, observed_date="2026-03-31"))


def ledger_of(quotes, case_id="CASE-BIG"):
    ledger = LedgerStore().for_case(case_id)
    for index, quote in enumerate(quotes):
        add(ledger, index, quote)
    return ledger


class AParameterIsNotShownTheWholeLedger(unittest.TestCase):

    def test_a_thousand_items_are_cut_to_the_item_cap(self):
        offer = retrieval.offer(ledger_of([FILLER] * 1000), PARAMETER,
                                "2026-09-18")
        self.assertEqual(offer.admissible, 1000)
        self.assertEqual(len(offer.items), MAX_EVIDENCE_ITEMS)
        self.assertEqual(offer.withheld, 1000 - MAX_EVIDENCE_ITEMS)

    def test_long_quotes_are_cut_by_characters_not_only_by_count(self):
        """Twenty items can exceed the budget on their own.

        The count cap alone would pass twenty 4,000-character quotes -- 80,000
        characters, which is the size problem the count cap does not see.
        """
        long_quote = (FILLER + " ") * 55            # ~4,000 characters
        self.assertGreater(len(long_quote) * 20, EVIDENCE_TOTAL_CHARS)
        offer = retrieval.offer(ledger_of([long_quote] * 20), PARAMETER,
                                "2026-09-18")
        self.assertLess(len(offer.items), 20)
        self.assertLessEqual(
            sum(len(item.verbatim_quote) for item in offer.items),
            EVIDENCE_TOTAL_CHARS)
        self.assertEqual(offer.withheld, 20 - len(offer.items))

    def test_a_small_ledger_is_untouched(self):
        """The budget must not become a change in behaviour for a normal case.

        Six items is the seeded fixture, and it has to come through as six.
        """
        offer = retrieval.offer(ledger_of([FILLER] * 6), PARAMETER,
                                "2026-09-18")
        self.assertEqual(len(offer.items), 6)
        self.assertEqual(offer.withheld, 0)

    def test_the_relevant_item_survives_the_cut(self):
        """A cap that kept the FIRST eighty would be arbitrary.

        The one item that addresses the parameter is buried at index 900, past
        any front-of-ledger truncation, and has to be in what the model sees.
        Selecting the first eighty is the mistake `render_page_context` already
        had to be corrected for on pages.
        """
        quotes = [FILLER] * 1000
        quotes[900] = SIGNAL
        offer = retrieval.offer(ledger_of(quotes), PARAMETER, "2026-09-18")
        self.assertIn("EV00900", offer.ids,
                      "the only item about capacity utilisation was dropped "
                      "from a capacity utilisation parameter")

    def test_selection_is_reproducible(self):
        """The prompt hash is part of the audit record."""
        quotes = [FILLER] * 300
        quotes[7] = SIGNAL
        first = retrieval.offer(ledger_of(quotes), PARAMETER, "2026-09-18")
        second = retrieval.offer(ledger_of(quotes), PARAMETER, "2026-09-18")
        self.assertEqual(first.ids, second.ids)

    def test_what_is_shown_stays_in_ledger_order(self):
        """Rendered in ledger order, not relevance order.

        Selection and presentation are different questions. A model shown
        items in descending relevance reads the first as the most important,
        which is our guess rather than the document's.
        """
        quotes = [FILLER] * 300
        quotes[250] = SIGNAL
        offer = retrieval.offer(ledger_of(quotes), PARAMETER, "2026-09-18")
        self.assertEqual(offer.ids, sorted(offer.ids))

    def test_methodology_filters_are_applied_before_the_budget(self):
        """Filter then fit. A relevance score may not admit a source the
        parameter is not allowed to read."""
        ledger = LedgerStore().for_case("C")
        for index in range(200):
            # The most relevant text in the ledger, on a source type the
            # parameter does not admit.
            add(ledger, index, SIGNAL, tier=SourceTier.UNVERIFIED,
                doc_type="social_post")
        add(ledger, 99999, FILLER, item_id="EV99999")
        offer = retrieval.offer(ledger, PARAMETER, "2026-09-18")
        self.assertEqual(offer.ids, ["EV99999"])
        self.assertEqual(offer.withheld, 0,
                         "nothing was withheld by the budget: the other 200 "
                         "were excluded by methodology, which is a different "
                         "thing and must not be reported as the budget")


class TruncationIsToldToTheModel(unittest.TestCase):
    """Silence about a cut is a false statement about the documents.

    A model shown 80 of 2,400 items and told nothing reads the gap as "the
    documents do not address this" and returns insufficient_evidence. That is
    a different claim from "we did not show you the rest", and it is the same
    argument the elision marker in the page context rests on.
    """

    def _prompt(self, withheld):
        items = [{"id": "EV1", "kind": "fact", "source_tier": 2,
                  "doc_type": "annual_report", "observed_date": "2026-03-31",
                  "verbatim_quote": SIGNAL}]
        return render_parameter_prompt(PARAMETER, "Acme Pipes", "2026-09-18",
                                       items, withheld=withheld)

    def test_the_prompt_says_how_many_were_not_shown(self):
        text = self._prompt(2320)
        self.assertIn("2320", text)

    def test_it_says_absence_is_not_evidence_of_silence(self):
        flat = " ".join(self._prompt(2320).split())
        self.assertIn("is NOT evidence that the documents are silent", flat)
        self.assertIn("insufficient_evidence", flat)

    def test_nothing_is_said_when_nothing_was_withheld(self):
        self.assertNotIn("not shown", self._prompt(0))


class TheRecordSaysWhatThePromptShowed(unittest.TestCase):
    """`offered_ids` is the audit answer to "what did it see?".

    With a budget in retrieval, a record listing 2,400 ids for a prompt that
    showed 80 would be this codebase's oldest bug for the third time.
    """

    def test_the_offer_carries_both_numbers(self):
        offer = retrieval.offer(ledger_of([FILLER] * 500), PARAMETER,
                                "2026-09-18")
        self.assertEqual(offer.admissible, 500)
        self.assertEqual(len(offer.items) + offer.withheld, offer.admissible)

    def test_ids_are_exactly_the_items(self):
        offer = retrieval.offer(ledger_of([FILLER] * 500), PARAMETER,
                                "2026-09-18")
        self.assertEqual(offer.ids, [item.id for item in offer.items])


class TheBudgetKeepsThePromptCallable(unittest.TestCase):

    def test_a_thousand_item_case_renders_a_prompt_a_model_can_take(self):
        """The measurement that made the case. Unbudgeted, 2,400 short quotes
        is ~144k tokens for ONE parameter, before page context, and there are
        69 of them."""
        offer = retrieval.offer(ledger_of([FILLER] * 2400), PARAMETER,
                                "2026-09-18")
        kept, withheld = select_evidence(
            [{"id": item.id, "kind": "fact", "source_tier": 2,
              "doc_type": "annual_report", "observed_date": None,
              "verbatim_quote": item.verbatim_quote} for item in offer.items],
            query_terms(PARAMETER))
        text = render_parameter_prompt(PARAMETER, "Acme Pipes", "2026-09-18",
                                       kept, withheld=offer.withheld)
        self.assertLess(len(text) // 4, 25000,
                        "a single parameter's prompt is back over a size no "
                        "provider will take across 69 parallel calls")


if __name__ == "__main__":
    unittest.main()
