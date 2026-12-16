"""The seam an OCR provider plugs into. No OCR engine ships here.

**WHAT THIS IS.** `documents/pdf.py` refuses a PDF whose pages carry no text
layer, and that refusal is deliberate: empty pages would pass every check this
system has, so the document would look ingested and every factor resting on it
would come back `insufficient_evidence` with nothing to say the cause was an
image. This module does not change that default. It adds the one seam a
provider can be wired into, so the decision to accept OCR text is a
configuration act somebody makes, not a silent fallback.

**WHY NO ENGINE.** Reading a scan needs either a third-party OCR library or a
model call per rasterised page, and rasterising a PDF page is itself a
dependency this codebase does not have. Both are real choices with costs, and
neither should be made by whoever wires the plumbing. The shipped providers are
a scripted one for tests and fixtures, and nothing else.

**THE CONTROL THIS TOUCHES, AND WHY IT IS MARKED.** Quote verification
re-finds a claimed quote in the stored page text. Against an OCR'd page that is
verification against a machine's reading of an image -- a quote can verify
perfectly against text the OCR invented. A plausible OCR error is therefore
worse than a refusal: it puts a quote in the evidence ledger that the document
never contained, and the verbatim-quote control is the load-bearing one here.

So OCR text is never silently equivalent to a text layer. Every page it
produces is stored with `source = 'ocr'` and the provider that read it, the
extraction report names those pages, and the intake screen shows it per file.
An auditor asking "was this quote read off the page or guessed off an image?"
gets an answer from the row rather than from somebody's memory of how the case
was set up.
"""
from typing import Dict, List, Mapping, Optional, Protocol, Sequence


class OcrError(Exception):
    """A provider could not read the pages it was asked to read."""

    def __init__(self, message: str, code: str = "ocr_failed"):
        super().__init__(message)
        self.message = message
        self.code = code


class OcrProvider(Protocol):
    """What a provider has to implement.

    `pages` receives the WHOLE file and the page numbers that had no text
    layer, rather than pre-rasterised images, because rasterising is the
    provider's business: a library-based provider wants the PDF, a
    vision-model provider wants to render each page itself, and a service
    provider wants to upload the file. Passing images would pick for them.

    It returns text keyed by page number, and may return FEWER pages than it
    was asked for -- a provider that cannot read page 7 must omit page 7
    rather than return an empty string for it. An empty string is
    indistinguishable from a blank page, and the whole point here is that a
    page nobody could read stays visibly unread.
    """

    #: Recorded on every page this provider produces, so the row says what
    #: read it and not merely that something did.
    name: str

    def pages(self, data: bytes, page_numbers: Sequence[int]
              ) -> Mapping[int, str]:
        ...


class ScriptedOcrProvider:
    """Replays canned page text. For tests and the offline fixtures.

    Named `scripted` rather than something that reads like a real engine: a
    stored page whose provider column says `scripted` must never be mistaken
    for one somebody OCR'd.
    """

    name = "scripted"

    def __init__(self, text_by_page: Mapping[int, str]):
        self._text = dict(text_by_page)

    def pages(self, data: bytes, page_numbers: Sequence[int]
              ) -> Dict[int, str]:
        return {n: self._text[n] for n in page_numbers if n in self._text}


def apply(provider: Optional[OcrProvider], data: bytes,
          empty_pages: Sequence[int]) -> tuple:
    """(pages, read, failed, note). Never raises on a provider failure.

    A provider that errors or returns nothing leaves the pages unread, which
    is the same outcome as having no provider at all -- so an OCR outage
    degrades to the documented refusal rather than to a broken upload.

    `MIN_CHARS` exists because a provider handed a genuinely blank page
    returns a few stray marks, and accepting those would put an empty page
    into the ledger as though it had been read.
    """
    if provider is None or not empty_pages:
        return [], [], list(empty_pages), ""
    try:
        produced = provider.pages(data, list(empty_pages))
    except Exception as exc:                       # any provider, any failure
        return ([], [], list(empty_pages),
                "OCR was configured but failed, so %d page(s) with no text "
                "layer are still unread: %s" % (len(empty_pages), exc))

    pages, read = [], []
    for number in sorted(empty_pages):
        text = (produced.get(number) or "").strip()
        if len(text) < MIN_CHARS:
            continue
        pages.append({"page_no": number, "text": text,
                      "source": "ocr", "ocr_provider": provider.name})
        read.append(number)
    failed = [n for n in empty_pages if n not in set(read)]
    note = ""
    if read:
        note = ("%d page(s) had no text layer and were read by OCR (%s): %s. "
                "OCR text is a machine's reading of an image, so a quote "
                "verified against these pages is verified against that "
                "reading -- they are marked as OCR in the evidence ledger."
                % (len(read), provider.name, _ranges(read)))
    return pages, read, failed, note


#: Below this, a "page" is stray marks on a blank scan rather than content.
MIN_CHARS = 24


def _ranges(numbers: Sequence[int]) -> str:
    """Shared shape with documents/extract.py: "1-3, 7, 40-60"."""
    numbers = sorted(numbers)
    if not numbers:
        return ""
    out: List[str] = []
    start = previous = numbers[0]
    for number in list(numbers[1:]) + [None]:
        if number == previous + 1:
            previous = number
            continue
        out.append(str(start) if start == previous
                   else "%d-%d" % (start, previous))
        if number is None:
            break
        start = previous = number
    return ", ".join(out)
