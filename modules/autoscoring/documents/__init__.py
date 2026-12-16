"""Turning an uploaded file into pages of text.

The evidence ledger rests on a quote being RE-FINDABLE at (document, page):
`assessment/validation.py` refuses an answer whose quote cannot be located in
the stored page, so a parser that silently dropped a table would not produce a
slightly weaker rating -- it would produce refused evidence and a downgraded
parameter. That is why extraction lives here, in front of the ingest endpoint,
where its output can be checked, rather than inside it.
"""
from .extract import (
    ExtractionError, Extracted, PAGE_BREAK, SUPPORTED, extract, sniff,
)

__all__ = ["ExtractionError", "Extracted", "PAGE_BREAK", "SUPPORTED",
           "extract", "sniff"]
