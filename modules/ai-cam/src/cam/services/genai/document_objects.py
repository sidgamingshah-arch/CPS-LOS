"""PDFs sent to the model as the file itself (D-25, ADR-0053).

Orchestration's plan offers a PDF it sends whole as a file (`GroundingDoc.file`)
where the call's budget has room for the pictures of its pages. This module
decides, for one call, which of the offered files are sent: the switch must be
on, the provider must take files and must not have refused one, and the files
must fit the request's limits (files, pages, bytes). It fetches each file from
the document service, through the gateway, pinned to its case, and checks that
it is the file the plan saw (its sha256). A file that is not sent goes as its
text, as every document did before, and the call's report says why.

Nothing here reads a file beyond its first bytes and its hash, and nothing logs
it: a log line counts files and pages only.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass, field

from cam.common.config import Settings
from cam.common.errors import ApiError
from cam.common.grounding import FILE_TEXT_BYTES_FIXED, FILE_TEXT_BYTES_PER_CHAR, base64_len
from cam.common.http import gateway_client, gateway_headers

from . import reliability
from .assembly import FileData

log = logging.getLogger("cam.genai")

PDF = "application/pdf"

# Claude's own limits (its PDF support page): 600 pages a request, and 100
# when the request's context window is under 1M tokens.
MAX_PAGES = 600
PAGES_UNDER_1M = 100
WINDOW_1M = 1_000_000

# What a request's text is counted as beside its files, by the plan's own
# figures (cam.common.grounding).
TEXT_BYTES_PER_CHAR = FILE_TEXT_BYTES_PER_CHAR
TEXT_BYTES_FIXED = FILE_TEXT_BYTES_FIXED

# Upstream statuses that refuse a request for what it carries: an endpoint that
# does not take a file part, or a file it could not read, answers with one of
# these. Only a text call that then succeeds shows it was the file.
REFUSING_STATUSES = frozenset({400, 413, 415, 422})

# The files kept in memory between the calls of a section, and across its
# sections, in base64: several of the largest request.
CACHE_BYTES = 128 * 1024 * 1024
FETCH_TIMEOUT_SECONDS = 60.0

# A document id as the document service makes them; anything else is never
# put in a path.
_DOC_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
_SHA256 = re.compile(r"[0-9a-f]{64}")

# Why an offered file went as its text, in the call's report.
WHY = ("switched_off", "provider", "refused", "not_pdf", "not_whole", "no_pages",
       "limits", "unavailable", "too_long")


b64_len = base64_len


def _whole(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def max_pages(provider, settings: Settings) -> int:
    """Pages of PDF files one request may carry: the setting, at most 600, and
    at most 100 where the provider reports a window under 1M tokens."""
    pages = min(int(settings.document_objects_max_pages), MAX_PAGES)
    try:
        window = (provider.model_limits() or {}).get("context_window_tokens")
    except Exception:  # noqa: BLE001 - a lookup failure is "not reported"
        window = None
    if 0 < _whole(window) < WINDOW_1M:
        pages = min(pages, PAGES_UNDER_1M)
    return pages


def _off(provider, settings: Settings) -> str | None:
    """Why no file is sent at all, or None."""
    if not settings.document_objects_enabled:
        return "switched_off"
    if not getattr(provider, "takes_files", False):
        return "provider"
    if getattr(provider, "files_refused", False):
        return "refused"
    return None


def status(provider, settings: Settings) -> dict:
    """What genai's config route says of files, for the worker's plan:
    `{"enabled": True, "page_tokens", "max_pages", "max_request_bytes",
    "max_files"}`, or `{"enabled": False, "reason"}`."""
    reason = _off(provider, settings)
    if reason is not None:
        return {"enabled": False, "reason": reason}
    return {"enabled": True,
            "page_tokens": int(settings.document_objects_page_tokens),
            "max_pages": max_pages(provider, settings),
            "max_request_bytes": int(settings.document_objects_max_request_mb) * 1024 * 1024,
            "max_files": int(settings.document_objects_max_files)}


@dataclass
class Prepared:
    """One call's documents, a document sent as the file carrying `_file`, and
    what was sent and what went as text, by document id."""
    docs: list[dict]
    sent: list[str] = field(default_factory=list)
    pages: int = 0
    bytes: int = 0
    as_text: dict[str, str] = field(default_factory=dict)

    def report(self, fallback: str | None = None) -> dict:
        """The call's record of its files: ids, counts and reason codes, never
        a file or its text (D-9). After a fallback every file went as text."""
        if fallback:
            return {"sent": [], "pages": 0, "bytes": 0, "fallback": fallback,
                    "as_text": {**self.as_text, **{d: fallback for d in self.sent}}}
        out: dict = {"sent": list(self.sent), "pages": self.pages, "bytes": self.bytes}
        if self.as_text:
            out["as_text"] = dict(self.as_text)
        return out


def _doc_id(doc: dict) -> str:
    return str((doc.get("file") or {}).get("doc_id") or "")


def _unfit(doc: dict, ref: dict) -> str | None:
    """Why an offered file cannot go as one, whatever the limits."""
    if str(ref.get("media_type") or PDF) != PDF:
        return "not_pdf"
    if doc.get("reading"):
        return "not_whole"  # a document sent in parts or as passages
    if not _whole(ref.get("pages")):
        return "no_pages"
    return None


def est_tokens(ref: dict, text: str, page_tokens: int) -> int:
    """What a file is counted as: the plan's figure when it sent one, else its
    pages' pictures and its text."""
    from cam.common.grounding import CHARS_PER_TOKEN
    given = _whole(ref.get("est_tokens"))
    if given:
        return given
    return _whole(ref.get("pages")) * int(page_tokens) + int(len(text or "") / CHARS_PER_TOKEN)


