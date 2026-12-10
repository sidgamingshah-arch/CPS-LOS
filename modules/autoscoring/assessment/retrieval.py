"""What evidence a parameter is shown, decided in ONE place.

WHY THIS MODULE EXISTS AT ALL. Retrieval was written twice: once in
`orchestrator.py`, which builds the prompt, and once in
`api/assessment_service._offered_ids`, which records what the prompt was
shown. Two copies of one rule, and they had already drifted apart once --
`_offered_ids` read a missing `evidence` block as "no evidence" while the
orchestrator read it as "no filter", so every SME parameter was shown the
ledger and recorded as having been offered nothing. A stored answer citing
two items with an empty offered list is a record that contradicts itself,
and `offered_ids` exists precisely so "why did it not see the auditor's
qualification?" has a checkable answer.

Adding a BUDGET to retrieval would have been the second chance to drift: the
prompt would show 80 items and the record would claim 2,400. So the two
callers share this, and divergence stops being something to remember.

There is no ranking policy here beyond what `prompts` already owns -- this
module is the sequence (filter, then fit), not a new idea about relevance.
"""
from dataclasses import dataclass, field
from typing import Any, List, Mapping, Optional

from .prompts import (
    EVIDENCE_TOTAL_CHARS, MAX_EVIDENCE_ITEMS, query_terms, select_evidence,
)


def _in_reading_order(case_ledger, items: List[Any]) -> List[Any]:
    """Source tier first, then the order the document presents them in.

    THE ORDER THE LEDGER GAVE WAS THE ORDER OF A HASH. `slice_for` sorts by
    (tier, id), and an evidence id is random hex -- so within a tier, which is
    the whole of a single annual report, the facts arrived shuffled. Measured
    on a three-page extract: the prompt listed them 42, 42, 43, 41, 41, 42,
    41, 42, 41 while the page-context block directly beneath it listed the
    same nine facts 41, 41, 41, 41, 42, 42, 42, 42, 43. Two blocks describing
    one document, disagreeing about its order, for no reason either could
    give.

    It matters beyond tidiness. A figure and the sentence qualifying it are
    adjacent in a document and were being separated; "against 54 per cent in
    FY25" is a different claim when it follows the FY26 share than when it
    appears four items earlier.

    TIER STILL COMES FIRST, because the source hierarchy is methodology: a
    regulatory filing should be met before a news report. Document order
    breaks ties within a tier, which is where the shuffling actually was --
    every item off one annual report shares a tier.

    WITHIN a page, by where the quote actually sits in it. Page number alone
    left the four facts on page 41 still in hash order, so the largest
    customer's 27 per cent came before the top-five 61 per cent that precedes
    it in the document -- most of the shuffle, just at a finer grain, since an
    annual report puts several facts on every page. The position is found the
    way the evidence panel finds it: searching the stored page for the quote.

    An item with no page (a web-research item cites a URL) sorts after the
    paged ones on its tier, by id. It has no position in any document, and
    inventing one would put it somewhere arbitrary but confident. A quote the
    search cannot locate sorts last within its page, for the same reason --
    never dropped, since it verified at extraction and its position is a
    presentation detail.
    """
    def key(item):
        try:
            ref = case_ledger.source_ref(item.source_ref_id)
            text = case_ledger.page_text(item.source_ref_id) or ""
        except (KeyError, ValueError):
            ref, text = None, ""
        document = getattr(ref, "document_id", None) or ""
        page = getattr(ref, "page_no", None)
        at = _position(text, item.verbatim_quote)
        return (int(item.source_tier), page is None, document,
                page if page is not None else 0,
                at < 0, at if at >= 0 else 0, item.id)
    return sorted(items, key=key)


