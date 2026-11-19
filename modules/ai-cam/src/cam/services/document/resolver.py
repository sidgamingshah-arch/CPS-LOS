"""Cross-service reads the document service makes, isolated behind small
functions so tests can monkeypatch them. Every call goes through the gateway
(NFR-04) with a service token.

None of these fails open. Everywhere else in this platform an unreachable
service degrades the output — a worse memo, a disclosed gap. For retention the
cost of guessing is destroying a file the bank was required to keep, so the
callers treat an exception as "do not delete"; for the master switch for
documents from the internet (ADR-0042) it is filing what a bank's admin has
not allowed in, so an unreadable switch files nothing.
"""
from __future__ import annotations

import logging
import threading
import time

from cam.common.config import get_settings
from cam.common.http import gateway_client, gateway_headers, raise_for_error

settings = get_settings("document")
log = logging.getLogger("cam.document")


def fetch_cases_with_memos() -> set[str]:
    """The case ids the output service still holds a CAM for.

    The document sweep anchors on ``Case.created_at`` and the output sweep on
    ``Cam.created_at``, and a case is always created before its memo — so
    without this the documents grounding a live memo are destroyed first, and
    that memo's figure-level citations point at deleted sources.
    """
    with gateway_client(settings, timeout=30.0) as client:
        resp = client.get("/api/cams/case-ids", headers=gateway_headers(settings))
        raise_for_error(resp, "memo case index")
        return {str(i) for i in (resp.json().get("case_ids") or [])}


# The switch's read answers for this long, success and failure alike, as the
# retrieval service's own read does: a lookup files one document after another.
INTERNET_DOCUMENTS_TTL_SECONDS = 10.0
_clock = time.monotonic
_switch_lock = threading.Lock()
_switch_read: tuple[float, bool | None] | None = None   # (when, on; None: unreadable)


def fetch_internet_documents_enabled() -> bool | None:
    """The master switch for documents from the internet (ADR-0042): True or
    False as master-config stores it, or None when it cannot be read — an
    outage, an error or any body but `{"enabled": <bool>}` — which the filing
    route refuses as it refuses off. From master-config's own route for the
    switch, with a 3-second timeout, cached for INTERNET_DOCUMENTS_TTL_SECONDS.
    Read by this service itself, whatever the retrieval service read: the
    receiving end of a filing holds even when the sending end's cache lags."""
    global _switch_read
    now = _clock()
    with _switch_lock:
        read = _switch_read
    if read is None or now - read[0] >= INTERNET_DOCUMENTS_TTL_SECONDS:
        try:
            with gateway_client(settings, timeout=3.0) as client:
                resp = client.get("/api/masters/settings/internet-documents",
                                  headers=gateway_headers(settings))
            raise_for_error(resp, "the internet documents setting")
            body = resp.json()
            enabled = body.get("enabled") if isinstance(body, dict) else None
        except Exception:  # the network, or master-config's own refusal: unknown
            enabled = None
        read = (now, enabled if isinstance(enabled, bool) else None)
        if read[1] is None:
            log.warning("the internet documents setting could not be read, so nothing "
                        "retrieved is filed")
        with _switch_lock:
            _switch_read = read
    return read[1]


def reset_internet_documents_cache() -> None:
    """Forget the cached read of the switch (tests)."""
    global _switch_read
    with _switch_lock:
        _switch_read = None
