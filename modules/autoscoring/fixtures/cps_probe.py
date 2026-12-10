"""The one document the offline fixture can answer when CPS sends it.

CPS's risk-service sends a deal's documents to POST /api/cps/answers and asks
for answers to the questions its AUTOSCORING_MAP master names. Offline, the
module's assessment client is the scripted fixture (GroundedScriptedClient):
it extracts every sentence of a page as evidence, and answers Call B with the
script written for the Acme case, citing whichever offered item holds the words
the script quotes.

So the fixture answers a new case ONLY where the document carries those words.
This module builds that document from the Acme fixture's own pages: the board
page (34) and the credit appraisal's customer (7) and market-position (11)
pages, joined into one text. It is the document the scripted answers were
written for. A real deal's documents get answers only from a live model, and
on them every mapped question falls back to CPS's labelled built-in heuristic.

EXPECTED is what the fixture produces on PROBE_TEXT, per parameter:
(state, option code, quote-verified citations). It is a property of the script
and the validation chain together -- MANAGEMENT_EXPERIENCE cites two verified
items; CUSTOMER_CONCENTRATION needs one and cites one; COMPETITIVE_POSITION
cites one of the two it needs; GOVERNANCE cites the board sentence and a quote
the document does not contain (refused); ADVERSE_DEVELOPMENTS declines.
"""
import acme_case

#: Board of directors, customer profile, market position.
PROBE_PAGES = (34, 7, 11)

PROBE_TEXT = " ".join(text for (_doc, page, _ref, text) in acme_case.PAGES
                      if page in PROBE_PAGES)

EXPECTED = {
    "MANAGEMENT_EXPERIENCE": ("answered", "B", 2),
    "CUSTOMER_CONCENTRATION": ("answered", "B", 1),
    "COMPETITIVE_POSITION": ("insufficient_evidence", None, 1),
    "GOVERNANCE": ("insufficient_evidence", None, 1),
    "ADVERSE_DEVELOPMENTS": ("insufficient_evidence", None, 0),
}