def _position(page_text: str, quote: str) -> int:
    """Where `quote` starts in `page_text`, or -1.

    Deliberately NOT the validation matcher. That one decides whether a quote
    is real and has to be strict about it; this one only decides what order to
    print things in, so it tries the whole quote, then a prefix long enough to
    be unambiguous, and gives up rather than normalising the page.
    """
    if not page_text or not quote:
        return -1
    at = page_text.find(quote)
    if at >= 0:
        return at
    head = " ".join(quote.split())[:60]
    return page_text.find(head) if head else -1


@dataclass(frozen=True)
class Offer:
    """What one parameter's prompt is built from.

    `admissible` and `withheld` sit alongside `items` rather than being
    recomputed by each caller, because the honest record of a run is "shown 80
    of 2,400" and a count a caller derives for itself is a count that can
    disagree with the prompt.
    """
    items: List[Any] = field(default_factory=list)   # ledger EvidenceItem
    admissible: int = 0        # how many passed the parameter's own filters
    withheld: int = 0          # admissible and not shown: the size budget
    #: What ordered the selection: 'index' (the page index tagged pages for
    #: this parameter), 'index_none' (indexed, nothing tagged for it, so word
    #: overlap decided) or 'words' (no index). Recorded with the answer.
    basis: str = "words"

    @property
    def ids(self) -> List[str]:
        return [item.id for item in self.items]


def _page_of(case_ledger, item):
    """(document_id, page_no) of the page an item was taken from, or Nones --
    a web item cites a URL, and an anchor can be missing."""
    try:
        ref = case_ledger.source_ref(item.source_ref_id)
    except (KeyError, ValueError):
        return None, None
    return (getattr(ref, "document_id", None), getattr(ref, "page_no", None))


def offer(case_ledger, raw_parameter: Mapping[str, Any],
          assessment_date: Optional[str],
          budget: int = EVIDENCE_TOTAL_CHARS,
          limit: int = MAX_EVIDENCE_ITEMS,
          index=None) -> Offer:
    """The evidence for one parameter: filtered by its block, then fitted.

    FILTER THEN FIT, in that order and not the other way round. The evidence
    block's `allowed_sources`, `min_source_tier` and `lookback_period_months`
    are METHODOLOGY -- a parameter that may not read an unverified source may
    not read it however relevant it looks. The budget is a mechanical limit
    applied afterwards, to what methodology already admits. Fitting first
    would let a relevance score smuggle in evidence the methodology excludes.

    An ABSENT block means no filter, which is the reading the prompt builder
    always had: the block holds filters, so its absence removes restrictions
    rather than removing evidence.

    `index` is the case's page index (assessment/page_index.PageIndex), read
    AFTER the filters for the same reason the budget is: it ranks what the
    methodology admits and cannot admit anything itself. An item inherits its
    page's tag for this parameter. With no index, or an empty one, this is
    exactly the word-overlap selection it always was.
    """
    config = raw_parameter.get("evidence") or {}
    found = case_ledger.slice_for(
        allowed_doc_types=config.get("allowed_sources") or (),
        min_source_tier=int(config.get("min_source_tier", 5)),
        lookback_months=config.get("lookback_period_months"),
        assessment_date=assessment_date)
    admissible = _in_reading_order(case_ledger,
                                   [item for item in found if item.admissible])

    # The selector ranks on the quote and hands back the same entries it was
    # given, in ledger order. Each entry carries its ledger item, so what
    # comes back needs no matching up: the callers want ids, tiers and source
    # refs, not the quote on its own.
    code = str(raw_parameter.get("parameter_code") or "")
    priority = None
    if index:
        priority = [index.grade(*_page_of(case_ledger, item), code)
                    for item in admissible]
    kept, withheld = select_evidence(
        [{"verbatim_quote": item.verbatim_quote, "item": item}
         for item in admissible],
        query_terms(raw_parameter), budget=budget, limit=limit,
        priority=priority)
    return Offer(items=[entry["item"] for entry in kept],
                 admissible=len(admissible), withheld=withheld,
                 basis=index.basis(code) if index is not None else "words")
