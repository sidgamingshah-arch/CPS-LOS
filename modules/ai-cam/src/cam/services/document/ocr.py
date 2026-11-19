"""OCR fallback for scanned / image-only PDFs (closes the FR-C05 gap where
extraction read the text layer only).

Off by default. When ``CAM_OCR_ENABLED=true``, ``vaf.process_file`` sends the
pages of a PDF that have no usable text layer to :func:`ocr_pages`, page by page,
so each page's text stands where the page stands and is citable by its number
(D-19). A PDF that cannot be opened at all goes to :func:`ocr_text` whole.

Providers:
  * ``azure_document_intelligence`` — the Azure Document Intelligence
    ``prebuilt-read`` model over REST (no SDK dependency, easy to mock): submit
    the bytes (202 + Operation-Location), poll until the analyse completes, then
    return ``analyzeResult.content``.
  * ``mock`` — deterministic offline text for dev/tests/demo.

Every call is FAIL-OPEN: on any error it logs and returns ``None`` so intake
degrades to the existing ``no_text`` behaviour — an OCR outage never fails an
upload. The subscription key is read from the env var NAMED by
``ocr_api_key_env`` and never stored on Settings/logged (NFR-06).
"""
from __future__ import annotations

import io
import logging
import os
import time

import httpx

from cam.common.config import get_settings

settings = get_settings("document")
log = logging.getLogger("cam.document.ocr")


def enabled() -> bool:
    return bool(settings.ocr_enabled) and settings.ocr_provider in {"azure_document_intelligence", "mock"}


def _mock(content: bytes) -> str:
    # Deterministic, clearly-synthetic text so dev/test/demo can exercise the
    # OCR path end-to-end without an Azure resource.
    return (f"[OCR MOCK] Recovered text from a scanned document ({len(content)} bytes). "
            "This deterministic placeholder stands in for Azure Document Intelligence "
            "output during development and tests.")


def _analyze(content: bytes, content_type: str | None,
             pages: str | None = None) -> dict | None:
    """One Document Intelligence analyse: submit the bytes (202 + Operation-Location),
    poll until it completes, and return the result's JSON, or None (fail-open).
    `pages` (``"3,7,12-14"``) asks for those pages only."""
    key = os.environ.get(settings.ocr_api_key_env, "")
    if not settings.ocr_endpoint or not key:
        log.warning("OCR enabled but azure endpoint/key not configured; skipping")
        return None
    base = settings.ocr_endpoint.rstrip("/")
    params = {"api-version": settings.ocr_api_version}
    if pages:
        params["pages"] = pages
    headers = {"Ocp-Apim-Subscription-Key": key,
               "Content-Type": content_type or "application/pdf"}
    try:
        with httpx.Client(timeout=settings.ocr_timeout_seconds) as c:
            submit = c.post(f"{base}/documentintelligence/documentModels/"
                            f"{settings.ocr_model}:analyze",
                            params=params, headers=headers, content=content)
            if submit.status_code == 200:  # (rare) synchronous result
                return submit.json()
            if submit.status_code != 202:
                log.warning("OCR analyse submit failed: %s", submit.status_code)
                return None
            op_url = submit.headers.get("operation-location") or submit.headers.get("Operation-Location")
            if not op_url:
                return None
            poll_headers = {"Ocp-Apim-Subscription-Key": key}
            deadline = time.monotonic() + settings.ocr_poll_max_seconds
            while time.monotonic() < deadline:
                time.sleep(1.0)
                poll = c.get(op_url, headers=poll_headers)
                if poll.status_code >= 400:
                    log.warning("OCR poll failed: %s", poll.status_code)
                    return None
                data = poll.json()
                status = (data.get("status") or "").lower()
                if status == "succeeded":
                    return data
                if status in ("failed", "canceled"):
                    log.warning("OCR analyse status=%s", status)
                    return None
            log.warning("OCR analyse timed out after %ss", settings.ocr_poll_max_seconds)
            return None
    except Exception:
        log.warning("OCR (azure document intelligence) unreachable", exc_info=True)
        return None


def _azure_document_intelligence(content: bytes, content_type: str | None) -> str | None:
    data = _analyze(content, content_type)
    return _content_from(data) if data is not None else None


def _content_from(data: dict) -> str | None:
    """Pull the flat text out of a Document Intelligence analyse result."""
    result = data.get("analyzeResult") or data.get("analyze_result") or {}
    content = result.get("content")
    if isinstance(content, str) and content.strip():
        return content
    # Fallback: concatenate page lines if 'content' is absent.
    pages = result.get("pages") or []
    lines = [ln.get("content", "") for p in pages for ln in (p.get("lines") or [])]
    joined = "\n".join(l for l in lines if l)
    return joined or None


def ocr_text(content: bytes, content_type: str | None = None) -> str | None:
    """Return OCR-recovered text, or ``None`` (fail-open) when OCR is disabled,
    unconfigured, or errors. Never raises."""
    if not enabled():
        return None
    if settings.ocr_provider == "mock":
        return _mock(content)
    return _azure_document_intelligence(content, content_type)


# ------------------------------------------------------------- page by page

def _page_ranges(pages: list[int]) -> str:
    """``[3, 7, 12, 13, 14]`` as ``"3,7,12-14"``, the analyse's `pages` value."""
    runs: list[list[int]] = []
    for n in sorted(set(pages)):
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    return ",".join(str(a) if a == b else f"{a}-{b}" for a, b in runs)


def _pages_from(data: dict) -> dict[int, str]:
    """Each page's text from an analyse result, by its 1-based page number."""
    result = data.get("analyzeResult") or data.get("analyze_result") or {}
    out: dict[int, str] = {}
    for page in result.get("pages") or []:
        if not isinstance(page, dict):
            continue
        number = page.get("pageNumber")
        if not isinstance(number, int) or isinstance(number, bool) or number < 1:
            continue
        lines = [line.get("content", "") for line in page.get("lines") or []
                 if isinstance(line, dict) and isinstance(line.get("content"), str)]
        text = "\n".join(line for line in lines if line)
        if text.strip():
            out[number] = text
    return out


def _page_count(content: bytes) -> int:
    try:
        from pypdf import PdfReader
        return len(PdfReader(io.BytesIO(content)).pages)
    except Exception:
        return 0


def ocr_pages(content: bytes, content_type: str | None,
              pages: list[int] | None) -> dict[int, str] | None:
    """OCR text page by page, ``{page number: text}``, for the pages asked for,
    or for every page when `pages` is None (D-19). A page OCR could not read is
    absent. ``None`` (fail-open) when OCR is disabled, unconfigured, or errors.
    Never raises."""
    if not enabled():
        return None
    if settings.ocr_provider == "mock":
        asked = pages if pages is not None else range(1, _page_count(content) + 1)
        return {n: f"[OCR MOCK] page {n}" for n in asked}
    data = _analyze(content, content_type, _page_ranges(pages) if pages else None)
    if data is None:
        return None
    return _pages_from(data)