def prepare(docs: list[dict], provider, settings: Settings, *, knowledge_chars: int = 0,
            fetch=None) -> Prepared | None:
    """The call's documents with each file that can be sent marked to go as
    the PDF; None when no document was offered as a file, so such a call is
    built as it always was. Files are taken in the documents' order, while the
    request's files, pages and bytes stay within their limits."""
    offered = [i for i, d in enumerate(docs or []) if isinstance(d.get("file"), dict)]
    if not offered:
        return None
    out = Prepared(docs=list(docs))
    reason = _off(provider, settings)
    if reason is not None:
        out.as_text = {_doc_id(docs[i]): reason for i in offered}
        return out
    fetch = fetch or fetch_file
    max_files = int(settings.document_objects_max_files)
    pages_cap = min(int(settings.document_objects_max_pages), MAX_PAGES)
    max_bytes = int(settings.document_objects_max_request_mb) * 1024 * 1024
    text_chars = int(knowledge_chars or 0) + sum(len(str(d.get("text") or "")) for d in docs)
    copies = [dict(d) for d in docs]
    files_b64 = 0

    def request_bytes(more_b64: int, less_text: int) -> float:
        return (TEXT_BYTES_FIXED + TEXT_BYTES_PER_CHAR * max(0, text_chars - less_text)
                + files_b64 + more_b64)

    for i in offered:
        doc, ref = docs[i], docs[i]["file"]
        doc_id = _doc_id(doc)
        why = _unfit(doc, ref)
        if why is not None:
            out.as_text[doc_id] = why
            continue
        pages = _whole(ref.get("pages"))
        text = str(doc.get("text") or "")
        if len(out.sent) >= max_files or out.pages + pages > pages_cap \
                or request_bytes(b64_len(_whole(ref.get("bytes"))), len(text)) > max_bytes:
            out.as_text[doc_id] = "limits"
            continue
        data = fetch(ref, settings)
        if data is None:
            out.as_text[doc_id] = "unavailable"
            continue
        if request_bytes(len(data), len(text)) > max_bytes:
            out.as_text[doc_id] = "limits"
            continue
        copies[i]["_file"] = FileData(
            media_type=PDF, data=data, pages=pages,
            est_tokens=est_tokens(ref, text, settings.document_objects_page_tokens),
            filename=f"document-{len(out.sent) + 1}.pdf")
        out.sent.append(doc_id)
        out.pages += pages
        out.bytes += _whole(ref.get("bytes")) or len(data) * 3 // 4
        files_b64 += len(data)
        text_chars -= len(text)
    out.docs = copies
    return out


def refusal(exc: ApiError) -> str | None:
    """Why a call that carried files may be sent again as text: `too_long` for
    a prompt the model refused as too long (the files were counted short),
    `refused` for an endpoint that refused the request for what it carried.
    None for any other failure, which the text would meet as well."""
    if exc.code == reliability.PROMPT_TOO_LONG:
        return "too_long"
    details = exc.details if isinstance(exc.details, dict) else {}
    if exc.code == "genai_upstream_error" and details.get("reason") == "status" \
            and details.get("status") in REFUSING_STATUSES:
        return "refused"
    return None


# ---- the files, fetched from the document service -------------------------------

_cache: OrderedDict[tuple[str, str, str], str] = OrderedDict()
_cache_lock = threading.Lock()
_cached_bytes = 0


def clear_cache() -> None:
    global _cached_bytes
    with _cache_lock:
        _cache.clear()
        _cached_bytes = 0


def fetch_file(ref: dict, settings: Settings) -> str | None:
    """The file in base64, or None when it cannot be had as the file the plan
    saw: the plan named no case or no sha256, the document service did not
    serve it, it is not a PDF, or its sha256 is not the plan's. Read through
    the gateway with genai's service identity and pinned to the case the plan
    named, as the text route is. Kept in memory for the section's later calls."""
    global _cached_bytes
    doc_id = str(ref.get("doc_id") or "")
    sha = str(ref.get("sha256") or "")
    case_id = str(ref.get("case_id") or "")
    # Never a read the plan did not pin: with no case named, a document id would
    # reach any transaction's file, and with no hash nothing says it is the file
    # the plan saw. Either missing, the document goes as its text.
    if not (_DOC_ID.fullmatch(doc_id) and _DOC_ID.fullmatch(case_id) and _SHA256.fullmatch(sha)):
        return None
    # the case is in the key, so a file read for one case is never served for another
    key = (doc_id, case_id, sha)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    try:
        with gateway_client(settings, timeout=FETCH_TIMEOUT_SECONDS) as client:
            resp = client.get(f"/api/documents/{doc_id}/file", params={"case_id": case_id},
                              headers=gateway_headers(settings))
    except Exception:  # noqa: BLE001 - any failure means "not available"
        return None
    if resp.status_code != 200:
        return None
    content = resp.content
    if not content.startswith(b"%PDF-"):
        return None
    if hashlib.sha256(content).hexdigest() != sha:
        return None
    data = base64.standard_b64encode(content).decode("ascii")
    with _cache_lock:
        if key not in _cache and len(data) <= CACHE_BYTES:
            _cache[key] = data
            _cached_bytes += len(data)
            while _cached_bytes > CACHE_BYTES and _cache:
                _old, dropped = _cache.popitem(last=False)
                _cached_bytes -= len(dropped)
    return data
